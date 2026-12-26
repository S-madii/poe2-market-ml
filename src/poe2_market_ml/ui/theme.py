"""Design system for the PoE 2 Market Advisor (0.8.0).

The look is the Ryuvaak Gear Plan page: a dark brown/black ledger with
gold, Cinzel display type over Spectral serif body, sharp square corners,
hairline rules, and colour-coded status pills. One palette, one type
scale, one spacing scale, one card/button treatment. Nothing here sets a
fixed height on a control: controls size to their content, so text is
never clipped vertically.

Palette (from the gear-plan page):
* Ground #0c0906, second ground #120d08, panel #17110b, panel 2 #1e1610,
  panel 3 #241a11 (the hero card), hairline #3a2c1b.
* Text #ede1c9 (cream), muted #b3a284, faint #85765e.
* Gold #c9a45c, bright gold #e9cb84, dim gold #8a7142.
* Status: Done green #8fbf6f, To do amber #e0b45c, Unresolved orange #e07a52.
  Gains use the same green, losses the same orange-red, always paired
  with a word or sign (+/-), never colour alone.
* Blue #7fb0d6 stays for the second price source line only.

Type: Cinzel (500/600/700) for headings, labels, numbers, prices and
pills; Spectral (400/500/600) for body copy, Georgia as fallback. The
fonts are bundled in ui/assets/fonts (OFL, loaded with QFontDatabase at
startup) so the app never depends on Google Fonts at runtime. Base body
is 15px: the page uses 17px, but 17px in the dense Advisor table leaves
three rows visible at the 1000x600 minimum window; 15px keeps the serif
look and the table usable. Detail-panel body copy is 17px.

Spacing: 28px window margins, 22px panel padding, 12px gaps between
cards, 34px between sections where the layout allows. Table rows are
tall (~56px) with hairline rules.

Rules:
* One subject per screen. The Advisor table is the subject; everything
  else is quiet chrome around it.
* Plain language, one short paragraph at most. No marketing copy, no
  invented claims, no "AI" decoration.
* One accent only: gold. Green/amber/orange are reserved for status and
  price direction.
* Square corners everywhere: no border-radius on any control. Cards get
  a 1px hairline border and a subtle vertical gradient, with a dim-gold
  top edge; the hero card (the detail panel) gets a gold-dim border and
  a lighter gradient, and is the one emphasised element per view.
* One primary action per view: a solid gold gradient button, dark brown
  text, Cinzel bold. Everything else is a quiet outline button.
* A card never carries a tooltip that looks like a floating box. Facts
  that do not fit in a card go in the status bar.
"""
from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)

# Chevron images for spin-box / combo-box arrows. QSS url() paths are
# resolved against the working directory, not this file, so they must
# be absolute. The SVGs ship in the package (pyproject package-data
# and the PyInstaller spec both include ui/assets), so __file__ finds
# them in a source checkout and in the packaged bundle alike.
_ASSETS = Path(__file__).resolve().parent / "assets"
_CHEVRON_UP = (_ASSETS / "chevron-up-gold.svg").as_posix()
_CHEVRON_DOWN = (_ASSETS / "chevron-down-gold.svg").as_posix()

# Bundled fonts (OFL). Cinzel ships as static instances pinned from the
# variable font with fontTools (wght 500/600/700): Qt does not apply a
# weight to the variable file, so bold headings rendered at regular
# weight until the instances were pinned. Spectral ships as static
# Regular/Medium/Bold. Loaded at startup by load_fonts(); if a file is
# missing the app falls back to Georgia/serif and logs, never crashing.
_FONTS = _ASSETS / "fonts"
_FONT_FILES = (
    "Cinzel-Medium.ttf",
    "Cinzel-SemiBold.ttf",
    "Cinzel-Bold.ttf",
    "Spectral-Regular.ttf",
    "Spectral-Medium.ttf",
    "Spectral-Bold.ttf",
)

_fonts_loaded = False


def load_fonts() -> bool:
    """Register the bundled Cinzel/Spectral files with Qt.

    Safe to call before a QApplication exists (returns False then) and
    safe to call twice. Returns True when both families are available.
    """
    global _fonts_loaded
    if _fonts_loaded:
        return True
    try:
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QApplication

        if QApplication.instance() is None:
            return False
        for name in _FONT_FILES:
            path = _FONTS / name
            if not path.exists():
                log.warning("bundled font missing: %s", path)
                continue
            if QFontDatabase.addApplicationFont(str(path)) < 0:
                log.warning("could not load bundled font: %s", path)
        fams = QFontDatabase.families()
        _fonts_loaded = "Cinzel" in fams and "Spectral" in fams
        if not _fonts_loaded:
            log.warning("bundled fonts did not register; using serif fallback")
        return _fonts_loaded
    except Exception:
        log.exception("bundled font load failed; using serif fallback")
        return False


# Palette — dark warm brown, gold accent (gear-plan tokens).
BG = "#0c0906"          # page ground
BG2 = "#120d08"         # second ground
SURFACE = "#120d08"     # tab pane / table ground
CARD = "#17110b"        # card fill, one step up from the ground
CARD2 = "#1e1610"       # card gradient top
CARD3 = "#241a11"       # hero card gradient top
CARD_EDGE = "#3a2c1b"   # card border / hairline
FIELD = "#1e1610"       # input fill
FIELD_EDGE = "#3a2c1b"
TEXT = "#ede1c9"        # primary text — cream
MUTED = "#b3a284"       # secondary text
FAINT = "#85765e"       # only for non-essential meta, never body copy
INK = "#0c0906"         # dark header band
GOLD = "#c9a45c"        # the one accent
GOLD_BRIGHT = "#e9cb84"
GOLD_TEXT = "#e9cb84"   # gold used as text on dark grounds
GOLD_DIM = "#8a7142"
GOLD_DARK = "#8a7142"
GREEN = "#8fbf6f"       # Done / gains
AMBER = "#e0b45c"       # To do
ORANGE = "#e07a52"      # Unresolved / losses
RED = "#e07a52"         # losses (same orange-red as Unresolved)
BLUE = "#7fb0d6"

# Backwards-compatible names used by widgets.py / main.py.
GREEN_HEX = GREEN
RED_HEX = RED

SERIF = '"Spectral", Georgia, "Times New Roman", serif'
DISPLAY = '"Cinzel", Georgia, "Palatino Linotype", serif'

THEME = f"""
* {{ font-family: {SERIF}; font-size: 15px; }}
QMainWindow, QWidget {{ background-color: {BG}; color: {TEXT}; }}
QLabel, QCheckBox {{ background: transparent; }}
QWidget#Transparent {{ background: transparent; }}
QFrame#Card {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {CARD2}, stop:1 {CARD}); border: 1px solid {CARD_EDGE}; border-top: 1px solid {GOLD_DIM}; border-radius: 0px; }}
QFrame#HeroCard {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {CARD3}, stop:1 {CARD}); border: 1px solid {GOLD_DIM}; border-radius: 0px; }}
QFrame#UpdateBanner {{ background-color: {CARD}; border: 1px solid {CARD_EDGE}; border-left: 3px solid {GOLD}; border-radius: 0px; }}
QFrame#HeaderBar {{ background-color: {INK}; border: 1px solid {INK}; border-radius: 0px; }}
QLabel#Title {{ color: {GOLD_BRIGHT}; font-family: {DISPLAY}; font-size: 20px; font-weight: 700; }}
QLabel#Subtle {{ color: {MUTED}; }}
QLabel#CardLabel {{ color: {MUTED}; font-family: {DISPLAY}; font-size: 11px; font-weight: 600; }}
QLabel#CardValue {{ color: {TEXT}; font-family: {DISPLAY}; font-size: 18px; font-weight: 700; }}
QLabel#CardSub {{ color: {MUTED}; font-size: 13px; font-weight: 600; }}
QLabel#Small {{ color: {TEXT}; font-size: 13px; }}
QLabel#Section {{ color: {GOLD_BRIGHT}; font-family: {DISPLAY}; font-size: 13px; font-weight: 600; }}
QLabel#Big {{ color: {GOLD_BRIGHT}; font-family: {DISPLAY}; font-size: 32px; font-weight: 700; }}
QLabel#Banner {{ color: {TEXT}; font-size: 15px; }}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit {{
    background-color: {FIELD}; border: 1px solid {FIELD_EDGE}; border-radius: 0px; padding: 6px 12px; color: {TEXT};
    selection-background-color: #6b5418; min-height: 32px;
}}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover, QPlainTextEdit:hover {{ border: 1px solid #6b5c3a; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus, QPlainTextEdit:focus {{ border: 1px solid {GOLD}; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 20px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: 18px; border: none; border-left: 1px solid {FIELD_EDGE}; background: #2a241a;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: #3a2f22; }}
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{ background: #4a3d28; }}
/* The arrows themselves. Styling ::up-button/::down-button without
   an ::up-arrow/::down-arrow image removes the native arrows, which
   left blank dark bars in the stash Qty/Keep columns (0.7.1). The
   chevron SVGs existed in ui/assets but nothing referenced them. */
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{_CHEVRON_UP}"); width: 10px; height: 8px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{_CHEVRON_DOWN}"); width: 10px; height: 8px;
}}
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled,
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {{ opacity: 0.35; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{_CHEVRON_DOWN}"); width: 10px; height: 8px; }}
QComboBox QAbstractItemView {{
    background-color: {FIELD}; border: 1px solid {FIELD_EDGE}; selection-background-color: #6b5418; outline: 0;
}}
QPushButton {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ecd28f, stop:1 {GOLD}); color: #1a1208;
    font-family: {DISPLAY}; font-size: 15px; font-weight: 700; border: 1px solid {GOLD_BRIGHT}; border-radius: 0px; padding: 8px 16px; min-height: 44px;
}}
QPushButton:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #f2dda0, stop:1 #d9b23a); }}
QPushButton:pressed {{ background: #a8861f; }}
QPushButton:disabled {{ background: #3a2f22; color: #8f8468; border: 1px solid #3a2f22; }}
QPushButton:focus {{ outline: none; }}
QPushButton#Ghost {{ background-color: rgba(201, 164, 92, 0.08); color: {GOLD_BRIGHT}; border: 1px solid {GOLD_DIM}; font-weight: 600; }}
QPushButton#Ghost:hover {{ border: 1px solid {GOLD}; color: {GOLD_BRIGHT}; background-color: rgba(201, 164, 92, 0.16); }}
QPushButton#Ghost:disabled {{ background-color: {SURFACE}; color: {FAINT}; border: 1px solid {CARD_EDGE}; }}
QPushButton#Danger {{ background: #4a2320; color: #f0b0a6; border: 1px solid #4a2320; }}
QPushButton#Danger:hover {{ background: #5c2b26; }}
QTabWidget::pane {{ border: 1px solid {CARD_EDGE}; border-radius: 0px; top: -1px; background: {SURFACE}; }}
QTabBar::tab {{
    background: {SURFACE}; color: {MUTED}; padding: 10px 18px; border: 1px solid {CARD_EDGE}; border-bottom: none;
    border-radius: 0px; margin-right: 3px; font-family: {DISPLAY}; font-size: 13px; font-weight: 600;
}}
QTabBar::tab:selected {{ background: {INK}; color: {GOLD_BRIGHT}; border-color: {INK}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTableView {{
    background-color: {SURFACE}; alternate-background-color: #17110b; gridline-color: transparent;
    border: 1px solid {CARD_EDGE}; border-radius: 0px; selection-background-color: #6b5418; selection-color: {TEXT};
}}
QTableView::item {{ padding: 4px; border-bottom: 1px solid #2e251a; }}
QTableView::item:hover {{ background-color: #2a2115; }}
QTableView::item:selected {{ background-color: #6b5418; color: {TEXT}; }}
QTableView QTableCornerButton::section {{ background-color: {SURFACE}; border: none; }}
QHeaderView::section {{
    background-color: {SURFACE}; color: {GOLD_BRIGHT}; font-family: {DISPLAY}; font-size: 12px; font-weight: 600; padding: 8px 6px; border: none;
    border-bottom: 1px solid {CARD_EDGE};
    /* 0.9.1: a visible divider between sections, so the user can see
       where one column ends and the next begins — and where to grab
       to resize. The ResizeGripHeader widens the grab zone to 8px
       around the divider; the hover state marks the divider itself. */
    border-right: 1px solid {CARD_EDGE};
}}
QHeaderView::section:hover {{ background-color: #241a11; border-right: 1px solid {GOLD_DIM}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #4a3d28; border-radius: 0px; min-height: 30px; }}
QScrollBar::handle:horizontal {{ background: #4a3d28; border-radius: 0px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: #6b5c3a; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #6b5c3a; border-radius: 0px; background: {FIELD}; }}
QCheckBox::indicator:hover {{ border: 1px solid {GOLD}; }}
QCheckBox::indicator:checked {{ background: {GOLD}; border: 1px solid {GOLD}; }}
QStatusBar {{ color: {MUTED}; }}
QToolTip {{ background-color: {CARD}; color: {TEXT}; border: 1px solid {GOLD}; padding: 6px; }}
QSplitter::handle {{ background: {SURFACE}; width: 6px; }}
QSplitter::handle:hover {{ background: {CARD_EDGE}; }}
"""
