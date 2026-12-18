"""Secrets: one file per secret, root-only, never in the config, never printed.

A secret has a name (lowercase letters, digits, '.', '_' and '-') and a value. The store is a folder (default
/etc/the-wall/secrets, mode 700); each secret is a file in it with mode 600, written atomically so that no reader ever
sees half a file. Values are read only by the connector that needs them. Nothing in this module prints or logs a value.
"""
import getpass
import json
import os
import re
import secrets as _rand
import sys

DEFAULT_DIR = '/etc/the-wall/secrets'
NAME = re.compile(r'^[a-z0-9][a-z0-9._-]{0,63}$')
MAX_BYTES = 1 << 20


class SecretError(Exception):
    """A short message that never contains a secret value."""


def check_name(name):
    if not isinstance(name, str) or not NAME.match(name) or '..' in name:
        raise SecretError('a secret name is lowercase letters, digits, ".", "_" and "-" (at most 64)')
    return name


def write_private(path, data):
    """Write bytes or text so that only the owner can ever read it (dir 700, file 600, atomic replace)."""
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    tmp = os.path.join(d, f'.{os.path.basename(path)}.{os.getpid()}.{_rand.token_hex(4)}.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data if isinstance(data, bytes) else data.encode('utf-8'))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class SecretStore:
    def __init__(self, folder=None):
        self.dir = folder or os.environ.get('WALL_SECRETS_DIR') or DEFAULT_DIR

    def path(self, name):
        return os.path.join(self.dir, check_name(name))

    def ensure_dir(self):
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        try:
            os.chmod(self.dir, 0o700)
        except PermissionError:
            pass

    def exists(self, name):
        try:
            return os.path.getsize(self.path(name)) > 0
        except OSError:
            return False

    def get(self, name):
        """-> the value (str, trailing newline removed), or None when it is not set."""
        try:
            with open(self.path(name), 'rb') as f:
                v = f.read(MAX_BYTES).decode('utf-8').rstrip('\r\n')
        except (OSError, UnicodeDecodeError):
            return None
        return v or None

    def get_json(self, name):
        v = self.get(name)
        if not v:
            return None
        try:
            o = json.loads(v)
        except ValueError:
            return None
        return o if isinstance(o, dict) else None

    def set(self, name, value):
        if isinstance(value, str):
            value = value.encode('utf-8')
        if not value or len(value) > MAX_BYTES:
            raise SecretError('the value is empty or too long')
        self.ensure_dir()
        write_private(self.path(name), value)

    def set_json(self, name, obj):
        self.set(name, json.dumps(obj))

    def remove(self, name):
        try:
            os.unlink(self.path(name))
            return True
        except FileNotFoundError:
            return False

    def names(self):
        try:
            return sorted(n for n in os.listdir(self.dir) if NAME.match(n) and not n.startswith('.'))
        except OSError:
            return []


def read_secret_line(prompt='Value (not shown): ', stdin=None):
    """One line from stdin, or a hidden prompt on a terminal. Never echoed, never logged."""
    stdin = stdin or sys.stdin
    if stdin.isatty():
        v = getpass.getpass(prompt)
    else:
        raw = stdin.buffer.readline(MAX_BYTES + 1) if hasattr(stdin, 'buffer') else stdin.readline(MAX_BYTES + 1)
        try:
            v = raw.decode('utf-8') if isinstance(raw, bytes) else raw
        except UnicodeDecodeError:
            raise SecretError('the value is not valid text') from None
    v = v.rstrip('\r\n')
    if not v:
        raise SecretError('nothing came in on stdin')
    if len(v.encode('utf-8')) > MAX_BYTES:
        raise SecretError('the value is too long')
    return v
