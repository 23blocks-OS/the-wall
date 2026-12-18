"""What every connector gets: the time zone, a state folder, the secret store, the shared local model client."""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # the repository (core + local/)
LOCAL = os.environ.get('WALL_LOCAL') or os.path.join(ROOT, 'local')


class Ctx:
    def __init__(self, tz, state_dir, secrets, model=None, allow_http=False):
        self.tz = tz
        self.state_dir = state_dir
        self.secrets = secrets
        self.model = model
        self.allow_http = allow_http           # tests only: accept http:// calendar links

    @staticmethod
    def log(msg):
        """Counts and error kinds only. Never a secret, a subject, a sender or a link."""
        print(time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), msg, file=sys.stderr, flush=True)


def ensure_dir(path, mode=0o700):
    os.makedirs(path, mode=mode, exist_ok=True)
    try:
        os.chmod(path, mode)
    except PermissionError:
        pass
