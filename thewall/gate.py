"""Who may see details. Shared screens (the TCP port: a kiosk, a TV) never get them, whatever a request says.

(a) tailscale: `tailscale serve` proxies an HTTPS address on the tailnet to a unix socket that only root can open.
    tailscaled sets Tailscale-User-Login and X-Forwarded-For and overwrites any that the client sends, so on that socket
    (and nowhere else) those headers can be trusted. Details go only to a login in `logins` and, when `device_ips` is
    set, only from those device addresses (every machine of the same person shares one login; the IP list keeps a
    server or an agent machine under that login from reading details).
(b) login: a second TCP port (normally behind HTTPS: tailscale serve, Caddy) with a password. The password's scrypt
    hash is a secret (owner.login). A good password gives a random session cookie (HttpOnly, SameSite=Strict, Secure).
    Failed logins are slowed down per client address.
"""
import base64
import hashlib
import hmac
import secrets
import threading
import time

SCRYPT = {'n': 2 ** 15, 'r': 8, 'p': 1}
COOKIE = 'wall_owner'


def tailscale_allowed(headers, ts):
    login = (headers.get('Tailscale-User-Login') or '').strip().lower()
    logins = {x.strip().lower() for x in ts.get('logins') or []}
    if not login or login not in logins:
        return False
    ips = {x.strip() for x in ts.get('device_ips') or []}
    if ips:
        ip = (headers.get('X-Forwarded-For') or '').split(',')[-1].strip()
        return ip in ips
    return True


def hash_password(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode('utf-8'), salt=salt, maxmem=64 * 1024 * 1024, dklen=32, **SCRYPT)
    return f'scrypt${SCRYPT["n"]}${SCRYPT["r"]}${SCRYPT["p"]}${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}'


def check_password(pw, stored):
    try:
        kind, n, r, p, salt, h = (stored or '').split('$')
        if kind != 'scrypt':
            return False
        got = hashlib.scrypt(pw.encode('utf-8'), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             maxmem=64 * 1024 * 1024, dklen=32)
        return hmac.compare_digest(got, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


class LoginGate:
    def __init__(self, login_cfg, secrets_store):
        self.cfg = login_cfg
        self.secrets = secrets_store
        self.sessions = {}                 # token -> expiry
        self.fails = {}                    # client -> [times]
        self.lock = threading.Lock()

    def allowed(self, headers):
        tok = None
        for part in (headers.get('Cookie') or '').split(';'):
            k, _, v = part.strip().partition('=')
            if k == COOKIE:
                tok = v
        if not tok:
            return False
        with self.lock:
            exp = self.sessions.get(tok)
            if exp and exp > time.time():
                return True
            self.sessions.pop(tok, None)
        return False

    def throttled(self, client):
        with self.lock:
            t = [x for x in self.fails.get(client, []) if time.time() - x < 300]
            self.fails[client] = t
            return len(t) >= 5

    def login(self, client, password):
        """-> a Set-Cookie value, or None. Slow on purpose (scrypt)."""
        if self.throttled(client):
            return None
        stored = self.secrets.get(self.cfg.get('password_secret') or 'owner.login')
        if not stored or not check_password(password, stored):
            with self.lock:
                self.fails.setdefault(client, []).append(time.time())
            return None
        tok = secrets.token_urlsafe(32)
        hours = int(self.cfg.get('session_hours') or 720)
        with self.lock:
            self.sessions[tok] = time.time() + hours * 3600
        flags = '; HttpOnly; SameSite=Strict; Path=/' + ('; Secure' if self.cfg.get('secure_cookie', True) else '')
        return f'{COOKIE}={tok}; Max-Age={hours * 3600}{flags}'

    def logout(self, headers):
        for part in (headers.get('Cookie') or '').split(';'):
            k, _, v = part.strip().partition('=')
            if k == COOKIE:
                with self.lock:
                    self.sessions.pop(v, None)
        return f'{COOKIE}=; Max-Age=0; Path=/'
