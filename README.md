# PoE 2 Market & Farm Advisor

[![CI](https://github.com/S-madii/poe2-market-ml/actions/workflows/ci.yml/badge.svg)](https://github.com/S-madii/poe2-market-ml/actions/workflows/ci.yml)

A standalone **Path of Exile 2** desktop companion (no in-game overlay, does not touch game files) that pulls live **poe.ninja** Currency Exchange data to help you decide **what to farm, what to buy on a dip, what to sell from your stash, and when to sell it**.

---

## Features

- **Stage-Aware Farm & Sell Advisor:** Pick your current **Act / Stage**, **Character Level**, and **Currency Goal** (e.g. `50× Exalted Orbs`). Ranks realistic drops by value, `0–100` liquidity, and stage accessibility (driven by `drop_rules.json`), and shows how many units you need to reach your goal.
- **My Stash & Sell Plan:** Track what you own, mark items as **Keep** (protected for your build), and get an ordered sell plan to hit your currency target.
- **BUY DIP Screener & Shopping List → Sell Plan:** Flags high-liquidity Currency-Exchange items trading below their 7-day median (`STRONG DIP` / `DIP`), totals your shopping list in Exalts & Chaos, and sends the total straight to your **Goal & Sell Plan** in one click.
- **Walk-Forward ML Price Forecaster:** Trains a `HistGradientBoostingRegressor` (`scikit-learn`) on daily returns and validates it walk-forward against a flat baseline with automatic shrinkage. Forecast badges (`SELL NOW` / `HOLD`) only activate when the model beats the baseline on unseen days.
- **Flip Finder (with `~Gold` Fee Estimates):** Scans live prices for profitable `10 → 1` Shard-to-Orb conversions, `3 → 1` Reforging Bench Rune upgrades, and Essence / Soul Core reroll EVs alongside estimated Currency Exchange Gold fees.
- **Watchlist & Desktop Alerts:** Set price thresholds (`rises above` / `drops below`) with desktop notifications (`6h` cooldown).
- **`Ctrl+C` In-Game Price Check:** Hover any Currency-Exchange item in PoE 2 and press `Ctrl+C` to see its Exalt/Chaos value, 7d trend, and 1-click **Add to stash** (uses KDE Klipper over D-Bus on Wayland, plus cross-platform Qt clipboard polling on X11/Windows/macOS). **New** : Now items can be automatically added to your stash.
- **Hourly Background Collector:** Optional `systemd --user` timer (`scripts/collector.py`) that logs hourly snapshots for long-term charts and fires watchlist alerts while the app is closed.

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

---

## Project Layout

```text
poe2-market-ml/
├── docs/ARCHITECTURE.md
├── scripts/collector.py
├── src/poe2_market_ml/
│   ├── main.py
│   ├── data/          (storage.py, fetcher.py, icons.py)
│   ├── domain/        (act_mapper.py, drop_rules.json, ml_engine.py, planner.py, buy_advisor.py)
│   ├── platform/      (clipboard_watch.py, desktop_integration.py)
│   └── ui/            (widgets.py)
└── tests/test_core.py
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full system design, module boundaries, SQLite schema, ML validation gate, and threading model.

---

## Disclaimer

- Uses public `poe.ninja` PoE 2 Currency Exchange overview endpoints with a `20 min` local cache to avoid rate-limiting.
- Act/level drop weights in `src/poe2_market_ml/domain/drop_rules.json` and `act_mapper.py` are hand-tuned estimates, not datamined drop rates.
- Flip Finder `~Gold` values are rough Currency Exchange Gold fee estimates (`poe.ninja` does not expose GGG's exact Gold fee formula).
