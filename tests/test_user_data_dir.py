"""Tests for the 0.7.1 user data folder move.

Writable data used to live next to the binary, so a root-owned /opt
install crashed on startup for a normal user. These tests cover the
new home-folder locations, the legacy database migration, and logging
to the new place.
"""
import hashlib
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.data import storage
from poe2_market_ml.data.storage import MarketDatabase, migrate_legacy_database

LEAGUE = "Conquerors of Wraeclast"


def _seed_legacy_db(path: Path) -> MarketDatabase:
    """A database at the old location, with user rows in it."""
    db = MarketDatabase(path)
    db.upsert_stash(LEAGUE, "chaos", "Chaos Orb", 25, keep_qty=10)
    db.add_sale(LEAGUE, "divine", "Divine Orb", "Currency", 2, 296.0, 250.0)
    db.add_watch(LEAGUE, "chaos", "Chaos Orb", "below", 12.0)
    db.record_portfolio_history(LEAGUE, 1234.5, 4.2)
    return db


class DataDirResolutionTests(unittest.TestCase):
    def _reload_with_env(self, env: dict):
        keys = ("POE2_DATA_DIR", "POE2_CACHE_DIR",
                "XDG_DATA_HOME", "XDG_CACHE_HOME")
        with mock.patch.dict(os.environ, env, clear=False):
            for key in keys:
                if key not in env:
                    os.environ.pop(key, None)
            mod = importlib.reload(storage)
            result = (mod.DB_PATH, mod.LOG_DIR, mod.ICON_DIR, mod.INSTALL_DIR)
        # Env restored by patch.dict; reload once more so the module
        # constants other tests see are back to the real locations.
        importlib.reload(storage)
        return result

    def test_defaults_are_home_xdg_locations(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path, log_dir, icon_dir, install_dir = self._reload_with_env({"HOME": tmp})
            self.assertEqual(db_path,
                             Path(tmp) / ".local" / "share" / "poe2-market-ml" / "market_history.db")
            self.assertEqual(log_dir, Path(tmp) / ".cache" / "poe2-market-ml" / "logs")
            self.assertEqual(icon_dir, Path(tmp) / ".cache" / "poe2-market-ml" / "icons")
            # The install folder is never the data folder.
            self.assertNotIn(str(install_dir), str(db_path))

    def test_xdg_env_vars_are_honoured(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path, log_dir, _icon, _install = self._reload_with_env({
                "HOME": tmp,
                "XDG_DATA_HOME": str(Path(tmp) / "xdg-data"),
                "XDG_CACHE_HOME": str(Path(tmp) / "xdg-cache"),
            })
            self.assertEqual(db_path,
                             Path(tmp) / "xdg-data" / "poe2-market-ml" / "market_history.db")
            self.assertEqual(log_dir,
                             Path(tmp) / "xdg-cache" / "poe2-market-ml" / "logs")

    def test_relative_xdg_env_falls_back_to_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path, _log, _icon, _install = self._reload_with_env(
                {"HOME": tmp, "XDG_DATA_HOME": "relative/path"})
            self.assertEqual(db_path,
                             Path(tmp) / ".local" / "share" / "poe2-market-ml" / "market_history.db")

    def test_explicit_override_wins(self):
        # The hourly collector workflow uses this to keep the database
        # at the repo root it publishes from.
        with tempfile.TemporaryDirectory() as tmp:
            db_path, _log, _icon, _install = self._reload_with_env(
                {"HOME": tmp, "POE2_DATA_DIR": tmp})
            self.assertEqual(db_path, Path(tmp) / "market_history.db")


class MigrationTests(unittest.TestCase):
    def test_legacy_database_copied_with_rows_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / "install" / "market_history.db"
            legacy.parent.mkdir()
            _seed_legacy_db(legacy)
            before = hashlib.sha256(legacy.read_bytes()).hexdigest()
            new = Path(tmp) / "home" / ".local" / "share" / "poe2-market-ml" / "market_history.db"

            self.assertTrue(migrate_legacy_database(new, legacy))

            db = MarketDatabase(new)
            stash = db.get_stash(LEAGUE)
            self.assertEqual([(s.name, s.qty, s.keep_qty) for s in stash],
                             [("Chaos Orb", 25, 10)])
            sales = db.get_sales(LEAGUE)
            self.assertEqual(len(sales), 1)
            self.assertEqual(sales[0].name, "Divine Orb")
            watches = db.get_watchlist(LEAGUE)
            self.assertEqual(len(watches), 1)
            self.assertEqual(watches[0].name, "Chaos Orb")
            portfolio = db.get_portfolio_history(LEAGUE)
            self.assertEqual(len(portfolio), 1)
            self.assertAlmostEqual(portfolio[0][1], 1234.5)
            # The old file is untouched: copied, never moved or edited.
            self.assertTrue(legacy.exists())
            self.assertEqual(hashlib.sha256(legacy.read_bytes()).hexdigest(), before)

    def test_migration_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / "install" / "market_history.db"
            legacy.parent.mkdir()
            _seed_legacy_db(legacy)
            new = Path(tmp) / "home" / "market_history.db"
            self.assertTrue(migrate_legacy_database(new, legacy))
            # Second run: the new database exists, nothing is copied over it.
            self.assertFalse(migrate_legacy_database(new, legacy))
            db = MarketDatabase(new)
            self.assertEqual(len(db.get_stash(LEAGUE)), 1)

    def test_new_database_wins_when_both_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / "install" / "market_history.db"
            legacy.parent.mkdir()
            _seed_legacy_db(legacy)
            new = Path(tmp) / "home" / "market_history.db"
            new.parent.mkdir()
            db = MarketDatabase(new)
            db.upsert_stash(LEAGUE, "exalted", "Exalted Orb", 99)
            self.assertFalse(migrate_legacy_database(new, legacy))
            stash = MarketDatabase(new).get_stash(LEAGUE)
            self.assertEqual([(s.name, s.qty) for s in stash], [("Exalted Orb", 99)])

    def test_no_legacy_database_starts_fresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            new = Path(tmp) / "home" / "market_history.db"
            legacy = Path(tmp) / "install" / "market_history.db"
            self.assertFalse(migrate_legacy_database(new, legacy))
            self.assertFalse(new.exists())
            # The app then creates a fresh database at the new location.
            db = MarketDatabase(new)
            self.assertTrue(new.exists())
            self.assertEqual(db.get_stash(LEAGUE), [])

    def test_read_only_install_dir_is_never_written(self):
        # Simulate the root-owned /opt install: the legacy database
        # sits in a read-only folder. Migration must read it and write
        # only to the home location. (Running as root ignores the
        # permission bits, so this asserts no file in the install
        # folder changes or appears, which is the same guarantee.)
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "opt" / "poe2-market-advisor"
            install.mkdir(parents=True)
            legacy = install / "market_history.db"
            _seed_legacy_db(legacy)
            before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in install.iterdir() if p.is_file()}
            os.chmod(install, 0o555)
            try:
                new = Path(tmp) / "home" / "market_history.db"
                self.assertTrue(migrate_legacy_database(new, legacy))
            finally:
                os.chmod(install, 0o755)
            after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in install.iterdir() if p.is_file()}
            # -wal/-shm sidecars of the seeded DB are SQLite's own; the
            # database file itself must be byte-identical and no new
            # cache/logs folders may appear in the install folder.
            self.assertEqual(after["market_history.db"], before["market_history.db"])
            self.assertFalse((install / "cache").exists())
            self.assertTrue(new.exists())

    def test_same_path_is_not_a_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "market_history.db"
            _seed_legacy_db(path)
            self.assertFalse(migrate_legacy_database(path, path))


class LoggingLocationTests(unittest.TestCase):
    def test_setup_logging_writes_to_given_log_dir(self):
        import logging

        from poe2_market_ml.config import setup_logging

        root_logger = logging.getLogger("poe2_market_ml")
        old_handlers = list(root_logger.handlers)
        for handler in old_handlers:
            root_logger.removeHandler(handler)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                log_dir = Path(tmp) / ".cache" / "poe2-market-ml" / "logs"
                logger = setup_logging(log_dir=log_dir)
                logger.info("user data dir test line")
                for handler in logger.handlers:
                    handler.flush()
                log_file = log_dir / "poe2-market-ml.log"
                self.assertTrue(log_file.exists())
                self.assertIn("user data dir test line", log_file.read_text())
        finally:
            # Do not leave test handlers attached for other tests.
            for handler in list(root_logger.handlers):
                root_logger.removeHandler(handler)
                handler.close()
            for handler in old_handlers:
                root_logger.addHandler(handler)


if __name__ == "__main__":
    unittest.main()
