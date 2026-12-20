"""0.7.5: in-app update notification plus one-click Update.

The banner only offers an update; nothing installs without a click.
The installer logic is tested against local fake release assets, not
a live release — no newer release exists yet to update to.
"""
import io
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import httpx

from poe2_market_ml.domain import updater
from poe2_market_ml.domain.updater import (
    ReleaseInfo,
    asset_name,
    download_asset,
    extract_archive,
    fetch_latest_release,
    install_info,
    is_newer,
    linux_install_script,
    parse_release,
    parse_version,
    run_linux_install,
    verify_archive,
    windows_update_script,
)

PAYLOAD = {
    "tag_name": "v0.7.5",
    "name": "v0.7.5",
    "body": "- First line of the notes\n- Second line\n",
    "html_url": "https://github.com/S-madii/poe2-market-ml/releases/tag/v0.7.5",
    "assets": [
        {"name": "poe2-market-advisor-0.7.5-linux.tar.gz",
         "browser_download_url": "https://example.invalid/linux.tar.gz", "size": 123},
        {"name": "poe2-market-advisor-0.7.5-windows.zip",
         "browser_download_url": "https://example.invalid/windows.zip", "size": 456},
    ],
}


def _fake_tarball(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _fake_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


class VersionTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(parse_version("v0.7.5"), (0, 7, 5))
        self.assertEqual(parse_version("0.7.4"), (0, 7, 4))
        self.assertEqual(parse_version("garbage"), (0,))

    def test_is_newer(self):
        self.assertTrue(is_newer("v0.7.5", "0.7.4"))
        self.assertFalse(is_newer("v0.7.4", "0.7.4"))
        self.assertFalse(is_newer("v0.7.3", "0.7.4"))

    def test_asset_name(self):
        self.assertEqual(asset_name("0.7.5", "linux"),
                         "poe2-market-advisor-0.7.5-linux.tar.gz")
        self.assertEqual(asset_name("0.7.5", "win32"),
                         "poe2-market-advisor-0.7.5-windows.zip")

    def test_parse_release_picks_platform_asset(self):
        rel = parse_release(PAYLOAD, "linux")
        self.assertIsNotNone(rel)
        self.assertEqual(rel.tag, "v0.7.5")
        self.assertEqual(rel.asset_name, "poe2-market-advisor-0.7.5-linux.tar.gz")
        self.assertEqual(rel.asset_size, 123)
        self.assertEqual(rel.short_notes, "First line of the notes")

    def test_parse_release_none_without_platform_asset(self):
        payload = dict(PAYLOAD, assets=[])
        self.assertIsNone(parse_release(payload, "linux"))


class FetchTests(unittest.TestCase):
    def test_fetch_latest_release_uses_api_payload(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertIn("api.github.com", str(request.url))
            return httpx.Response(200, json=PAYLOAD)

        rel = fetch_latest_release(transport=httpx.MockTransport(handler))
        self.assertIsNotNone(rel)
        self.assertEqual(rel.version, "0.7.5")

    def test_fetch_latest_release_404_is_none(self):
        rel = fetch_latest_release(
            transport=httpx.MockTransport(lambda r: httpx.Response(404, json={})))
        self.assertIsNone(rel)

    def test_fetch_survives_bracketed_ipv6_no_proxy(self):
        # Regression: httpx's own NO_PROXY parsing chokes on "[::1]"
        # with InvalidURL. The updater uses the fetcher's client
        # (trust_env=False), so the check must still work.
        old = os.environ.get("NO_PROXY")
        os.environ["NO_PROXY"] = "[::1],localhost"
        try:
            rel = fetch_latest_release(
                transport=httpx.MockTransport(
                    lambda r: httpx.Response(200, json=PAYLOAD)))
        finally:
            if old is None:
                os.environ.pop("NO_PROXY", None)
            else:
                os.environ["NO_PROXY"] = old
        self.assertIsNotNone(rel)


class DownloadTests(unittest.TestCase):
    def test_download_and_verify_tarball(self):
        data = _fake_tarball({"poe2-market-advisor/poe2-market-advisor": b"#!/bin/sh\n",
                              "poe2-market-advisor/readme.txt": b"hi"})
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=data,
                                  headers={"Content-Length": str(len(data))})

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "asset.tar.gz"
            out = download_asset("https://example.invalid/a.tar.gz", dest, size=len(data),
                                 progress_cb=lambda d, t: seen.append((d, t)),
                                 transport=httpx.MockTransport(handler))
            self.assertEqual(out, dest)
            self.assertTrue(seen)
            self.assertEqual(seen[-1], (len(data), len(data)))
            self.assertTrue(verify_archive(dest))
            folder = extract_archive(dest, Path(tmp) / "stage")
            self.assertTrue((folder / "poe2-market-advisor").exists())

    def test_short_download_raises_and_leaves_no_file(self):
        data = b"short"

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=data,
                                  headers={"Content-Length": "9999"})

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "asset.tar.gz"
            with self.assertRaises(IOError):
                download_asset("https://example.invalid/a.tar.gz", dest, size=9999,
                               transport=httpx.MockTransport(handler))
            self.assertFalse(dest.exists())

    def test_local_download_bypasses_dead_proxy(self):
        # The fetcher's client applies the proxy to every request; a
        # local address must go direct, or the download dies at the
        # proxy. Serve a fake asset locally with a dead proxy configured.
        import threading
        from functools import partial
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

        data = _fake_tarball({"poe2-market-advisor/poe2-market-advisor": b"#!/bin/sh\n"})
        with tempfile.TemporaryDirectory() as tmp:
            asset = Path(tmp) / "a.tar.gz"
            asset.write_bytes(data)
            srv = ThreadingHTTPServer(
                ("127.0.0.1", 0),
                partial(SimpleHTTPRequestHandler, directory=tmp))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            old_https = os.environ.get("HTTPS_PROXY")
            old_http = os.environ.get("HTTP_PROXY")
            os.environ["HTTPS_PROXY"] = "http://127.0.0.1:1"
            os.environ["HTTP_PROXY"] = "http://127.0.0.1:1"
            try:
                url = (f"http://127.0.0.1:{srv.server_address[1]}/a.tar.gz")
                out = download_asset(url, Path(tmp) / "dl.tar.gz", size=len(data))
            finally:
                srv.shutdown()
                if old_https is None:
                    os.environ.pop("HTTPS_PROXY", None)
                else:
                    os.environ["HTTPS_PROXY"] = old_https
                if old_http is None:
                    os.environ.pop("HTTP_PROXY", None)
                else:
                    os.environ["HTTP_PROXY"] = old_http
            self.assertTrue(verify_archive(out))

    def test_verify_rejects_corrupt_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.tar.gz"
            bad.write_bytes(b"not an archive at all")
            self.assertFalse(verify_archive(bad))

    def test_extract_rejects_archive_without_executable(self):
        data = _fake_tarball({"poe2-market-advisor/readme.txt": b"hi"})
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "a.tar.gz"
            dest.write_bytes(data)
            with self.assertRaises(IOError):
                extract_archive(dest, Path(tmp) / "stage")

    def test_verify_and_extract_zip(self):
        data = _fake_zip({"poe2-market-advisor/poe2-market-advisor.exe": b"MZ"})
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "a.zip"
            dest.write_bytes(data)
            self.assertTrue(verify_archive(dest))


class InstallScriptTests(unittest.TestCase):
    def _fake_install(self, tmp: Path) -> tuple[Path, Path]:
        install = tmp / "poe2-market-advisor"
        install.mkdir()
        (install / "poe2-market-advisor").write_text("old version")
        new = tmp / "new" / "poe2-market-advisor"
        new.mkdir(parents=True)
        (new / "poe2-market-advisor").write_text("new version")
        return install, new

    def test_linux_script_swaps_install_and_relaunches(self):
        # Run the real script with sh (not pkexec): the swap logic is
        # what is under test, and pkexec only wraps it as root.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            install, new = self._fake_install(tmp)
            script = linux_install_script(new, install, install / "poe2-market-advisor")
            script_path = tmp / "install.sh"
            script_path.write_text(script)
            result = subprocess.run(["sh", str(script_path)], capture_output=True,
                                    text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((install / "poe2-market-advisor").read_text(), "new version")
            self.assertFalse((tmp / "poe2-market-advisor.old").exists())
            mode = stat.S_IMODE((install / "poe2-market-advisor").stat().st_mode)
            self.assertTrue(mode & 0o444)  # world-readable after install

    def test_linux_script_restores_old_install_when_new_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            install, _new = self._fake_install(tmp)
            missing = tmp / "does-not-exist" / "poe2-market-advisor"
            script = linux_install_script(missing, install, install / "poe2-market-advisor")
            script_path = tmp / "install.sh"
            script_path.write_text(script)
            result = subprocess.run(["sh", str(script_path)], capture_output=True,
                                    text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((install / "poe2-market-advisor").read_text(), "old version")

    def test_run_linux_install_reports_pkexec_failure(self):
        def runner(args):
            class R:
                returncode = 1
                stderr = "Not authorized"
            return R()

        ok, msg = run_linux_install("echo hi", Path("/tmp/new"), Path("/tmp/dest"),
                                    Path("/tmp/dest/exe"), runner=runner)
        self.assertFalse(ok)
        self.assertIn("still in place", msg)

    def test_windows_script_waits_swaps_and_restores(self):
        script = windows_update_script(Path(r"C:\stage\new"), Path(r"C:\opt\poe2-market-advisor"),
                                       Path(r"C:\opt\poe2-market-advisor\poe2-market-advisor.exe"),
                                       pid=1234)
        self.assertIn("1234", script)
        self.assertIn("tasklist", script)
        self.assertIn('move "%DEST%" "%DEST%.old"', script)
        self.assertIn('if not exist "%EXE%"', script)
        self.assertIn('start "" "%EXE%"', script)

    def test_dev_install_is_not_packaged(self):
        packaged, _d, _e = install_info()
        self.assertFalse(packaged)  # tests run from source, not frozen


class UpdateWindowTests(unittest.TestCase):
    """Banner behaviour in the real window (dev install: no Update)."""

    def _window(self):
        from PySide6.QtWidgets import QApplication

        from poe2_market_ml.main import MainWindow

        app = QApplication.instance() or QApplication([])
        win = MainWindow()
        return app, win

    def _release(self) -> ReleaseInfo:
        return ReleaseInfo(tag="v0.7.5", version="0.7.5", name="v0.7.5",
                           body="- Faster maps\n", html_url="https://example.invalid/r",
                           asset_url="https://example.invalid/a.tar.gz",
                           asset_name="poe2-market-advisor-0.7.5-linux.tar.gz",
                           asset_size=1)

    def test_banner_shows_release_and_offers_link_in_dev(self):
        from PySide6.QtWidgets import QApplication

        _app, win = self._window()
        try:
            win.settings.setValue("update_dismissed_version", "")
            win._on_update_checked(self._release())
            self.assertFalse(win.update_banner.isHidden())
            self.assertIn("0.7.5", win.update_label.text())
            # Dev install: no packaged folder to swap, so the button
            # opens the release page instead of installing.
            self.assertEqual(win.update_btn.text(), "View release")
        finally:
            win._stop_workers()
            win.deleteLater()
            QApplication.processEvents()

    def test_dismiss_records_version_and_hides_banner(self):
        from PySide6.QtWidgets import QApplication

        _app, win = self._window()
        try:
            win.settings.setValue("update_dismissed_version", "")
            win._on_update_checked(self._release())
            win._dismiss_update()
            self.assertTrue(win.update_banner.isHidden())
            self.assertEqual(win.settings.value("update_dismissed_version"), "v0.7.5")
            # A dismissed version is not shown again.
            win._on_update_checked(self._release())
            self.assertTrue(win.update_banner.isHidden())
        finally:
            win.settings.remove("update_dismissed_version")
            win._stop_workers()
            win.deleteLater()
            QApplication.processEvents()

    def test_check_respects_off_toggle(self):
        from PySide6.QtWidgets import QApplication

        _app, win = self._window()
        try:
            win.settings.setValue("update_check_on", False)
            win._check_for_updates(manual=False)
            self.assertIsNone(win._update_check_worker)
            win._check_for_updates(manual=True)
            self.assertIsNotNone(win._update_check_worker)
            win._update_check_worker.wait(5000)
        finally:
            win.settings.setValue("update_check_on", True)
            win._stop_workers()
            win.deleteLater()
            QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
