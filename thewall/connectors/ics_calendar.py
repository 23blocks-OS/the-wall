"""Calendars from private, read-only ICS links (Google "secret address in iCal format", Outlook "Publish a calendar",
iCloud public or private calendar link).

Each calendar's link is a secret: anyone with it reads that calendar. It lives in the secret store (default name
calendar.<name>) and is loaded with `wall connect <connector> <calendar>` (stdin, never shown). This connector never
logs or prints a link or an event.

counts (shared screens): when busy, never with what: start, end, all day, free, which calendar, conflict.
detail (owner only): titles, place without links, the meeting service (Teams, Zoom, Meet...).
"""
import datetime
import re
import sys
import urllib.error
import urllib.request

from .base import Connector, Setting, iso
from . import ics

MEET = [('teams.microsoft.com', 'Teams'), ('teams.live.com', 'Teams'), ('zoom.us', 'Zoom'), ('meet.google.com', 'Meet'),
        ('webex.com', 'Webex'), ('whereby.com', 'Whereby'), ('facetime.apple.com', 'FaceTime'), ('jit.si', 'Jitsi')]
BUSY_KEYS = ('s', 'e', 'sd', 'ed', 'allDay', 'free', 'cals', 'conflict')
RE_CALNAME = re.compile(r'^[a-z0-9][a-z0-9_-]{0,23}$')


def normalize_link(link, allow_http=False):
    """-> (https link, None) or (None, why not). webcal:// becomes https://."""
    link = (link or '').strip()
    if link.lower().startswith('webcal://'):
        link = 'https://' + link[len('webcal://'):]
    ok = link.lower().startswith('https://') or (allow_http and link.lower().startswith('http://'))
    if not ok:
        return None, 'not a link: it must start with https:// or webcal://'
    if any(c.isspace() or c in '"\'\\' for c in link):
        return None, 'the link has spaces or quotes in it; copy it again'
    return link, None


def fetch(url, timeout=20):
    """-> (text, None) or (None, short error that never holds the link)."""
    req = urllib.request.Request(url, headers={'User-Agent': 'the-wall-calendar/1', 'Accept': 'text/calendar, */*'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(20_000_000)
    except urllib.error.HTTPError as e:
        return None, f'HTTP {e.code}'
    except TimeoutError:
        return None, 'timed out'
    except urllib.error.URLError as e:
        return None, 'timed out' if isinstance(e.reason, TimeoutError) else 'could not connect'
    except Exception as e:
        return None, type(e).__name__
    if not body.lstrip(b'\xef\xbb\xbf \r\n\t').startswith(b'BEGIN:VCALENDAR'):
        return None, 'not a calendar'
    return body.decode('utf-8', 'replace'), None


def _library_events(text, start, end):
    """The same dicts as ics.events_between, from python3-icalendar + python3-recurring-ical-events."""
    import icalendar
    import recurring_ical_events
    cal = icalendar.Calendar.from_ical(text)
    try:
        q = recurring_ical_events.of(cal, skip_bad_series=True)
    except TypeError:
        q = recurring_ical_events.of(cal)
    out = []
    for ev in q.between(start, end):
        ds = ev.get('DTSTART')
        if ds is None:
            continue
        s = ds.dt
        de, du = ev.get('DTEND'), ev.get('DURATION')
        if de is not None:
            e = de.dt
        elif du is not None:
            e = s + du.dt
        else:
            e = s + datetime.timedelta(days=1) if not isinstance(s, datetime.datetime) else s
        att = ev.get('ATTENDEE')
        att = att if isinstance(att, list) else [att] if att else []
        out.append({'start': s, 'end': e, 'summary': str(ev.get('SUMMARY') or ''), 'location': str(ev.get('LOCATION') or ''),
                    'description': str(ev.get('DESCRIPTION') or ''), 'url': str(ev.get('URL') or ''),
                    'status': str(ev.get('STATUS') or '').upper(), 'transp': str(ev.get('TRANSP') or '').upper(),
                    'attendees': [(str(a).lower().removeprefix('mailto:').strip(), str(a.params.get('PARTSTAT', '')).upper()) for a in att],
                    'extra': ' '.join(str(ev.get(k) or '') for k in ('X-GOOGLE-CONFERENCE', 'X-MICROSOFT-SKYPETEAMSMEETINGURL',
                                                                      'X-MICROSOFT-ONLINEMEETINGCONFLINK')),
                    'calname': str(cal.get('X-WR-CALNAME') or '')})
    return out


def have_library():
    try:
        import icalendar, recurring_ical_events  # noqa: F401,E401
        return True
    except ImportError:
        return False


def to_rows(raw, name, tz, me):
    """Raw event dicts of one calendar -> the wall's rows (local times), cancelled and declined ones left out."""
    me = set(me)
    out = []
    for ev in raw:
        if '@' in (ev.get('calname') or ''):                  # Google names a person's own calendar after the address
            me.add(ev['calname'].lower())
        if ev['status'] == 'CANCELLED':
            continue
        if me and any(a in me and ps == 'DECLINED' for a, ps in ev['attendees']):
            continue
        s, e = ev['start'], ev['end']
        allday = not isinstance(s, datetime.datetime)
        if allday:
            if isinstance(e, datetime.datetime):
                e = e.date()
            if e <= s:
                e = s + datetime.timedelta(days=1)
            sd, ed = s.isoformat(), (e - datetime.timedelta(days=1)).isoformat()
            si, ei = s.isoformat(), e.isoformat()
            ks = datetime.datetime(s.year, s.month, s.day, tzinfo=tz)
            ke = datetime.datetime(e.year, e.month, e.day, tzinfo=tz)
        else:
            ls = (s.replace(tzinfo=tz) if s.tzinfo is None else s).astimezone(tz)
            if not isinstance(e, datetime.datetime):
                e = datetime.datetime(e.year, e.month, e.day, tzinfo=tz)
            le = (e.replace(tzinfo=tz) if e.tzinfo is None else e).astimezone(tz)
            if le < ls:
                le = ls
            sd = ls.date().isoformat()
            ed = (le - datetime.timedelta(microseconds=1) if le > ls else le).date().isoformat()
            si, ei = ls.isoformat(timespec='minutes'), le.isoformat(timespec='minutes')
            ks, ke = ls, le
        title = ' '.join((ev['summary'] or '').split())[:140]
        loc = ' '.join((ev['location'] or '').split())
        text = ' '.join([ev['location'], ev['description'], ev['url'], ev['extra']]).lower()
        online = next((lbl for host, lbl in MEET if host in text), None)
        loc = ' '.join(re.sub(r'\S+://\S+', '', loc).split()).strip(' ,;')       # no links: the service is enough
        if loc.lower() in ('microsoft teams meeting', 'microsoft teams', 'teams', 'zoom', 'google meet'):
            loc = ''
        out.append({'s': si, 'e': ei, 'sd': sd, 'ed': ed, 'allDay': allday, 'cals': [name],
                    'free': ev['transp'] == 'TRANSPARENT', 'title': title or '(no title)', 'loc': loc[:60],
                    'online': online, '_s': ks.timestamp(), '_e': ke.timestamp()})
    return out


def merge(events, order):
    """The same meeting in two calendars (same start, end and title) -> one event with both marks; then overlaps
    across calendars are marked as conflicts (an overlap inside one calendar is not a conflict)."""
    seen, out = {}, []
    for ev in sorted(events, key=lambda x: (not x['allDay'], x['_s'], x['_e'], x['cals'][0])):
        k = (ev['s'], ev['e'], ev['title'].casefold())
        if k in seen:
            o = seen[k]
            o['cals'] += [c for c in ev['cals'] if c not in o['cals']]
            o['free'] = o['free'] and ev['free']
            o['online'] = o['online'] or ev['online']
            o['loc'] = o['loc'] or ev['loc']
            continue
        ev = dict(ev, conflict=False)
        seen[k] = ev
        out.append(ev)
    timed = sorted((x for x in out if not x['allDay'] and not x['free'] and x['_e'] > x['_s']), key=lambda x: x['_s'])
    for i, a in enumerate(timed):
        for b in timed[i + 1:]:
            if b['_s'] >= a['_e']:
                break
            if set(a['cals']) != set(b['cals']):
                a['conflict'] = b['conflict'] = True
    for x in out:
        x['cals'] = [n for n in order if n in x['cals']]
    return out


class IcsCalendar(Connector):
    type = 'ics_calendar'
    title = 'Calendars (ICS links)'
    page = 'calendar'
    every = 300
    SETTINGS = {
        'every': Setting('int', 300, 'seconds between reads'),
        'calendars': Setting('list[table]', [], 'each: name (short, lowercase), optional label and secret', required=True),
        'days_back': Setting('int', 1, 'days before today to keep'),
        'days_ahead': Setting('int', 8, 'days after today to read'),
        'me': Setting('list[str]', [], 'your own addresses: events you declined are left out'),
        'parser': Setting('str', 'auto', 'auto (the icalendar packages when installed) or builtin',
                          choices=('auto', 'builtin', 'library')),
    }

    @classmethod
    def check(cls, cid, s):
        errs, names = [], set()
        where = f'connector "{cid}" (ics_calendar)'
        for c in s.get('calendars') or []:
            n = c.get('name')
            if not isinstance(n, str) or not RE_CALNAME.match(n):
                errs.append(f'{where}: each calendar needs a short name (lowercase letters, digits, - and _)')
                continue
            if n in names:
                errs.append(f'{where}: the calendar name "{n}" is used twice')
            names.add(n)
            for k in c:
                if k not in ('name', 'label', 'secret'):
                    hint = ' The link is a secret: load it with `wall connect` (see docs/connect-calendar.md).' if k in ('url', 'link', 'ics') else ''
                    errs.append(f'{where}: calendar "{n}" has an unknown setting "{k}".{hint}')
        if not s.get('calendars'):
            errs.append(f'{where}: list at least one calendar')
        return errs

    def cal_list(self):
        return [{'name': c['name'], 'label': c.get('label') or c['name'], 'secret': c.get('secret') or f'calendar.{c["name"]}'}
                for c in self.settings['calendars']]

    def secrets(self):
        return [c['secret'] for c in self.cal_list()]

    def __init__(self, cid, settings, ctx):
        super().__init__(cid, settings, ctx)
        self.sources = {}
        self.last = {}

    def parse(self, text, name, start, end):
        mode = self.settings.get('parser') or 'auto'
        if mode == 'library' or (mode == 'auto' and have_library()):
            raw = _library_events(text, start, end)
        else:
            raw = ics.events_between(text, start, end, self.ctx.tz)
        return to_rows(raw, name, self.ctx.tz, [a.lower() for a in self.settings.get('me') or []])

    def collect(self):
        tz = self.ctx.tz
        now = datetime.datetime.now(tz)
        start = now - datetime.timedelta(days=int(self.settings['days_back']))
        end = now + datetime.timedelta(days=int(self.settings['days_ahead']))
        at = iso()
        cals = self.cal_list()
        for c in cals:
            st = self.sources.setdefault(c['name'], {'name': c['name'], 'label': c['label']})
            url = self.ctx.secrets.get(c['secret'])
            if not url:
                st.update(connected=False, ok=False, error=None, at=None)
                self.last.pop(c['name'], None)
                continue
            st['connected'] = True
            text, err = fetch(url)
            if text is not None:
                try:
                    evs = self.parse(text, c['name'], start, end)
                except Exception as e:                         # never the link or an event: the error's kind
                    evs, err = None, f'could not read the calendar ({type(e).__name__})'
            if err:
                st.update(ok=False, error=err)                 # the last good events stay
            else:
                self.last[c['name']] = evs
                st.update(ok=True, error=None, at=at, count=len(evs))
        order = [c['name'] for c in cals]
        evs = merge([e for v in self.last.values() for e in v], order)
        evs = [e for e in evs if e['_e'] >= now.timestamp() - 86400][:400]
        sources = [dict(self.sources.get(n) or {'name': n, 'connected': False, 'ok': False}) for n in order]
        connected = [s for s in sources if s.get('connected')]
        bad = [s for s in connected if not s.get('ok')]
        self.set_status(connected=bool(connected), ok=bool(connected) and not bad, at=at,
                        error=(f'{bad[0]["name"]}: {bad[0].get("error")}' if bad else None))
        base = {'at': at, 'tz': str(tz), 'every': self.every, 'sources': sources}
        counts = dict(base, events=[{k: e[k] for k in BUSY_KEYS} for e in evs])
        detail = dict(base, events=[{k: v for k, v in e.items() if not k.startswith('_')} for e in evs], detail=True)
        return {'counts': counts, 'detail': detail}

    @staticmethod
    def safe_counts(c):
        if not isinstance(c, dict):
            return None
        src_keys = ('name', 'label', 'connected', 'ok', 'error', 'at', 'count')
        return {'at': c.get('at'), 'tz': c.get('tz'), 'every': c.get('every'),
                'sources': [{k: s.get(k) for k in src_keys if k in s} for s in c.get('sources') or [] if isinstance(s, dict)],
                'events': [{k: e.get(k) for k in BUSY_KEYS} for e in c.get('events') or [] if isinstance(e, dict)]}

    def connect(self, args, stdin, out):
        """wall connect <id> <calendar> [--force]: the link comes on stdin; tested; saved only if it is a calendar."""
        from ..secrets import read_secret_line, SecretError
        names = {c['name']: c for c in self.cal_list()}
        if not args or args[0] not in names:
            out.write(f'name a calendar: {", ".join(names) or "(none in wall.toml)"}\n')
            return 2
        c = names[args[0]]
        force = '--force' in args[1:]
        try:
            raw = read_secret_line(f'{c["name"]} ICS link (not shown): ', stdin)
        except SecretError as e:
            out.write(f'{c["name"]}: {e}\n')
            return 1
        link, why = normalize_link(raw, allow_http=self.ctx.allow_http)
        if not link:
            out.write(f'{c["name"]}: {why}. Nothing was saved.\n')
            return 1
        text, err = fetch(link)
        if text is not None:
            n = sum(1 for line in text.splitlines() if line.strip() == 'BEGIN:VEVENT')
            out.write(f'{c["name"]}: ok, {n} event{"" if n == 1 else "s"}\n')
        else:
            out.write(f'{c["name"]}: {err}\n')
            if not force:
                out.write(f'{c["name"]}: not saved (add --force to save it anyway)\n')
                return 1
        self.ctx.secrets.set(c['secret'], link)
        out.write(f'{c["name"]}: saved as secret "{c["secret"]}" (root only). Restart the wall to read it now.\n')
        return 0


if __name__ == '__main__':
    sys.exit('use: wall connect <connector> <calendar>')
