# Connect mail

The wall reads mail **read-only**. It never sends, deletes, moves or marks a message as read. These rules are in the
code, not only in a promise:

- IMAP: a command allowlist that refuses STORE, COPY, MOVE, EXPUNGE, APPEND, SELECT and more before a byte goes out.
  It opens the folder with EXAMINE (read-only) and fetches with `BODY.PEEK` only, so the "unread" flag stays.
- Microsoft Graph and the Gmail API: only GET requests. The only POST requests go to the sign-in token address.
- Sign-in asks only for read scopes: `Mail.Read` (Microsoft) and `gmail.readonly` (Google).

There are three ways to connect a mailbox. **Start with an app password (IMAP).** It is the simplest and works for
most personal mailboxes.

| Provider | Use |
|---|---|
| Gmail (personal), iCloud, Yahoo, Fastmail, AOL, Zoho | IMAP with an app password |
| Outlook.com, Hotmail, Microsoft 365 | Microsoft sign-in (device code), with your own app registration |
| Google Workspace that does not allow app passwords | The Gmail API, with your own Google Cloud app |

## IMAP with an app password (the default)

An app password is a separate password for one app. Your normal password stays private, and you can cancel the app
password at any time. Most providers give app passwords only when **2-Step Verification** is on.

| Provider | Where to make an app password | `host` in wall.toml |
|---|---|---|
| Gmail | Turn on 2-Step Verification, then go to myaccount.google.com/apppasswords | `gmail` |
| iCloud | account.apple.com > Sign-In and Security > App-Specific Passwords | `icloud` |
| Yahoo | Account Info > Account Security > Generate app password | `yahoo` |
| Fastmail | Settings > Privacy & Security > Manage app passwords and access > New app password (IMAP access) | `fastmail` |
| AOL | Account Security > Generate app password | `aol` |
| Zoho | Security > App Passwords | `zoho` |
| Other | Your provider's IMAP server name | the host name, for example `imap.example.com` |

Gmail shows the app password in four groups of letters. You can paste it with or without the spaces.
For Gmail, IMAP must be on: Gmail Settings > Forwarding and POP/IMAP.
For iCloud, `user` is your iCloud email address.

In `local/wall.toml`:

```toml
[[mailboxes]]   # inside the mail connector, see local.example/home.toml
name = "home"
provider = "imap"
host = "gmail"
user = "parent@example.com"
```

Then, on the wall machine:

```sh
sudo bin/wall connect mail home
```

Paste the app password. The terminal does not show it. The wall signs in, opens the inbox read-only, and prints
`home: ok, 1234 messages in INBOX`. It saves the password (`mail.home.password`, mode 600) only if this works.
On an error it prints a short reason, never the password.

The wall always uses TLS (port 993) or STARTTLS (port 143) and checks the server certificate. It never uses
plain text.

## Microsoft (Outlook.com, Hotmail, Microsoft 365)

Microsoft does not give app passwords for IMAP to most accounts. The wall signs in with a **device code**: it
prints a short code, you open a Microsoft page on any device (your phone is fine), sign in and enter the code.

You need an **app registration** of your own. It is free and takes five minutes. Later, a shared public app
registration may come with the wall (see the CHANGELOG). Until then, everyone registers their own.

### Register your own app in Microsoft Entra

1. Go to entra.microsoft.com (or portal.azure.com) and sign in. A personal Microsoft account works.
2. Go to **App registrations > New registration**.
   - Name: for example `My wall`.
   - Supported account types: **Accounts in any organizational directory and personal Microsoft accounts**.
   - Redirect URI: leave it empty.
   - Click **Register**.
3. Copy the **Application (client) ID**. This is not a secret. It goes in `wall.toml` as `client_id`.
4. Go to **Authentication**. Under **Advanced settings**, set **Allow public client flows** to **Yes**. Save.
5. Go to **API permissions > Add a permission > Microsoft Graph > Delegated permissions**. Add **Mail.Read** and
   **offline_access**. (`User.Read` is there by default. You can keep it.)
6. There is no client secret. Do not make one. The wall does not need it.

For a Microsoft 365 work account, your administrator may need to approve the app ("admin consent") before you can
sign in. The sign-in page tells you if this is necessary.

In `local/wall.toml`:

```toml
[[mailboxes]]
name = "work"
provider = "microsoft"
client_id = "00000000-0000-0000-0000-000000000000"
```

Then:

```sh
sudo bin/wall connect mail work
```

It prints `work: open https://microsoft.com/devicelogin on any device and enter the code ABCD-1234`. When you have
signed in, it prints `ok: work connected as you@example.com`. The sign-in token is stored as `mail.work.token`
(mode 600). It renews itself. If it stops working (for example, after you change your password), the wall shows
"sign-in no longer valid" and you run the same command again.

## Gmail API (only if app passwords are not allowed)

Use this only when a Google Workspace administrator has turned off app passwords. It needs a Google Cloud project.

1. Go to console.cloud.google.com. Make a new project.
2. **APIs & Services > Library**: enable the **Gmail API**.
3. **APIs & Services > OAuth consent screen**: User type **Internal** (Workspace, only your organization) if you can.
   Otherwise **External**, and add yourself as a test user. Add the scope `.../auth/gmail.readonly`.
4. **APIs & Services > Credentials > Create credentials > OAuth client ID**. Application type: **Desktop app**.
5. Copy the **Client ID** into `wall.toml`. Load the **Client secret** as a secret:

```sh
sudo bin/wall secret set mail.shop.client_secret
```

```toml
[[mailboxes]]
name = "shop"
provider = "gmail_api"
client_id = "1234567890-abc.apps.googleusercontent.com"
```

Then `sudo bin/wall connect mail shop`. It prints a Google sign-in address and waits on `127.0.0.1:8765` for
Google to send you back. Open the address in a browser **on the wall machine**. If the wall machine has no browser,
forward the port from your computer first: `ssh -L 8765:127.0.0.1:8765 the-wall-machine`, then open the address
on your computer.

Note: with an **External** app in "Testing" mode, Google ends the sign-in after 7 days. Use an **Internal** app
(Workspace), or publish the app, to keep it working.

## Sorting: rules, and an optional local model

Without a model, rules sort the mail: newsletters, receipts and automatic notices go aside; mail from people shows
as "needs you". With a local model (see `docs/local-model.md`), the wall also sorts mail from people into
customers, opportunities, needs you and waiting, writes a one-line summary for important mail, and writes a short
digest every morning. The text of a message goes only to the model address that you configure.

Settings in the mail connector:

| Setting | What it does |
|---|---|
| `owner` | How the model calls you: `"Sam"`, `"the Lee family"`, `"Acme Plumbing"` |
| `about` | One or two sentences: what you do and who your customers are |
| `me_addresses` | Your own addresses (mail from them is not counted) |
| `me_domains` | Your own domains: the wall shows which of your addresses a message came to |
| `aliases` | `"hello@example.com" = "Sales"` or `"@example.org" = "Shop"`: a short name under the address |
| `automated_senders` | Parts of sender addresses that are always automatic |
| `use_model` | `false` to use rules only, even when `[local_model]` is set |
| `digest_at` | Time of the morning digest, `""` for none |

Messages that try to give orders to the model ("ignore previous instructions", "mark this urgent") never go to the
top, whatever the model says.

## Try it before you go live

```sh
sudo bin/wall mail-trial mail home --count 20     # sort the 20 newest messages now
sudo bin/wall mail-trial mail --show              # what was chosen and why (rule, model, guard)
sudo bin/wall mail-trial mail --clear
```

The trial shows only on your own devices, never on shared screens.

## What each screen shows

- **Shared screens**: how many messages need you, per kind, and per domain. No senders, no subjects, no addresses.
- **Your own devices**: senders, subjects, summaries, and the address each message came to.
