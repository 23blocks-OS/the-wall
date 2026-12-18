"""wall: the command line. Every command prints status lines only: never a secret, a subject, a sender or a link.

  wall serve                         run the wall (systemd runs this)
  wall check                         check wall.toml; list each connector's secrets as set or missing
  wall status                        check + what the running wall reports (connected, ok, errors)
  wall once [CONNECTOR]              collect once and print each connector's state (no content)
  wall secret set NAME               store a secret from stdin (a hidden prompt on a terminal)
  wall secret import                 store several: lines "NAME VALUE" on stdin (then delete the file you used)
  wall secret list                   the names of the stored secrets (never values)
  wall secret rm NAME                remove one
  wall connect CONNECTOR ...         sign in or load a link: calendars and mailboxes (see docs/connect-*.md)
  wall owner-password                set the password of the login gate (stdin or a hidden prompt)
  wall mail-trial CONNECTOR MAILBOX [--count 20] | --show | --clear
"""
import argparse
import json
import os
import sys
import urllib.request

from . import config as C
from .secrets import SecretError, SecretStore, check_name, read_secret_line


def _store(args):
    if getattr(args, 'secrets_dir', None):
        return SecretStore(args.secrets_dir)
    if os.environ.get('WALL_SECRETS_DIR'):
        return SecretStore()
    try:
        return SecretStore(C.load(args.config)['server']['secrets_dir'])
    except C.ConfigError:
        return SecretStore()


def _cfg(args, out):
    try:
        return C.load(args.config)
    except C.ConfigError as e:
        out.write('wall.toml has problems:\n' + ''.join(f'  - {x}\n' for x in e.errors))
        return None


def _wall(args, out):
    from .server import Wall
    cfg = _cfg(args, out)
    if not cfg:
        return None
    return Wall(cfg, allow_http=os.environ.get('WALL_ALLOW_HTTP') == '1')


def _connector(wall, cid, out):
    con = next((c for c in wall.connectors if c.id == cid), None)
    if not con:
        out.write(f'no connector "{cid}" in wall.toml (there are: {", ".join(c.id for c in wall.connectors) or "none"})\n')
    return con


def cmd_check(args, out):
    cfg = _cfg(args, out)
    if not cfg:
        return 1
    store = SecretStore(cfg['server']['secrets_dir'])
    out.write(f'ok: {cfg["path"]} ({len(cfg["connectors"])} connectors, pages: {", ".join(p["id"] for p in cfg["pages"])}, '
              f'details: {cfg["privacy"]["gate"]})\n')
    from .server import Wall
    w = Wall(cfg, secrets=store)
    missing = 0
    for con in w.connectors:
        names = con.secrets()
        for n in names:
            have = store.exists(n)
            missing += not have
            out.write(f'  {con.id:<14} secret {n:<36} {"set" if have else "MISSING"}\n')
        if not names:
            out.write(f'  {con.id:<14} needs no secret\n')
    if cfg['privacy']['gate'] == 'login':
        n = cfg['privacy']['login']['password_secret']
        out.write(f'  login gate     secret {n:<36} {"set" if store.exists(n) else "MISSING (wall owner-password)"}\n')
    lm = cfg.get('local_model')
    if lm and lm.get('api_key_secret'):
        out.write(f'  local model    secret {lm["api_key_secret"]:<36} {"set" if store.exists(lm["api_key_secret"]) else "MISSING"}\n')
    return 0


def cmd_status(args, out):
    rc = cmd_check(args, out)
    if rc:
        return rc
    cfg = C.load(args.config)
    from .server import Wall
    w = Wall(cfg)
    for con in w.connectors:
        if hasattr(con, 'status_lines'):
            out.write(f'{con.id}:\n' + ''.join(f'  {x}\n' for x in con.status_lines()))
    try:
        with urllib.request.urlopen(f'http://{cfg["server"]["listen"]}/data.json', timeout=5) as r:
            d = json.load(r)
        out.write('running wall:\n')
        for cid, c in d['connectors'].items():
            s = c['status']
            out.write(f'  {cid:<14} {"ok" if s.get("ok") else "connected" if s.get("connected") else "not connected":<14} '
                      f'{s.get("at") or "":<21} {s.get("error") or ""}\n')
    except Exception:
        out.write(f'the wall is not answering on {cfg["server"]["listen"]} (sudo systemctl status the-wall)\n')
    return 0


def cmd_once(args, out):
    w = _wall(args, out)
    if not w:
        return 1
    rc = 0
    for con in w.connectors:
        if args.connector and con.id != args.connector:
            continue
        w.collect_one(con)
        s = con.status()
        state = 'ok' if s.get('ok') else 'connected, not ok' if s.get('connected') else 'not connected'
        rc |= not s.get('ok')
        out.write(f'{con.id:<14} {con.type:<14} {state:<18} {s.get("error") or ""}\n')
    return 1 if rc else 0


def cmd_secret(args, out):
    store = _store(args)
    try:
        if args.action == 'set':
            check_name(args.name)
            v = read_secret_line(f'{args.name} (not shown): ')
            store.set(args.name, v)
            out.write(f'{args.name}: saved (only root can read it)\n')
        elif args.action == 'import':
            n = 0
            for i, line in enumerate(sys.stdin, 1):
                line = line.rstrip('\r\n')
                if not line.strip() or line.lstrip().startswith('#'):
                    continue
                name, _, value = line.strip().partition(' ')
                try:
                    check_name(name)
                    store.set(name, value.strip())
                    out.write(f'{name}: saved\n')
                    n += 1
                except SecretError as e:
                    out.write(f'line {i}: {e}; skipped\n')
            out.write(f'{n} secret{"" if n == 1 else "s"} saved. Now delete the file you loaded them from.\n')
        elif args.action == 'list':
            names = store.names()
            out.write(''.join(f'{n}\n' for n in names) if names else f'no secrets in {store.dir}\n')
        elif args.action == 'rm':
            out.write(f'{args.name}: {"removed" if store.remove(check_name(args.name)) else "was not set"}\n')
    except SecretError as e:
        out.write(f'{e}\n')
        return 1
    except PermissionError:
        out.write(f'permission denied on {store.dir}: run it with sudo\n')
        return 1
    return 0


def cmd_connect(args, out):
    w = _wall(args, out)
    if not w:
        return 1
    con = _connector(w, args.connector, out)
    if not con:
        return 2
    try:
        return con.connect(args.rest, sys.stdin, out)
    except PermissionError:
        out.write('permission denied on the secrets folder: run it with sudo\n')
        return 1


def cmd_owner_password(args, out):
    from .gate import hash_password
    cfg = _cfg(args, out)
    if not cfg:
        return 1
    store = SecretStore(cfg['server']['secrets_dir'])
    try:
        pw = read_secret_line('New owner password (not shown): ')
        if sys.stdin.isatty() and read_secret_line('Again (not shown): ') != pw:
            out.write('the two passwords differ; nothing was saved\n')
            return 1
    except SecretError as e:
        out.write(f'{e}\n')
        return 1
    if len(pw) < 10:
        out.write('use at least 10 characters; nothing was saved\n')
        return 1
    store.set(cfg['privacy']['login']['password_secret'], hash_password(pw))
    out.write('saved (only the scrypt hash is stored). Restart the wall.\n')
    return 0


def cmd_mail_trial(args, out):
    w = _wall(args, out)
    if not w:
        return 1
    con = _connector(w, args.connector, out)
    if not con or con.type != 'mail':
        out.write('name a mail connector\n')
        return 2
    if args.clear:
        con.trial_clear()
        out.write('trial cleared\n')
        return 0
    if args.show:
        return con.trial_show(args.mailbox, out)
    if not args.mailbox or args.mailbox not in con.mc['boxes']:
        out.write(f'name a mailbox: {", ".join(con.mc["boxes"])}\n')
        return 2
    return con.trial(args.mailbox, max(1, min(args.count, 100)), out)


def main(argv=None, out=None):
    out = out or sys.stdout
    p = argparse.ArgumentParser(prog='wall', description='The Wall: a calm, private dashboard for a home or a small business.')
    p.add_argument('--config', help='wall.toml (default: local/wall.toml, or $WALL_CONFIG)')
    cf = argparse.ArgumentParser(add_help=False)       # --config also works after the command
    cf.add_argument('--config', default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest='cmd')
    sub.add_parser('serve', parents=[cf])
    sub.add_parser('check', parents=[cf])
    sub.add_parser('status', parents=[cf])
    o = sub.add_parser('once', parents=[cf])
    o.add_argument('connector', nargs='?')
    s = sub.add_parser('secret', parents=[cf])
    s.add_argument('--secrets-dir')
    ss = s.add_subparsers(dest='action', required=True)
    ss.add_parser('set').add_argument('name')
    ss.add_parser('import')
    ss.add_parser('list')
    ss.add_parser('rm').add_argument('name')
    c = sub.add_parser('connect', parents=[cf])
    c.add_argument('connector')
    c.add_argument('rest', nargs=argparse.REMAINDER)
    sub.add_parser('owner-password', parents=[cf])
    t = sub.add_parser('mail-trial', parents=[cf])
    t.add_argument('connector')
    t.add_argument('mailbox', nargs='?')
    t.add_argument('--count', type=int, default=20)
    t.add_argument('--show', action='store_true')
    t.add_argument('--clear', action='store_true')
    a = p.parse_args(argv)
    if a.cmd == 'serve':
        try:
            w = _wall(a, out)
        except PermissionError as e:
            out.write(f'permission denied: {e.filename}. Run it as root (systemd does), or point server.state_dir and '
                      f'server.secrets_dir at your own folders for a trial.\n')
            return 1
        if not w:
            return 1
        w.serve()
        return 0
    fn = {'check': cmd_check, 'status': cmd_status, 'once': cmd_once, 'secret': cmd_secret, 'connect': cmd_connect,
          'owner-password': cmd_owner_password, 'mail-trial': cmd_mail_trial}.get(a.cmd)
    if not fn:
        p.print_help(out)
        return 2
    out.flush()
    try:
        rc = fn(a, out)
    except PermissionError as e:
        out.write(f'permission denied: {e.filename}. Run it with sudo (the wall keeps its state and secrets in folders '
                  f'only root can read), or, for a trial, point server.state_dir and server.secrets_dir at your own folders.\n')
        rc = 1
    out.flush()
    return rc


if __name__ == '__main__':
    sys.exit(main())
