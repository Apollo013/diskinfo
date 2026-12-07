"""Größen- und Textformatierung."""

from __future__ import annotations

_UNITS = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]


def format_bytes(value: int | None) -> str:
    """Formatiert Byte-Werte binär mit bis zu einer Nachkommastelle.

    ``None`` und ungültige Werte werden als ``-`` dargestellt.
    ``.0``-Nachkommastellen werden weggelassen (``238 GiB`` statt
    ``238.0 GiB``).
    """
    if value is None or value < 0:
        return "-"
    scaled = float(value)
    index = 0
    while scaled >= 1024.0 and index < len(_UNITS) - 1:
        scaled /= 1024.0
        index += 1
    text = f"{scaled:.1f}"
    # Rundung kann den Wert wieder auf 1024.x anheben -> Einheit wechseln
    if float(text) >= 1024.0 and index < len(_UNITS) - 1:
        index += 1
        text = f"{scaled / 1024.0:.1f}"
    if text.endswith(".0"):
        text = text[:-2]
    return f"{text} {_UNITS[index]}"


def format_percent(value: int | None) -> str:
    """Formatiert einen Prozentwert; fehlende Werte als ``-``."""
    if value is None:
        return "-"
    return f"{value}%"
