"""Qt-Bindings-Abstraktion: PySide6 wird bevorzugt, PyQt6 ist der
Fallback.

Begründung: Debian 13 paketiert ``python3-pyqt6``, aber kein
``python3-pyside6``. Die APIs beider Binding sind für die verwendeten
Klassen nahezu identisch; die App läuft also mit PySide6 (z. B. pip)
bevorzugt und mit PyQt6 (Debian-Paket) als Fallback.

Einziger nennenswerter Unterschied: PySide6 nutzt ``QtCore.Signal``,
PyQt6 ``QtCore.pyqtSignal`` – hier als ``Signal`` vereinheitlicht.
"""

from __future__ import annotations

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    QT_BINDING = "PySide6"
    Signal = QtCore.Signal
except ImportError:  # pragma: no cover - abhängig von der Installation
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets
        QT_BINDING = "PyQt6"
        Signal = QtCore.pyqtSignal
    except ImportError as exc:
        raise ImportError(
            "Die grafische Oberfläche benötigt PySide6 oder PyQt6 "
            "(Debian-Paket: python3-pyqt6).") from exc

__all__ = ["QtCore", "QtGui", "QtWidgets", "QT_BINDING", "Signal"]
