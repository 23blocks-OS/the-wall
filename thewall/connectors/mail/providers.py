"""Microsoft Graph (device code sign-in, delegated Mail.Read + offline_access, public client, no client secret) and
the Gmail API (gmail.readonly, a Desktop OAuth client, loopback sign-in with PKCE). Both read with GET only.

Tokens are secrets (default name mail.<mailbox>.token), written root 600 and rotated as the provider returns them."""
import base64
import collections
import hashlib
import html
import json
import re
import secrets
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

from .net import NetError, endpoint, form_post, http, oauth_error
from .sort import addr_of, addrs_of, delivered, name_of

MS_SCOPE = 'https://graph.microsoft.com/Mail.Read offline_access openid profile'
GOOGLE_SCOPE = 'https://www.googleapis.com/auth/gmail.readonly'
GRAPH_SELECT = 'id,receivedDateTime,from,subject,toRecipients,ccRecipients,internetMessageHeaders,conversationId,isRead'
HEADERS_WANTED = ('From', 'To', 'Cc', 'Subject', 'Date', 'List-Unsubscribe', 'List-Id', 'Precedence', 'Delivered-To',
                  'X-Original-To', 'X-Forwarded-To', 'Auto-Submitted', 'X-Auto-Response-Suppress', 'Return-Path')


class AuthError(Exception):
    pass


def iso(ts):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(ts))


def parse_iso(s):
    import datetime
    return datetime.datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()


def token_name(box):
    return box.get('token_secret') or f'mail.{box["name"]}.token'


def load_token(mc, name):
    return mc['secrets'].get_json(token_name(mc['boxes'][name]))


def save_token(mc, name, tok):
    mc['secrets'].set_json(token_name(mc['boxes'][name]), tok)


def _jwt_claims(tok):
    try:
        p = tok.split('.')[1]
        return json.loads(base64.urlsafe_b64decode(p + '=' * (-len(p) % 4)))
    except Exception:
        return {}


def store_grant(mc, name, old, grant, address=None):
    box = mc['boxes'][name]
    tok = dict(old or {})
    tok.update(provider=box['provider'], access_token=grant['access_token'],
               expires_at=time.time() + int(grant.get('expires_in') or 3600), refreshed_at=iso(time.time()))
    if grant.get('refresh_token'):
        tok['refresh_token'] = grant['refresh_token']
    if address:
        tok['address'] = address.lower()
    save_token(mc, name, tok)
    return tok


def client_secret(mc, box):
    return mc['secrets'].get(box.get('client_secret_secret') or f'mail.{box["name"]}.client_secret')


def access_token(mc, name):
    box = mc['boxes'][name]
    tok = load_token(mc, name)
    if not tok or not tok.get('refresh_token'):
        raise AuthError('not connected')
    if tok.get('access_token') and tok.get('expires_at', 0) - 120 > time.time():
        return tok
    if box['provider'] == 'microsoft':
        url = endpoint(box, 'authority') + '/oauth2/v2.0/token'
        fields = {'client_id': box.get('client_id', ''), 'grant_type': 'refresh_token',
                  'refresh_token': tok['refresh_token'], 'scope': MS_SCOPE}
    else:
        url = endpoint(box, 'token_url')
        fields = {'client_id': box.get('client_id', ''), 'client_secret': client_secret(mc, box) or '',
                  'grant_type': 'refresh_token', 'refresh_token': tok['refresh_token']}
    try:
        _, body = form_post(mc, url, fields)
    except NetError as e:
        code = oauth_error(e)
        if code in ('invalid_grant', 'interaction_required', 'invalid_client', 'unauthorized_client'):
            raise AuthError(f'sign-in no longer valid ({code}): run wall connect again for {name}')
        raise AuthError(f'token refresh failed ({e.kind})')
    return store_grant(mc, name, tok, json.loads(body))


def api_get(mc, name, url, headers=None):
    tok = access_token(mc, name)
    h = {'Authorization': 'Bearer ' + tok['access_token'], 'Accept': 'application/json'}
    h.update(headers or {})
    try:
        _, body = http(mc, 'GET', url, headers=h)
    except NetError as e:
        if e.status != 401:
            raise
        tok['expires_at'] = 0                       # an access token revoked early: one refresh, one more try
        save_token(mc, name, tok)
        tok = access_token(mc, name)
        h['Authorization'] = 'Bearer ' + tok['access_token']
        _, body = http(mc, 'GET', url, headers=h)
    return json.loads(body)


# ---------------------------------------------------------------- sign-in (prints status lines only)

def signin_microsoft(mc, name, out, sleep=time.sleep):
    box = mc['boxes'][name]
    cid = box.get('client_id')
    if not cid:
        out.write(f'{name}: set client_id for this mailbox in wall.toml (see docs/connect-mail.md)\n')
        return 1
    base = endpoint(box, 'authority')
    try:
        _, body = form_post(mc, base + '/oauth2/v2.0/devicecode', {'client_id': cid, 'scope': MS_SCOPE})
    except NetError as e:
        out.write(f'{name}: could not start the sign-in: {e.kind} {oauth_error(e)}\n')
        return 1
    dc = json.loads(body)
    out.write(f'{name}: open {dc.get("verification_uri")} on any device and enter the code {dc.get("user_code")}\n')
    out.write('Sign in with this mailbox. Waiting')
    out.flush()
    interval, deadline = int(dc.get('interval') or 5), time.time() + int(dc.get('expires_in') or 900)
    while time.time() < deadline:
        sleep(interval)
        try:
            _, body = form_post(mc, base + '/oauth2/v2.0/token', {
                'client_id': cid, 'grant_type': 'urn:ietf:params:oauth:grant-type:device_code', 'device_code': dc['device_code']})
        except NetError as e:
            code = oauth_error(e)
            if code == 'authorization_pending':
                out.write('.')
                out.flush()
                continue
            if code == 'slow_down':
                interval += 5
                continue
            out.write(f'\n{name}: sign-in failed: {code or e.kind}\n')
            return 1
        grant = json.loads(body)
        claims = _jwt_claims(grant.get('id_token') or '')
        addr = box.get('address') or claims.get('email') or claims.get('preferred_username') or ''
        store_grant(mc, name, {}, grant, addr)
        out.write(f'\nok: {name} connected' + (f' as {addr.lower()}' if addr else '') + '\n')
        return 0
    out.write(f'\n{name}: the code expired: run the sign-in again\n')
    return 1


def signin_google(mc, name, out, wait_s=600):
    box = mc['boxes'][name]
    cid, csec = box.get('client_id'), client_secret(mc, box)
    if not cid or not csec:
        out.write(f'{name}: needs client_id in wall.toml and the client secret loaded with '
                  f'`wall secret set {box.get("client_secret_secret") or "mail." + name + ".client_secret"}`\n')
        return 1
    port = int(box.get('signin_port') or 8765)
    redirect = f'http://127.0.0.1:{port}/'
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    state = secrets.token_urlsafe(24)
    auth = endpoint(box, 'auth_url') + '?' + urllib.parse.urlencode({
        'client_id': cid, 'redirect_uri': redirect, 'response_type': 'code', 'scope': GOOGLE_SCOPE,
        'access_type': 'offline', 'prompt': 'consent', 'state': state,
        'code_challenge': challenge, 'code_challenge_method': 'S256'})
    result = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path == '/start':
                self.send_response(302)
                self.send_header('Location', auth)
                self.end_headers()
                return
            if u.path != '/' or not ({'code', 'error', 'state'} & set(q)):
                self.send_response(404)
                self.end_headers()
                return
            if q.get('state', [''])[0] != state:
                msg, ok = 'This answer is not from this sign-in. Open the first link again.', False
            elif 'code' not in q:
                msg, ok = 'Google did not give access (' + re.sub(r'[^a-z_]', '', q.get('error', ['?'])[0]) + ').', False
                result['error'] = msg
            else:
                result['code'] = q['code'][0]
                msg, ok = 'Done. You can close this tab; the terminal says the rest.', True
            body = f'<!DOCTYPE html><meta charset=utf-8><title>The Wall</title><p style="font:18px system-ui;margin:3em">{html.escape(msg)}</p>'.encode()
            self.send_response(200 if ok else 400)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(('127.0.0.1', port), Handler)
    srv.timeout = 1
    out.write(f'{name}: if this machine has no browser, open a tunnel from your computer first:\n'
              f'  ssh -N -L {port}:127.0.0.1:{port} <this machine>\n'
              f'then open http://127.0.0.1:{port}/start in a browser and sign in with this mailbox. Waiting...\n')
    out.flush()
    deadline = time.time() + wait_s
    while time.time() < deadline and 'code' not in result and 'error' not in result:
        srv.handle_request()
    srv.server_close()
    if 'code' not in result:
        out.write(f'{name}: {result.get("error") or "timed out: run the sign-in again"}\n')
        return 1
    try:
        _, body = form_post(mc, endpoint(box, 'token_url'), {
            'client_id': cid, 'client_secret': csec, 'code': result['code'], 'code_verifier': verifier,
            'grant_type': 'authorization_code', 'redirect_uri': redirect})
    except NetError as e:
        out.write(f'{name}: sign-in failed: {oauth_error(e) or e.kind}\n')
        return 1
    grant = json.loads(body)
    if not grant.get('refresh_token'):
        out.write(f'{name}: Google gave no refresh token: remove the app at myaccount.google.com/permissions and sign in again\n')
        return 1
    tok = store_grant(mc, name, {}, grant)
    addr = box.get('address') or ''
    if not addr:
        try:
            _, b = http(mc, 'GET', endpoint(box, 'gmail_base') + '/users/me/profile',
                        headers={'Authorization': 'Bearer ' + tok['access_token']})
            addr = json.loads(b).get('emailAddress') or ''
        except NetError:
            addr = ''
    if addr:
        tok['address'] = addr.lower()
        save_token(mc, name, tok)
    out.write(f'ok: {name} connected' + (f' as {addr.lower()}' if addr else '') + '\n')
    return 0


# ---------------------------------------------------------------- reading (GET only)

def _q(params):
    return '&'.join(f'{k}={urllib.parse.quote(str(v), safe=",:()")}' for k, v in params.items())


def graph_norm(name, m):
    hdr = collections.defaultdict(list)
    for h in m.get('internetMessageHeaders') or []:
        hdr[(h.get('name') or '').lower()].append(h.get('value') or '')
    fr = (m.get('from') or {}).get('emailAddress') or {}
    rcp = lambda k: [((r.get('emailAddress') or {}).get('address') or '').lower() for r in m.get(k) or []]
    ts = parse_iso(m['receivedDateTime'])
    dl, top = delivered(lambda k: hdr.get(k, []))
    return {'account': name, 'id': m['id'], 'thread': m.get('conversationId') or '', 'ts': ts, 'date': iso(ts),
            'from_name': ' '.join((fr.get('name') or '').split()), 'from_addr': (fr.get('address') or '').lower(),
            'subject': ' '.join((m.get('subject') or '').split()), 'to': rcp('toRecipients'), 'cc': rcp('ccRecipients'),
            'delivered': dl, 'delivered_top': top, 'headers': {k: ' '.join(v) for k, v in hdr.items()},
            'unread': (0 if m['isRead'] else 1) if 'isRead' in m else None, 'answered': None}


def graph_list(mc, name, since_ts=None, newest=None):
    box = mc['boxes'][name]
    base = endpoint(box, 'graph_base') + '/me/mailFolders/inbox/messages'
    if newest:
        url = base + '?' + _q({'$select': GRAPH_SELECT, '$orderby': 'receivedDateTime desc', '$top': newest})
    else:
        url = base + '?' + _q({'$select': GRAPH_SELECT, '$filter': f'receivedDateTime ge {iso(since_ts)}',
                               '$orderby': 'receivedDateTime asc', '$top': 50})
    out, cap = [], newest or mc['max_per_round']
    while url and len(out) < cap:
        d = api_get(mc, name, url)
        out += [graph_norm(name, m) for m in d.get('value') or [] if m.get('id') and m.get('receivedDateTime')]
        url = None if newest else d.get('@odata.nextLink')
    return out[:cap]


def graph_body(mc, name, mid):
    box = mc['boxes'][name]
    url = endpoint(box, 'graph_base') + '/me/messages/' + urllib.parse.quote(mid, safe='') + '?' + _q({'$select': 'body'})
    d = api_get(mc, name, url, {'Prefer': 'outlook.body-content-type="text"'})
    b = d.get('body') or {}
    return b.get('content') or '', (b.get('contentType') or 'text').lower() == 'html'


def gmail_norm(name, m):
    hdr = collections.defaultdict(list)
    for h in (m.get('payload') or {}).get('headers') or []:
        hdr[(h.get('name') or '').lower()].append(h.get('value') or '')
    one = lambda k: ' '.join(hdr.get(k, []))
    ts = int(m.get('internalDate') or 0) / 1000
    dl, top = delivered(lambda k: hdr.get(k, []))
    return {'account': name, 'id': m['id'], 'thread': m.get('threadId') or '', 'ts': ts, 'date': iso(ts),
            'from_name': name_of(one('from')), 'from_addr': addr_of(one('from')), 'subject': ' '.join(one('subject').split()),
            'to': addrs_of(one('to')), 'cc': addrs_of(one('cc')), 'delivered': dl, 'delivered_top': top,
            'headers': {k: ' '.join(v) for k, v in hdr.items()},
            'unread': (1 if 'UNREAD' in m['labelIds'] else 0) if 'labelIds' in m else None, 'answered': None}


def gmail_list(mc, name, since_ts=None, newest=None):
    box = mc['boxes'][name]
    base = endpoint(box, 'gmail_base') + '/users/me/messages'
    if newest:
        q = 'in:inbox'
    elif since_ts is None:
        q = f'in:inbox newer_than:{mc["first_days"]}d'
    else:
        q = f'in:inbox after:{int(since_ts) - 120}'
    ids, token, cap = [], None, newest or mc['max_per_round']
    while len(ids) < cap:
        p = {'q': q, 'maxResults': min(100, cap)}
        if token:
            p['pageToken'] = token
        d = api_get(mc, name, base + '?' + urllib.parse.urlencode(p))
        ids += [x['id'] for x in d.get('messages') or [] if x.get('id')]
        token = d.get('nextPageToken')
        if not token or newest:
            break
    out = []
    for mid in ids[:cap]:
        url = base + '/' + urllib.parse.quote(mid, safe='') + '?' + urllib.parse.urlencode(
            [('format', 'metadata')] + [('metadataHeaders', h) for h in HEADERS_WANTED])
        out.append(gmail_norm(name, api_get(mc, name, url)))
    if since_ts is not None and not newest:
        out = [m for m in out if m['ts'] >= since_ts - 1]
    return sorted(out, key=lambda m: m['ts'])


def _b64(s):
    return base64.urlsafe_b64decode((s or '') + '=' * (-len(s or '') % 4)).decode('utf-8', 'replace')


def gmail_body(mc, name, mid):
    box = mc['boxes'][name]
    d = api_get(mc, name, endpoint(box, 'gmail_base') + '/users/me/messages/' + urllib.parse.quote(mid, safe='') + '?format=full')
    plain, htm = [], []

    def walk(p):
        mt = (p.get('mimeType') or '').lower()
        data = (p.get('body') or {}).get('data')
        if data and mt == 'text/plain':
            plain.append(_b64(data))
        elif data and mt == 'text/html':
            htm.append(_b64(data))
        for c in p.get('parts') or []:
            walk(c)
    walk(d.get('payload') or {})
    return ('\n'.join(plain), False) if plain else ('\n'.join(htm), True)


def read_state(mc, db, name):
    """Which recent messages are still unread (GET only). -> {id: (unread, None)}"""
    box = mc['boxes'][name]
    since = time.time() - mc['view_hours'] * 3600
    ids = {r[0] for r in db.execute('SELECT id FROM messages WHERE account=? AND ts>=?', (name, since))}
    if not ids:
        return {}
    out = {}
    if box['provider'] == 'microsoft':
        url = endpoint(box, 'graph_base') + '/me/mailFolders/inbox/messages?' + _q(
            {'$select': 'id,isRead', '$filter': f'receivedDateTime ge {iso(since)}', '$top': 100})
        for _ in range(10):
            d = api_get(mc, name, url)
            for m in d.get('value') or []:
                if m.get('id') in ids and 'isRead' in m:
                    out[m['id']] = (0 if m['isRead'] else 1, None)
            url = d.get('@odata.nextLink')
            if not url:
                break
    elif box['provider'] == 'gmail_api':
        base = endpoint(box, 'gmail_base') + '/users/me/messages'
        unread, token = set(), None
        for _ in range(10):
            p = {'q': f'in:inbox is:unread after:{int(since) - 120}', 'maxResults': 100}
            if token:
                p['pageToken'] = token
            d = api_get(mc, name, base + '?' + urllib.parse.urlencode(p))
            unread |= {x['id'] for x in d.get('messages') or [] if x.get('id')}
            token = d.get('nextPageToken')
            if not token:
                break
        out = {i: (1 if i in unread else 0, None) for i in ids}
    return out
