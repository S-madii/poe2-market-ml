"""Disk-cached item icons from assets.poe.ninja (loaded asynchronously)."""
from __future__ import annotations

import hashlib
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from poe2_market_ml.data.storage import APP_DIR

ICON_DIR = APP_DIR / "cache" / "icons"


class IconCache(QObject):
    icon_ready = Signal(str)  # url

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        ICON_DIR.mkdir(parents=True, exist_ok=True)
        self._mem: dict[str, QIcon] = {}
        self._pending: set[str] = set()
        self._nam = QNetworkAccessManager(self)
        self._nam.finished.connect(self._on_finished)

    @staticmethod
    def _path(url: str) -> Path:
        return ICON_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".webp")

    def get(self, url: str) -> QIcon | None:
        if not url:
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
            req.setHeader(QNetworkRequest.UserAgentHeader, "poe2-market-ml/0.2")
            self._nam.get(req)
        return None

    def _on_finished(self, reply: QNetworkReply) -> None:
        url = reply.request().url().toString()
        self._pending.discard(url)
        if reply.error() == QNetworkReply.NoError:
            data = bytes(reply.readAll())
            pm = QPixmap()
            if pm.loadFromData(data):
                self._path(url).write_bytes(data)
                self._mem[url] = QIcon(pm)
                self.icon_ready.emit(url)
        reply.deleteLater()
