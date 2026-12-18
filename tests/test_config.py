"""wall.toml: the shipped examples are valid; typos, secrets and unsafe choices are refused."""
import os
import tomllib
import unittest

from helpers import ROOT, C, raw_config, rm, tmpdir


def check(raw, local=None):
    return C.validate(raw, local or os.path.join(ROOT, 'local.example'))[1]


class Examples(unittest.TestCase):
    def test_examples_are_valid(self):
        for name in ('home.toml', 'small-business.toml'):
            with open(os.path.join(ROOT, 'local.example', name), 'rb') as f:
                raw = tomllib.load(f)
            self.assertEqual(check(raw), [], name)

    def test_public_config_has_no_logins_ips_or_secret_names(self):
        with open(os.path.join(ROOT, 'local.example', 'small-business.toml'), 'rb') as f:
            cfg, errs = C.validate(tomllib.load(f), os.path.join(ROOT, 'local.example'))
        pub = repr(C.public(cfg))
        for s in ('owner@example.com', '192.0.2.20', 'secret', 'client_id', '00000000-0000'):
            self.assertNotIn(s, pub)


class Refusals(unittest.TestCase):
    def setUp(self):
        self.tmp = tmpdir()

    def tearDown(self):
        rm(self.tmp)

    def base(self, **kw):
        return raw_config(self.tmp, **kw)

    def test_unknown_keys(self):
        r = self.base()
        r['titel'] = 'x'
        r['server']['port'] = 1
        errs = check(r)
        self.assertTrue(any('titel' in e for e in errs))
        self.assertTrue(any('"port"' in e for e in errs))

    def test_bad_timezone_and_listen(self):
        r = self.base()
        r['timezone'] = 'Mars/Olympus'
        r['server']['listen'] = '23130'
        errs = check(r)
        self.assertTrue(any('time zone' in e for e in errs))
        self.assertTrue(any('listen' in e for e in errs))

    def test_secrets_never_in_config(self):
        r = self.base(connectors=[{'id': 'mail', 'type': 'mail', 'mailboxes': [
            {'name': 'home', 'provider': 'imap', 'host': 'gmail', 'user': 'a@example.com', 'password': 'hunter2'}]}])
        self.assertTrue(any('looks like a secret' in e for e in check(r)))
        r = self.base(local_model={'url': 'http://127.0.0.1:11434/v1/chat/completions', 'api_key': 'sk-123'})
        self.assertTrue(any('api_key' in e for e in check(r)))
        r = self.base(local_model={'url': 'http://user:pw@127.0.0.1:11434/v1/chat/completions'})
        self.assertTrue(any('user or password' in e for e in check(r)))
        r = self.base(local_model={'headers': {'Authorization': 'Bearer x'}})
        self.assertTrue(any('api_key_secret' in e for e in check(r)))

    def test_calendar_link_is_refused_in_config(self):
        r = self.base(connectors=[{'id': 'cal', 'type': 'ics_calendar', 'calendars': [{'name': 'home', 'url': 'https://example.com/x.ics'}]}])
        self.assertTrue(any('The link is a secret' in e for e in check(r)))

    def test_secret_names_are_fine(self):
        r = self.base(connectors=[{'id': 'mail', 'type': 'mail', 'mailboxes': [
            {'name': 'home', 'provider': 'imap', 'host': 'gmail', 'user': 'a@example.com', 'password_secret': 'mail.home.pw'}]}])
        self.assertEqual(check(r), [])

    def test_tailscale_needs_logins_and_real_ips(self):
        r = self.base(gate='tailscale', logins=[], device_ips=['not-an-ip'])
        errs = check(r)
        self.assertTrue(any('logins' in e for e in errs))
        self.assertTrue(any('not an IP' in e for e in errs))

    def test_login_port_differs_from_shared(self):
        r = self.base(gate='login', listen='127.0.0.1:0')
        self.assertTrue(any('must differ' in e for e in check(r)))

    def test_secrets_dir_outside_the_repository(self):
        r = self.base()
        r['server']['secrets_dir'] = os.path.join(ROOT, 'local', 'secrets')
        self.assertTrue(any('outside the repository' in e for e in check(r)))

    def test_unknown_connector_type_and_duplicate_ids(self):
        r = self.base(connectors=[{'id': 'a', 'type': 'weather'}, {'id': 'b', 'type': 'machine_stats'}, {'id': 'b', 'type': 'machine_stats'}])
        errs = check(r)
        self.assertTrue(any('unknown type "weather"' in e for e in errs))
        self.assertTrue(any('used twice' in e for e in errs))

    def test_imap_never_plaintext(self):
        r = self.base(connectors=[{'id': 'm', 'type': 'mail', 'mailboxes': [
            {'name': 'x', 'provider': 'imap', 'host': 'mail.example.com', 'user': 'a@example.com', 'security': 'none'}]}])
        self.assertTrue(any('plaintext is never used' in e for e in check(r)))

    def test_pages_and_screens(self):
        r = self.base(pages=['main', 'nope'])
        r['screens'] = [{'name': 'tv', 'pages': ['mail'], 'rotate_seconds': 30}]
        errs = check(r)
        self.assertTrue(any('"nope"' in e for e in errs))
        self.assertTrue(any('screen "tv"' in e for e in errs))


class LocalFolder(unittest.TestCase):
    """Personal pages and connectors in local/ load on top of the core ones."""

    def test_local_pages_and_connectors(self):
        tmp = tmpdir()
        try:
            loc = os.path.join(tmp, 'local')
            os.makedirs(os.path.join(loc, 'pages'))
            os.makedirs(os.path.join(loc, 'connectors'))
            open(os.path.join(loc, 'pages', 'notes.js'), 'w').write('WALL.page("notes", {render: () => ""});')
            with open(os.path.join(ROOT, 'local.example', 'connectors', 'weather_example.py')) as f:
                open(os.path.join(loc, 'connectors', 'weather_example.py'), 'w').write(f.read())
            r = raw_config(tmp, pages=['main', {'id': 'notes', 'title': 'Notes'}],
                           connectors=[{'id': 'outside', 'type': 'weather_example', 'place': 'Kitchen window'}])
            cfg, errs = C.validate(r, loc)
            self.assertEqual(errs, [])
            self.assertEqual(cfg['pages'][1], {'id': 'notes', 'title': 'Notes', 'local': True})
            self.assertIn('weather_example', cfg['registry'])
        finally:
            rm(tmp)


if __name__ == '__main__':
    unittest.main()
