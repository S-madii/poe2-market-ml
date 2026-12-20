"""Disk-cached item icons from assets.poe.ninja (loaded asynchronously).

Hardening (0.3.0): only the poe.ninja asset hosts are fetched, responses
over 512 KB are dropped, failed URLs are remembered (no retry storm), and
the disk cache is pruned to 200 MB on startup.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from poe2_market_ml.config import ICON_ALLOWED_HOSTS, ICON_CACHE_MAX_BYTES, MAX_ICON_BYTES
from poe2_market_ml.data.storage import APP_DIR

log = logging.getLogger("poe2_market_ml.icons")

ICON_DIR = APP_DIR / "cache" / "icons"


def prune_icon_cache(max_bytes: int = ICON_CACHE_MAX_BYTES) -> int:
    """Delete oldest icon files until the cache is under max_bytes. Returns bytes freed."""
    if not ICON_DIR.exists():
        return 0
    files = sorted((p for p in ICON_DIR.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime)
    total = sum(p.stat().st_size for p in files)
    freed = 0
    for p in files:
        if total <= max_bytes:
            break
        size = p.stat().st_size
        try:
            p.unlink()
        except OSError:
            continue
        total -= size
        freed += size
    return freed


class IconCache(QObject):
    icon_ready = Signal(str)  # url

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        ICON_DIR.mkdir(parents=True, exist_ok=True)
        prune_icon_cache()
        self._mem: dict[str, QIcon] = {}
        self._pending: set[str] = set()
        self._failed: set[str] = set()
        self._nam = QNetworkAccessManager(self)
        self._nam.finished.connect(self._on_finished)

    @staticmethod
    def _path(url: str) -> Path:
        return ICON_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".webp")

    @staticmethod
    def _allowed(url: str) -> bool:
        host = QUrl(url).host().lower()
        return host in ICON_ALLOWED_HOSTS

    def get(self, url: str) -> QIcon | None:
        if not url or url in self._failed or not self._allowed(url):
            return None
        if url in self._mem:
            return self._mem[url]
        p = self._path(url)
        if p.exists():
            pm = QPixmap(str(p))
            if not pm.isNull():
                icon = QIcon(pm)
                self._mem[url] = icon
                return icon
        if url not in self._pending and len(self._pending) < 24:
            self._pending.add(url)
            req = QNetworkRequest(QUrl(url))
            req.setHeader(QNetworkRequest.UserAgentHeader, "poe2-market-ml/0.3")
            self._nam.get(req)
        return None

    def _on_finished(self, reply: QNetworkReply) -> None:
        url = reply.request().url().toString()
        self._pending.discard(url)
        if reply.error() != QNetworkReply.NoError:
            self._failed.add(url)
            reply.deleteLater()
            return
        data = bytes(reply.readAll())
        if len(data) > MAX_ICON_BYTES:
            log.warning("icon too large (%d bytes), dropping %s", len(data), url)
            self._failed.add(url)
            reply.deleteLater()
            return
        pm = QPixmap()
        if pm.loadFromData(data):
            self._path(url).write_bytes(data)
            self._mem[url] = QIcon(pm)
            self.icon_ready.emit(url)
        else:
            self._failed.add(url)
        reply.deleteLater()
