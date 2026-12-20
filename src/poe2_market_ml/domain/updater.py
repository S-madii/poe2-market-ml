"""In-app updates (0.7.5).

Pure logic, no Qt: the UI (main.py) and the background threads
(worker.py) call into here, and the tests exercise this module
directly. The flow is:

1. Check the GitHub Releases API for the latest tag and compare it
   with the running version. A newer release is shown as a banner,
   never installed on its own.
2. Only when the user clicks Update: download the release asset for
   this platform, verify the download is complete and the archive
   opens, extract it to a staging folder, then swap it into place.
3. The old install is never deleted before the new one is verified
   present and complete: the swap moves the old folder aside first
   and restores it if the new one does not land.

Linux: the install usually lives in root-owned /opt, so the swap
runs under pkexec (one password prompt, install step only). The
user's own data (database, logs, settings under ~/.local/share and
~/.cache) is never touched by the update. Windows: the running
files are locked, so the app closes first and a small batch helper
waits for the process to exit, swaps the folder, and relaunches.

Dev installs (run from source, not frozen) have no install folder
to swap, so they never get an Update button — the banner offers the
release page link instead.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

import httpx

log = logging.getLogger("poe2_market_ml.updater")

REPO = "S-madii/poe2-market-ml"
API_LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{REPO}/releases"
APP_DIR_NAME = "poe2-market-advisor"
EXE_NAME = "poe2-market-advisor.exe" if sys.platform == "win32" else "poe2-market-advisor"

# The HTTP client comes from data.fetcher (_http_client): it reads the
# proxy by hand with trust_env=False, because httpx's own NO_PROXY
# parsing chokes on bracketed IPv6 entries. Its timeout bounds each
# read, not a whole download, so a slow 130MB asset still completes.


def _is_no_proxy_host(host: str) -> bool:
    """True when a host must bypass the proxy: localhost, or listed
    in NO_PROXY. The fetcher's client applies the proxy to every
    request (it reads it by hand, so httpx never consults NO_PROXY);
    that is right for github.com, but a local address must go direct.
    Bracketed IPv6 entries (``[::1]``) are un-bracketed first."""
    host = (host or "").strip().lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        return True
    for raw in (os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or "").split(","):
        entry = raw.strip().strip("[]").lower()
        if entry and (host == entry or host.endswith("." + entry)):
            return True
    return False


def _client_for_url(url: str, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """HTTP client for an update URL: the fetcher's client normally,
    a direct client (no proxy) for no-proxy hosts."""
    from poe2_market_ml.data.fetcher import _http_client

    if transport is not None:
        return _http_client(transport=transport)
    host = httpx.URL(url).host
    if _is_no_proxy_host(host):
        from poe2_market_ml.certs import ensure_bundled_ca_bundle
        from poe2_market_ml.data.fetcher import REQUEST_TIMEOUT

        ensure_bundled_ca_bundle()
        return httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=True, trust_env=False)
    return _http_client()


def parse_version(tag: str) -> tuple[int, ...]:
    """'v0.7.5' -> (0, 7, 5). Anything unparsable sorts as (0,)."""
    text = (tag or "").strip().lstrip("vV")
    parts = []
    for piece in text.split("."):
        digits = ""
        for ch in piece:
            if ch.isdigit():
                digits += ch
            else:
                break
        if not digits:
            return (0,)
        parts.append(int(digits))
    return tuple(parts) if parts else (0,)


def is_newer(latest_tag: str, current_version: str) -> bool:
    """True when the release tag is a higher version than the running one."""
    return parse_version(latest_tag) > parse_version(current_version)


def asset_name(version: str, platform: str | None = None) -> str:
    """Release asset file for this platform, e.g.
    poe2-market-advisor-0.7.5-linux.tar.gz."""
    platform = platform or sys.platform
    suffix = "windows.zip" if platform == "win32" else "linux.tar.gz"
    return f"{APP_DIR_NAME}-{version}-{suffix}"


@dataclass
class ReleaseInfo:
    tag: str
    version: str
    name: str
    body: str
    html_url: str
    asset_url: str
    asset_name: str
    asset_size: int

    @property
    def short_notes(self) -> str:
        """First non-empty line of the release notes, for the banner."""
        for line in (self.body or "").splitlines():
            line = line.strip().lstrip("-* ").strip()
            if line:
                return line
        return ""


def parse_release(payload: dict, platform: str | None = None) -> ReleaseInfo | None:
    """Pick this platform's asset out of a /releases/latest payload."""
    tag = str(payload.get("tag_name") or "")
    version = tag.lstrip("vV")
    if not tag or not version:
        return None
    want = asset_name(version, platform)
    for asset in payload.get("assets") or []:
        if asset.get("name") == want:
            return ReleaseInfo(
                tag=tag,
                version=version,
                name=str(payload.get("name") or tag),
                body=str(payload.get("body") or ""),
                html_url=str(payload.get("html_url") or RELEASES_URL),
                asset_url=str(asset.get("browser_download_url") or ""),
                asset_name=want,
                asset_size=int(asset.get("size") or 0),
            )
    return None


def fetch_latest_release(transport: httpx.BaseTransport | None = None) -> ReleaseInfo | None:
    """Ask GitHub for the latest release. Returns None when there is
    no usable release (or no asset for this platform); raises
    httpx.HTTPError on network failure so the caller can say so."""
    with _client_for_url(API_LATEST_URL, transport) as client:
        resp = client.get(API_LATEST_URL, headers={"Accept": "application/vnd.github+json"})
    if resp.status_code == 404:
        return None
    if resp.status_code == 403:
        raise httpx.HTTPStatusError(
            "GitHub rate limit reached — try again later", request=resp.request, response=resp)
    resp.raise_for_status()
    return parse_release(resp.json())


def download_asset(url: str, dest: Path, size: int = 0,
                   progress_cb=None,
                   transport: httpx.BaseTransport | None = None) -> Path:
    """Stream a release asset to dest. progress_cb gets (done, total).
    Raises on network failure or when the download is short: a partial
    file must never be installed. Streams with the fetcher's client
    (see fetch_latest_release) so proxy handling matches the rest of
    the app; the timeout bounds each read, not the whole transfer.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    total = size
    done = 0
    with _client_for_url(url, transport) as client:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length") or total or 0)
            with tmp.open("wb") as fh:
                for chunk in resp.iter_bytes(1024 * 256):
                    fh.write(chunk)
                    done += len(chunk)
                    if progress_cb is not None:
                        progress_cb(done, total)
    if total and done != total:
        tmp.unlink(missing_ok=True)
        raise IOError(f"Download incomplete: got {done} of {total} bytes")
    if tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise IOError("Download is empty")
    tmp.replace(dest)
    return dest


def verify_archive(path: Path) -> bool:
    """True when the archive opens and lists the app folder. A
    truncated download fails here, before anything is installed."""
    try:
        if path.suffix == ".zip":
            with zipfile.ZipFile(path) as zf:
                if zf.testzip() is not None:
                    return False
                names = zf.namelist()
        else:
            with tarfile.open(path, "r:*") as tf:
                names = tf.getnames()
    except (tarfile.TarError, zipfile.BadZipFile, OSError):
        return False
    return any(n == APP_DIR_NAME or n.startswith(APP_DIR_NAME + "/") for n in names)


def extract_archive(path: Path, stage_dir: Path) -> Path:
    """Extract the asset into stage_dir. Returns the app folder."""
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as zf:
            zf.extractall(stage_dir)
    else:
        with tarfile.open(path, "r:*") as tf:
            tf.extractall(stage_dir)
    folder = stage_dir / APP_DIR_NAME
    if not folder.is_dir():
        raise IOError(f"Archive has no {APP_DIR_NAME} folder")
    if not (folder / EXE_NAME).exists():
        raise IOError(f"Archive has no {EXE_NAME} inside {APP_DIR_NAME}")
    return folder


def update_stage_dir() -> Path:
    """Staging area under the user's cache folder, never the install."""
    from poe2_market_ml.data.storage import CACHE_DIR

    return CACHE_DIR / "update"


def install_info() -> tuple[bool, Path | None, Path | None]:
    """(is_packaged, install_dir, exe_path). A frozen (PyInstaller)
    build runs as <install>/poe2-market-advisor[.exe]; a dev install
    run from source is not packaged and has nothing to swap."""
    if not getattr(sys, "frozen", False):
        return False, None, None
    exe = Path(sys.executable).resolve()
    return True, exe.parent, exe


def linux_install_script(new_dir: Path, install_dir: Path, exe_path: Path) -> str:
    """Shell script that swaps the staged folder into place. Runs as
    root under pkexec. The old folder is moved aside first and
    restored if the new one does not land; the backup is removed
    only after the new binary is in place and world-readable."""
    return (
        "#!/bin/sh\n"
        "# poe2-market-ml self-update: swap the staged build into place.\n"
        "# Args: NEW_DIR DEST_DIR EXE_PATH. Never touches user data.\n"
        "set -u\n"
        f"NEW={sh_quote(str(new_dir))}\n"
        f"DEST={sh_quote(str(install_dir))}\n"
        f"EXE={sh_quote(str(exe_path))}\n"
        'BACKUP="${DEST}.old"\n'
        'rm -rf "$BACKUP"\n'
        'mv "$DEST" "$BACKUP" || exit 1\n'
        'if ! mv "$NEW" "$DEST"; then mv "$BACKUP" "$DEST"; exit 1; fi\n'
        'chmod -R a+rX "$DEST"\n'
        'rm -rf "$BACKUP"\n'
        "# Relaunch after a short delay so the old process can exit.\n"
        '(sleep 2; "$EXE") &\n'
        "exit 0\n"
    )


def sh_quote(text: str) -> str:
    """Single-quote a path for /bin/sh."""
    return "'" + text.replace("'", "'\\''") + "'"


def run_linux_install(script: str, new_dir: Path, install_dir: Path,
                      exe_path: Path, runner=None) -> tuple[bool, str]:
    """Write the install script to the staging area and run it under
    pkexec. runner is injectable for tests (default: subprocess.run
    with pkexec). Returns (ok, message)."""
    stage = update_stage_dir()
    stage.mkdir(parents=True, exist_ok=True)
    script_path = stage / "install-update.sh"
    script_path.write_text(script, encoding="utf-8")
    script_path.chmod(0o755)
    run = runner or (lambda args: subprocess.run(args, capture_output=True, text=True, timeout=300))
    try:
        result = run(["pkexec", "sh", str(script_path)])
    except FileNotFoundError:
        return False, "pkexec is not installed — install the update by hand from the release page"
    except subprocess.TimeoutExpired:
        return False, "The install step timed out — the old version is still in place"
    if result.returncode != 0:
        err = (getattr(result, "stderr", "") or "").strip()
        return False, f"Install failed ({err or 'pkexec refused'}) — the old version is still in place"
    return True, "Installed — restarting on the new version"


def windows_update_script(new_dir: Path, install_dir: Path, exe_path: Path, pid: int) -> str:
    """Batch helper for Windows: waits for the app process to exit
    (running files are locked), swaps the staged folder in, restores
    the backup if the new binary is missing, then launches it."""
    return (
        "@echo off\r\n"
        "rem poe2-market-ml self-update helper. Args: PID NEW_DIR DEST_DIR EXE_PATH\r\n"
        f"set \"PID={pid}\"\r\n"
        f"set \"NEW={new_dir}\"\r\n"
        f"set \"DEST={install_dir}\"\r\n"
        f"set \"EXE={exe_path}\"\r\n"
        ":wait\r\n"
        "tasklist /FI \"PID eq %PID%\" 2>nul | find /I \"%PID%\" >nul\r\n"
        "if not errorlevel 1 ( timeout /t 1 /nobreak >nul & goto wait )\r\n"
        "if exist \"%DEST%.old\" rmdir /S /Q \"%DEST%.old\"\r\n"
        "move \"%DEST%\" \"%DEST%.old\"\r\n"
        "move \"%NEW%\" \"%DEST%\"\r\n"
        "if not exist \"%EXE%\" ( move \"%DEST%.old\" \"%DEST%\" & exit /b 1 )\r\n"
        "rmdir /S /Q \"%DEST%.old\"\r\n"
        "start \"\" \"%EXE%\"\r\n"
        "exit /b 0\r\n"
    )


def file_sha256(path: Path) -> str:
    """Checksum helper for the download verification in tests."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            digest.update(chunk)
    return digest.hexdigest()
