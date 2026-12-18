# Privacy

**The promise:** a shared screen shows how many and when, never who or what. Details show only on your own
devices. Secrets never go in the repository, in `wall.toml`, in a log, or on a screen. Mail is read-only. Nothing
leaves your network, except to the services you connect and the model address you configure.

## Two views

The wall serves two views of the same pages.

| | Shared view | Owner view |
|---|---|---|
| Where | The TCP port in `[server] listen` (default `127.0.0.1:23130`) | Behind the privacy gate |
| For | A TV, a kiosk, a tablet on the wall, anyone on the network | Your own phone and computer |
| Calendar | Busy blocks, which calendar, conflicts | Titles, places, meeting type |
| Mail | Counts per kind and per domain | Senders, subjects, summaries, addresses |
| Machines | Numbers | Numbers |

The shared view comes from `/data.json`. Each connector's counts go through a whitelist (`safe_counts`) before
they leave the server. The owner view adds `/detail.json`. **The shared TCP port never serves `/detail.json`,
whatever the request headers say.** The tests check this.

## The privacy gate

Choose one in `[privacy] gate`.

### `tailscale` (recommended)

The owner view listens only on a unix socket, `/run/the-wall/owner.sock`, mode 600, owned by root. Only root
can connect to it, and on the wall machine that is `tailscaled`. Publish it on your tailnet with:

```sh
sudo tailscale serve --bg --https=8443 unix:/run/the-wall/owner.sock
```

Tailscale serve adds the header `Tailscale-User-Login` (who you are on the tailnet) and `X-Forwarded-For` (the
tailnet address of your device). The wall shows details only when **both** match:

```toml
[privacy]
gate = "tailscale"

[privacy.tailscale]
logins = ["you@example.com"]              # your tailnet login
device_ips = ["192.0.2.10", "192.0.2.11"]     # your phone and computer: their Tailscale addresses (tailscale ip -4)
```

The wall trusts these headers only on the socket, because nothing but tailscaled can write to it. On the TCP port
it ignores them. Leave `device_ips` empty to allow every device of the logins.

Then open the wall machine's Tailscale (MagicDNS) name on port 8443 on your phone, with https.

### `login`

A password on a second port. Use this without Tailscale.

```toml
[privacy]
gate = "login"

[privacy.login]
listen = "127.0.0.1:23131"
```

Set the password with `sudo bin/wall owner-password`. The wall stores only a scrypt hash, in the secret
`owner.login` (mode 600). A successful sign-in sets an HttpOnly, SameSite=Strict, Secure session cookie. After 5
wrong passwords in 5 minutes, sign-in pauses.

The cookie is Secure, so put HTTPS in front of this port (a reverse proxy such as Caddy). For a trial on one
machine only, `secure_cookie = false` lets it work on plain http://127.0.0.1.

### `none`

No owner view. Every screen shows counts only.

## Secrets

- Secrets live in `/etc/the-wall/secrets/` (set with `[server] secrets_dir`). The folder is mode 700, each file is
  mode 600, owned by root. The wall refuses a secrets folder inside the repository.
- `wall.toml` holds only the **names** of secrets (`password_secret = "..."`). The wall refuses a config with a key
  such as `password`, `token`, `api_key` or a calendar `url`.
- The command line prints status lines only: `ok`, `set`, `MISSING`, `HTTP 404`, never a value.

### Load a secret yourself

```sh
sudo bin/wall secret set mail.home.password
```

On a terminal it asks with a hidden prompt. In a script it reads one line from stdin.

### Let an agent load secrets without seeing them

When an agent sets up your wall, it must never see your passwords or links. Use this flow:

1. The agent makes an empty private file for you and tells you its path and the names to fill:

   ```sh
   sudo install -m 600 /dev/null /root/wall-secrets.txt
   ```

2. You open the file in your own editor (`sudo nano /root/wall-secrets.txt`) and write one secret per line,
   the name, a space, then the value:

   ```
   calendar.family https://calendar.example.com/private-.../basic.ics
   mail.home.password abcdefghijklmnop
   ```

3. The agent loads it line by line, and then deletes the file. It never prints the file:

   ```sh
   sudo bin/wall secret import < /root/wall-secrets.txt && sudo shred -u /root/wall-secrets.txt
   ```

   The import prints only `2 secrets saved` and the line numbers of lines it could not use.

4. The agent checks with `sudo bin/wall check`: each secret shows as `set` or `MISSING`.

`wall connect` is better for calendar links and app passwords when you can type in a terminal yourself: it tests
the value before it saves it.

## Your copy of the repository

Your wall lives in `local/` in your own copy of the repository (made with "Use this template"). If that copy is
**public**, everything in `local/` is public too: your `wall.toml` names your calendars, your mail addresses and
your tailnet login. **Make your copy private** unless you are sure. Secrets are never in the repository, either way.

## What the wall stores

- `/var/lib/the-wall/` (mode 700): the mail database (subjects, senders, summaries, labels for the last
  `keep_days` days, default 14), and nothing else. Calendars are kept in memory only.
- Logs (journald): counts and short error kinds only. No subjects, senders, links, tokens or passwords.
