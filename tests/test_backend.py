"""Tests für diskinfo.backend – die GUI-unabhängige Datenschnittstelle.

Geprüft werden health_category, health_percent, temperature_celsius,
technical_info, operating_stats, feature_list und device_view gegen
simulierte Disk/SmartReport-Objekte (ATA, NVMe, nicht verfügbar).
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from diskinfo import backend  # noqa: E402
from diskinfo.model import Disk, Partition  # noqa: E402
from diskinfo.smart.model import (  # noqa: E402
    SMART_CRITICAL, SMART_OK, SMART_UNAVAILABLE, SMART_WARNING,
    SmartEntry, SmartReport, SmartTableRow)


def _disk(**kw) -> Disk:
    base = dict(name="sda", path="/dev/sda", model="WDC Test 1TB",
                size=1000000000000)
    base.update(kw)
    return Disk(**base)


def _entry(key, value, numeric=None, note=None):
    return SmartEntry(key=key, value=value, numeric=numeric, note=note)


class TestHealthCategory(unittest.TestCase):

    def test_no_smart_is_unknown(self):
        self.assertEqual(backend.health_category(_disk()),
                         backend.HEALTH_UNKNOWN)

    def test_ok_is_good(self):
        d = _disk(smart=SmartReport(protocol="ATA", status=SMART_OK))
        self.assertEqual(backend.health_category(d), backend.HEALTH_GOOD)

    def test_warning_is_caution(self):
        d = _disk(smart=SmartReport(protocol="ATA",
                                    status=SMART_WARNING))
        self.assertEqual(backend.health_category(d),
                         backend.HEALTH_CAUTION)

    def test_critical_is_bad(self):
        d = _disk(smart=SmartReport(protocol="ATA",
                                    status=SMART_CRITICAL))
        self.assertEqual(backend.health_category(d), backend.HEALTH_BAD)

    def test_unavailable_is_unknown(self):
        rep = SmartReport.unavailable("ATA", "permission", "no access")
        d = _disk(smart=rep)
        self.assertEqual(backend.health_category(d),
                         backend.HEALTH_UNKNOWN)


class TestHealthPercent(unittest.TestCase):

    def test_life_remaining_preferred(self):
        rep = SmartReport(protocol="NVMe", status=SMART_OK, entries=[
            _entry("overall_health", "Good (50 %)", 50),
            _entry("life_remaining", "88 %", 88)])
        d = _disk(smart=rep)
        self.assertEqual(backend.health_percent(d), 88)

    def test_overall_health_fallback(self):
        rep = SmartReport(protocol="ATA", status=SMART_OK, entries=[
            _entry("overall_health", "Good (73 %)", 73)])
        d = _disk(smart=rep)
        self.assertEqual(backend.health_percent(d), 73)

    def test_none_when_no_numeric(self):
        rep = SmartReport(protocol="ATA", status=SMART_OK, entries=[
            _entry("overall_health", "Good")])
        d = _disk(smart=rep)
        self.assertIsNone(backend.health_percent(d))

    def test_none_without_smart(self):
        self.assertIsNone(backend.health_percent(_disk()))


class TestTemperature(unittest.TestCase):

    def test_temperature_entry(self):
        rep = SmartReport(protocol="NVMe", status=SMART_OK, entries=[
            _entry("temperature", "41 °C", 41)])
        d = _disk(smart=rep)
        self.assertEqual(backend.temperature_celsius(d), 41)

    def test_temp_sensor_fallback(self):
        rep = SmartReport(protocol="NVMe", status=SMART_OK, entries=[
            _entry("temp_sensor_1", "35 °C", 35)])
        d = _disk(smart=rep)
        self.assertEqual(backend.temperature_celsius(d), 35)

    def test_none_without_smart(self):
        self.assertIsNone(backend.temperature_celsius(_disk()))


class TestInterfaceAndTransfer(unittest.TestCase):

    def test_tran_preferred(self):
        d = _disk(tran="nvme", smart=SmartReport(
            protocol="NVMe", status=SMART_OK))
        self.assertEqual(backend.interface_name(d), "NVME")

    def test_protocol_fallback(self):
        d = _disk(smart=SmartReport(protocol="ATA", status=SMART_OK))
        self.assertEqual(backend.interface_name(d), "ATA")

    def test_transfer_mode_ata(self):
        rep = SmartReport(protocol="ATA", status=SMART_OK, entries=[
            _entry("sata_speed", "SATA 6.0 Gb/s")])
        d = _disk(smart=rep)
        self.assertEqual(backend.transfer_mode(d), "SATA 6.0 Gb/s")

    def test_transfer_mode_nvme(self):
        rep = SmartReport(protocol="NVMe", status=SMART_OK)
        d = _disk(smart=rep)
        self.assertEqual(backend.transfer_mode(d), "NVMe")


class TestTechnicalInfo(unittest.TestCase):

    def test_ata_fields(self):
        rep = SmartReport(protocol="ATA", status=SMART_OK, entries=[
            _entry("firmware_revision", "01.01A01"),
            _entry("serial_number", "WD-12345"),
            _entry("ata_version", "ACS-3")])
        d = _disk(smart=rep, serial="WD-12345", tran="sata",
                  wwn="wwn-0x5001", rota=True)
        d.partitions = [Partition(name="sda1", path="/dev/sda1",
                                  mountpoints=["/", "/boot"])]
        info = backend.technical_info(d)
        self.assertEqual(info["firmware"], "01.01A01")
        self.assertEqual(info["serial_number"], "WD-12345")
        self.assertEqual(info["wwn"], "wwn-0x5001")
        self.assertEqual(info["interface"], "SATA")
        self.assertEqual(info["device_path"], "/dev/sda")
        self.assertEqual(info["partitions"], "sda1")
        self.assertEqual(info["mountpoints"], "/, /boot")
        self.assertEqual(info["standard"], "ACS-3")

    def test_no_firmware_fallback_to_serial(self):
        """Firmware darf nicht auf die Seriennummer zurückfallen."""
        rep = SmartReport(protocol="ATA", status=SMART_OK, entries=[
            _entry("serial_number", "SN-999")])
        d = _disk(smart=rep, serial="SN-999")
        with mock.patch.object(backend, "_sysfs_device_text",
                               return_value=None):
            info = backend.technical_info(d)
        self.assertIsNone(info["firmware"])
        self.assertEqual(info["serial_number"], "SN-999")

    def test_firmware_sysfs_fallback(self):
        """Ohne SMART-Eintrag kommt die Firmware aus sysfs."""
        rep = SmartReport(protocol="NVMe", status=SMART_OK, entries=[])
        d = _disk(smart=rep, path="/dev/nvme0n1", tran="nvme")

        def fake_sysfs(disk, attr):
            return {"firmware_rev": "4B2QJXD7"}.get(attr)

        with mock.patch.object(backend, "_sysfs_device_text",
                               side_effect=fake_sysfs):
            info = backend.technical_info(d)
        self.assertEqual(info["firmware"], "4B2QJXD7")

    def test_smart_firmware_beats_sysfs(self):
        rep = SmartReport(protocol="ATA", status=SMART_OK, entries=[
            _entry("firmware_revision", "540500WD")])
        d = _disk(smart=rep)
        with mock.patch.object(backend, "_sysfs_device_text",
                               return_value="00WD") as sysfs:
            info = backend.technical_info(d)
        self.assertEqual(info["firmware"], "540500WD")
        sysfs.assert_not_called()

    def test_empty_partitions_none(self):
        info = backend.technical_info(_disk())
        self.assertIsNone(info["partitions"])
        self.assertIsNone(info["mountpoints"])


class TestOperatingStats(unittest.TestCase):

    def test_ata_ops(self):
        rep = SmartReport(protocol="ATA", status=SMART_OK, entries=[
            _entry("host_reads", "1,234"),
            _entry("total_host_writes", "5,678"),
            _entry("power_cycle_count", "42"),
            _entry("power_on_hours", "10,000")])
        d = _disk(smart=rep, rota=True)
        ops = backend.operating_stats(d)
        self.assertEqual(ops["host_reads"], "1,234")
        self.assertEqual(ops["host_writes"], "5,678")
        self.assertEqual(ops["power_on_count"], "42")
        self.assertEqual(ops["power_on_hours"], "10,000")

    def test_nvme_ops(self):
        rep = SmartReport(protocol="NVMe", status=SMART_OK, entries=[
            _entry("data_units_read", "1000000"),
            _entry("data_units_written", "2000000"),
            _entry("power_cycles", "99"),
            _entry("power_on_hours", "5000")])
        d = _disk(smart=rep)
        ops = backend.operating_stats(d)
        self.assertEqual(ops["host_reads"], "1000000")
        self.assertEqual(ops["host_writes"], "2000000")
        self.assertEqual(ops["power_on_count"], "99")

    def test_rotation_from_rota_flag(self):
        self.assertEqual(backend.rotation_text(_disk(rota=False)),
                         "SSD")
        self.assertTrue(backend.rotation_text(_disk(rota=True)))

    def test_ops_all_none_without_smart(self):
        ops = backend.operating_stats(_disk())
        for key in ("host_reads", "host_writes", "power_on_count",
                    "power_on_hours"):
            self.assertIsNone(ops[key])


class TestFeatures(unittest.TestCase):

    def test_ata_features_filtered(self):
        rep = SmartReport(protocol="ATA", status=SMART_OK, entries=[
            _entry("lba48", "supported"),
            _entry("ncq", "supported"),
            _entry("trim", "supported"),
            _entry("gpl", "not supported")])
        d = _disk(smart=rep)
        feats = backend.feature_list(d)
        self.assertTrue(any("LBA" in f for f in feats))
        self.assertTrue(any("NCQ" in f for f in feats))
        self.assertTrue(any("TRIM" in f for f in feats))
        self.assertFalse(any("GPL" in f for f in feats))

    def test_no_features_for_nvme(self):
        rep = SmartReport(protocol="NVMe", status=SMART_OK)
        self.assertEqual(backend.feature_list(_disk(smart=rep)), [])


class TestDeviceView(unittest.TestCase):

    def test_full_view(self):
        rep = SmartReport(protocol="NVMe", status=SMART_OK, entries=[
            _entry("overall_health", "Good (90 %)"),
            _entry("life_remaining", "90 %", 90),
            _entry("temperature", "40 °C", 40)])
        d = _disk(smart=rep, tran="nvme", rota=False)
        view = backend.device_view(d)
        self.assertEqual(view.health, backend.HEALTH_GOOD)
        self.assertEqual(view.health_pct, 90)
        self.assertEqual(view.temperature_c, 40)
        self.assertEqual(view.disk, d)

    def test_smart_error_propagated(self):
        rep = SmartReport.unavailable("ATA", "permission", "no access")
        view = backend.device_view(_disk(smart=rep))
        self.assertEqual(view.smart_error, "no access")

    def test_health_text_fallback(self):
        rep = SmartReport(protocol="ATA", status=SMART_WARNING)
        view = backend.device_view(_disk(smart=rep))
        self.assertTrue(view.health_text)  # nicht leer


class TestScanResult(unittest.TestCase):

    def test_scan_disks_collect_error(self):
        """CollectError wird in ScanResult.error gewandelt."""
        from diskinfo import collect
        with mock.patch.object(
                collect, "lsblk_blockdevices",
                side_effect=collect.CollectError("lsblk missing")):
            result = backend.scan_disks()
        self.assertEqual(result.error, "lsblk missing")
        self.assertEqual(result.disks, [])


if __name__ == "__main__":
    unittest.main()
