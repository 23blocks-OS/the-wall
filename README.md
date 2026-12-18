# The Wall

A calm, private dashboard for a home or a small business. It shows your day (calendars), what needs you (mail,
read-only) and your machines, on a TV in the kitchen, a tablet in the office, and your own phone.

![The Wall: the main page, shared view](docs/img/desktop-shared-main.png)

<!-- Screenshot placeholder: more in docs/img/ (phone and desktop, shared and owner views). -->

## Your agent builds it for you

Point your AI agent at **[AGENTS.md](AGENTS.md)** and say "build my wall". It asks you a few questions, writes
your config, walks you through connecting your calendars and mail, loads your passwords without ever seeing them,
installs the wall and checks it. Everything is configuration in one file, `local/wall.toml`, so your agent makes
the best version for you without changing the code.

## Create your wall: Use this template (not fork)

Click **Use this template** on GitHub and make a **private** copy. A fork of a public repository must stay public,
and your copy will hold your config.

```sh
gh repo create my-wall --template 23blocks-OS/the-wall --private --clone
```

## The privacy promise

- **Shared screens show how many and when, never who or what.** A TV gets busy blocks and counts. Titles, senders
  and subjects show only on your own devices, behind Tailscale or a password.
- **Secrets never go in the repository or the config.** They live in a root-only folder on the wall machine, and
  the wall never prints them.
- **Mail is read-only.** The wall never sends, deletes, moves or marks anything as read.
- **Nothing leaves your network,** except the requests to the services you connect and to the model you choose.

More in [docs/privacy.md](docs/privacy.md).

## What you need

An always-on Linux machine (a Raspberry Pi is enough) with Python 3.11 or newer. No other packages.
Optional: a local model (Ollama) to sort mail by customers and opportunities, and a screen with a kiosk browser.

| Guide | |
|---|---|
| [docs/install.md](docs/install.md) | Install on Ubuntu, Debian or Raspberry Pi OS |
| [docs/connect-calendar.md](docs/connect-calendar.md) | Google, Outlook and Microsoft 365, iCloud |
| [docs/connect-mail.md](docs/connect-mail.md) | App passwords, Microsoft sign-in, the Gmail API |
| [docs/local-model.md](docs/local-model.md) | An optional local model |
| [docs/customize.md](docs/customize.md) | Pages, connectors and a look of your own |

Try it with made-up data: `python3 tools/demo.py`, then open http://127.0.0.1:23140/.

Free and open source (MIT). Made by 23blocks.
