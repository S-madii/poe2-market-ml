#!/usr/bin/env bash
# Build the packaged Linux release (onedir PyInstaller bundle) and smoke-test it.
#
#   ./scripts/build_release.sh
#
# Output: dist/poe2-market-advisor/  (the release folder)
#         dist/poe2-market-advisor/poe2-market-advisor   (the binary)
#         dist/poe2-market-advisor.desktop               (menu entry, copy to
#                                                          ~/.local/share/applications/)
#
# Why onedir, not onefile: the install folder is still resolved from
# src/poe2_market_ml/data/storage.py as APP_DIR =
# Path(__file__).parents[3], and the legacy-database migration looks
# for an old market_history.db there. In a onefile bundle __file__
# lives under the temp extraction dir (sys._MEIPASS), so a database a
# user copied next to the binary would never be found and migrated.
# In an onedir bundle __file__ is
# <bundle>/_internal/poe2_market_ml/data/storage.py, so APP_DIR is the
# bundle folder itself. Since 0.7.1 writable data lives in the home
# folder (~/.local/share/poe2-market-ml, ~/.cache/poe2-market-ml), so
# a root-owned /opt install launches fine as a normal user.
#
# The script exits non-zero on build or smoke-test failure.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

APP=poe2-market-advisor
DIST="$ROOT/dist/$APP"
SPEC="$ROOT/poe2-market-advisor.spec"
PYINSTALLER="$ROOT/.venv/bin/pyinstaller"

# --- PyInstaller -----------------------------------------------------------
if [ ! -x "$PYINSTALLER" ]; then
    if [ ! -x "$ROOT/.venv/bin/pip" ]; then
        echo "No venv found at $ROOT/.venv. Create it first:" >&2
        echo "  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
        exit 1
    fi
    echo "PyInstaller not found in the venv — installing from requirements-dev.txt…"
    "$ROOT/.venv/bin/pip" install -r "$ROOT/requirements-dev.txt"
fi
"$PYINSTALLER" --version

# --- Build -----------------------------------------------------------------
START=$(date +%s)
"$PYINSTALLER" --clean --noconfirm "$SPEC"
BUILD_SECS=$(( $(date +%s) - START ))

BIN="$DIST/$APP"
[ -x "$BIN" ] || { echo "BUILD FAILED: $BIN not produced" >&2; exit 1; }

# Ship the in-app icon next to the binary so the desktop file's Icon=
# path exists before the first run. It is a read-only asset in the
# bundle; the copy the app saves itself goes to the home cache folder.
for icon_src in "$HOME/.cache/poe2-market-ml/app_icon.png" "$ROOT/cache/app_icon.png"; do
    if [ -f "$icon_src" ]; then
        mkdir -p "$DIST/cache"
        cp "$icon_src" "$DIST/cache/app_icon.png"
        break
    fi
done
# Ship the menu entry with the release folder.
cp "$ROOT/packaging/$APP.desktop" "$ROOT/dist/$APP.desktop"

BIN_SIZE=$(du -sh "$DIST" | cut -f1)
BIN_BYTES=$(du -sb "$DIST" | cut -f1)
echo "Built in ${BUILD_SECS}s: $BIN (${BIN_SIZE}, ${BIN_BYTES} bytes total in dist/$APP)"

# --- Smoke test ------------------------------------------------------------
# Run the built binary offscreen against a COPY of the DB in a temp dir.
# The repo's real market_history.db is never touched: we checksum it before
# and after and only ever copy from it.
echo "Smoke test: running $APP offscreen against a temp copy of the DB…"
REAL_DB="$ROOT/market_history.db"
[ -f "$REAL_DB" ] || { echo "SMOKE FAILED: no $REAL_DB to copy for the test" >&2; exit 1; }
BEFORE_SHA=$(sha256sum "$REAL_DB" | cut -d' ' -f1)

SMOKE_DIR=$(mktemp -d -t poe2-smoke-XXXXXX)
trap 'rm -rf "$SMOKE_DIR"' EXIT
cp -r "$DIST" "$SMOKE_DIR/app"
cp "$REAL_DB" "$SMOKE_DIR/app/market_history.db"
# The copied DB is ~1.5 MB and holds 12 cached categories from the last
# fetch; the app's first load is cache-only, so no network is needed to
# prove cached prices load. It sits in the old next-to-the-binary
# location, so the run also exercises the 0.7.1 migration into the
# home data folder — pointed at a temp dir here, never the real home.

SMOKE_LOG="$SMOKE_DIR/xdg-cache/poe2-market-ml/logs/poe2-market-ml.log"
cd "$SMOKE_DIR/app"
# The app is a GUI that runs until closed: timeout(124) is the expected
# outcome. We judge success from the log, not the exit code.
set +e
XDG_DATA_HOME="$SMOKE_DIR/xdg-data" XDG_CACHE_HOME="$SMOKE_DIR/xdg-cache" \
    QT_QPA_PLATFORM=offscreen timeout 120 "./$APP" >"$SMOKE_DIR/stdout.log" 2>&1
RC=$?
set -e
cd "$ROOT"

AFTER_SHA=$(sha256sum "$REAL_DB" | cut -d' ' -f1)
[ "$BEFORE_SHA" = "$AFTER_SHA" ] || { echo "SMOKE FAILED: real market_history.db changed!" >&2; exit 1; }

if [ "$RC" -ne 124 ] && [ "$RC" -ne 0 ]; then
    echo "SMOKE FAILED: binary exited with code $RC (expected 124 = killed by timeout while running)" >&2
    tail -30 "$SMOKE_DIR/stdout.log" >&2 || true
    exit 1
fi
[ -f "$SMOKE_LOG" ] || { echo "SMOKE FAILED: no log at $SMOKE_LOG" >&2; tail -30 "$SMOKE_DIR/stdout.log" >&2 || true; exit 1; }

# Load #1 is the cache-only load the app does at startup; its "emitting
# done" line proves cached prices were read from the copied DB and handed
# to the UI. Load #2 is the live poe.ninja refresh — it may fail without
# network, which is not a smoke failure.
if ! grep -q "worker #1 emitting done" "$SMOKE_LOG"; then
    echo "SMOKE FAILED: cache-only load never finished. Log tail:" >&2
    tail -40 "$SMOKE_LOG" >&2
    exit 1
fi
ITEMS=$(grep -o "worker #1 emitting done after [0-9.]*s: [0-9]* items" "$SMOKE_LOG" | grep -o "[0-9]* items")
if grep -q "Traceback (most recent call last)" "$SMOKE_LOG"; then
    echo "SMOKE FAILED: traceback in the smoke log:" >&2
    grep -A 10 "Traceback (most recent call last)" "$SMOKE_LOG" | head -30 >&2
    exit 1
fi
if grep -q "database failed integrity check" "$SMOKE_LOG"; then
    echo "SMOKE FAILED: copied DB failed its integrity check" >&2
    exit 1
fi

[ -f "$SMOKE_DIR/xdg-data/poe2-market-ml/market_history.db" ] || {
    echo "SMOKE FAILED: database was not migrated to the home data folder" >&2; exit 1; }

echo "Smoke test passed: $APP started offscreen, cache-only load finished ($ITEMS), database migrated to the home data folder, no tracebacks."
echo "  smoke log: $SMOKE_LOG (deleted with $SMOKE_DIR on exit)"

# Make the bundle world-readable before it is tarred up. A strict
# umask (027) leaves the folders drwxr-x---, and after the documented
# sudo cp -r into /opt a normal user cannot read _internal/ at all:
# "Failed to load Python shared library ... Permission denied".
chmod -R a+rX "$DIST"

echo "Release ready: $DIST"
