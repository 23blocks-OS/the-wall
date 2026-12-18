"""Shared test helpers: temporary folders, a config built in memory, a Wall object, a tiny file server."""
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from thewall import config as C  # noqa: E402
from thewall.secrets import SecretStore  # noqa: E402


def tmpdir(prefix='wall-'):
    # short paths: a unix socket path must stay under about 100 characters
    d = tempfile.mkdtemp(prefix=prefix, dir='/tmp' if os.path.isdir('/tmp') else None)
    return d


def raw_config(tmp, connectors=(), gate='none', pages=None, local_model=None, **privacy):
    raw = {'title': 'Test wall', 'timezone': 'America/Chicago',
           'server': {'listen': '127.0.0.1:0', 'state_dir': os.path.join(tmp, 'state'), 'secrets_dir': os.path.join(tmp, 'secrets')},
           'privacy': {'gate': gate}, 'connectors': list(connectors)}
    if pages:
        raw['pages'] = pages
    if gate == 'tailscale':
        raw['privacy']['tailscale'] = dict({'socket': os.path.join(tmp, 'o.sock'), 'logins': ['owner@example.com'],
                                            'device_ips': ['192.0.2.10']}, **privacy)
    if gate == 'login':
        raw['privacy']['login'] = dict({'listen': '127.0.0.1:1', 'secure_cookie': False}, **privacy)
    if local_model:
        raw['local_model'] = local_model
    return raw


def make_config(tmp, local_folder=None, **kw):
    lf = local_folder or os.path.join(tmp, 'local')
    os.makedirs(lf, exist_ok=True)
    cfg, errs = C.validate(raw_config(tmp, **kw), lf)
    if errs:
        raise AssertionError('config errors: ' + '; '.join(errs))
    return cfg


def make_wall(tmp, **kw):
    from thewall.server import Wall
    cfg = make_config(tmp, **kw)
    return Wall(cfg, secrets=SecretStore(cfg['server']['secrets_dir']), allow_http=True)


class FileServer:
    """Serves one body at any path (an ICS calendar). .body can change between requests."""

    def __init__(self, body=b'', status=200):
        self.body, self.status, self.hits = body, status, 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits += 1
                b = outer.body if isinstance(outer.body, bytes) else outer.body.encode()
                self.send_response(outer.status)
                self.send_header('Content-Type', 'text/calendar')
                self.send_header('Content-Length', str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def log_message(self, *a):
                pass
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.srv.server_address[1]}/cal.ics'

    def close(self):
        self.srv.shutdown()


def rm(path):
    shutil.rmtree(path, ignore_errors=True)
