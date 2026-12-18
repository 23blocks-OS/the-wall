# Customize

Everything personal goes in `local/`. The core folders (`thewall/`, `site/`, `docs/`, `deploy/`, `tests/`) come
from upstream. Do not edit them: then updates merge without conflicts. The server loads `local/` on top of the
core, and when a name is in both, **`local/` wins**.

| You want | Put it in |
|---|---|
| Other pages, a title, screens, connectors | `local/wall.toml` |
| A page of your own | `local/pages/<id>.js` |
| A data source of your own | `local/connectors/<name>.py` |
| Your colors, fonts or a logo | `local/site/` |

After a change: `bin/wall check`, then `sudo systemctl restart the-wall`. Open pages reload by themselves.

## Pages and screens

```toml
pages = ["main", "calendar", { id = "mail", title = "Inbox" }, "machines"]

[[screens]]
name = "kitchen"              # open /?screen=kitchen on the kitchen tablet
pages = ["main", "calendar"]
rotate_seconds = 90           # 0 = no rotation
```

The core pages are `main` (one look at everything), `calendar`, `mail` and `machines`. A page shows only the
connectors of its type. If no connector of that type is set, the page says so.

## A page of your own

Copy `local.example/pages/notes.js` to `local/pages/notes.js` and add `"notes"` to `pages`. A page is one function
that returns HTML:

```js
WALL.page('notes', {
  render(w) {
    return `<section>${w.lead('Bins go out on Tuesday.', 'A page of your own.')}</section>`;
  }
});
```

`w` gives you:

- `w.data`: the counts of every connector (`w.data.connectors.<id>.counts`), safe for every screen.
- `w.detail`: the details, or `null` on a shared screen.
- `w.owner`: `true` on your own devices.
- `w.config`: the title, time zone, pages and screens.
- Building blocks that match the look: `w.lead`, `w.kick`, `w.figs`, `w.rows`, `w.notes`, `w.spark`, `w.mark`.
- Helpers: `w.esc` (always escape text), `w.hm`, `w.dayName`, `w.dkey`, `w.ago`, `w.plural`.

Rules for a page of your own:

1. Show details only when `w.owner` is true. A shared screen gets `w.detail === null`.
2. Escape every text that comes from data with `w.esc()`.
3. Load nothing from other sites. The page's security policy blocks scripts, fonts and images from other sites.

## A connector of your own

Copy `local.example/connectors/weather_example.py` to `local/connectors/` and add it to `wall.toml`:

```toml
[[connectors]]
id = "outside"
type = "weather_example"
place = "Kitchen window"
```

A connector is a Python class with:

- `type`, `title`, `page`, `every` (seconds between collects);
- `SETTINGS`: each setting with its kind and default. The wall checks `wall.toml` against them;
- `secrets()`: the **names** of the secrets it needs (never values). Read them with `self.ctx.secrets.get(name)`;
- `collect()`: returns `{'counts': ..., 'detail': ...}`. `counts` must be safe for a shared screen: numbers and busy
  times, never who or what. `detail` is for the owner only;
- `safe_counts(counts)`: a static whitelist of what may leave the server in `counts`. Write it: if you do not, the
  wall shows no counts for your connector on shared screens;
- `set_status(...)`: connected, ok, a short error kind;
- optional `connect(args, stdin, out)`: for `wall connect <id>`. Read secrets from `stdin`, print status lines only.

Your connector runs in the wall process, as root. Keep it small and read-only, and never log a secret or content.
A connector in `local/connectors/` with the same `type` as a core connector replaces the core one.

## Colors, fonts, a logo

`local/site/` overrides `site/` file by file. Start with the theme:

```sh
mkdir -p local/site
cp local.example/site/theme.css local/site/theme.css
```

Change only the tokens in `:root`: `--paper`, `--ink`, `--stone`, `--faint`, `--rule`, and the fonts `--serif`, `--sans`, `--mono` (see the top of `site/wall.css`). Fonts: put
`.woff2` files in `local/site/fonts/` and declare them with `@font-face` in `theme.css`. The wall loads nothing
from font services, so nothing tells another company who opens your wall.

## Extras, later

The pages of the first private wall had more: a lab page with a galaxy view of agents and machines. These come
later as optional extras. See the CHANGELOG.
