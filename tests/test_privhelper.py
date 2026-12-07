"""Tests für den privilegierten SMART-Lesehelfer (ohne echtes pkexec)."""

from __future__ import annotations

import io
import os
import pickle
import sys
import unittest
from unittest import mock

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
sys.path.insert(0, SRC)

from diskinfo import backend, privhelper  # noqa: E402
from diskinfo.model import Disk  # noqa: E402

# Ersatz-Helfer: gleicher serve()-Code, aber ohne Root-Prüfung und mit
# simuliertem Scan
_FAKE_HELPER = (
    "import sys, os; sys.path.insert(0, {src!r});"
    "from diskinfo import backend, privhelper;"
    "from diskinfo.model import Disk;"
    "backend.scan_disks = lambda a=False: backend.ScanResult("
    "disks=[Disk(name='sda', path='/dev/sda')],"
    " warnings=[os.environ.get('LANGUAGE', '-'), str(a)]);"
    "sys.exit(privhelper.serve(sys.stdin.buffer, sys.stdout.buffer))"
).format(src=SRC)


class TestServe(unittest.TestCase):

    def _serve(self, requests: bytes):
        out = io.BytesIO()
        fake = backend.ScanResult(disks=[Disk(name="sda", path="/dev/sda")])
        with mock.patch.object(backend, "scan_disks",
                               return_value=fake) as scan:
            rc = privhelper.serve(io.BytesIO(requests), out)
        return rc, out.getvalue(), scan

    def test_scan_roundtrip(self):
        rc, data, scan = self._serve(b"scan 1 de\n")
        self.assertEqual(rc, 0)
        scan.assert_called_once_with(True)
        size = privhelper._HEADER.unpack(data[:4])[0]
        result = pickle.loads(data[4:4 + size])
        self.assertEqual(result.disks[0].name, "sda")

    def test_invalid_request_rejected(self):
        for bad in (b"rm -rf /\n", b"scan 2 de\n", b"scan 0 $(id)\n",
                    b"scan 0 de extra\n"):
            rc, data, scan = self._serve(bad)
            self.assertEqual(rc, 2, bad)
            self.assertEqual(data, b"")
            scan.assert_not_called()

    def test_main_requires_root(self):
        with mock.patch.object(os, "geteuid", return_value=1000):
            self.assertEqual(privhelper.main(), 1)


class TestSafeUnpickler(unittest.TestCase):

    def test_foreign_class_rejected(self):
        payload = pickle.dumps(io.BytesIO(b"x"))
        with self.assertRaises(pickle.UnpicklingError):
            privhelper._SafeUnpickler(io.BytesIO(payload)).load()

    def test_diskinfo_function_rejected(self):
        # Funktionen aus dem Paket (z. B. Befehlsausführung) sind tabu
        from diskinfo import collect

        class Evil:
            def __reduce__(self):
                return (collect._run, (["true"],))

        payload = pickle.dumps(Evil())
        with self.assertRaises(pickle.UnpicklingError):
            privhelper._SafeUnpickler(io.BytesIO(payload)).load()

    def test_full_scan_result_roundtrip(self):
        from diskinfo.model import Disk, FsUsage, Partition
        from diskinfo.smart.model import (SmartEntry, SmartReport,
                                          SmartTableRow)
        part = Partition(name="sda1", path="/dev/sda1",
                         mountpoints=["/"], usage={"/": FsUsage(1, 2, 3, 4)})
        disk = Disk(name="sda", path="/dev/sda", partitions=[part],
                    smart=SmartReport("ATA", "ok",
                                      entries=[SmartEntry("k", "v")],
                                      table=[SmartTableRow("0x05", "n",
                                                           "v", "0")]))
        payload = pickle.dumps(backend.ScanResult(disks=[disk]), protocol=4)
        result = privhelper._SafeUnpickler(io.BytesIO(payload)).load()
        self.assertEqual(result.disks[0], disk)

    def test_diskinfo_class_allowed(self):
        payload = pickle.dumps(backend.ScanResult(warnings=["w"]))
        result = privhelper._SafeUnpickler(io.BytesIO(payload)).load()
        self.assertEqual(result.warnings, ["w"])


class TestPrivilegedScanner(unittest.TestCase):

    def test_scan_via_helper_process(self):
        scanner = privhelper.PrivilegedScanner(
            [sys.executable, "-c", _FAKE_HELPER])
        try:
            with mock.patch.dict(os.environ, {"LANGUAGE": "fr:en"}):
                first = scanner.scan(include_all=True)
            second = scanner.scan()
            self.assertEqual(first.disks[0].path, "/dev/sda")
            self.assertEqual(first.warnings, ["fr", "True"])
            self.assertEqual(second.warnings[1], "False")
            self.assertTrue(scanner.authorized)  # Prozess bleibt aktiv
        finally:
            scanner.close()
        self.assertFalse(scanner.authorized)

    def test_dismissed_dialog_marks_denied(self):
        scanner = privhelper.PrivilegedScanner(
            [sys.executable, "-c", "import sys; sys.exit(126)"])
        with self.assertRaises(privhelper.HelperError) as ctx:
            scanner.scan()
        self.assertTrue(ctx.exception.denied)
        self.assertTrue(scanner.denied)
        # kein erneuter Passwortdialog bis reset()
        with mock.patch.object(scanner, "_start") as start:
            with self.assertRaises(privhelper.HelperError):
                scanner.scan()
            start.assert_not_called()
        scanner.reset()
        self.assertFalse(scanner.denied)

    def test_helper_crash_reports_detail(self):
        scanner = privhelper.PrivilegedScanner(
            [sys.executable, "-c",
             "import sys; sys.stderr.write('kaputt'); sys.exit(3)"])
        with self.assertRaises(privhelper.HelperError) as ctx:
            scanner.scan()
        self.assertFalse(ctx.exception.denied)
        self.assertIn("kaputt", str(ctx.exception))

    def test_without_pkexec(self):
        with mock.patch.object(privhelper.shutil, "which",
                               return_value=None):
            scanner = privhelper.PrivilegedScanner()
        self.assertFalse(scanner.available)
        with self.assertRaises(privhelper.HelperError) as ctx:
            scanner.scan()
        self.assertTrue(ctx.exception.denied)

    def test_helper_command_installed_vs_source(self):
        with mock.patch.object(privhelper.shutil, "which",
                               return_value="/usr/bin/pkexec"), \
                mock.patch.object(privhelper, "_running_installed",
                                  return_value=True), \
                mock.patch.object(privhelper.os.path, "exists",
                                  return_value=True):
            self.assertEqual(privhelper.helper_command(),
                             ["/usr/bin/pkexec", privhelper.HELPER_PATH])
        with mock.patch.object(privhelper.shutil, "which",
                               return_value="/usr/bin/pkexec"), \
                mock.patch.object(privhelper, "_running_installed",
                                  return_value=False):
            cmd = privhelper.helper_command()
        self.assertEqual(cmd[:2], ["/usr/bin/pkexec", "/usr/bin/env"])
        self.assertTrue(cmd[2].startswith("PYTHONPATH="))
        self.assertEqual(cmd[-2:], ["-m", "diskinfo.privhelper"])


if __name__ == "__main__":
    unittest.main()
