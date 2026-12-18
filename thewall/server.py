"""The wall's server: Python standard library only.

Listeners:
  shared  [server] listen (TCP, default 127.0.0.1:23130): the kiosk, a TV. Pages, /api/config and /data.json (counts
          only). /detail.json always answers 403 here, whatever headers a request carries.
  owner   one of: the tailscale unix socket ([privacy.tailscale] socket, mode 600, for `tailscale serve`), or the login
          port ([privacy.login] listen). /detail.json answers there, only to the owner (see gate.py).

Every connector runs in its own thread on its own interval. data.json carries `site`, the newest change time of the
page files; open pages reload themselves when it changes (a deploy), so a kiosk never needs a restart.
"""
import json
import mimetypes
import os
import socketserver
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config as C
from .connectors.base import iso
from .context import ROOT, Ctx, ensure_dir
from .gate import LoginGate, tailscale_allowed
from .local_model import LocalModel
from .secrets import SecretStore

SITE = os.environ.get('WALL_SITE') or os.path.join(ROOT, 'site')
TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8',
         '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg',
         '.webp': 'image/webp', '.ico': 'image/x-icon', '.woff2': 'font/woff2', '.json': 'application/json', '.txt': 'text/plain'}
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
       "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class Wall:
    def __init__(self, cfg, secrets=None, allow_http=False):
        self.cfg = cfg
        self.secrets = secrets or SecretStore(cfg['server']['secrets_dir'])
        model = LocalModel(cfg['local_model'], self.secrets) if cfg.get('local_model') else None
        ensure_dir(cfg['server']['state_dir'])
        self.ctx = Ctx(cfg['tz'], cfg['server']['state_dir'], self.secrets, model, allow_http)
        self.connectors = [cfg['registry'][c['type']](c['id'], c, self.ctx) for c in cfg['connectors']]
        self.results = {c.id: {'counts': None, 'detail': None} for c in self.connectors}
        self.lock = threading.Lock()
        self.login = LoginGate(cfg['privacy']['login'], self.secrets) if cfg['privacy']['gate'] == 'login' else None
        self.local = cfg.get('local_dir') or ''
        self.started = iso()

    # ---- collecting
    def collect_one(self, con):
        try:
            r = con.collect() or {}
            with self.lock:
                self.results[con.id] = {'counts': con.safe_counts(r.get('counts')), 'detail': r.get('detail')}
        except Exception as e:                      # the kind only: never a value
            con.set_status(ok=False, error=f'collector error ({type(e).__name__})', at=iso())
            self.ctx.log(f'{con.id}: collector error {type(e).__name__}')

    def loop(self, con):
        while True:
            t = time.time()
            self.collect_one(con)
            time.sleep(max(5, con.every - (time.time() - t)))

    def start(self):
        for con in self.connectors:
            threading.Thread(target=self.loop, args=(con,), daemon=True, name=f'collect-{con.id}').start()

    # ---- views
    def data(self):
        with self.lock:
            res = {k: dict(v) for k, v in self.results.items()}
        return {'ok': True, 'at': iso(), 'started': self.started, 'title': self.cfg['title'], 'site': self.site_version(),
                'connectors': {c.id: {'type': c.type, 'page': c.page, 'status': c.status(), 'counts': res[c.id]['counts']}
                               for c in self.connectors}}

    def detail(self):
        with self.lock:
            return {'at': iso(), 'detail': True,
                    'connectors': {cid: v['detail'] for cid, v in self.results.items() if v['detail'] is not None}}

    def site_version(self):
        newest = 0
        for d in (SITE, os.path.join(self.local, 'site'), os.path.join(self.local, 'pages')):
            try:
                with os.scandir(d) as it:
                    for e in it:
                        if e.is_file():
                            newest = max(newest, e.stat().st_mtime_ns)
            except OSError:
                pass
        return str(newest)

    def static_file(self, path):
        """URL path -> a file: local/site overrides site/; /local/pages/<id>.js from local/pages. None if not found."""
        path = urllib.parse.unquote(path.split('?')[0])
        if path in ('', '/'):
            path = '/index.html'
        parts = [p for p in path.split('/') if p]
        if any(p.startswith('.') or p in ('..',) or '\\' in p for p in parts):
            return None
        if parts[:2] == ['local', 'pages'] and len(parts) == 3 and parts[2].endswith('.js'):
            roots = [os.path.join(self.local, 'pages')]
            parts = parts[2:]
        else:
            roots = [os.path.join(self.local, 'site'), SITE]
        for r in roots:
            f = os.path.join(r, *parts)
            if os.path.isfile(f) and os.path.splitext(f)[1] in TYPES:
                return f
        return None

    # ---- serving
    def handler(self, mode):
        wall = self

        class H(BaseHTTPRequestHandler):
            server_version = 'the-wall'
            sys_version = ''

            def log_message(self, *a):
                pass

            def is_owner(self):
                if mode == 'tailscale':
                    return tailscale_allowed(self.headers, wall.cfg['privacy']['tailscale'])
                if mode == 'login':
                    return wall.login.allowed(self.headers)
                return False                       # the shared port: never

            def send(self, code, body, ctype='application/json', cache='no-store', extra=()):
                if isinstance(body, (dict, list)):
                    body = json.dumps(body).encode()
                elif isinstance(body, str):
                    body = body.encode()
                self.send_response(code)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', cache)
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header('X-Frame-Options', 'DENY')
                self.send_header('Content-Security-Policy', CSP)
                for k, v in extra:
                    self.send_header(k, v)
                self.end_headers()
                if self.command != 'HEAD':
                    self.wfile.write(body)

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                path = self.path.split('?')[0]
                if path == '/data.json':
                    return self.send(200, wall.data())
                if path == '/api/config':
                    return self.send(200, C.public(wall.cfg))
                if path == '/api/whoami':
                    return self.send(200, {'detail': self.is_owner(), 'gate': wall.cfg['privacy']['gate'], 'listener': mode})
                if path.rstrip('/') == '/detail.json':
                    if self.is_owner():
                        return self.send(200, wall.detail(), cache='no-store, private')
                    return self.send(403, {'error': 'forbidden'}, cache='no-store, private')
                if mode == 'login' and path == '/login':
                    return self.send(200, LOGIN_PAGE, 'text/html; charset=utf-8')
                f = wall.static_file(path)
                if not f:
                    return self.send(404, {'error': 'not found'})
                with open(f, 'rb') as fh:
                    body = fh.read()
                return self.send(200, body, TYPES.get(os.path.splitext(f)[1]) or mimetypes.guess_type(f)[0] or 'application/octet-stream',
                                 cache='no-cache')

            def do_POST(self):
                if mode != 'login' or self.path.split('?')[0] not in ('/login', '/logout'):
                    return self.send(405, {'error': 'read-only'})
                if self.path.startswith('/logout'):
                    return self.send(303, b'', 'text/plain', extra=[('Set-Cookie', wall.login.logout(self.headers)), ('Location', '/')])
                n = min(int(self.headers.get('Content-Length') or 0), 4096)
                form = urllib.parse.parse_qs(self.rfile.read(n).decode('utf-8', 'replace'))
                pw = (form.get('password') or [''])[0]
                client = (self.headers.get('X-Forwarded-For') or '').split(',')[-1].strip() or self.client_address[0]
                cookie = wall.login.login(client, pw) if pw else None
                if not cookie:
                    return self.send(303, b'', 'text/plain', extra=[('Location', '/login?failed')])
                return self.send(303, b'', 'text/plain', extra=[('Set-Cookie', cookie), ('Location', '/')])

        return H

    def serve(self):
        """Start the collectors and every listener; block."""
        self.start()
        host, port = self.cfg['server']['listen'].rsplit(':', 1)
        gate = self.cfg['privacy']['gate']
        if gate == 'tailscale':
            threading.Thread(target=self.serve_socket, daemon=True).start()
        elif gate == 'login':
            lh, lp = self.cfg['privacy']['login']['listen'].rsplit(':', 1)
            srv = ThreadingHTTPServer((lh.strip('[]'), int(lp)), self.handler('login'))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.ctx.log(f'the wall: {len(self.connectors)} connectors, shared view on {host}:{port}, details: {gate}')
        ThreadingHTTPServer((host.strip('[]'), int(port)), self.handler('shared')).serve_forever()

    def socket_server(self):
        path = self.cfg['privacy']['tailscale']['socket']
        ensure_dir(os.path.dirname(path))
        if os.path.exists(path):
            os.unlink(path)
        old = os.umask(0o177)
        try:
            srv = UnixHTTP(path, self.handler('tailscale'))
        finally:
            os.umask(old)
        os.chmod(path, 0o600)
        return srv

    def serve_socket(self):
        self.socket_server().serve_forever()


class UnixHTTP(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        req, _ = super().get_request()
        return req, ('owner-socket', 0)


LOGIN_PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in</title><link rel="stylesheet" href="/wall.css"></head><body class="login">
<main><section><div class="lead"><h1>Sign in to see details.</h1><p class="dek">Shared screens show only how many and when busy.
Your password unlocks who and what on this device.</p></div>
<form method="post" action="/login"><label>Password <input type="password" name="password" autocomplete="current-password" autofocus required></label>
<button type="submit">Sign in</button></form></section></main></body></html>"""
