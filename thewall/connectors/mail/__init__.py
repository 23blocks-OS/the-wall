"""Mail: reads inboxes READ-ONLY and says what needs the owner, important mail first.

Mailboxes (any number, each with a short name):
  provider = "imap"       Gmail, iCloud, Yahoo, Fastmail, a company server, with an app password (the default way);
  provider = "microsoft"  Outlook.com and Microsoft 365, through Microsoft Graph (device code sign-in, Mail.Read);
  provider = "gmail_api"  Gmail through its API, only when app passwords are not allowed.

Every round (default 5 minutes): new inbox messages since the last one seen (the last first_days days on the first
run). Rules first: lists and bulk mail, automatic senders and receipts are noise, without a model call. The rest goes
to the local model (any OpenAI-compatible endpoint, see docs/local-model.md) for a label (needs-you, waiting, fyi,
newsletter, receipt, automatic) and a kind (customer, opportunity, team, partner-vendor, personal, other, noise).
Without a model, every message from a person counts as "needs you" (rules still set noise apart).

Read-only: GET only to the mail APIs, EXAMINE + BODY.PEEK over IMAP (see net.py and imap.py). Stored: ids, sender,
subject, labels, one-line summaries, read state, the address it was sent to. Never a body. Logs carry counts and error
kinds only: never a subject, a sender, a body, a link or a secret.
"""
import collections
import datetime
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

from ..base import Connector, Setting
from ...local_model import ModelDown
from ...secrets import SecretError, read_secret_line, write_private
from . import imap as I
from . import providers as P
from . import sort as S
from . import store as D
from .net import NetError

RE_BOX = re.compile(r'^[a-z0-9][a-z0-9_-]{0,23}$')
PROVIDERS = ('imap', 'microsoft', 'gmail_api')
BOX_KEYS = {
    'imap': {'host', 'user', 'port', 'security', 'folder', 'cafile', 'password_secret'},
    'microsoft': {'client_id', 'authority', 'graph_base', 'token_secret'},
    'gmail_api': {'client_id', 'client_secret_secret', 'auth_url', 'token_url', 'gmail_base', 'signin_port', 'token_secret'},
}
BACKOFF = [300, 600, 1200, 2400, 3600, 7200]
PENDING_SQL = ("((label='unsorted' AND label_source='none') OR "
               "(summary IS NULL AND injection=0 AND label_source='llm' AND kind IS NOT NULL AND kind!='noise' AND "
               "(label IN ('needs-you','waiting') OR kind IN ('customer','opportunity')))) AND attempts < ? AND next_try <= ?")


def log(msg):
    import sys
    print(time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'mail:', msg, file=sys.stderr, flush=True)


class Mail(Connector):
    type = 'mail'
    title = 'Mail (read-only)'
    page = 'mail'
    every = 300
    SETTINGS = {
        'every': Setting('int', 300, 'seconds between rounds'),
        'mailboxes': Setting('list[table]', [], 'each: name, provider (imap, microsoft, gmail_api) and its settings', required=True),
        'owner': Setting('str', '', 'how the model calls the owner ("Sam", "the Lee family", "Acme Plumbing")'),
        'about': Setting('str', '', 'one or two sentences for the model: what the owner does, who the customers are'),
        'me_addresses': Setting('list[str]', [], 'the owner\'s own addresses (mail from them is skipped)'),
        'me_domains': Setting('list[str]', [], 'the owner\'s own domains, for the address a message was sent to'),
        'aliases': Setting('table', {}, 'address or "@domain" = a short name shown under it'),
        'automated_senders': Setting('list[str]', [], 'parts of sender addresses that are always automatic'),
        'use_model': Setting('bool', True, 'sort with [local_model] when it is configured'),
        'first_days': Setting('int', 2, 'days read on the first round'),
        'keep_days': Setting('int', 14, 'days kept in the database'),
        'view_hours': Setting('int', 48, 'hours shown on the wall'),
        'digest_at': Setting('str', '07:00', 'local time of the morning digest ("" = no digest)'),
        'llm_batch': Setting('int', 12, 'messages sent to the model per round, at most'),
        'max_per_round': Setting('int', 200, 'messages read per mailbox per round, at most'),
    }

    @classmethod
    def check(cls, cid, s):
        errs, names = [], set()
        where = f'connector "{cid}" (mail)'
        for b in s.get('mailboxes') or []:
            n, p = b.get('name'), b.get('provider', 'imap')
            if not isinstance(n, str) or not RE_BOX.match(n):
                errs.append(f'{where}: each mailbox needs a short name (lowercase letters, digits, - and _)')
                continue
            if n in names:
                errs.append(f'{where}: the mailbox name "{n}" is used twice')
            names.add(n)
            if p not in PROVIDERS:
                errs.append(f'{where}: mailbox "{n}": provider must be one of {", ".join(PROVIDERS)}')
                continue
            for k in b:
                if k not in BOX_KEYS[p] | {'name', 'provider', 'address', 'label'}:
                    errs.append(f'{where}: mailbox "{n}" ({p}): unknown setting "{k}"')
            if p == 'imap':
                try:
                    I.imap_settings(dict(b, name=n))
                except I.ImapError as e:
                    errs.append(f'{where}: {e.kind}')
            elif not isinstance(b.get('client_id'), str) or not b.get('client_id'):
                errs.append(f'{where}: mailbox "{n}" ({p}) needs client_id (see docs/connect-mail.md)')
            from ..base import secret_smell
            errs += secret_smell(f'{where}: mailbox "{n}"', b)
        if not s.get('mailboxes'):
            errs.append(f'{where}: list at least one mailbox')
        al = s.get('aliases') or {}
        if any(not isinstance(v, str) or '@' not in k for k, v in al.items()):
            errs.append(f'{where}: aliases are "address" = "name" or "@domain" = "name"')
        da = s.get('digest_at', '07:00')
        if da and not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', da):
            errs.append(f'{where}: digest_at is HH:MM or ""')
        return errs

    def __init__(self, cid, settings, ctx):
        super().__init__(cid, settings, ctx)
        s = self.settings
        boxes = {}
        for b in s['mailboxes']:
            b = dict(b)
            b.setdefault('provider', 'imap')
            boxes[b['name']] = b
        model = ctx.model if s.get('use_model', True) else None
        self.mc = {
            'boxes': boxes, 'accounts': {n: b['provider'] for n, b in boxes.items()},
            'secrets': ctx.secrets, 'tz': ctx.tz, 'model': model,
            'owner': s.get('owner') or '', 'about': s.get('about') or '',
            'me': {a.strip().lower() for a in s.get('me_addresses') or [] if '@' in a},
            'domains': {d.strip().lower().lstrip('@') for d in s.get('me_domains') or [] if '.' in d},
            'aliases': {k.strip().lower(): ' '.join(v.split())[:40] for k, v in (s.get('aliases') or {}).items()},
            'automated': [a.strip().lower() for a in s.get('automated_senders') or [] if a.strip()],
            'first_days': int(s['first_days']), 'keep_days': int(s['keep_days']), 'view_hours': int(s['view_hours']),
            'digest_at': s.get('digest_at') or '', 'llm_batch': int(s['llm_batch']), 'max_per_round': int(s['max_per_round']),
            'every': self.every,
        }
        self.dir = os.path.join(ctx.state_dir, f'mail-{cid}')
        self.bodies = {}               # (account, id) -> (text, is_html) or None: IMAP bodies, this round only, in memory
        self._db = None

    # ---------------------------------------------------------------- helpers
    def secrets(self):
        out = []
        for n, b in self.mc['boxes'].items():
            if b['provider'] == 'imap':
                out.append(I.password_name(b))
            else:
                out.append(P.token_name(b))
                if b['provider'] == 'gmail_api':
                    out.append(b.get('client_secret_secret') or f'mail.{n}.client_secret')
        return out

    @property
    def db(self):
        if self._db is None:
            self._db = D.db_open(os.path.join(self.dir, 'mail.db'))
        return self._db

    def is_connected(self, name):
        b = self.mc['boxes'][name]
        if b['provider'] == 'imap':
            return self.ctx.secrets.exists(I.password_name(b))
        return bool((P.load_token(self.mc, name) or {}).get('refresh_token'))

    def my_address(self, name):
        b = self.mc['boxes'][name]
        tok = P.load_token(self.mc, name) if b['provider'] != 'imap' else {}
        for a in ((tok or {}).get('address'), b.get('address'), b.get('user') if b['provider'] == 'imap' else None):
            if a and '@' in a:
                return a.strip().lower()
        return ''

    def my_addresses(self, name):
        me = set(self.mc['me'])
        a = self.my_address(name)
        if a:
            me.add(a)
        return me

    def learn_domains(self, db, msgs):
        for m in msgs:
            d = S.dom(m.get('delivered_top') or '')
            if d and not S.is_public_domain(d) and re.fullmatch(r'[a-z0-9.-]{3,253}', d):
                db.execute('INSERT OR IGNORE INTO learned_domains(domain, at) VALUES(?,?)', (d, D.iso(time.time())))

    def my_domains(self, db, me):
        out = set(self.mc['domains']) | {S.dom(a) for a in me}
        out |= {k[1:] if k.startswith('@') else S.dom(k) for k in self.mc['aliases']}
        if db is not None:
            out |= {r[0] for r in db.execute('SELECT domain FROM learned_domains')}
        return {d for d in out if d and not S.is_public_domain(d)}

    # ---------------------------------------------------------------- reading
    def pending_rows(self, db, now, account=None):
        lim = self.mc['llm_batch']
        acc, args = ('AND account=? ', (account,)) if account else ('', ())
        return db.execute(f'SELECT * FROM messages WHERE {PENDING_SQL} {acc}ORDER BY ts DESC LIMIT ?',
                          (len(BACKOFF), now, *args, lim)).fetchall()

    def imap_round(self, db, name):
        """One connection: the new messages (bodies kept in memory for this round), the bodies the model still waits
        for, and the read flags of the last view_hours. -> (messages, {id: (unread, answered)}, (uidvalidity, last))"""
        box = self.mc['boxes'][name]
        now = time.time()
        cur = db.execute('SELECT uidvalidity, last_uid FROM imap_cursors WHERE account=?', (name,)).fetchone()
        cap = self.mc['max_per_round']
        pw = self.ctx.secrets.get(I.password_name(box))
        with I.session(box, pw) as (ro, st, exists, validity, uidnext):
            if cur and cur['uidvalidity'] == validity:
                last = cur['last_uid']
                found = [u for u in ro.uid_search('UID', f'{last + 1}:*') if u > last]
                since = None
            else:
                if cur:
                    log(f'{name}: UIDVALIDITY changed, reading the last {self.mc["first_days"]} days again')
                since = now - self.mc['first_days'] * 86400
                found = ro.uid_search('SINCE', I.imap_date(since - 86400)) if exists else []
                top = (uidnext - 1) if uidnext else (max(ro.uid_search(str(exists))) if exists else 0)
                last = max([top] + found) if len(found) <= cap else 0
            uids = found[:cap]
            if uids:
                last = max(last, uids[-1]) if len(found) <= cap else uids[-1]
            msgs = I.fetch_messages(ro, name, validity, uids, self.bodies)
            if since is not None:
                msgs = [m for m in msgs if m['ts'] >= since - 60]
            want = {}
            for r in self.pending_rows(db, now, name):
                if (name, r['id']) not in self.bodies and (r['ref'] or '').startswith(f'{validity}:'):
                    want[int(r['ref'].split(':')[1])] = r['id']
            if want:
                got = {m['uid']: m for m in I.fetch_messages(ro, name, validity, sorted(want), self.bodies)}
                for uid, rid in want.items():
                    if uid in got and got[uid]['id'] != rid:
                        self.bodies[(name, rid)] = self.bodies.pop((name, got[uid]['id']), None)
                    elif uid not in got:
                        self.bodies[(name, rid)] = None
            flags = {m['id']: (m['unread'], m['answered']) for m in msgs}
            recent = {}
            for r in db.execute('SELECT id, ref FROM messages WHERE account=? AND ts>=?', (name, now - self.mc['view_hours'] * 3600)):
                if (r['ref'] or '').startswith(f'{validity}:'):
                    recent[int(r['ref'].split(':')[1])] = r['id']
            ids = sorted(recent)
            for i in range(0, len(ids), 200):
                for rec in ro.uid_fetch(ids[i:i + 200], '(UID FLAGS)'):
                    if rec['uid'] in recent and 'flags' in rec:
                        f = rec['flags']
                        flags[recent[rec['uid']]] = (int('\\seen' not in f), int('\\answered' in f))
        return msgs, flags, (validity, last)

    def imap_newest(self, name, count):
        box = self.mc['boxes'][name]
        with I.session(box, self.ctx.secrets.get(I.password_name(box))) as (ro, st, exists, validity, uidnext):
            uids = ro.uid_search(f'{max(1, exists - count + 1)}:{exists}') if exists else []
            return I.fetch_messages(ro, name, validity, uids[-count:], self.bodies)

    def list_new(self, name, since_ts=None, newest=None):
        p = self.mc['accounts'][name]
        if p == 'imap':
            return self.imap_newest(name, newest or 20)
        return (P.graph_list if p == 'microsoft' else P.gmail_list)(self.mc, name, since_ts, newest)

    def get_body(self, name, mid):
        p = self.mc['accounts'][name]
        if p == 'imap':
            if (name, mid) not in self.bodies:
                raise NetError('body not read this round')
            v = self.bodies[(name, mid)]
            if v is None:
                raise NetError('not found', 404)
            return v
        return (P.graph_body if p == 'microsoft' else P.gmail_body)(self.mc, name, mid)

    def fetch_account(self, db, name):
        """New inbox messages -> the database, sorted by rules where they can be. -> number new."""
        now = time.time()
        tried = D.iso(now)
        provider = self.mc['accounts'][name]
        if not self.is_connected(name):
            D.set_status(db, name, connected=0, ok=0, error=None, tried=tried)
            return 0
        row = db.execute('SELECT ts FROM cursors WHERE account=?', (name,)).fetchone()
        since = row['ts'] if row else now - self.mc['first_days'] * 86400
        flags, cursor = {}, None
        try:
            if provider == 'imap':
                msgs, flags, cursor = self.imap_round(db, name)
            else:
                msgs = self.list_new(name, None if (not row and provider == 'gmail_api') else since)
        except I.ImapError as e:
            hint = f' (run: wall connect {self.id} {name})' if e.kind.startswith('login refused') else ''
            where = 'settings' if isinstance(e, I.ImapSettingsError) else 'mail server'
            D.set_status(db, name, connected=1, ok=0, error=f'{where}: {e.kind}{hint}'[:160], tried=tried)
            log(f'{name}: {e.kind}')
            return 0
        except P.AuthError as e:
            D.set_status(db, name, connected=1, ok=0, error=str(e)[:160], tried=tried)
            log(f'{name}: sign-in problem')
            return 0
        except NetError as e:
            D.set_status(db, name, connected=1, ok=0, error=f'mail server: {e.kind}', tried=tried)
            log(f'{name}: {e.kind}')
            return 0
        except (ValueError, KeyError) as e:
            D.set_status(db, name, connected=1, ok=0, error=f'unexpected answer ({type(e).__name__})', tried=tried)
            log(f'{name}: unexpected answer {type(e).__name__}')
            return 0
        me, aliases, main = self.my_addresses(name), self.mc['aliases'], self.my_address(name)
        self.learn_domains(db, msgs)
        domains = self.my_domains(db, me)
        new = by_rule = 0
        newest = since
        for m in msgs:
            newest = max(newest, m['ts'])
            if db.execute('SELECT 1 FROM messages WHERE account=? AND id=?', (name, m['id'])).fetchone():
                if m.get('ref'):
                    db.execute('UPDATE messages SET ref=? WHERE account=? AND id=?', (m['ref'], name, m['id']))
                continue
            if m['from_addr'] and m['from_addr'] in me:
                continue                               # the owner's own mail: not news
            label = S.rule_label(m, self.mc['automated'])
            src, kind = ('rule', 'noise') if label else ('none', None)
            if not label and not self.mc['model']:
                label, kind, src = 'needs-you', 'other', 'nomodel'
            by_rule += src == 'rule'
            to, guess = S.detect_recipient(m, me, domains, main, aliases)
            db.execute('INSERT INTO messages(account,id,thread,received,ts,from_name,from_addr,subject,label,label_source,'
                       'kind,summary,model,seen,unread,answered,ref,to_addr,to_domain,to_guess) '
                       'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (name, m['id'], m['thread'], m['date'], m['ts'], m['from_name'][:120], m['from_addr'][:200],
                        m['subject'][:300], label or 'unsorted', src, kind, None,
                        'pending' if src == 'none' else 'n/a', now, m.get('unread'), m.get('answered'), m.get('ref'),
                        to, S.dom(to), guess))
            new += 1
        if provider != 'imap':
            try:
                flags = P.read_state(self.mc, db, name)
            except (P.AuthError, NetError, ValueError, KeyError) as e:
                log(f'{name}: read state skipped ({e.kind if isinstance(e, NetError) else type(e).__name__})')
        for mid, (unread, answered) in flags.items():
            db.execute('UPDATE messages SET unread=COALESCE(?, unread), answered=COALESCE(?, answered) WHERE account=? AND id=?',
                       (unread, answered, name, mid))
        if cursor:
            db.execute('INSERT OR REPLACE INTO imap_cursors(account, uidvalidity, last_uid, at) VALUES(?,?,?,?)',
                       (name, cursor[0], cursor[1], tried))
        db.execute('INSERT OR REPLACE INTO cursors(account, ts, at) VALUES(?,?,?)', (name, newest, D.iso(newest)))
        D.set_status(db, name, connected=1, ok=1, error=None, at=tried, tried=tried, address=(main or None))
        db.commit()
        log(f'{name}: {len(msgs)} listed, {new} new, {by_rule} by rule')
        return new

    # ---------------------------------------------------------------- the model
    def llm_sort(self, m, body):
        """-> (label, kind, source, model status, injection flag)"""
        inj = bool(S.INJECTION.search(body) or S.INJECTION.search(m.get('subject') or ''))
        model = self.mc['model']
        try:
            got = model.ask('sort', S.sort_system(self.mc['owner'], self.mc['about']), S.email_prompt(m, body), 40, S.parse_sort)
        except ModelDown as e:
            return 'unsorted', None, 'none', 'down: ' + str(e), inj
        if got is None:
            return 'unsorted', None, 'none', 'bad answer', inj
        label, kind = got
        if inj and S.is_important(label, kind):      # an email that argues for its own label does not get to the top
            return 'fyi', 'other', 'guard', 'ok', inj
        return label, kind, 'llm', 'ok', inj

    def llm_summary(self, m, body):
        try:
            return self.mc['model'].ask('summary', S.summary_system(self.mc['owner']), S.email_prompt(m, body), 80, S.parse_summary)
        except ModelDown:
            return None

    def llm_job(self, row, want_label, deadline=None):
        if deadline and time.time() > deadline:
            return {'model': 'deferred'}
        if self.mc['model'].down:
            return {'model': 'down: ' + self.mc['model'].down}
        name = row['account']
        m = {'from_name': row['from_name'], 'from_addr': row['from_addr'], 'subject': row['subject'], 'date': row['received']}
        try:
            raw, is_html = self.get_body(name, row['id'])
        except (P.AuthError, NetError, ValueError, KeyError) as e:
            if isinstance(e, NetError) and e.status == 404:
                raw, is_html = '', False
            else:
                return {'model': 'body: ' + (e.kind if isinstance(e, NetError) else type(e).__name__)}
        body = S.clean_body(raw, is_html)
        out = {}
        inj = bool(S.INJECTION.search(body) or S.INJECTION.search(row['subject'] or ''))
        if want_label:
            label, kind, src, st, inj = self.llm_sort(m, body)
            out.update(label=label, kind=kind, label_source=src, model=st, injection=int(inj))
        else:
            label, kind = row['label'], row['kind']
            out.update(model='ok')
        if S.is_important(label, kind) and not inj and not row['summary']:
            s = self.llm_summary(m, body)
            if s:
                out['summary'] = s
            else:
                out['model'] = 'summary pending'
        return out

    def llm_pass(self, db, deadline):
        rows = self.pending_rows(db, time.time())
        if not rows or not self.mc['model']:
            return collections.Counter()
        done = collections.Counter()
        par = int(self.mc['model'].cfg.get('parallel') or 1)
        with ThreadPoolExecutor(par) as ex:
            futs = [(r, ex.submit(self.llm_job, r, r['label'] == 'unsorted', deadline)) for r in rows]
            for r, f in futs:
                try:
                    upd = f.result(timeout=max(5, deadline - time.time()))
                except Exception as e:
                    upd = {'model': 'error: ' + type(e).__name__}
                if upd.get('model') == 'deferred':
                    done['deferred'] += 1
                    continue
                ok = upd.get('model') == 'ok'
                if not ok:
                    a = r['attempts'] + 1
                    upd.update(attempts=a, next_try=time.time() + BACKOFF[min(a - 1, len(BACKOFF) - 1)])
                cols = ', '.join(f'{k}=?' for k in upd)
                db.execute(f'UPDATE messages SET {cols} WHERE account=? AND id=?', (*upd.values(), r['account'], r['id']))
                done['ok' if ok else 'later'] += 1
        db.commit()
        log('model: ' + ', '.join(f'{k} {v}' for k, v in sorted(done.items())))
        return done

    def digest_due(self, db, name, now=None):
        if not self.mc['digest_at'] or not self.mc['model']:
            return None
        now = datetime.datetime.fromtimestamp(now or time.time(), self.mc['tz'])
        h, mi = (int(x) for x in self.mc['digest_at'].split(':'))
        if (now.hour, now.minute) < (h, mi):
            return None
        day = now.date().isoformat()
        if db.execute('SELECT 1 FROM digests WHERE account=? AND day=?', (name, day)).fetchone():
            return None
        return day

    def make_digest(self, db, name, day):
        end = time.time()
        rows = db.execute('SELECT * FROM messages WHERE account=? AND ts >= ? ORDER BY ts DESC', (name, end - 86400)).fetchall()
        sec = lambda r: S.section(r['label'], r['kind']) or ('fyi' if r['label'] == 'fyi' and r['kind'] != 'noise' else r['label'])
        counts = collections.Counter(sec(r) for r in rows)
        items = []
        for lab in S.SECTIONS + ('fyi',):
            for r in [x for x in rows if sec(x) == lab][:15]:
                items.append(f"[{lab}] {r['from_name'] or r['from_addr']} | {r['subject'][:120]}" +
                             (f" | {r['summary']}" if r['summary'] else ''))
        if not rows:
            text = 'Nothing came in during the last 24 hours.'
        else:
            user = (f"Mailbox: {name}. Last 24 hours: " + ', '.join(f'{v} {k}' for k, v in counts.most_common()) +
                    '.\n<emails>\n' + S.fence('\n'.join(items)) + '\n</emails>')
            try:
                text = self.mc['model'].ask('digest', S.digest_system(self.mc['owner']), user, 400, S.parse_digest)
            except ModelDown:
                text = None
            if not text:
                return False
        db.execute('INSERT OR REPLACE INTO digests(account, day, text, at) VALUES(?,?,?,?)', (name, day, text, D.iso(time.time())))
        db.commit()
        log(f'{name}: digest written')
        return True

    # ---------------------------------------------------------------- one round
    def one_round(self):
        db = self.db
        start = time.time()
        model = self.mc['model']
        if model:
            model.down = None
        self.bodies.clear()
        for name in self.mc['accounts']:
            try:
                self.fetch_account(db, name)
            except Exception as e:                     # one mailbox never stops the others
                D.set_status(db, name, ok=0, error=f'collector error ({type(e).__name__})', tried=D.iso(time.time()))
                log(f'{name}: collector error {type(e).__name__}')
        if model:
            try:
                self.llm_pass(db, start + self.every * 0.6)
            except Exception as e:
                log(f'model pass error {type(e).__name__}')
            for name in self.mc['accounts']:
                st = db.execute('SELECT connected FROM status WHERE account=?', (name,)).fetchone()
                day = st and st['connected'] and self.digest_due(db, name)
                if day and not model.down and time.time() < start + self.every * 0.8:
                    try:
                        self.make_digest(db, name, day)
                    except Exception as e:
                        log(f'{name}: digest error {type(e).__name__}')
        self.bodies.clear()
        D.prune(db, self.mc['keep_days'], self.mc['tz'])

    def collect(self):
        self.one_round()
        counts, detail = D.build_views(self.mc, self.db)
        trial = self.read_trial()
        if trial:
            detail['trial'] = trial
        accs = counts['accounts']
        conn = [a for a in accs if a['connected']]
        bad = [a for a in conn if not a['ok']]
        self.set_status(connected=bool(conn), ok=bool(conn) and not bad, at=counts['at'],
                        error=(f'{bad[0]["name"]}: {bad[0]["error"]}' if bad else None))
        return {'counts': counts, 'detail': detail}

    @staticmethod
    def safe_counts(v):
        """Counts only, cut to the known fields. Domain names only (never a full address)."""
        if not isinstance(v, dict):
            return None
        keep = lambda d, ks: {k: d.get(k) for k in ks}
        num = lambda c: {k: n for k, n in (c or {}).items() if isinstance(k, str) and isinstance(n, int)} if isinstance(c, dict) else None
        out = keep(v, ('at', 'every', 'hours', 'model'))
        out['important'] = num(v.get('important'))
        out['noise'] = v.get('noise') if isinstance(v.get('noise'), int) else None
        out['accounts'] = [dict(keep(a, ('name', 'provider', 'connected', 'ok', 'error', 'at', 'other')), important=num(a.get('important')))
                           for a in v.get('accounts') or [] if isinstance(a, dict)]
        out['domains'] = [{'name': d['name'], 'counts': num(d.get('counts')), 'other': d.get('other') if isinstance(d.get('other'), int) else 0}
                          for d in v.get('domains') or [] if isinstance(d, dict) and isinstance(d.get('name'), str)
                          and re.fullmatch(r'[a-z0-9.-]{1,253}', d['name'])]
        return out

    # ---------------------------------------------------------------- trial
    def trial_path(self):
        return os.path.join(self.dir, 'trial.json')

    def read_trial(self):
        try:
            with open(self.trial_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def trial(self, name, count, out):
        """Sort and summarize the `count` newest messages exactly as a round would, into trial.json (owner only)."""
        self.bodies.clear()
        try:
            msgs = self.list_new(name, newest=count)
        except (P.AuthError, NetError, I.ImapError) as e:
            out.write(f'{name}: {e.kind if isinstance(e, (NetError, I.ImapError)) else e}\n')
            return 1
        me, main = self.my_addresses(name), self.my_address(name)
        domains = self.my_domains(None, me) | {S.dom(m.get('delivered_top') or '') for m in msgs
                                                if m.get('delivered_top') and not S.is_public_domain(S.dom(m['delivered_top']))}
        rows, tally = [], collections.Counter()
        for m in sorted(msgs, key=lambda m: -m['ts']):
            label, src, st, summary = S.rule_label(m, self.mc['automated']), 'rule', 'n/a', None
            kind = 'noise' if label else None
            if not label and not self.mc['model']:
                label, kind, src = 'needs-you', 'other', 'nomodel'
            elif not label:
                row = {'account': name, 'id': m['id'], 'from_name': m['from_name'], 'from_addr': m['from_addr'],
                       'subject': m['subject'], 'received': m['date'], 'label': 'unsorted', 'kind': None, 'summary': None}
                o = self.llm_job(row, True)
                label, kind, src = o.get('label', 'unsorted'), o.get('kind'), o.get('label_source', 'none')
                st, summary = o.get('model'), o.get('summary')
            tally[label] += 1
            to, guess = S.detect_recipient(m, me, domains, main, self.mc['aliases'])
            rows.append({'at': m['date'], 'from': m['from_name'] or m['from_addr'], 'addr': m['from_addr'],
                         'subject': m['subject'], 'label': label, 'kind': kind, 'important': S.is_important(label, kind),
                         'to': to, 'to_name': S.alias_name(to, self.mc['aliases']), 'to_guess': bool(guess),
                         'source': src, 'summary': summary, 'model': st})
        doc = self.read_trial() or {}
        doc.setdefault('accounts', {})[name] = {'at': D.iso(time.time()), 'count': len(rows), 'rows': rows}
        doc['at'] = D.iso(time.time())
        self.bodies.clear()
        write_private(self.trial_path(), json.dumps(doc))
        out.write(f'{name}: {len(rows)} messages sorted: ' + ', '.join(f'{v} {k}' for k, v in tally.most_common()) + '\n')
        out.write('review it on the Mail page from one of your own devices, or with: wall mail-trial --show\n')
        return 0

    def trial_show(self, name, out):
        doc = self.read_trial()
        if not doc:
            out.write('no trial yet\n')
            return 1
        for n, t in doc.get('accounts', {}).items():
            if name and n != name:
                continue
            out.write(f'\n{n} · {t["count"]} messages · {t["at"]}\n')
            out.write(f'{"label":<11} {"kind":<14} {"source":<7} {"to":<28} {"from":<24} subject / summary\n')
            for r in t['rows']:
                to = (r.get('to') or '') + ('?' if r.get('to_guess') else '')
                out.write(f'{r["label"]:<11} {(r.get("kind") or "-"):<14} {r["source"]:<7} {to[:28]:<28} '
                          f'{(r["from"] or "")[:24]:<24} {(r["subject"] or "")[:70]}\n')
                if r.get('summary'):
                    out.write(f'{"":<88} -> {r["summary"]}\n')
        return 0

    def trial_clear(self):
        try:
            os.unlink(self.trial_path())
        except FileNotFoundError:
            pass

    # ---------------------------------------------------------------- sign-in and status
    def connect(self, args, stdin, out):
        """wall connect <id> <mailbox> [--force]: IMAP reads the app password from stdin, tests it (LOGIN, EXAMINE,
        LOGOUT) and saves it only if it works; Microsoft prints a device code; Gmail API opens a loopback sign-in."""
        if not args or args[0] not in self.mc['boxes']:
            out.write(f'name a mailbox: {", ".join(self.mc["boxes"]) or "(none in wall.toml)"}\n')
            return 2
        name, force = args[0], '--force' in args[1:]
        box = self.mc['boxes'][name]
        if box['provider'] == 'microsoft':
            return P.signin_microsoft(self.mc, name, out)
        if box['provider'] == 'gmail_api':
            return P.signin_google(self.mc, name, out)
        try:
            st = I.imap_settings(box)
            pw = read_secret_line('App password (not shown): ', stdin)
        except (I.ImapError, SecretError) as e:
            out.write(f'{name}: {getattr(e, "kind", e)}\n')
            return 1
        if st['host'] == 'imap.gmail.com':
            pw = pw.replace(' ', '')                     # Google shows app passwords in groups of four letters
        if not pw.isascii():
            out.write(f'{name}: the password is not plain ASCII: app passwords are; check what was pasted\n')
            return 1
        try:
            with I.session(box, pw) as (ro, st2, exists, validity, uidnext):
                msg = f'ok, {exists} messages in {st2["mailbox"]}'
        except I.ImapError as e:
            if not force:
                out.write(f'{name}: {I.scrub(e.kind, pw)}. Nothing was saved.\n')
                return 1
            msg = f'{I.scrub(e.kind, pw)}: saved anyway (--force)'
        self.ctx.secrets.set(I.password_name(box), pw)
        out.write(f'{name}: {msg}\n')
        return 0

    def status_lines(self):
        """What is set (present or missing, never values) and each mailbox's last state."""
        try:
            sts = {r['account']: dict(r) for r in self.db.execute('SELECT * FROM status')}
        except Exception:
            sts = {}
        lines = []
        for n, b in self.mc['boxes'].items():
            s = sts.get(n) or {}
            state = ('app password set' if b['provider'] == 'imap' else 'signed in') if self.is_connected(n) else 'not connected'
            last = ('ok ' + (s.get('at') or '')) if s.get('ok') else (s.get('error') or '')
            lines.append(f'{n:<12} {b["provider"]:<10} {state:<16} {self.my_address(n):<30} {last}')
        m = self.mc['model']
        lines.append('model: ' + (f'{m.url.split("/v1")[0]} ({m.models["sort"]})' if m else 'none (rules only)'))
        return lines
