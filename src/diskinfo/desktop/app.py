"""Applikationsstart der Desktop-Oberfläche."""

from __future__ import annotations

import os
import sys
import traceback

from ..i18n import _
from . import qtapi
from .config import Config
from .mainwindow import MainWindow


def _install_excepthook() -> None:
    """Unbehandelte Exceptions anzeigen statt den Prozess zu beenden.

    PyQt6 bricht ohne eigenen Hook bei Exceptions in Slots/virtuellen
    Methoden mit ``qFatal`` ab. Der Hook protokolliert auf stderr und
    zeigt einen Fehlerdialog; die Anwendung läuft weiter.
    """
    def hook(exc_type, exc, tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        sys.stderr.write(text)
        if qtapi.QtWidgets.QApplication.instance() is None:
            return
        box = qtapi.QtWidgets.QMessageBox()
        box.setIcon(qtapi.QtWidgets.QMessageBox.Icon.Critical)
        box.setWindowTitle(_("diskinfo – internal error"))
        box.setText(_("An unexpected error occurred. diskinfo keeps "
                      "running; details:"))
        box.setDetailedText(text)
        box.exec()

    sys.excepthook = hook


def main() -> int:
    """Startet die GUI (Hauptschleife)."""
    app = qtapi.QtWidgets.QApplication(sys.argv)
    app.setApplicationName("diskinfo")
    app.setOrganizationName("diskinfo")
    app.setApplicationDisplayName("diskinfo")
    app.setDesktopFileName("diskinfo")
    _install_excepthook()

    # Gespeicherte Sprache vor dem Aufbau der Widgets aktivieren
    # (gettext liest LANGUAGE bei jedem Lookup).
    language = Config().language()
    if language:
        os.environ["LANGUAGE"] = language

    # Standard-Qt-Style (Fusion) für konsistente Optik
    qtapi.QtWidgets.QApplication.setStyle("Fusion")

    window = MainWindow(app)
    window.show()
    return app.exec()
