"""A demo wall with made-up data, for trying the page and for the screenshots. Nothing real is read.

    python3 tools/demo.py [shared port, default 23140]

It starts, all on 127.0.0.1:
  - the wall's shared view (counts only) on the given port,
  - the login gate (details) on the port after it; the demo password is "demo",
  - a calendar server with two made-up calendars, and fake mail servers and a fake local model (tests/fakes.py).
Its state and secrets live in a temporary folder that is deleted when you stop it (Ctrl+C).
"""
import datetime
import os
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tests'))

import fakes  # noqa: E402
from thewall import config as C  # noqa: E402
from thewall.gate import hash_password  # noqa: E402
from thewall.server import Wall  # noqa: E402

TZ = ZoneInfo('America/Chicago')


def ics(events):
    f = lambda d: d.astimezone(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    out = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//the wall demo//EN']
    for i, (start, minutes, title, where) in enumerate(events):
        out += ['BEGIN:VEVENT', f'UID:demo-{i}@example.com']
        if minutes is None:                                         # all day
            out += [f'DTSTART;VALUE=DATE:{start:%Y%m%d}', f'DTEND;VALUE=DATE:{start + datetime.timedelta(days=1):%Y%m%d}']
        else:
            out += [f'DTSTART:{f(start)}', f'DTEND:{f(start + datetime.timedelta(minutes=minutes))}']
        out += [f'SUMMARY:{title}'] + ([f'LOCATION:{where}'] if where else []) + ['END:VEVENT']
    return '\r\n'.join(out + ['END:VCALENDAR']) + '\r\n'


def calendars():
    now = datetime.datetime.now(TZ).replace(second=0, microsecond=0)
    day = now.replace(hour=0, minute=0)
    at = lambda d, h, m=0: day + datetime.timedelta(days=d, hours=h, minutes=m)
    work = ics([(now - datetime.timedelta(minutes=20), 50, 'Design review with the clinic', 'https://meet.google.com/abc-defg-hij'),
                (now + datetime.timedelta(minutes=75), 30, 'Call with a new customer', 'https://teams.microsoft.com/l/meetup-join/x'),
                (at(0, 16), 60, 'Plan the shop launch', 'Studio'),
                (at(1, 9), 30, 'Standup', ''), (at(1, 14), 90, 'Workshop: booking form', 'Studio'),
                (at(2, 9), 30, 'Standup', ''), (at(2, 11), 60, 'Quarterly numbers', ''),
                (at(3, 9), 30, 'Standup', ''), (at(4, 10), 45, 'Interview: designer', ''),
                (day.date() + datetime.timedelta(days=5), None, 'Studio closed', '')])
    home = ics([(at(0, 18, 30), 60, 'Soccer practice', 'Park field 2'),
                (now + datetime.timedelta(minutes=80), 30, 'Pick up the bike', ''),
                (at(1, 19), 90, 'Dinner with friends', ''), (at(3, 8), 30, 'Dentist', 'Main St clinic'),
                (day.date() + datetime.timedelta(days=4), None, 'School holiday', ''), (at(6, 10), 120, 'Farmers market', '')])
    return {'/work.ics': work, '/home.ics': home}


def serve_calendars(files):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            b = files.get(self.path, '').encode()
            self.send_response(200 if b else 404)
            self.send_header('Content-Type', 'text/calendar')
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f'http://127.0.0.1:{srv.server_address[1]}'


def fake_machine(folder):
    """A made-up Linux machine (a /proc and /sys of its own) so the numbers are the same on every computer."""
    files = {'proc/meminfo': 'MemTotal: 16303580 kB\nMemAvailable: 9951790 kB\n', 'proc/loadavg': '0.42 0.38 0.30 1/200 9\n',
             'proc/uptime': '1036800.0 1.0\n', 'proc/stat': 'cpu  100 0 100 800 0 0 0 0 0 0\n',
             'sys/class/thermal/thermal_zone0/type': 'x86_pkg_temp\n', 'sys/class/thermal/thermal_zone0/temp': '47000\n'}
    for p, t in files.items():
        os.makedirs(os.path.dirname(os.path.join(folder, p)), exist_ok=True)
        with open(os.path.join(folder, p), 'w') as f:
            f.write(t)

    def tick():
        n = 0
        while True:
            n += 1
            with open(os.path.join(folder, 'proc/stat'), 'w') as f:
                f.write(f'cpu  {100 + n * 30} 0 {100 + n * 10} {800 + n * 160} 0 0 0 0 0 0\n')
            with open(os.path.join(folder, 'sys/class/thermal/thermal_zone0/temp'), 'w') as f:
                f.write(f'{47000 + (n % 7) * 600}\n')
            time.sleep(2)
    threading.Thread(target=tick, daemon=True).start()


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 23140
    tmp = tempfile.mkdtemp(prefix='wall-demo-')
    try:
        cal = serve_calendars(calendars())
        fk = fakes.start()
        fb = f'http://127.0.0.1:{fk.server_address[1]}'
        machine = os.path.join(tmp, 'machine')
        fake_machine(machine)
        raw = {
            'title': 'Example Studio', 'timezone': 'America/Chicago', 'pages': ['main', 'calendar', 'mail', 'machines'],
            'server': {'listen': f'127.0.0.1:{port}', 'state_dir': os.path.join(tmp, 'state'), 'secrets_dir': os.path.join(tmp, 'secrets')},
            'privacy': {'gate': 'login', 'login': {'listen': f'127.0.0.1:{port + 1}', 'secure_cookie': False}},
            'screens': [{'name': 'office', 'pages': ['main', 'calendar', 'mail'], 'rotate_seconds': 60}],
            'local_model': {'url': fb + '/v1/chat/completions', 'model': 'demo', 'api_key_secret': 'local_model.key'},
            'connectors': [
                {'id': 'calendars', 'type': 'ics_calendar', 'parser': 'builtin', 'me': ['owner@example.com'],
                 'calendars': [{'name': 'work'}, {'name': 'home'}]},
                {'id': 'mail', 'type': 'mail', 'owner': 'the owner of Example Studio', 'digest_at': '00:00',
                 'me_addresses': ['owner@example.com'], 'me_domains': ['example.com', 'example.org'],
                 'aliases': {'hello@example.com': 'Sales', 'support@example.com': 'Support', '@example.org': 'Shop'},
                 'mailboxes': [{'name': 'work', 'provider': 'microsoft', 'client_id': 'demo', 'authority': fb + '/ms/common',
                                'graph_base': fb + '/graph/v1.0'},
                               {'name': 'shop', 'provider': 'gmail_api', 'client_id': 'demo', 'auth_url': fb + '/google/auth',
                                'token_url': fb + '/google/token', 'gmail_base': fb + '/gmail/v1'}]},
                {'id': 'server', 'type': 'machine_stats', 'label': 'Office server', 'root': machine, 'disks': {'system': '/'}},
            ]}
        os.makedirs(os.path.join(tmp, 'local'))
        cfg, errs = C.validate(raw, os.path.join(tmp, 'local'))
        if errs:
            sys.exit('demo config: ' + '; '.join(errs))
        w = Wall(cfg, allow_http=True)
        s = w.secrets
        s.set('calendar.work', cal + '/work.ics')
        s.set('calendar.home', cal + '/home.ics')
        s.set('local_model.key', fakes.MODEL_KEY)
        s.set_json('mail.work.token', {'refresh_token': 'rt-work-1', 'address': 'owner@example.com'})
        s.set_json('mail.shop.token', {'refresh_token': 'rt-shop-1', 'address': 'owner@example.org'})
        s.set('mail.shop.client_secret', 'gsecret')
        s.set('owner.login', hash_password('demo'))
        print(f'shared view: http://127.0.0.1:{port}/   details: http://127.0.0.1:{port + 1}/login (password: demo)', flush=True)
        w.serve()
    except KeyboardInterrupt:
        pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
