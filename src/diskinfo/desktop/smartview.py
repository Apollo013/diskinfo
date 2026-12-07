"""Bereich D: SMART-Attribut-Tabelle.

Zeigt alle vom Laufwerk gemeldeten SMART-Werte in einer sortierbaren
Tabelle: Statussymbol, ID, Attributname, Rohwert und interpretierter
Wert. Ein Doppelklick auf eine Zeile öffnet den Erklärungstext des
Attributs. Original-Rohwerte bleiben in der eigenen Spalte erhalten.
"""

from __future__ import annotations

from ..i18n import _
from ..smart.model import (SMART_CRITICAL, SMART_OK, SMART_UNAVAILABLE,
                           SMART_WARNING, SmartReport, SmartTableRow)
from .qtapi import QtCore, QtGui, QtWidgets
from .theme import STATUS_COLORS

# Spalten-indizes
_COL_STATUS = 0
_COL_ID = 1
_COL_NAME = 2
_COL_RAW = 3
_COL_VALUE = 4

# Sortierreihenfolge der Statusspalte (schlechteste zuerst bei absteigend)
_STATUS_RANK = {SMART_OK: 0, SMART_UNAVAILABLE: 1, SMART_WARNING: 2,
                SMART_CRITICAL: 3}

_HEALTH_WORDS = {"good": "Good", "caution": "Caution", "bad": "Bad",
                 "unknown": "Unknown"}

_STATUS_HEALTH = {
    SMART_OK: "good",
    SMART_WARNING: "caution",
    SMART_CRITICAL: "bad",
    SMART_UNAVAILABLE: "unknown",
}


def _int_key(text: str, base: int = 10) -> int | None:
    try:
        return int(str(text).strip(), base)
    except ValueError:
        return None


class _SortItem(QtWidgets.QTableWidgetItem):
    """Tabellenzelle mit numerischem Sortierschlüssel.

    Ohne eigenen Schlüssel sortiert Qt Text lexikografisch („10" vor
    „9"); Zellen ohne Zahl fallen auf den Textvergleich zurück.
    """

    def __init__(self, text: str, key: int | float | None) -> None:
        super().__init__(text)
        self.sort_key = key
        self.setFlags(self.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)

    def __lt__(self, other) -> bool:
        mine, theirs = self.sort_key, getattr(other, "sort_key", None)
        if mine is not None and theirs is not None:
            return mine < theirs
        if mine is not None or theirs is not None:
            return mine is not None   # Zahlen vor Text
        return self.text() < other.text()


class ExplainDialog(QtWidgets.QDialog):
    """Kleiner Dialog mit der Attribut-Erklärung."""

    def __init__(self, title: str, text: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        layout = QtWidgets.QVBoxLayout(self)
        label = QtWidgets.QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(label)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class SmartTable(QtWidgets.QTableWidget):
    """Sortierbare SMART-Attribut-Tabelle."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setColumnCount(5)
        self.setHorizontalHeaderLabels([
            "",                        # Statussymbol
            _("ID"),
            _("Attribute"),
            _("Raw Value"),
            _("Value"),
        ])
        self.horizontalHeader().setSectionResizeMode(
            _COL_NAME, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.horizontalHeader().setSectionResizeMode(
            _COL_VALUE, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.horizontalHeader().setSectionResizeMode(
            _COL_STATUS, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setSectionResizeMode(
            _COL_ID, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(
            _COL_RAW, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSortingEnabled(True)
        self.setAlternatingRowColors(True)
        self.setShowGrid(True)
        self.verticalHeader().setDefaultSectionSize(26)
        self.itemDoubleClicked.connect(self._on_double_click)
        self._rows: list[SmartTableRow] = []

    # ------------------------------------------------------------------
    def set_report(self, report: SmartReport | None) -> None:
        """Füllt die Tabelle mit den SMART-Attributen des Reports."""
        self.setSortingEnabled(False)
        self._rows = list(report.table) if report is not None else []
        self.setRowCount(len(self._rows))
        for row_index, row in enumerate(self._rows):
            self._fill_row(row_index, row)
        self.setSortingEnabled(True)
        self.resizeColumnsToContents()
        self.setColumnWidth(_COL_STATUS, 26)

    def _fill_row(self, row_index: int, row: SmartTableRow) -> None:
        health = _STATUS_HEALTH.get(row.status, "unknown")
        color = STATUS_COLORS.get(health, STATUS_COLORS["unknown"])

        cells = {
            _COL_STATUS: _SortItem("", _STATUS_RANK.get(row.status, 1)),
            _COL_ID: _SortItem(row.attr_id, _int_key(row.attr_id, 16)),
            _COL_NAME: _SortItem(_(row.name), None),
            _COL_RAW: _SortItem(row.raw, _int_key(row.raw)),
            _COL_VALUE: _SortItem(row.value, row.numeric),
        }
        status_item = cells[_COL_STATUS]
        status_item.setBackground(QtGui.QColor(color))
        status_item.setToolTip(_(_HEALTH_WORDS.get(health, "Unknown")))
        status_item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
        # Auffällige Attribute zusätzlich farbig und fett hervorheben
        emphasize = row.status in (SMART_WARNING, SMART_CRITICAL)
        for column, item in cells.items():
            # Zeilenobjekt für den Doppelklick (gilt auch nach Sortieren)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, row)
            if emphasize and column != _COL_STATUS:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
                if column in (_COL_NAME, _COL_VALUE):
                    # Gelb auf Weiß ist schwer lesbar -> abdunkeln
                    fg = QtGui.QColor(color)
                    item.setForeground(fg.darker(135)
                                       if row.status == SMART_WARNING
                                       else fg)
            self.setItem(row_index, column, item)

    # ------------------------------------------------------------------
    def _on_double_click(self, item: QtWidgets.QTableWidgetItem) -> None:
        row = item.data(QtCore.Qt.ItemDataRole.UserRole)
        if not isinstance(row, SmartTableRow):
            return
        text = row.explain or _("No description available for this "
                                "attribute.")
        ExplainDialog(_(row.name), _(text), self).exec()
