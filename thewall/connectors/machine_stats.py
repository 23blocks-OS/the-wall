"""The machine the wall runs on: CPU temperature, load, CPU use, memory, disks, uptime.

Linux: /proc and /sys (thermal zones and hwmon; no extra packages). macOS: best effort (load, memory, disks; no
temperature without extra tools). Everything here is a number about the machine, so it is all safe for shared
screens: detail is empty.

`root` (default "/") lets tests and demos read a copy of /proc and /sys from a folder.
"""
import collections
import os
import platform
import re
import subprocess
import time

from .base import Connector, Setting, iso

# Which temperature counts as "the CPU", best first
CPU_ZONES = ('x86_pkg_temp', 'cpu-thermal', 'cpu_thermal', 'soc_thermal', 'cpu')
CPU_HWMON = ('coretemp', 'k10temp', 'zenpower', 'cpu_thermal', 'cpu-thermal')


def _rd(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


class MachineStats(Connector):
    type = 'machine_stats'
    title = 'This machine'
    page = 'machines'
    every = 20
    SETTINGS = {
        'every': Setting('int', 20, 'seconds between reads'),
        'label': Setting('str', '', 'the name shown on the wall (default: the host name)'),
        'disks': Setting('table', {'system': '/'}, 'name = mount point, for each disk to show'),
        'hot': Setting('int', 90, 'a CPU temperature (°C) shown as hot'),
        'root': Setting('str', '/', 'read /proc and /sys under this folder (tests and demos)'),
    }

    @classmethod
    def check(cls, cid, s):
        d = s.get('disks', {})
        if any(not isinstance(v, str) or not v.startswith('/') for v in d.values()):
            return [f'connector "{cid}" (machine_stats): each disk is name = "/a/mount/point"']
        return []

    def __init__(self, cid, settings, ctx):
        super().__init__(cid, settings, ctx)
        self.root = self.settings.get('root') or '/'
        self.prev_cpu = None
        self.hist = collections.deque(maxlen=90)

    def p(self, path):
        return os.path.join(self.root, path.lstrip('/'))

    # ---- Linux
    def cpu_temp(self):
        best = None
        for z in sorted(os.listdir(self.p('/sys/class/thermal')) if os.path.isdir(self.p('/sys/class/thermal')) else []):
            if not z.startswith('thermal_zone'):
                continue
            typ = (_rd(self.p(f'/sys/class/thermal/{z}/type'), '') or '').lower()
            t = _rd(self.p(f'/sys/class/thermal/{z}/temp'))
            if not t or not t.lstrip('-').isdigit():
                continue
            rank = next((i for i, n in enumerate(CPU_ZONES) if typ.startswith(n)), None)
            if rank is not None and (best is None or rank < best[0]):
                best = (rank, int(t) / 1000)
        if best:
            return round(best[1])
        hw = self.p('/sys/class/hwmon')
        for h in sorted(os.listdir(hw)) if os.path.isdir(hw) else []:
            name = (_rd(os.path.join(hw, h, 'name'), '') or '').lower()
            if name not in CPU_HWMON:
                continue
            vals = []
            for f in os.listdir(os.path.join(hw, h)):
                if re.fullmatch(r'temp\d+_input', f):
                    v = _rd(os.path.join(hw, h, f))
                    if v and v.lstrip('-').isdigit():
                        vals.append(int(v) / 1000)
            if vals:
                return round(max(vals))
        return None

    def cpu_use(self):
        line = (_rd(self.p('/proc/stat'), '') or '').split('\n')[0].split()
        if not line or line[0] != 'cpu':
            return None
        vals = [int(x) for x in line[1:] if x.isdigit()]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        prev, self.prev_cpu = self.prev_cpu, (total, idle)
        if not prev or total <= prev[0]:
            return None
        return round(100 * (1 - (idle - prev[1]) / (total - prev[0])), 1)

    def linux(self, m):
        m['temp'] = self.cpu_temp()
        mi = {}
        for line in (_rd(self.p('/proc/meminfo'), '') or '').splitlines():
            if ':' in line:
                k, v = line.split(':', 1)
                if v.split() and v.split()[0].isdigit():
                    mi[k] = int(v.split()[0])
        if mi:
            m['memTotal'] = round(mi.get('MemTotal', 0) / 1048576, 1)
            m['memFree'] = round(mi.get('MemAvailable', mi.get('MemFree', 0)) / 1048576, 1)
        la = (_rd(self.p('/proc/loadavg'), '') or '').split()
        if la:
            m['load'] = float(la[0])
        up = (_rd(self.p('/proc/uptime'), '') or '').split()
        if up:
            m['uptime'] = int(float(up[0]))
        m['cpu'] = self.cpu_use()

    # ---- macOS, best effort
    def mac(self, m):
        try:
            m['load'] = round(os.getloadavg()[0], 2)
        except OSError:
            pass
        try:
            total = int(subprocess.run(['sysctl', '-n', 'hw.memsize'], capture_output=True, text=True, timeout=3).stdout)
            vm = subprocess.run(['vm_stat'], capture_output=True, text=True, timeout=3).stdout
            page = int(re.search(r'page size of (\d+)', vm).group(1))
            free = sum(int(re.search(rf'{k}:\s+(\d+)', vm).group(1)) for k in ('Pages free', 'Pages inactive', 'Pages speculative'))
            m['memTotal'], m['memFree'] = round(total / 2**30, 1), round(free * page / 2**30, 1)
        except Exception:
            pass
        try:
            boot = subprocess.run(['sysctl', '-n', 'kern.boottime'], capture_output=True, text=True, timeout=3).stdout
            m['uptime'] = int(time.time() - int(re.search(r'sec = (\d+)', boot).group(1)))
        except Exception:
            pass
        m['temp'] = None

    def collect(self):
        m = {'label': self.settings.get('label') or platform.node().split('.')[0] or 'this machine',
             'cores': os.cpu_count(), 'hot': int(self.settings.get('hot') or 90)}
        if self.root != '/' or platform.system() == 'Linux':
            self.linux(m)
        elif platform.system() == 'Darwin':
            self.mac(m)
        disks = {}
        for name, path in (self.settings.get('disks') or {}).items():
            try:
                s = os.statvfs(path)
                disks[name] = {'free': round(s.f_bavail * s.f_frsize / 1e9), 'total': round(s.f_blocks * s.f_frsize / 1e9)}
            except OSError:
                disks[name] = None
        m['disks'] = disks
        self.hist.append([int(time.time()), m.get('temp'), m.get('cpu'), m.get('load')])
        m['hist'] = list(self.hist)
        m['at'] = iso()
        self.set_status(connected=True, ok=True, error=None, at=m['at'])
        return {'counts': m, 'detail': {}}

    @staticmethod
    def safe_counts(c):
        if not isinstance(c, dict):
            return None
        num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        out = {k: num(c.get(k)) for k in ('temp', 'load', 'cpu', 'cores', 'memTotal', 'memFree', 'uptime', 'hot')}
        out['label'] = str(c.get('label') or '')[:40]
        out['at'] = c.get('at')
        out['disks'] = {str(k)[:24]: ({'free': num(v.get('free')), 'total': num(v.get('total'))} if isinstance(v, dict) else None)
                        for k, v in (c.get('disks') or {}).items()}
        out['hist'] = [[num(x) for x in h[:4]] for h in (c.get('hist') or []) if isinstance(h, list)][-90:]
        return out
