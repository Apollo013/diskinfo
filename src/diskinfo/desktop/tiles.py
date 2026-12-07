"""Bereich B: horizontale Festplattenübersicht (Kacheln).

Jede physische Festplatte erhält eine anklickbare Kachel mit
rundem Statusindikator, Gesundheitswort, Temperatur und
Gerätenamen – angelehnt an die CrystalDiskInfo-Übersicht. Die Leiste
ist bei vielen Laufwerken horizontal scrollbar.
"""

from __future__ import annotations

import math

from .. import backend
from ..i18n import _
from .qtapi import QtCore, QtGui, QtWidgets, Signal
from .details import _temp_health
from .theme import STATUS_COLORS, STATUS_TEXT, badge_style

_HEALTH_WORDS = {
    backend.HEALTH_GOOD: "Good",
    backend.HEALTH_CAUTION: "Caution",
    backend.HEALTH_BAD: "Bad",
    backend.HEALTH_UNKNOWN: "Unknown",
}


class StatusOrb(QtWidgets.QWidget):
    """Runder Statusindikator: farbiger Ring + Symbol."""

    _SIZE = 44

    def __init__(self, health: str, parent=None) -> None:
        super().__init__(parent)
        self.health = health
        self.setFixedSize(self._SIZE, self._SIZE)

    def paintEvent(self, event) -> None:
        # Painter immer beenden – ein offener QPainter nach einer
        # Exception lässt Qt beim nächsten Repaint abstürzen.
        painter = QtGui.QPainter(self)
        try:
            self._paint(painter)
        finally:
            painter.end()

    def _paint(self, painter) -> None:
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        color = QtGui.QColor(STATUS_COLORS.get(self.health,
                                               STATUS_COLORS["unknown"]))
        rect = self.rect().adjusted(3, 3, -3, -3)
        # Gefüllter Kreis in Statusfarbe (auf hellem wie dunklem Grund
        # sichtbar), Symbol in Kontrastfarbe
        painter.setPen(QtGui.QPen(color.darker(130), 2))
        painter.setBrush(color)
        painter.drawEllipse(rect)
        center = rect.center()
        symbol_color = QtGui.QColor(STATUS_TEXT.get(self.health,
                                                    "#ffffff"))
        pen = QtGui.QPen(symbol_color, 3)
        pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        if self.health == "good":
            # Häkchen
            painter.drawLine(int(center.x() - 8), int(center.y()),
                             int(center.x() - 2), int(center.y() + 7))
            painter.drawLine(int(center.x() - 2), int(center.y() + 7),
                             int(center.x() + 9), int(center.y() - 8))
        elif self.health == "caution":
            # Ausrufezeichen
            painter.drawLine(int(center.x()), int(center.y() - 8),
                             int(center.x()), int(center.y() + 4))
            painter.drawPoint(int(center.x()), int(center.y() + 9))
        elif self.health == "bad":
            # Kreuz
            painter.drawLine(int(center.x() - 7), int(center.y() - 7),
                             int(center.x() + 7), int(center.y() + 7))
            painter.drawLine(int(center.x() + 7), int(center.y() - 7),
                             int(center.x() - 7), int(center.y() + 7))
        else:
            # Fragezeichen
            font = painter.font()
            font.setPixelSize(20)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, "?")


class DiskTile(QtWidgets.QFrame):
    """Eine anklickbare Festplatten-Kachel."""

    clicked = Signal(str)   # disk.name

    def __init__(self, view: backend.DeviceView, parent=None) -> None:
        super().__init__(parent)
        self.disk_name = view.disk.name
        self.setObjectName("DiskTile")
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._active = False
        self._build(view)

    # ------------------------------------------------------------------
    def _build(self, view: backend.DeviceView) -> None:
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(10)

        orb = StatusOrb(view.health)
        orb.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed,
                          QtWidgets.QSizePolicy.Policy.Fixed)
        layout.addWidget(orb, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        texts = QtWidgets.QVBoxLayout()
        texts.setSpacing(1)
        layout.addLayout(texts, 1)

        # Farbiges Badge: Gesundheit + Temperatur (CrystalDiskInfo-Stil)
        health_word = _(_HEALTH_WORDS.get(view.health, "Unknown"))
        temp = (f"{view.temperature_c:.0f} °C"
                if view.temperature_c is not None else "-- °C")
        self.health_label = QtWidgets.QLabel(health_word)
        self.health_label.setStyleSheet(
            badge_style(view.health, 13, 4, "2px 8px"))
        self.temp_label = QtWidgets.QLabel(temp)
        self.temp_label.setStyleSheet(
            badge_style(_temp_health(view.temperature_c), 13, 4,
                        "2px 8px"))
        badges = QtWidgets.QHBoxLayout()
        badges.setSpacing(4)
        badges.addWidget(self.health_label)
        badges.addWidget(self.temp_label)
        badges.addStretch(1)
        texts.addLayout(badges)

        name = view.disk.name
        mount = next((mp for p in view.disk.partitions for mp in
                      p.mountpoints), None)
        subtitle = mount or view.disk.model or ""
        self.name_label = QtWidgets.QLabel(name)
        self.name_label.setObjectName("FieldValue")
        texts.addWidget(self.name_label)
        if subtitle:
            sub = QtWidgets.QLabel(subtitle)
            sub.setObjectName("Muted")
            sub.setToolTip(subtitle)
            texts.addWidget(sub)

        self.setMinimumWidth(190)
        self.setMaximumWidth(280)

    # ------------------------------------------------------------------
    def set_active(self, active: bool) -> None:
        self._active = active
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.clicked.emit(self.disk_name)
        super().mousePressEvent(event)

    def sizeHint(self):  # noqa: N802 - Qt-Konvention
        return QtCore.QSize(220, 96)


class DiskTileBar(QtWidgets.QScrollArea):
    """Horizontal scrollbar-fähige Leiste aller Disk-Kacheln."""

    disk_selected = Signal(str)   # disk.name

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMaximumHeight(132)
        self.setMinimumHeight(112)

        self._container = QtWidgets.QWidget()
        self._layout = QtWidgets.QHBoxLayout(self._container)
        self._layout.setContentsMargins(6, 6, 6, 6)
        self._layout.setSpacing(8)
        self._layout.addStretch(1)
        self.setWidget(self._container)

        self._tiles: dict[str, DiskTile] = {}
        self._selected: str | None = None


    # ------------------------------------------------------------------
    def set_disks(self, views: list[backend.DeviceView]) -> None:
        """Ersetzt alle Kacheln; Auswahl bleibt erhalten."""
        while self._layout.count() > 1:  # Stretch am Ende behalten
            item = self._layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._tiles.clear()
        for view in views:
            tile = DiskTile(view, self._container)
            tile.clicked.connect(self._on_tile_clicked)
            self._layout.insertWidget(self._layout.count() - 1, tile)
            self._tiles[view.disk.name] = tile
        # Auswahl wiederherstellen oder erste Kachel wählen
        if self._selected in self._tiles:
            self._mark_active(self._selected)
        elif self._tiles:
            first = next(iter(self._tiles))
            self.select_disk(first, emit=False)
        else:
            self._selected = None

    def select_disk(self, name: str, emit: bool = True) -> None:
        """Markiert eine Kachel aktiv (gelbe Unterstreichung)."""
        if name not in self._tiles:
            return
        self._selected = name
        self._mark_active(name)
        if emit:
            self.disk_selected.emit(name)

    @property
    def selected(self) -> str | None:
        return self._selected

    # ------------------------------------------------------------------
    def _mark_active(self, name: str) -> None:
        for tile_name, tile in self._tiles.items():
            tile.setProperty("active", tile_name == name)
            tile.set_active(tile_name == name)

    def _on_tile_clicked(self, name: str) -> None:
        self.select_disk(name)
