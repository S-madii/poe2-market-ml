# Changelog

## 0.3.0 — 2026-12-19

Full review + upgrade, driven by `docs/REVIEW-2026-12-19.md`. Local branch
`upgrade/validity-reliability-scalability-ux`; 35 tests, all passing.

### Validity
- poe.ninja payloads are validated per category (`validate_payload`); a
  malformed category is skipped and counted instead of crashing the load,
  and partial data is still served. Non-numeric sparkline points are
  skipped per point (they used to count as dropped lines).
- `MarketData` now reports `rates_from_fallback` / `rates_live`: when the
  live Exalted/Chaos anchor lines are missing, the app shows a banner
  saying so and switches forecast signals off instead of silently pricing
  everything from hard-coded fallback rates.
- League handling: known-league list + `validate_league()` in `config.py`;
  Settings uses a combo box (custom names allowed, validated). A bad
  league name is flagged, not silently fetched.
- `drop_rules.json` is schema-validated at load with a readable error
  instead of an import-time crash; farm rankings are labelled "estimate".
- Gold fees are labelled "rough estimate, NOT deducted from profit";
  Essence/Soul-Core rerolls are labelled "median gamble, not expected value".
- httpx client fix: bracketed IPv6 entries in `NO_PROXY` (`[::1]`) broke
  httpx's env parsing, and certifi did not trust system proxy CAs. The
  fetcher now reads the proxy itself, passes `trust_env=False`, and
  verifies against the system CA store. Verified live against poe.ninja.

### Reliability
- SQLite schema versioning (`PRAGMA user_version = 2`) + migration runner
  (alerts + net-worth history tables, unique watchlist index with duplicate
  clean-up), `integrity_check()` on open, and snapshot pruning (90 days,
  with `VACUUM`).
- Logging: rotating file log under `cache/logs/` + "Copy diagnostics" in
  Settings; fetcher errors, fallback-rate use, corrupt cache rows and
  dropped lines are logged. `get_cached()` now handles corrupt JSON like
  `get_cached_many()` already did.
- `get_daily_closes()` tie-breaks same-second snapshots by row id.
- Forced refreshes are throttled to at most once a minute; `Retry-After`
  now parses the HTTP-date form as well as seconds.
- Data banner: source (live/cached/fallback), cache age, error count and a
  Retry button — errors no longer hide in the status bar. The status bar
  shows the first line of an error only; the full traceback goes to the log.

### Functionality
- Net worth: total / sellable / kept stash value, per-category breakdown,
  and a recorded history (at most one point an hour).
- Export stash / sell plan / flips to CSV or JSON.
- Alert history: fired alerts are persisted and listed in the Watchlist tab.
- Price-history chart range: 7 days / 30 days / All history.
- Filters on the Stash, Watchlist and Shopping List tables.
- Watchlist duplicate guard: adding the same item + direction updates the
  threshold instead of creating a duplicate.
- Icon cache: host allowlist, 512 KB size cap, failed-URL set, 200 MB disk
  pruning on startup.

### Scalability
- `DataWorker`/`LoadResult` moved to `worker.py`; theme moved to
  `ui/theme.py`; tab helpers moved to `ui/tabs.py`.
- Non-Advisor/Settings/Price-Check tabs are built lazily on first visit;
  a load only refreshes tabs that have been built. Completers are rebuilt
  only when the item set changes. `refresh_watchlist()` is no longer
  called twice per load.
- Dependencies: `pandas` dropped (never imported), `numpy` declared
  explicitly. `run.sh` falls back to `python3` with a clear error when
  the venv is missing.

### UI/UX (taste-skill principles, adapted to Qt)
- New design system in `ui/theme.py`: warm charcoal ground, one muted-gold
  accent, serif title only, 14px base text, muted text at ≥ 4.5:1 contrast,
  generous consistent spacing, no emoji icons, no glow.
- Plain-language error/empty states, a real screenshot in the README
  (rendered offscreen from live poe.ninja data, 19 Dec 2026).
- Keyboard shortcuts: Ctrl+1..7 tabs, Ctrl+R refresh, Ctrl+E export,
  Ctrl+Q quit (plus existing F5 / Ctrl+F). Accessible names on icon-only
  remove buttons; badge text no smaller than 9pt.
- Fixed: Advisor item names rendered blank at laptop widths (the name
  column was squeezed to ~55px); fixed a `QFont` warning from a
  pixel-size font.
- Auto-add from Ctrl+C now requires an exact item-name match.

### Deliberately not done
- Full per-tab controller split of `main.py` (tab builders still live
  there and share window state); `QTableWidget` tabs still rebuild rows.
- Calendar-aligned ML folds (per-item sparkline "day 0" is not a shared
  calendar date, so aligning them would be false precision).
- `get_item_history()` on row selection still runs on the UI thread
  (fast indexed query; moving it to the worker was deferred).
- Multi-goal / saved named goals; app/collector shared fetch lock;
  CI lint/type-check/coverage gates; offscreen Qt widget tests.
- `goal_in_exalts()` still falls back to hard-coded defaults for a
  partial rates dict (the app always passes the full dict from
  `compute_rates()`).

## 0.2.0 — 2026-12-19

- Parallel poe.ninja fetch with retries, leaner SQLite layer, vectorised
  ML features; UI polish, empty states, Suggest Keep / Reset Keep.
