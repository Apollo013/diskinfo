"""Hintergrund-Worker für die Datenerfassung.

``ScanWorker`` führt eine Scan-Funktion (Standard:
``backend.scan_disks``, als Benutzer mit Root-Helfer:
``PrivilegedScanner.scan``) in einem eigenen QThread aus und liefert das
Ergebnis per Signal – die GUI bleibt während der (u. U. Sekunden
dauernden) SMART-Abfragen bzw. des Passwortdialogs ansprechbar.
"""

from __future__ import annotations

from typing import Callable

from .. import backend
from .qtapi import QtCore, Signal


class ScanWorker(QtCore.QThread):
    """Führt eine vollständige Datenerhebung im Hintergrund aus."""

    # Signal-Name bewusst nicht „finished" ( kollidiert mit
    # QThread.finished )
    scan_done = Signal(object)   # backend.ScanResult

    def __init__(self, scan_fn: Callable[[], backend.ScanResult]
                 | None = None, parent=None) -> None:
        super().__init__(parent)
        self._scan_fn = scan_fn or backend.scan_disks

    def run(self) -> None:
        # Eine Exception in run() darf den Prozess nicht beenden (PyQt6
        # bricht bei unbehandelten Exceptions in virtuellen Methoden ab);
        # die GUI erhält stattdessen ein ScanResult mit Fehlertext.
        try:
            result = self._scan_fn()
        except Exception as exc:  # noqa: BLE001 - Fehlergrenze
            result = backend.ScanResult(error=str(exc) or repr(exc))
        self.scan_done.emit(result)
