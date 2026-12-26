# System Architecture

## Overview

`poe2-market-ml` is a local-first desktop application structured under `src/poe2_market_ml/` with a separation between **data ingestion/persistence (`data/`)**, **domain logic (`domain/`)**, **OS/platform adapters (`platform/`)**, and **Qt presentation (`ui/`, `main.py`)**.

```text
poe.ninja API ─▶ data/fetcher.py ─▶ data/storage.py (SQLite WAL: cache, snapshots, stash,
  watchlist, shopping_list, alerts, net_worth_history, sales_ledger — schema v4)
                                           │
      ┌────────────────────┬───────────────┼───────────────┬────────────────────┐
      ▼                    ▼               ▼               ▼                    ▼
domain/act_mapper.py  domain/ml_engine.py  domain/planner.py  domain/buy_advisor.py  data/icons.py
(+ drop_rules.json)   (Walk-forward HGB)   (Sell plan/flips)  (BUY DIP / shopping)   (Async .webp)
      └────────────────────┴───────────────┼───────────────┴────────────────────┘
                                           ▼
              main.py + ui/widgets.py + ui/theme.py + ui/tabs.py (PySide6)
                          ┌────────────────┴────────────────┐
                          ▼                                 ▼
            platform/clipboard_watch.py            scripts/collector.py
          (KDE Klipper D-Bus / Qt polling)      (systemd --user hourly timer)
```

Supporting modules: `config.py` (leagues, tunables, tab shortcut keys, logging), `certs.py` (bundled CA bundle for TLS), `worker.py`
(`DataWorker`/`LoadResult`, background fetch + ML training), `domain/exporter.py`
(CSV/JSON export of stash, sell plan and flips).

---

## Module Responsibilities

| Module | Responsibility |
|---|---|
| `config.py` | App version, known leagues (`Conquerors of Wraeclast`, `Standard`), `validate_league()` (allowlist regex), tunables (cache TTL, snapshot retention 90 days, icon caps), `setup_logging()` — rotating file log under `cache/logs/` plus console. |
| `data/storage.py` | SQLite (`WAL` mode, `synchronous=NORMAL`) persistence for `api_cache` (`20 min` TTL), `snapshots` (`10 min` min interval), `stash`, `watchlist`, `shopping_list`, `alerts` (alert history) and `net_worth_history`. Schema versioned with `PRAGMA user_version` (`SCHEMA_VERSION = 4`); `_migrate()` runs after base tables exist and steps v1→v2 (history tables, unique watchlist index), v2→v3 (sales ledger) and on to v4 in order, so an old database keeps everything. `integrity_check()` runs on open; `prune_snapshots()` (90 days, `VACUUM` on its own connection) runs on startup and in the collector. Short-lived, always-closed connections per call (thread-safe); batched cache reads/writes; atomic stash/shopping increments; daily closes reduced inside SQLite (ties broken by row id), and `get_daily_volumes()` returns the matching daily volumes for the ML volume-spike feature. Corrupt cache JSON is treated as missing. |
| `data/fetcher.py` | `PoeNinjaFetcher` queries 12 PoE 2 Currency Exchange categories, normalizes `primaryValue` (Divines) into Exalts & Chaos, and supports `cache_only=True` for instant startup. Cache is read in one query; only stale/missing categories hit the network, fetched in parallel (`4` workers) with retry + exponential backoff on `429`/`5xx`/timeouts (honours `Retry-After`, seconds and HTTP-date forms, capped at 10 s), falling back to stale cache on failure. Every payload is validated by `validate_payload()`; bad categories are skipped and recorded, non-numeric sparkline points are skipped per point, and `MarketData` reports `rates_from_fallback` / `rates_live` / `dropped` / `category_ages`. `_http_client()` reads the proxy from the environment, passes `trust_env=False`, and verifies TLS against the system CA store (httpx's own env parsing rejects bracketed IPv6 `NO_PROXY` entries, and its default cert bundle does not trust system proxy CAs). |
| `data/icons.py` | `IconCache` asynchronously downloads `.webp` item icons via `QNetworkAccessManager` and caches them in `cache/icons/`. Host allowlist (`assets.poe.ninja`, `web.poecdn.com`), 512 KB response cap, failed-URL set, 200 MB disk pruning on startup. |
| `domain/act_mapper.py` & `drop_rules.json` | Maps `Act 1`–`Endgame Maps` and character level (`1–100`) to realistic farm weights and rarity caps (`STAGE_VALUE_CAP`) using externalized JSON rules. `validate_drop_rules()` checks the rules file at load and raises a readable `RuntimeError` instead of an import-time crash. |
| `domain/ml_engine.py` | `PriceForecaster` trains `HistGradientBoostingRegressor` on 3-day return windows plus momentum/reversion/range/downside summaries, log-volume, log-price, a log volume-spike ratio (today's volume / the item's median daily volume) and a fixed category one-hot block, runs walk-forward validation across recent unseen days, selects optimal shrinkage (`0.25–1.0×`), and gates active signals behind `USEFUL_MEAN_GAIN` (`+3%`) and `USEFUL_WORST_FOLD` (`-1%`). An item trading at twice its usual volume or more gets its forecast halved on top of the validated shrink, in the folds and in the final forecast alike. `ModelReport` also carries per-fold MAE, `distinct_days`, the empirical 80% forecast interval from walk-forward residuals (`residual_p10`/`residual_p90`, exposed via `forecast_interval_pct()`), and a `confidence` label (`Limited` for sparkline-only history or < 14 distinct days, `Moderate` otherwise). Market-wide shock detection (`detect_market_shock`): a day is a shock when the median liquid item moved > 30% and > 45% of liquid items moved > 25% (liquid = ≥ 1 Divine/day, ≥ 20 items measured; calibrated at roughly double the league's first-week ordinary days). On a shock day `report.forecasts_active` is False, so ranking and the sell plan fall back to liquidity only, and shock test days are left out of the gate (`shock_folds_skipped` says how many). `PriceForecaster` also carries patch-notes flags (`patch_flagged`, `patch_flag_source`, `patch_flagged_until`, set by the MainWindow from `data/patchnotes.py`); a flagged item's forecast is ignored in ranking and the sell plan until the flag expires. Folds are per-item age, not calendar-aligned — sparkline "day 0" is not a shared calendar date, so calendar alignment would be false precision. |
| `data/patchnotes.py` | Patch-notes watch (0.7.7, source fixed in 0.7.8): checks the Path of Exile 2 Patch Notes forum listing first, the news listing second, finds the newest post titled "patch notes" or "hotfix", and matches the item names in it against the app's known names — whole phrases only, never a partial word, level variants matched by base name. Returns `(live flag, unavailable)`: a `PatchNotesState` (post, flagged item ids, expiry 4 days after first seen) or None, plus True when no listing could be read at all. Hard limit, verified live 2026-12-21: both official pages are JavaScript apps and a plain HTTP fetch returns a ~7 KB shell with no links, so the watch currently flags nothing and the diagnostics row says it is unavailable; an unreadable listing never clears live flags. The old pathofexile.com forum board is readable but dead (locked Dec 13, newest GGG note Dec 7), and the site's internal API is off limits (robots.txt disallows /api/, GGG's docs forbid reverse-engineering undocumented endpoints). A failed check never raises. |
| `domain/planner.py` | `plan_sales` orders sellable stash items (respecting `keep_qty`), `find_flips` evaluates Shard/Rune/Essence/Soul Core conversions with `~Gold` fee estimates (labelled estimates, not deducted from profit), `check_watchlist` enforces `6h` alert cooldowns and records fired alerts, and `compute_net_worth()` returns a total / sellable / kept / per-category breakdown. On a shock day, and for patch-notes-flagged items, `plan_sales` ignores forecasts and orders by liquidity only. |
| `domain/exporter.py` | `export_rows()` writes CSV or JSON (by file suffix); `stash_rows()`, `sell_plan_rows()`, `flip_rows()` shape the domain data. |
| `domain/buy_advisor.py` | Reconstructs 7-day Exalt price curves from sparklines, flags liquid discounts (`STRONG DIP` / `DIP`), and totals `shopping_list` items for 1-click transfer into Goal & Sell Plan. |
| `worker.py` | `DataWorker` (`QThread`) fetches market data, trains the ML model and emits `LoadResult` (`market`, `report`, `from_network`, `cache_only`, `last_fetch`, `errors`); logs exceptions with a traceback. |
| `platform/clipboard_watch.py` | Parses PoE 2 `Ctrl+C` item text (`parse_item_text`), polling `org.kde.klipper` over D-Bus on KDE Wayland and Qt clipboard polling on X11/Windows/macOS. Auto-add to stash only on an exact item-name match. |
| `platform/desktop_integration.py` | Generates freedesktop `.desktop` entries for application menu and `--tray` login autostart (quoted `Exec=` so paths with spaces work). |
| `ui/theme.py` | The design system: palette, type scale, spacing and the QSS stylesheet (the Ryuvaak Gear Plan language — dark brown/black ground #0c0906, gold #c9a45c, Cinzel display over Spectral body, both bundled, square corners, status pills). See the notes in its docstring. |
| `ui/tabs.py` | Shared tab helpers (`card`, `section`, `ghost`, `make_view`, `notify_send`); `make_view()` gives the stretch column a 240px starting width so item names don't get squeezed out by `ResizeToContents` columns at laptop widths, and narrows sparkline (64px) and badge (88px) columns. |
| `ui/widgets.py` & `main.py` | PySide6 dark theme (imported from `ui/theme.py`), `RowModel`/`SortProxy`, `SparklineDelegate`, `BadgeDelegate`, `PriceChart` (`QtCharts`, plain price line with moving-average/Bollinger toggles, hover for price and date, wheel zoom and drag pan, 7/30/all-day range), and `MainWindow` (10 tabs: Advisor, My Stash & Sell Plan, Flip Finder, Watchlist, Buy & Plan, Price Check, Profit, Market Map, Portfolio, Settings; Ctrl+1..Ctrl+9 and Ctrl+0 switch between them) driven by `DataWorker` (`QThread`). Advisor, Price Check and Settings are built eagerly; the other seven tabs are built lazily on first visit, and a load only refreshes tabs that have been built. A data banner under the header shows source / cache age / fallback-rate use / errors with a Retry button. Forced refreshes are throttled to once a minute. |
| `scripts/collector.py` | CLI & `systemd --user` timer (`poe2-market-collector.timer`) for headless hourly snapshots and `notify-send` alerts; prunes old snapshots and validates the league before installing. |

---

## Threading & Responsiveness

- **Startup:** `MainWindow` immediately loads `cache_only=True` on `DataWorker` so the UI populates in `< 1s`, then triggers a background refresh if cached data is older than `20 min`.
- **Network & ML:** All HTTP calls (`httpx`) and `scikit-learn` training run inside `DataWorker` (`QThread`); the UI thread never blocks. Category requests run on a small thread pool inside the worker, and ML features are built with vectorised NumPy sliding windows.
- **Lazy tabs:** Stash, Flips, Watchlist and Buy are built on first visit (`_ensure_tab()` guards re-entrant `currentChanged`); loads refresh only built tabs, and item-name completers are rebuilt only when the item set changes.
- **Known UI-thread work:** `get_item_history()` on row selection and stash/shopping SQLite writes still run on the UI thread (fast indexed queries; moving them to a worker was deferred in 0.3.0). `QTableWidget` tabs (Stash, Watchlist, Shopping) still rebuild rows; `RowModel` tables use `set_rows()` full resets.
- **Shutdown:** `MainWindow.closeEvent` saves `QSettings` and either hides to `QSystemTrayIcon` or waits cleanly for `DataWorker` before exiting.
