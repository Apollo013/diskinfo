"""Tests für diskinfo.desktop – Config, Theme und Widget-Logik.

Die Qt-Widgets werden mit QT_QPA_PLATFORM=offscreen instanziiert,
sodass kein Display nötig ist. Ohne Qt-Bindings werden die
Widget-Tests übersprungen.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from diskinfo import backend  # noqa: E402
from diskinfo.model import Disk, FsUsage, Partition  # noqa: E402
from diskinfo.smart.model import (  # noqa: E402
    SMART_OK, SMART_WARNING, SmartReport, SmartTableRow)

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from diskinfo.desktop.qtapi import QtCore, QtGui, QtWidgets  # noqa: E402
    from diskinfo.desktop import config as dconfig  # noqa: E402
    from diskinfo.desktop import theme  # noqa: E402
    from diskinfo.desktop import details as ddetails  # noqa: E402
    from diskinfo.desktop.details import DetailsPanel  # noqa: E402
    from diskinfo.desktop.smartview import SmartTable  # noqa: E402
    from diskinfo.desktop.tiles import DiskTileBar  # noqa: E402
    _QT = True
except ImportError:
    _QT = False

_needs_qt = unittest.skipUnless(_QT, "Qt-Bindings nicht verfügbar")


def _make_app():
    return QtWidgets.QApplication.instance() \
        or QtWidgets.QApplication([])


def _disk(name="sda", **kw) -> Disk:
    base = dict(name=name, path=f"/dev/{name}",
                model="WDC Test 1TB", size=1000000000000)
    base.update(kw)
    return Disk(**base)


class TestConfig(unittest.TestCase):
    """Config-Persistenz über QSettings in isoliertem XDG_CONFIG_HOME."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="diskinfo-cfg-")
        self._old = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self._tmp

    def tearDown(self):
        if self._old is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self._old
        import shutil
        shutil.rmtree(self._tmp, ignore_errors=True)

    @_needs_qt
    def test_defaults(self):
        cfg = dconfig.Config()
        self.assertEqual(cfg.theme(), "light")
        self.assertEqual(cfg.selected_disk(), "")
        self.assertEqual(cfg.interval_index(),
                         dconfig.INTERVAL_MANUAL)
        self.assertEqual(cfg.language(), "")

    @_needs_qt
    def test_roundtrip(self):
        cfg = dconfig.Config()
        cfg.set_theme("dark")
        cfg.set_selected_disk("nvme0n1")
        cfg.set_interval_index(2)
        cfg.set_language("de")
        cfg2 = dconfig.Config()
        self.assertEqual(cfg2.theme(), "dark")
        self.assertEqual(cfg2.selected_disk(), "nvme0n1")
        self.assertEqual(cfg2.interval_index(), 2)
        self.assertEqual(cfg2.language(), "de")

    @_needs_qt
    def test_invalid_theme_falls_back(self):
        cfg = dconfig.Config()
        cfg.set_theme("neon")
        self.assertEqual(cfg.theme(), "light")


@_needs_qt
class TestTheme(unittest.TestCase):

    def test_status_colors_complete(self):
        for key in ("good", "caution", "bad", "unknown"):
            self.assertIn(key, theme.STATUS_COLORS)
            self.assertTrue(theme.STATUS_COLORS[key].startswith("#"))

    def test_palette_applied_per_theme(self):
        app = _make_app()
        for name in ("dark", "light"):
            theme.apply_theme(app, name)
            window = app.palette().color(QtGui.QPalette.ColorRole.Window)
            self.assertEqual(window.name(), theme.colors(name)["window"])
        self.assertNotEqual(theme.colors("dark")["window"],
                            theme.colors("light")["window"])

    def test_temp_color_ranges(self):
        self.assertEqual(ddetails._temp_color(20),
                         theme.STATUS_COLORS["good"])
        self.assertEqual(ddetails._temp_color(55),
                         theme.STATUS_COLORS["caution"])
        self.assertEqual(ddetails._temp_color(70),
                         theme.STATUS_COLORS["bad"])
        self.assertEqual(ddetails._temp_color(None),
                         theme.STATUS_COLORS["unknown"])


@_needs_qt
class TestTiles(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = _make_app()

    def test_set_disks_builds_tiles(self):
        bar = DiskTileBar()
        views = [backend.device_view(_disk("sda")),
                 backend.device_view(_disk("nvme0n1"))]
        bar.set_disks(views)
        self.assertEqual(len(bar._tiles), 2)
        self.assertIn("sda", bar._tiles)
        self.assertIn("nvme0n1", bar._tiles)

    def test_select_disk(self):
        bar = DiskTileBar()
        views = [backend.device_view(_disk("sda")),
                 backend.device_view(_disk("nvme0n1"))]
        bar.set_disks(views)
        bar.select_disk("nvme0n1", emit=False)
        self.assertEqual(bar.selected, "nvme0n1")
        self.assertTrue(bar._tiles["nvme0n1"]._active)
        self.assertFalse(bar._tiles["sda"]._active)

    def test_selection_preserved_on_refresh(self):
        bar = DiskTileBar()
        views = [backend.device_view(_disk("sda")),
                 backend.device_view(_disk("nvme0n1"))]
        bar.set_disks(views)
        bar.select_disk("nvme0n1", emit=False)
        bar.set_disks(views)  # erneutes set_disks = Refresh
        self.assertEqual(bar.selected, "nvme0n1")

    def test_empty_disks(self):
        bar = DiskTileBar()
        bar.set_disks([])
        self.assertEqual(len(bar._tiles), 0)
        self.assertIsNone(bar.selected)


@_needs_qt
class TestDetailsPanel(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = _make_app()

    def test_set_view_populates(self):
        panel = DetailsPanel()
        d = _disk(model="Samsung SSD 980 PRO", tran="nvme",
                  rota=False, serial="S5GX")
        d.smart = SmartReport(protocol="NVMe", status=SMART_OK,
                              entries=[])
        panel.set_view(backend.device_view(d))
        self.assertIn("980 PRO", panel.model_label.text())

    def test_clear(self):
        panel = DetailsPanel()
        panel.clear()
        self.assertEqual(panel.model_label.text(), "-")

    def test_partitions_table_populates(self):
        panel = DetailsPanel()
        d = _disk()
        d.partitions = [
            Partition(name="sda1", path="/dev/sda1", size=1024**3,
                      fstype="vfat", label="EFI",
                      mountpoints=["/boot/efi"],
                      usage={"/boot/efi": FsUsage(
                          size=1024**3, used=100 * 1024**2,
                          avail=924 * 1024**2, percent=10)}),
            Partition(name="sda2", path="/dev/sda2", size=500 * 1024**3,
                      fstype="ext4", label=None,
                      mountpoints=["/"],
                      usage={"/": FsUsage(
                          size=500 * 1024**3, used=400 * 1024**3,
                          avail=100 * 1024**3, percent=80)}),
            Partition(name="sda3", path="/dev/sda3", size=1024**3,
                      fstype=None, label=None, mountpoints=[]),
        ]
        panel.set_view(backend.device_view(d))
        table = panel.partitions_panel.table
        self.assertEqual(table.rowCount(), 3)
        self.assertEqual(table.item(0, 0).text(), "sda1")
        self.assertEqual(table.item(0, 6).text(), "/boot/efi")
        self.assertEqual(table.item(1, 4).text(), "80%")
        from diskinfo.i18n import _
        self.assertEqual(table.item(2, 6).text(), _("NOT MOUNTED"))
        # Belegungsfarbe: 80 % -> warn, 10 % -> good
        warn = QtGui.QColor(table.item(1, 4).foreground().color())
        good = QtGui.QColor(table.item(0, 4).foreground().color())
        self.assertNotEqual(warn, good)
        panel.clear()
        self.assertEqual(table.rowCount(), 0)


@_needs_qt
class TestSmartTable(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = _make_app()

    def test_set_report_fills_rows(self):
        table = SmartTable()
        rep = SmartReport(protocol="NVMe", status=SMART_OK, table=[
            SmartTableRow(attr_id="0x02", name="Composite Temperature",
                          value="41 °C", raw="0x29", numeric=41.0),
            SmartTableRow(attr_id="0x03", name="Available Spare",
                          value="100 %", raw="100", numeric=100.0)])
        table.set_report(rep)
        self.assertEqual(table.rowCount(), 2)

    def test_set_report_none_clears(self):
        table = SmartTable()
        rep = SmartReport(protocol="ATA", status=SMART_OK, table=[
            SmartTableRow(attr_id="0x05", name="Reallocated",
                          value="100", raw="100")])
        table.set_report(rep)
        table.set_report(None)
        self.assertEqual(table.rowCount(), 0)

    def test_status_column_colored(self):
        table = SmartTable()
        rep = SmartReport(protocol="ATA", status=SMART_WARNING, table=[
            SmartTableRow(attr_id="0x05", name="Reallocated",
                          value="100", raw="100",
                          status=SMART_WARNING)])
        table.set_report(rep)
        item = table.item(0, 0)
        self.assertIsNotNone(item.background().color())


@_needs_qt
class TestPainting(unittest.TestCase):
    """Rendern erzwingen – Fehler in paintEvent fallen sonst erst am
    echten Bildschirm auf (z. B. PySide6-only-Attribute unter PyQt6)."""

    @classmethod
    def setUpClass(cls):
        cls.app = _make_app()

    def test_good_is_blue(self):
        color = QtGui.QColor(theme.STATUS_COLORS["good"])
        self.assertGreater(color.blue(), color.green())
        self.assertGreater(color.blue(), color.red())

    def test_status_orb_paints_all_states(self):
        from diskinfo.desktop.tiles import StatusOrb
        for health in ("good", "caution", "bad", "unknown"):
            orb = StatusOrb(health)
            image = orb.grab().toImage()
            self.assertFalse(image.isNull(), health)

    def test_tile_bar_paints(self):
        bar = DiskTileBar()
        bar.resize(800, 110)
        bar.set_disks([backend.device_view(_disk("sda")),
                       backend.device_view(_disk("nvme0n1"))])
        self.assertFalse(bar.grab().isNull())


@_needs_qt
class TestSmartTableSorting(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = _make_app()

    def _column(self, table, col):
        return [table.item(r, col).text() for r in range(table.rowCount())]

    def test_numeric_sort_raw_and_id(self):
        table = SmartTable()
        table.set_report(SmartReport(protocol="ATA", status=SMART_OK,
                                     table=[
            SmartTableRow(attr_id="0x0C", name="A", value="9", raw="9",
                          numeric=9),
            SmartTableRow(attr_id="0x09", name="B", value="10", raw="10",
                          numeric=10),
            SmartTableRow(attr_id="0xC2", name="C", value="100",
                          raw="100", numeric=100)]))
        table.sortItems(3, QtCore.Qt.SortOrder.AscendingOrder)
        self.assertEqual(self._column(table, 3), ["9", "10", "100"])
        table.sortItems(1, QtCore.Qt.SortOrder.AscendingOrder)
        self.assertEqual(self._column(table, 1), ["0x09", "0x0C", "0xC2"])

    def test_row_object_survives_sorting(self):
        table = SmartTable()
        rows = [SmartTableRow(attr_id="0x05", name="Z", value="1",
                              raw="1", numeric=1),
                SmartTableRow(attr_id="0x01", name="A", value="2",
                              raw="2", numeric=2)]
        table.set_report(SmartReport(protocol="ATA", status=SMART_OK,
                                     table=rows))
        table.sortItems(1, QtCore.Qt.SortOrder.AscendingOrder)
        row = table.item(0, 2).data(QtCore.Qt.ItemDataRole.UserRole)
        self.assertEqual(row.attr_id, "0x01")


@_needs_qt
class TestMainWindow(unittest.TestCase):
    """Smoke-Test des Hauptfensters mit simuliertem Scan (ohne pkexec)."""

    @classmethod
    def setUpClass(cls):
        cls.app = _make_app()

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="diskinfo-cfg-")
        self._old = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self._tmp

    def tearDown(self):
        if self._old is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self._old
        import shutil
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _wait_for_scan(self, window):
        import time
        deadline = time.monotonic() + 10
        while window._worker is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()

    def test_scan_shows_tiles_and_smart(self):
        from unittest import mock
        from diskinfo.desktop.mainwindow import MainWindow
        d = _disk("nvme0n1", model="Samsung SSD 990 PRO")
        d.smart = SmartReport(protocol="NVMe", status=SMART_OK, table=[
            SmartTableRow(attr_id="0x03", name="Available Spare",
                          value="100 %", raw="100", numeric=100)])
        fake = backend.ScanResult(disks=[d, _disk("sda")])
        with mock.patch.object(backend, "scan_disks", return_value=fake):
            window = MainWindow(self.app, privileged=False)
            window.show()
            self._wait_for_scan(window)
            self.assertEqual(set(window.tile_bar._tiles),
                             {"nvme0n1", "sda"})
            self.assertEqual(window.smart_table.rowCount(), 1)
            self.assertFalse(window.grab().isNull())
            window.tile_bar.select_disk("sda")
            self.assertEqual(window.smart_table.rowCount(), 0)
            window.refresh_all()
            self._wait_for_scan(window)
            self.assertEqual(window.tile_bar.selected, "sda")
            window.close()

    def test_scan_exception_does_not_crash(self):
        from unittest import mock
        from diskinfo.desktop.mainwindow import MainWindow
        with mock.patch.object(backend, "scan_disks",
                               side_effect=RuntimeError("boom")):
            window = MainWindow(self.app, privileged=False)
            self._wait_for_scan(window)
            self.assertIn("boom", window.statusBar().currentMessage())
            window.close()

    def test_auto_refresh_checkbox_follows_interval(self):
        from unittest import mock
        from diskinfo.desktop.mainwindow import MainWindow
        with mock.patch.object(backend, "scan_disks",
                               return_value=backend.ScanResult()):
            window = MainWindow(self.app, privileged=False)
            self._wait_for_scan(window)
            window._set_interval(0)
            self.assertTrue(window.auto_action.isChecked())
            self.assertTrue(window._timer.isActive())
            window.auto_action.setChecked(False)
            self.assertEqual(window._config.interval_index(),
                             dconfig.INTERVAL_MANUAL)
            self.assertFalse(window._timer.isActive())
            window.close()


if __name__ == "__main__":
    unittest.main()
