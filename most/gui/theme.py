"""Светлая и тёмная тема по настройке Windows."""
from __future__ import annotations

import os

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QIcon, QPainter, QPalette,
                           QPixmap)

ICON_FONT = "Segoe MDL2 Assets"  # значки Windows 10/11

# значки из Segoe MDL2 Assets
I_ATTACH = "\ue723"
I_SEND = "\ue74a"     # стрелка вверх
I_QR = "\ued14"
I_FOLDER = "\ued25"
I_PHONE = "\ue8ea"
I_SOUND = "\ue767"
I_MUTE = "\ue74f"
I_CLEAR = "\ue74d"
I_HEART = "\ueb51"
I_CONTACT = "\ue724"  # самолётик
I_CLOSE = "\ue711"
I_MORE = "\ue712"
I_PASTE = "\ue77f"
I_PC = "\ue7f4"

LIGHT = {
    "bg": "#edf2ef", "surface": "#ffffff", "soft": "#e2f1e9", "border": "#d9e2dd",
    "text": "#14201a", "muted": "#56655d", "accent": "#1c7c54", "accent_text": "#ffffff",
    "accent_hover": "#176a47", "out": "#d3ebde", "out_muted": "#456052", "ok": "#1a744e",
    "bad": "#c43232", "hover": "#e6ede9", "track": "#b9cbc1", "trail": "#9db5a8",
    "drop": "rgba(226, 241, 233, 0.94)",
}
DARK = {
    "bg": "#0f1512", "surface": "#1a221e", "soft": "#1c3328", "border": "#2a3630",
    "text": "#e6ede9", "muted": "#95a49c", "accent": "#4cc38a", "accent_text": "#07140d",
    "accent_hover": "#62d09b", "out": "#1d4332", "out_muted": "#a9c4b6", "ok": "#5fd09a",
    "bad": "#ff8080", "hover": "#243029", "track": "#3a4a42", "trail": "#47604f",
    "drop": "rgba(28, 51, 40, 0.94)",
}


def is_dark() -> bool:
    forced = os.environ.get("MOST_THEME")
    if forced in ("dark", "light"):
        return forced == "dark"
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme != Qt.ColorScheme.Unknown:
        return scheme == Qt.ColorScheme.Dark
    try:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except (ImportError, OSError):
        return False


def colors() -> dict[str, str]:
    return DARK if is_dark() else LIGHT


def glyph_icon(glyph: str, color: str, size: int = 18, dpr: float = 2) -> QIcon:
    """Значок из шрифта — для кнопок, где рядом обычный текст."""
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    font = QFont(ICON_FONT)
    font.setPixelSize(size)
    p.setFont(font)
    p.setPen(QColor(color))
    p.drawText(QRect(0, 0, size, size), Qt.AlignCenter, glyph)
    p.end()
    return QIcon(pm)


def apply(app) -> dict[str, str]:
    c = colors()
    pal = QPalette()
    for role, key in ((QPalette.Window, "bg"), (QPalette.Base, "surface"),
                      (QPalette.AlternateBase, "soft"), (QPalette.Text, "text"),
                      (QPalette.WindowText, "text"), (QPalette.Button, "surface"),
                      (QPalette.ButtonText, "text"), (QPalette.Highlight, "accent"),
                      (QPalette.HighlightedText, "accent_text"), (QPalette.ToolTipBase, "surface"),
                      (QPalette.ToolTipText, "text"), (QPalette.PlaceholderText, "muted"),
                      (QPalette.Link, "accent")):
        pal.setColor(role, QColor(c[key]))
    app.setPalette(pal)
    app.setStyleSheet(STYLE.format(icon=ICON_FONT, **c))
    return c


STYLE = """
QWidget {{ color: {text}; font-family: "Segoe UI"; font-size: 10pt; }}
QMainWindow, #root {{ background: {bg}; }}
QToolTip {{ background: {surface}; color: {text}; border: 1px solid {border}; padding: 4px; }}

#header {{ background: {surface}; border-bottom: 1px solid {border}; }}
#avatar {{ background: {soft}; color: {accent}; border-radius: 20px;
          font-family: "{icon}"; font-size: 14pt; }}
#title {{ font-size: 12pt; font-weight: 600; }}
#status {{ color: {muted}; font-size: 9pt; }}
#status[online="true"] {{ color: {ok}; }}

QPushButton#iconBtn {{ font-family: "{icon}"; font-size: 13pt; border: none; border-radius: 10px;
                       background: transparent; min-width: 38px; min-height: 38px; }}
QPushButton#iconBtn:hover, QPushButton#iconBtn:focus {{ background: {hover}; }}
QPushButton#iconBtn:pressed {{ background: {soft}; }}
QPushButton#iconBtn::menu-indicator {{ image: none; width: 0; }}
QPushButton#sendBtn {{ font-family: "{icon}"; font-size: 12pt; border: none; border-radius: 19px;
                       background: {accent}; color: {accent_text}; min-width: 38px; min-height: 38px; }}
QPushButton#sendBtn:hover, QPushButton#sendBtn:focus {{ background: {accent_hover}; }}
QPushButton#textBtn {{ border: none; border-radius: 10px; background: {soft}; color: {accent};
                       font-weight: 600; padding: 7px 14px; min-height: 20px; }}
QPushButton#textBtn:hover, QPushButton#textBtn:focus {{ background: {out}; }}
QPushButton#link {{ border: none; border-radius: 6px; background: transparent; color: {accent};
                    font-size: 9pt; font-weight: 600; padding: 4px 6px; }}
QPushButton#link:hover, QPushButton#link:focus {{ background: {hover}; }}

QMenu#more {{ background: {surface}; border: 1px solid {border}; border-radius: 14px; padding: 7px; }}
#morePanel {{ background: transparent; }}
#moreLine {{ background: {border}; max-height: 1px; min-height: 1px; border: none; }}
QPushButton#menuBtn {{ border: none; border-radius: 9px; background: transparent; text-align: left;
                       padding: 9px 12px; }}
QPushButton#menuBtn:hover, QPushButton#menuBtn:focus {{ background: {hover}; }}
QPushButton#menuBtn:disabled {{ color: {muted}; }}
QPushButton#donateBtn {{ border: none; border-radius: 10px; background: {soft}; color: {accent};
                         font-weight: 600; padding: 9px 14px; }}
QPushButton#donateBtn:hover, QPushButton#donateBtn:focus {{ background: {out}; }}
QPushButton#contactBtn {{ border: none; border-radius: 10px; background: #229ed9; color: #ffffff;
                          font-weight: 600; padding: 9px 14px; }}
QPushButton#contactBtn:hover, QPushButton#contactBtn:focus {{ background: #1b8bc0; }}

#offline {{ background: {soft}; border-bottom: 1px solid {border}; }}
#offline QLabel {{ color: {text}; }}

#update {{ background: {soft}; border-bottom: 1px solid {border}; }}
QPushButton#updateBtn {{ border: none; border-radius: 10px; background: {accent}; color: {accent_text};
                         font-weight: 600; padding: 6px 14px; min-height: 20px; }}
QPushButton#updateBtn:hover, QPushButton#updateBtn:focus {{ background: {accent_hover}; }}
QPushButton#closeBtn {{ font-family: "{icon}"; font-size: 8pt; border: none; border-radius: 6px;
                        background: transparent; color: {muted}; min-width: 26px; min-height: 26px; }}
QPushButton#closeBtn:hover, QPushButton#closeBtn:focus {{ background: {hover}; }}

QScrollArea {{ border: none; background: {bg}; }}
#feed, #pairPage, #pairPanel {{ background: {bg}; }}
QDialog #pairPanel {{ background: {surface}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {track}; border-radius: 3px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

#bubbleIn {{ background: {surface}; border: 1px solid {border}; border-radius: 16px;
             border-bottom-left-radius: 5px; }}
#bubbleOut {{ background: {out}; border: 1px solid {out}; border-radius: 16px;
              border-bottom-right-radius: 5px; }}
#meta {{ color: {muted}; font-size: 8.5pt; }}
#body {{ font-size: 10.5pt; }}
#fileName {{ font-weight: 600; }}
#fileInfo {{ color: {muted}; font-size: 9pt; }}
#bubbleOut #meta, #bubbleOut #fileInfo {{ color: {out_muted}; }}
#fileInfo[state="ok"], #bubbleOut #fileInfo[state="ok"] {{ color: {ok}; }}
#fileInfo[state="bad"], #bubbleOut #fileInfo[state="bad"] {{ color: {bad}; }}
#dateSep {{ color: {muted}; font-size: 9pt; }}
#empty {{ color: {muted}; font-size: 10.5pt; }}

QPushButton#action {{ border: none; border-radius: 9px; background: {soft}; color: {accent};
                      font-weight: 600; font-size: 9pt; padding: 7px 10px; }}
#bubbleOut QPushButton#action {{ background: {surface}; }}
QPushButton#action:hover, QPushButton#action:focus,
#bubbleOut QPushButton#action:hover, #bubbleOut QPushButton#action:focus {{ background: {hover}; }}

#composer {{ background: {surface}; border-top: 1px solid {border}; }}
QPlainTextEdit#input {{ background: {bg}; border: 1px solid {bg}; border-radius: 19px;
                        padding: 6px 10px; selection-background-color: {accent};
                        selection-color: {accent_text}; }}
QPlainTextEdit#input:focus {{ border: 1px solid {accent}; }}
#toast {{ color: {muted}; font-size: 9pt; }}
#toast[state="bad"] {{ color: {bad}; }}
#dropHint {{ background: {drop}; border: 2px dashed {accent}; border-radius: 16px;
             color: {accent}; font-size: 13pt; font-weight: 600; }}

QDialog {{ background: {surface}; }}
#qrBox {{ background: #ffffff; color: #1b1d22; border-radius: 12px; }}
#pairTitle {{ font-size: 13pt; font-weight: 600; }}
#wayIcon {{ color: {accent}; font-family: "{icon}"; font-size: 18pt; }}
#pin {{ font-size: 22pt; font-weight: 600; letter-spacing: 5px; }}
#hint {{ color: {muted}; font-size: 9pt; }}
#netWarn {{ color: {bad}; font-size: 9pt; }}
QComboBox {{ border: 1px solid {border}; border-radius: 6px; padding: 4px 8px; background: {bg}; }}
QComboBox QAbstractItemView {{ background: {surface}; border: 1px solid {border}; }}
QMenu#attach {{ background: {surface}; border: 1px solid {border}; border-radius: 14px; padding: 7px; }}
QMenu#attach::item {{ padding: 9px 16px 9px 30px; border-radius: 9px; }}
QMenu#attach::item:selected {{ background: {hover}; }}
QMenu#attach::separator {{ height: 1px; background: {border}; margin: 4px 8px; }}
"""
