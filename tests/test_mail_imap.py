"""IMAP with an app password, against a fake IMAP server on a real TLS socket (tests/fake_imap.py).
Checks: `wall connect` tests the password and saves it 600 (or nothing); the wall never changes a flag and sends only
read commands; the guard stops writes before a byte goes out; the password never shows; non-ASCII mail parses.
Needs the openssl command (for a throwaway test certificate)."""
import base64
import contextlib
import email.message
import email.policy
import io
import json
import os
import shutil
import stat
import time
import unittest

import fake_imap
from helpers import make_wall, rm, tmpdir
from thewall.connectors.mail import imap as I

PASSWORD = 'qwer-tyui-SECRET-9876'
WRONG = 'wrong-pass-LEAKME-5555'
USER = 'owner@example.com'
NOW = time.time()
HAVE_OPENSSL = shutil.which('openssl') is not None


def raw(frm, subject, body, msgid, to=USER, headers=()):
    m = email.message.EmailMessage(policy=email.policy.SMTP)
    m['From'], m['To'], m['Subject'], m['Message-ID'] = frm, to, subject, msgid
    m['Date'] = 'Thu, 17 Dec 2026 10:00:00 +0000'
    for k, v in headers:
        m[k] = v
    m.set_content(body)
    return m.as_bytes()


# raw bytes, as some servers send them: encoded words in two charsets and an HTML-only body in base64
NON_ASCII = (b'From: =?ISO-8859-1?Q?Luc=EDa_Torres?= <lucia@customer.example.net>\r\n'
             b'To: shop@example.com\r\nDelivered-To: shop@example.com\r\n'
             b'Subject: =?UTF-8?B?' + base64.b64encode('Pregunta sobre la reserva del sábado'.encode()) + b'?=\r\n'
             b'Message-ID: <lucia-1@customer.example.net>\r\nMIME-Version: 1.0\r\nContent-Type: text/html; charset=utf-8\r\n'
             b'Content-Transfer-Encoding: base64\r\n\r\n' +
             base64.encodebytes('<p>Hola,</p><p>¿Puedes confirmar la reserva del sábado?</p>'
                                '<blockquote>Mensaje anterior</blockquote>'.encode()).replace(b'\n', b'\r\n'))


def fill(srv):
    m = {}
    m['news'] = srv.add(raw('The Weekly <hello@weekly.example.net>', 'Five things this week', 'Read more.', '<n1@weekly.example.net>',
                            headers=[('List-Unsubscribe', '<https://weekly.example.net/u>')]), NOW - 300 * 60)
    m['quote'] = srv.add(raw('Ana Ruiz <ana@design.example.org>', 'Can you approve the kitchen quote by Friday?',
                             'Hi,\n\nCan you approve the kitchen quote by Friday?\n\nThanks!\nAna', '<q1@design.example.org>'),
                         NOW - 120 * 60)
    m['sign'] = srv.add(raw('Maria Gomez <maria@vendor.example.net>', 'Contract renewal: need your signature',
                            'Could you sign the renewal before Thursday?', '<s1@vendor.example.net>'), NOW - 60 * 60, flags={'\\Seen'})
    m['lucia'] = srv.add(NON_ASCII, NOW - 45 * 60)
    return m


@unittest.skipUnless(HAVE_OPENSSL, 'needs the openssl command for a test certificate')
class Base(unittest.TestCase):
    echo = False

    @classmethod
    def setUpClass(cls):
        cls.certdir = tmpdir('wall-cert-')
        cls.cert, cls.key = fake_imap.make_cert(cls.certdir)

    @classmethod
    def tearDownClass(cls):
        rm(cls.certdir)

    def setUp(self):
        self.srv = fake_imap.FakeIMAP(self.cert, self.key, user=USER, password=PASSWORD, echo_password=self.echo)
        self.msgs = fill(self.srv)
        self.tmp = tmpdir()
        self.box = {'name': 'home', 'provider': 'imap', 'host': '127.0.0.1', 'port': self.srv.port, 'user': USER, 'cafile': self.cert}
        self.wall = make_wall(self.tmp, connectors=[{'id': 'mail', 'type': 'mail', 'use_model': False, 'mailboxes': [self.box],
                                                     'me_addresses': [USER], 'aliases': {'shop@example.com': 'Shop'}}])
        self.con = self.wall.connectors[0]

    def tearDown(self):
        self.srv.close()
        rm(self.tmp)

    def connect(self, pw, *extra):
        out = io.StringIO()
        rc = self.con.connect(['home', *extra], io.StringIO(pw + '\n'), out)
        return rc, out.getvalue()

    def round(self):
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            self.wall.collect_one(self.con)
        return log.getvalue()

    def rows(self):
        return {r['subject']: dict(r) for r in self.con.db.execute('SELECT * FROM messages')}


class SignIn(Base):
    echo = True                     # the server repeats the password in its NO answer: it must never show

    def test_wrong_password_saves_nothing_and_never_shows(self):
        rc, out = self.connect(WRONG)
        self.assertEqual(rc, 1)
        self.assertIn('Nothing was saved', out)
        self.assertNotIn(WRONG, out)
        self.assertFalse(self.wall.secrets.exists('mail.home.password'))

    def test_ok_saves_600(self):
        rc, out = self.connect(PASSWORD)
        self.assertEqual((rc, out), (0, 'home: ok, 4 messages in INBOX\n'))
        p = os.path.join(self.wall.secrets.dir, 'mail.home.password')
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)

    def test_force_saves_anyway(self):
        rc, out = self.connect(WRONG, '--force')
        self.assertEqual(rc, 0)
        self.assertIn('saved anyway', out)
        self.assertNotIn(WRONG, out)

    def test_untrusted_certificate(self):
        self.con.mc['boxes']['home'] = dict(self.box, cafile=None)
        rc, out = self.connect(PASSWORD)
        self.assertEqual(rc, 1)
        self.assertNotIn(PASSWORD, out)


class Rounds(Base):
    def test_round_flags_untouched_and_only_read_commands(self):
        self.wall.secrets.set('mail.home.password', PASSWORD)
        before = self.srv.flags()
        log = self.round() + self.round()
        r = self.rows()
        self.assertEqual(len(r), 4)
        self.assertEqual(r['Five things this week']['label'], 'newsletter')
        self.assertEqual(r['Can you approve the kitchen quote by Friday?']['label'], 'needs-you')
        self.assertEqual(r['Contract renewal: need your signature']['unread'], 0)
        self.assertEqual(self.srv.flags(), before)                               # \Seen never added
        allowed = {'CAPABILITY', 'LOGIN', 'EXAMINE', 'UID SEARCH', 'UID FETCH', 'NOOP', 'LOGOUT'}
        self.assertLessEqual(set(self.srv.commands), allowed, self.srv.commands)
        for items in self.srv.fetch_items:
            self.assertNotRegex(items.upper().replace('BODY.PEEK[', ''), r'BODY\[|RFC822(?!\.SIZE)', items)
        self.assertNotIn(PASSWORD, log)
        counts = self.wall.data()['connectors']['mail']['counts']
        self.assertNotIn('@', json.dumps(counts['accounts']))
        self.assertEqual(counts['important']['needs-you'], 2)                     # the quote and Lucia; the read one leaves
        self.assertEqual(counts['important']['read'], 1)

    def test_non_ascii_message(self):
        self.wall.secrets.set('mail.home.password', PASSWORD)
        self.round()
        row = next(r for r in self.rows().values() if 'reserva' in r['subject'])
        self.assertEqual(row['subject'], 'Pregunta sobre la reserva del sábado')
        self.assertEqual(row['from_name'], 'Lucía Torres')
        self.assertEqual(row['to_addr'], 'shop@example.com')

    def test_not_connected_without_password(self):
        self.round()
        acc = self.wall.data()['connectors']['mail']['counts']['accounts'][0]
        self.assertFalse(acc['connected'])
        self.assertEqual(self.srv.logins, [])


class Guard(Base):
    def test_guard_refuses_writes_before_they_are_sent(self):
        c = I.connect(I.imap_settings(self.box), PASSWORD)
        ro = I.ReadOnlyIMAP(c)
        ro.examine('INBOX')
        before = list(self.srv.commands)
        attempts = [lambda: c.store('1', '+FLAGS', '(\\Seen)'), lambda: c.uid('STORE', '1', '+FLAGS', '(\\Seen)'),
                    lambda: c.copy('1', 'Trash'), lambda: c.uid('MOVE', '1', 'Trash'), lambda: c.expunge(),
                    lambda: c.append('INBOX', None, None, b'Subject: x\r\n\r\nx'), lambda: c.delete('INBOX'),
                    lambda: c.create('New'), lambda: c.select('INBOX'), lambda: c.uid('FETCH', '1', '(BODY[])'),
                    lambda: c.uid('FETCH', '1', '(RFC822)'), lambda: ro.store('1', '+FLAGS', '(\\Seen)')]
        for f in attempts:
            with self.assertRaises(I.ReadOnlyViolation):
                f()
        self.assertEqual(self.srv.commands, before)                               # not a byte went out
        ro.logout()
        self.assertNotIn('\\Seen', self.srv.flags()[self.msgs['quote'].uid])

    def test_fetch_items(self):
        for ok in ('(UID FLAGS)', '(UID FLAGS INTERNALDATE BODY.PEEK[HEADER] BODY.PEEK[TEXT]<0.16384>)', '(RFC822.SIZE)'):
            I.check_fetch_items(ok)
        for bad in ('(BODY[])', 'RFC822', '(RFC822.TEXT)', '(BODY[HEADER])', '', '(UID FLAGS) STORE',
                    '(BODY.PEEK[HEADER]\r\nA1 STORE)'):
            with self.assertRaises(I.ReadOnlyViolation, msg=bad):
                I.check_fetch_items(bad)

    def test_scrub(self):
        self.assertEqual(I.scrub(f'NO [AUTH] bad "{PASSWORD}"', PASSWORD), 'NO [AUTH] bad "***"')


if __name__ == '__main__':
    unittest.main()
