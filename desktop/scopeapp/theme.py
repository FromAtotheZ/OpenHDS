"""The look of the mockups: colours, fonts, icons and the application style sheet.

Colours are the mockups' exact values (analysis/mockups/app). The mockups ask for Inter and
JetBrains Mono; where those are not installed the nearest fonts that are take their place (Segoe
UI, Cascadia Mono, Consolas).
"""
from PySide6 import QtCore, QtGui, QtSvg

BG, PANEL, RAIL, PLOT, INPUT = "#05080b", "#0d1319", "#0a0f14", "#020406", "#05080b"
LINE, BORDER, BORDER_SOFT = "#1f2933", "#616e7a", "#2c3946"
TEXT, MUTED, DISABLED = "#e8edf2", "#9aa6b2", "#66727e"
BUTTON, SELECT, ROW = "#151d26", "#cfd7df", "#1e2a36"
GREEN, GREEN_INK = "#2bd66b", "#04130a"
RED, RED_BG, RED_INK = "#ff6b6b", "#3b1519", "#ffdede"
CH1, CH2, MATH, TRIGGER = "#F8E400", "#68C4F0", "#e8edf2", "#F87C20"
RDM, RDM_BORDER, RDM_BG, RDM_INK = "#b9a3ff", "#8f7be0", "#1d1838", "#e6dfff"
MARK_BORDER, MARK_BG, BYTE_BORDER, BYTE_BG = "#7b8794", "#161d25", "#3d4a57", "#0b1015"
GRID, GRID_CENTRE, TICK = "#222d38", "#3d4b59", "#55626f"
WARN_BG, DONE_BG = "#1d1012", "#0c1f13"

FAMILY_COLOURS = {"rdm": RDM, "dmx": TEXT, "other": TEXT, "event": TEXT}
STATE_COLOURS = {"ok": GREEN, "bad": RED, "part": MUTED}

_UI_WANTED = ("Inter", "Segoe UI", "Helvetica Neue", "Arial")
_MONO_WANTED = ("JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Courier New")
_families = {}

ICONS = {
    "stop": "M4.5 4.5 H11.5 V11.5 H4.5 Z",
    "run": "M5.5 3.5 L12.5 8 L5.5 12.5 Z",
    "hunt": "M8 2.5 a5.5 5.5 0 1 0 0.01 0 Z M8 6 a2 2 0 1 0 0.01 0 Z",
    "log": "M8 3.5 a4.5 4.5 0 1 0 0.01 0 Z M8 7 a1 1 0 1 0 0.01 0 Z",
    "export": "M8 2.5 V10 M5 7 L8 10 L11 7 M3 13 H13",
    "device": "M4.5 4.5 H11.5 V11.5 H4.5 Z M6.5 2.5 V4.5 M9.5 2.5 V4.5 M6.5 11.5 V13.5 M9.5 11.5 V13.5 "
              "M2.5 6.5 H4.5 M2.5 9.5 H4.5 M11.5 6.5 H13.5 M11.5 9.5 H13.5",
    "compact": "M6 3 V6 H3 M13 6 H10 V3 M10 13 V10 H13 M3 10 H6 V13",
    "expand": "M3 6 V3 H6 M10 3 H13 V6 M13 10 V13 H10 M6 13 H3 V10",
    "right": "M6 3 L11 8 L6 13",
    "left": "M10 3 L5 8 L10 13",
    "down": "M3 6 L8 11 L13 6",
    "minus": "M4 8 H12",
    "plus": "M4 8 H12 M8 4 V12",
    "ok": "M3 8.5 L6.5 12 L13 4.5",
    "bad": "M4 4 L12 12 M12 4 L4 12",
    "part": "M4 8 H12",
    "pin": "M8 10.5 V14 M5 10.5 H11 M6.2 10.5 V4 H9.8 V10.5 M5.4 4 H10.6",
    "label": "M2.5 8.5 V3 H8 L13.5 8.5 L8.5 13.5 Z M5.6 6 h0.01",
    "search": "M7 2.5 a4.5 4.5 0 1 0 0.01 0 Z M10.4 10.4 L13.5 13.5",
    "refresh": "M13 8 a5 5 0 1 1 -1.6 -3.7 M13 2.8 V5 H10.8",
    "picture": "M2.5 3.5 H13.5 V12.5 H2.5 Z M2.5 10.5 L6 7.5 L9 10 L11 8.5 L13.5 10.5",
    "lock": "M4.5 7.5 H11.5 V13 H4.5 Z M6 7.5 V5.5 a2 2 0 0 1 4 0 V7.5",
    "arrow": "M3 8 H13 M9 4 L13 8 L9 12",
    "up": "M3 10 L8 5 L13 10",
    "close": "M4 4 L12 12 M12 4 L4 12",
    "folder": "M2.5 4 H6.5 L8 5.5 H13.5 V12.5 H2.5 Z",
    "warn": "M8 2.5 L14 13 H2 Z M8 6.5 V9.5 M8 11.4 v0.01",
    "busy": "M8 2.5 a5.5 5.5 0 1 1 -5.5 5.5",
}
_pixmaps = {}


def _family(wanted, key):
    if key not in _families:
        have = set(QtGui.QFontDatabase.families())
        _families[key] = next((name for name in wanted if name in have), wanted[-1])
    return _families[key]


def ui_family():
    return _family(_UI_WANTED, "ui")


def mono_family():
    return _family(_MONO_WANTED, "mono")


def _font(family, px, weight, spacing=0.0, italic=False):
    font = QtGui.QFont(family)
    font.setPixelSize(int(round(px)))
    font.setWeight(QtGui.QFont.Weight(int(weight)))
    font.setItalic(italic)
    if spacing:
        font.setLetterSpacing(QtGui.QFont.PercentageSpacing, 100 + spacing * 100)
    return font


def ui_font(px=14, weight=400, spacing=0.0, italic=False):
    return _font(ui_family(), px, weight, spacing, italic)


def mono_font(px=12.5, weight=400, spacing=0.0, italic=False):
    return _font(mono_family(), px, weight, spacing, italic)


def heading_font():
    """The small upper-case section titles: 12 px, semibold, letters a little apart."""
    return ui_font(12, 600, 0.05)


def icon(name, size=14, colour=TEXT, width=1.6):
    """A pixmap of one of the mockups' line icons."""
    ratio = 2
    key = (name, size, colour, width)
    if key not in _pixmaps:
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 16 16">'
               f'<path d="{ICONS[name]}" fill="none" stroke="{colour}" stroke-width="{width}" stroke-linecap="round" '
               f'stroke-linejoin="round"/></svg>')
        pixmap = QtGui.QPixmap(size * ratio, size * ratio)
        pixmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode("ascii"))).render(painter)
        painter.end()
        pixmap.setDevicePixelRatio(ratio)
        _pixmaps[key] = pixmap
    return _pixmaps[key]


def qicon(name, size=14, colour=TEXT, disabled=DISABLED):
    out = QtGui.QIcon()
    out.addPixmap(icon(name, size, colour), QtGui.QIcon.Normal)
    out.addPixmap(icon(name, size, disabled), QtGui.QIcon.Disabled)
    return out


def stylesheet():
    ui, mono = ui_family(), mono_family()
    return f"""
* {{ outline: 0; }}
QWidget {{ color: {TEXT}; }}
QMainWindow, QDialog, #root {{ background: {BG}; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px 6px; }}
QLabel {{ background: transparent; }}

QPushButton {{ border: 1px solid {BORDER}; border-radius: 6px; background: {BUTTON}; color: {TEXT};
    font-size: 14px; font-weight: 500; padding: 0 14px; min-height: 34px; }}
QPushButton:hover {{ border-color: {SELECT}; }}
QPushButton:pressed {{ background: {ROW}; }}
QPushButton:disabled {{ border-color: {BORDER_SOFT}; color: {DISABLED}; }}
QPushButton[kind="primary"] {{ background: {TEXT}; color: {BG}; border-color: {TEXT}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: #ffffff; }}
QPushButton[kind="primary"]:disabled {{ background: {BUTTON}; color: {DISABLED}; border-color: {BORDER_SOFT}; font-weight: 500; }}
QPushButton[kind="small"] {{ min-height: 26px; max-height: 26px; padding: 0 10px; font-size: 13px; }}
QPushButton[kind="tiny"] {{ min-height: 24px; max-height: 24px; padding: 0 10px; font-size: 12.5px; }}
QPushButton[kind="icon"] {{ min-height: 26px; max-height: 26px; padding: 0 7px; }}
QPushButton[kind="chip"] {{ min-height: 24px; max-height: 24px; border-radius: 13px; padding: 0 10px; font-size: 12.5px;
    font-weight: 400; background: transparent; }}
QPushButton[kind="chip"]:checked {{ background: {SELECT}; border-color: {SELECT}; color: {BG}; font-weight: 600; }}
QPushButton[kind="nav"] {{ border: 0; border-left: 3px solid transparent; border-radius: 6px; background: transparent;
    color: {MUTED}; font-weight: 400; text-align: left; padding: 0 7px; min-height: 36px; max-height: 36px; }}
QPushButton[kind="nav"]:hover {{ color: {TEXT}; }}
QPushButton[kind="nav"]:checked {{ background: {ROW}; color: {TEXT}; font-weight: 600; border-left: 3px solid {TEXT}; }}
QPushButton[kind="tab"] {{ border: 0; border-bottom: 2px solid transparent; border-radius: 0; background: transparent;
    color: {MUTED}; font-size: 13px; font-weight: 400; padding: 0 12px; min-height: 30px; max-height: 30px; }}
QPushButton[kind="tab"]:hover {{ color: {TEXT}; }}
QPushButton[kind="tab"]:checked {{ color: {TEXT}; font-weight: 600; background: {PANEL}; border-bottom: 2px solid {TEXT}; }}
QPushButton[kind="link"] {{ border: 0; background: transparent; color: {TEXT}; padding: 0; min-height: 18px;
    font-size: 12.5px; font-weight: 400; text-decoration: underline; }}
QPushButton[kind="flat"] {{ border: 0; border-radius: 0; background: transparent; padding: 0; min-height: 0; }}
QPushButton[kind="menu"] {{ text-align: left; padding: 0 9px; min-height: 28px; max-height: 28px; font-family: "{mono}";
    font-size: 13px; font-weight: 400; }}

QLineEdit {{ border: 1px solid {BORDER}; border-radius: 6px; background: {INPUT}; color: {TEXT};
    font-family: "{mono}"; font-size: 12.5px; padding: 0 8px; min-height: 24px; max-height: 24px;
    selection-background-color: {SELECT}; selection-color: {BG}; }}
QLineEdit:focus {{ border-color: {SELECT}; }}
QLineEdit:disabled {{ color: {DISABLED}; border-color: {BORDER_SOFT}; }}

QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 5px 18px 5px 10px; border-radius: 4px; font-size: 13px; }}
QMenu::item:selected {{ background: {ROW}; }}
QMenu::item:disabled {{ color: {DISABLED}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 2px; }}

QTableView {{ background: transparent; border: 0; font-family: "{mono}"; font-size: 12px; gridline-color: transparent;
    selection-background-color: transparent; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: transparent; color: {MUTED}; border: 0; padding: 3px 8px; font-family: "{mono}";
    font-size: 12px; font-weight: 500; }}
QTableCornerButton::section {{ background: transparent; border: 0; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {BORDER_SOFT}; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {BORDER}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; height: 0; width: 0; }}
QScrollBar:horizontal {{ height: 0; }}
QScrollArea {{ border: 0; background: transparent; }}

#rail {{ background: {RAIL}; border-right: 1px solid {LINE}; }}
#aside {{ background: {RAIL}; border-left: 1px solid {LINE}; }}
#toolbar {{ background: {PANEL}; border-bottom: 1px solid {LINE}; }}
#statusbar {{ background: {PANEL}; border-top: 1px solid {LINE}; }}
#card {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 8px; }}
#panel {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 6px; }}
#tabbar {{ background: {RAIL}; border-bottom: 1px solid {LINE}; border-top-left-radius: 5px; border-top-right-radius: 5px; }}
#box {{ background: {BG}; border: 1px solid {LINE}; border-radius: 6px; }}
#group {{ background: {BUTTON}; border: 1px solid {BORDER}; border-radius: 6px; }}
#group[off="true"] {{ border-color: {BORDER_SOFT}; }}
#group[waiting="true"] {{ border: 1px dashed {BORDER}; }}
#hint {{ border: 1px dashed {BORDER_SOFT}; border-radius: 6px; }}
#notice {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
#divider {{ background: {LINE}; }}
#dialog {{ background: {RAIL}; border: 1px solid {BORDER}; }}
#dialoghead {{ background: {PANEL}; border-bottom: 1px solid {LINE}; }}
#dialogfoot {{ background: {PANEL}; border-top: 1px solid {LINE}; }}
#statusbox {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; }}
#warnbox {{ background: {WARN_BG}; border: 1px solid {RED}; border-radius: 6px; }}
#donebox {{ background: {DONE_BG}; border: 1px solid {GREEN}; border-radius: 8px; }}
#failbox {{ background: {WARN_BG}; border: 1px solid {RED}; border-radius: 8px; }}
#factrow {{ border-top: 1px solid {LINE}; }}
#filebox {{ background: {INPUT}; border: 1px solid {BORDER}; border-radius: 6px; }}
QPushButton[kind="key"] {{ min-height: 38px; max-height: 38px; padding: 0 6px; font-size: 13.5px; }}
QPushButton[kind="softkey"] {{ min-height: 38px; max-height: 38px; padding: 0 6px; font-size: 13.5px; font-weight: 600; }}
QPushButton[kind="arrowkey"] {{ min-height: 34px; max-height: 34px; min-width: 38px; max-width: 38px; padding: 0; }}
QPushButton[kind="closex"] {{ border: 0; background: transparent; min-height: 32px; max-height: 32px; min-width: 32px;
    max-width: 32px; padding: 0; }}
QPushButton[kind="closex"]:hover {{ background: {ROW}; }}
QLineEdit[kind="command"] {{ font-size: 13px; min-height: 30px; max-height: 30px; }}
"""
