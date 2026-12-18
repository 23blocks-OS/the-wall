# AGENTS.md: build a wall for your person

You are an AI agent. A person pointed you at this repository and asked for "a wall": a calm page on a screen at
home or at work that shows their day (calendar), what needs them (mail) and their machines, and that keeps
private things private. This file tells you how to build the best wall for them, safely, from start to finish.

Read this whole file before you act. The details are in `docs/`.

## Rules you never break

1. **Never see a secret.** Calendar links, app passwords, tokens and keys go from the person to the wall without
   passing through you: the person types them in their own terminal (`wall connect`, `wall secret set`), or writes
   them in a private file that you load and delete without reading (step 5). Never `cat`, `echo`, print, log or
   commit a secret. Never ask the person to paste one into the chat. If they paste one anyway, tell them to
   revoke it and make a new one.
2. **Never put a secret in `wall.toml` or in the repository.** Secrets live in `/etc/the-wall/secrets/`. The wall
   refuses a config that holds one.
3. **Shared screens show counts only.** Never point a shared screen at the owner view, and never weaken the gate
   to make something "work".
4. **Read-only.** The wall never sends, deletes, moves or marks mail. Do not add code that does.
5. **Do not edit the core.** Everything personal goes in `local/`. If the core needs a change, propose it upstream.
6. **Ask before you do things the person did not expect**: install packages, open ports, change the network,
   restart services that are not the wall.

## Step 0: Create your copy

The person needs their own copy of this repository. Use **Use this template**, not a fork:
a fork of a public repository must stay public, it carries the upstream history, and it is easy to open a pull
request with personal content by mistake. A template copy starts with clean history and can be private.

- On GitHub: open `https://github.com/23blocks-OS/the-wall`, click **Use this template > Create a new repository**,
  choose **Private** (recommended: `local/wall.toml` will name their addresses), then clone it.
- Or with the GitHub CLI:

  ```sh
  gh repo create my-wall --template 23blocks-OS/the-wall --private --clone
  cd my-wall
  ```

Then add upstream so updates can come in later (see "Updating from upstream"):

```sh
git remote add upstream https://github.com/23blocks-OS/the-wall.git
```

## Step 1: Interview the person

Ask short questions, a few at a time. Do not ask for any secret. Find out:

1. **Who is it for?** A household, one person, or a small business? What should the wall call them? (title, `owner`)
2. **Where are they?** Their time zone (an IANA name such as `America/Chicago`).
3. **Which screens?** A TV or tablet in a shared room (shared view, counts only), their own phone and computer
   (owner view, details). Name each shared screen (`kitchen`, `office`).
4. **Calendars:** which ones (Google, Outlook/Microsoft 365, iCloud, other) and a short name for each.
5. **Mail:** which mailboxes and providers. Personal Gmail, iCloud, Yahoo, Fastmail: app password (IMAP).
   Outlook/Hotmail/Microsoft 365: Microsoft sign-in. Google Workspace without app passwords: Gmail API.
   For a business: which addresses are customers' entry points (`hello@`, `support@`), and their own domains.
6. **A local model?** Do they have, or want, Ollama or another local model server? A GPU? If not, rules sort mail.
7. **Machines:** should the wall show the wall machine's temperature, load and disks? Other disks to watch?
8. **The machine:** what always-on Linux machine will run the wall? Do they use Tailscale?

Then propose a plan in a few lines (pages, connectors, gate, screens) and get a yes.

## Step 2: Choose connectors and the gate

| Need | Connector | Guide |
|---|---|---|
| Calendars | `ics_calendar` | `docs/connect-calendar.md` |
| Mail | `mail` (+ optional `[local_model]`) | `docs/connect-mail.md`, `docs/local-model.md` |
| The machine | `machine_stats` | `docs/customize.md` |
| Something else | a connector of their own in `local/connectors/` | `docs/customize.md` |

Gate (`docs/privacy.md`): **`tailscale`** when they use Tailscale (best), **`login`** otherwise (a password, with
HTTPS in front), `none` when there is no owner view.

## Step 3: Write `local/wall.toml`

Start from an example. Do not invent keys: unknown keys are errors.

```sh
mkdir -p local
cp local.example/home.toml local/wall.toml          # a household
cp local.example/small-business.toml local/wall.toml   # a small business
```

Edit it with the interview answers. Then:

```sh
bin/wall check --config local/wall.toml
```

Fix every problem it lists. `MISSING` secrets are fine at this point.

Commit `local/wall.toml` in **their** copy only when they agree, and only if their copy is private or they accept
that the file is public.

## Step 4: Guide the provider setup

Walk the person through each provider, one at a time, with the guide open. You tell them where to click; they do
the clicking and keep the secret values to themselves.

- Calendar links: `docs/connect-calendar.md` (Google secret iCal address and the Workspace admin setting; Outlook
  publish ICS; iCloud public link).
- App passwords: `docs/connect-mail.md` (2-Step Verification first).
- Microsoft: their own Entra app registration (`docs/connect-mail.md`). The client ID is not a secret: it goes in
  `wall.toml`.
- Gmail API only if app passwords are not allowed.

## Step 5: Load the secrets, without seeing them

Best: the person runs the command in their own terminal on the wall machine, and types or pastes the value there:

```sh
sudo bin/wall connect family school        # a calendar link: tested, then saved
sudo bin/wall connect mail home            # an app password: tested, then saved
sudo bin/wall connect mail work            # Microsoft: prints a code to enter at microsoft.com/devicelogin
sudo bin/wall owner-password               # the login gate only
```

When you run commands for them and they cannot type in a terminal: the private file flow.

1. Make the file (you do not write into it):

   ```sh
   sudo install -m 600 /dev/null /root/wall-secrets.txt
   ```

2. Tell them the exact names to fill, one per line, `NAME VALUE` (from `bin/wall check`, for example
   `calendar.family`, `mail.home.password`). They open it with `sudo nano /root/wall-secrets.txt` and save.
3. Load it and delete it, without reading it:

   ```sh
   sudo bin/wall secret import < /root/wall-secrets.txt && sudo shred -u /root/wall-secrets.txt
   ```

4. Check: `sudo bin/wall check`. Every secret must say `set`. Never print a value to check it.

For Microsoft and the Gmail API, the sign-in itself is the person's job (a code or a browser page). You run
`wall connect` and relay the status lines.

## Step 6: Install with systemd

Follow `docs/install.md`. In short:

```sh
python3 -m unittest                  # all tests pass on their machine
sudo sh deploy/install.sh            # folders, the service, a config check, start
```

For the Tailscale gate:

```sh
sudo tailscale serve --bg --https=8443 unix:/run/the-wall/owner.sock
```

For a screen on the machine itself: the kiosk unit in `docs/install.md`.

## Step 7: Verify, with this checklist

Go through every line. Report each one to the person as done or not done.

- [ ] `python3 -m unittest` passes.
- [ ] `sudo bin/wall check`: no problems, every secret `set`.
- [ ] `sudo systemctl status the-wall`: active. `journalctl -u the-wall -n 50` shows no errors, and no subject,
      sender, link or password.
- [ ] `sudo bin/wall status`: each connector `ok`.
- [ ] Shared view, from another device: `curl -s http://<machine>:23130/data.json` answers;
      `curl -s -o /dev/null -w '%{http_code}' http://<machine>:23130/detail.json` gives **403**.
- [ ] The shared page shows busy blocks and counts, and no titles, senders or subjects.
- [ ] The owner view, on the person's phone: titles and senders show. Footer says "details: this device".
- [ ] From a device that is not theirs (or another tailnet login): no details.
- [ ] `ls -l /etc/the-wall/secrets`: every file `-rw-------` root. `/run/the-wall/owner.sock` is `srw-------`.
- [ ] `git status` in their copy: no secret, no state file. `local/` holds only config, pages, connectors, site.
- [ ] Each shared screen opens `/?screen=<name>` and turns through its pages.
- [ ] Mail: `sudo bin/wall mail-trial mail <mailbox> --count 20`, then look at the trial on the owner view with the
      person. Tune `about`, `aliases` and `automated_senders` until the sorting looks right. Then `--clear`.

## Step 8: Customize, safely

Read `docs/customize.md`. Short version:

- Pages, titles and screens: `local/wall.toml`.
- A page of their own: `local/pages/<id>.js` with `WALL.page(...)`. Show details only when `w.owner` is true.
  Escape all text with `w.esc()`.
- A source of their own: `local/connectors/<name>.py`. Counts safe for shared screens; `safe_counts` written;
  secrets by name only; read-only.
- Colors and fonts: `local/site/theme.css`. No font services or other sites.

After every change: `bin/wall check`, `python3 -m unittest`, `sudo systemctl restart the-wall`, and the
checklist lines it touches.

## Updating from upstream

Upstream fixes and new connectors arrive in `23blocks-OS/the-wall`. To take them in:

```sh
git remote add upstream https://github.com/23blocks-OS/the-wall.git   # once
git fetch upstream
git merge upstream/main --allow-unrelated-histories               # the FIRST time only (a template copy has its own history)
git merge upstream/main                                           # every time after that
```

- Read `CHANGELOG.md` first: it has upgrade notes.
- Resolve conflicts. **Never overwrite `local/`** with an upstream version: on a conflict in `local/`, keep theirs
  (`git checkout --ours local/`). Upstream changes only `local/README.md` there.
- Run `python3 -m unittest` and `bin/wall check`.
- Redeploy: `sudo systemctl restart the-wall`. Open pages reload by themselves.

## Where things are

```
thewall/            the server, the connectors, the CLI (core)
site/               the page: index.html, wall.css, wall.js, theme.css (core)
local/              everything personal: wall.toml, pages/, connectors/, site/ (yours)
local.example/      examples to copy into local/
docs/               the guides
deploy/             systemd units and install.sh
tests/              python3 -m unittest
tools/              demo.py (a wall with made-up data) and shots.cjs (screenshots)
```
