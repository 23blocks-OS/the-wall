# Changelog

Each version lists what changed and, under **Upgrade**, what you must do after you merge it into your copy
(see "Updating from upstream" in AGENTS.md). Your `local/` folder is never changed by an update.

## 1.0.0 (2026-12-17)

The first version.

- Config in one file, `local/wall.toml`, checked on start (`bin/wall check`). Personal pages, connectors and theme in
  `local/`, loaded on top of the core.
- Connectors: `ics_calendar` (Google, Outlook/Microsoft 365, iCloud and any ICS link; built-in reader, optional
  icalendar packages), `mail` (IMAP with an app password by default, Microsoft Graph by device code, Gmail API;
  read-only guards; rules plus an optional local model; importance first; the address each message came to),
  `machine_stats` (temperature, CPU, load, memory, disks).
- A shared client for a local OpenAI-compatible model (`[local_model]`).
- Pages: Main, Calendar, Mail, Machines; phone menu; kiosk screens with rotation (`/?screen=NAME`); pages reload
  themselves after a deploy.
- Privacy: shared views get counts and busy times only; the owner view behind Tailscale serve on a root-only unix
  socket (login and device allowlist) or a local password login.
- Secrets: `wall secret set|import|list|rm`, `wall connect`, `wall owner-password`; root-only, mode 600, never printed.
- systemd unit, install script, optional cage + Chromium kiosk.

**Upgrade:** nothing; this is the first version.

## Later (not yet)

- A shared, verified Microsoft app registration, so people do not need to register their own.
- Extras: a lab page with a galaxy view of agents and machines.
- Agent connectors (for example AI Maestro: what your agents are doing).
- A setup page in the browser, as well as the agent and the command line.
- Run as a dynamic user with systemd credentials instead of root.
