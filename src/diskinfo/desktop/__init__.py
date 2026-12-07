"""Desktop-Oberfläche von diskinfo (Qt6 via PySide6/PyQt6).

Die Datenerfassung läuft über ``backend.scan_disks`` in
Hintergrund-Threads; dieses Paket enthält nur die GUI.
"""

from __future__ import annotations

from .app import main

__all__ = ["main"]
