# Contributing

Thank you for helping. The Wall is free, and it stays small, private and easy for an agent to set up.

## Before you open a pull request

- **No personal data.** Use `example.com`, `example.org` and `example.net` for addresses and domains, and
  RFC 5737 addresses (`192.0.2.x`, `198.51.100.x`, `203.0.113.x`) for IPs. No real names, calendars, mailboxes,
  host names or tokens, in code, tests, docs or screenshots. Screenshots come from `tools/demo.py`.
- **Your own wall stays in your copy.** Never send `local/` content upstream. If you made your wall with
  "Use this template", open pull requests from a separate fork of upstream, not from your wall.
- **Tests pass:** `python3 -m unittest` (standard library only; the IMAP tests need the `openssl` command).
- **Standard library only** in `thewall/`. Optional packages are allowed only with a working fallback.

## What fits

- New connectors: one module in `thewall/connectors/`, with `SETTINGS`, `secrets()` (names only), `collect()`
  returning counts and detail, `safe_counts()`, `status()`, tests with a fake server, and a guide in `docs/`.
  Counts must be safe for a shared screen. Connectors read; they never write to the source.
- Fixes to the calendar reader, the mail sorting, the page, the docs.
- Clearer docs. Write short sentences in plain English: many readers are not native speakers.

## What does not fit

- Anything that sends data to a service the person did not choose (analytics, font or script CDNs).
- Anything that writes to a mailbox or a calendar.
- Accounts, a cloud service, or payments.

## Changes

Add a line to `CHANGELOG.md`, with an upgrade note when people must do something after they update.
