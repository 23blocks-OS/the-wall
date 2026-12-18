"""HTTP for the mail connector, read-only by construction: the mail APIs get GET and nothing else. POST goes only to
the OAuth token endpoints of the configured mailboxes. Any other method or POST target raises before a byte is sent.
(The local model has its own client, thewall/local_model.py, which posts only to its one URL.)"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

MS_AUTHORITY = 'https://login.microsoftonline.com/common'
GRAPH_BASE = 'https://graph.microsoft.com/v1.0'
GOOGLE_AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
GOOGLE_TOKEN_URL = 'https://oauth2.googleapis.com/token'
GMAIL_BASE = 'https://gmail.googleapis.com/gmail/v1'


class NetError(Exception):
    def __init__(self, kind, status=None, body=b'', retry_after=None):
        super().__init__(kind)
        self.kind, self.status, self.body, self.retry_after = kind, status, body, retry_after


def endpoint(box, key):
    return {'authority': box.get('authority') or MS_AUTHORITY, 'graph_base': box.get('graph_base') or GRAPH_BASE,
            'auth_url': box.get('auth_url') or GOOGLE_AUTH_URL, 'token_url': box.get('token_url') or GOOGLE_TOKEN_URL,
            'gmail_base': box.get('gmail_base') or GMAIL_BASE}[key].rstrip('/')


def post_targets(mc):
    ok = set()
    for box in mc['boxes'].values():
        if box['provider'] == 'microsoft':
            a = endpoint(box, 'authority')
            ok |= {a + '/oauth2/v2.0/token', a + '/oauth2/v2.0/devicecode'}
        elif box['provider'] == 'gmail_api':
            ok.add(endpoint(box, 'token_url'))
    return ok


def http(mc, method, url, data=None, headers=None, timeout=30):
    """-> (status, body bytes). Raises NetError with a short kind, never the URL or a token."""
    if method not in ('GET', 'POST'):
        raise NetError('refused: only GET and POST')
    if method == 'POST' and url.split('?')[0] not in post_targets(mc):
        raise NetError('refused: POST outside the sign-in token endpoints')
    if data is not None and not isinstance(data, bytes):
        data = data.encode()
    req = urllib.request.Request(url, data=data, method=method,
                                 headers=dict({'User-Agent': 'the-wall-mail/1'}, **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(30_000_000)
    except urllib.error.HTTPError as e:
        body = b''
        try:
            body = e.read(200_000)
        except Exception:
            pass
        ra = e.headers.get('Retry-After') if e.headers else None
        raise NetError(f'HTTP {e.code}', e.code, body, int(ra) if ra and ra.isdigit() else None)
    except TimeoutError:
        raise NetError('timed out')
    except urllib.error.URLError as e:
        raise NetError('timed out' if isinstance(e.reason, TimeoutError) else 'could not connect')
    except OSError as e:
        raise NetError(type(e).__name__)


def form_post(mc, url, fields):
    return http(mc, 'POST', url, urllib.parse.urlencode(fields), {'Content-Type': 'application/x-www-form-urlencoded'})


def oauth_error(e):
    """The OAuth error code from a token endpoint's answer, cleaned to [a-z_] (it never carries a token)."""
    try:
        code = json.loads(e.body or b'{}').get('error') or ''
    except Exception:
        code = ''
    return re.sub(r'[^a-z_]', '', str(code).lower())[:40]
