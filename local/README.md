# local/

Your wall lives here: everything personal, and nothing else. The core folders (`thewall/`, `site/`, `docs/`,
`deploy/`) come from upstream and you normally never edit them, so updates merge cleanly.

| Put here | What |
|---|---|
| `wall.toml` | Your configuration. Start from `local.example/home.toml` or `local.example/small-business.toml`. |
| `pages/<id>.js` | Pages of your own (see `local.example/pages/notes.js`). |
| `connectors/<name>.py` | Connectors of your own (see `local.example/connectors/weather_example.py`). |
| `site/` | Overrides of the core look: `theme.css`, a logo, fonts. A file here wins over the one in `site/`. |

Never put a secret here (a password, a token, a calendar link). Secrets live outside the repository, in
`/etc/the-wall/secrets/`, loaded with `bin/wall secret set` (see `docs/privacy.md`). If your copy of the
repository is public, everything in this folder is public too: keep the repository private if `wall.toml`
names addresses you do not want to share.
