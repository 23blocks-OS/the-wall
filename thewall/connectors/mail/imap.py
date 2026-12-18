"""IMAP with an app password, read-only by construction.

The mailbox is opened with EXAMINE (read-only) and read with UID FETCH ... BODY.PEEK[...], which does not set \\Seen.
A guard under imaplib checks every command before it goes out: only CAPABILITY, STARTTLS, LOGIN, EXAMINE, UID SEARCH,
UID FETCH (UID, FLAGS, INTERNALDATE, RFC822.SIZE and BODY.PEEK[...] only), NOOP and LOGOUT pass. Anything else
(SELECT, STORE, COPY, MOVE, EXPUNGE, APPEND, DELETE, CREATE, IDLE, a FETCH of BODY[] or RFC822) raises before a byte is
sent. TLS is always on (port 993, or STARTTLS on 143) and the certificate is always checked. The password is a secret
(default name mail.<mailbox>.password); it never appears in a log, an error or a view.
"""
import contextlib
import datetime
import email
import email.header
import email.policy
import email.utils
import imaplib
import re
import socket
import ssl
import time

from .sort import addr_of, addrs_of, delivered

IMAP_PRESETS = {'gmail': 'imap.gmail.com', 'icloud': 'imap.mail.me.com', 'yahoo': 'imap.mail.yahoo.com',
                'fastmail': 'imap.fastmail.com', 'aol': 'imap.aol.com', 'zoho': 'imap.zoho.com'}
IMAP_TIMEOUT = 30
IMAP_TEXT_BYTES = 16384
IMAP_CHUNK = 50
RE_HOST = re.compile(r'^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*$')
MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
HEADERS_WANTED = ('From', 'To', 'Cc', 'Subject', 'Date', 'List-Unsubscribe', 'List-Id', 'Precedence', 'Delivered-To',
                  'X-Original-To', 'X-Forwarded-To', 'Auto-Submitted', 'X-Auto-Response-Suppress', 'Return-Path')


class ImapError(Exception):
    """A short, fixed kind ("could not connect", "TLS failed", ...): never the server's words, never the password."""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


class ReadOnlyViolation(ImapError):
    pass


class ImapSettingsError(ImapError):
    pass


IMAP_ALLOWED = {'CAPABILITY', 'STARTTLS', 'LOGIN', 'EXAMINE', 'UID', 'NOOP', 'LOGOUT'}
IMAP_FETCH_ATOMS = {'UID', 'FLAGS', 'INTERNALDATE', 'RFC822.SIZE'}
RE_FETCH_ITEM = re.compile(r'BODY\.PEEK\[[A-Z0-9.]*\](?:<\d+\.\d+>)?|[A-Z0-9.]+', re.I)


def check_fetch_items(items):
    """Only UID, FLAGS, INTERNALDATE, RFC822.SIZE and BODY.PEEK[...]: nothing that sets \\Seen (BODY[], RFC822, ...)."""
    s = str(items or '').strip()
    if s.startswith('(') and s.endswith(')'):
        s = s[1:-1]
    toks = s.split()
    if not toks or any(not RE_FETCH_ITEM.fullmatch(t) for t in toks):
        raise ReadOnlyViolation('refused: IMAP FETCH item')
    for t in toks:
        if t.upper() not in IMAP_FETCH_ATOMS and not t.upper().startswith('BODY.PEEK['):
            raise ReadOnlyViolation('refused: IMAP FETCH item')


class _Guard:
    """Below every imaplib method: each command on the wire is checked against the allowlist. imaplib's command log
    (it keeps the LOGIN line, password included) is switched off."""

    def _command(self, name, *args):
        n = str(name).upper()
        if n not in IMAP_ALLOWED:
            raise ReadOnlyViolation(f'refused: IMAP {n}')
        if n == 'UID':
            sub = str(args[0]).upper() if args else ''
            if sub == 'FETCH':
                check_fetch_items(args[2] if len(args) > 2 else '')
            elif sub != 'SEARCH':
                raise ReadOnlyViolation(f'refused: IMAP UID {sub}')
        return super()._command(name, *args)

    def _log(self, line):
        pass

    def print_log(self):
        pass

    def _mesg(self, s, secs=None):
        pass


class GuardedIMAP4_SSL(_Guard, imaplib.IMAP4_SSL):
    pass


class GuardedIMAP4(_Guard, imaplib.IMAP4):
    pass


def quote(s):
    return '"' + str(s).replace('\\', '\\\\').replace('"', '\\"') + '"'


class ReadOnlyIMAP:
    """The only face of an IMAP connection the rest of the code sees. Anything not defined here raises."""

    def __init__(self, conn):
        object.__setattr__(self, '_c', conn)

    def __getattr__(self, name):
        raise ReadOnlyViolation(f'refused: {name}')

    def examine(self, mailbox):
        typ, dat = self._c.select(quote(mailbox), readonly=True)        # imaplib sends EXAMINE
        if typ != 'OK':
            raise ImapError('mailbox not found')
        exists = int((dat or [b'0'])[0] or 0)
        v = self._c.response('UIDVALIDITY')[1]
        n = self._c.response('UIDNEXT')[1]
        if not v or not v[0]:
            raise ImapError('server error (no UIDVALIDITY)')
        return exists, int(v[0]), (int(n[0]) if n and n[0] else None)

    def uid_search(self, *criteria):
        typ, dat = self._c.uid('SEARCH', *criteria)
        if typ != 'OK':
            raise ImapError('server error (search)')
        return sorted({int(x) for d in dat or [] if d for x in d.split()})

    def uid_fetch(self, uids, items):
        check_fetch_items(items)
        typ, dat = self._c.uid('FETCH', ','.join(str(u) for u in uids), items)
        if typ != 'OK':
            raise ImapError('server error (fetch)')
        return parse_fetch(dat)

    def logout(self):
        try:
            self._c.logout()
        except Exception:
            try:
                self._c.shutdown()
            except Exception:
                pass


def imap_settings(box):
    """From the mailbox's settings: host (a preset or a host name), user, port, security, folder, cafile."""
    name = box['name']
    host = str(box.get('host') or '').strip()
    host = IMAP_PRESETS.get(host.lower(), host)
    if not host or not RE_HOST.match(host):
        raise ImapSettingsError(f'mailbox {name}: host is missing or not a host name')
    user = str(box.get('user') or '').strip()
    if not user or not user.isascii() or any(c in user for c in '\r\n\0'):
        raise ImapSettingsError(f'mailbox {name}: user is missing or not plain text')
    sec = str(box.get('security') or 'tls').lower()
    if sec not in ('tls', 'starttls'):
        raise ImapSettingsError('IMAP security must be tls or starttls: plaintext is never used')
    try:
        port = int(box.get('port') or (993 if sec == 'tls' else 143))
    except (TypeError, ValueError):
        raise ImapSettingsError(f'mailbox {name}: port is not a number') from None
    if sec == 'starttls' and port != 143:
        raise ImapSettingsError('STARTTLS only on port 143; use tls (993) otherwise')
    if not 0 < port < 65536:
        raise ImapSettingsError(f'mailbox {name}: port is not a port')
    folder = str(box.get('folder') or 'INBOX')
    if not folder.isascii() or any(c in folder for c in '\r\n\0'):
        raise ImapSettingsError(f'mailbox {name}: folder is not plain text')
    return {'host': host, 'port': port, 'security': sec, 'user': user, 'mailbox': folder, 'cafile': box.get('cafile') or None}


def password_name(box):
    return box.get('password_secret') or f'mail.{box["name"]}.password'


def scrub(text, secret):
    """Any text that might be shown: the password, plain or IMAP-quoted, becomes ***."""
    text = str(text)
    if secret:
        for form in (secret, secret.replace('\\', '\\\\').replace('"', '\\"'), repr(secret)[1:-1]):
            if form:
                text = text.replace(form, '***')
    return text


def connect(st, password):
    """TLS (verified, TLS 1.2 or newer), then LOGIN. -> the guarded connection. Raises ImapError with a fixed kind."""
    imaplib.Debug = 0
    ctx = ssl.create_default_context(cafile=st['cafile'])
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    c = None
    try:
        if st['security'] == 'tls':
            c = GuardedIMAP4_SSL(st['host'], st['port'], ssl_context=ctx, timeout=IMAP_TIMEOUT)
        else:
            c = GuardedIMAP4(st['host'], st['port'], timeout=IMAP_TIMEOUT)
            c.debug = 0
            c.starttls(ssl_context=ctx)              # no STARTTLS offered: an error here, never a plaintext login
    except ssl.SSLError:
        kind = 'TLS failed'
    except imaplib.IMAP4.abort:
        kind = 'could not connect'
    except imaplib.IMAP4.error:
        kind = 'TLS failed'
    except (TimeoutError, socket.timeout):
        kind = 'could not connect (timed out)'
    except OSError:
        kind = 'could not connect'
    else:
        kind = None
    if kind:
        if c is not None:
            try:
                c.shutdown()
            except Exception:
                pass
        raise ImapError(kind) from None
    c.debug = 0
    try:
        c.login(quote(st['user']), password)
        kind = None
    except (imaplib.IMAP4.abort, OSError):
        kind = 'could not connect'
    except imaplib.IMAP4.error:
        kind = 'login refused: check the app password'
    except UnicodeEncodeError:
        kind = 'login refused: the password is not plain ASCII'
    if kind:
        try:
            c.shutdown()
        except Exception:
            pass
        raise ImapError(kind) from None
    return c


@contextlib.contextmanager
def session(box, password):
    """One connection: connect, LOGIN, EXAMINE; yields (ReadOnlyIMAP, settings, exists, uidvalidity, uidnext); LOGOUT."""
    st = imap_settings(box)
    if not password:
        raise ImapError('not connected')
    ro = ReadOnlyIMAP(connect(st, password))
    try:
        try:
            exists, validity, uidnext = ro.examine(st['mailbox'])
            yield ro, st, exists, validity, uidnext
        except ImapError:
            raise
        except (imaplib.IMAP4.abort, OSError):
            raise ImapError('connection lost') from None
        except imaplib.IMAP4.error:
            raise ImapError('server error') from None
    finally:
        ro.logout()


def imap_date(ts):
    d = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).date()
    return f'{d.day}-{MONTHS[d.month - 1]}-{d.year}'


def parse_internaldate(s):
    m = re.match(r'\s*(\d{1,2})-([A-Za-z]{3})-(\d{4}) (\d\d):(\d\d):(\d\d) ([+-])(\d\d)(\d\d)', s or '')
    if not m or m.group(2).title() not in MONTHS:
        return None
    off = (int(m.group(8)) * 60 + int(m.group(9))) * (1 if m.group(7) == '+' else -1)
    tz = datetime.timezone(datetime.timedelta(minutes=off))
    return datetime.datetime(int(m.group(3)), MONTHS.index(m.group(2).title()) + 1, int(m.group(1)), int(m.group(4)),
                             int(m.group(5)), int(m.group(6)), tzinfo=tz).timestamp()


def _fetch_attrs(rec, text):
    m = re.search(r'\bUID (\d+)', text, re.I)
    if m:
        rec['uid'] = int(m.group(1))
    m = re.search(r'\bFLAGS \(([^)]*)\)', text, re.I)
    if m:
        rec['flags'] = {f.lower() for f in m.group(1).split()}
    m = re.search(r'\bINTERNALDATE "([^"]+)"', text, re.I)
    if m:
        rec['internaldate'] = m.group(1)


def parse_fetch(dat):
    """imaplib's FETCH answer -> [{uid, flags, internaldate, parts}]."""
    out, cur = [], None
    for item in dat or []:
        if item is None:
            continue
        pre, lit = (item[0], item[1]) if isinstance(item, tuple) else (item, None)
        pre = pre.decode('ascii', 'replace') if isinstance(pre, bytes) else str(pre)
        if re.match(r'\d+ \(', pre):
            cur = {'parts': {}}
            out.append(cur)
        if cur is None:
            continue
        _fetch_attrs(cur, pre)
        if lit is not None:
            m = re.search(r'BODY\[([A-Z0-9.]*)\](?:<\d+>)?\s*\{\d+\}\s*$', pre, re.I)
            if m:
                cur['parts'][m.group(1).upper()] = lit
    return [r for r in out if 'uid' in r]


def _dec(raw):
    raw = str(raw)
    try:
        raw = raw.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace')
    except UnicodeError:
        pass
    try:
        parts = email.header.decode_header(raw)
    except Exception:
        return raw
    out = []
    for b, cs in parts:
        if isinstance(b, str):
            out.append(b)
            continue
        for c in (cs, 'utf-8', 'latin-1'):
            try:
                out.append(b.decode(c or 'ascii'))
                break
            except (LookupError, UnicodeDecodeError):
                continue
    return ''.join(out)


def _headers(msg, name):
    vals = []
    for k, raw in msg.raw_items():
        if k.lower() != name:
            continue
        try:
            v = str(msg.policy.header_fetch_parse(k, raw))
        except Exception:
            v = _dec(raw)
        if any('\udc80' <= ch <= '\udcff' for ch in v):
            v = _dec(raw)
        vals.append(' '.join(v.split()))
    return vals


def _part_text(part):
    try:
        t = part.get_content()
        if isinstance(t, str):
            return t
    except Exception:
        pass
    try:
        b = part.get_payload(decode=True) or b''
    except Exception:
        return ''
    cs = part.get_content_charset() or 'utf-8'
    try:
        return b.decode(cs, 'replace')
    except LookupError:
        return b.decode('utf-8', 'replace')


def message_text(msg):
    """-> (text, is_html): text/plain first, else HTML."""
    try:
        part = msg.get_body(preferencelist=('plain', 'html'))
    except Exception:
        part = None
    if part is None:
        for p in msg.walk():
            if p.get_content_maintype() == 'text' and p.get_content_subtype() in ('plain', 'html'):
                part = p
                break
    if part is None:
        return '', False
    return _part_text(part)[:40000], part.get_content_subtype() == 'html'


def imap_norm(name, validity, rec):
    """One FETCH record -> the same message dict as Graph and Gmail, plus its body (kept in memory this round)."""
    raw = rec['parts'].get('HEADER', b'') + rec['parts'].get('TEXT', b'')
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    one = lambda k: ' '.join(_headers(msg, k))
    nm, addr = email.utils.parseaddr(one('from'))
    addr = addr.lower() if '@' in addr else addr_of(one('from'))
    ts = parse_internaldate(rec.get('internaldate'))
    if ts is None:
        try:
            ts = email.utils.parsedate_to_datetime(one('date')).timestamp()
        except Exception:
            ts = time.time()
    mid = one('message-id').strip()[:300]
    refs = (one('references') or one('in-reply-to')).split()
    flags = rec.get('flags')
    rcp = lambda k: [a.lower() for _, a in email.utils.getaddresses([one(k)]) if '@' in a] or addrs_of(one(k))
    dl, top = delivered(lambda k: _headers(msg, k))
    return {'account': name, 'id': mid or f'uid:{validity}:{rec["uid"]}', 'ref': f'{validity}:{rec["uid"]}',
            'thread': (refs[0] if refs else mid)[:300], 'ts': ts,
            'date': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(ts)),
            'from_name': ' '.join((nm or '').split()) or addr, 'from_addr': addr, 'subject': one('subject'),
            'to': rcp('to'), 'cc': rcp('cc'), 'delivered': dl, 'delivered_top': top,
            'headers': {k.lower(): ' '.join(_headers(msg, k.lower())) for k in HEADERS_WANTED if _headers(msg, k.lower())},
            'unread': None if flags is None else int('\\seen' not in flags),
            'answered': None if flags is None else int('\\answered' in flags),
            '_body': message_text(msg)}


IMAP_ITEMS = f'(UID FLAGS INTERNALDATE BODY.PEEK[HEADER] BODY.PEEK[TEXT]<0.{IMAP_TEXT_BYTES}>)'


def fetch_messages(ro, name, validity, uids, bodies):
    out = []
    for i in range(0, len(uids), IMAP_CHUNK):
        for rec in ro.uid_fetch(uids[i:i + IMAP_CHUNK], IMAP_ITEMS):
            m = imap_norm(name, validity, rec)
            bodies[(name, m['id'])] = m.pop('_body')
            m['uid'] = rec['uid']
            out.append(m)
    return sorted(out, key=lambda m: m['uid'])
