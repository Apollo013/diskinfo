"""Persistente Einstellungen der Desktop-Oberfläche (QSettings)."""

from __future__ import annotations

from .qtapi import QtCore

_ORG = "diskinfo"
_APP = "diskinfo"

# Automatische Aktualisierung: Index in INTERVALS_MS; -1 = manuell
INTERVALS_MS = [10_000, 30_000, 60_000, 300_000]
INTERVAL_MANUAL = -1

THEMES = ("dark", "light")


class Config:
    """Dünner QSettings-Wrapper mit typisierten Eigenschaften."""

    def __init__(self) -> None:
        self._s = QtCore.QSettings(_ORG, _APP)

    # Fenstergeometrie -------------------------------------------------
    def save_geometry(self, widget) -> None:
        self._s.setValue("geometry", widget.saveGeometry())

    def restore_geometry(self, widget) -> None:
        geo = self._s.value("geometry")
        if geo is not None:
            widget.restoreGeometry(geo)

    # Gewählter Datenträger --------------------------------------------
    def selected_disk(self) -> str:
        return str(self._s.value("selected_disk", "") or "")

    def set_selected_disk(self, name: str) -> None:
        self._s.setValue("selected_disk", name)

    # Aktualisierungsintervall ------------------------------------------
    def interval_index(self) -> int:
        try:
            index = int(self._s.value("interval_index",
                                      INTERVAL_MANUAL))
        except (TypeError, ValueError):
            return INTERVAL_MANUAL
        # Ungültige gespeicherte Werte würden INTERVALS_MS[index] sprengen
        return index if 0 <= index < len(INTERVALS_MS) else INTERVAL_MANUAL

    def set_interval_index(self, index: int) -> None:
        self._s.setValue("interval_index", index)

    # Theme ----------------------------------------------------------------
    def theme(self) -> str:
        theme = str(self._s.value("theme", "light") or "light")
        return theme if theme in THEMES else "light"

    def set_theme(self, theme: str) -> None:
        self._s.setValue("theme", theme)

    # Sprache -----------------------------------------------------------------
    def language(self) -> str:
        return str(self._s.value("language", "") or "")

    def set_language(self, lang: str) -> None:
        self._s.setValue("language", lang)
