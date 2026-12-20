"""Windows / cross-platform guards (0.5.1, Windows release build).

The app is Linux-first, but the packaged release is now also built
on Windows. Three things used to assume Linux and would break there:

- scripts/collector.py drove systemctl unconditionally (its
  subprocess.run raises FileNotFoundError when systemctl is missing,
  and main.py calls collector.status() on startup);
- platform/desktop_integration.py wrote freedesktop .desktop files;
- data/sync.py imported fcntl at lock time (no fcntl on Windows),
  which silently disabled the startup snapshot auto-sync there.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import collector  # noqa: E402  (scripts/ dir, not a package)


class CollectorPlatformTests(unittest.TestCase):
    """collector.py never raises when systemctl is missing."""

    def test_systemd_available_false_without_systemctl(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertFalse(collector.systemd_available())

    def test_systemctl_call_returns_failure_without_raising(self):
        with mock.patch("shutil.which", return_value=None):
            result = collector._systemctl("is-active", "poe2-market-collector.timer")
        self.assertEqual(result.returncode, 1)
        self.assertIn("systemctl", result.stderr)

    def test_status_without_systemctl(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertIn("systemd", collector.status())

    def test_install_without_systemctl(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertIn("systemd", collector.install("Conquerors of Wraeclast"))

    def test_uninstall_without_systemctl(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertIn("systemd", collector.uninstall())


class DesktopIntegrationTests(unittest.TestCase):
    """desktop_integration.py is a no-op on Windows."""

    def test_supported_on_linux(self):
        from poe2_market_ml.platform import desktop_integration

        self.assertTrue(desktop_integration.is_supported())

    def test_windows_is_a_noop(self):
        from poe2_market_ml.platform import desktop_integration

        with mock.patch.object(sys, "platform", "win32"):
            self.assertFalse(desktop_integration.is_supported())
            self.assertFalse(desktop_integration.menu_installed())
            self.assertFalse(desktop_integration.autostart_enabled())
            self.assertIn("Windows", desktop_integration.install_menu())
            # Must not raise and must not write any .desktop file.
            desktop_integration.set_autostart(True)
            self.assertFalse(desktop_integration.autostart_enabled())


class SyncLockTests(unittest.TestCase):
    """The snapshot-sync single-instance lock works (POSIX path here)."""

    def test_lock_held_then_second_attempt_fails(self):
        import tempfile

        from poe2_market_ml.data.sync import _single_instance_lock

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            with _single_instance_lock(repo) as held:
                self.assertTrue(held)
                with _single_instance_lock(repo) as held2:
                    self.assertFalse(held2)
            with _single_instance_lock(repo) as held3:
                self.assertTrue(held3)

    def test_lock_imports_without_fcntl(self):
        # sync.py must not import fcntl at module level: on Windows
        # there is no fcntl, and the import would break the whole
        # module (and the startup auto-sync with it).
        import ast

        tree = ast.parse((ROOT / "src" / "poe2_market_ml" / "data" / "sync.py").read_text())
        top_level = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_level.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                top_level.add(node.module or "")
        self.assertNotIn("fcntl", top_level)
        self.assertNotIn("msvcrt", top_level)


class WindowsReleaseWorkflowTests(unittest.TestCase):
    """The Windows release workflow exists and never auto-publishes."""

    def test_workflow_file_parses(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        wf = ROOT / ".github" / "workflows" / "release.yml"
        self.assertTrue(wf.is_file(), "release.yml is missing")
        data = yaml.safe_load(wf.read_text())
        self.assertIn("windows-latest", str(data))
        self.assertIn("workflow_dispatch", str(data))

    def test_workflow_does_not_publish_a_release(self):
        # Only the workflow's own steps count: the header comment
        # documents the manual `gh release upload` the main agent runs
        # by hand after checking the artifact, so it is excluded here.
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        wf = ROOT / ".github" / "workflows" / "release.yml"
        data = yaml.safe_load(wf.read_text())
        steps = data["jobs"]["build-windows"]["steps"]
        uses = [s.get("uses", "") for s in steps]
        runs = [s.get("run", "") for s in steps]
        self.assertTrue(any("upload-artifact" in u for u in uses))
        self.assertFalse(any("action-gh-release" in u for u in uses))
        self.assertFalse(any("gh release" in r for r in runs))
        self.assertFalse(any("upload-release-asset" in r for r in runs))

    def test_spec_mentions_windows(self):
        spec = (ROOT / "poe2-market-advisor.spec").read_text()
        self.assertIn("Windows", spec)


if __name__ == "__main__":
    unittest.main()
