# System Architecture

## Overview

`poe2-market-ml` is a local-first desktop application built around a strict separation between **data ingestion/persistence**, **domain logic (drop estimation, ML forecasting, sell planning)**, and **Qt presentation**.

```
poe.ninja API ─▶ fetcher.py ─▶ storage.py (SQLite: cache, snapshots, stash, watchlist)
                                    │
         ┌──────────────────────────┼──────────────────────────┐
         ▼                          ▼                          ▼
   act_mapper.py              ml_engine.py                planner.py
 (Stage filtering)     (Walk-forward HGB + ranking)   (Sell plan, flips, alerts)
         └──────────────────────────┼──────────────────────────┘
                                    ▼
                        app.py + ui_widgets.py (PySide6)
                     ┌──────────────┴──────────────┐
                     ▼                             ▼
           clipboard_watch.py                collector.py
         (KDE Klipper / Qt Ctrl+C)      (systemd --user hourly)
```

---

## Module Responsibilities

| Module | Responsibility |
|---|---|
| `storage.py` | SQLite (`WAL` mode) persistence for `api_cache` (`20 min` TTL), `snapshots` (`10 min` min interval), `stash`, and `watchlist`. |
| `fetcher.py` | `PoeNinjaFetcher` queries 12 PoE 2 Currency Exchange categories, normalizes `primaryValue` (Divines) into Exalts & Chaos, and supports `cache_only=True` for instant startup. |
| `act_mapper.py` | Maps `Act 1`–`Endgame Maps` and character level (`1–100`) to realistic farm weights and rarity caps (`STAGE_VALUE_CAP`). |
| `ml_engine.py` | `PriceForecaster` trains `HistGradientBoostingRegressor` on 3-day return windows, runs walk-forward validation across recent unseen days, selects optimal shrinkage (`0.25–1.0×`), and gates signals behind `USEFUL_MEAN_GAIN` (`+3%`) and `USEFUL_WORST_FOLD` (`-1%`). |
| `planner.py` | `plan_sales` orders sellable stash items (respecting `keep_qty`), `find_flips` evaluates Shard/Rune/Essence/Soul Core conversions, and `check_watchlist` enforces `6h` alert cooldowns. |
| `clipboard_watch.py` | Parses PoE 2 `Ctrl+C` item text (`parse_item_text`) and polls `org.kde.klipper` over D-Bus on Wayland so in-game copying works without window focus. |
| `icons.py` | `IconCache` asynchronously downloads `.webp` item icons via `QNetworkAccessManager` and caches them in `cache/icons/`. |
| `collector.py` | CLI & `systemd --user` timer (`poe2-market-collector.timer`) for headless hourly snapshots and `notify-send` alerts. |
| `desktop_integration.py` | Generates freedesktop `.desktop` entries for application menu and `--tray` login autostart. |
| `ui_widgets.py` & `app.py` | PySide6 dark theme, `RowModel`/`SortProxy`, `SparklineDelegate`, `BadgeDelegate`, `PriceChart` (`QtCharts`), and `MainWindow` with `DataWorker` (`QThread`). |

---

## Threading & Responsiveness

- **Startup:** `MainWindow` immediately loads `cache_only=True` on `DataWorker` so the UI populates in `< 1s`, then triggers a background refresh if cached data is older than `20 min`.
- **Network & ML:** All HTTP calls (`httpx`) and `scikit-learn` training run inside `DataWorker` (`QThread`); the UI thread never blocks.
- **Shutdown:** `MainWindow.closeEvent` saves `QSettings` and either hides to `QSystemTrayIcon` or waits cleanly for `DataWorker` before exiting.
