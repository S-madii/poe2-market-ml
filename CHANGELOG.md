# Changelog

## 0.9.3 — 2026-12-28 (branch `fix/0.9.3-drop-spike-halving`)

- Volume-spike forecast halving dropped, spike ratio kept as a model feature. Measured on real history — the user's database, Dec 11–28, 620 items, 614 with ≥8 days, closes and volumes perfectly aligned: the spike log-ratio feature helps (walk-forward gate FAIL +1.02% without volumes → PASS +3.38% as shipped, direction accuracy 0.594 → 0.682), but the ×0.5 halving on top of the validated shrink hurt every fold, and removing just the halving lifts mean gain to +7.50%. So the halving is gone from the walk-forward folds and the final forecast alike — the gate still measures what ships — and the ratio stays a log feature the model learns from. The Hot list and the detail panel no longer say a forecast was halved for a spike; they only say the volume is spiking. Evidence is moderate, not strong (3 test days, one fold dominates the mean), but the halving hurt on all three folds.

## 0.9.2 — 2026-12-26 (branch `fix/0.9.2-advisor-split-sort-chains`)

- Advisor table is resizable now. The Movers and Hot cards below it took the rest of the tab, so the table sat at its 220px minimum and showed about 3 rows at 1280x760. The table and the two cards are now in a vertical splitter the user can drag, and the split is saved like the horizontal one. The table never shows fewer than six rows (a floor measured from its own row and header heights), and the split has room to move in both directions — the default shows six rows with the load-error banner up and eight with live prices. The lower pane scrolls internally so Movers and Hot stay reachable when it is squeezed.
- Header click sorts again. The 0.9.1 grip header never sorted: a header installed with setHorizontalHeader defaults to sectionsClickable off, and QTableView only turns clicking on for the header it creates itself. The grip header turns clicking on in its own constructor, so every table that installs one sorts. Dragging a divider still resizes (clamped at the header's own width) and double-clicking one still auto-fits.
- Live chain table removed, tester kept. A loop priced at poe.ninja mid-prices always closes at exactly zero, so the live table could never show a working loop — every row read Loses, and the sizes and fees at the extremes (millions of Chaos, hundreds of millions of gold) read as broken. The table, its verdict line and the search behind it are gone; the loop tester stays and still prices any loop at rates read in the exchange window, with the same gold-fee estimator and stock-depth limits.

## 0.9.1 — 2026-12-26 (branch `fix/0.9.1-table-resize-chains`)

- Advisor headers no longer clip. The fit is header-aware on the Advisor too, and the crush the 0.9.0 round hit is solved the other way: the Item column gets a floor measured from its own widest name (never below 120px, never above 480px) and the table scrolls horizontally when the fitted columns plus the floor do not fit the viewport, instead of crushing Item to 25px. "Vol (Div)" is shortened to "Vol" (tooltip carries the unit) and "7d %" to "7d%". A width saved from an earlier narrow layout no longer freezes a clipped header — the fit widens any column that clips its own header or content on the next refresh.
- Resizing columns is easy now. Every table header shows a visible divider between sections, the divider highlights on hover, the cursor turns into a split arrow within 8px of a divider, and double-clicking a divider auto-fits that column. A dragged column can never go narrower than its own header. Tables also scroll horizontally per pixel — the default per-item mode only ever scrolled by whole columns, so an overflowing table could not be scrolled at all.
- Shopping list headers fit ("Total", "vs 7d", "Verdict" — full meaning in tooltips) and the remove button reads clearly: it used "✕" (U+2715), which is in neither bundled font, so it rendered as a solid red block; it now uses "×" (U+00D7), which is in both Cinzel and Spectral. That alone was not enough — the theme gives every QPushButton 16px of horizontal padding, which leaves a 32px-wide button zero room for its glyph — so the icon-only remove buttons also drop the padding and min-height. The same fix covers the stash and watchlist remove buttons, which had the same glyph.
- Chain table shows one best loop per start currency, biggest size first, instead of five identical 2-hop Chaos loops. At mid-prices every loop's gross margin is ~0% by construction, so the old ranking tied all the way down and the tie-break filled the table with Chaos loops. In and Out are now labelled "In (1 unit)" / "Out (1 unit)" so "1 Chaos Orb in" reads as a unit price, not a trade size, and a Max column shows the biggest size the volumes support. The intro text and verdict line say plainly that mid-price loops always close at zero and only beating the mid on a leg can pay. The tester is unchanged, and the honest-math rules are unchanged: mids never show a profit, gold fees are estimates shown not deducted, stock depth limits size.

## 0.9.0 — 2026-12-26 (branch `feature/0.9.0-worth-doing`)

- Currency chains in the Flip Finder. A new card searches live prices for multi-hop currency loops (2–4 hops) and a tester prices a loop at rates read in-game. poe.ninja's overview gives mid-prices only — no bid/ask anywhere in the overview or the exchange details endpoint, which return daily mid rates — and a loop priced at mids always closes at exactly zero, so the live table never shows a mid-priced loop as profitable: the user's Chaos → Exalted → Regal → Chaos loop reads "Loses money" at live mids (1.00 Chaos back, plus ~6,420 gold in fees). The tester takes get-per-give rates (16 Ex per 1 Chaos, 1.9 Regal per 1 Ex, 0.056 Chaos per 1 Regal) and at those rates the same loop pays (+69%, 1.69 Chaos back). Every hop charges the same rough gold-fee estimate as the recipes, labelled as such and never deducted from the Ex profit; the biggest size a loop supports comes from the thinnest leg's daily volume, and the limiting leg is named. Loops that pay on paper but cost more than 5,000 gold per Ex of profit are marked not profitable.
- Forecast 80% range in the UI. The interval PR #30 computed from walk-forward residuals is now shown: the detail panel's Forecast line carries "80% range −6% to +18%" and the Advisor Fcst column tooltip shows the same, only when the model is active. Info-only forecasts get no range.
- Hot items list under Movers. Items trading at ≥2× their usual volume (the spike ratio the model already computes) are listed with the multiple, the 24h direction, and whether the forecast was halved for the spike. Only real volume data — nothing is listed when nothing is spiking.
- Volume-spike feature measured on real history — no verdict possible yet. The walk-forward was run with the spike feature on and off on every database this machine can reach: the local database has 4 distinct days (Dec 19, 20, 21, 26), the snapshots-branch database 7 days, and no item in either has the ≥8 days of closes the feature needs to engage, so both runs came out bit-identical (fold gains −0.07/−0.6%, direction 54.9%) and the spike ratio was 1.0 for every item. The feature is kept: it is correctly gated and does nothing when history is too short, and removing it on the basis of a measurement that could not engage it would be guessing. The real measurement needs a database with ≥8 days of closes and aligned daily volumes (the live machine's, with 16 days) — until then the feature stays as shipped in 0.7.7.
- poe2scout cross-check now covers uniques as well as currency. The uniques endpoint takes one category per call — weapon, armour, accessory, jewel, flask, map, sanctum (Category=uniques returns zero rows) — and prices are fetched with referenceCurrency=chaos, because the default Exalted unit clamps every price below 1 Ex to exactly 1 (57 of 96 accessory uniques). The worker converts to Ex with the Chaos Orb price from the currency page. The detail panel shows the scout line for a unique the same way it does for currency, and a pasted Unique in Price Check gets its scout price labelled as a cross-check, not a poe.ninja price. Note the app tracks no unique items in its exchange data (verified: 0 of 515 scout unique names match any of the 619 exchange items), so the detail-panel line has nothing to match today — Price Check is where the uniques prices are actually visible. poe.ninja stays the only price used everywhere; a failed scout fetch still shows "unavailable".
- Loop tester lists every currency in the exchange data — no top-N cutoff, no liquidity line, no special-cased names — so any loop is testable, and a missing default is logged instead of silently falling back. The live search is generic the same way: it enumerates every 2–4 hop cycle over the liquid currencies and the verdict line under the table reports the best loop the search found; the user's Chaos → Exalted → Regal → Chaos loop is only a test case, never a built-in.
- Table columns now fit their headers as well as their content. The fit uses the header's own sectionSizeHint, so "Verdict" and "~Gold" in the chain table and the Price Check headers no longer clip, and empty tables no longer sit at the 100px default section size and crush the stretch column to 25px at 1000x600. A width the user chose is never shrunk by the fit, but the fit widens one that clips its own content or header — a layout-driven resize during tab build used to be saved as if the user had dragged it, freezing narrow widths no refresh could correct. The Exchange ratios table now stretches its Currency column and uses the terse "Chaos / Ex / Div / Vol (Div)" headers (full meaning in the tooltips), matching the Advisor. The Advisor kept content-only fitting in 0.9.0: its 11 non-stretch columns total ~840px of header width against an 860px viewport at 1280x800, so the header-aware fit crushed its Item column to 25px there. 0.9.1 makes the Advisor header-aware too, with a stretch-column floor and horizontal scrolling instead of the crush.

## 0.8.1 — 2026-12-26 (branch `fix/0.8.1-header-graph`)

- Header Stage combo no longer clips stage names. The combo was capped at 150px while the longest stage name needs 209px, so names showed as "Interludes (Lv 5…" even on a wide window. The combo now shows short names ("Act 1 (1–16)" … "Endgame (75+)") at a width measured from its own font metrics, and the full stage name stays the item data, so drop rules, settings and the advisor text are unchanged. Level, Goal, currency and Refresh were checked at their extremes and fit as they are.
- Price chart zoom removed. Mouse-wheel zoom, drag pan and double-click reset are gone — the chart is a static line graph with point markers, hover still shows the exact date and price (the tooltip is clamped inside the chart view so it never runs off the panel edge), and the moving-average (5d) and Bollinger toggles still work.

## 0.8.0 — 2026-12-26 (branch `feature/0.8.0-ui-redesign`)

- UI rebuilt in the Ryuvaak Gear Plan language. Dark brown/black ground (#0c0906/#120d08), panels #17110b/#1e1610 with 1px #3a2c1b hairlines, gold #c9a45c / bright gold #e9cb84, cream text #ede1c9, muted #b3a284. Cinzel for headings, labels, numbers, prices and pills; Spectral for body copy — both bundled in ui/assets/fonts (OFL) and loaded at startup, so the app never depends on Google Fonts at runtime. Cinzel ships as static instances pinned from the variable font (wght 500/600/700): Qt does not apply a weight to the variable file, so bold headings rendered at regular weight until the instances were pinned. Square corners everywhere, no border-radius; cards get a subtle vertical gradient and a dim-gold top edge; the detail panel is the hero card of the Advisor view (gold-dim border, lighter gradient, large Cinzel price, solid-gold primary button). Status pills use the page's colours (Done green #8fbf6f, To do amber #e0b45c, Unresolved orange #e07a52). Same tabs and features, restyled, nothing removed or added. Base body is 15px, not the page's 17px: 17px in the dense Advisor table leaves three rows visible at the 1000x600 minimum window. No stack change: PySide6 with custom painting does everything the design needs, including the chart below.
- Price chart rebuilt as one plain price line over time, Desmos-style. The old chart drew daily candles + moving average + Bollinger bands together under QtCharts' own bottom legend, whose labels were elided ("Moving aver…", "Bollinger u…") at both window sizes. It now defaults to the line alone; moving average (5d) and Bollinger bands are checkboxes under the chart that the user turns on, and the legend is a plain widget row with full labels that never elides. Hover a point for the exact date and price; mouse wheel zooms (anchored at the cursor), drag pans, double-click resets. Same honest-data rules: only real closes from local history/backfill/sparklines, and the existing note when there are too few days for a chart. Chart titles carry no item name — the panel already shows it, and a named title was clipped at the panel's ~280px width. Three layout fixes the wider serif type forced: the header cards drop the redundant "1 " prefix (Divine Orb, not 1 Divine Orb) so the Cinzel labels fit at 1000px, the KPI strip keeps its old height so the Portfolio cards and Market Map tiles are not squeezed at 1000x600, and the header title is the short form ("PoE 2 Market Advisor") because the full name in 20px Cinzel needs 319px and only ~253px is left at 1000px. The detail panel's three buttons are stacked now — full-width gold "Add to stash" with Watch and Copy sharing the row below — because side by side they were 327px at minimum and pushed the panel body past its viewport, clipping the Keep value at the right edge. Same cause in My Stash: the Sell Plan card's five buttons in one row were 914px at minimum, so the tab scrolled horizontally at 1280x760 and the "Kept for build" card was cut off — on main it fit. They are two rows now (exports, then Log sale / Sold / Undo), with the export labels dropping the "(CSV/JSON)" the save dialog already shows.

## 0.7.8 — 2026-12-21 (branch `fix/0.7.8-patchnotes-forum`)

- Patch-notes watch pointed at the forum — and an honest admission about it. The 0.7.7 watch checked the news listing, but GGG posts every patch to the Path of Exile 2 Patch Notes forum (pathofexile2.com/community/patch-notes), not the news page: 19 patches since launch, latest 1.0.0c Hotfix 5 on Dec 17, while the news listing carries no patch-notes posts at all. The watch now checks the forum listing first, the news listing second, with the same matching rules, 4-day flags, and hourly cadence. The harder finding, verified live 2026-12-21: both official pages are JavaScript apps, and a plain HTTP fetch returns a ~7 KB shell with no links and no post text, so the watch cannot read either listing and currently flags nothing. The check now reports that as "unavailable" instead of claiming no patch notes exist — the diagnostics row says the watch is unavailable and that shock detection is the safety net — and an unreadable listing never clears live flags (that failure mode is now tested). The old forum on pathofexile.com is readable but dead (its Patch Notes board was locked Dec 13 and its newest GGG note is the Dec 7 1.0.0 post), and the site's internal API is off limits: robots.txt disallows /api/ and GGG's developer docs forbid reverse-engineering undocumented endpoints. If GGG ever serves the forum as readable HTML, the watch starts working with no code change.

## 0.7.7 — 2026-12-21 (branch `feature/0.7.7-market-shocks`)

- Market-wide shock detection. The model learns from price history only, so it cannot foresee a patch, a balance change, or a build going viral. Each training run now measures how much the liquid market moved on the latest day (and on each walk-forward test day): a day is a shock when the median liquid item moved more than 30% and more than 45% of liquid items moved more than 25% — roughly double what ordinary days showed in the league's first week (median ~15%, ~30% over 25%), so a shock has to clear both. On a shock day the header card says "Shock day — forecasts unreliable", the diagnostics panel says why, and rankings and the sell plan fall back to liquidity only. Shock test days are left out of the walk-forward gate, which only judges ordinary days; the diagnostics panel says how many were skipped. Detection only — a shock is flagged after it happened, never predicted.
- Per-item volume spike. Today's 24h traded volume divided by the item's own median daily volume over the last 7 days is a new model feature, and an item trading at twice its usual volume or more gets its forecast halved on top of the validated shrink, in the walk-forward folds and in the final forecast alike. The detail panel says so plainly ("volume 3.2× its usual level, forecast halved").
- Patch-notes watch. Once an hour (first check 30s after launch, never blocking startup) the app fetches the Path of Exile 2 news listing (wrong source — GGG posts to the Patch Notes forum, corrected in 0.7.8; the news listing was also a JavaScript page the app cannot read, so the watch never flagged anything), finds the newest post titled "patch notes" or "hotfix", and matches the item names in it against the app's known items — whole phrases only, never a partial word, with level variants matched by their base name. Items named in the notes have their forecasts marked unreliable until the flag expires (4 days after the notes were first seen; a newer notes post replaces the old flags), with a note in the detail panel naming the post and a line in the diagnostics panel saying how many items are flagged. A failed check changes nothing and never nags. Limits, stated in the app and in the docs: matching is approximate and some mentions are missed, hotfixes often ship with no notes, notes sometimes appear only hours before the patch, and the shock detection above is the safety net for what the watch misses.
- The walk-forward gate is unchanged (avg ≥ +3% vs flat, every day ≥ −1%); it re-checks the model every day and deactivates it if it stops beating "price stays flat".

## 0.7.6 — 2026-12-21 (branch `fix/0.7.6-packaged-snapshot-sync`)

- Snapshot sync works in the packaged app. It fetched the snapshots branch database with git only, and the packaged install in /opt is not a git checkout, so sync silently merged nothing and Settings said "no snapshots branch yet" even though the branch exists. The branch database is now also downloadable over HTTPS (same file, same merge rules — snapshots and backfill rows only, never stash, sales ledger, watchlist or settings, never replacing the local file); git is still tried first in dev installs. Startup auto-sync now runs in the packaged build too, at most once a day, and the Settings status line reports the real outcome (merged N days, already up to date, or why the download failed) instead of claiming there is no branch.

## 0.7.5 — 2026-12-21 (branch `feature/0.7.5-in-app-update`)

- In-app updates: the app checks GitHub releases once a day and shows a banner when a newer version is out, with the version, a short note, an Update button and Dismiss. Dismissing a version never nags again until a newer one appears. Clicking Update downloads the release for the current platform with a progress bar, verifies the archive, installs it and restarts on the new version — no terminal, no manual copying. Linux installs under root-owned /opt ask for the password once via pkexec for the install step only; Windows closes first and a small helper swaps the folder and relaunches, since running files are locked. The old install is moved aside first and restored if the new one does not land; a failed download or install leaves the current version working. Settings has a toggle to turn the check off and a "Check for updates now" button. Dev installs run from source show the release page link instead of an Update button.

## 0.7.4 — 2026-12-20 (branch `fix/0.7.4-resizable-columns`)

- Table columns are resizable by dragging the header edges. The Advisor Ex column was fixed at 52px, so Mirror of Kalandra's "499,123" showed as "499..." with no way to see the full value. Every non-stretch column is now Interactive: columns the user has not dragged are fitted to their widest content on each load (never narrower than their designed width), a dragged width is never undone by a refresh, and dragged widths persist across restarts in QSettings (each column capped at 240px, 720px total, so a saved wide column cannot push the rest off-screen at the 1000px minimum width). Clicking a header still sorts. The same applies to Flip Finder, Price Check, Profit, Portfolio, the sell plan, Buy & Plan, alert history, and the stash, watchlist and shopping-list tables; the delete-button columns stay fixed.
- Market Map tiles at 1000x600 showed 3 text lines in a 59px tile that needs 62px, clipping the last line. The tile label gate now uses the button's own fontMetrics, the same measure the layout audit uses.
- ML forecaster: richer features (window momentum, latest-vs-mean reversion, range, downside mean, and a fixed category one-hot block on top of the existing returns/liquidity/price features) and an empirical 80% forecast interval from walk-forward residuals (`ModelReport.residual_p10`/`residual_p90`, `PriceForecaster.forecast_interval_pct()`), so a point forecast can be shown with the range recent misses imply. The walk-forward gate is unchanged.
- Tab shortcuts: there are ten tabs, but the shortcut loop bound `Ctrl+10` for the tenth, which is not a valid key sequence — Settings had no working shortcut. Tabs are now Ctrl+1..Ctrl+9 and Ctrl+0 for Settings (`TAB_SHORTCUT_KEYS` in `config.py`), and the Settings/README shortcut text matches.
- Ruff lint config (`pyproject.toml`, syntax + pyflakes to start) and Dependabot weekly updates for pip and GitHub Actions; `ruff` added to `requirements-dev.txt`. The matching CI lint job still needs to be added to `.github/workflows/ci.yml` by someone with workflow-file permission (snippet in the PR description).
- Docs brought back in line with the code: ARCHITECTURE.md schema v4 and the 10-tab layout, README project layout and shortcut line. Removed a duplicated comment block in `config.py`.

## 0.7.3 — 2026-12-20 (branch `fix/0.7.3-bundled-ca-certs`)

- TLS works on non-Ubuntu Linux again. The release is built on Ubuntu, so the bundled OpenSSL looked for Ubuntu's CA cert path and every HTTPS request failed on Arch with `SSLCertVerificationError: unable to get local issuer certificate`, while curl worked fine. At startup the app now points `SSL_CERT_FILE` at the certifi bundle shipped inside the app, unless the user set their own — a user-set value always wins, and startup never fails over this. The desktop file does not change: it stays a plain launch command, no `SSL_CERT_FILE` workaround needed. certifi is now a declared dependency and is collected explicitly into the PyInstaller bundle.

## 0.7.2 — 2026-12-20 (branch `fix/0.7.2-map-click-stash-spinbox`)

- Market Map tile click now opens the item in the Advisor: it clears the search, shows the item's category, unchecks the hide-illiquid / keep-worthy filters if they hid the item, then selects the row, scrolls it into view and fills the detail panel. Before, clicking a tile only switched tabs when the item was filtered out or past the 200-row cap.
- Spin-box step arrows are visible again. The theme styled the up/down buttons but never gave the arrows an image, so the stash Qty/Keep columns showed blank dark bars. The gold chevrons in `ui/assets` are now referenced by the theme (spin boxes and combo boxes).
- Price fetch failures log the real exception detail (type, message, cause chain) instead of a bare "ConnectError", and a connect failure retries once over forced IPv4. poe.ninja can resolve to IPv6-only answers on a machine with a broken IPv6 route; curl masks that with happy-eyeballs, the app did not.

## 0.7.1 — 2026-12-20 (branch `fix/0.7.1-user-data-dir`)

- Data now lives in the home folder, not next to the binary: the database is `~/.local/share/poe2-market-ml/market_history.db`, logs are `~/.cache/poe2-market-ml/logs/`, icons are `~/.cache/poe2-market-ml/icons/`. Before this, a packaged install in `/opt` (root-owned, from `sudo cp -r`) crashed on startup for a normal user, because the app tried to create `cache/logs` in the install folder. Installing to `/opt` root-owned is now fine and needs no `chown` step. On first run, an existing database next to the binary (the release folder or the repo folder) is copied to the new location — copied, never moved or deleted — and the home copy is the one used from then on. Stash, sales ledger, watchlist and portfolio history come with it.
- Market Map rebuilt: tile area is log-scaled 24h volume instead of raw volume. Chaos Orb and Divine Orb each trade about 200,000 Divine a day while most currency trades under 100, so linear sizing gave those two tiles almost the whole map. Now the top 24 items by volume get a tile, the rest are grouped into one hatched "smaller items" tile, each tile shows its orb icon above the name, and colour is a scale capped at ±15% with a legend. Items with no 7d change data are dark grey. Exalted Orb still shows 0.0%.
- Movers rows show the item's orb icon next to its name, and the trend line shows the trend item's icon.
- The hourly GitHub Actions collector keeps working: its workflow points the data folder at the checkout, so the database it restores and publishes stays at the repo root.

## 0.7.0 — 2026-12-20 (branch `fix/0.6.0-ui-movers`)

0.6.0 was built but never released — its parchment theme and its Movers, Market Map and Price Check layout were broken, so the release and tag were removed and this version replaces it.

- Theme: dark warm brown/black ground, near-black cards with a thin gold top border, gold accents, white text, muted teal-green for gains and muted red for losses. Same layout and tabs, new look.
- Movers in the Advisor: 24h change for liquid items only (24h volume of at least 1000 Divine, price at most 1000 Ex, full 7-point sparkline). Thin items are hidden and the count is shown. The 7d window covers launch week, when the whole market repriced by hundreds of percent, so 7d movers are not shown.
- Market Map tab: a real treemap — tiles sized by 24h volume with no overlaps and no gaps, icon, name and % inside each tile, names shortened on small tiles. Exalted Orb shows 0.0%: it is the unit the Ex prices are in, so it cannot move against itself.
- Price Check tab: the tab scrolls, so buttons, labels and inputs keep their full height at any window size instead of being squeezed flat.
- Also in this version, from the unreleased 0.6.0 work: detail chart with daily candles, 5-day moving average, Bollinger bands and 7-day RSI (8+ days of history only); Portfolio tab valuing My Stash at live prices with a daily total charted; price alerts with a 24h-change rule, in-app only; poe2scout cross-check in the detail panel, currency only, poe.ninja stays the price used.
- Advisor: the 24h column is the ML forecast, renamed Fcst so it no longer reads as a 24h price change. It shows 0.0% while the model has not beaten the flat baseline. The Price history card no longer carries a tooltip; the row count is in the status bar.
- Tests: 168 pass before this fix; new tests cover the movers filter, the 24h change, the Exalted Orb change, and the treemap layout. Smoke: all checks pass.


### Also in this release: CI fix (branch `fix/ci-311-qthread-abort`, no version bump)

CI fix, no version bump: the app behaviour is unchanged except that quitting while a background load, training run, backfill or sync is still going no longer risks aborting the process.

- CI run 50565731324 (merge of PR #19) failed on Python 3.11 after all 116 tests passed: "QThread: Destroyed while thread '' is still running", exit 134. No test failed. MainWindow starts a real DataWorker thread in `__init__`, and the window tests closed it with `win.close()`, which only posts a close event — the window was garbage-collected, with its still-running worker, before the event was delivered, so closeEvent's waits never ran.
- `MainWindow._stop_workers()` waits for every background thread (data, ML, backfill, sync) and reports whether all of them finished; it also sets a shutdown flag so a worker's queued done signal cannot start a fresh MLWorker on a window being torn down. `closeEvent` uses it, and if a worker is still running after the waits it hides the window and closes again once the workers finish, instead of destroying a running thread. The window tests stop the workers explicitly before closing.
- Tests: 120 pass (was 116): 4 new WorkerTeardownTests. Full suite run 3 times, exit 0 each time, no "QThread: Destroyed" message. Smoke: all checks pass.

## 0.5.2 — 2026-12-20 (branch `upgrade/0.5.2-keep-tag`)

The Advisor ranked Chaos Orb #1 FAST SELL — right for turning drops into Exalts, wrong for a player who needs the same orbs for crafting and trading. It had no notion of "worth keeping". It does now.

- A KEEP tag in the Advisor: core currency (Chaos, Exalted, Divine Orb) and crafting staples (Transmutation, Augmentation, Alchemy, Regal, Chance, Vaal, Annulment, Fracturing, Whetstones, Scraps, Artificer's, Gemcutter's, Baubles, Etcher, Jeweller's Orbs) carry a KEEP badge in a new Keep column, with the reason in the row tooltip and in the detail panel: "Worth keeping — core currency for crafting/trading, sell only the surplus" (or "crafting staple" for the rest). A "Keep-worthy only" checkbox shows only tagged rows.
- Items marked Keep in My Stash show the same tag, with the amount: "Kept in your stash (3) — sell only the surplus". The stash table is the single source of truth for that; the tag is read from it, never stored a second time. Changing a Keep amount in the stash updates the Advisor tag at once.
- The tag is advice only: it never changes a rank, a score, a signal, or the sell plan. Chaos Orb still ranks #1 and still says FAST SELL — the KEEP badge next to it says to sell only the surplus.
- Tests: 121 pass (was 116): 5 new KeepTagTests (core currency tagged, crafting staples tagged, other items not tagged, stash Keep tags an otherwise untagged item, ranking order/scores/actions unchanged with the tag on). Smoke: 46 checks, all pass (4 new: KEEP badge present, Chaos Orb tagged, detail note, keep-only filter). The Keep column first squeezed the Item column to 186px at 1280px and truncated long gem names, so the other compact columns give back ~56px in total and the Item column is back to 222px.
## 0.5.3 — 2026-12-20 (unreleased, branch `upgrade/0.5.3-price-check`)

Exiled Exchange 2-style features, as a desktop app — no in-game overlay, no game-memory reading, no OCR.

- Price Check tab: paste item text by hand ("Check pasted item", or "Paste from clipboard") — the same valuation as the Ctrl+C watcher, which still works as before. The result now says how sure the match is: exact, or close match only (the price may be for a different item). It also shows the item's own modifiers as written; modifiers are never valued per-modifier, because the exchange data has no prices for them. Gear has no Currency Exchange price and the tab says so; Waystones and maps have none either.
- Currency Exchange ratios in the same tab: what one unit of each currency costs in Chaos, Exalts and Divines, from the live data, ranked by 24h volume, with the anchor rates and the Gold fee note.
- Map / fragment search in the same tab: fragments and boss keys (Simulacrum, Reliquary Keys) are in the exchange data and can be priced. Waystones and maps are not in the data — checked against the live cache (610 items, none are maps or Waystones) — so a Waystone search says so instead of returning a made-up price.
- XP tracker (manual) in the same tab: type your level and XP % as shown in-game and log it; with two or more entries it shows levels gained and levels per hour. One entry cannot show a gain, and XP going backwards reports nothing.
- Deliberately not built: an in-game overlay (the app is a desktop companion, not an overlay), OCR mode, and automatic XP tracking (both would need game-memory reading or screen reading).
- Tests: 130 pass (was 116): 14 new price-check / exchange / map / XP tests. Smoke: 48 checks, all pass.
## 0.5.1 — 2026-12-20 (unreleased, branch `fix/snapshot-sync-merge`)

Fixes a data-loss risk in the 0.5.0 collector docs: they told the user
to pull the collected history with `git checkout origin/data/snapshots
-- market_history.db`. That replaces the whole local database file
with the runner's copy, which was built from scratch and holds only
snapshots — the stash, sales ledger, watchlist and settings stored in
the local DB would be wiped. Nothing in 0.5.0 ever ran that command
itself; the risk was in the documented step.

- `scripts/pull_snapshots.py` merges instead of replacing: it fetches
  the `data/snapshots` branch database into a temp file, then copies
  only price-history rows into the local database — snapshots (one row
  per item per day, the latest remote row; a day the local DB already
  has is skipped, so local data always wins) and `backfill_closes`
  (`INSERT OR IGNORE`, so a local backfill row is never overwritten).
  Stash, sales ledger, watchlist and every other local table are never
  touched, and the local database file is never replaced. A second run
  inserts nothing. `--dry-run` reports what would merge without
  writing; `--force` merges even if the last sync was under 24h ago.
- The app merges at startup, at most once a day, before the window
  loads data. It skips in the packaged build (no git checkout there),
  when another instance is running, and on any error — startup is
  never blocked and the app always starts with the local DB. Settings
  shows the last successful sync time and has a "Sync snapshots now"
  button that merges on demand.
- README and the workflow header now point at the merge script and
  say plainly why a file checkout would wipe stash and ledger. The
  workflow itself is unchanged: inside the runner, restoring the
  branch DB into the disposable runner workspace is safe.
- Tests: 104 pass (was 97): 7 new SnapshotSyncTests (local tables
  preserved, idempotent, backfill never overwritten, remote DB without
  a backfill table, corrupt remote rejected, missing branch handled,
  once-a-day sync state). Smoke: 42 checks, all pass.


### Also in this release: Windows release build (branch `ci/windows-release-build`)

Windows release build. The app is Python/PySide6 and had no Windows-only code in the pricing, Advisor, stash, ledger or ML paths, but three Linux-only pieces would have broken a Windows build or lied to the user there, and all three are now guarded:

- `scripts/collector.py` drove `systemctl` unconditionally — its `subprocess.run` raises `FileNotFoundError` when systemctl is missing, and `main.py` calls `collector.status()` on startup. `install()`, `uninstall()` and `status()` now report plainly that the hourly collector needs systemd and is not available on the platform, and the Settings text says so too. The GitHub Actions collector covers this on Windows.
- `platform/desktop_integration.py` wrote freedesktop `.desktop` files. On Windows its functions are no-ops: the menu and autostart controls in Settings are disabled and say the feature is Linux-only, instead of writing files Windows never reads and claiming the app is in a menu.
- `data/sync.py` imported `fcntl` at lock time (no `fcntl` on Windows), which silently disabled the startup snapshot auto-sync there. The lock now uses `fcntl.flock` on POSIX and `msvcrt.locking` on Windows, and falls back to merging without a lock if neither exists — the merge is idempotent and runs in one transaction.
- `.github/workflows/release.yml` builds the same PyInstaller spec on `windows-latest` (Python 3.12), smoke-tests the built `.exe` headless (app stays running, a load finishes, no traceback in the log), zips the bundle and uploads it as an artifact. It runs on tag push (`v*`) and on manual dispatch, and it never publishes a GitHub Release — the zip is attached by hand after checking it. The Linux release is unchanged (`make release`).
- Tests: 116 pass (was 104): 12 new platform tests. Smoke: 42 checks, all pass. The Windows build itself was not run — there is no Windows machine on this VM — so the workflow is untested until it is triggered.

## 0.5.0 — 2026-12-20 (unreleased, branch `upgrade/0.5.0-packaging-one-click-sales`)

Two things from using the app: logging a sale took a trip to the Profit
tab, and running the app took a terminal. This release fixes both. A
third part, added after: history backfill from league launch, so the
model trains on 9 days of prices instead of 2.

### Functionality — one-click Sold from the Sell plan
- Each sell-plan step has a Sold action: select a step (or double-click
  it) and press Sold. One dialog confirms qty and price, then the sale
  is logged to the Profit ledger, the units leave the stash, and the
  step drops out of the plan (or shrinks, if only part of it was sold).
- Cost stays unknown unless the sale knows it. A plan step has no cost
  basis, so Sold sales log cost unknown and their profit stays blank.
- Undo last sale (Sell plan card and Profit tab): removes the last sale
  logged from the plan and puts its units back in the stash.
- The old "Log sale from plan" route stays: it opens the Profit tab
  with the first step pre-filled for a manual log.
- Selling more than the sellable units (qty minus Keep) is refused,
  and stash qty never goes below 0.
- New storage helper `get_sale()` by id, used by Undo. No schema
  change: sales still go to the `sales_ledger` table (schema v3).

### Packaging — packaged release (Linux)
- PyInstaller 6.16.0 (in `requirements-dev.txt`; runtime deps
  unchanged). Onedir, not onefile: the app finds its data folder from
  `__file__`, and in a onefile bundle that is a temp dir, so the DB,
  stash and ledger would be created fresh on every launch and thrown
  away on exit. In onedir the DB, `cache/` and logs live next to the
  binary and persist. No source change was needed for this.
- `poe2-market-advisor.spec` (entry `src/poe2_market_ml/main.py`,
  console off), `scripts/build_release.sh` (builds, then smoke-tests
  the binary offscreen against a temp copy of the DB; the real DB is
  checksummed before and after), `packaging/poe2-market-advisor.desktop`
  (menu entry, Exec/Path/Icon under `/opt/poe2-market-advisor`), and
  a `Makefile` with `make release` and `make test`. `./run.sh` still
  works as the dev path.
- Build verified here: 45 s, binary 17 MB, whole bundle 347 MB.
  Smoke test passed: the built binary started offscreen, cache-only
  load finished with 611 items and 0 errors, live refresh 610 items,
  ML training applied, no tracebacks. The first build failed at
  startup on a missed scipy lazy import
  (`scipy._external.array_api_compat.numpy.fft`); the spec now
  collects that subpackage explicitly.
- The background collector Install button refuses in the packaged
  build: its systemd unit would point at a scripts folder and venv
  Python that do not exist in the bundle. Source installs are
  unaffected.

### Functionality — history backfill from league launch
- Settings has "Backfill history from league launch". It fetches daily
  prices back to 11 Dec 2026 from poe.ninja's details endpoint (an
  undocumented endpoint, found via network inspection), for the top 50
  items by daily volume, one request every 0.4s, in the background.
  It never runs on load. A full 612-item backfill was not done: 50
  items is about 35 seconds and covers the items the advisor ranks.
- Each item is checked before it is stored: consecutive days, no
  duplicates, no daily move outside -95% to +1000%, latest day within
  2 days, and the series must reproduce the 7-day sparkline's daily
  returns within 1 percentage point from at least one pair (divine,
  exalted or chaos). Items that fail are skipped with a logged reason.
  Live testing showed the sparkline tracks the divine pair for some
  items and the chaos pair for others, because the three rates move
  against each other in the first days of a league — requiring the
  divine pair alone to match would reject good data.
- Backfilled days go into a new `backfill_closes` table. `get_daily_closes()`
  reads them for days with no live snapshot; a live snapshot for the
  same day always wins, so backfill data never overwrites a locally
  collected close. No model changes: the 8-day threshold still applies.
- Verified live on 20 Dec 2026: 49 of the top 50 items stored, 412
  days, 1 failed (Divine Orb has no divine price series — it is the
  primary currency). Training then used 47 items with 10 distinct days
  (9 backfilled + today), 1926 samples, trained. An earlier version
  also compared the backfilled latest rate to today's overview price
  and rejected 11 of 50 items; that check was wrong (the series ends
  yesterday, prices move 5-16% overnight) and was removed.
- After a backfill finishes, the model retrains so forecasts pick up
  the new history.

### GitHub Actions — hourly price collector
- `.github/workflows/collector.yml` runs `scripts/collector.py` once
  an hour (cron `17 * * * *`, plus manual run) on GitHub's runners,
  so snapshots keep accumulating when no machine at home is on. The
  database is restored from the orphan branch `data/snapshots` if it
  exists, one snapshot is collected, then the DB is force-pushed as a
  single commit to `data/snapshots`. Main's history stays clean. The
  workflow only runs from main, so it starts after this branch merges.
  Pull the collected history with `scripts/pull_snapshots.py` (0.5.1):
  a plain `git checkout origin/data/snapshots -- market_history.db`
  would replace the local database file with the runner's copy, which
  holds only snapshots, and wipe the stash and sales ledger.

### Tests
- 97 tests pass (was 79): 5 new OneClickSoldTests (log, partial sale,
  oversell refused, undo, get by id), 3 new PackagingTests (spec,
  desktop entry, build script), and 10 new BackfillTests (parse and
  validation, gaps/duplicates/jumps/sparkline mismatch rejected,
  storing and live-snapshot precedence, training on 9 days, detailsId
  map, mock-transport backfill run with a 429 retry). Smoke script: 40
  checks, all pass, including the new Sold flow checks.

## 0.4.0 — 2026-12-20 (unreleased, branch `upgrade/0.4.0-profit-flips-farm-smoothness`)

Adds a realised-profit ledger, better flip finding, and better per-act
farm advice. ML forecasts stay info-only: with 2 days of local history
the model reports `useful=False`. Tables used to rebuild on every
refresh, so this release also updates them in place. 79 tests pass (was 63).

### Functionality — realised-profit ledger
- New **Profit** tab (before Settings): log a sale — item, qty, price
  sold at (Ex each), cost basis if known, date, notes. Cost is a
  three-way distinction, never guessed: a number (what you paid),
  0 ("farmed for free", known), or unknown (checkbox, the default).
- Shows total realised profit (known-cost sales only), total revenue,
  sales count, profit by category, profit over the last 7 days, and
  profit per item (best first). A sale with unknown cost contributes
  revenue but its profit cell is blank, never 0.
- Persisted in SQLite: new `sales_ledger` table, schema v2 -> v3
  migration in `_migrate()` (runs in order after the v2 step, so
  existing DBs migrate in place and keep stash/watchlist/settings).
- CSV/JSON export, delete-selected, and "Log sale from plan" in the
  Sell plan card: opens Profit with the first plan step pre-filled.
  The user still confirms price/qty before anything is logged.

### Functionality — Flip Finder ranking
- Flips are now ranked by `Flip.rank_score`: profit × liquidity, with
  gambles (Essence/Soul-Core rerolls, median outcome) halved and
  flips whose estimated Gold fee is huge relative to their Ex profit
  demoted. Gold fees are in Gold, not Exalts, and poe.ninja exposes
  no Gold->Ex rate — so the fee is shown, never converted and deducted
  from profit (that would invent a rate). The tooltip and export say so.
- New columns: Spread %, Buy, Sell, Per hour (est). Per-hour is
  estimated from units traded per day (volume in Divine / price in
  Divine, capped at 10 flips/hour) and is blank when volume is too
  thin to estimate, rather than a fake number.
- Thresholds, configurable in Settings (defaults in config.py):
  profit ≥ 0.5 Ex, spread ≥ 5%, liquidity ≥ 1, volume ≥ 0.01 Divine/day.
  The defaults are modest: on live data (2026-12-20) most
  recipe flips trade ~0.01–0.5 Divine/day with liquidity 0–5, so a
  default of liquidity 12 / volume 0.5 would leave the tab empty.
  Only 1 flip clears the defaults today, and the empty state
  says which thresholds are hiding the rest. Stale prices (older than
  1h, from `MarketData.category_ages`) are demoted in ranking and
  labelled "Stale price — verify in-game", not hidden silently.

### Functionality — farm advice per act
- `Recommendation` now carries `where` and `farm_line`:
  "Act 2 (Lv 17–32) · Drop (Act 2+) (estimate)" in the detail panel's
  "Where to get" row, and a one-line ranking explanation in every
  Advisor row's tooltip: "14.1 Ex · liquidity 100/100 · drop realism
  1.05 · Drop (Act 2+) (estimate) · score 75.2" (value × liquidity ×
  drop realism).
- `drop_rules.json`: added Perfect Jeweller's Orb (endgame) and
  Fracturing Orb (endgame/maps). Unknown drop sources are now labelled
  "Unknown drop source — <category> (estimate)" instead of a generic
  "Endgame <category> content" that sounded like knowledge.
- Ranking no longer depends on a forecast being useful: when the model
  has not proven itself, `forecast_pct` is forced to 0 in
  `rank_for_stage` and the trend multiplier is exactly 1.0.

### UI/UX — ML de-emphasised (not removed, no new model work)
- Subtitle: "forecasts are info only, never a prediction". ML KPI card:
  "Info only — not a prediction" with the history behind it ("no local
  history yet — sparklines only" / "N day(s) of local history"), and
  when the model is useful it says "(info only)" too. Advisor hint says
  rankings do not use the forecast column.

### UI/UX — smoothness
- `RowModel.update_rows()`: when the item set is unchanged (same keys,
  same order) the table updates in place without a model reset —
  scroll position and selection survive. Advisor, Flip and Buy tables
  use it; when rows are added/removed/reordered they fall back to a
  rebuild that restores the saved scroll position and the selected item
  (Advisor) instead of jumping to row 0. Stash table preserves its
  scroll position across rebuilds too.
- Context changes (Stage/Level/Goal) are debounced 250ms — dragging
  the Level spinbox no longer rebuilds the Advisor table on every step.
- No animations were added (they would slow the app down); polish is
  selection/focus/scroll behaviour only.
- Two bugs found while verifying: (1) `_load_settings` set the
  flip-threshold spinboxes without blocking signals, so
  `_save_flip_settings` wrote their initial 0 values into QSettings.
  Signals are now blocked while loading. (2) The Profit tab's content is taller
  than a 768px window, so its layout crushed the Log-a-sale form rows
  to 15px tall and the spinbox text rendered as a dotted 1px line.
  The tab now scrolls like the Settings tab, and the form is split
  into two rows.

### Tests
- 79 tests, all passing (was 63): new `LedgerTests` (totals, unknown
  cost is not zero profit, validation/delete, v2->v3 migration keeps
  stash, export blank profit), `FlipRankingTests` (spread/per-hour,
  thin volume hidden, low liquidity hidden, stale demotion, gamble
  demotion), `FarmAdviceTests` (where names the act, unknown stays
  unknown, ranking explains itself and ignores a useless forecast),
  `InPlaceUpdateTests` (in-place vs fallback). Existing tests updated
  for schema v3 and the Profit tab (Settings is now tab index 7).
- `scripts/smoke_layout.py`: ALL CHECKS PASSED, plus new checks for
  the Profit tab (profit/revenue KPIs, blank unknown-cost profit),
  Flip columns + stale demotion, farm explanations, and the ML KPI
  wording. No screenshots are generated; the owner provides real ones.

## 0.3.3 — 2026-12-20 (unreleased, branch `fix/ml-closes-and-ui-smoothness`)

The 0.3.2 split made the data load fast (0.1s) but the background ML
step still took 30s: the user's log showed `get_daily_closes(...):
1224 rows -> 613 items, 1224 points in 29.87s`, while training itself
was 0.4s. The 30s was the closes query, not the model, and it bought
nothing, because the user only had 1.5 days of local history and the
model only uses closes with >= 8 days.

### Performance — daily closes (root cause, with evidence)
- Reproduced locally: the old JOIN query took **56.9s** on a realistic
  20,196-row DB (33 pulls x 612 items). EXPLAIN QUERY PLAN showed the
  join had no usable index (`SCAN last`): it re-scanned the ~1,200-row
  GROUP BY subquery for every snapshot row.
- `get_daily_closes()` is now a window function (`ROW_NUMBER() OVER
  (PARTITION BY item_id, date(...))`), using `idx_snapshots_daily`:
  **0.024s** on the same DB, identical results (verified by test).
- `MLWorker` now checks the span first (`snapshot_distinct_days()`,
  one cheap aggregate, ~5ms) and **skips the query entirely when
  < 8 distinct days** exist — training on sparklines only, as
  `ml_engine._series()` would have done with the result anyway.
  The user's case (1.5 days) now logs `skipping daily closes: only
  1–2 distinct day(s) (< 8)` and trains in ~0.5s.
- Pure reads (`get_daily_closes`, `get_item_history`, span check) now
  use a read-only autocommit connection (`_read_conn`, 5s busy
  timeout) instead of the transactional `_connect()`, so a long read
  no longer holds a WAL snapshot while the UI thread writes.

### UI/UX — window fit (the main complaint)
- The window opened at 1380x860 with a layout-driven minimum of
  ~1198x1039 — the detail panel alone needed ~695px tall — so on a
  1366x768 / 1280x800 screen it was taller than the screen, the status
  bar and the detail panel's chart and Add to stash / Watch / Copy
  buttons were off-screen, and Qt refused to shrink the window. That
  is why the user "couldn't see what's down".
- It now starts at a size that fits the available screen (capped at
  1280x760), has an explicit minimum of 1000x600, and a geometry saved
  on a bigger monitor is clamped back onto the current screen on
  startup (`_clamp_to_screen()`).
- The detail panel scrolls vertically inside its card, so its chart
  and buttons are always reachable at any window height; the chart is
  capped at 260px (was 220 minimum, ballooning to ~480 inside the
  scroll area) and its minimum is 180px. The Settings tab — ~780px of
  form content with no table to absorb a short window — scrolls too.
  The other tabs are table-driven and already shrink/scroll.
- Caught while verifying: a bare `background: transparent` stylesheet
  on the detail scroll area cascaded to its children and wiped the
  gold "Add to stash" button (it rendered as disabled). The rule is
  now selector-scoped (`QScrollArea { ... }`).
- Smoke script checks the window actually takes 1366x768, 1280x800
  and 1000x600, the status bar sits at the bottom, the detail buttons
  are reachable by scrolling to the panel bottom, and Settings
  scrolls.

### UI/UX — clipping and smoothness
- 7d % column: `fmt_pct()` drops the decimal for |v| >= 100
  (`+1106%` instead of `+1106.0%`) and the 7d % / 24h columns widened
  68px -> 78px / 72px. Values like +692%, +1106%, +1272% are fully
  visible at 1280px and 1600px (verified in the dark theme).
- Detail panel: the value grid had no column stretch, so value labels
  sized to their unwrapped text and ran past the panel edge ("1.00",
  "FAST SELL", "217,829 Divine traded"). Column 1 now stretches and
  value labels wrap inside the panel; "24h volume" is shortened to
  "217,829 Divine" (the row label already says the unit). Also fixed a
  double "(estimate)": `act_mapper` already appends it, and the detail
  panel appended it again.
- Smoke script (`scripts/smoke_layout.py`) now applies the real dark
  `THEME`. The previous run never did, so it ran with light Qt and hid
  the dark-theme clipping. It checks 7d % fit and detail
  values fitting inside the panel at both widths.

## 0.3.2 — 2026-12-20 (unreleased, branch `fix/ml-train-hang`)

Fixes the cause of the stuck-loading report: the user's log
stopped at `worker #1 training model on 612 items`. Fetch finished in
0.0s, training took 40s+ on their machine (vs ~2s here), so the whole
load looked stuck even though the UI thread was alive and prices were
already in hand. The load does finish eventually; this makes prices
show at once.

### Reliability — prices never wait for the model
- `DataWorker` no longer trains: it fetches and emits done with an
  untrained forecaster, so the 612 cached/live prices show immediately.
  `MLWorker` (new, `worker.py`) trains afterwards on its own thread and
  swaps forecasts in via a second signal when/if it finishes.
- Training is logged in separable stages: `ml #N … daily closes finished
  (items, points, elapsed)` and per-step `train:` lines in
  `ml_engine.py` (series built, samples, each walk-forward fold fit,
  final fit). Closes vs. training can never again share one log line.
- `get_daily_closes()` logs its own timing/count, and the snapshots table
  gained an expression index `idx_snapshots_daily` on
  `(league, item_id, date(fetched_at))`, which its GROUP BY previously
  could not use (full scan + sort).
- Training is bounded: local closes are truncated to the most recent 60
  days (`ML_MAX_LOCAL_DAYS`), and sklearn runs single-threaded inside
  the worker (`threadpoolctl`, now a declared dependency) — the usual
  suspect for OpenMP stalls inside a QThread.
- If training fails or is still running after 120s
  (`ML_TRAIN_TIMEOUT_SECONDS`), the UI stays usable with forecasts
  marked info-only; a late result is still accepted. A training failure
  can never take the prices down with it.
- Escape hatch: `POE2_ML=off` disables ML training entirely (prices load,
  forecasts stay info-only). Default is on.

### UI/UX — Advisor layout (from the user's screenshot)
- Item names no longer elide at ordinary widths: every compact Advisor
  column now has a fixed width (total ≈576px) and the Item column takes
  the rest — "Soul Core of Quipolatl" and "Uncut Spirit Gem (Level 14)"
  fit at 1280px and 1600px window widths (verified offscreen, see below).
- The detail panel is no longer fixed at 360px: it is in a collapsible
  `QSplitter` (drag the handle, or use the new "Details" checkbox in the
  Advisor bar to hide it entirely); splitter state is saved/restored.
- Sorting by Signal no longer leaves ranks reading 11, 12, 13, 23 …
  unexplained: `#` now shows the row's position in the current sort
  (`RankDelegate`) and the hint under the bar says so when sorted by a
  column other than #.

### Functionality — stash sorting
- The "What you own" stash list is now sortable like Advisor/Flip/Buy:
  click a header to sort (Item A–Z, Qty, Keep, Each, Total, Forecast),
  click again to reverse, with a visible sort indicator (persisted).
  Numeric columns sort descending on first click. Sorting sorts the
  underlying entries and re-renders — never `QTableWidget.sortItems()`,
  so Qty/Keep spinbox values cannot be mixed up between rows. The
  Filter box keeps working with the sorted order, and the Sell plan
  stays in sell order (not sortable — its order is the plan).

### Tests
- 54 tests, all passing (was 42): new `MlTrainSplitTests` (data worker
  emits done untrained, ML worker trains/emits, training failure does
  not block the data load, `POE2_ML` flag, closes counts + daily index,
  60-day truncation), `AdvisorLayoutTests` (Item stretches, compact
  columns fixed, rank delegate shows visual position), and
  `StashSortTests` (Total desc, Item A–Z, Qty/Forecast, entries not
  mutated or mixed).
- `scripts/smoke_layout.py` (offscreen): all checks pass. Market loads
  (612 items, ML trained in ~0.8s here), names fit at 1280x800 (Item
  col 286px) and 1600x900 (518px), sort-by-Signal hint, Details toggle,
  stash Total desc / Item A–Z / Qty edit after sorting updates the
  right Total, sell plan non-sortable.

### How to verify (on the reporter's machine)
- `git checkout fix/ml-train-hang`, then `./run.sh`. Prices should appear
  immediately; the ML forecast KPI shows "Learning…" while training runs
  in the background, then updates.
- If training still hangs there, the log will show exactly where
  (`ml #N … daily closes finished` vs. `train: fold …`), and
  `POE2_ML=off ./run.sh` loads the app with no training at all.

## 0.3.1 — 2026-12-20 (unreleased, branch `fix/worker-stuck-loading`)

Fixes a real stuck-loading report on 0.3.0: cache held all 12 poe.ninja
categories, the direct fetcher returned 612 items in 450 ms, yet the app
stayed on "Loading…" with Refresh disabled, diagnostics showing 0 items,
and the log containing only the schema-migration line.

### Reliability
- Worker stage logging: every load now logs `load #N started`, `worker #N
  started / database ready / fetch finished (items, errors, from_network)
  / training model / train finished / emitting done` with elapsed times to
  `cache/logs/poe2-market-ml.log`, so a load that never reports back can be
  located instead of leaving only the migration line.
- UI watchdog: if neither `done` nor `failed` arrives within 60s
  (`WORKER_TIMEOUT_SECONDS`), Refresh is re-enabled and a plain-language
  banner says the load seems stuck, with Retry. The worker thread is never
  killed; a late result from it is ignored as stale, and Retry only starts
  a fresh load once the old worker is confirmed finished (never two workers
  at once). F5 / Retry while a load is running now says so in the status bar
  instead of silently doing nothing.
- Cached fallback: a fresh fetch that returns 0 items now shows usable
  cached prices with a banner instead of failing with an empty UI
  (`load_cached_market()` in `worker.py`, no network involved).
- The fetcher no longer overwrites good cache with an empty-lines poe.ninja
  response — that blip used to turn the next load into 0 items with no
  fallback left.
- `_on_loaded` / `_on_failed` are defensive: an exception while showing
  loaded prices is logged and bannered instead of dying silently (Qt used
  to print it to stderr only, leaving the UI half-updated).

### Tests
- 42 tests, all passing (was 35): new `StuckLoadingTests` cover the cached
  fallback, worker emitting `failed` (not hanging) on 0 items with no cache,
  worker using the cached fallback, worker stage-log lines, the fetcher not
  overwriting good cache with empty lines, and the 60s watchdog timeout.
- Offscreen smoke run: app loads 612 cached items, trains in ~1.0s, and
  emits done in ~1.1s; the log now contains the `worker #1 …` stage lines.

### How to verify (on the reporter's machine)
- `git checkout fix/worker-stuck-loading` (or merge to main), then `./run.sh`.
- If it loads, the log should contain `worker #1 … fetch finished … 612
  items` and `emitting done after …`.
- If it still hangs, wait 60s: the banner should appear and Refresh should
  re-enable. Then paste back the last `worker #` lines from
  `cache/logs/poe2-market-ml.log` — the stage where it stops (database
  ready / fetch finished / training model / train finished) pinpoints the
  stall.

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
- Plain-language error/empty states.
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
