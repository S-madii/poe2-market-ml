# System Architecture

## Overview

`poe2-market-ml` is a local-first desktop application structured under `src/poe2_market_ml/` with a strict separation between **data ingestion/persistence (`data/`)**, **domain logic (`domain/`)**, **OS/platform adapters (`platform/`)**, and **Qt presentation (`ui/`, `main.py`)**.

```text
poe.ninja API ─▶ data/fetcher.py ─▶ data/storage.py (SQLite WAL: cache, snapshots, stash, watchlist, shopping_list)
                                           │
      ┌────────────────────┬───────────────┼───────────────┬────────────────────┐
      ▼                    ▼               ▼               ▼                    ▼
domain/act_mapper.py  domain/ml_engine.py  domain/planner.py  domain/buy_advisor.py  data/icons.py
(+ drop_rules.json)   (Walk-forward HGB)   (Sell plan/flips)  (BUY DIP / shopping)   (Async .webp)
      └────────────────────┴───────────────┼───────────────┴────────────────────┘
                                           ▼
                            main.py + ui/widgets.py (PySide6)
                          ┌────────────────┴────────────────┐
                          ▼                                 ▼
            platform/clipboard_watch.py            scripts/collector.py
          (KDE Klipper D-Bus / Qt polling)      (systemd --user hourly timer)
```

---

## Module Responsibilities

| Module | Responsibility |
|---|---|
| `data/storage.py` | SQLite (`WAL` mode, `synchronous=NORMAL`) persistence for `api_cache` (`20 min` TTL), `snapshots` (`10 min` min interval), `stash`, `watchlist`, and `shopping_list`. Short-lived, always-closed connections per call (thread-safe); batched cache reads/writes; atomic stash/shopping increments; daily closes reduced inside SQLite. |
| `data/fetcher.py` | `PoeNinjaFetcher` queries 12 PoE 2 Currency Exchange categories, normalizes `primaryValue` (Divines) into Exalts & Chaos, and supports `cache_only=True` for instant startup. Cache is read in one query; only stale/missing categories hit the network, fetched in parallel (`4` workers) with retry + exponential backoff on `429`/`5xx`/timeouts (honours `Retry-After`), falling back to stale cache on failure. |
| `data/icons.py` | `IconCache` asynchronously downloads `.webp` item icons via `QNetworkAccessManager` and caches them in `cache/icons/`. |
| `domain/act_mapper.py` & `drop_rules.json` | Maps `Act 1`–`Endgame Maps` and character level (`1–100`) to realistic farm weights and rarity caps (`STAGE_VALUE_CAP`) using externalized JSON rules. |
| `domain/ml_engine.py` | `PriceForecaster` trains `HistGradientBoostingRegressor` on 3-day return windows, runs walk-forward validation across recent unseen days, selects optimal shrinkage (`0.25–1.0×`), and gates active signals behind `USEFUL_MEAN_GAIN` (`+3%`) and `USEFUL_WORST_FOLD` (`-1%`). |
| `domain/planner.py` | `plan_sales` orders sellable stash items (respecting `keep_qty`), `find_flips` evaluates Shard/Rune/Essence/Soul Core conversions with `~Gold` fee estimates, and `check_watchlist` enforces `6h` alert cooldowns. |
| `domain/buy_advisor.py` | Reconstructs 7-day Exalt price curves from sparklines, flags liquid discounts (`STRONG DIP` / `DIP`), and totals `shopping_list` items for 1-click transfer into Goal & Sell Plan. |
| `platform/clipboard_watch.py` | Parses PoE 2 `Ctrl+C` item text (`parse_item_text`), polling `org.kde.klipper` over D-Bus on KDE Wayland and Qt clipboard polling on X11/Windows/macOS. |
| `platform/desktop_integration.py` | Generates freedesktop `.desktop` entries for application menu and `--tray` login autostart. |
| `ui/widgets.py` & `main.py` | PySide6 dark theme, `RowModel`/`SortProxy`, `SparklineDelegate`, `BadgeDelegate`, `PriceChart` (`QtCharts`), and `MainWindow` (7 tabs) driven by `DataWorker` (`QThread`). |
| `scripts/collector.py` | CLI & `systemd --user` timer (`poe2-market-collector.timer`) for headless hourly snapshots and `notify-send` alerts. |

---

## Threading & Responsiveness

- **Startup:** `MainWindow` immediately loads `cache_only=True` on `DataWorker` so the UI populates in `< 1s`, then triggers a background refresh if cached data is older than `20 min`.
- **Network & ML:** All HTTP calls (`httpx`) and `scikit-learn` training run inside `DataWorker` (`QThread`); the UI thread never blocks. Category requests run on a small thread pool inside the worker, and ML features are built with vectorised NumPy sliding windows.
- **Shutdown:** `MainWindow.closeEvent` saves `QSettings` and either hides to `QSystemTrayIcon` or waits cleanly for `DataWorker` before exiting.
