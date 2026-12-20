"""Merge the hourly-collected price history into the local database.

    python scripts/pull_snapshots.py            # merge, once a day at most
    python scripts/pull_snapshots.py --force    # merge even if synced today
    python scripts/pull_snapshots.py --dry-run  # fetch only, report what would merge

Do NOT replace the local database file with the snapshots branch copy
(``git checkout origin/data/snapshots -- market_history.db``): the
branch database was built from scratch on the GitHub runner and holds
only snapshots — replacing the file would wipe your stash, sales
ledger, watchlist and settings. This script merges only the
price-history rows (snapshots and backfill_closes) and leaves every
other local table alone. A second run inserts nothing.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "src"))

from poe2_market_ml.data.storage import APP_DIR, DB_PATH  # noqa: E402
from poe2_market_ml.data.sync import fetch_remote_db, merge_snapshot_db, pull_snapshots  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--force", action="store_true",
                    help="merge even if the last sync was under 24h ago")
    ap.add_argument("--dry-run", action="store_true",
                    help="fetch the branch DB and report counts without writing")
    ap.add_argument("--db", default=str(DB_PATH), help="local database file")
    ap.add_argument("--repo", default=str(APP_DIR), help="git checkout to fetch from")
    args = ap.parse_args()

    if args.dry_run:
        # Merge into a scratch copy of the local DB, never the real one.
        import shutil
        import tempfile

        remote = fetch_remote_db(Path(args.repo))
        if remote is None:
            print("No snapshots branch to merge (no git checkout, no branch, or fetch failed).")
            return 0
        scratch_dir = Path(tempfile.mkdtemp(prefix="poe2-dry-run-"))
        try:
            scratch = scratch_dir / "dry.db"
            shutil.copyfile(args.db, scratch)
            result = merge_snapshot_db(scratch, remote)
            print(f"Would merge into {args.db}: {result.summary()}")
            return 0
        finally:
            # The remote file may have -wal/-shm sidecars after being
            # opened read-only; remove the whole temp dir, not just the file.
            shutil.rmtree(remote.parent, ignore_errors=True)
            shutil.rmtree(scratch_dir, ignore_errors=True)
    result = pull_snapshots(Path(args.db), Path(args.repo), force=args.force)
    if result is None:
        print("No snapshots branch to merge (no git checkout, no branch, or fetch failed).")
        return 0
    print(result.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
