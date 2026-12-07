"""Farbschema (Dark/Light) und zentrales Stylesheet der Oberfläche.

Alle Widgets setzen nur Objektnamen (``setObjectName``); Farben,
Rahmen und Schriftgewichte kommen ausschließlich aus dem hier
erzeugten Stylesheet. Dynamische Statusfarben (Gesundheit,
Temperatur) liefern ``STATUS_COLORS`` bzw. ``badge_style``.
"""

from __future__ import annotations

from .qtapi import QtGui, QtWidgets

# Statusfarben (kräftig, auch auf hellem Grund gut sichtbar);
# Blau = gut wie bei CrystalDiskInfo
STATUS_COLORS = {
    "good": "#1f6fd1",
    "caution": "#e0a100",
    "bad": "#d32f2f",
    "unknown": "#757575",
}

# Textfarbe auf der jeweiligen Statusfläche (Gelb braucht dunklen Text)
STATUS_TEXT = {
    "good": "#ffffff",
    "caution": "#1a1a1a",
    "bad": "#ffffff",
    "unknown": "#ffffff",
}

_DARK = {
    "window": "#1e1f24", "window_text": "#ececef", "base": "#25262c",
    "alternate": "#2d2f36", "text": "#ececef", "button": "#363842",
    "button_text": "#ececef", "highlight": "#2f6fc4",
    "highlight_text": "#ffffff", "tooltip": "#2d2f36",
    "tooltip_text": "#ececef", "light": "#4a4d58", "midlight": "#3a3c46",
    "dark": "#141519", "mid": "#2b2d34", "shadow": "#0b0c0e",
    "bright_text": "#ffffff", "link": "#7ab0f0",
    # Zusatzfarben für das Stylesheet
    "border": "#4e5260", "muted": "#a9adb8", "panel": "#26282f",
    "header": "#30333b",
    # Dateisystem-Auslastung (wie im CLI: <70 / <90 / >=90 %)
    "usage_good": "#66bb6a", "usage_warn": "#ffb300",
    "usage_bad": "#ef5350",
}

_LIGHT = {
    "window": "#eef0f3", "window_text": "#111318", "base": "#ffffff",
    "alternate": "#f2f5f9", "text": "#111318", "button": "#e1e5ec",
    "button_text": "#111318", "highlight": "#1f6fd1",
    "highlight_text": "#ffffff", "tooltip": "#ffffff",
    "tooltip_text": "#111318", "light": "#ffffff", "midlight": "#f4f6f9",
    "dark": "#9aa1ad", "mid": "#c5cad3", "shadow": "#6b717c",
    "bright_text": "#ffffff", "link": "#1554a8",
    "border": "#9aa3b2", "muted": "#3f4652", "panel": "#ffffff",
    "header": "#dfe4ec",
    # Dunklere Töne für guten Kontrast auf hellem Grund
    "usage_good": "#2e7d32", "usage_warn": "#ef6c00",
    "usage_bad": "#c62828",
}

THEMES = {"dark": _DARK, "light": _LIGHT}

_ROLE_KEYS = {
    "Window": "window", "WindowText": "window_text", "Base": "base",
    "AlternateBase": "alternate", "Text": "text", "Button": "button",
    "ButtonText": "button_text", "Highlight": "highlight",
    "HighlightedText": "highlight_text", "ToolTipBase": "tooltip",
    "ToolTipText": "tooltip_text", "Light": "light",
    "Midlight": "midlight", "Dark": "dark", "Mid": "mid",
    "Shadow": "shadow", "BrightText": "bright_text", "Link": "link",
    "LinkVisited": "link", "PlaceholderText": "muted",
}


def colors(theme: str) -> dict[str, str]:
    return THEMES.get(theme, _LIGHT)


def build_palette(theme: str) -> QtGui.QPalette:
    """QPalette mit allen Rollen des Themes (alle Farbgruppen)."""
    c = colors(theme)
    palette = QtGui.QPalette()
    role_enum = QtGui.QPalette.ColorRole
    for role_name, key in _ROLE_KEYS.items():
        role = getattr(role_enum, role_name, None)
        if role is not None:
            palette.setColor(role, QtGui.QColor(c[key]))
    # Deaktivierte Elemente sichtbar abgeschwächt
    disabled = QtGui.QPalette.ColorGroup.Disabled
    for role in (role_enum.Text, role_enum.WindowText,
                 role_enum.ButtonText):
        palette.setColor(disabled, role, QtGui.QColor(c["muted"]))
    return palette


def stylesheet(theme: str) -> str:
    c = colors(theme)
    return f"""
QGroupBox {{
    background: {c['panel']};
    border: 1px solid {c['border']};
    border-radius: 6px;
    margin-top: 14px;
    padding: 10px 8px 8px 8px;
    font-weight: bold;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 4px;
    color: {c['window_text']};
}}
QLabel#FieldLabel {{ color: {c['muted']}; font-weight: normal; }}
QLabel#FieldValue {{ color: {c['text']}; font-weight: bold; }}
QLabel#Muted {{ color: {c['muted']}; }}
QLabel#ModelTitle {{ font-size: 20px; font-weight: bold; }}
QLabel#SmartHint {{
    background: {STATUS_COLORS['caution']};
    color: {STATUS_TEXT['caution']};
    border-radius: 4px;
    padding: 4px 8px;
    font-weight: bold;
}}
QFrame#FeatureBar {{
    background: {c['panel']};
    border: 1px solid {c['border']};
    border-radius: 6px;
}}
QFrame#DiskTile {{
    background: {c['panel']};
    border: 1px solid {c['border']};
    border-radius: 6px;
}}
QFrame#DiskTile[active="true"] {{
    border: 2px solid {c['highlight']};
    border-bottom: 4px solid #f2b600;
}}
QFrame#DiskTile:hover {{ border-color: {c['highlight']}; }}
QTableWidget {{
    background: {c['base']};
    alternate-background-color: {c['alternate']};
    gridline-color: {c['border']};
    border: 1px solid {c['border']};
    selection-background-color: {c['highlight']};
    selection-color: {c['highlight_text']};
}}
QHeaderView::section {{
    background: {c['header']};
    color: {c['window_text']};
    border: none;
    border-right: 1px solid {c['border']};
    border-bottom: 1px solid {c['border']};
    padding: 5px;
    font-weight: bold;
}}
QSplitter::handle {{ background: {c['border']}; height: 2px; }}
QMenuBar {{ background: {c['header']}; }}
QMenuBar::item:selected {{
    background: {c['highlight']}; color: {c['highlight_text']};
}}
QStatusBar {{ background: {c['header']}; }}
"""


def badge_style(health: str, font_px: int, radius: int = 6,
                padding: str = "6px 10px") -> str:
    """Stylesheet einer gefüllten Statusfläche (Gesundheit/Temperatur)."""
    background = STATUS_COLORS.get(health, STATUS_COLORS["unknown"])
    text = STATUS_TEXT.get(health, "#ffffff")
    return (f"background: {background}; color: {text};"
            f" border-radius: {radius}px; padding: {padding};"
            f" font-size: {font_px}px; font-weight: bold;")


def apply_theme(app: QtWidgets.QApplication, theme: str) -> None:
    """Wendet das Theme (``dark``/``light``) auf die QApplication an."""
    app.setPalette(build_palette(theme))
    app.setStyleSheet(stylesheet(theme))
