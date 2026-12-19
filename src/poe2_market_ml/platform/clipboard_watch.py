"""
In-game Ctrl+C price check.

On KDE Plasma Wayland a normal app cannot see clipboard changes while the game has
focus, so we poll KDE's Klipper over D-Bus (org.kde.klipper), which always sees the
clipboard. Elsewhere we fall back to Qt's clipboard signal (works when focused / X11).
Only text that looks like a PoE item ("Item Class:" + "Rarity:") is ever parsed.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

import os
import sys

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication

try:
    from PySide6.QtDBus import QDBusConnection, QDBusInterface
except ImportError:  # pragma: no cover
    QDBusConnection = None  # type: ignore
    QDBusInterface = None  # type: ignore

from poe2_market_ml.data.fetcher import MarketItem


@dataclass
class ParsedItem:
    item_class: str
    rarity: str
    name: str
    base_type: str
    stack_size: int
    gem_level: int | None
    raw: str

    @property
    def lookup_names(self) -> list[str]:
        names = []
        if self.gem_level and self.name.lower().startswith("uncut"):
            names.append(f"{self.name} (Level {self.gem_level})")
        names += [self.name, self.base_type]
        return [n for n in names if n]


def looks_like_item(text: str) -> bool:
    return "Rarity:" in text and ("Item Class:" in text or "--------" in text)


def parse_item_text(text: str) -> ParsedItem | None:
    if not text or not looks_like_item(text):
        return None
    lines = [ln.strip() for ln in text.replace("\r", "").split("\n")]
    item_class = rarity = ""
    name_lines: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("Item Class:"):
            item_class = ln.split(":", 1)[1].strip()
        elif ln.startswith("Rarity:"):
            rarity = ln.split(":", 1)[1].strip()
            j = i + 1
            while j < len(lines) and lines[j] and not lines[j].startswith("--------"):
                name_lines.append(lines[j])
                j += 1
            break
        i += 1
    if not name_lines:
        return None
    stack = 1
    m = re.search(r"Stack Size:\s*([\d,.\s]+)/", text)
    if m:
        try:
            stack = int(re.sub(r"[^\d]", "", m.group(1)) or 1)
        except ValueError:
            stack = 1
    gem_level = None
    m = re.search(r"^Level:\s*(\d+)", text, re.MULTILINE)
    if m:
        gem_level = int(m.group(1))
    name = name_lines[0]
    base = name_lines[1] if len(name_lines) > 1 else name_lines[0]
    return ParsedItem(item_class, rarity, name, base, stack, gem_level, text)


def match_market_item(parsed: ParsedItem, items: list[MarketItem]) -> MarketItem | None:
    by_lower = {it.name.lower(): it for it in items}
    for n in parsed.lookup_names:
        hit = by_lower.get(n.lower())
        if hit:
            return hit
    close = difflib.get_close_matches(parsed.lookup_names[0].lower(), list(by_lower), n=1, cutoff=0.88)
    return by_lower[close[0]] if close else None


class ClipboardWatcher(QObject):
    item_copied = Signal(object)  # ParsedItem

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._last = ""
        self._enabled = False
        self._timer = QTimer(self)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._poll_klipper)
        self._klipper = None
        self.backend = "none"
        if QDBusInterface is not None:
            iface = QDBusInterface("org.kde.klipper", "/klipper", "org.kde.klipper.klipper", QDBusConnection.sessionBus())
            if iface.isValid():
                self._klipper = iface
                self.backend = "KDE Klipper (works while the game is focused)"
        if self._klipper is None:
            is_wayland = os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))
            if sys.platform in ("win32", "darwin") or not is_wayland:
                self.backend = "Qt clipboard polling (works while the game is focused)"
            else:
                self.backend = "Qt clipboard (Wayland non-KDE: works while window is focused)"

    def set_enabled(self, enabled: bool) -> None:
        if enabled == self._enabled:
            return
        self._enabled = enabled
        cb = QGuiApplication.clipboard()
        if enabled:
            self._last = self._read()  # don't re-trigger on whatever is already copied
            if self._klipper is not None:
                self._timer.start()
            else:
                cb.dataChanged.connect(self._on_qt_clipboard)
                self._timer.start()
        else:
            self._timer.stop()
            try:
                cb.dataChanged.disconnect(self._on_qt_clipboard)
            except (RuntimeError, TypeError):
                pass

    def _read(self) -> str:
        if self._klipper is not None:
            reply = self._klipper.call("getClipboardContents")
            args = reply.arguments()
            return str(args[0]) if args else ""
        return QGuiApplication.clipboard().text()

    def _handle(self, text: str) -> None:
        if not text or text == self._last:
            return
        self._last = text
        parsed = parse_item_text(text)
        if parsed:
            self.item_copied.emit(parsed)

    def _poll_klipper(self) -> None:
        self._handle(self._read())

    def _on_qt_clipboard(self) -> None:
        self._handle(QGuiApplication.clipboard().text())
