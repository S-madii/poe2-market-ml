# PoE 2 Market & Farm Advisor

[![CI](https://github.com/S-madii/poe2-market-ml/actions/workflows/ci.yml/badge.svg)](https://github.com/S-madii/poe2-market-ml/actions/workflows/ci.yml)

A standalone **Path of Exile 2** desktop companion (no in-game overlay, does not touch game files) that pulls live **poe.ninja** Currency Exchange data to help you decide **what to farm, what to buy on a dip, what to sell from your stash, and when to sell it**.

![Advisor tab with live prices, 19 December 2026](docs/screenshots/advisor.png)

---

## Features

- **Stage-Aware Farm & Sell Advisor:** Pick your current **Act / Stage**, **Character Level**, and **Currency Goal** (e.g. `50× Exalted Orbs`). Ranks realistic drops by value, `0–100` liquidity, and stage accessibility (driven by `drop_rules.json`), and shows how many units you need to reach your goal.
- **My Stash & Sell Plan:** Track what you own, mark items as **Keep** (protected for your build), and get an ordered sell plan to hit your currency target. Includes your **net worth** (total / sellable / kept, with a per-category breakdown and history) and **CSV/JSON export** of your stash and sell plan.
- **BUY DIP Screener & Shopping List → Sell Plan:** Flags high-liquidity Currency-Exchange items trading below their 7-day median (`STRONG DIP` / `DIP`), totals your shopping list in Exalts & Chaos, and sends the total straight to your **Goal & Sell Plan** in one click.
- **Walk-Forward ML Price Forecaster:** Trains a `HistGradientBoostingRegressor` (`scikit-learn`) on daily returns and validates it walk-forward against a flat baseline with automatic shrinkage. Forecast badges (`SELL NOW` / `HOLD`) only activate when the model beats the baseline on unseen days. The diagnostics panel now reports a **confidence** label (`Limited` / `Moderate`), per-fold errors, and how many days of your own history the model has — forecasts trained only on 7-day sparklines are labelled as such. Training runs in the background after prices load, so a slow model can never block the app; if training still hangs on your machine, run with `POE2_ML=off` to disable it (prices still load, forecasts stay info-only).
- **Realised-Profit Ledger (Profit tab):** Log sales you actually made — item, qty, price sold at, cost if known (or "cost unknown", or 0 if farmed for free). Shows total realised profit (known-cost sales only), revenue, profit by category / day / item, with CSV/JSON export. Profit is never guessed for unknown-cost sales. Log a sale straight from the Sell plan in one click (pre-filled, still confirmed by you).
- **Flip Finder (with `~Gold` Fee Estimates):** Scans live prices for profitable `10 → 1` Shard-to-Orb conversions, `3 → 1` Reforging Bench Rune upgrades, and Essence / Soul Core reroll EVs alongside estimated Currency Exchange Gold fees. Gold fees are shown as rough estimates and are **not** deducted from the profit shown; Essence/Soul Core rerolls are labelled as median gambles, not expected value. Flips are ranked by profit after realistic costs (liquidity-weighted, gambles and stale prices demoted) and must clear configurable thresholds in Settings (profit, spread, liquidity, daily volume). New columns: Spread %, Buy, Sell, Per hour (est). Flips can be exported to CSV/JSON.
- **Watchlist & Desktop Alerts:** Set price thresholds (`rises above` / `drops below`) with desktop notifications (`6h` cooldown). Duplicate alerts are merged instead of stacking up, and fired alerts are kept in an **alert history**.
- **League selector:** Pick your league from a list in Settings (or type a new one exactly as poe.ninja spells it). A bad league name is flagged instead of silently fetching the wrong prices. Update it when a new league starts.
- **Data you can trust (or see that you can't):** If poe.ninja can't be reached, or the live Exalted/Chaos rates are missing, the app says so in a banner at the top — with the cache age, how many categories failed, and a Retry button. Prices are never silently computed from fallback rates, and forecast signals switch off while fallback rates are in use.
- **Price history:** The item detail chart has a 7-day / 30-day / All-history range, plotting poe.ninja's 7-day sparkline together with your own snapshots.
- **`Ctrl+C` In-Game Price Check:** Hover any Currency-Exchange item in PoE 2 and press `Ctrl+C` to see its Exalt/Chaos value, 7d trend, and 1-click **Add to stash** (uses KDE Klipper over D-Bus on Wayland, plus cross-platform Qt clipboard polling on X11/Windows/macOS). Auto-add to stash now only fires on an **exact** item-name match, so a fuzzy match can't silently add the wrong item. Only text that looks like a PoE item is ever read from the clipboard.
- **Hourly Background Collector:** Optional `systemd --user` timer (`scripts/collector.py`) that logs hourly snapshots for long-term charts and fires watchlist alerts while the app is closed. Old snapshots are pruned after 90 days.

### Keyboard shortcuts

F5 or Ctrl+R — refresh · Ctrl+F — search items · Ctrl+1 to Ctrl+8 — switch tabs · Ctrl+E — export stash · Ctrl+Q — quit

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

Run tests:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

On Linux, Qt needs the system EGL/OpenGL libraries (the CI workflow installs `libegl1 libgl1 libxkbcommon0`).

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
│   ├── data/              (storage.py, fetcher.py, icons.py)
│   ├── domain/            (act_mapper.py, drop_rules.json, ml_engine.py,
│   │                       planner.py, buy_advisor.py, exporter.py)
│   ├── platform/          (clipboard_watch.py, desktop_integration.py)
│   └── ui/                (widgets.py, theme.py, tabs.py)
└── tests/                 (test_core.py, test_data_layer.py, test_upgrade.py)
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full system design, module boundaries, SQLite schema, ML validation gate, and threading model, and [CHANGELOG.md](CHANGELOG.md) for what changed in each release.

---

## Disclaimer

- Uses public `poe.ninja` PoE 2 Currency Exchange overview endpoints with a `20 min` local cache to avoid rate-limiting. The app reads the proxy from your environment and verifies TLS against your system CA store.
- Act/level drop weights in `src/poe2_market_ml/domain/drop_rules.json` and `act_mapper.py` are hand-tuned estimates, not datamined drop rates. Farm rankings are labelled as estimates in the app.
- Flip Finder `~Gold` values are rough Currency Exchange Gold fee estimates (`poe.ninja` does not expose GGG's exact Gold fee formula). They are not deducted from the profit shown — verify the real fee in-game.
- ML forecasts are statistical guesses from short price histories, not financial advice. They are only used in rankings when the model beats a flat baseline in walk-forward validation; otherwise they are shown for information only.
