# PoE 2 Market & Farm Advisor

A standalone **Path of Exile 2** desktop companion (no in-game overlay, does not touch game files) that pulls live **poe.ninja** Currency Exchange data to help you decide **what to farm, what to sell from your stash, and when to sell it**.

---

## Features

- **Stage-Aware Farm & Sell Advisor:** Pick your current **Act / Stage**, **Character Level**, and **Currency Goal** (e.g. `50× Exalted Orbs`). Ranks realistic drops by value, `0–100` liquidity, and stage accessibility, and shows how many units you need to reach your goal.
- **My Stash & Sell Plan:** Track what you own, mark items as **Keep** (protected for your build), and get an ordered sell plan to hit your currency target.
- **Walk-Forward ML Price Forecaster:** Trains a `HistGradientBoostingRegressor` (`scikit-learn`) on daily returns and validates it walk-forward against a flat baseline. Forecast badges (`SELL NOW` / `HOLD`) only activate when the model beats the baseline on unseen days.
- **Flip Finder:** Scans live prices for profitable `10 → 1` Shard-to-Orb conversions, `3 → 1` Reforging Bench Rune upgrades, and Essence / Soul Core reroll EVs.
- **Watchlist & Desktop Alerts:** Set price thresholds (`rises above` / `drops below`) with desktop notifications (`6h` cooldown).
- **`Ctrl+C` In-Game Price Check:** Hover any Currency-Exchange item in PoE 2 and press `Ctrl+C` to see its Exalt/Chaos value, 7d trend, and 1-click **Add to stash** (uses KDE Klipper over D-Bus on Wayland, Qt clipboard elsewhere).
- **Hourly Background Collector:** Optional `systemd --user` timer (`collector.py`) that logs hourly snapshots for long-term charts and fires watchlist alerts while the app is closed.

---

## Quick Start

```bash
git clone https://github.com/<your-username>/poe2-market-ml.git
cd poe2-market-ml

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

Or use the included launcher:

```bash
./run.sh
```

---

## Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full system design, module boundaries, SQLite schema, ML validation gate, and threading model.

---

## Disclaimer

- Uses public `poe.ninja` PoE 2 Currency Exchange overview endpoints with a `20 min` local cache to avoid rate-limiting.
- Act/level drop weights in `act_mapper.py` are hand-tuned estimates, not datamined drop rates.
- Flip Finder calculations do not include in-game Currency Exchange Gold fees.
