"""Tests für die tkinter-GUI (diskinfo.gui).

Die GUI selbst braucht ein Display und wird hier nicht gestartet;
geprüft werden diedatenaufbereitung-Helfer und der ``--gui``-Kommandozeilenpfad
(cli.main reicht an gui.main weiter, das gemockt wird).
"""

from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from diskinfo import cli, collect, smart  # noqa: E402
from diskinfo.model import Disk  # noqa: E402
from diskinfo.smart.model import (  # noqa: E402
    SMART_CRITICAL, SMART_OK, SMART_UNAVAILABLE, SMART_WARNING,
    SmartEntry, SmartReport)

try:
    from diskinfo import gui  # noqa: E402
except ImportError:  # tkinter/python3-tk nicht installiert
    gui = None

from test_diskinfo import SATA_DISK, make_fake_run  # noqa: E402

_needs_gui = unittest.skipIf(gui is None,
                             "tkinter (python3-tk) nicht verfügbar")


def _disk(**kwargs) -> Disk:
    base = dict(name="sda", path="/dev/sda",
                model="WDC Test 1TB", size=1000000000000)
    base.update(kwargs)
    return Disk(**base)


def _report(status=SMART_OK, entries=None, **kw) -> SmartReport:
    return SmartReport(protocol=kw.pop("protocol", "ATA"),
                       status=status,
                       entries=entries or [], **kw)


@_needs_gui
class TestGuiHelpers(unittest.TestCase):

    def test_disk_label(self):
        label = gui._disk_label(_disk())
        self.assertIn("sda", label)
        self.assertIn("WDC Test 1TB", label)
        self.assertIn("931.3", label)  # format_bytes(1e12)

    def test_disk_label_without_model(self):
        label = gui._disk_label(_disk(model=None, size=None))
        self.assertIn("sda", label)
        self.assertNotIn("None", label)

    def test_smart_status_text_with_overall(self):
        rep = _report(entries=[SmartEntry("overall_health",
                                          "Good (100 %)")])
        self.assertEqual(gui._smart_status_text(rep),
                         "SMART (ATA): Good (100 %)")

    def test_smart_status_text_without_overall(self):
        rep = _report(status=SMART_WARNING)
        text = gui._smart_status_text(rep)
        self.assertTrue(text.startswith("SMART (ATA): "))
        self.assertNotIn("Good", text)

    def test_smart_status_text_unavailable(self):
        rep = SmartReport.unavailable("ATA", "permission", "no access")
        self.assertIn("NOT AVAILABLE", gui._smart_status_text(rep))

    def test_smart_rows_with_note(self):
        rep = _report(entries=[
            SmartEntry("ssd_wear_level", "0xE6: 0 (raw 100)",
                       note="vendor-specific attribute")])
        rows = gui._smart_rows(rep)
        self.assertEqual(len(rows), 1)
        label, value = rows[0]
        self.assertIn("vendor-specific", value)

    def test_status_colors_cover_all(self):
        for status in (SMART_OK, SMART_WARNING, SMART_CRITICAL,
                       SMART_UNAVAILABLE):
            self.assertTrue(gui._status_color(status).startswith("#"))


@_needs_gui
class TestGuiFlag(unittest.TestCase):

    def test_gui_tk_flag_calls_gui_main(self):
        """--gui-tk startet die tkinter-Variante."""
        fake = make_fake_run([SATA_DISK])
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(collect, "_run", side_effect=fake), \
                mock.patch.object(smart, "collect", lambda d: None), \
                mock.patch.object(gui, "main", return_value=0) as m, \
                redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(["--gui-tk"])
        self.assertEqual(rc, 0)
        m.assert_called_once_with()

    def test_gui_tk_flag_parsed(self):
        args = cli.build_parser().parse_args(["--gui-tk"])
        self.assertTrue(args.gui_tk)
        self.assertFalse(args.gui)


class TestDesktopFlag(unittest.TestCase):
    """--gui startet die Qt-Desktop-App (PySide6/PyQt6)."""

    def test_gui_flag_calls_desktop_main(self):
        try:
            from diskinfo.desktop import app as desktop_app
        except ImportError:
            self.skipTest("Qt-Bindings (PySide6/PyQt6) nicht verfügbar")
        fake = make_fake_run([SATA_DISK])
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(collect, "_run", side_effect=fake), \
                mock.patch.object(smart, "collect", lambda d: None), \
                mock.patch.object(desktop_app, "main",
                                  return_value=0) as m, \
                redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(["--gui"])
        self.assertEqual(rc, 0)
        m.assert_called_once_with()

    def test_gui_flag_parsed(self):
        args = cli.build_parser().parse_args(["--gui"])
        self.assertTrue(args.gui)
        self.assertFalse(args.gui_tk)

    def test_gui_missing_qt_shows_error(self):
        """Ohne Qt-Bindings: verständliche Fehlermeldung, rc=1."""
        fake = make_fake_run([SATA_DISK])
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(collect, "_run", side_effect=fake), \
                mock.patch.object(smart, "collect", lambda d: None), \
                mock.patch.dict(sys.modules,
                                {"diskinfo.desktop": None,
                                 "diskinfo.desktop.app": None}), \
                redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(["--gui"])
        self.assertEqual(rc, 1)
        self.assertIn("PySide6", err.getvalue())


if __name__ == "__main__":
    unittest.main()


@_needs_gui
class TestTkPrivilegedCollect(unittest.TestCase):
    """Erfassung über den Root-Lesehelfer (ohne Display)."""

    def _app(self, priv, use_priv=True):
        app = gui.DiskInfoApp.__new__(gui.DiskInfoApp)
        app._priv = priv
        app._use_priv = use_priv
        return app

    def test_uses_helper_when_enabled(self):
        from diskinfo import backend
        priv = mock.Mock()
        priv.scan.return_value = backend.ScanResult(disks=[_disk()])
        disks, notice = self._app(priv)._collect_disks()
        self.assertEqual([d.name for d in disks], ["sda"])
        self.assertIsNone(notice)

    def test_helper_denied_falls_back_without_root(self):
        from diskinfo import privhelper
        priv = mock.Mock()
        priv.scan.side_effect = privhelper.HelperError("denied", True)
        with mock.patch.object(collect, "lsblk_blockdevices",
                               return_value=[_disk()]), \
                mock.patch.object(collect, "add_usage"), \
                mock.patch.object(smart, "collect"):
            disks, notice = self._app(priv)._collect_disks()
        self.assertEqual([d.name for d in disks], ["sda"])
        self.assertEqual(notice, "denied")

    def test_helper_not_used_until_requested(self):
        priv = mock.Mock()
        with mock.patch.object(collect, "lsblk_blockdevices",
                               return_value=[]), \
                mock.patch.object(collect, "add_usage"), \
                mock.patch.object(smart, "collect"):
            self._app(priv, use_priv=False)._collect_disks()
        priv.scan.assert_not_called()
