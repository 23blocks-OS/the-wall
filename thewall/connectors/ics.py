"""A small iCalendar (RFC 5545) reader in the Python standard library, for when python3-icalendar and
python3-recurring-ical-events are not installed. It covers what calendar links from Google, Microsoft and Apple
publish: VEVENT with DTSTART/DTEND/DURATION (dates, UTC, TZID and floating times), RRULE (DAILY, WEEKLY, MONTHLY,
YEARLY with INTERVAL, COUNT, UNTIL, BYDAY, BYMONTHDAY, BYMONTH), EXDATE, RECURRENCE-ID overrides, STATUS, TRANSP and
ATTENDEE. Anything it cannot read is skipped, never guessed.

events_between(text, start, end, tz) -> list of plain dicts (see Event below), one per occurrence.
"""
import datetime
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# The Windows names that Outlook and Exchange put in TZID, for the zones people use most. Others fall back to the
# calendar's X-WR-TIMEZONE or the wall's own time zone.
WINDOWS_TZ = {
    'UTC': 'UTC', 'GMT Standard Time': 'Europe/London', 'W. Europe Standard Time': 'Europe/Berlin',
    'Romance Standard Time': 'Europe/Paris', 'Central Europe Standard Time': 'Europe/Budapest',
    'E. Europe Standard Time': 'Europe/Bucharest', 'Eastern Standard Time': 'America/New_York',
    'Central Standard Time': 'America/Chicago', 'Mountain Standard Time': 'America/Denver',
    'US Mountain Standard Time': 'America/Phoenix', 'Pacific Standard Time': 'America/Los_Angeles',
    'Alaskan Standard Time': 'America/Anchorage', 'Hawaiian Standard Time': 'Pacific/Honolulu',
    'SA Pacific Standard Time': 'America/Bogota', 'Central America Standard Time': 'America/Guatemala',
    'Mexico Standard Time': 'America/Mexico_City', 'Central Standard Time (Mexico)': 'America/Mexico_City',
    'Argentina Standard Time': 'America/Argentina/Buenos_Aires', 'E. South America Standard Time': 'America/Sao_Paulo',
    'Pacific SA Standard Time': 'America/Santiago', 'SA Western Standard Time': 'America/La_Paz',
    'Venezuela Standard Time': 'America/Caracas', 'India Standard Time': 'Asia/Kolkata',
    'China Standard Time': 'Asia/Shanghai', 'Tokyo Standard Time': 'Asia/Tokyo',
    'AUS Eastern Standard Time': 'Australia/Sydney', 'New Zealand Standard Time': 'Pacific/Auckland',
    'Atlantic Standard Time': 'America/Halifax', 'Canada Central Standard Time': 'America/Regina',
}
WEEKDAYS = ['MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU']
MAX_STEPS = 20000


class Prop:
    __slots__ = ('name', 'params', 'value')

    def __init__(self, name, params, value):
        self.name, self.params, self.value = name, params, value


def unfold(text):
    lines = []
    for raw in text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        if raw[:1] in (' ', '\t') and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _split_params(head):
    """'DTSTART;TZID="Pacific Standard Time";VALUE=DATE-TIME' -> ('DTSTART', {'TZID': ..., 'VALUE': ...})"""
    parts, buf, q = [], '', False
    for ch in head:
        if ch == '"':
            q = not q
        elif ch == ';' and not q:
            parts.append(buf)
            buf = ''
            continue
        buf += ch
    parts.append(buf)
    params = {}
    for p in parts[1:]:
        if '=' in p:
            k, v = p.split('=', 1)
            params[k.upper()] = v.strip('"')
    return parts[0].upper(), params


def parse_line(line):
    q, i = False, 0
    for i, ch in enumerate(line):           # the first ':' outside quotes ends the name and parameters
        if ch == '"':
            q = not q
        elif ch == ':' and not q:
            break
    else:
        return None
    name, params = _split_params(line[:i])
    return Prop(name, params, line[i + 1:])


def components(text):
    """-> (calendar-level props, [VEVENT props lists])"""
    cal, events, stack, cur = [], [], [], None
    for line in unfold(text):
        p = parse_line(line)
        if not p:
            continue
        if p.name == 'BEGIN':
            stack.append(p.value.upper())
            if p.value.upper() == 'VEVENT':
                cur = []
            continue
        if p.name == 'END':
            if stack and stack[-1] == 'VEVENT' and cur is not None:
                events.append(cur)
                cur = None
            if stack:
                stack.pop()
            continue
        if stack and stack[-1] == 'VEVENT' and cur is not None:
            cur.append(p)
        elif stack == ['VCALENDAR']:
            cal.append(p)
    return cal, events


def unescape(v):
    return re.sub(r'\\([\\;,nN])', lambda m: '\n' if m.group(1) in 'nN' else m.group(1), v)


def zone(name, fallback):
    if not name:
        return fallback
    name = name.strip()
    try:
        return ZoneInfo(WINDOWS_TZ.get(name, name))
    except (ZoneInfoNotFoundError, ValueError):
        m = re.search(r'([A-Z][a-z]+/[A-Za-z_]+(?:/[A-Za-z_]+)?)', name)     # "/mozilla.org/.../Europe/Paris"
        if m:
            try:
                return ZoneInfo(m.group(1))
            except (ZoneInfoNotFoundError, ValueError):
                pass
        return fallback


def parse_dt(prop, tz):
    """-> a date, or an aware datetime. Floating times take tz."""
    v = prop.value.strip()
    if prop.params.get('VALUE', '').upper() == 'DATE' or re.fullmatch(r'\d{8}', v):
        return datetime.date(int(v[:4]), int(v[4:6]), int(v[6:8]))
    m = re.fullmatch(r'(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)?(Z?)', v)
    if not m:
        raise ValueError('bad date-time')
    d = datetime.datetime(*(int(x) for x in m.groups()[:5]), int(m.group(6) or 0))
    if m.group(7):
        return d.replace(tzinfo=datetime.timezone.utc)
    return d.replace(tzinfo=zone(prop.params.get('TZID'), tz))


def parse_dt_list(prop, tz):
    out = []
    for part in prop.value.split(','):
        try:
            out.append(parse_dt(Prop(prop.name, prop.params, part), tz))
        except ValueError:
            pass
    return out


def parse_duration(v):
    m = re.fullmatch(r'([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?', v.strip())
    if not m:
        raise ValueError('bad duration')
    sign = -1 if m.group(1) == '-' else 1
    w, d, h, mi, s = (int(x or 0) for x in m.groups()[1:])
    return sign * datetime.timedelta(weeks=w, days=d, hours=h, minutes=mi, seconds=s)


def parse_rrule(v):
    r = {}
    for part in v.split(';'):
        if '=' in part:
            k, val = part.split('=', 1)
            r[k.upper()] = val.upper()
    return r


def _last_day(y, m):
    nxt = datetime.date(y + (m == 12), m % 12 + 1, 1)
    return (nxt - datetime.timedelta(days=1)).day


def _nth_weekdays(y, m, spec):
    """BYDAY in a month: 'MO' (every Monday), '2TU', '-1FR' -> list of dates."""
    mm = re.fullmatch(r'([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)', spec)
    if not mm:
        return []
    wd = WEEKDAYS.index(mm.group(2))
    days = [datetime.date(y, m, d) for d in range(1, _last_day(y, m) + 1) if datetime.date(y, m, d).weekday() == wd]
    if not mm.group(1):
        return days
    n = int(mm.group(1))
    try:
        return [days[n - 1 if n > 0 else n]]
    except IndexError:
        return []


def _add_months(y, m, n):
    t = y * 12 + (m - 1) + n
    return t // 12, t % 12 + 1


def occurrences(dtstart, rule, end_limit):
    """Start dates or datetimes of a recurring event, from dtstart, up to end_limit (exclusive), in order."""
    freq = rule.get('FREQ')
    interval = max(1, int(rule.get('INTERVAL') or 1))
    count = int(rule['COUNT']) if rule.get('COUNT', '').isdigit() else None
    until = None
    if rule.get('UNTIL'):
        try:
            until = parse_dt(Prop('UNTIL', {}, rule['UNTIL']), datetime.timezone.utc)
        except ValueError:
            until = None
    byday = [x for x in rule.get('BYDAY', '').split(',') if x]
    bymd = [int(x) for x in rule.get('BYMONTHDAY', '').split(',') if re.fullmatch(r'-?\d{1,2}', x)]
    bymonth = [int(x) for x in rule.get('BYMONTH', '').split(',') if x.isdigit()]
    is_dt = isinstance(dtstart, datetime.datetime)
    d0 = dtstart.date() if is_dt else dtstart

    def at(d):
        return datetime.datetime.combine(d, dtstart.timetz()) if is_dt else d

    def past_until(x):
        if until is None:
            return False
        if is_dt:
            u = until if isinstance(until, datetime.datetime) else datetime.datetime.combine(until, datetime.time(23, 59, 59), dtstart.tzinfo)
            return x > u
        u = until.date() if isinstance(until, datetime.datetime) else until
        return x > u

    def lim(x):
        return x >= end_limit if is_dt == isinstance(end_limit, datetime.datetime) else False

    def period_dates(k):
        if freq == 'DAILY':
            return [d0 + datetime.timedelta(days=k * interval)]
        if freq == 'WEEKLY':
            monday = d0 - datetime.timedelta(days=d0.weekday()) + datetime.timedelta(weeks=k * interval)
            wds = [WEEKDAYS.index(x[-2:]) for x in byday if x[-2:] in WEEKDAYS] or [d0.weekday()]
            return sorted(monday + datetime.timedelta(days=w) for w in set(wds))
        if freq == 'MONTHLY':
            y, m = _add_months(d0.year, d0.month, k * interval)
            if byday:
                ds = sorted({d for spec in byday for d in _nth_weekdays(y, m, spec)})
            else:
                ds = []
                for md in (bymd or [d0.day]):
                    day = md if md > 0 else _last_day(y, m) + md + 1
                    if 1 <= day <= _last_day(y, m):
                        ds.append(datetime.date(y, m, day))
            return sorted(ds)
        if freq == 'YEARLY':
            y = d0.year + k * interval
            ds = []
            for m in (bymonth or [d0.month]):
                if byday:
                    ds += [d for spec in byday for d in _nth_weekdays(y, m, spec)]
                else:
                    for md in (bymd or [d0.day]):
                        day = md if md > 0 else _last_day(y, m) + md + 1
                        if 1 <= day <= _last_day(y, m):
                            ds.append(datetime.date(y, m, day))
            return sorted(set(ds))
        return []

    if freq not in ('DAILY', 'WEEKLY', 'MONTHLY', 'YEARLY'):
        yield dtstart
        return
    n = 0
    for k in range(MAX_STEPS):
        for d in period_dates(k):
            if d < d0:
                continue
            x = at(d)
            if past_until(x):
                return
            if count is not None and n >= count:
                return
            n += 1
            if lim(x):
                return
            yield x


def _utc_key(x):
    if isinstance(x, datetime.datetime):
        return x.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return x


def events_between(text, start, end, tz):
    """All event occurrences that overlap [start, end). start and end are aware datetimes.
    -> list of dicts: start, end (date or aware datetime), summary, location, description, url, status, transp,
       attendees [(address lower case, PARTSTAT upper case)], extra (text of conference properties), calname."""
    cal, vevents = components(text)
    calname = next((unescape(p.value) for p in cal if p.name == 'X-WR-CALNAME'), '')
    caltz = zone(next((p.value for p in cal if p.name == 'X-WR-TIMEZONE'), None), tz)
    masters, overrides = [], {}
    for props in vevents:
        get = {}
        for p in props:
            get.setdefault(p.name, []).append(p)
        if 'DTSTART' not in get:
            continue
        uid = get.get('UID', [Prop('UID', {}, '')])[0].value
        if 'RECURRENCE-ID' in get:
            try:
                rid = parse_dt(get['RECURRENCE-ID'][0], caltz)
            except ValueError:
                continue
            overrides.setdefault(uid, {})[_utc_key(rid)] = get
        else:
            masters.append((uid, get))
    out = []

    def emit(get, s, length):
        e = s + length
        if isinstance(s, datetime.datetime):
            os_, oe = s, e
        else:
            os_ = datetime.datetime(s.year, s.month, s.day, tzinfo=tz)
            oe = datetime.datetime(e.year, e.month, e.day, tzinfo=tz)
        if oe <= start and not (oe == os_ and os_ >= start) or os_ >= end:
            return
        one = lambda k: unescape(get[k][0].value) if k in get else ''
        att = []
        for p in get.get('ATTENDEE', []):
            att.append((p.value.lower().removeprefix('mailto:').strip(), p.params.get('PARTSTAT', '').upper()))
        extra = ' '.join(one(k) for k in ('X-GOOGLE-CONFERENCE', 'X-MICROSOFT-SKYPETEAMSMEETINGURL',
                                           'X-MICROSOFT-ONLINEMEETINGCONFLINK'))
        out.append({'start': s, 'end': e, 'summary': one('SUMMARY'), 'location': one('LOCATION'),
                    'description': one('DESCRIPTION'), 'url': one('URL'), 'status': one('STATUS').upper(),
                    'transp': one('TRANSP').upper(), 'attendees': att, 'extra': extra, 'calname': calname})

    def length_of(get, s):
        try:
            if 'DTEND' in get:
                e = parse_dt(get['DTEND'][0], caltz)
                if isinstance(s, datetime.datetime) != isinstance(e, datetime.datetime):
                    e = e.date() if isinstance(e, datetime.datetime) else datetime.datetime.combine(e, datetime.time(), s.tzinfo)
                return max(e - s, datetime.timedelta(0))
            if 'DURATION' in get:
                return max(parse_duration(get['DURATION'][0].value), datetime.timedelta(0))
        except ValueError:
            pass
        return datetime.timedelta(days=1) if not isinstance(s, datetime.datetime) else datetime.timedelta(0)

    for uid, get in masters:
        try:
            s0 = parse_dt(get['DTSTART'][0], caltz)
        except ValueError:
            continue
        length = length_of(get, s0)
        ov = overrides.pop(uid, {})
        if 'RRULE' not in get:
            emit(get, s0, length)
            continue
        ex = set()
        for p in get.get('EXDATE', []):
            ex |= {_utc_key(x) for x in parse_dt_list(p, caltz)}
        rdates = []
        for p in get.get('RDATE', []):
            rdates += parse_dt_list(p, caltz)
        limit = end if isinstance(s0, datetime.datetime) else end.astimezone(tz).date() + datetime.timedelta(days=1)
        starts = list(occurrences(s0, parse_rrule(get['RRULE'][0].value), limit)) + rdates
        for s in starts:
            k = _utc_key(s)
            if k in ex:
                continue
            if k in ov:
                g2 = ov.pop(k)
                try:
                    s2 = parse_dt(g2['DTSTART'][0], caltz)
                except ValueError:
                    continue
                emit(g2, s2, length_of(g2, s2))
            else:
                emit(get, s, length)
        for g2 in ov.values():                        # moved instances whose original time is outside the rule's list
            try:
                s2 = parse_dt(g2['DTSTART'][0], caltz)
            except ValueError:
                continue
            emit(g2, s2, length_of(g2, s2))
    for ov in overrides.values():                     # overrides without a master in this file
        for g2 in ov.values():
            try:
                s2 = parse_dt(g2['DTSTART'][0], caltz)
            except ValueError:
                continue
            emit(g2, s2, length_of(g2, s2))
    return out
