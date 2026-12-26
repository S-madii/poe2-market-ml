# PoE 2 Market & Farm Advisor

[![CI](https://github.com/S-madii/poe2-market-ml/actions/workflows/ci.yml/badge.svg)](https://github.com/S-madii/poe2-market-ml/actions/workflows/ci.yml)

A standalone Path of Exile 2 desktop companion (no in-game overlay, does not touch game files). It pulls live poe.ninja Currency Exchange data to help you decide what to farm, what to buy on a dip, what to sell from your stash, and when to sell it.

Screenshots will be added by the owner.

---

## Features

- **Stage-Aware Farm & Sell Advisor:** Pick your current **Act / Stage**, **Character Level**, and **Currency Goal** (e.g. `50× Exalted Orbs`). Ranks realistic drops by value, `0–100` liquidity, and stage accessibility (driven by `drop_rules.json`), and shows how many units you need to reach your goal. Core currency and crafting staples carry a KEEP tag ("sell only the surplus"); items you marked Keep in My Stash show the same tag with the amount. The tag is advice only and never changes a rank or the sell plan.
- **My Stash & Sell Plan:** Track what you own, mark items as **Keep** (protected for your build), and get an ordered sell plan to hit your currency target. Includes your **net worth** (total / sellable / kept, with a per-category breakdown and history) and **CSV/JSON export** of your stash and sell plan.
- **BUY DIP Screener & Shopping List → Sell Plan:** Flags high-liquidity Currency-Exchange items trading below their 7-day median (`STRONG DIP` / `DIP`), totals your shopping list in Exalts & Chaos, and sends the total straight to your **Goal & Sell Plan** in one click.
- **Walk-Forward ML Price Forecaster:** Trains a `HistGradientBoostingRegressor` (`scikit-learn`) on daily returns and validates it walk-forward against a flat baseline with automatic shrinkage. Forecast badges (`SELL NOW` / `HOLD`) only activate when the model beats the baseline on unseen days. The diagnostics panel now reports a confidence label (`Limited` / `Moderate`), per-fold errors, and how many days of your own history the model has. Forecasts trained only on 7-day sparklines are labelled as such. Training runs in the background after prices load, so a slow model can never block the app; if training still hangs on your machine, run with `POE2_ML=off` to disable it (prices still load, forecasts stay info-only). The model predicts from price history only — it cannot foresee a patch, a balance change, or a build going viral. Three things keep it honest about that: market-wide shock detection (on a day the whole liquid market reprices, the header card says "Shock day — forecasts unreliable" and rankings and the sell plan fall back to liquidity only; shock days are also left out of the walk-forward gate), a per-item volume-spike feature (an item trading at twice its usual volume or more gets its forecast halved, and the detail panel says so), and a patch-notes watch (once an hour the app checks the Path of Exile 2 news listing for a new patch-notes post and flags the items named in it — whole item names only — as unreliable until the flag expires; matching is approximate, hotfixes often have no notes, and the shock detection is the safety net for what the watch misses). When the model is active, the detail panel's Forecast line and the Advisor Fcst column tooltip show the honest 80% range from walk-forward residuals; info-only forecasts show no range. Items trading at ≥2× their usual volume are listed under Movers as Hot items, with the multiple, the 24h direction, and whether the forecast was halved.
- **Realised-Profit Ledger (Profit tab):** Log sales you actually made — item, qty, price sold at, cost if known (or "cost unknown", or 0 if farmed for free). Shows total realised profit (known-cost sales only), revenue, profit by category / day / item, with CSV/JSON export. Profit is never guessed for unknown-cost sales. Log a sale straight from the Sell plan: select a step (or double-click it) and press **Sold** — one dialog confirms qty and price, the sale is logged, the units leave the stash, and the step drops out of the plan. **Undo last sale** reverses it. The older **Log sale** button still opens the Profit tab pre-filled for a manual log.
- **Flip Finder (with `~Gold` Fee Estimates):** Scans live prices for profitable `10 → 1` Shard-to-Orb conversions, `3 → 1` Reforging Bench Rune upgrades, and Essence / Soul Core reroll EVs alongside estimated Currency Exchange Gold fees. Gold fees are shown as rough estimates and are **not** deducted from the profit shown; Essence/Soul Core rerolls are labelled as median gambles, not expected value. Flips are ranked by profit after realistic costs (liquidity-weighted, gambles and stale prices demoted) and must clear configurable thresholds in Settings (profit, spread, liquidity, daily volume). New columns: Spread %, Buy, Sell, Per hour (est). Flips can be exported to CSV/JSON. **Currency chains:** the same tab searches live prices for multi-hop currency loops (2–4 hops) and has a tester that prices a loop at rates read in-game. poe.ninja gives mid-prices only, and a loop priced at mids always closes at zero, so the live table never shows a mid-priced loop as profitable; every hop charges the rough Gold fee estimate, and the biggest size a loop supports comes from its thinnest leg's daily volume. The table shows one best loop per start currency, biggest size first, with In/Out as per-unit amounts and a Max column for the biggest size the volumes support.
- **Watchlist & Desktop Alerts:** Set price thresholds (`rises above` / `drops below`) with desktop notifications (`6h` cooldown). Duplicate alerts are merged instead of stacking up, and fired alerts are kept in an **alert history**.
- **League selector:** Pick your league from a list in Settings (or type a new one exactly as poe.ninja spells it). A bad league name is flagged instead of silently fetching the wrong prices. Update it when a new league starts.
- **Data you can check:** If poe.ninja can't be reached, or the live Exalted/Chaos rates are missing, the app says so in a banner at the top, with the cache age, how many categories failed, and a Retry button. Prices are never silently computed from fallback rates, and forecast signals switch off while fallback rates are in use.
- **Price history:** The item detail chart has a 7-day / 30-day / All-history range, plotting poe.ninja's 7-day sparkline together with your own snapshots. With 8+ days of local history it shows a plain daily price line instead (hover a point for the exact date and price), with a 5-day moving average and Bollinger bands as checkboxes under the chart. The chart is static: no zoom or pan.
- **`Ctrl+C` In-Game Price Check:** Hover any Currency-Exchange item in PoE 2 and press `Ctrl+C` to see its Exalt/Chaos value, 7d trend, and 1-click **Add to stash** (uses KDE Klipper over D-Bus on Wayland, plus cross-platform Qt clipboard polling on X11/Windows/macOS). Auto-add to stash now only fires on an **exact** item-name match, so a fuzzy match can't silently add the wrong item. Only text that looks like a PoE item is ever read from the clipboard. You can also paste item text by hand in the same tab ("Check pasted item") — the app never polls the clipboard in the background. The result says how sure the match is (exact, or close match only) and shows the item's own modifiers as written; gear and Waystones/maps have no Currency Exchange price and the tab says so instead of guessing one. A pasted Unique gets its poe2scout cross-check price instead (labelled as a cross-check, not a poe.ninja price); poe.ninja stays the only price used everywhere else.
- **Currency Exchange ratios (Price Check tab):** What one unit of each currency costs in Chaos, Exalts and Divines, from the live exchange data, ranked by 24h volume, with the anchor rates (1 Divine = X Ex = Y Chaos) and the Gold fee note. The same tab has a map/fragment search: fragments and boss keys (Simulacrum, Reliquary Keys) are in the exchange data and can be priced; Waystones and maps are not in the data and the search says so.
- **XP tracker (manual, Price Check tab):** Type your level and XP % as shown in-game and log it. With two or more entries it shows levels gained and levels per hour. The app never reads the game, so it cannot track XP on its own.
- **Hourly Background Collector:** Optional `systemd --user` timer (`scripts/collector.py`, Linux only) that logs hourly snapshots for long-term charts and fires watchlist alerts while the app is closed. Old snapshots are pruned after 90 days. On Windows the hourly GitHub Actions collector does the same job — see "Hourly price collector (GitHub Actions)" below.

### Keyboard shortcuts

F5 or Ctrl+R — refresh · Ctrl+F — search items · Ctrl+1 to Ctrl+9, Ctrl+0 — switch tabs · Ctrl+E — export stash · Ctrl+Q — quit

---

## Quick Start

```bash
git clone https://github.com/S-madii/poe2-market-ml.git
cd poe2-market-ml

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./run.sh
```

Or run the module directly:

```bash
PYTHONPATH=src .venv/bin/python -m poe2_market_ml.main
```

---

## Linux release (no terminal, no venv)

Build it (needs Python 3.12 and the repo venv):

```bash
make release
```

This produces `dist/poe2-market-advisor/` — a self-contained folder you can move anywhere. It contains the `poe2-market-advisor` binary plus its Qt and Python libraries (~350 MB total). No terminal window opens when you run it, and no Python or virtualenv is needed on the machine that runs it.

Install:

```bash
sudo cp -r dist/poe2-market-advisor /opt/
cp dist/poe2-market-advisor.desktop ~/.local/share/applications/
```

Then launch "PoE 2 Market Advisor" from your application menu. If you installed the folder somewhere other than `/opt/poe2-market-advisor`, edit the `Exec=`, `Path=` and `Icon=` lines in the `.desktop` file to match.

Your data lives in your home folder, not next to the binary: the database is `~/.local/share/poe2-market-ml/market_history.db` (prices, stash, watchlist, sales ledger), logs are `~/.cache/poe2-market-ml/logs/`, icons are `~/.cache/poe2-market-ml/icons/`. Installing the folder to `/opt` as root is fine — the app never writes into the install folder, so no `chown` step is needed. If you already used the app from source or from an older release, the app copies your existing `market_history.db` from the repo or release folder to the new location on first run (a copy; the old file is left in place), so your history, stash and ledger carry over.

Prerequisites (already present on a normal Ubuntu desktop): the Qt 6 system libraries, e.g. `sudo apt install libegl1 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-xkb1 libxkbcommon-x11-0`. The app fetches prices from poe.ninja, so it needs internet for fresh prices; cached prices load offline.

## Windows release (no terminal, no venv)

The Windows build is made by GitHub Actions, not on a Linux machine: `.github/workflows/release.yml` runs on `windows-latest`, builds the same PyInstaller spec, smoke-tests the built `.exe`, and uploads the zip as an artifact. It never publishes a GitHub Release by itself — the zip is attached to the release by hand after checking it.

To build a version (for example `v0.5.1`):

```bash
gh workflow run release.yml --ref main -f tag=v0.5.1
```

Then download the `poe2-market-advisor-v0.5.1-windows` artifact from the run and attach it:

```bash
gh release upload v0.5.1 poe2-market-advisor-v0.5.1-windows.zip
```

Future releases build automatically when a `v*` tag is pushed. To install: unzip the file, open the `poe2-market-advisor` folder, and run `poe2-market-advisor.exe` (or pin it to Start). Your data lives in your home folder, not next to the exe: the database is `%USERPROFILE%\.local\share\poe2-market-ml\market_history.db` (prices, stash, watchlist, sales ledger), logs and icons are under `%USERPROFILE%\.cache\poe2-market-ml\`. If you already used the app from source or from an older release, the app copies your existing `market_history.db` from the repo or release folder to the new location on first run (a copy; the old file is left in place), so your history, stash and ledger carry over.

Three things are Linux-only and do nothing on Windows: the hourly background collector (a systemd timer — the GitHub Actions collector covers this instead, and its snapshots are merged by Snapshot sync in Settings), the application-menu / login-autostart entries (freedesktop `.desktop` files), and the desktop notifications via `notify-send` (watchlist alerts still appear in the app). Everything else — prices, Advisor, stash and Sell plan, Profit ledger, Flip Finder, backfill, Ctrl+C price check — works the same.

Run tests:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

On Linux, Qt needs the system EGL/OpenGL libraries (the CI workflow installs `libegl1 libgl1 libxkbcommon0`).

---

## History backfill (from league launch)

The model trains on the 7-day sparkline plus your own daily closes, which need 8 days of local history. If you started the app recently, use **Settings → Backfill history from league launch**: it fetches daily prices back to league launch for the top 50 items by volume from poe.ninja's details endpoint, checks each item against the 7-day sparkline before storing it, and skips items that fail. It runs once, in the background, and never runs on load. After it finishes, the model retrains on the new history.

## Hourly price collector (GitHub Actions)

`.github/workflows/collector.yml` runs `scripts/collector.py` once an hour (cron `17 * * * *`, plus a manual run) on GitHub's runners, so snapshots keep accumulating even when no machine at home is on. It restores `market_history.db` from the orphan branch `data/snapshots` if it exists, collects one snapshot, then force-pushes the DB as a single commit to `data/snapshots` — main's history stays clean. Scheduled workflows only run from `main`.

The app merges that history into your local database automatically at startup, at most once a day, before it loads prices — snapshots and backfill rows only, never your stash, sales ledger, watchlist or settings. It never replaces your database file. Settings shows the last successful sync time, and the **Sync snapshots now** button there merges on demand. The packaged build has no git checkout, so it downloads the branch database over HTTPS instead (same file, same merge rules, validated before merging); dev installs try git first. The script below is the manual way to do the same merge from a source install.

To merge the collected history by hand:

```bash
.venv/bin/python scripts/pull_snapshots.py --force
```

Do not use `git checkout origin/data/snapshots -- market_history.db` for this: that replaces your whole local database file with the runner's copy, which was built from scratch and holds only snapshots — your stash, sales ledger, watchlist and settings would be wiped. The script above merges only the price-history rows and leaves everything else alone. A second run inserts nothing.

---

## Project Layout

```text
poe2-market-ml/
├── docs/ARCHITECTURE.md
├── docs/REVIEW-2026-12-19.md   (full audit that drove the 0.3.0 upgrade)
├── scripts/collector.py
├── src/poe2_market_ml/
│   ├── main.py            (MainWindow; tab builders)
│   ├── worker.py          (background fetch + ML training, QThread)
│   ├── config.py          (leagues, tunables, logging)
│   ├── data/              (storage.py, fetcher.py, icons.py, backfill.py,
│   │                       scout.py, sync.py)
│   ├── domain/            (act_mapper.py, drop_rules.json, ml_engine.py,
│   │                       planner.py, buy_advisor.py, exporter.py, keep.py,
│   │                       ledger.py, indicators.py, marketmap.py,
│   │                       portfolio.py, pricecheck.py, xp_tracker.py)
│   ├── platform/          (clipboard_watch.py, desktop_integration.py)
│   └── ui/                (widgets.py, theme.py, tabs.py)
└── tests/                 (unittest suites per area: core, data layer, ML,
                            price check, platform, packaging fixes, …)
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full system design, module boundaries, SQLite schema, ML validation gate, and threading model, and [CHANGELOG.md](CHANGELOG.md) for what changed in each release.

---

## Disclaimer

- Uses public `poe.ninja` PoE 2 Currency Exchange overview endpoints with a `20 min` local cache to avoid rate-limiting. The app reads the proxy from your environment and verifies TLS against your system CA store.
- Act/level drop weights in `src/poe2_market_ml/domain/drop_rules.json` and `act_mapper.py` are hand-tuned estimates, not datamined drop rates. Farm rankings are labelled as estimates in the app.
- Flip Finder `~Gold` values are rough Currency Exchange Gold fee estimates (`poe.ninja` does not expose GGG's exact Gold fee formula). They are not deducted from the profit shown — verify the real fee in-game.
- ML forecasts are statistical guesses from short price histories, not financial advice. They are only used in rankings when the model beats a flat baseline in walk-forward validation; otherwise they are shown for information only. The model predicts from price history only and cannot foresee a patch, a balance change, or a build going viral — on a market-shock day, and for items named in GGG's patch notes, forecasts are marked unreliable and rankings fall back to liquidity only. The walk-forward gate re-checks the model every day. Note on the patch-notes watch: it checks the official Patch Notes forum, but that forum is a JavaScript page this app cannot read, so the watch currently flags nothing and the diagnostics panel says so; market-shock detection is the working safety net.
