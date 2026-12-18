"""The connector contract. Every data source on the wall is one connector module with one class like this.

A connector:
  - declares its settings (SETTINGS: name -> Setting) and is validated from wall.toml;
  - names the secrets it needs (secrets(): names only, never values) and reads them from the SecretStore;
  - may offer a sign-in helper (connect(): reads from stdin, prints only status lines);
  - collects: collect() -> {'counts': ..., 'detail': ...}
      counts: safe for shared screens (a TV, a kiosk in the hall): how many, when busy, never who or what.
      detail: for the owner's own devices only, behind the privacy gate.
    The server passes counts through safe_counts() (a whitelist) before any screen sees it;
  - reports status(): {'connected': bool, 'ok': bool, 'error': short text or None, 'at': ISO time or None}.
    Errors are short kinds ("HTTP 404", "could not connect"), never a link, a password, a subject or a sender.
"""
import time
import urllib.parse


class Setting:
    def __init__(self, kind, default=None, help='', required=False, choices=None):
        self.kind, self.default, self.help, self.required, self.choices = kind, default, help, required, choices


def iso(ts=None):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() if ts is None else ts))


def _type_ok(kind, v):
    if kind == 'str':
        return isinstance(v, str)
    if kind == 'int':
        return isinstance(v, int) and not isinstance(v, bool)
    if kind == 'bool':
        return isinstance(v, bool)
    if kind == 'list[str]':
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    if kind == 'table':
        return isinstance(v, dict)
    if kind == 'list[table]':
        return isinstance(v, list) and all(isinstance(x, dict) for x in v)
    return True


# Settings that look like they hold a secret. Secrets never go in wall.toml (see docs/privacy.md).
SECRETISH = ('password', 'passwd', 'token', 'api_key', 'apikey', 'client_secret', 'refresh_token', 'app_password')


def secret_smell(where, table):
    """Errors for keys in a config table that would hold a secret value."""
    errs = []
    for k, v in (table or {}).items():
        kl = k.lower()
        if kl.endswith('_secret') and isinstance(v, str):
            continue                                       # the NAME of a secret is fine
        if kl.endswith(('_url', '_base')) and isinstance(v, str) and '@' not in urllib.parse.urlsplit(v).netloc:
            continue                                       # an endpoint address (token_url), not a secret
        if any(s in kl for s in SECRETISH) and v not in (None, '', [], {}):
            errs.append(f'{where}: "{k}" looks like a secret. Secrets never go in wall.toml: '
                        f'load it with `wall secret set NAME` and name it here with a *_secret setting.')
    return errs


class Connector:
    type = ''
    title = ''                 # a short human name, for status lines and docs
    page = ''                  # the page that shows it
    every = 300                # seconds between collects (a setting "every" overrides it)
    SETTINGS = {}

    def __init__(self, cid, settings, ctx):
        self.id = cid
        self.ctx = ctx
        s = {k: v.default for k, v in self.SETTINGS.items()}
        s.update({k: v for k, v in (settings or {}).items() if k not in ('id', 'type')})
        self.settings = s
        self.every = int(s.get('every') or self.every)
        self._status = {'connected': False, 'ok': False, 'error': None, 'at': None}

    # ---- declared by each connector
    @classmethod
    def validate(cls, cid, settings):
        """-> list of errors (plain sentences)."""
        errs = []
        where = f'connector "{cid}" ({cls.type})'
        for k, v in settings.items():
            if k in ('id', 'type'):
                continue
            if k not in cls.SETTINGS:
                errs.append(f'{where}: unknown setting "{k}"')
            elif not _type_ok(cls.SETTINGS[k].kind, v):
                errs.append(f'{where}: "{k}" must be {cls.SETTINGS[k].kind}')
            elif cls.SETTINGS[k].choices and v not in cls.SETTINGS[k].choices:
                errs.append(f'{where}: "{k}" must be one of {", ".join(cls.SETTINGS[k].choices)}')
        for k, st in cls.SETTINGS.items():
            if st.required and k not in settings:
                errs.append(f'{where}: "{k}" is required')
        errs += secret_smell(where, settings)
        return errs + cls.check(cid, settings)

    @classmethod
    def check(cls, cid, settings):
        """Extra checks of one connector type. -> list of errors."""
        return []

    def secrets(self):
        """-> the names of the secrets this connector reads (names only)."""
        return []

    def collect(self):
        raise NotImplementedError

    @staticmethod
    def safe_counts(counts):
        """The whitelist for shared screens. Each connector type keeps only fields that say how many or when."""
        return None

    def status(self):
        return dict(self._status)

    def set_status(self, **kw):
        self._status.update(kw)

    def connect(self, args, stdin, out):
        """A sign-in helper (wall connect <connector> ...). Prints status lines only. -> exit code."""
        out.write(f'{self.type} has no sign-in step\n')
        return 1
