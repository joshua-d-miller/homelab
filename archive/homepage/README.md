# Homepage, retired

This was the front page of the lab until December 2026. [`lab/`](../../lab/) took over. It is kept as it was, for the memories and for anyone who wants to borrow a card. Nothing here is maintained.

| Folder | What it was |
|---|---|
| `config/` | The settings of [Homepage](https://gethomepage.dev): cards, layout, styling, and `custom.js`, which opened some links in a window over the page |
| `homelab-api/` | A small Node service that fed the cards. It asked OPNsense, Omada, Crafty, Tailscale, Syncthing and Open-Meteo, and gave each card a few numbers |

## Before you borrow from it

- **Addresses, names, IDs and logins are made up or left out.** Logins came from a `secrets.env` file that was never in git. Some variable and sensor names were lost in the cleaning and written again, so check them against your own.
- **It does not check certificates** (`rejectUnauthorized: false`). Don't copy that part. Give your services a real certificate, as [`lab/`](../../lab/) does.
- **`/api/unbound/overview/totals` is heavy on OPNsense.** Asking every ten seconds took its processor to 90%, which is why the answer is kept for five minutes.
- **It listens on `127.0.0.1` only** and has no login of its own. Keep it that way.
