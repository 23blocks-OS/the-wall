"""The connector registry: type name -> class.

Core connectors live here. A person's own connectors live in local/connectors/<name>.py (see docs/customize.md):
each module defines one or more Connector subclasses with a unique `type`. They are loaded on top of the core ones,
so a local connector with the same type replaces the core one."""
import importlib.util
import os

from .base import Connector, Setting  # noqa: F401


def core():
    from .ics_calendar import IcsCalendar
    from .machine_stats import MachineStats
    from .mail import Mail
    return {c.type: c for c in (IcsCalendar, Mail, MachineStats)}


def local(folder):
    """Connector classes from local/connectors/*.py. -> ({type: class}, [errors])"""
    out, errs = {}, []
    d = os.path.join(folder, 'connectors')
    if not os.path.isdir(d):
        return out, errs
    for f in sorted(os.listdir(d)):
        if not f.endswith('.py') or f.startswith('_'):
            continue
        name = 'wall_local_' + f[:-3]
        try:
            spec = importlib.util.spec_from_file_location(name, os.path.join(d, f))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except Exception as e:
            errs.append(f'local/connectors/{f}: could not load ({type(e).__name__}: {e})')
            continue
        for v in vars(mod).values():
            if isinstance(v, type) and issubclass(v, Connector) and v is not Connector and v.type:
                out[v.type] = v
    return out, errs


def registry(local_folder=None):
    from ..context import LOCAL
    reg = core()
    extra, _ = local(local_folder or LOCAL)
    reg.update(extra)
    return reg
