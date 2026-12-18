"""Calendars: the built-in ICS reader (recurrence, time zones, exceptions), rows, conflicts, the connector end to end
(busy-only counts, titles in detail), and `wall connect` for a calendar link (tested, saved 600, never printed)."""
import datetime
import io
import os
import stat
import unittest
from zoneinfo import ZoneInfo

from helpers import FileServer, make_wall, rm, tmpdir
from thewall.connectors import ics
from thewall.connectors.ics_calendar import merge, normalize_link, to_rows

TZ = ZoneInfo('America/Chicago')
W0 = datetime.datetime(2026, 12, 14, 0, 0, tzinfo=TZ)        # a Monday
W1 = W0 + datetime.timedelta(days=14)


def cal(*events, extra=''):
    return 'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\n' + extra + ''.join(
        'BEGIN:VEVENT\r\n' + e.strip().replace('\n', '\r\n') + '\r\nEND:VEVENT\r\n' for e in events) + 'END:VCALENDAR\r\n'


def starts(text, a=W0, b=W1):
    return [(e['start'], e['summary']) for e in sorted(ics.events_between(text, a, b, TZ), key=lambda e: str(e['start']))]


class Reader(unittest.TestCase):
    def test_utc_tzid_floating_allday_and_folding(self):
        t = cal("""UID:1
DTSTART:20261215T150000Z
DTEND:20261215T160000Z
SUMMARY:Dentist for the
  kids""", """UID:2
DTSTART;TZID=America/New_York:20261216T090000
DTEND;TZID=America/New_York:20261216T093000
SUMMARY:Call""", """UID:3
DTSTART;VALUE=DATE:20261218
DTEND;VALUE=DATE:20261220
SUMMARY:Trip""", """UID:4
DTSTART;TZID="Pacific Standard Time":20261217T100000
DURATION:PT45M
SUMMARY:Outlook meeting""")
        ev = {e['summary']: e for e in ics.events_between(t, W0, W1, TZ)}
        self.assertEqual(ev['Dentist for the kids']['start'].astimezone(TZ).hour, 9)
        self.assertEqual(ev['Call']['start'].astimezone(TZ).hour, 8)
        self.assertEqual(ev['Trip']['start'], datetime.date(2026, 12, 18))
        self.assertEqual(ev['Trip']['end'], datetime.date(2026, 12, 20))
        self.assertEqual(ev['Outlook meeting']['start'].astimezone(TZ).hour, 12)
        self.assertEqual(ev['Outlook meeting']['end'] - ev['Outlook meeting']['start'], datetime.timedelta(minutes=45))

    def test_weekly_byday_count_exdate_and_moved_instance(self):
        t = cal("""UID:w
DTSTART;TZID=America/Chicago:20261214T080000
DTEND;TZID=America/Chicago:20261214T083000
RRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=4
EXDATE;TZID=America/Chicago:20261216T080000
SUMMARY:Standup""", """UID:w
RECURRENCE-ID;TZID=America/Chicago:20261221T080000
DTSTART;TZID=America/Chicago:20261221T110000
DTEND;TZID=America/Chicago:20261221T113000
SUMMARY:Standup (moved)""")
        got = [(s.strftime('%m-%d %H'), n) for s, n in starts(t)]
        self.assertEqual(got, [('12-14 08', 'Standup'), ('12-21 11', 'Standup (moved)'), ('12-23 08', 'Standup')])

    def test_daily_until_interval_and_dst(self):
        t = cal("""UID:d
DTSTART;TZID=America/Chicago:20261028T070000
DTEND;TZID=America/Chicago:20261028T071500
RRULE:FREQ=DAILY;INTERVAL=2;UNTIL=20261105T235959Z
SUMMARY:Walk""")
        a = datetime.datetime(2026, 10, 27, tzinfo=TZ)
        got = [s for s, _ in starts(t, a, a + datetime.timedelta(days=14))]
        self.assertEqual([s.day for s in got], [28, 30, 1, 3, 5])
        self.assertTrue(all(s.hour == 7 for s in got))                # wall-clock time kept across the DST change
        self.assertNotEqual(got[0].utcoffset(), got[-1].utcoffset())

    def test_monthly_last_friday_and_yearly(self):
        t = cal("""UID:m
DTSTART;TZID=America/Chicago:20260130T170000
RRULE:FREQ=MONTHLY;BYDAY=-1FR
SUMMARY:Payday""", """UID:y
DTSTART;VALUE=DATE:20101225
RRULE:FREQ=YEARLY
SUMMARY:Holiday""")
        got = starts(t)
        self.assertIn((datetime.date(2026, 12, 25), 'Holiday'), got)
        fri = [s for s, n in got if n == 'Payday']
        self.assertEqual([(s.month, s.day) for s in fri], [(12, 25)])

    def test_bad_lines_are_skipped(self):
        t = cal("""UID:x
DTSTART:notadate
SUMMARY:Broken""", """UID:ok
DTSTART:20261215T150000Z
SUMMARY:Fine""")
        self.assertEqual([n for _, n in starts(t)], ['Fine'])


class Rows(unittest.TestCase):
    def test_cancelled_declined_meeting_links_and_conflicts(self):
        t = cal("""UID:a
DTSTART:20261215T150000Z
DTEND:20261215T160000Z
SUMMARY:Review
LOCATION:https://teams.microsoft.com/l/meetup-join/abc""", """UID:b
DTSTART:20261215T153000Z
DTEND:20261215T163000Z
SUMMARY:School play
LOCATION:Main hall""", """UID:c
DTSTART:20261215T170000Z
DTEND:20261215T180000Z
STATUS:CANCELLED
SUMMARY:Gone""", """UID:d
DTSTART:20261215T190000Z
DTEND:20261215T200000Z
ATTENDEE;PARTSTAT=DECLINED:mailto:owner@example.com
SUMMARY:Declined""")
        a = to_rows(ics.events_between(t, W0, W1, TZ), 'work', TZ, ['owner@example.com'])
        titles = {r['title']: r for r in a}
        self.assertEqual(set(titles), {'Review', 'School play'})
        self.assertEqual(titles['Review']['online'], 'Teams')
        self.assertEqual(titles['Review']['loc'], '')                  # links never shown
        b = to_rows(ics.events_between(cal("""UID:z
DTSTART:20261215T150000Z
DTEND:20261215T160000Z
SUMMARY:Review"""), W0, W1, TZ), 'home', TZ, [])
        rows = merge([titles['Review'], titles['School play']] + b, ['work', 'home'])
        review = next(r for r in rows if r['title'] == 'Review')
        self.assertEqual(review['cals'], ['work', 'home'])            # the same meeting in two calendars: one row
        self.assertTrue(review['conflict'])                            # overlaps School play from another calendar

    def test_links(self):
        self.assertEqual(normalize_link('webcal://p01.example.com/x.ics')[0], 'https://p01.example.com/x.ics')
        self.assertIsNone(normalize_link('http://example.com/x.ics')[0])
        self.assertIsNone(normalize_link('https://example.com/a b')[0])


class Connector(unittest.TestCase):
    def setUp(self):
        self.tmp = tmpdir()
        now = datetime.datetime.now(TZ).replace(minute=0, second=0, microsecond=0)
        f = lambda d: d.astimezone(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        self.ics = cal(f"""UID:1
DTSTART:{f(now + datetime.timedelta(hours=2))}
DTEND:{f(now + datetime.timedelta(hours=3))}
SUMMARY:Secret surgery consult""")
        self.fs = FileServer(self.ics)
        self.wall = make_wall(self.tmp, connectors=[{'id': 'family', 'type': 'ics_calendar', 'parser': 'builtin',
                                                     'calendars': [{'name': 'family'}, {'name': 'school'}]}])
        self.con = self.wall.connectors[0]

    def tearDown(self):
        self.fs.close()
        rm(self.tmp)

    def test_not_connected_then_connect_then_busy_only(self):
        r = self.con.collect()
        self.assertFalse(r['counts']['sources'][0]['connected'])
        out = io.StringIO()
        rc = self.con.connect(['family'], io.StringIO(self.fs.url + '\n'), out)
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn('ok, 1 event', out.getvalue())
        self.assertNotIn(self.fs.url, out.getvalue())
        p = os.path.join(self.tmp, 'secrets', 'calendar.family')
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        self.wall.collect_one(self.con)
        counts = self.wall.data()['connectors']['family']['counts']
        self.assertEqual(len(counts['events']), 1)
        self.assertNotIn('Secret surgery', repr(counts))
        self.assertNotIn('127.0.0.1', repr(self.wall.data()))
        self.assertEqual(self.wall.detail()['connectors']['family']['events'][0]['title'], 'Secret surgery consult')
        self.assertTrue(self.con.status()['ok'])

    def test_a_broken_link_keeps_the_last_events_and_says_why(self):
        self.con.ctx.secrets.set('calendar.family', self.fs.url)
        self.con.collect()
        self.fs.status = 404
        r = self.con.collect()
        src = r['counts']['sources'][0]
        self.assertEqual((src['ok'], src['error']), (False, 'HTTP 404'))
        self.assertEqual(len(r['counts']['events']), 1)

    def test_not_a_calendar_is_not_saved(self):
        self.fs.body = '<html>login</html>'
        out = io.StringIO()
        self.assertEqual(self.con.connect(['school'], io.StringIO(self.fs.url + '\n'), out), 1)
        self.assertIn('not a calendar', out.getvalue())
        self.assertFalse(self.con.ctx.secrets.exists('calendar.school'))


if __name__ == '__main__':
    unittest.main()
