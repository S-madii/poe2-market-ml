"""Design system for the PoE 2 Market Advisor (0.6.0).

Parchment ledger: a pale warm paper ground, off-white cards with thin
warm-grey borders, a near-black warm-brown header, and muted antique
gold as the one accent. Gains are muted teal-green, losses muted brick
red. Separation comes from borders and background contrast, not shadows
or elevation — the window must stay fast and fit the screen.

Rules carried over from the 0.3.0 system:
* One subject per screen. The Advisor table is the subject; everything
  else is quiet chrome around it.
* Plain language, one short paragraph at most. No marketing copy, no
  invented claims, no "AI" decoration.
* One accent only: muted gold. Green/red are reserved for price
  direction, always paired with a word or sign (+/-), never colour alone.
* Generous, consistent air: 20px window margins, 16px card padding,
  12px gaps. Table rows are tall (~56px) with hairline rules.
* Type: one sans face for the interface, a serif face only for the
  app title (the one display moment). Base text 14px; section labels
  are small uppercase micro-labels with wide tracking; nothing below
  12px except chart axis labels, which are never the only copy of a
  number.
* No emoji as UI icons, no numbered steps, no glow, no card trios.
  Buttons are one style: gold fill for the one primary action per
  screen, quiet outline for the rest.
"""
from __future__ import annotations

# Palette — parchment paper, warm brown ink, antique gold.
BG = "#f3efe6"          # page ground
SURFACE = "#faf7ef"     # tab pane / table ground
CARD = "#fffdf7"        # card fill, one step up from the ground
CARD_EDGE = "#ddd5c2"   # card border
FIELD = "#fffdf7"       # input fill
FIELD_EDGE = "#c9bfa4"
TEXT = "#221c12"        # primary text — 13.5:1 on CARD
MUTED = "#6d6250"       # secondary text — 5.0:1 on CARD
FAINT = "#8a7f6a"       # only for non-essential meta, never body copy
INK = "#221c12"         # dark brown header band
GOLD = "#c9a227"        # the one accent
GOLD_TEXT = "#8a6d1c"   # gold used as text on light grounds
GOLD_DARK = "#8a6d1c"
GREEN = "#2e7d54"       # muted teal-green for gains
RED = "#b44434"         # muted brick red for losses
BLUE = "#4a6fa5"

# Backwards-compatible names used by widgets.py / main.py.
GREEN_HEX = GREEN
RED_HEX = RED

THEME = f"""
* {{ font-family: "Segoe UI", "SF Pro Text", "Helvetica Neue", "Noto Sans", "Cantarell", "Ubuntu", sans-serif;
     font-size: 14px; }}
QMainWindow, QWidget {{ background-color: {BG}; color: {TEXT}; }}
QLabel, QCheckBox {{ background: transparent; }}
QWidget#Transparent {{ background: transparent; }}
QFrame#Card {{ background-color: {CARD}; border: 1px solid {CARD_EDGE}; border-radius: 6px; }}
QFrame#HeaderBar {{ background-color: {INK}; border: 1px solid {INK}; border-radius: 6px; }}
QLabel#Title {{ color: #e3c25a; font-family: Georgia, "Palatino Linotype", serif; font-size: 22px; font-weight: 700; }}
QLabel#Subtle {{ color: {MUTED}; }}
QLabel#CardLabel {{ color: {MUTED}; font-size: 11px; font-weight: 700; }}
QLabel#CardValue {{ color: {TEXT}; font-size: 17px; font-weight: 700; }}
QLabel#Section {{ color: {GOLD_TEXT}; font-size: 12px; font-weight: 700; }}
QLabel#Big {{ color: {TEXT}; font-size: 28px; font-weight: 700; }}
QLabel#Banner {{ color: {TEXT}; font-size: 14px; }}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{
    background-color: {FIELD}; border: 1px solid {FIELD_EDGE}; border-radius: 14px; padding: 6px 12px; color: {TEXT};
    selection-background-color: #f3e6bd;
}}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {{ border: 1px solid #a89a72; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{ border: 1px solid {GOLD}; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 20px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: 18px; border: none; border-left: 1px solid {FIELD_EDGE}; background: #f3efe6;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 14px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 14px; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: #e8e0cc; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background-color: {FIELD}; border: 1px solid {FIELD_EDGE}; selection-background-color: #f3e6bd; outline: 0;
}}
QPushButton {{
    background-color: {GOLD}; color: #171204; font-weight: 700; border: none; border-radius: 14px; padding: 8px 16px;
}}
QPushButton:hover {{ background-color: #d9b23a; }}
QPushButton:pressed {{ background-color: #a8861f; }}
QPushButton:disabled {{ background-color: #ddd5c2; color: #8a7f6a; }}
QPushButton:focus {{ outline: none; }}
QPushButton#Ghost {{ background-color: {CARD}; color: {TEXT}; border: 1px solid {FIELD_EDGE}; font-weight: 600; }}
QPushButton#Ghost:hover {{ border: 1px solid {GOLD}; color: {GOLD_TEXT}; }}
QPushButton#Ghost:disabled {{ background-color: #f3efe6; color: #8a7f6a; border: 1px solid {CARD_EDGE}; }}
QPushButton#Danger {{ background-color: #f3d9d3; color: #8a2f22; }}
QPushButton#Danger:hover {{ background-color: #e8c4bb; }}
QTabWidget::pane {{ border: 1px solid {CARD_EDGE}; border-radius: 6px; top: -1px; background: {SURFACE}; }}
QTabBar::tab {{
    background: {SURFACE}; color: {MUTED}; padding: 10px 18px; border: 1px solid {CARD_EDGE}; border-bottom: none;
    border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 3px; font-weight: 600;
}}
QTabBar::tab:selected {{ background: {INK}; color: #e3c25a; border-color: {INK}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTableView {{
    background-color: {SURFACE}; alternate-background-color: #f6f1e3; gridline-color: transparent;
    border: 1px solid {CARD_EDGE}; border-radius: 6px; selection-background-color: #f3e6bd; selection-color: {TEXT};
}}
QTableView::item {{ padding: 4px; border-bottom: 1px solid #e8e0cc; }}
QTableView::item:hover {{ background-color: #f1ebda; }}
QTableView::item:selected {{ background-color: #f3e6bd; color: {TEXT}; }}
QTableView QTableCornerButton::section {{ background-color: {SURFACE}; border: none; }}
QHeaderView::section {{
    background-color: {SURFACE}; color: {GOLD_TEXT}; font-weight: 700; padding: 8px 6px; border: none;
    border-bottom: 1px solid {CARD_EDGE};
}}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #c9bfa4; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:horizontal {{ background: #c9bfa4; border-radius: 3px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: #a89a72; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #a89a72; border-radius: 4px; background: {FIELD}; }}
QCheckBox::indicator:hover {{ border: 1px solid {GOLD}; }}
QCheckBox::indicator:checked {{ background: {GOLD}; border: 1px solid {GOLD}; }}
QStatusBar {{ color: {MUTED}; }}
QToolTip {{ background-color: {CARD}; color: {TEXT}; border: 1px solid {GOLD}; padding: 6px; }}
QSplitter::handle {{ background: {SURFACE}; width: 6px; }}
QSplitter::handle:hover {{ background: {CARD_EDGE}; }}
"""
