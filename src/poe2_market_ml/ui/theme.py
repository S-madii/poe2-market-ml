"""Design system for the PoE 2 Market Advisor (0.7.0).

Dark ledger: a near-black warm brown ground, near-black cards with a
thin gold top border, gold as the one accent, white text. Gains are
muted teal-green, losses muted red. Separation comes from borders and
background contrast, not shadows or elevation — the window must stay
fast and fit the screen.

One palette, one type scale, one spacing scale, one card/table/button
treatment. Nothing here sets a fixed height on a control: controls size
to their content, so text is never clipped vertically.

Palette:
* Ground #14100c, tab pane #1b1510, card #221a12, card edge #3a2f22.
* Field #262017, field edge #4a3d28. Header band #100d09.
* Text #f2ead8 (11.9:1 on card), muted #b3a888 (5.6:1 on card).
* Gold #c9a227, gold text #e3c25a. Green #7ac79a, red #e07a6a,
  blue #7fb0d6.

Type: one sans face for the interface, a serif face only for the app
title (the one display moment). Base text 14px; section labels are
small uppercase micro-labels with wide tracking; card values 17px bold;
nothing below 12px except chart axis labels, which are never the only
copy of a number.

Spacing: 20px window margins, 16px card padding, 12px gaps. Table rows
are tall (~56px) with hairline rules.

Rules:
* One subject per screen. The Advisor table is the subject; everything
  else is quiet chrome around it.
* Plain language, one short paragraph at most. No marketing copy, no
  invented claims, no "AI" decoration.
* One accent only: muted gold. Green/red are reserved for price
  direction, always paired with a word or sign (+/-), never colour alone.
* No emoji as UI icons, no numbered steps, no glow. Buttons are one
  style: gold fill for the one primary action per screen, quiet outline
  for the rest.
* A card never carries a tooltip that looks like a floating box. Facts
  that do not fit in a card go in the status bar.
"""
from __future__ import annotations

from pathlib import Path

# Chevron images for spin-box / combo-box arrows. QSS url() paths are
# resolved against the working directory, not this file, so they must
# be absolute. The SVGs ship in the package (pyproject package-data
# and the PyInstaller spec both include ui/assets), so __file__ finds
# them in a source checkout and in the packaged bundle alike.
_ASSETS = Path(__file__).resolve().parent / "assets"
_CHEVRON_UP = (_ASSETS / "chevron-up-gold.svg").as_posix()
_CHEVRON_DOWN = (_ASSETS / "chevron-down-gold.svg").as_posix()

# Palette — dark warm brown, gold accent.
BG = "#14100c"          # page ground
SURFACE = "#1b1510"     # tab pane / table ground
CARD = "#221a12"        # card fill, one step up from the ground
CARD_EDGE = "#3a2f22"   # card border
FIELD = "#262017"       # input fill
FIELD_EDGE = "#4a3d28"
TEXT = "#f2ead8"        # primary text — 11.9:1 on CARD
MUTED = "#b3a888"       # secondary text — 5.6:1 on CARD
FAINT = "#8f8468"       # only for non-essential meta, never body copy
INK = "#100d09"         # dark header band
GOLD = "#c9a227"        # the one accent
GOLD_TEXT = "#e3c25a"   # gold used as text on dark grounds
GOLD_DARK = "#8a6d1c"
GREEN = "#7ac79a"       # muted teal-green for gains
RED = "#e07a6a"         # muted brick red for losses
BLUE = "#7fb0d6"

# Backwards-compatible names used by widgets.py / main.py.
GREEN_HEX = GREEN
RED_HEX = RED

THEME = f"""
* {{ font-family: "Segoe UI", "SF Pro Text", "Helvetica Neue", "Noto Sans", "Cantarell", "Ubuntu", sans-serif;
     font-size: 14px; }}
QMainWindow, QWidget {{ background-color: {BG}; color: {TEXT}; }}
QLabel, QCheckBox {{ background: transparent; }}
QWidget#Transparent {{ background: transparent; }}
QFrame#Card {{ background-color: {CARD}; border: 1px solid {CARD_EDGE}; border-top: 2px solid {GOLD}; border-radius: 6px; }}
QFrame#UpdateBanner {{ background-color: {CARD}; border: 1px solid {CARD_EDGE}; border-left: 3px solid {GOLD}; border-radius: 6px; }}
QFrame#HeaderBar {{ background-color: {INK}; border: 1px solid {INK}; border-radius: 6px; }}
QLabel#Title {{ color: #e3c25a; font-family: Georgia, "Palatino Linotype", serif; font-size: 18px; font-weight: 700; }}
QLabel#Subtle {{ color: {MUTED}; }}
QLabel#CardLabel {{ color: {MUTED}; font-size: 11px; font-weight: 700; }}
QLabel#CardValue {{ color: {TEXT}; font-size: 17px; font-weight: 700; }}
QLabel#CardSub {{ color: {MUTED}; font-size: 12px; font-weight: 700; }}
QLabel#Small {{ color: {TEXT}; font-size: 12px; }}
QLabel#Section {{ color: {GOLD_TEXT}; font-size: 12px; font-weight: 700; }}
QLabel#Big {{ color: {TEXT}; font-size: 28px; font-weight: 700; }}
QLabel#Banner {{ color: {TEXT}; font-size: 14px; }}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit {{
    background-color: {FIELD}; border: 1px solid {FIELD_EDGE}; border-radius: 6px; padding: 6px 12px; color: {TEXT};
    selection-background-color: #6b5418; min-height: 32px;
}}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover, QPlainTextEdit:hover {{ border: 1px solid #6b5c3a; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus, QPlainTextEdit:focus {{ border: 1px solid {GOLD}; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 20px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: 18px; border: none; border-left: 1px solid {FIELD_EDGE}; background: #2a241a;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 6px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 6px; }}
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
    background-color: {GOLD}; color: #171204; font-weight: 700; border: none; border-radius: 6px; padding: 8px 16px;
}}
QPushButton:hover {{ background-color: #d9b23a; }}
QPushButton:pressed {{ background-color: #a8861f; }}
QPushButton:disabled {{ background-color: #3a2f22; color: #8f8468; }}
QPushButton:focus {{ outline: none; }}
QPushButton#Ghost {{ background-color: {CARD}; color: {TEXT}; border: 1px solid {FIELD_EDGE}; font-weight: 600; }}
QPushButton#Ghost:hover {{ border: 1px solid {GOLD}; color: {GOLD_TEXT}; }}
QPushButton#Ghost:disabled {{ background-color: {SURFACE}; color: #8f8468; border: 1px solid {CARD_EDGE}; }}
QPushButton#Danger {{ background-color: #4a2320; color: #f0b0a6; }}
QPushButton#Danger:hover {{ background-color: #5c2b26; }}
QTabWidget::pane {{ border: 1px solid {CARD_EDGE}; border-radius: 6px; top: -1px; background: {SURFACE}; }}
QTabBar::tab {{
    background: {SURFACE}; color: {MUTED}; padding: 10px 18px; border: 1px solid {CARD_EDGE}; border-bottom: none;
    border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 3px; font-weight: 600;
}}
QTabBar::tab:selected {{ background: {INK}; color: #e3c25a; border-color: {INK}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTableView {{
    background-color: {SURFACE}; alternate-background-color: #201910; gridline-color: transparent;
    border: 1px solid {CARD_EDGE}; border-radius: 6px; selection-background-color: #6b5418; selection-color: {TEXT};
}}
QTableView::item {{ padding: 4px; border-bottom: 1px solid #2e251a; }}
QTableView::item:hover {{ background-color: #2a2115; }}
QTableView::item:selected {{ background-color: #6b5418; color: {TEXT}; }}
QTableView QTableCornerButton::section {{ background-color: {SURFACE}; border: none; }}
QHeaderView::section {{
    background-color: {SURFACE}; color: {GOLD_TEXT}; font-weight: 700; padding: 8px 6px; border: none;
    border-bottom: 1px solid {CARD_EDGE};
}}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #4a3d28; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:horizontal {{ background: #4a3d28; border-radius: 3px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: #6b5c3a; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #6b5c3a; border-radius: 4px; background: {FIELD}; }}
QCheckBox::indicator:hover {{ border: 1px solid {GOLD}; }}
QCheckBox::indicator:checked {{ background: {GOLD}; border: 1px solid {GOLD}; }}
QStatusBar {{ color: {MUTED}; }}
QToolTip {{ background-color: {CARD}; color: {TEXT}; border: 1px solid {GOLD}; padding: 6px; }}
QSplitter::handle {{ background: {SURFACE}; width: 6px; }}
QSplitter::handle:hover {{ background: {CARD_EDGE}; }}
"""
