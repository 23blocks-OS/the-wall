"""A small fake IMAP4rev1 server on a real socket, over TLS (implicit, or STARTTLS on a plain listener).

Enough of the protocol for the mail connector: CAPABILITY, STARTTLS, LOGIN, EXAMINE/SELECT, UID SEARCH (ALL, SINCE,
UID a:b, sequence sets), UID FETCH (UID, FLAGS, INTERNALDATE, RFC822.SIZE, BODY[...] and BODY.PEEK[...] with partials),
NOOP, LOGOUT. It is strict on purpose: a FETCH of BODY[...] without PEEK sets \\Seen even in EXAMINE, and STORE, COPY,
MOVE and EXPUNGE do what a real server does, so a test sees any write. Every command name is recorded.
Nothing here touches real mail.
"""
import datetime, os, re, socket, ssl, subprocess, threading

MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


def make_cert(folder):
    """A self-signed certificate for 127.0.0.1 (openssl). -> (certfile, keyfile)"""
    cert, key = os.path.join(folder, 'cert.pem'), os.path.join(folder, 'key.pem')
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', cert, '-days', '2',
                    '-subj', '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1,DNS:localhost'],
                   check=True, capture_output=True)
    return cert, key


class Message:
    def __init__(self, uid, raw, ts, flags=()):
        self.uid, self.raw, self.ts, self.flags = uid, raw, ts, set(flags)

    def internaldate(self):
        d = datetime.datetime.fromtimestamp(self.ts, datetime.timezone.utc)
        return f'{d.day:02d}-{MONTHS[d.month - 1]}-{d.year} {d:%H:%M:%S} +0000'

    def header(self):
        i = self.raw.find(b'\r\n\r\n')
        return self.raw if i < 0 else self.raw[:i + 4]

    def text(self):
        i = self.raw.find(b'\r\n\r\n')
        return b'' if i < 0 else self.raw[i + 4:]


def _tokens(s):
    """IMAP arguments: quoted strings (with \\ escapes), parenthesized lists (kept whole) and atoms."""
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == ' ':
            i += 1
        elif c == '"':
            j, buf = i + 1, ''
            while j < len(s) and s[j] != '"':
                if s[j] == '\\' and j + 1 < len(s):
                    j += 1
                buf += s[j]
                j += 1
            out.append(buf)
            i = j + 1
        elif c == '(':
            depth, j = 0, i
            while j < len(s):
                depth += {'(': 1, ')': -1}.get(s[j], 0)
                j += 1
                if depth == 0:
                    break
            out.append(s[i:j])
            i = j
        else:
            j = s.find(' ', i)
            j = len(s) if j < 0 else j
            out.append(s[i:j])
            i = j
    return out


class FakeIMAP:
    def __init__(self, certfile, keyfile, user='owner@example.com', password='app-pass-1234', mode='tls',
                 echo_password=False, uidvalidity=1000):
        self.user, self.password, self.mode, self.echo = user, password, mode, echo_password
        self.uidvalidity = uidvalidity
        self.messages = []
        self.next_uid = 1
        self.commands = []                     # command names, as sent (UID FETCH -> 'UID FETCH')
        self.fetch_items = []                  # the item lists of every FETCH
        self.logins = []                       # (user, ok)
        self.lock = threading.Lock()
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(certfile, keyfile)
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.running = True
        threading.Thread(target=self._accept, daemon=True).start()

    # ------------------------------------------------------------ the mailbox, for the tests
    def add(self, raw, ts, flags=()):
        with self.lock:
            m = Message(self.next_uid, raw, ts, flags)
            self.next_uid += 1
            self.messages.append(m)
            return m

    def renumber(self, uidvalidity):
        """What a server does when it rebuilds the mailbox: new UIDVALIDITY, new UIDs, same messages."""
        with self.lock:
            self.uidvalidity = uidvalidity
            for i, m in enumerate(self.messages):
                m.uid = 500 + i
            self.next_uid = 500 + len(self.messages)

    def flags(self):
        with self.lock:
            return {m.uid: frozenset(m.flags) for m in self.messages}

    def close(self):
        self.running = False
        try:
            self.sock.close()
        except OSError:
            pass

    # ------------------------------------------------------------ the protocol
    def _accept(self):
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            if self.mode == 'tls':
                conn = self.ctx.wrap_socket(conn, server_side=True)
            Session(self, conn).run()
        except (OSError, ssl.SSLError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


class Session:
    def __init__(self, srv, conn):
        self.srv, self.conn = srv, conn
        self.f = conn.makefile('rb')
        self.authed = False
        self.selected = False
        self.readonly = True
        self.tls = srv.mode == 'tls'

    def send(self, b):
        self.conn.sendall(b if isinstance(b, bytes) else b.encode())

    def caps(self):
        c = 'IMAP4rev1 AUTH=PLAIN UIDPLUS'
        if not self.tls:
            c += ' STARTTLS LOGINDISABLED'
        return c

    def run(self):
        self.send(f'* OK [CAPABILITY {self.caps()}] fake ready\r\n')
        while True:
            line = self.f.readline()
            if not line:
                return
            line = line.decode('utf-8', 'replace').rstrip('\r\n')
            parts = line.split(' ', 2)
            if len(parts) < 2:
                continue
            tag, cmd, rest = parts[0], parts[1].upper(), (parts[2] if len(parts) > 2 else '')
            if cmd == 'UID':
                sub, _, rest = rest.partition(' ')
                cmd = 'UID ' + sub.upper()
            with self.srv.lock:
                self.srv.commands.append(cmd)
            if not self.handle(tag, cmd, rest):
                return

    def handle(self, tag, cmd, rest):
        s = self.srv
        if cmd == 'CAPABILITY':
            self.send(f'* CAPABILITY {self.caps()}\r\n{tag} OK done\r\n')
        elif cmd == 'NOOP':
            self.send(f'{tag} OK noop\r\n')
        elif cmd == 'LOGOUT':
            self.send(f'* BYE bye\r\n{tag} OK logout\r\n')
            return False
        elif cmd == 'STARTTLS':
            if self.tls:
                self.send(f'{tag} BAD already\r\n')
                return True
            self.send(f'{tag} OK begin TLS\r\n')
            self.conn = s.ctx.wrap_socket(self.conn, server_side=True)
            self.f = self.conn.makefile('rb')
            self.tls = True
        elif cmd == 'LOGIN':
            args = _tokens(rest)
            if not self.tls:
                self.send(f'{tag} NO [PRIVACYREQUIRED] no plaintext login\r\n')
                return True
            ok = len(args) == 2 and args[0] == s.user and args[1] == s.password
            s.logins.append((args[0] if args else '', ok))
            if ok:
                self.authed = True
                self.send(f'{tag} OK [CAPABILITY {self.caps()}] logged in\r\n')
            else:
                extra = f' (you sent {args[1] if len(args) > 1 else ""})' if s.echo else ''
                self.send(f'{tag} NO [AUTHENTICATIONFAILED] Invalid credentials{extra}\r\n')
        elif not self.authed:
            self.send(f'{tag} BAD log in first\r\n')
        elif cmd in ('EXAMINE', 'SELECT'):
            box = (_tokens(rest) or [''])[0]
            if box.upper() != 'INBOX':
                self.send(f'{tag} NO [NONEXISTENT] no such mailbox\r\n')
                return True
            self.selected, self.readonly = True, cmd == 'EXAMINE'
            with s.lock:
                n = len(s.messages)
                uv, un = s.uidvalidity, s.next_uid
            self.send(f'* FLAGS (\\Answered \\Flagged \\Deleted \\Seen \\Draft)\r\n* {n} EXISTS\r\n* 0 RECENT\r\n'
                      f'* OK [UIDVALIDITY {uv}] UIDs valid\r\n* OK [UIDNEXT {un}] next\r\n'
                      f'{tag} OK [{"READ-ONLY" if self.readonly else "READ-WRITE"}] {cmd} completed\r\n')
        elif not self.selected:
            self.send(f'{tag} BAD select first\r\n')
        elif cmd == 'UID SEARCH':
            uids = self.search(rest)
            self.send(f'* SEARCH {" ".join(map(str, uids))}\r\n{tag} OK search\r\n'.replace('SEARCH \r\n', 'SEARCH\r\n'))
        elif cmd in ('UID FETCH', 'FETCH'):
            args = _tokens(rest)
            with s.lock:
                s.fetch_items.append(args[1] if len(args) > 1 else '')
            self.fetch(tag, args[0], args[1] if len(args) > 1 else '', uid=cmd == 'UID FETCH')
        elif cmd in ('UID STORE', 'STORE'):
            args = _tokens(rest)
            with s.lock:
                for i, m in enumerate(s.messages):
                    key = m.uid if cmd == 'UID STORE' else i + 1
                    if key in self.set_(args[0]):
                        fl = set(args[2].strip('()').split())
                        if args[1].upper().startswith('+'):
                            m.flags |= fl
                        elif args[1].upper().startswith('-'):
                            m.flags -= fl
                        else:
                            m.flags = fl
            self.send(f'{tag} OK store\r\n')
        elif cmd in ('EXPUNGE', 'UID EXPUNGE'):
            with s.lock:
                s.messages = [m for m in s.messages if '\\Deleted' not in m.flags]
            self.send(f'{tag} OK expunge\r\n')
        else:                                                                # COPY, MOVE, APPEND, ...: accepted, recorded
            self.send(f'{tag} OK {cmd.lower()}\r\n')
        return True

    def set_(self, spec, top=None):
        with_top = top if top is not None else max([m.uid for m in self.srv.messages] + [0])
        out = set()
        for part in spec.split(','):
            if ':' in part:
                a, b = part.split(':')
                a = with_top if a == '*' else int(a)
                b = with_top if b == '*' else int(b)
                out |= set(range(min(a, b), max(a, b) + 1))
            elif part == '*':
                out.add(with_top)
            elif part.isdigit():
                out.add(int(part))
        return out

    def search(self, rest):
        toks = _tokens(rest)
        with self.srv.lock:
            msgs = list(self.srv.messages)
        sel = msgs
        i = 0
        while i < len(toks):
            t = toks[i].upper()
            if t == 'ALL':
                i += 1
            elif t == 'SINCE':
                d, mon, y = toks[i + 1].split('-')
                day = datetime.date(int(y), MONTHS.index(mon.title()) + 1, int(d))
                sel = [m for m in sel if datetime.datetime.fromtimestamp(m.ts, datetime.timezone.utc).date() >= day]
                i += 2
            elif t == 'UID':
                want = self.set_(toks[i + 1])
                hit = [m for m in sel if m.uid in want]
                if not hit and toks[i + 1].endswith(':*') and sel:          # RFC 3501: n:* always matches the last
                    hit = [max(sel, key=lambda m: m.uid)]
                sel = hit
                i += 2
            elif re.fullmatch(r'[\d:*,]+', t):                               # a sequence set
                want = self.set_(t, top=len(msgs))
                sel = [m for n, m in enumerate(msgs, 1) if n in want and m in sel]
                i += 1
            else:
                i += 1
        return sorted(m.uid for m in sel)

    def fetch(self, tag, spec, items, uid):
        s = self.srv
        items_u = items.strip('()')
        wanted = re.findall(r'BODY(?:\.PEEK)?\[[^\]]*\](?:<\d+\.\d+>)?|[A-Z0-9.]+', items_u, re.I)
        with s.lock:
            msgs = list(s.messages)
        keys = self.set_(spec) if uid else self.set_(spec, top=len(msgs))
        for n, m in enumerate(msgs, 1):
            if (m.uid if uid else n) not in keys:
                continue
            out = [b'* %d FETCH (' % n]
            attrs = [f'UID {m.uid}'] if uid else []
            lits = []
            for w in wanted:
                wu = w.upper()
                if wu == 'UID':
                    if not uid:
                        attrs.append(f'UID {m.uid}')
                elif wu == 'FLAGS':
                    pass
                elif wu == 'INTERNALDATE':
                    attrs.append(f'INTERNALDATE "{m.internaldate()}"')
                elif wu == 'RFC822.SIZE':
                    attrs.append(f'RFC822.SIZE {len(m.raw)}')
                elif wu.startswith('BODY'):
                    peek = '.PEEK' in wu
                    sec = re.search(r'\[([^\]]*)\]', wu).group(1)
                    data = {'': m.raw, 'HEADER': m.header(), 'TEXT': m.text()}.get(sec, m.raw)
                    part = re.search(r'<(\d+)\.(\d+)>', wu)
                    label = f'BODY[{sec}]'
                    if part:
                        o, ln = int(part.group(1)), int(part.group(2))
                        data, label = data[o:o + ln], f'BODY[{sec}]<{o}>'
                    if not peek:
                        with s.lock:
                            m.flags.add('\\Seen')                            # strict: even under EXAMINE
                    lits.append((label, data))
            if any(w.upper() == 'FLAGS' for w in wanted):
                attrs.append(f'FLAGS ({" ".join(sorted(m.flags))})')
            out.append(' '.join(attrs).encode())
            for label, data in lits:
                out.append(f' {label} {{{len(data)}}}\r\n'.encode() + data)
            out.append(b')\r\n')
            self.send(b''.join(out))
        self.send(f'{tag} OK fetch\r\n')
