# Install

The wall runs on any Linux machine that is always on: a Raspberry Pi 4 or 5, an old laptop, a mini PC, a home
server. It needs **Python 3.11 or newer** and nothing else: only the standard library.

Tested on Ubuntu 24.04, Debian 12 and Raspberry Pi OS (Bookworm). macOS works for a trial (`bin/wall serve` with
your own folders), not as a service.

## 1. Get your copy

Make your own copy of the repository with **Use this template** on GitHub (see `AGENTS.md`, step 0), then clone it
on the wall machine:

```sh
sudo apt install git python3
git clone https://github.com/<you>/my-wall.git ~/my-wall
cd ~/my-wall
python3 --version          # 3.11 or newer
python3 -m unittest        # all tests pass
```

Optional, for a faster and more complete calendar reader:

```sh
sudo apt install python3-icalendar python3-recurring-ical-events
```

(Debian 12 and Raspberry Pi OS have both. On older systems the built-in reader is used and works.)

## 2. Write your config

```sh
mkdir -p local
cp local.example/home.toml local/wall.toml          # or small-business.toml
nano local/wall.toml
bin/wall check                                       # shows problems, and each secret as set or MISSING
```

`bin/wall check` needs root to see the secrets folder. Before install, it may say "permission denied": that is fine.

## 3. Install the service

```sh
sudo sh deploy/install.sh
```

It makes `/etc/the-wall/secrets` and `/var/lib/the-wall` (mode 700), installs `deploy/the-wall.service` with
the path of your copy, checks the config, and starts the service. Or do it by hand:

```sh
sudo install -d -m 700 /etc/the-wall /etc/the-wall/secrets /var/lib/the-wall
sudo cp deploy/the-wall.service /etc/systemd/system/       # then edit the two /opt/the-wall paths
sudo systemctl daemon-reload
sudo systemctl enable --now the-wall
```

The service runs as root, because the secrets are root-only, but with no capabilities and a read-only system
(see the comments in the unit file).

## 4. Connect your sources and the gate

- Calendars: `docs/connect-calendar.md`
- Mail: `docs/connect-mail.md`
- A local model (optional): `docs/local-model.md`
- The privacy gate: `docs/privacy.md` (for Tailscale: `sudo tailscale serve --bg --https=8443 unix:/run/the-wall/owner.sock`)

Then `sudo systemctl restart the-wall` and `sudo bin/wall status`.

## 5. Open it

- Shared view: `http://<wall machine>:23130/`, if you set `listen = "0.0.0.0:23130"`. The default listens only on
  127.0.0.1 (the machine itself).
- Owner view: through your gate (Tailscale serve, or the login port).
- A screen: `http://<wall machine>:23130/?screen=kitchen` shows the pages of `[[screens]]` named `kitchen` and turns
  through them.

## Optional: a screen on the machine itself (kiosk)

For a monitor or TV connected to the wall machine, use `cage` (a one-window Wayland compositor) and Chromium:

```sh
sudo apt install cage chromium            # Raspberry Pi OS: chromium-browser
sudo useradd -m -G video,render,input wall-kiosk
sudo cp deploy/the-wall-kiosk.service /etc/systemd/system/
sudo nano /etc/systemd/system/the-wall-kiosk.service    # the screen name and the browser path
sudo systemctl enable --now the-wall-kiosk
```

If the screen goes white after it is turned off and on, add the hotplug fix. When the screen comes back, it restarts the kiosk once, at most once a minute:

```sh
sudo install -m 755 deploy/the-wall-kiosk-hotplug /usr/local/sbin/
sudo cp deploy/90-the-wall-kiosk-hotplug.rules /etc/udev/rules.d/
sudo udevadm control --reload
```

The kiosk shows the shared view, never the owner view. To keep the screen on, turn off screen blanking in your
system settings, or add `consoleblank=0` to the kernel command line.

## Update

See "Updating from upstream" in `AGENTS.md`. After an update, open pages reload by themselves.

## Remove

```sh
sudo systemctl disable --now the-wall the-wall-kiosk
sudo rm /etc/systemd/system/the-wall*.service
sudo rm -r /var/lib/the-wall /etc/the-wall          # this deletes your stored secrets
```
