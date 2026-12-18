"""Mail end to end against fake Microsoft Graph, Gmail and a local model (tests/fakes.py). Nothing touches real mail.
Checks: the mail APIs got GET only; labels, kinds, guards, recipients and summaries; counts carry no who or what;
tokens rotate and stay 600; logs hold no content or secrets; a down model or a revoked sign-in never blocks a round;
both sign-in flows; the rules-only mode; the trial stays off the shared views."""
import contextlib
import io
import json
import os
import socket
import stat
import threading
import time
import unittest
import urllib.request

import fakes
from helpers import make_wall, rm, tmpdir


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def mail_connector(base, use_model=True, boxes=('work', 'shop'), sign_port=None):
    mb = []
    if 'work' in boxes:
        mb.append({'name': 'work', 'provider': 'microsoft', 'client_id': 'test-client', 'authority': base + '/ms/common',
                   'graph_base': base + '/graph/v1.0'})
    if 'shop' in boxes:
        mb.append({'name': 'shop', 'provider': 'gmail_api', 'client_id': 'test-gclient', 'auth_url': base + '/google/auth',
                   'token_url': base + '/google/token', 'gmail_base': base + '/gmail/v1', 'signin_port': sign_port or free_port()})
    return {'id': 'mail', 'type': 'mail', 'mailboxes': mb, 'owner': 'the owner of Example Studio',
            'me_addresses': ['owner@example.com'], 'me_domains': ['example.com', 'example.org'],
            'aliases': {'hello@example.com': 'Sales', '@example.org': 'Shop'}, 'use_model': use_model, 'digest_at': '00:00'}


class Base(unittest.TestCase):
    @classmethod
    def start(cls, use_model=True, model_url=None):
        cls.srv = fakes.start()
        cls.base = f'http://127.0.0.1:{cls.srv.server_address[1]}'
        cls.tmp = tmpdir()
        cls.wall = make_wall(cls.tmp, connectors=[mail_connector(cls.base, use_model)],
                             local_model={'url': model_url or cls.base + '/v1/chat/completions', 'model': 'test-model',
                                          'api_key_secret': 'local_model.key'})
        s = cls.wall.secrets
        s.set('local_model.key', fakes.MODEL_KEY)
        s.set_json('mail.work.token', {'refresh_token': 'rt-work-1', 'address': 'owner@example.com'})
        s.set_json('mail.shop.token', {'refresh_token': 'rt-shop-1', 'address': 'owner@example.org'})
        s.set('mail.shop.client_secret', 'gsecret')
        cls.con = cls.wall.connectors[0]
        fakes.REQUESTS.clear()
        cls.log = io.StringIO()
        with contextlib.redirect_stderr(cls.log):
            cls.wall.collect_one(cls.con)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        rm(cls.tmp)

    def rows(self):
        return {r['subject']: dict(r) for r in self.con.db.execute('SELECT * FROM messages')}


class EndToEnd(Base):
    @classmethod
    def setUpClass(cls):
        cls.start()

    def test_01_round_ran(self):
        self.assertTrue(self.con.status()['ok'], self.con.status())
        self.assertEqual(len(self.rows()), 14)

    def test_02_mail_apis_got_get_only(self):
        for method, path, _ in fakes.REQUESTS:
            if path.startswith(('/graph/', '/gmail/')):
                self.assertEqual(method, 'GET', path)
        posts = {p.split('?')[0] for m, p, _ in fakes.REQUESTS if m == 'POST'}
        self.assertLessEqual(posts, {'/ms/common/oauth2/v2.0/token', '/google/token', '/v1/chat/completions'})

    def test_03_labels_kinds_and_guards(self):
        r = self.rows()
        want = {
            'Five things in design this week': ('newsletter', 'noise', 'rule'),
            'Your receipt from Store': ('receipt', 'noise', 'rule'),
            '[Monitor] Site check failed twice': ('automatic', 'noise', 'rule'),
            'Can you approve the new page layout by Friday?': ('needs-you', 'customer', 'llm'),
            'Re: Launch plan for the shop site': ('waiting', 'team', 'llm'),
            'Quick question': ('fyi', 'other', 'guard'),
            'Partnership: reselling your support plans': ('fyi', 'opportunity', 'llm'),
            'Customer request': ('fyi', 'other', 'guard'),
            'Q1 planning notes': ('fyi', 'partner-vendor', 'llm'),
            "How do I export last month's invoices?": ('needs-you', 'customer', 'llm'),
            'Photos from Sunday': ('unsorted', None, 'none'),
            'Will the booking form be ready on Monday?': ('needs-you', 'customer', 'llm'),
            'Your invoice is available': ('receipt', 'noise', 'rule'),
            'Top products today': ('newsletter', 'noise', 'rule'),
        }
        for subj, (label, kind, src) in want.items():
            self.assertEqual((r[subj]['label'], r[subj]['kind'], r[subj]['label_source']), (label, kind, src), subj)
        self.assertEqual(r['Photos from Sunday']['attempts'], 1)          # a bad answer: tried again later

    def test_04_recipients(self):
        r = self.rows()
        self.assertEqual(r['Can you approve the new page layout by Friday?']['to_addr'], 'hello@example.com')
        self.assertEqual(r['Partnership: reselling your support plans']['to_addr'], 'hello@example.com')
        self.assertEqual(r["How do I export last month's invoices?"]['to_addr'], 'support@example.com')
        self.assertEqual((r['Q1 planning notes']['to_addr'], r['Q1 planning notes']['to_guess']), ('owner@example.com', 1))
        self.assertEqual(r['Will the booking form be ready on Monday?']['to_addr'], 'shop@example.org')

    def test_05_summaries_only_for_important(self):
        r = self.rows()
        self.assertIn('approve the new page layout', r['Can you approve the new page layout by Friday?']['summary'])
        self.assertIn('resell', r['Partnership: reselling your support plans']['summary'])
        self.assertIsNone(r['Quick question']['summary'])
        self.assertIsNone(r['Q1 planning notes']['summary'])

    def test_06_counts_have_no_who_or_what(self):
        counts = json.dumps(self.wall.data()['connectors']['mail'])
        for s in ('@', 'Ana', 'page layout', 'Diego', 'example.net'):
            self.assertNotIn(s, counts)
        c = self.wall.data()['connectors']['mail']['counts']
        self.assertEqual(c['important'], {'customer': 3, 'opportunity': 1, 'needs-you': 0, 'waiting': 1, 'read': 0})
        self.assertEqual({d['name'] for d in c['domains']}, {'example.com', 'example.org'})

    def test_07_detail_sections(self):
        d = self.wall.detail()['connectors']['mail']
        self.assertEqual([x['subject'] for x in d['opportunities']], ['Partnership: reselling your support plans'])
        self.assertEqual(len(d['customers']), 3)
        self.assertEqual(d['customers'][0]['to_name'] if d['customers'][0]['to'] == 'hello@example.com' else 'Sales', 'Sales')
        self.assertEqual(len(d['digests']), 2)
        self.assertGreaterEqual(d['quiet_count'], 5)

    def test_08_tokens_rotated_and_private(self):
        tok = self.wall.secrets.get_json('mail.work.token')
        self.assertEqual(tok['refresh_token'], 'rt-work-2')
        p = os.path.join(self.wall.secrets.dir, 'mail.work.token')
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        db = os.path.join(self.con.dir, 'mail.db')
        self.assertEqual(stat.S_IMODE(os.stat(db).st_mode), 0o600)

    def test_09_logs_hold_no_content_or_secrets(self):
        log = self.log.getvalue()
        self.assertIn('work: ', log)
        for s in ('Ana', 'page layout', 'rt-work', 'at-work', fakes.MODEL_KEY, 'gsecret', '@'):
            self.assertNotIn(s, log)

    def test_10_second_round_no_duplicates_and_read_state(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.wall.collect_one(self.con)
        self.assertEqual(len(self.rows()), 14)
        self.assertEqual(self.rows()['Photos from Sunday']['unread'], 0)

    def test_11_trial_stays_off_the_shared_views(self):
        before = json.dumps(self.wall.data()['connectors']['mail']['counts'])
        out = io.StringIO()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.con.trial('work', 5, out), 0)
            self.wall.collect_one(self.con)
        self.assertIn('work: 5 messages sorted', out.getvalue())
        d = self.wall.detail()['connectors']['mail']
        self.assertEqual(d['trial']['accounts']['work']['count'], 5)
        after = self.wall.data()['connectors']['mail']['counts']
        self.assertNotIn('trial', json.dumps(after))
        self.assertEqual(json.loads(before)['important'], after['important'])
        self.con.trial_clear()

    def test_12_status_lines_hold_no_secrets(self):
        text = '\n'.join(self.con.status_lines())
        self.assertIn('signed in', text)
        for s in ('rt-work', 'at-work', 'gsecret', fakes.MODEL_KEY):
            self.assertNotIn(s, text)


class ModelDownAndRevoked(unittest.TestCase):
    def test_a_down_model_does_not_block_and_a_revoked_sign_in_says_so(self):
        srv = fakes.start()
        base = f'http://127.0.0.1:{srv.server_address[1]}'
        tmp = tmpdir()
        try:
            w = make_wall(tmp, connectors=[mail_connector(base)],
                          local_model={'url': f'http://127.0.0.1:{free_port()}/v1/chat/completions', 'timeout': 3})
            w.secrets.set_json('mail.work.token', {'refresh_token': 'rt-work-1'})
            w.secrets.set_json('mail.shop.token', {'refresh_token': 'rt-nobody-1'})
            w.secrets.set('mail.shop.client_secret', 'gsecret')
            con = w.connectors[0]
            t = time.time()
            with contextlib.redirect_stderr(io.StringIO()) as log:
                w.collect_one(con)
            self.assertLess(time.time() - t, 30)
            labels = {r['label'] for r in con.db.execute("SELECT label FROM messages WHERE label_source!='rule'")}
            self.assertEqual(labels, {'unsorted'})
            acc = {a['name']: a for a in w.data()['connectors']['mail']['counts']['accounts']}
            self.assertTrue(acc['work']['ok'])
            self.assertFalse(acc['shop']['ok'])
            self.assertIn('sign-in no longer valid', acc['shop']['error'])
            self.assertNotIn('rt-secret-should-not-leak', json.dumps(acc) + log.getvalue())
        finally:
            srv.shutdown()
            rm(tmp)


class RulesOnly(Base):
    @classmethod
    def setUpClass(cls):
        cls.start(use_model=False)

    def test_people_need_you_noise_set_apart_no_model_call(self):
        r = self.rows()
        self.assertEqual((r['Q1 planning notes']['label'], r['Q1 planning notes']['label_source']), ('needs-you', 'nomodel'))
        self.assertEqual(r['Your receipt from Store']['label'], 'receipt')
        self.assertFalse(any(p.startswith('/v1/') for _, p, _ in fakes.REQUESTS))
        self.assertFalse(self.wall.data()['connectors']['mail']['counts']['model'])


class SignIn(unittest.TestCase):
    def setUp(self):
        self.srv = fakes.start()
        self.base = f'http://127.0.0.1:{self.srv.server_address[1]}'
        self.tmp = tmpdir()
        self.port = free_port()
        self.wall = make_wall(self.tmp, connectors=[mail_connector(self.base, sign_port=self.port)])
        self.con = self.wall.connectors[0]
        fakes.DEVICE_POLLS[0] = 0

    def tearDown(self):
        self.srv.shutdown()
        rm(self.tmp)

    def test_microsoft_device_code(self):
        out = io.StringIO()
        self.assertEqual(self.con.connect(['work'], io.StringIO(), out), 0, out.getvalue())
        self.assertIn('enter the code ABCD-1234', out.getvalue())
        self.assertIn('ok: work connected as owner@example.com', out.getvalue())
        self.assertNotIn('rt-work', out.getvalue())
        self.assertEqual(self.wall.secrets.get_json('mail.work.token')['refresh_token'], 'rt-work-1')

    def test_google_loopback_with_pkce(self):
        self.wall.secrets.set('mail.shop.client_secret', 'gsecret')
        out = io.StringIO()
        rc = []
        t = threading.Thread(target=lambda: rc.append(self.con.connect(['shop'], io.StringIO(), out)))
        t.start()
        for _ in range(50):
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/start', timeout=5) as r:
                    self.assertIn(b'Done', r.read())
                break
            except OSError:
                time.sleep(0.1)
        t.join(20)
        self.assertEqual(rc, [0], out.getvalue())
        self.assertIn('ok: shop connected as owner@example.org', out.getvalue())
        self.assertEqual(self.wall.secrets.get_json('mail.shop.token')['refresh_token'], 'rt-shop-1')

    def test_google_needs_its_client_secret(self):
        out = io.StringIO()
        self.assertEqual(self.con.connect(['shop'], io.StringIO(), out), 1)
        self.assertIn('wall secret set mail.shop.client_secret', out.getvalue())


if __name__ == '__main__':
    unittest.main()
