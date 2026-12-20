"""Design system for the PoE 2 Market Advisor (0.3.0).

Adapted from the taste-skill principles to a Qt desktop app — this is not
a web page, so the rules are translated, not copied:

* One subject per screen. The Advisor table is the subject; everything
  else is quiet chrome around it.
* Plain language, one short paragraph at most. No marketing copy, no
  invented claims, no “AI” decoration.
* Warm dark ground taken from the game world (charcoal with a warm cast),
  not preset purple or neon. One accent only: muted gold. Green/red are
  reserved for price direction, and always paired with a word or sign
  (+/−), never colour alone.
* Generous, consistent air: 20px window margins, 16px card padding,
  12px gaps. Rows separated by space, not hairlines.
* Type: one sans face for the interface, a serif face only for the
  app title (the one display moment). Base text 14px; labels 12px at
  full contrast (≥ 4.5:1); nothing below 12px except chart axis labels,
  which are never the only copy of a number.
* No emoji as UI icons, no uppercase mono labels, no numbered steps,
  no glow, no card trios. Buttons are one style: gold fill for the one
  primary action per screen, quiet outline for the rest.
"""
from __future__ import annotations

# Palette — warm charcoal, muted gold, restrained direction colours.
BG = "#100e0b"          # page ground
SURFACE = "#171410"     # tab pane / table ground
CARD = "#1d1913"        # card fill, one step up from the ground
CARD_EDGE = "#322a1e"   # card border
FIELD = "#221d15"       # input fill
FIELD_EDGE = "#453a28"
TEXT = "#ece5d3"        # primary text
MUTED = "#b3a888"       # secondary text — 4.6:1 on CARD, 5.4:1 on BG
FAINT = "#8f8468"       # only for non-essential meta, never body copy
GOLD = "#c9a227"        # the one accent
GOLD_TEXT = "#e3c25a"   # gold used as text on dark grounds
GOLD_DARK = "#8a6d1c"
GREEN = "#7ac79a"
RED = "#e07a6a"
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
QFrame#Card {{ background-color: {CARD}; border: 1px solid {CARD_EDGE}; border-radius: 12px; }}
QFrame#HeaderBar {{ background-color: {SURFACE}; border: 1px solid {CARD_EDGE}; border-radius: 12px; }}
QLabel#Title {{ color: {GOLD_TEXT}; font-family: Georgia, "Palatino Linotype", serif; font-size: 22px; font-weight: 700; }}
QLabel#Subtle {{ color: {MUTED}; }}
QLabel#CardLabel {{ color: {MUTED}; font-size: 12px; font-weight: 600; }}
QLabel#CardValue {{ color: #f6ead0; font-size: 17px; font-weight: 700; }}
QLabel#Section {{ color: {GOLD_TEXT}; font-size: 15px; font-weight: 700; }}
QLabel#Big {{ color: #f8e5b5; font-size: 28px; font-weight: 700; }}
QLabel#Banner {{ color: {TEXT}; font-size: 14px; }}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{
    background-color: {FIELD}; border: 1px solid {FIELD_EDGE}; border-radius: 6px; padding: 6px 9px; color: {TEXT};
    selection-background-color: #6b5418;
}}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {{ border: 1px solid #6b5c3a; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{ border: 1px solid {GOLD}; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 20px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: 18px; border: none; border-left: 1px solid {FIELD_EDGE}; background: #2a241a;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 6px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 6px; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: #38301f; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background-color: {FIELD}; border: 1px solid {FIELD_EDGE}; selection-background-color: #3a2f12; outline: 0;
}}
QPushButton {{
    background-color: {GOLD}; color: #171204; font-weight: 700; border: none; border-radius: 6px; padding: 8px 16px;
}}
QPushButton:hover {{ background-color: #d9b23a; }}
QPushButton:pressed {{ background-color: #a8861f; }}
QPushButton:disabled {{ background-color: #3d382c; color: #8f8468; }}
QPushButton:focus {{ outline: none; }}
QPushButton#Ghost {{ background-color: #26211a; color: {TEXT}; border: 1px solid {FIELD_EDGE}; font-weight: 600; }}
QPushButton#Ghost:hover {{ border: 1px solid {GOLD}; color: {GOLD_TEXT}; }}
QPushButton#Ghost:disabled {{ background-color: #1b1812; color: #6e654f; border: 1px solid {CARD_EDGE}; }}
QPushButton#Danger {{ background-color: #3a1d1d; color: #ff9b9b; }}
QPushButton#Danger:hover {{ background-color: #5a2626; }}
QTabWidget::pane {{ border: 1px solid {CARD_EDGE}; border-radius: 12px; top: -1px; background: {SURFACE}; }}
QTabBar::tab {{
    background: {CARD}; color: {MUTED}; padding: 10px 18px; border: 1px solid {CARD_EDGE}; border-bottom: none;
    border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 3px; font-weight: 600;
}}
QTabBar::tab:selected {{ background: {SURFACE}; color: {GOLD_TEXT}; }}
QTabBar::tab:hover {{ color: #f3e6c8; }}
QTableView {{
    background-color: {SURFACE}; alternate-background-color: #1b1712; gridline-color: transparent;
    border: 1px solid {CARD_EDGE}; border-radius: 8px; selection-background-color: #33290f; selection-color: #fbe9bd;
}}
QTableView::item {{ padding: 4px; }}
QTableView::item:hover {{ background-color: #211c14; }}
QTableView::item:selected {{ background-color: #33290f; color: #fbe9bd; }}
QTableView QTableCornerButton::section {{ background-color: #1e1a13; border: none; }}
QHeaderView::section {{
    background-color: #1e1a13; color: {GOLD_TEXT}; font-weight: 700; padding: 8px 6px; border: none;
    border-bottom: 1px solid #3a3222;
}}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #453a28; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:horizontal {{ background: #453a28; border-radius: 3px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: #5c4f36; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #5c4f36; border-radius: 4px; background: {FIELD}; }}
QCheckBox::indicator:hover {{ border: 1px solid {GOLD}; }}
QCheckBox::indicator:checked {{ background: {GOLD}; border: 1px solid {GOLD}; }}
QStatusBar {{ color: {MUTED}; }}
QToolTip {{ background-color: #26211a; color: #f3e6c8; border: 1px solid {GOLD}; padding: 6px; }}
QSplitter::handle {{ background: {SURFACE}; width: 6px; }}
QSplitter::handle:hover {{ background: {CARD_EDGE}; }}
"""
