"""App-menu launcher and login autostart (freedesktop .desktop files)."""
from __future__ import annotations

import sys
from pathlib import Path

from poe2_market_ml.data.storage import APP_DIR

APP_ID = "poe2-market-advisor"
MENU_FILE = Path.home() / ".local" / "share" / "applications" / f"{APP_ID}.desktop"
AUTOSTART_FILE = Path.home() / ".config" / "autostart" / f"{APP_ID}.desktop"
ICON_FILE = APP_DIR / "cache" / "app_icon.png"


def _entry(extra_args: str = "") -> str:
    # Exec/Path are quoted: an APP_DIR containing spaces must not split the
    # command (REVIEW M12).
    return (
        "[Desktop Entry]\nType=Application\nName=PoE 2 Market Advisor\n"
        "Comment=poe.ninja prices, sell planner and Ctrl+C price check for Path of Exile 2\n"
        f'Exec="{APP_DIR / "run.sh"}" {extra_args}\n'.rstrip() + "\n"
        f"Path={APP_DIR}\nIcon={ICON_FILE}\nTerminal=false\nCategories=Game;Utility;\n"
        "StartupWMClass=poe2-market-advisor\n"
    )


def save_icon(pixmap) -> None:
    ICON_FILE.parent.mkdir(parents=True, exist_ok=True)
    pixmap.save(str(ICON_FILE), "PNG")


def menu_installed() -> bool:
    return MENU_FILE.exists()


def install_menu() -> str:
    MENU_FILE.parent.mkdir(parents=True, exist_ok=True)
    MENU_FILE.write_text(_entry())
    return f"Added to the application menu ({MENU_FILE})"


def autostart_enabled() -> bool:
    return AUTOSTART_FILE.exists()


def set_autostart(enabled: bool) -> None:
    if enabled:
        AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART_FILE.write_text(_entry("--tray") + "X-GNOME-Autostart-enabled=true\n")
    else:
        AUTOSTART_FILE.unlink(missing_ok=True)
