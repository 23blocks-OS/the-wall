"""Storage (SQLite, root 600, no bodies, KEEP_DAYS) and the two views: counts (shared screens) and detail (owner)."""
import collections
import datetime
import os
import sqlite3
import time

from .sort import LABELS, alias_name, dom, section

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
  account TEXT NOT NULL, id TEXT NOT NULL, thread TEXT, received TEXT, ts REAL,
  from_name TEXT, from_addr TEXT, subject TEXT,
  label TEXT, label_source TEXT, kind TEXT, summary TEXT, model TEXT,
  injection INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0, next_try REAL DEFAULT 0, seen REAL,
  unread INTEGER, answered INTEGER, ref TEXT,
  to_addr TEXT, to_domain TEXT, to_guess INTEGER,
  PRIMARY KEY(account, id));
CREATE INDEX IF NOT EXISTS messages_ts ON messages(ts);
CREATE TABLE IF NOT EXISTS cursors(account TEXT PRIMARY KEY, ts REAL, at TEXT);
CREATE TABLE IF NOT EXISTS status(account TEXT PRIMARY KEY, connected INTEGER, ok INTEGER, error TEXT, at TEXT, tried TEXT, address TEXT);
CREATE TABLE IF NOT EXISTS digests(account TEXT, day TEXT, text TEXT, at TEXT, PRIMARY KEY(account, day));
CREATE TABLE IF NOT EXISTS imap_cursors(account TEXT PRIMARY KEY, uidvalidity INTEGER, last_uid INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS learned_domains(domain TEXT PRIMARY KEY, at TEXT);
"""


def iso(ts):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(ts))


def db_open(path):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    old = os.umask(0o077)
    try:
        db = sqlite3.connect(path, timeout=30, check_same_thread=False)
    finally:
        os.umask(old)
    for p in (path, path + '-wal', path + '-shm', path + '-journal'):
        if os.path.exists(p):
            os.chmod(p, 0o600)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    db.commit()
    return db


def prune(db, keep_days, tz, now=None):
    now = now or time.time()
    cut = now - keep_days * 86400
    n = db.execute('DELETE FROM messages WHERE ts < ?', (cut,)).rowcount
    day = datetime.datetime.fromtimestamp(cut, tz).date().isoformat()
    n += db.execute('DELETE FROM digests WHERE day < ?', (day,)).rowcount
    db.commit()
    return n


def set_status(db, account, **kw):
    row = db.execute('SELECT * FROM status WHERE account=?', (account,)).fetchone()
    cur = dict(row) if row else {'account': account, 'connected': 0, 'ok': 0, 'error': None, 'at': None, 'tried': None, 'address': None}
    cur.update(kw)
    db.execute('INSERT OR REPLACE INTO status(account,connected,ok,error,at,tried,address) VALUES(?,?,?,?,?,?,?)',
               (account, int(bool(cur['connected'])), int(bool(cur['ok'])), cur['error'], cur['at'], cur['tried'], cur['address']))
    db.commit()


def build_views(mc, db, now=None):
    """-> (counts, detail). counts: how many, never who or what: the important mail by section and by the domain it
    came to, one noise total, each mailbox's state. detail: the sections (customers, opportunities, needs you,
    waiting), FYI from people, the noise list, by address, digests."""
    now = now or time.time()
    hours = mc['view_hours']
    rows = [dict(r) for r in db.execute('SELECT * FROM messages WHERE ts >= ? ORDER BY ts DESC', (now - hours * 3600,))]
    sts = {r['account']: dict(r) for r in db.execute('SELECT * FROM status')}
    aliases = mc['aliases']
    done = lambda r: r.get('unread') == 0 or r.get('answered') == 1
    for r in rows:
        r['_sec'] = section(r['label'], r.get('kind'))
        if r.get('to_addr') is None:
            r['to_addr'] = ((sts.get(r['account']) or {}).get('address') or '').lower()
            r['to_guess'] = 1
        r['to_domain'] = dom(r['to_addr'])

    def imp_zero():
        return {'customer': 0, 'opportunity': 0, 'needs-you': 0, 'waiting': 0, 'read': 0}

    def imp_add(c, r):
        sec = r['_sec']
        if sec is None:
            return False
        if sec != 'waiting' and done(r):
            c['read'] += 1
        else:
            c[sec] += 1
        return True

    important, noise = imp_zero(), 0
    accounts, domains, addrs = [], {}, {}
    for name in mc['accounts']:
        s = sts.get(name) or {}
        ic, other = imp_zero(), 0
        for r in rows:
            if r['account'] == name:
                other += not imp_add(ic, r)
        accounts.append({'name': name, 'provider': mc['accounts'][name], 'connected': bool(s.get('connected')),
                         'ok': bool(s.get('ok')), 'error': s.get('error'), 'at': s.get('at'), 'important': ic, 'other': other})
    for r in rows:
        d = domains.setdefault(r['to_domain'] or 'unknown', {'name': r['to_domain'] or 'unknown', 'counts': imp_zero(), 'other': 0})
        ad = addrs.setdefault(r['to_addr'] or 'unknown', {'name': r['to_addr'] or 'unknown', 'alias': alias_name(r['to_addr'], aliases),
                                                          'guess': True, 'counts': imp_zero(), 'other': 0})
        ad['guess'] = ad['guess'] and bool(r.get('to_guess'))
        if imp_add(important, r):
            imp_add(d['counts'], r)
            imp_add(ad['counts'], r)
        else:
            noise += 1
            d['other'] += 1
            ad['other'] += 1
    order = lambda xs: sorted(xs, key=lambda x: (x['name'] == 'unknown', x['name']))   # by name, never by rank
    base = {'at': iso(now), 'every': mc['every'], 'hours': hours, 'model': bool(mc.get('model')),
            'accounts': accounts, 'important': important, 'noise': noise, 'domains': order(domains.values())}
    item = lambda r: {'at': r['received'], 'from': r['from_name'] or r['from_addr'], 'addr': r['from_addr'],
                      'subject': r['subject'], 'summary': r['summary'], 'account': r['account'],
                      'to': r['to_addr'], 'to_name': alias_name(r['to_addr'], aliases), 'to_guess': bool(r.get('to_guess')),
                      'label': r['label'], 'kind': r.get('kind'), 'source': r['label_source'],
                      'read': r.get('unread') == 0, 'answered': r.get('answered') == 1}
    sec_items = lambda sec, n=40: ([item(r) for r in rows if r['_sec'] == sec and not done(r)] +
                                   [item(r) for r in rows if r['_sec'] == sec and done(r)])[:n]
    fyi = [r for r in rows if r['_sec'] is None and r['label'] == 'fyi' and r.get('kind') != 'noise']
    rest = [r for r in rows if r['_sec'] is None and not (r['label'] == 'fyi' and r.get('kind') != 'noise')]
    today = datetime.datetime.fromtimestamp(now, mc['tz']).date()
    digs = [dict(r) for r in db.execute('SELECT * FROM digests WHERE day >= ? ORDER BY day DESC',
                                        ((today - datetime.timedelta(days=1)).isoformat(),))]
    latest = {}
    for d in digs:
        latest.setdefault(d['account'], d)
    detail = dict(base, detail=True,
                  customers=sec_items('customer'), opportunities=sec_items('opportunity'),
                  needs=sec_items('needs-you'), waiting=sec_items('waiting'),
                  fyi=[item(r) for r in fyi][:60], fyi_count=len(fyi),
                  quiet=[item(r) for r in rest][:150], quiet_count=len(rest),
                  quiet_labels=dict(collections.Counter(r['label'] for r in rest)),
                  addresses=order(addrs.values()),
                  digests=[{'account': n, 'day': latest[n]['day'], 'text': latest[n]['text'], 'at': latest[n]['at']}
                           for n in mc['accounts'] if n in latest])
    return base, detail


LABELS_ALL = list(LABELS) + ['unsorted']
