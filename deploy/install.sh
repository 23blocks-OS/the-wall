#!/bin/sh
# Install The Wall on Ubuntu, Debian or Raspberry Pi OS. Run from the repository: sudo sh deploy/install.sh
# It is safe to run again. It never touches local/ and never reads or prints a secret.
set -eu
REPO=$(cd "$(dirname "$0")/.." && pwd)
[ "$(id -u)" = 0 ] || { echo "run it with sudo"; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "The Wall needs Python 3.11 or newer"; exit 1; }
[ -f "$REPO/local/wall.toml" ] || { echo "no local/wall.toml yet: copy one from local.example/ first (see AGENTS.md)"; exit 1; }
# optional: a faster, more complete calendar reader (the built-in one is used without them)
apt-get install -y python3-icalendar python3-recurring-ical-events >/dev/null 2>&1 || echo "note: python3-icalendar not installed; the built-in calendar reader is used"
install -d -m 700 /etc/the-wall /etc/the-wall/secrets /var/lib/the-wall
sed "s#/opt/the-wall#$REPO#g" "$REPO/deploy/the-wall.service" > /etc/systemd/system/the-wall.service
python3 -I "$REPO/bin/wall" check
systemctl daemon-reload
systemctl enable --now the-wall
sleep 2
systemctl --no-pager --lines=5 status the-wall || true
echo "next: load the secrets that 'wall check' lists as MISSING (AGENTS.md, step 5)"
