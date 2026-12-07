"""Bereich C: Festplatten-Details.

Aufbau nach CrystalDiskInfo: zentriert Modellname und Kapazität,
darunter drei Spalten (Health Status / Technical Information /
Operating Information) und eine breite Zeile für Standard und
Features. Fehlende Werte werden als „Not available" gezeigt – es
werden keine Schätzwerte erfunden.
"""

from __future__ import annotations

from .. import backend
from ..format import format_bytes, format_percent
from ..i18n import _
from . import theme as theme_mod
from .config import Config
from .qtapi import QtCore, QtGui, QtWidgets
from .theme import STATUS_COLORS, badge_style

_HEALTH_WORDS = {
    backend.HEALTH_GOOD: "Good",
    backend.HEALTH_CAUTION: "Caution",
    backend.HEALTH_BAD: "Bad",
    backend.HEALTH_UNKNOWN: "Unknown",
}

# Temperatur-Schwellen für die farbliche Bewertung (°C)
_TEMP_WARN_C = 50
_TEMP_CRIT_C = 65


def _na() -> str:
    return _("Not available")


def _fmt_temp(value) -> str:
    if value is None:
        return _na()
    return f"{value:.0f} °C"


def _temp_health(value) -> str:
    """Temperatur -> Statuskategorie für die Farbgebung."""
    if value is None:
        return "unknown"
    if value >= _TEMP_CRIT_C:
        return "bad"
    if value >= _TEMP_WARN_C:
        return "caution"
    return "good"


def _temp_color(value) -> str:
    return STATUS_COLORS[_temp_health(value)]


def _field_row(grid: QtWidgets.QGridLayout, row: int,
               label: str, value: str | None) -> None:
    """Ein Label/Wert-Paar in der Rasterlayout-Spalte."""
    lab = QtWidgets.QLabel(label)
    lab.setObjectName("FieldLabel")
    val = QtWidgets.QLabel(value if value else _na())
    val.setObjectName("FieldValue" if value else "Muted")
    val.setWordWrap(True)
    val.setTextInteractionFlags(
        QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    grid.addWidget(lab, row, 0)
    grid.addWidget(val, row, 1)


def _clear_layout(layout: QtWidgets.QLayout) -> None:
    """Entfernt alle Widgets sofort sichtbar aus dem Layout.

    ``deleteLater`` allein lässt die alten Labels bis zur nächsten
    Event-Runde an ihrer Position stehen – sie überlagern dann die
    neuen Werte.
    """
    while layout.count():
        widget = layout.takeAt(0).widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()


class HealthPanel(QtWidgets.QGroupBox):
    """Linke Spalte: großer Gesundheitszustand + Lebensdauer + Temp."""

    def __init__(self, parent=None) -> None:
        super().__init__(_("Health Status"), parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        layout.setSpacing(8)
        # Gefüllte Statusflächen wie bei CrystalDiskInfo
        self.status_label = QtWidgets.QLabel("-")
        self.status_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignCenter)
        self.status_label.setMinimumWidth(180)
        self.status_label.setStyleSheet(badge_style("unknown", 28))
        layout.addWidget(self.status_label)

        self.life_label = QtWidgets.QLabel("")
        self.life_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.life_label.setObjectName("FieldValue")
        layout.addWidget(self.life_label)

        temp_caption = QtWidgets.QLabel(_("Temperature"))
        temp_caption.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        temp_caption.setObjectName("FieldLabel")
        layout.addWidget(temp_caption)

        self.temp_label = QtWidgets.QLabel("-")
        self.temp_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.temp_label.setStyleSheet(badge_style("unknown", 26))
        layout.addWidget(self.temp_label)

        layout.addStretch(1)

    def set_view(self, view: backend.DeviceView) -> None:
        word = _(_HEALTH_WORDS.get(view.health, "Unknown"))
        if view.health_pct is not None:
            word = f"{word}\n{view.health_pct} %"
        self.status_label.setText(word)
        self.status_label.setStyleSheet(badge_style(view.health, 28))
        if view.health_pct is not None:
            self.life_label.setText(
                _("Life remaining: {pct} %").format(pct=view.health_pct))
        else:
            self.life_label.setText(_("Life remaining: {pct}").format(
                pct=_na()))
        self.temp_label.setText(_fmt_temp(view.temperature_c))
        self.temp_label.setStyleSheet(
            badge_style(_temp_health(view.temperature_c), 26))


class TechnicalPanel(QtWidgets.QGroupBox):
    """Mittlere Spalte: technische Gerätedaten."""

    def __init__(self, parent=None) -> None:
        super().__init__(_("Technical Information"), parent)
        grid = QtWidgets.QGridLayout(self)
        grid.setColumnStretch(1, 1)
        grid.setVerticalSpacing(4)
        self._grid = grid

    def set_view(self, view: backend.DeviceView) -> None:
        _clear_layout(self._grid)
        tech = view.tech
        rows = [
            (_("Firmware"), tech.get("firmware")),
            (_("Serial Number"), tech.get("serial_number")),
            (_("WWN"), tech.get("wwn")),
            (_("Interface"), tech.get("interface")),
            (_("Transfer Mode"), tech.get("transfer_mode")),
            (_("Device Path"), tech.get("device_path")),
        ]
        for row, (label, value) in enumerate(rows):
            _field_row(self._grid, row, label, value)


class OperatingPanel(QtWidgets.QGroupBox):
    """Rechte Spalte: Betriebsinformationen."""

    def __init__(self, parent=None) -> None:
        super().__init__(_("Operating Information"), parent)
        grid = QtWidgets.QGridLayout(self)
        grid.setColumnStretch(1, 1)
        grid.setVerticalSpacing(4)
        self._grid = grid

    def set_view(self, view: backend.DeviceView) -> None:
        _clear_layout(self._grid)
        ops = view.ops
        rows = [
            (_("Total Host Reads"), ops.get("host_reads")),
            (_("Total Host Writes"), ops.get("host_writes")),
            (_("Rotation Rate"), ops.get("rotation_rate")),
            (_("Power On Count"), ops.get("power_on_count")),
            (_("Power On Hours"), ops.get("power_on_hours")),
        ]
        for row, (label, value) in enumerate(rows):
            _field_row(self._grid, row, label, value)


class FeatureBar(QtWidgets.QFrame):
    """Breite Zeile unter den Spalten: Standard + Features."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("FeatureBar")
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(24)

        self.standard_label = QtWidgets.QLabel("")
        self.standard_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.standard_label)

        self.features_label = QtWidgets.QLabel("")
        self.features_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.features_label.setWordWrap(True)
        layout.addWidget(self.features_label, 1)
        layout.addStretch(0)

    def set_view(self, view: backend.DeviceView) -> None:
        standard = view.tech.get("standard")
        self.standard_label.setText(
            f"<b>{_('Standard')}:</b> {standard or _na()}")
        features = view.tech.get("features") or []
        if features:
            self.features_label.setText(
                f"<b>{_('Features')}:</b> " + ", ".join(features))
        else:
            self.features_label.setText(
                f"<b>{_('Features')}:</b> {_na()}")


def _usage_color(percent: int, colors: dict) -> str:
    """Belegungsfarbe wie im CLI: unter 70 % grün, unter 90 % gelb."""
    if percent < 70:
        return colors["usage_good"]
    if percent < 90:
        return colors["usage_warn"]
    return colors["usage_bad"]


class PartitionsPanel(QtWidgets.QGroupBox):
    """Partitionstabelle des ausgewählten Laufwerks."""

    _COL_USAGE = 4
    _COL_COUNT = 7
    _MAX_VISIBLE_ROWS = 6

    def __init__(self, parent=None) -> None:
        super().__init__(_("Partitions"), parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 8, 6, 6)
        layout.setSpacing(4)

        self.table = QtWidgets.QTableWidget(0, self._COL_COUNT, self)
        self.table.setHorizontalHeaderLabels([
            _("PARTITION"), _("TOTAL"), _("USED"), _("FREE"),
            _("USAGE"), _("LABEL"), _("MOUNTPOINT")])
        header = self.table.horizontalHeader()
        for column in range(self._COL_COUNT):
            header.setSectionResizeMode(
                column,
                QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.resizeSection(0, 140)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(True)
        self.table.setSortingEnabled(False)
        self.table.verticalHeader().setDefaultSectionSize(24)
        layout.addWidget(self.table)
        self._config = Config()

    def set_view(self, view: backend.DeviceView) -> None:
        parts = view.disk.partitions
        colors = theme_mod.colors(self._config.theme())
        self.table.setRowCount(len(parts))
        for row, part in enumerate(parts):
            usage = part.usage_for_display()
            percent = usage.percent if usage is not None else None
            mountpoints = (", ".join(part.mountpoints)
                           if part.mountpoints else _("NOT MOUNTED"))
            cells = [
                part.name,
                format_bytes(part.size),
                format_bytes(usage.used) if usage is not None else "-",
                format_bytes(usage.avail) if usage is not None else "-",
                format_percent(percent),
                part.label or "-",
                mountpoints,
            ]
            for column, text in enumerate(cells):
                item = QtWidgets.QTableWidgetItem(text)
                item.setFlags(item.flags()
                              & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                if column == self._COL_USAGE and percent is not None:
                    item.setForeground(
                        QtGui.QColor(_usage_color(percent, colors)))
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        # PARTITION-Spalte etwas breiter, vom Benutzer verstellbar
        self.table.horizontalHeader().resizeSection(0, 140)
        self._fit_height()

    def _fit_height(self) -> None:
        """Fixe Höhe passend zu den Zeilen (max. _MAX_VISIBLE_ROWS)."""
        rows = self.table.rowCount()
        visible = min(max(rows, 1), self._MAX_VISIBLE_ROWS)
        header_h = (self.table.horizontalHeader().sizeHint().height()
                    or 30)
        row_h = self.table.verticalHeader().defaultSectionSize()
        self.table.setFixedHeight(header_h + visible * row_h + 4)

    def clear(self) -> None:
        self.table.setRowCount(0)
        self._fit_height()


class DetailsPanel(QtWidgets.QWidget):
    """Gesamter Detailbereich: Kopf + 3 Spalten + Feature-Leiste."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 8)
        layout.setSpacing(6)

        # Kopf: Modellname + Kapazität (zentriert)
        header = QtWidgets.QVBoxLayout()
        header.setSpacing(0)
        self.model_label = QtWidgets.QLabel("-")
        self.model_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.model_label.setObjectName("ModelTitle")
        header.addWidget(self.model_label)
        self.capacity_label = QtWidgets.QLabel("")
        self.capacity_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.capacity_label.setObjectName("Muted")
        header.addWidget(self.capacity_label)
        layout.addLayout(header)

        # Drei Spalten
        columns = QtWidgets.QHBoxLayout()
        columns.setSpacing(8)
        self.health_panel = HealthPanel()
        self.tech_panel = TechnicalPanel()
        self.ops_panel = OperatingPanel()
        for panel in (self.health_panel, self.tech_panel,
                      self.ops_panel):
            panel.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Preferred)
            columns.addWidget(panel, 1)
        layout.addLayout(columns, 1)

        self.feature_bar = FeatureBar()
        layout.addWidget(self.feature_bar)

        self.partitions_panel = PartitionsPanel()
        layout.addWidget(self.partitions_panel)

    def set_view(self, view: backend.DeviceView) -> None:
        disk = view.disk
        self.model_label.setText(disk.model or disk.name)
        self.capacity_label.setText(
            _("Disk size: {size}").format(size=format_bytes(disk.size))
            if disk.size is not None else "")
        self.health_panel.set_view(view)
        self.tech_panel.set_view(view)
        self.ops_panel.set_view(view)
        self.feature_bar.set_view(view)
        self.partitions_panel.set_view(view)

    def clear(self) -> None:
        self.model_label.setText("-")
        self.capacity_label.setText("")
        for panel in (self.health_panel, self.tech_panel,
                      self.ops_panel, self.feature_bar):
            panel.set_view(backend.DeviceView(
                disk=backend.Disk(name="", path=""),
                health=backend.HEALTH_UNKNOWN, health_text="-",
                health_pct=None, temperature_c=None,
                tech={}, ops={}))
        self.partitions_panel.clear()
