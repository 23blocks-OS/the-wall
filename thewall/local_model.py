"""A small client for a local model behind any OpenAI-compatible chat endpoint (Ollama, llama.cpp server, vLLM, LM
Studio, a home gateway). It is a shared helper for connectors, not a page.

It POSTs only to the one URL in [local_model]. It sends nothing else anywhere. Calls are rate limited
(rate_per_min), at most `parallel` at once, and the input is cut to stay under max_in_tokens. The optional API key is
a secret (api_key_secret); it is never printed.
"""
import collections
import json
import re
import threading
import time
import urllib.error
import urllib.request

DEFAULTS = {
    'url': 'http://127.0.0.1:11434/v1/chat/completions',
    'model': 'llama3.1:8b',
    'parallel': 1,
    'rate_per_min': 60,
    'max_in_tokens': 8000,
    'timeout': 90,
    'json_mode': True,
    'api_key_secret': '',
    'headers': {},
}
SETTINGS = set(DEFAULTS) | {'model_sort', 'model_summary', 'model_digest'}


class ModelDown(Exception):
    pass


def validate(section):
    errs = []
    if not isinstance(section, dict):
        return ['[local_model] must be a table']
    for k in section:
        if k not in SETTINGS:
            errs.append(f'[local_model] unknown setting "{k}"')
    url = section.get('url', DEFAULTS['url'])
    if not isinstance(url, str) or not re.match(r'^https?://[^\s/]+/', url):
        errs.append('[local_model] url must be an http(s) URL of a chat completions endpoint')
    elif re.search(r'//[^/]*@', url):
        errs.append('[local_model] url must not hold a user or password: use api_key_secret')
    for k in ('parallel', 'rate_per_min', 'max_in_tokens', 'timeout'):
        if k in section and (not isinstance(section[k], int) or section[k] < 1):
            errs.append(f'[local_model] {k} must be a positive whole number')
    h = section.get('headers', {})
    if not isinstance(h, dict) or any(not isinstance(v, str) for v in h.values()):
        errs.append('[local_model] headers must be a table of strings')
    elif any(k.lower() in ('authorization', 'cookie') for k in h):
        errs.append('[local_model] put the key in a secret (api_key_secret), not in headers')
    return errs


def json_obj(content):
    """The first JSON object in a model answer (thinking blocks and code fences removed), or None."""
    s = re.sub(r'(?is)<think>.*?</think>', '', content or '').strip()
    s = re.sub(r'^```(?:json)?\s*|\s*```$', '', s).strip()
    try:
        o = json.loads(s)
        return o if isinstance(o, dict) else None
    except ValueError:
        pass
    m = re.search(r'\{[^{}]*\}', s)
    if not m:
        return None
    try:
        o = json.loads(m.group(0))
        return o if isinstance(o, dict) else None
    except ValueError:
        return None


class LocalModel:
    def __init__(self, section, secrets=None):
        c = dict(DEFAULTS)
        c.update(section or {})
        self.cfg = c
        self.url = c['url']
        self.models = {'sort': c.get('model_sort') or c['model'], 'summary': c.get('model_summary') or c['model'],
                       'digest': c.get('model_digest') or c['model']}
        self.secrets = secrets
        self.sem = threading.Semaphore(int(c['parallel']))
        self.rate = int(c['rate_per_min'])
        self.sent = collections.deque()
        self.lock = threading.Lock()
        self.down = None
        self.calls = collections.Counter()

    def key(self):
        name = self.cfg.get('api_key_secret')
        return self.secrets.get(name) if name and self.secrets else None

    def _wait_rate(self):
        while True:
            with self.lock:
                now = time.time()
                while self.sent and now - self.sent[0] >= 60:
                    self.sent.popleft()
                if len(self.sent) < self.rate:
                    self.sent.append(now)
                    return
                wait = 60 - (now - self.sent[0]) + 0.05
            time.sleep(wait)

    def _post(self, body, headers):
        req = urllib.request.Request(self.url, data=body, method='POST', headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=int(self.cfg['timeout'])) as r:
                return 200, r.read(5_000_000), None
        except urllib.error.HTTPError as e:
            ra = e.headers.get('Retry-After') if e.headers else None
            return e.code, b'', int(ra) if ra and ra.isdigit() else None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, 'reason', e)
            return None, b'', 'timed out' if isinstance(reason, TimeoutError) else 'could not connect'

    def chat(self, task, system, user, max_tokens):
        """One call -> the answer's text. task is sort, summary or digest (it picks the model)."""
        if self.down:
            raise ModelDown(self.down)
        budget = int(self.cfg['max_in_tokens']) * 3 - len(system) - 200       # about 3 characters a token, kept safe
        user = user[:max(1000, budget)]
        payload = {'model': self.models.get(task, self.cfg['model']), 'temperature': 0, 'max_tokens': max_tokens,
                   'stream': False,
                   'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]}
        if self.cfg.get('json_mode', True):
            payload['response_format'] = {'type': 'json_object'}
        headers = {'Content-Type': 'application/json', 'User-Agent': 'the-wall/1'}
        headers.update(self.cfg.get('headers') or {})
        k = self.key()
        if k:
            headers['Authorization'] = 'Bearer ' + k
        body = json.dumps(payload).encode()
        for attempt in range(2):
            self._wait_rate()
            with self.sem:
                status, out, extra = self._post(body, headers)
            if status == 200:
                self.calls['ok'] += 1
                try:
                    d = json.loads(out)
                    return ((d.get('choices') or [{}])[0].get('message') or {}).get('content') or ''
                except (ValueError, AttributeError, IndexError):
                    self.calls['bad answer'] += 1
                    return ''
            self.calls[f'HTTP {status}' if status else str(extra)] += 1
            if status in (429, 503) and attempt == 0 and (extra or 5) <= 30:
                time.sleep(extra or 5)
                continue
            if status in (401, 403):
                self.down = 'model key refused'
            elif status is None:
                self.down = 'model ' + str(extra)
            elif status not in (413, 429, 503):
                self.down = f'model HTTP {status}'
            raise ModelDown(self.down or 'model busy')
        raise ModelDown('model busy')

    def ask(self, task, system, user, max_tokens, parse):
        """One call; if the answer does not validate, one more; then None."""
        for _ in range(2):
            v = parse(self.chat(task, system, user, max_tokens))
            if v is not None:
                return v
            self.calls['invalid'] += 1
        return None
