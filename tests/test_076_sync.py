"""0.7.6: snapshot sync works in the packaged app, without git.

Before this, pull_snapshots fetched the data/snapshots branch database
with git only, and maybe_auto_sync returned None when frozen — so the
packaged install in /opt (not a git checkout) could never sync, and
Settings showed "nothing to merge (no snapshots branch yet)" even
though the branch exists. The branch database is now also downloadable
over HTTPS; git is still tried first in dev installs.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import httpx

from poe2_market_ml.data.storage import MarketDatabase

DAY1 = 1_700_000_000  # 2023-11-14
DAY2 = DAY1 + 86400
URL = "https://example.com/market_history.db"


def _db():
    tmp = Path(tempfile.mkdtemp()) / "test.db"
    return MarketDatabase(tmp)


def _remote_db():
    """A fake snapshots-branch database with one new day of history."""
    remote = _db()
    with remote._connect() as conn:
        conn.execute(
            "INSERT INTO snapshots (fetched_at, league, category, item_id, name,"
            " primary_value, exalt_value, chaos_value, volume_divine,"
            " total_change_7d, sparkline_json)"
            " VALUES (?, 'L', 'Currency', 'chaos', 'Chaos Orb', 0.08, 14.0, 1.0,"
            " 100.0, 0.0, '[]')",
            (DAY2,),
        )
        conn.execute(
            "INSERT INTO backfill_closes (league, item_id, name, category, day,"
            " primary_value, exalt_value, chaos_value, volume_divine, fetched_at)"
            " VALUES ('L', 'chaos', 'Chaos Orb', 'Currency', '2023-11-15',"
            " 0.08, 14.0, 1.0, 100.0, ?)",
            (DAY1,),
        )
    return remote


def _transport(body: bytes, status: int = 200, content_length: int | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {}
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
        return httpx.Response(status, content=body, headers=headers)

    return httpx.MockTransport(handler)


class PackagedSnapshotSyncTests(unittest.TestCase):
    def test_https_download_merges_without_git(self):
        from poe2_market_ml.data.sync import pull_snapshots

        local = _db()
        local.upsert_stash("L", "chaos", "Chaos Orb", 5, 1)
        remote = _remote_db()
        body = Path(remote.db_path).read_bytes()
        result = pull_snapshots(local.db_path, Path(tempfile.mkdtemp()), force=True,
                                https_url=URL, transport=_transport(body))
        self.assertIsNotNone(result)
        self.assertFalse(result.skipped)
        self.assertEqual((result.snapshots_inserted, result.backfill_inserted), (1, 1))
        # Local tables untouched, and the sync time is recorded.
        self.assertEqual(local.get_stash("L")[0].qty, 5)
        self.assertIsNotNone(local.get_last_snapshot_sync())

    def test_https_404_returns_none(self):
        from poe2_market_ml.data.sync import pull_snapshots

        result = pull_snapshots(_db().db_path, Path(tempfile.mkdtemp()), force=True,
                                https_url=URL, transport=_transport(b"", status=404))
        self.assertIsNone(result)

    def test_corrupt_download_is_skipped_not_merged(self):
        from poe2_market_ml.data.sync import pull_snapshots

        local = _db()
        result = pull_snapshots(local.db_path, Path(tempfile.mkdtemp()), force=True,
                                https_url=URL,
                                transport=_transport(b"not a database at all"))
        self.assertIsNotNone(result)
        self.assertTrue(result.skipped)
        self.assertIn("could not download", result.skipped)
        # Nothing merged and no sync time recorded, so the next try retries.
        self.assertEqual(local.get_daily_closes("L"), {})
        self.assertIsNone(local.get_last_snapshot_sync())

    def test_short_download_is_rejected(self):
        from poe2_market_ml.data.sync import pull_snapshots

        local = _db()
        remote = _remote_db()
        body = Path(remote.db_path).read_bytes()
        result = pull_snapshots(local.db_path, Path(tempfile.mkdtemp()), force=True,
                                https_url=URL,
                                transport=_transport(body, content_length=len(body) + 100))
        self.assertIsNotNone(result)
        self.assertTrue(result.skipped)
        self.assertEqual(local.get_daily_closes("L"), {})

    def test_auto_sync_works_without_git(self):
        from poe2_market_ml.data.sync import maybe_auto_sync

        local = _db()
        remote = _remote_db()
        body = Path(remote.db_path).read_bytes()
        result = maybe_auto_sync(local.db_path, Path(tempfile.mkdtemp()),
                                 https_url=URL, transport=_transport(body))
        self.assertIsNotNone(result)
        self.assertEqual(result.snapshots_inserted, 1)


if __name__ == "__main__":
    unittest.main()
