"""An example connector of your own: the temperature that a sensor writes to a file (for example a script that reads
a thermometer every minute and writes "21.5" to /run/sensors/outside). Copy it to local/connectors/, change it, and
add it to local/wall.toml:

    [[connectors]]
    id = "outside"
    type = "weather_example"
    place = "Kitchen window"
    file = "/run/sensors/outside"

It shows the whole contract: SETTINGS, secrets() (none here), collect() -> counts and detail, safe_counts(), status.
A page of your own (local/pages/*.js) reads it from w.data.connectors.outside.counts.
"""
from thewall.connectors.base import Connector, Setting, iso


class WeatherExample(Connector):
    type = 'weather_example'
    title = 'A sensor that writes a number to a file'
    page = 'main'
    every = 60
    SETTINGS = {
        'every': Setting('int', 60, 'seconds between reads'),
        'place': Setting('str', 'Outside', 'shown on the wall'),
        'file': Setting('str', '/run/sensors/outside', 'a file that holds one number, in °C'),
    }

    def collect(self):
        try:
            with open(self.settings['file']) as f:
                value = round(float(f.read().strip()), 1)
            self.set_status(connected=True, ok=True, error=None, at=iso())
        except (OSError, ValueError) as e:
            value = None
            self.set_status(connected=True, ok=False, error=f'could not read the sensor ({type(e).__name__})', at=iso())
        # counts: safe for every screen. detail: for the owner only (nothing private here).
        return {'counts': {'place': self.settings['place'], 'celsius': value, 'at': iso()}, 'detail': {}}

    @staticmethod
    def safe_counts(c):
        if not isinstance(c, dict):
            return None
        v = c.get('celsius')
        return {'place': str(c.get('place') or '')[:40], 'celsius': v if isinstance(v, (int, float)) else None, 'at': c.get('at')}
