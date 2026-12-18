"""wall.toml: what the wall shows, from where, and who sees details. Python 3.11+ tomllib; no other dependency.

The default file is local/wall.toml in this repository (your copy, made with "Use this template"). WALL_CONFIG or
--config points elsewhere. Secrets never go in it (see docs/privacy.md): it names secrets, it never holds them.
Every setting is checked here; an unknown key is an error, so a typo never passes silently.
"""
import ipaddress
import os
import re
import tomllib
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import local_model
from .connectors import base as cbase
from .connectors import core as core_connectors, local as local_connectors
from .context import LOCAL

CORE_PAGES = {'main': 'Main', 'calendar': 'Calendar', 'mail': 'Mail', 'machines': 'Machines'}
TOP_KEYS = {'title', 'timezone', 'pages', 'server', 'privacy', 'screens', 'local_model', 'connectors'}
RE_ID = re.compile(r'^[a-z0-9][a-z0-9_-]{0,31}$')
DEFAULT_SERVER = {'listen': '127.0.0.1:23130', 'state_dir': '/var/lib/the-wall', 'secrets_dir': '/etc/the-wall/secrets'}
DEFAULT_TS = {'socket': '/run/the-wall/owner.sock', 'logins': [], 'device_ips': []}
DEFAULT_LOGIN = {'listen': '127.0.0.1:23131', 'session_hours': 720, 'secure_cookie': True, 'password_secret': 'owner.login'}


class ConfigError(Exception):
    def __init__(self, errors):
        super().__init__('\n'.join(errors))
        self.errors = errors


def default_path():
    return os.environ.get('WALL_CONFIG') or os.path.join(LOCAL, 'wall.toml')


def local_pages(folder):
    d = os.path.join(folder, 'pages')
    try:
        return sorted(f[:-3] for f in os.listdir(d) if f.endswith('.js') and RE_ID.match(f[:-3]))
    except OSError:
        return []


def _listen(v):
    m = re.fullmatch(r'(\[[0-9a-fA-F:]+\]|[0-9.]+|localhost):(\d{1,5})', str(v or ''))
    return bool(m) and 0 <= int(m.group(2)) < 65536


def validate(raw, local_folder=None):
    """-> (normalized config, errors)."""
    local_folder = local_folder or LOCAL
    errs = []
    if not isinstance(raw, dict):
        return None, ['wall.toml is empty']
    for k in raw:
        if k not in TOP_KEYS:
            errs.append(f'unknown top-level key "{k}"')
    cfg = {'title': raw.get('title') or 'The Wall', 'timezone': raw.get('timezone') or 'UTC'}
    if not isinstance(cfg['title'], str):
        errs.append('title must be text')
    try:
        cfg['tz'] = ZoneInfo(cfg['timezone'])
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        errs.append(f'timezone "{cfg["timezone"]}" is not a time zone name like "America/New_York"')
        cfg['tz'] = ZoneInfo('UTC')

    # server
    srv = dict(DEFAULT_SERVER)
    s = raw.get('server', {})
    if not isinstance(s, dict):
        errs.append('[server] must be a table')
        s = {}
    for k in s:
        if k not in DEFAULT_SERVER:
            errs.append(f'[server] unknown setting "{k}"')
    srv.update(s)
    if not _listen(srv['listen']):
        errs.append('[server] listen is "address:port", for example "127.0.0.1:23130"')
    for k in ('state_dir', 'secrets_dir'):
        if not isinstance(srv[k], str) or not os.path.isabs(srv[k]):
            errs.append(f'[server] {k} must be an absolute path')
    if isinstance(srv['secrets_dir'], str) and os.path.isabs(srv['secrets_dir']):
        from .context import ROOT
        if os.path.realpath(srv['secrets_dir']).startswith(os.path.realpath(ROOT) + os.sep):
            errs.append('[server] secrets_dir must be outside the repository (a repository can be pushed; secrets never)')
    cfg['server'] = srv

    # privacy
    p = raw.get('privacy', {})
    if not isinstance(p, dict):
        errs.append('[privacy] must be a table')
        p = {}
    for k in p:
        if k not in ('gate', 'tailscale', 'login'):
            errs.append(f'[privacy] unknown setting "{k}"')
    gate = p.get('gate', 'none')
    if gate not in ('tailscale', 'login', 'none'):
        errs.append('[privacy] gate must be "tailscale", "login" or "none"')
    ts = dict(DEFAULT_TS)
    ts.update(p.get('tailscale') or {})
    for k in ts:
        if k not in DEFAULT_TS:
            errs.append(f'[privacy.tailscale] unknown setting "{k}"')
    lg = dict(DEFAULT_LOGIN)
    lg.update(p.get('login') or {})
    for k in lg:
        if k not in DEFAULT_LOGIN:
            errs.append(f'[privacy.login] unknown setting "{k}"')
    if gate == 'tailscale':
        if not isinstance(ts['logins'], list) or not ts['logins'] or not all(isinstance(x, str) and '@' in x for x in ts['logins']):
            errs.append('[privacy.tailscale] logins: list the Tailscale login(s) that may see details')
        if not isinstance(ts['device_ips'], list):
            errs.append('[privacy.tailscale] device_ips must be a list')
        else:
            for ip in ts['device_ips']:
                try:
                    ipaddress.ip_address(ip)
                except (ValueError, TypeError):
                    errs.append(f'[privacy.tailscale] "{ip}" is not an IP address')
        if not isinstance(ts['socket'], str) or not os.path.isabs(ts['socket']) or len(ts['socket']) > 100:
            errs.append('[privacy.tailscale] socket must be a short absolute path')
    if gate == 'login':
        if not _listen(lg['listen']):
            errs.append('[privacy.login] listen is "address:port"')
        elif lg['listen'] == srv['listen']:
            errs.append('[privacy.login] listen must differ from [server] listen (the shared port never serves details)')
        if not isinstance(lg['session_hours'], int) or lg['session_hours'] < 1:
            errs.append('[privacy.login] session_hours must be a positive whole number')
    errs += cbase.secret_smell('[privacy.login]', {k: v for k, v in lg.items() if k != 'password_secret'})
    cfg['privacy'] = {'gate': gate, 'tailscale': ts, 'login': lg}

    # local model
    lm = raw.get('local_model')
    if lm is not None:
        errs += local_model.validate(lm)
    cfg['local_model'] = lm

    # connectors
    reg = core_connectors()
    extra, lerrs = local_connectors(local_folder)
    reg.update(extra)
    errs += lerrs
    cons, ids = [], set()
    for c in raw.get('connectors', []) if isinstance(raw.get('connectors', []), list) else []:
        cid, typ = c.get('id'), c.get('type')
        if not isinstance(cid, str) or not RE_ID.match(cid):
            errs.append('each [[connectors]] needs an id: lowercase letters, digits, - and _')
            continue
        if cid in ids:
            errs.append(f'connector id "{cid}" is used twice')
        ids.add(cid)
        if typ not in reg:
            errs.append(f'connector "{cid}": unknown type "{typ}" (known: {", ".join(sorted(reg))})')
            continue
        errs += reg[typ].validate(cid, c)
        cons.append(c)
    if not isinstance(raw.get('connectors', []), list):
        errs.append('connectors must be a list of [[connectors]] tables')
    cfg['connectors'] = cons
    cfg['registry'] = reg

    # pages
    known = dict(CORE_PAGES)
    for pid in local_pages(local_folder):
        known.setdefault(pid, pid.replace('-', ' ').replace('_', ' ').title())
    pages = []
    for pg in raw.get('pages', ['main', 'calendar', 'mail', 'machines']):
        if isinstance(pg, str):
            pg = {'id': pg}
        if not isinstance(pg, dict) or pg.get('id') not in known:
            errs.append(f'page "{pg.get("id") if isinstance(pg, dict) else pg}" is not a core page '
                        f'({", ".join(CORE_PAGES)}) or a file in local/pages/')
            continue
        for k in pg:
            if k not in ('id', 'title'):
                errs.append(f'page "{pg["id"]}": unknown setting "{k}"')
        pages.append({'id': pg['id'], 'title': pg.get('title') or known[pg['id']],
                      'local': pg['id'] not in CORE_PAGES})
    if not pages:
        errs.append('list at least one page')
    cfg['pages'] = pages

    # screens (a kiosk or a TV: the pages it rotates through)
    screens = []
    for sc in raw.get('screens', []):
        n = sc.get('name')
        if not isinstance(n, str) or not RE_ID.match(n):
            errs.append('each [[screens]] needs a name: lowercase letters, digits, - and _')
            continue
        for k in sc:
            if k not in ('name', 'pages', 'rotate_seconds'):
                errs.append(f'screen "{n}": unknown setting "{k}"')
        sp = sc.get('pages') or [p['id'] for p in pages]
        bad = [x for x in sp if x not in {p['id'] for p in pages}]
        if bad:
            errs.append(f'screen "{n}": pages {", ".join(map(str, bad))} are not in the page list')
        rs = sc.get('rotate_seconds', 120)
        if not isinstance(rs, int) or rs < 0:
            errs.append(f'screen "{n}": rotate_seconds is a whole number of seconds (0 = no rotation)')
        screens.append({'name': n, 'pages': sp, 'rotate_seconds': rs})
    cfg['screens'] = screens
    cfg['local_dir'] = local_folder
    return cfg, errs


def load(path=None, local_folder=None):
    path = path or default_path()
    try:
        with open(path, 'rb') as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError([f'{path} not found: copy one from local.example/ (see AGENTS.md)']) from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError([f'{path}: not valid TOML ({e})']) from None
    cfg, errs = validate(raw, local_folder or LOCAL)
    if errs:
        raise ConfigError(errs)
    cfg['path'] = path
    return cfg


def public(cfg):
    """What any screen may know about the configuration: no addresses, no secret names, no logins."""
    return {'title': cfg['title'], 'timezone': cfg['timezone'], 'pages': cfg['pages'], 'screens': cfg['screens'],
            'gate': cfg['privacy']['gate'],
            'connectors': [{'id': c['id'], 'type': c['type'], 'page': cfg['registry'][c['type']].page}
                           for c in cfg['connectors']]}
