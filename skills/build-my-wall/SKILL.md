---
name: build-my-wall
description: Build, install and customize The Wall, a calm private dashboard (calendar, mail, machines) for a household or a small business, from a copy of the-wall repository. Use when a person asks for "a wall", a home or office dashboard, or a kitchen or office screen that shows their day, mail that needs them and their machines. Interviews the person, writes local/wall.toml, guides provider setup, loads secrets without seeing them, installs with systemd and verifies with a checklist.
---

# Build my wall

The full guide is `AGENTS.md` in the repository. This is the short version. Read `AGENTS.md` before the first
install.

## Never

- See a secret: no `cat`, `echo`, print or log of a link, password, token or key. Never ask for one in the chat.
- Put a secret in `wall.toml` or the repository (secrets live in `/etc/the-wall/secrets/`, 600).
- Show details on a shared screen, or weaken the privacy gate.
- Add code that sends, deletes, moves or marks mail.
- Edit core folders. Personal things go in `local/`.

## Steps

0. **Copy:** GitHub "Use this template" (not a fork), private, or
   `gh repo create my-wall --template 23blocks-OS/the-wall --private --clone`.
   `git remote add upstream https://github.com/23blocks-OS/the-wall.git`.
1. **Interview:** who it is for, time zone, shared screens, calendars, mailboxes and providers, business addresses
   and domains, local model, machines, the always-on Linux machine, Tailscale. Propose a plan; get a yes.
2. **Choose:** `ics_calendar`, `mail` (IMAP app password by default; Microsoft device code; Gmail API only if app
   passwords are off), `machine_stats`, optional `[local_model]`. Gate: `tailscale` (best) or `login`.
3. **Config:** `cp local.example/home.toml local/wall.toml` (or `small-business.toml`), edit,
   `bin/wall check --config local/wall.toml` until there are no problems.
4. **Providers:** walk the person through `docs/connect-calendar.md` and `docs/connect-mail.md`. They click;
   they keep the values.
5. **Secrets:** the person runs `sudo bin/wall connect <id> <name>` (tests, then saves) or
   `sudo bin/wall secret set NAME`. Or the private file flow:
   `sudo install -m 600 /dev/null /root/wall-secrets.txt` → they write `NAME VALUE` lines →
   `sudo bin/wall secret import < /root/wall-secrets.txt && sudo shred -u /root/wall-secrets.txt`.
   Check with `sudo bin/wall check` (set / MISSING only).
6. **Install:** `python3 -m unittest`, `sudo sh deploy/install.sh`; Tailscale:
   `sudo tailscale serve --bg --https=8443 unix:/run/the-wall/owner.sock`. Kiosk: `docs/install.md`.
7. **Verify:** the checklist in `AGENTS.md` step 7. Key lines: `/detail.json` on the shared port gives 403;
   the owner view shows details only on the person's devices; secrets are `-rw-------` root; logs hold no content;
   `git status` shows no secret.
8. **Customize:** `docs/customize.md`. Pages in `local/pages/<id>.js` (`WALL.page`, check `w.owner`, escape with
   `w.esc`), connectors in `local/connectors/`, theme in `local/site/theme.css`.

## Update

`git fetch upstream`, `git merge upstream/main --allow-unrelated-histories` the first time (plain merge after),
read `CHANGELOG.md`, keep `local/` as it is, `python3 -m unittest`, `sudo systemctl restart the-wall`.
