"""App-menu launcher and login autostart (freedesktop .desktop files).

Linux-only: .desktop files do not exist on Windows, so every function
here is a no-op there (checked at call time via sys.platform, so the
app never writes ~/.local/share/applications on a Windows machine or
claims the app is in a menu it is not in). save_icon() still works
everywhere — the icon file is just a PNG in the home cache folder.
"""
from __future__ import annotations

import sys
from pathlib import Path

from poe2_market_ml.data.storage import APP_DIR, CACHE_DIR

APP_ID = "poe2-market-advisor"
MENU_FILE = Path.home() / ".local" / "share" / "applications" / f"{APP_ID}.desktop"
AUTOSTART_FILE = Path.home() / ".config" / "autostart" / f"{APP_ID}.desktop"
# Home cache folder, not the install folder: save_icon() runs as a
# normal user and the packaged install is root-owned.
ICON_FILE = CACHE_DIR / "app_icon.png"

WINDOWS_NOTE = ("Application-menu and login autostart are Linux-only "
                "(.desktop files). On Windows, run poe2-market-advisor.exe "
                "directly or pin it to Start.")


def is_supported() -> bool:
    """True when .desktop menu/autostart entries make sense here."""
    return sys.platform != "win32"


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
    if not is_supported():
        return False
    return MENU_FILE.exists()


def install_menu() -> str:
    if not is_supported():
        return WINDOWS_NOTE
    MENU_FILE.parent.mkdir(parents=True, exist_ok=True)
    MENU_FILE.write_text(_entry())
    return f"Added to the application menu ({MENU_FILE})"


def autostart_enabled() -> bool:
    if not is_supported():
        return False
    return AUTOSTART_FILE.exists()


def set_autostart(enabled: bool) -> None:
    if not is_supported():
        return
    if enabled:
        AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART_FILE.write_text(_entry("--tray") + "X-GNOME-Autostart-enabled=true\n")
    else:
        AUTOSTART_FILE.unlink(missing_ok=True)
