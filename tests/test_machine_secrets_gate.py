"""Machine stats from a fake /proc and /sys; the secrets CLI (stdin, no echo, 600); the privacy gate (the shared TCP
port never serves detail; the owner socket does only for the right login and device; the login gate)."""
import http.client
import io
import json
import os
import socket
import stat
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

from helpers import ROOT, make_wall, rm, tmpdir
from thewall import secrets as S
from thewall.gate import check_password, hash_password, tailscale_allowed


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        f.write(text)


class Machine(unittest.TestCase):
    def test_linux_tree(self):
        tmp = tmpdir()
        try:
            r = os.path.join(tmp, 'root')
            write(f'{r}/proc/meminfo', 'MemTotal:       16303580 kB\nMemFree:  1000 kB\nMemAvailable:    8151790 kB\n')
            write(f'{r}/proc/loadavg', '0.52 0.40 0.30 1/200 999\n')
            write(f'{r}/proc/uptime', '7200.5 100.0\n')
            write(f'{r}/proc/stat', 'cpu  100 0 100 800 0 0 0 0 0 0\n')
            write(f'{r}/sys/class/thermal/thermal_zone0/type', 'acpitz\n')
            write(f'{r}/sys/class/thermal/thermal_zone0/temp', '30000\n')
            write(f'{r}/sys/class/thermal/thermal_zone1/type', 'x86_pkg_temp\n')
            write(f'{r}/sys/class/thermal/thermal_zone1/temp', '61000\n')
            w = make_wall(tmp, connectors=[{'id': 'box', 'type': 'machine_stats', 'root': r, 'label': 'Office server', 'disks': {'system': '/'}}])
            con = w.connectors[0]
            c = con.collect()['counts']
            self.assertEqual((c['temp'], c['load'], c['memTotal'], c['memFree'], c['uptime']), (61, 0.52, 15.5, 7.8, 7200))
            self.assertIsNone(c['cpu'])                                   # needs two readings
            write(f'{r}/proc/stat', 'cpu  200 0 200 1400 0 0 0 0 0 0\n')
            c = con.collect()['counts']
            self.assertEqual(c['cpu'], 25.0)
            self.assertGreater(c['disks']['system']['total'], 0)
            safe = con.safe_counts(dict(c, secret='x'))
            self.assertNotIn('secret', safe)
            # no thermal zone named for the CPU: hwmon coretemp
            rm(f'{r}/sys/class/thermal')
            write(f'{r}/sys/class/hwmon/hwmon2/name', 'coretemp\n')
            write(f'{r}/sys/class/hwmon/hwmon2/temp1_input', '55000\n')
            write(f'{r}/sys/class/hwmon/hwmon2/temp2_input', '58000\n')
            self.assertEqual(con.collect()['counts']['temp'], 58)
        finally:
            rm(tmp)


class Secrets(unittest.TestCase):
    def setUp(self):
        self.tmp = tmpdir()
        self.dir = os.path.join(self.tmp, 'secrets')

    def tearDown(self):
        rm(self.tmp)

    def cli(self, *args, input=None):
        env = dict(os.environ, WALL_SECRETS_DIR=self.dir)
        return subprocess.run([sys.executable, '-m', 'thewall', 'secret', *args],
                              cwd=ROOT, env=env, input=input, capture_output=True, text=True, timeout=30)

    def test_set_from_stdin_600_and_never_printed(self):
        value = 'xq-VERY-secret-value-42'
        r = self.cli('set', 'mail.home.password', input=value + '\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn(value, r.stdout + r.stderr)
        p = os.path.join(self.dir, 'mail.home.password')
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.dir).st_mode), 0o700)
        with open(p) as f:
            self.assertEqual(f.read(), value)
        r = self.cli('list')
        self.assertEqual(r.stdout.strip(), 'mail.home.password')
        self.assertNotIn(value, r.stdout)
        self.assertIn('removed', self.cli('rm', 'mail.home.password').stdout)
        self.assertFalse(os.path.exists(p))

    def test_import_lines_and_bad_names(self):
        r = self.cli('import', input='# my secrets\ncalendar.family https://example.com/private-abc/basic.ics\nBad/Name x\nlocal_model.key k-123\n')
        self.assertEqual(r.returncode, 0)
        self.assertNotIn('private-abc', r.stdout + r.stderr)
        self.assertNotIn('k-123', r.stdout + r.stderr)
        self.assertIn('2 secrets saved', r.stdout)
        self.assertIn('line 3', r.stdout)
        self.assertEqual(S.SecretStore(self.dir).get('local_model.key'), 'k-123')

    def test_empty_stdin_and_bad_name(self):
        self.assertNotEqual(self.cli('set', 'x', input='').returncode, 0)
        r = self.cli('set', '../etc/passwd', input='v\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'etc')))

    def test_a_terminal_gets_a_hidden_prompt(self):
        tty = mock.Mock()
        tty.isatty.return_value = True
        with mock.patch('getpass.getpass', return_value='hidden-v') as gp:
            self.assertEqual(S.read_secret_line('x: ', tty), 'hidden-v')
        gp.assert_called_once()                                          # getpass: no echo
        tty.readline.assert_not_called()


class Gate(unittest.TestCase):
    """The server: counts on the shared port, detail only on the owner socket to the right login and device."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tmpdir()
        cls.wall = make_wall(cls.tmp, gate='tailscale', connectors=[{'id': 'box', 'type': 'machine_stats'}])
        with cls.wall.lock:
            cls.wall.results['box'] = {'counts': {'label': 'x'}, 'detail': {'who': 'PRIVATE-DETAIL'}}
        cls.tcp = ThreadingHTTPServer(('127.0.0.1', 0), cls.wall.handler('shared'))
        threading.Thread(target=cls.tcp.serve_forever, daemon=True).start()
        cls.sock = cls.wall.socket_server()
        threading.Thread(target=cls.sock.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.tcp.server_address[1]}'

    @classmethod
    def tearDownClass(cls):
        cls.tcp.shutdown()
        cls.sock.shutdown()
        rm(cls.tmp)

    def tcp_get(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def sock_get(self, path, login=None, ip=None):
        s = socket.socket(socket.AF_UNIX)
        s.connect(self.wall.cfg['privacy']['tailscale']['socket'])
        h = f'GET {path} HTTP/1.0\r\nHost: wall\r\n'
        if login:
            h += f'Tailscale-User-Login: {login}\r\n'
        if ip:
            h += f'X-Forwarded-For: {ip}\r\n'
        s.sendall((h + '\r\n').encode())
        out = b''
        while True:
            b = s.recv(65536)
            if not b:
                break
            out += b
        s.close()
        head, _, body = out.partition(b'\r\n\r\n')
        return int(head.split()[1]), body

    def test_tcp_never_serves_detail_whatever_the_headers(self):
        for h in ({}, {'Tailscale-User-Login': 'owner@example.com', 'X-Forwarded-For': '192.0.2.10'}):
            code, body = self.tcp_get('/detail.json', h)
            self.assertEqual(code, 403)
            self.assertNotIn(b'PRIVATE-DETAIL', body)
        code, body = self.tcp_get('/data.json')
        self.assertEqual(code, 200)
        self.assertNotIn(b'PRIVATE-DETAIL', body)
        self.assertFalse(json.loads(self.tcp_get('/api/whoami', {'Tailscale-User-Login': 'owner@example.com'})[1])['detail'])

    def test_socket_with_login_and_device_gets_detail(self):
        code, body = self.sock_get('/detail.json', 'Owner@Example.com', '192.0.2.10')
        self.assertEqual(code, 200)
        self.assertIn(b'PRIVATE-DETAIL', body)

    def test_socket_refuses_other_device_login_or_none(self):
        for login, ip in (('owner@example.com', '192.0.2.99'), ('guest@example.com', '192.0.2.10'), (None, None)):
            code, body = self.sock_get('/detail.json', login, ip)
            self.assertEqual(code, 403, (login, ip))
            self.assertNotIn(b'PRIVATE-DETAIL', body)

    def test_socket_is_owner_only(self):
        p = self.wall.cfg['privacy']['tailscale']['socket']
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)

    def test_config_page_and_files(self):
        code, body = self.tcp_get('/api/config')
        self.assertEqual(code, 200)
        for s in (b'owner@example.com', b'192.0.2.10', b'sock'):
            self.assertNotIn(s, body)
        self.assertEqual(self.tcp_get('/')[0], 200)
        self.assertEqual(self.tcp_get('/wall.js')[0], 200)
        for bad in ('/../thewall/server.py', '/%2e%2e/thewall/server.py', '/.git/config', '/local/pages/../wall.toml'):
            self.assertEqual(self.tcp_get(bad)[0], 404, bad)
        conn = http.client.HTTPConnection('127.0.0.1', self.tcp.server_address[1], timeout=5)
        conn.request('POST', '/data.json', body=b'x')
        self.assertEqual(conn.getresponse().status, 405)

    def test_tailscale_rule(self):
        ts = {'logins': ['owner@example.com'], 'device_ips': []}
        self.assertTrue(tailscale_allowed({'Tailscale-User-Login': 'owner@example.com'}, ts))
        self.assertFalse(tailscale_allowed({}, ts))
        ts['device_ips'] = ['192.0.2.10']
        self.assertTrue(tailscale_allowed({'Tailscale-User-Login': 'owner@example.com', 'X-Forwarded-For': '203.0.113.5, 192.0.2.10'}, ts))
        self.assertFalse(tailscale_allowed({'Tailscale-User-Login': 'owner@example.com', 'X-Forwarded-For': '192.0.2.10, 203.0.113.5'}, ts))


class LoginGate(unittest.TestCase):
    def test_password_session_and_throttle(self):
        tmp = tmpdir()
        try:
            w = make_wall(tmp, gate='login', connectors=[{'id': 'box', 'type': 'machine_stats'}])
            w.secrets.set('owner.login', hash_password('correct horse battery'))
            with w.lock:
                w.results['box'] = {'counts': {}, 'detail': {'who': 'PRIVATE-DETAIL'}}
            srv = ThreadingHTTPServer(('127.0.0.1', 0), w.handler('login'))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            port = srv.server_address[1]

            def req(method, path, body=None, cookie=None):
                c = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
                h = {'Content-Type': 'application/x-www-form-urlencoded'}
                if cookie:
                    h['Cookie'] = cookie
                c.request(method, path, body=body, headers=h)
                r = c.getresponse()
                return r.status, r.getheader('Set-Cookie'), r.getheader('Location'), r.read()

            self.assertEqual(req('GET', '/detail.json')[0], 403)
            st, ck, loc, _ = req('POST', '/login', 'password=wrong')
            self.assertEqual((st, ck, loc), (303, None, '/login?failed'))
            st, ck, loc, _ = req('POST', '/login', 'password=correct+horse+battery')
            self.assertEqual(st, 303)
            self.assertIn('HttpOnly', ck)
            self.assertIn('SameSite=Strict', ck)
            cookie = ck.split(';')[0]
            st, _, _, body = req('GET', '/detail.json', cookie=cookie)
            self.assertEqual(st, 200)
            self.assertIn(b'PRIVATE-DETAIL', body)
            self.assertEqual(req('GET', '/detail.json', cookie='wall_owner=forged')[0], 403)
            req('POST', '/logout', '', cookie=cookie)
            self.assertEqual(req('GET', '/detail.json', cookie=cookie)[0], 403)
            for _ in range(5):
                req('POST', '/login', 'password=wrong')
            self.assertIsNone(req('POST', '/login', 'password=correct+horse+battery')[1])   # throttled
            srv.shutdown()
            self.assertTrue(check_password('correct horse battery', w.secrets.get('owner.login')))
            self.assertNotIn('correct', w.secrets.get('owner.login'))
        finally:
            rm(tmp)


if __name__ == '__main__':
    unittest.main()
