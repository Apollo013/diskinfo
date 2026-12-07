"""Tests für die SMART-Engine – alle Gerätezugriffe werden simuliert.

Es werden keine echten Festplatten oder NVMe-Controller angesprochen:
Parser-Tests arbeiten mit synthetischen Byte-Puffern, Transport-Tests
ersetzen ``fcntl.ioctl``/``os.open`` durch Fakes. Die Positivliste in
``commands.py`` wird explizit auf Abweisung nicht freigegebener
Kommandos geprüft.
"""

from __future__ import annotations

import ctypes
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from diskinfo import cli, smart  # noqa: E402
from diskinfo import collect  # noqa: E402
from diskinfo.smart import ata, nvme  # noqa: E402
from diskinfo.smart.commands import (  # noqa: E402
    SmartCommandNotAllowed, require_ata_command,
    require_nvme_identify_cns, require_nvme_log_page,
    require_nvme_opcode)
from diskinfo.smart.model import (  # noqa: E402
    ERR_ERROR, ERR_IO, ERR_PERMISSION, ERR_UNSUPPORTED, SMART_CRITICAL,
    SMART_OK, SMART_UNAVAILABLE, SMART_WARNING, SmartEntry,
    SmartError, SmartReport)

from test_diskinfo import (  # noqa: E402
    DF_TABLE, NVME_DISK, SATA_DISK, blk, make_fake_run)


# ---------------------------------------------------------------------------
# Fixture-Helfer
# ---------------------------------------------------------------------------

def nvme_smart_log(critical_warning=0, temp_kelvin=313, spare=100,
                   spare_thresh=10, pct_used=0, units_read=0,
                   units_written=0, host_reads=0, host_writes=0,
                   busy_minutes=0, power_cycles=0, power_on_hours=0,
                   unsafe_shutdowns=0, media_errors=0,
                   err_log_entries=0, warning_temp_min=0,
                   critical_temp_min=0, temp_sensors=None,
                   thermal=None) -> bytes:
    """Synthetischer 512-Byte NVMe SMART/Health-Log."""
    buf = bytearray(512)
    buf[0] = critical_warning
    buf[1:3] = temp_kelvin.to_bytes(2, "little")
    buf[3] = spare
    buf[4] = spare_thresh
    buf[5] = pct_used

    def put128(off, value):
        buf[off:off + 16] = value.to_bytes(16, "little")

    put128(32, units_read)
    put128(48, units_written)
    put128(64, host_reads)
    put128(80, host_writes)
    put128(96, busy_minutes)
    put128(112, power_cycles)
    put128(128, power_on_hours)
    put128(144, unsafe_shutdowns)
    put128(160, media_errors)
    put128(176, err_log_entries)
    buf[192:196] = warning_temp_min.to_bytes(4, "little")
    buf[196:200] = critical_temp_min.to_bytes(4, "little")
    for i, sensor_k in enumerate(temp_sensors or []):
        buf[200 + i * 2:202 + i * 2] = sensor_k.to_bytes(2, "little")
    if thermal:
        # (count1, count2, time1_s, time2_s) – NVMe-Log ab Offset 216
        c1, c2, t1s, t2s = thermal
        buf[216:220] = c1.to_bytes(4, "little")
        buf[220:224] = c2.to_bytes(4, "little")
        buf[224:228] = t1s.to_bytes(4, "little")
        buf[228:232] = t2s.to_bytes(4, "little")
    return bytes(buf)


def nvme_identify_controller(serial=b"SN123456", model=b"NVME SSD",
                             firmware=b"1.2.3") -> bytes:
    """Synthetischer 4096-Byte Identify-Controller-Datensatz."""
    buf = bytearray(4096)
    buf[4:4 + len(serial)] = serial
    buf[24:24 + len(model)] = model
    buf[64:64 + len(firmware)] = firmware
    return bytes(buf)


def nvme_identify_namespace(nguid=None, eui64=None) -> bytes:
    """Synthetischer 4096-Byte Identify-Namespace-Datensatz."""
    buf = bytearray(4096)
    if nguid:
        buf[0:16] = nguid
    if eui64:
        buf[16:24] = eui64
    return bytes(buf)


def entry_map(report: SmartReport) -> dict[str, SmartEntry]:
    return {e.key: e for e in report.entries}


def ata_smart_data(attributes) -> bytes:
    """Synthetischer 512-Byte SMART-Datenblock.

    ``attributes``: Liste von (id, flags, current, worst, raw).
    """
    buf = bytearray(512)
    buf[0] = 0x10  # SMART data structure revision
    for i, (attr_id, flags, current, worst, raw) in enumerate(
            attributes[:30]):
        off = 2 + i * 12
        buf[off] = attr_id
        buf[off + 1:off + 3] = flags.to_bytes(2, "little")
        buf[off + 3] = current
        buf[off + 4] = worst
        buf[off + 5:off + 11] = raw.to_bytes(6, "little")
    return bytes(buf)


def ata_smart_thresholds(thresholds) -> bytes:
    """Synthetischer 512-Byte Schwellenwert-Block.

    ``thresholds``: Liste von (id, threshold).
    """
    buf = bytearray(512)
    buf[0] = 0x10
    for i, (attr_id, threshold) in enumerate(thresholds[:30]):
        off = 2 + i * 12
        buf[off] = attr_id
        buf[off + 1] = threshold
    return bytes(buf)


def ata_identify_device(serial=b"WD-WX11A12L6789", firmware=b"111130RB",
                        model=b"WDC WDS500G2B0A-00SM50",
                        word80=0x07FF, sata_caps=0x011E, sata_addl=0x0006,
                        sata_feat=0x0106, cmdset_supp2=0x0608,
                        cmdset_supp3=0x0020, cmdset_en2=0x0608,
                        word169=0x0001, word168=0x0003,
                        word214=0x0001, rotation=0x0001,
                        words_per_sector=256) -> bytes:
    """Synthetischer 512-Byte ATA-IDENTIFY-DEVICE-Datenblock.

    ``word80`` ist die ATA-Versions-Bitmaske (0x07FF -> höchstes
    gesetztes Bit 10 -> ACS-3), ``sata_addl`` Bits 3:1 = aktuelle
    Signalgesschwindigkeit (3 -> 6.0 Gb/s)."""
    buf = bytearray(512)

    def put_str(word, data):
        # ATA-Strings: Bytepaare getauscht (High-Byte = 1. Zeichen)
        for i in range(0, len(data), 2):
            pair = data[i:i + 2].ljust(2, b" ")
            value = (pair[0] << 8) | pair[1]
            buf[(word + i // 2) * 2:(word + i // 2) * 2 + 2] = \
                value.to_bytes(2, "little")

    put_str(10, serial)
    put_str(23, firmware)
    put_str(27, model)

    def put16(word, value):
        buf[word * 2:word * 2 + 2] = value.to_bytes(2, "little")

    put16(76, sata_caps)
    put16(77, sata_addl)
    put16(78, sata_feat)
    put16(80, word80)
    put16(82, 0x0001)      # SMART supported
    put16(83, cmdset_supp2)
    put16(84, cmdset_supp3)
    put16(85, 0x0001)
    put16(86, cmdset_en2)
    put16(168, word168)
    put16(169, word169)
    put16(214, word214)
    put16(217, rotation)
    buf[117 * 2:117 * 2 + 4] = words_per_sector.to_bytes(4, "little")
    return bytes(buf)


# Basis-Attributmenge: id, flags, current, worst, raw
ATA_ATTRS = [
    (0x05, 0x6303, 100, 100, 0),        # Reallocated Sector Count
    (0x09, 0x2303, 90, 90, 12345),      # Power-On Hours
    (0x0C, 0x6303, 100, 100, 777),      # Power Cycle Count
    (0xC2, 0x0022, 40, 45, 0x000000000028),  # Temperature: Byte0 = 40 °C
    (0xC5, 0x6303, 100, 100, 0),        # Current Pending Sectors
    (0xC6, 0x6303, 100, 100, 0),        # Offline Uncorrectable
    (0xF1, 0x6303, 100, 100, 1000),     # Total Host Writes
]
ATA_THRESHOLDS = [(0x05, 10), (0xC5, 0), (0xC6, 0)]


# ---------------------------------------------------------------------------
# Tests: Positivliste (technische Durchsetzung)
# ---------------------------------------------------------------------------

class TestPositiveList(unittest.TestCase):

    def test_nvme_allowed_opcodes(self):
        require_nvme_opcode(0x02)  # Get Log Page
        require_nvme_opcode(0x06)  # Identify

    def test_nvme_rejected_opcodes(self):
        # Write-/Admin-/Firmware-/Self-Test-Kommandos
        for opcode in (0x00, 0x01, 0x02 + 0x100, 0x04, 0x08, 0x09,
                       0x0C, 0x0D, 0x10, 0x11, 0x14, 0x18, 0x1C,
                       0x80, 0x81, 0x82, 0x84):
            with self.assertRaises(SmartCommandNotAllowed, msg=hex(opcode)):
                require_nvme_opcode(opcode)

    def test_nvme_log_page_only_smart_health(self):
        require_nvme_log_page(0x02)
        for lid in (0x00, 0x01, 0x03, 0x05, 0x06, 0x07, 0x80):
            with self.assertRaises(SmartCommandNotAllowed, msg=hex(lid)):
                require_nvme_log_page(lid)

    def test_nvme_identify_cns(self):
        require_nvme_identify_cns(0)  # Namespace
        require_nvme_identify_cns(1)  # Controller
        for cns in (2, 3, 4, 5, 0xFF):
            with self.assertRaises(SmartCommandNotAllowed, msg=str(cns)):
                require_nvme_identify_cns(cns)

    def test_ata_allowed_commands(self):
        require_ata_command(0xB0, 0xD0)
        require_ata_command(0xB0, 0xD1)
        require_ata_command(0xB0, 0xDA)
        require_ata_command(0xEC, 0x00)  # IDENTIFY DEVICE

    def test_ata_rejected_commands(self):
        # SMART Enable/Disable (0xD1? nein: D2=enable? -> 0xD2 enable,
        # 0xD3 disable), andere ATA-Kommandos, falsche Features.
        for command, feature in (
                (0xB0, 0xD2), (0xB0, 0xD3),   # SMART aktivieren/deaktivieren
                (0xB0, 0xD4), (0xB0, 0xD5),   # Extended self-test etc.
                (0xB0, 0x00), (0xB0, 0xD9),
                (0x20, 0x00),                # WRITE SECTORS
                (0x30, 0x00),                # WRITE DMA
                (0xC4, 0x00),                # WRITE MULTIPLE
                (0x91, 0x00),                # WRITE DMA EXT
                (0xEC, 0x04),                # IDENTIFY DEVICE, falsches Feature
                (0xA1, 0x00),                # IDENTIFY PACKET
                (0xE7, 0x00),                # FLUSH CACHE
                (0xF5, 0x00)):               # FLUSH CACHE EXT
            with self.assertRaises(SmartCommandNotAllowed,
                                   msg=f"{command:#x}/{feature:#x}"):
                require_ata_command(command, feature)


# ---------------------------------------------------------------------------
# Tests: NVMe-Parser
# ---------------------------------------------------------------------------

class TestNvmeParse(unittest.TestCase):

    def test_basics(self):
        report = nvme._build_report(
            nvme_smart_log(temp_kelvin=313, pct_used=45),
            ident=None, ns_ident=None)
        entries = entry_map(report)
        self.assertEqual(report.protocol, "NVMe")
        self.assertEqual(report.status, SMART_OK)
        self.assertEqual(entries["temperature"].value, "40 °C")
        self.assertEqual(entries["percentage_used"].value, "45 %")
        self.assertEqual(entries["life_remaining"].value, "55 %")
        self.assertEqual(entries["critical_warning"].value, "-")

    def test_overall_health_shows_life_percent(self):
        # SMART-Gesamtzustand: Bewertung + Restlebensdauer in %
        report = nvme._build_report(
            nvme_smart_log(pct_used=45), None, None)
        em = entry_map(report)
        self.assertEqual(em["overall_health"].value, "Good (55 %)")
        self.assertEqual(em["overall_health"].numeric, 55)
        # pct_used = 100 -> Caution, Restlebensdauer 0 %
        report = nvme._build_report(
            nvme_smart_log(pct_used=100), None, None)
        self.assertEqual(report.status, SMART_WARNING)
        self.assertEqual(
            entry_map(report)["overall_health"].value, "Caution (0 %)")
        # pct_used > 100 -> Bad
        report = nvme._build_report(
            nvme_smart_log(pct_used=120), None, None)
        self.assertEqual(report.status, SMART_CRITICAL)
        self.assertEqual(
            entry_map(report)["overall_health"].value, "Bad (0 %)")

    def test_all_required_fields_present(self):
        report = nvme._build_report(nvme_smart_log(), None, None)
        keys = set(entry_map(report))
        for key in ("overall_health", "critical_warning", "temperature",
                    "available_spare", "available_spare_threshold",
                    "percentage_used", "life_remaining",
                    "data_units_read", "data_units_written",
                    "power_cycles", "power_on_hours",
                    "unsafe_shutdowns", "media_errors",
                    "error_log_entries"):
            self.assertIn(key, keys)

    def test_endurance_exceeded(self):
        report = nvme._build_report(
            nvme_smart_log(pct_used=120), None, None)
        entries = entry_map(report)
        self.assertEqual(entries["life_remaining"].value, "0 %")
        self.assertEqual(report.status, SMART_CRITICAL)
        self.assertIsNotNone(report.message)
        self.assertIn("endurance", report.message)

    def test_percentage_used_100_is_warning(self):
        report = nvme._build_report(
            nvme_smart_log(pct_used=100), None, None)
        self.assertEqual(report.status, SMART_WARNING)
        self.assertEqual(
            entry_map(report)["life_remaining"].value, "0 %")

    def test_critical_warning_bits(self):
        # Bit 0: available spare below threshold -> warning
        report = nvme._build_report(
            nvme_smart_log(critical_warning=0x01), None, None)
        self.assertEqual(report.status, SMART_WARNING)
        self.assertIn("spare",
                      entry_map(report)["critical_warning"].value)
        # Bit 2: reliability degraded -> kritisch
        report = nvme._build_report(
            nvme_smart_log(critical_warning=0x04), None, None)
        self.assertEqual(report.status, SMART_CRITICAL)

    def test_critical_warning_severe_is_critical(self):
        # Bit 3: media read-only -> kritisch
        report = nvme._build_report(
            nvme_smart_log(critical_warning=0x08), None, None)
        self.assertEqual(report.status, SMART_CRITICAL)

    def test_data_units_conversion(self):
        # 1 Data Unit = 1000 * 512 Byte = 512.000 Byte
        report = nvme._build_report(
            nvme_smart_log(units_read=2, units_written=4), None, None)
        entries = entry_map(report)
        self.assertEqual(entries["data_units_read"].numeric, 1_024_000)
        self.assertEqual(entries["data_units_written"].numeric,
                         2_048_000)

    def test_data_units_zero_is_dash(self):
        report = nvme._build_report(nvme_smart_log(), None, None)
        self.assertEqual(
            entry_map(report)["data_units_read"].value, "-")

    def test_128bit_counters(self):
        # Werte > 2**64 prüfen die volle 128-bit-Auswertung
        big = 2 ** 80 + 12345
        report = nvme._build_report(
            nvme_smart_log(power_on_hours=big,
                           unsafe_shutdowns=big,
                           media_errors=big,
                           err_log_entries=big), None, None)
        entries = entry_map(report)
        self.assertEqual(entries["power_on_hours"].numeric, big)
        self.assertEqual(entries["unsafe_shutdowns"].numeric, big)
        self.assertEqual(entries["media_errors"].numeric, big)
        self.assertEqual(entries["error_log_entries"].numeric, big)

    def test_extended_log_fields(self):
        report = nvme._build_report(nvme_smart_log(
            host_reads=1000, host_writes=2000, busy_minutes=360,
            warning_temp_min=12, critical_temp_min=3,
            temp_sensors=[298, 310, 0, 0xFFFF],
            thermal=(3, 0, 45, 0)), None, None)
        entries = entry_map(report)
        self.assertEqual(entries["host_read_commands"].numeric, 1000)
        self.assertEqual(entries["host_read_commands"].value, "1000")
        self.assertEqual(entries["host_write_commands"].numeric, 2000)
        self.assertEqual(entries["controller_busy_time"].value, "360 min")
        self.assertEqual(
            entries["warning_temperature_time"].value, "12 min")
        self.assertEqual(
            entries["critical_temperature_time"].value, "3 min")
        # Sensor 1: 298 K = 25 °C; Sensor 2: 310 K = 37 °C;
        # 0 und 0xFFFF werden nicht ausgegeben
        self.assertEqual(entries["temp_sensor_1"].value, "25 °C")
        self.assertEqual(entries["temp_sensor_2"].value, "37 °C")
        self.assertNotIn("temp_sensor_3", entries)
        self.assertNotIn("temp_sensor_4", entries)
        # Thermisches Management: 3 Übergänge in TMT1, 45 s
        self.assertEqual(entries["thermal_mgmt_count_1"].value, "3")
        self.assertEqual(entries["thermal_mgmt_time_1"].value, "45 s")
        self.assertNotIn("thermal_mgmt_count_2", entries)
        self.assertNotIn("thermal_mgmt_time_2", entries)

    def test_extended_fields_zero_is_dash(self):
        # Sensoren/Zeitfelder mit 0 fehlen komplett im Bericht
        report = nvme._build_report(nvme_smart_log(), None, None)
        entries = entry_map(report)
        self.assertNotIn("temp_sensor_1", entries)
        self.assertNotIn("thermal_mgmt_count_1", entries)
        # Zähler werden auch bei 0 gezeigt (wie CrystalDiskInfo)
        self.assertEqual(entries["host_read_commands"].value, "0")
        self.assertEqual(
            entries["warning_temperature_time"].value, "0 min")

    def test_media_errors_warn(self):
        report = nvme._build_report(
            nvme_smart_log(media_errors=3), None, None)
        self.assertEqual(report.status, SMART_WARNING)

    def test_spare_below_threshold_warns(self):
        report = nvme._build_report(
            nvme_smart_log(spare=5, spare_thresh=10), None, None)
        self.assertEqual(report.status, SMART_WARNING)

    def test_spare_equal_threshold_ok(self):
        # Spezifikation: kritisch erst *unter* der Schwelle
        report = nvme._build_report(
            nvme_smart_log(spare=10, spare_thresh=10), None, None)
        self.assertEqual(report.status, SMART_OK)

    def test_temperature_kelvin(self):
        report = nvme._build_report(
            nvme_smart_log(temp_kelvin=298), None, None)  # 25 °C
        self.assertEqual(
            entry_map(report)["temperature"].value, "25 °C")

    def test_temperature_zero_is_dash(self):
        report = nvme._build_report(
            nvme_smart_log(temp_kelvin=0), None, None)
        self.assertEqual(
            entry_map(report)["temperature"].value, "-")

    def test_identify_controller_fields(self):
        ident = nvme_identify_controller(serial=b"SN987654",
                                         firmware=b"9.9.9")
        report = nvme._build_report(nvme_smart_log(), ident, None)
        entries = entry_map(report)
        self.assertEqual(entries["serial_number"].value, "SN987654")
        self.assertEqual(entries["firmware_revision"].value, "9.9.9")

    def test_identify_namespace_fields(self):
        ns = nvme_identify_namespace(
            eui64=bytes.fromhex("0011223344556677"))
        report = nvme._build_report(nvme_smart_log(), None, ns)
        self.assertEqual(
            entry_map(report)["namespace_eui64"].value,
            "00:11:22:33:44:55:66:77")

    def test_short_log_is_safe(self):
        # Zu kurzer Puffer darf nicht abstürzen
        report = nvme._build_report(bytes(64), None, None)
        self.assertIsNotNone(report)


# ---------------------------------------------------------------------------
# Tests: NVMe-Gerätezugriff (gemocktes ioctl)
# ---------------------------------------------------------------------------

class TestNvmeDevice(unittest.TestCase):

    def test_split_device(self):
        self.assertEqual(nvme.split_device("/dev/nvme0n1"),
                         ("/dev/nvme0", 1))
        self.assertEqual(nvme.split_device("/dev/nvme10n3"),
                         ("/dev/nvme10", 3))
        self.assertIsNone(nvme.split_device("/dev/nvme0"))
        self.assertIsNone(nvme.split_device("/dev/sda"))
        self.assertIsNone(nvme.split_device("/dev/nvme0n1p1"))

    def test_probe_non_nvme_name(self):
        report = nvme.probe("/dev/sda")
        self.assertEqual(report.status, SMART_UNAVAILABLE)
        self.assertEqual(report.error_kind, ERR_UNSUPPORTED)

    def test_probe_permission_error(self):
        with mock.patch.object(
                nvme, "get_smart_log",
                side_effect=SmartError(ERR_PERMISSION,
                                       "permission denied")):
            report = nvme.probe("/dev/nvme0n1")
        self.assertEqual(report.status, SMART_UNAVAILABLE)
        self.assertEqual(report.error_kind, ERR_PERMISSION)

    def _probe_with_identify(self, ident):
        log = nvme_smart_log()
        ns = nvme_identify_namespace()
        patch_kwargs = ({"side_effect": ident}
                        if isinstance(ident, Exception)
                        else {"return_value": ident})
        with mock.patch.object(nvme, "get_smart_log",
                               return_value=log), \
                mock.patch.object(nvme, "identify_controller",
                                  **patch_kwargs), \
                mock.patch.object(nvme, "identify_namespace",
                                  return_value=ns):
            return nvme.probe("/dev/nvme0n1")

    def test_probe_identify_failure_is_reported(self):
        report = self._probe_with_identify(
            SmartError(ERR_IO, "identify failed"))
        self.assertEqual(report.status, SMART_OK)
        self.assertIn("identify", report.message or "")
        self.assertNotIn("firmware_revision",
                         {e.key for e in report.entries})

    def test_probe_empty_identify_is_reported(self):
        report = self._probe_with_identify(bytes(4096))
        self.assertEqual(report.status, SMART_OK)
        self.assertIn("identify", report.message or "")

    def test_probe_identify_success_no_note(self):
        report = self._probe_with_identify(
            nvme_identify_controller(firmware=b"1.2.3"))
        self.assertIsNone(report.message)
        self.assertIn("firmware_revision",
                      {e.key for e in report.entries})

    def test_admin_command_enforces_positive_list(self):
        # Nicht freigegebener Opcode muss VOR jedem Dateizugriff
        # abgelehnt werden – auch bei ungültigem Gerätepfad.
        with self.assertRaises(SmartCommandNotAllowed):
            nvme._admin_command("/definitely/not/here", 0x01,
                                nsid=0, data_len=512)
        with self.assertRaises(SmartCommandNotAllowed):
            nvme._admin_command("/definitely/not/here", 0x09,
                                nsid=0, data_len=512)

    def test_ioctl_number_matches_kernel(self):
        # NVME_IOCTL_ADMIN_CMD = _IOWR('N', 0x41, struct nvme_passthru_cmd)
        # _IOC(dir=3,rw) | size<<16 | type<<8 | nr ; sizeof = 72
        expected = ((3 << 30) | (ord("N") << 8) | 0x41 | (72 << 16))
        self.assertEqual(nvme._NVME_IOCTL_ADMIN_CMD, expected)

    def test_passthru_layout(self):
        # Kernel-Layout prüfen: Felder an den erwarteten Offsets.
        cmd = nvme._NvmePassthruCmd()
        self.assertEqual(ctypes.sizeof(cmd), 72)
        cmd.opcode = 0x06
        cmd.nsid = 1
        cmd.cdw10 = 0x2000
        raw = ctypes.string_at(ctypes.addressof(cmd), 72)
        self.assertEqual(raw[0], 0x06)          # opcode
        self.assertEqual(int.from_bytes(raw[4:8], "little"), 1)   # nsid
        self.assertEqual(int.from_bytes(raw[40:44], "little"), 0x2000)

    def test_identify_cns_in_cdw10_low_byte(self):
        # NVMe Base Spec: Identify CDW10 Bits 7:0 = CNS
        sent = []

        def fake(ctrl_path, opcode, nsid, cdw10=0, cdw11=0, data_len=0):
            sent.append((opcode, nsid, cdw10))
            return b"\x00" * data_len

        with mock.patch.object(nvme, "_admin_command", side_effect=fake):
            nvme.identify_controller("/dev/nvme0")
            nvme.identify_namespace("/dev/nvme0", 1)
        self.assertEqual(sent, [(0x06, 0, 1), (0x06, 1, 0)])

    def test_admin_command_data_roundtrip(self):
        """Der ioctl muss Nutzdaten über cmd.addr liefern und der
        Rückgabewert muss die Payload enthalten – nicht die
        serialisierte Struktur."""
        payload = bytes(range(256)) * 2  # 512 Byte

        def fake_ioctl(fd, request, arg):
            self.assertEqual(request, nvme._NVME_IOCTL_ADMIN_CMD)
            cmd = nvme._NvmePassthruCmd.from_buffer(arg)
            self.assertEqual(cmd.opcode,
                             nvme.commands.NVME_ADMIN_GET_LOG_PAGE)
            self.assertEqual(cmd.data_len, len(payload))
            self.assertNotEqual(cmd.addr, 0)
            ctypes.memmove(cmd.addr, payload, len(payload))
            return 0

        with mock.patch.object(nvme.os, "open", return_value=123), \
                mock.patch.object(nvme.os, "close"), \
                mock.patch.object(nvme.fcntl, "ioctl",
                                  side_effect=fake_ioctl):
            result = nvme._admin_command(
                "/dev/nvme0", nvme.commands.NVME_ADMIN_GET_LOG_PAGE,
                nsid=0xFFFFFFFF, cdw10=0x8200, data_len=len(payload))
        self.assertEqual(result, payload)


# ---------------------------------------------------------------------------
# Tests: ATA-Parser
# ---------------------------------------------------------------------------

class TestAtaParse(unittest.TestCase):

    def _attrs(self):
        return ata.parse_smart_attributes(ata_smart_data(ATA_ATTRS))

    def test_parse_attributes(self):
        attrs = self._attrs()
        self.assertEqual(attrs[0x05].raw, 0)
        self.assertEqual(attrs[0x09].raw, 12345)
        self.assertEqual(attrs[0x0C].raw, 777)
        self.assertEqual(attrs[0xC2].current, 40)
        self.assertEqual(attrs[0xF1].raw, 1000)
        # 16-Bit-Flags: 0x6303 -> prefailure (Bit 0) gesetzt
        self.assertTrue(attrs[0x05].flags & ata._ATTR_FLAG_PREFFAILURE)

    def test_parse_thresholds(self):
        th = ata.parse_smart_thresholds(
            ata_smart_thresholds(ATA_THRESHOLDS))
        self.assertEqual(th[0x05], 10)
        self.assertNotIn(0x09, th)

    def test_build_entries_values(self):
        attrs = self._attrs()
        thresholds = ata.parse_smart_thresholds(
            ata_smart_thresholds(ATA_THRESHOLDS))
        entries, status = ata._build_entries(attrs, thresholds, None)
        em = {e.key: e for e in entries}
        self.assertEqual(em["reallocated_sectors"].value, "0")
        self.assertEqual(em["power_on_hours"].value, "12345 h")
        self.assertEqual(em["power_cycle_count"].value, "777")
        self.assertEqual(em["temperature"].value, "40 °C")
        self.assertEqual(em["current_pending_sectors"].value, "0")
        self.assertEqual(em["offline_uncorrectable"].value, "0")
        # 1000 * 512 Byte = 500 KiB
        self.assertEqual(em["total_host_writes"].numeric, 512_000)
        self.assertIn("interpreted", em["total_host_writes"].note)
        self.assertEqual(status, SMART_OK)

    def _temp(self, raw, attr_id=0xC2, model=None, extra=None):
        attrs = {attr_id: ata.SmartAttr(attr_id=attr_id, flags=0,
                                        current=70, worst=60, raw=raw,
                                        status=0)}
        attrs.update(extra or {})
        entries, _ = ata._build_entries(attrs, {}, model)
        return {e.key: e for e in entries}["temperature"]

    def test_temperature_packed_min_max(self):
        # Byte 0 = aktuell; Layout 00 HH 00 LL 00 TT (IBM/Maxtor)
        entry = self._temp(0x0000300E001A)
        self.assertEqual(entry.numeric, 26)
        self.assertEqual(entry.value, "26 °C (min/max 14/48 °C)")
        # Layout 00 00 00 HH LL TT (WDC)
        self.assertEqual(ata._temperature_min_max(
            ata.SmartAttr(0xC2, 0, 0, 0, 0x000000300E1A, 0)), (14, 48))

    def test_temperature_min_max_requires_exactly_two_bytes(self):
        # Drei belegte Bytes sind nicht eindeutig (wie smartctl)
        entry = self._temp(0x006A0B0E1A)
        self.assertEqual((entry.value, entry.numeric), ("26 °C", 26))

    def test_temperature_min_max_must_enclose_current(self):
        entry = self._temp(0x000014000F1E)  # 30 °C, „Min/Max" 15/20
        self.assertEqual((entry.value, entry.numeric), ("30 °C", 30))

    def test_temperature_packed_without_min_max(self):
        entry = self._temp(0x00000000001E)
        self.assertEqual((entry.value, entry.numeric), ("30 °C", 30))

    def test_temperature_never_exposes_packed_raw(self):
        # Byte 0 = 0 -> unbekannt; numeric darf nicht der Rohwert sein
        entry = self._temp(0x003200140000)
        self.assertEqual(entry.value, "-")
        self.assertIsNone(entry.numeric)

    def test_temperature_100_or_more_invalid(self):
        self.assertIsNone(self._temp(0x64).numeric)

    def test_temperature_samsung_sv_tenths(self):
        entry = self._temp(0x01A4, model="SAMSUNG SV2001H")
        self.assertEqual(entry.numeric, 42)

    def test_temperature_kelvin_encoding(self):
        # 26 °C als 16-Bit-Kelvin-Wert in Byte 0/1, obere Bytes leer
        entry = self._temp(0x012B)
        self.assertEqual(entry.numeric, 26)

    def test_temperature_airflow_fallback(self):
        entry = self._temp(0x21, attr_id=0xBE)
        self.assertEqual(entry.numeric, 33)

    def test_table_temperature_value(self):
        attrs = {0xC2: ata.SmartAttr(attr_id=0xC2, flags=0x22,
                                     current=74, worst=52,
                                     raw=0x0000300E001A, status=0)}
        rows = ata._build_table(attrs, {}, "WD Red SA500 2.5 4TB", None)
        self.assertEqual(rows[0].value, "26 °C (min/max 14/48 °C)")
        self.assertEqual(rows[0].raw, str(0x0000300E001A))

    def test_parse_spec_layout_bytes(self):
        # Regression: Rohbytes eines Attributs exakt nach SFF-8035
        # (ID, Flags[2], Current, Worst, Raw[6], Reserved) – unabhängig
        # vom Fixture-Helfer, damit Helfer und Parser nicht gemeinsam
        # falsch sein können.
        buf = bytearray(512)
        buf[2:14] = bytes([0xC2, 0x22, 0x00, 0x4A, 0x34,
                           0x1A, 0x00, 0x0E, 0x00, 0x30, 0x00, 0x00])
        buf[14:26] = bytes([0x09, 0x32, 0x00, 0x5A, 0x5A,
                            0x39, 0x30, 0x00, 0x00, 0x00, 0x00, 0x00])
        attrs = ata.parse_smart_attributes(bytes(buf))
        self.assertEqual((attrs[0xC2].flags, attrs[0xC2].current,
                          attrs[0xC2].worst, attrs[0xC2].raw),
                         (0x0022, 74, 52, 0x0030000E001A))
        self.assertEqual((attrs[0x09].current, attrs[0x09].raw),
                         (90, 12345))
        thr = bytearray(512)
        thr[2:14] = bytes([0x05, 0x0A] + [0] * 10)
        self.assertEqual(ata.parse_smart_thresholds(bytes(thr)),
                         {0x05: 10})

    def test_power_on_hours_lower_32_bits(self):
        attrs = {0x09: ata.SmartAttr(attr_id=0x09, flags=0, current=90,
                                     worst=90, raw=(0x1234 << 32) | 5000,
                                     status=0)}
        entries, _ = ata._build_entries(attrs, {}, None)
        em = {e.key: e for e in entries}
        self.assertEqual(em["power_on_hours"].value, "5000 h")

    def test_temperature_zero_is_dash(self):
        attrs = {0xC2: ata.SmartAttr(
            attr_id=0xC2, flags=0, current=0, worst=0,
            raw=0, status=0)}
        entries, _ = ata._build_entries(attrs, {}, None)
        em = {e.key: e for e in entries}
        self.assertEqual(em["temperature"].value, "-")

    def test_pending_sectors_warn(self):
        attrs = self._attrs()
        attrs[0xC5] = ata.SmartAttr(
            attr_id=0xC5, flags=0x6303, current=90, worst=90,
            raw=7, status=0)
        _entries, status = ata._build_entries(attrs, {}, None)
        self.assertEqual(status, SMART_WARNING)

    def test_offline_uncorrectable_is_critical(self):
        attrs = self._attrs()
        attrs[0xC6] = ata.SmartAttr(
            attr_id=0xC6, flags=0x6303, current=90, worst=90,
            raw=2, status=0)
        _entries, status = ata._build_entries(attrs, {}, None)
        self.assertEqual(status, SMART_CRITICAL)

    def test_reallocated_sectors_warn(self):
        attrs = self._attrs()
        attrs[0x05] = ata.SmartAttr(
            attr_id=0x05, flags=0x6303, current=95, worst=95,
            raw=4, status=0)
        _entries, status = ata._build_entries(attrs, {}, None)
        self.assertEqual(status, SMART_WARNING)

    def test_prefailure_threshold_violation(self):
        # current < threshold bei prefailure-Attribut -> warning
        attrs = self._attrs()
        attrs[0x05] = ata.SmartAttr(
            attr_id=0x05, flags=0x0003, current=5, worst=5,
            raw=0, status=0)
        thresholds = {0x05: 10}
        _entries, status = ata._build_entries(attrs, thresholds, None)
        self.assertEqual(status, SMART_WARNING)

    def test_prefailure_threshold_equal_is_violation(self):
        # ATA-Spezifikation/smartctl: Wert <= Schwelle -> überschritten
        attrs = self._attrs()
        attrs[0x05] = ata.SmartAttr(
            attr_id=0x05, flags=0x0003, current=10, worst=10,
            raw=0, status=0)
        _entries, status = ata._build_entries(attrs, {0x05: 10}, None)
        self.assertEqual(status, SMART_WARNING)

    def test_threshold_zero_always_passes(self):
        attrs = self._attrs()
        attrs[0x05] = ata.SmartAttr(
            attr_id=0x05, flags=0x0003, current=0, worst=0,
            raw=0, status=0)
        _entries, status = ata._build_entries(attrs, {0x05: 0}, None)
        self.assertEqual(status, SMART_OK)

    def test_advisory_threshold_violation_ignored(self):
        # Ohne prefailure-Bit ist ein Schwellenwertverstoß nur
        # „advisory" und ändert den Status nicht.
        attrs = self._attrs()
        attrs[0x05] = ata.SmartAttr(
            attr_id=0x05, flags=0x0002, current=5, worst=5,
            raw=0, status=0)
        thresholds = {0x05: 10}
        _entries, status = ata._build_entries(attrs, thresholds, None)
        self.assertEqual(status, SMART_OK)

    def test_wear_level_vendor_specific(self):
        attrs = {0xAF: ata.SmartAttr(
            attr_id=0xAF, flags=0, current=87, worst=90,
            raw=123456, status=0)}
        entries, _ = ata._build_entries(
            attrs, {}, model="Samsung SSD 870 EVO 1TB")
        em = {e.key: e for e in entries}
        self.assertIn("87", em["ssd_wear_level"].value)
        self.assertIn("vendor-specific",
                      em["ssd_wear_level"].note)

    def test_wear_level_missing_is_dash(self):
        entries, _ = ata._build_entries({}, {}, None)
        em = {e.key: e for e in entries}
        self.assertEqual(em["ssd_wear_level"].value, "-")
        self.assertEqual(em["life_remaining"].value, "-")
        self.assertEqual(em["total_host_writes"].value, "-")

    def test_life_remaining_vendor_specific(self):
        # Samsung 0xAF: normalisierter Current-Wert = Restlebensdauer
        attrs = {0xAF: ata.SmartAttr(
            attr_id=0xAF, flags=0, current=87, worst=90,
            raw=123456, status=0)}
        entries, _ = ata._build_entries(
            attrs, {}, model="Samsung SSD 870 EVO 1TB")
        em = {e.key: e for e in entries}
        self.assertEqual(em["life_remaining"].value, "87 %")
        self.assertEqual(em["life_remaining"].numeric, 87)

    def test_life_remaining_wd_e6(self):
        # WD/SanDisk 0xE6: Life = 100 - RawValue[1] (CDI-Formel);
        # raw=0x000064 -> RawValue[1]=0 -> 100 %
        attrs = {0xE6: ata.SmartAttr(
            attr_id=0xE6, flags=0, current=0, worst=100,
            raw=0x0064, status=0)}
        entries, _ = ata._build_entries(
            attrs, {}, model="WDC WDS500G2B0A-00SM50")
        em = {e.key: e for e in entries}
        self.assertEqual(em["life_remaining"].value, "100 %")

    def test_life_remaining_wd_e6_worn(self):
        # raw=0x1564 -> RawValue[1]=0x15=21 -> 79 % Restlebensdauer
        attrs = {0xE6: ata.SmartAttr(
            attr_id=0xE6, flags=0, current=0, worst=100,
            raw=0x1564, status=0)}
        entries, _ = ata._build_entries(
            attrs, {}, model="WDC WDS500G2B0A-00SM50")
        em = {e.key: e for e in entries}
        self.assertEqual(em["life_remaining"].value, "79 %")

    def test_ssd_ignores_bad_sector_counts(self):
        # Auf SSDs sind 0x05/0xC5/0xC6-Platzhalter kein Fehler
        # (CrystalDiskInfo: nur !IsSsd). Identify sagt SSD.
        attrs = self._attrs()
        attrs[0x05] = ata.SmartAttr(
            attr_id=0x05, flags=0x6303, current=0, worst=100,
            raw=100, status=0)
        attrs[0xC5] = ata.SmartAttr(
            attr_id=0xC5, flags=0x6303, current=0, worst=100,
            raw=5, status=0)
        identify = ata.parse_identify_device(
            ata_identify_device(rotation=0x0001))
        _entries, status = ata._build_entries(
            attrs, {}, None, identify=identify)
        self.assertEqual(status, SMART_OK)

    def test_hdd_still_warns_on_bad_sectors(self):
        # HDD (rotation_rate > 1): Sektorzählung bleibt Warnsignal
        attrs = self._attrs()
        attrs[0x05] = ata.SmartAttr(
            attr_id=0x05, flags=0x6303, current=95, worst=95,
            raw=4, status=0)
        identify = ata.parse_identify_device(
            ata_identify_device(rotation=7200))
        _entries, status = ata._build_entries(
            attrs, {}, None, identify=identify)
        self.assertEqual(status, SMART_WARNING)

    def test_parse_identify_device(self):
        info = ata.parse_identify_device(ata_identify_device())
        self.assertEqual(info.serial_number, "WD-WX11A12L6789")
        self.assertEqual(info.firmware_revision, "111130RB")
        self.assertEqual(info.ata_version, "ACS-3")
        self.assertEqual(info.version_major, 10)
        self.assertEqual(info.sata_speed, "6.0 Gb/s")
        self.assertEqual(info.logical_sector_bytes, 512)
        self.assertEqual(info.rotation_rate, 1)
        self.assertEqual(info.form_factor, "2.5 inch")
        self.assertTrue(info.smart_supported)
        self.assertTrue(info.lba48_supported)
        self.assertTrue(info.ncq_supported)
        self.assertTrue(info.trim_supported)
        self.assertTrue(info.aam_supported)
        self.assertTrue(info.aam_enabled)
        self.assertTrue(info.apm_supported)
        self.assertTrue(info.apm_enabled)

    def test_parse_identify_hdd(self):
        # ATA8-ACS-Festplatte (word80 -> höchstes Bit 8), 7200 rpm, 3.5"
        info = ata.parse_identify_device(ata_identify_device(
            word80=0x01FF, word168=0x0002, rotation=7200,
            word169=0, word214=0, sata_caps=0, sata_addl=0))
        self.assertEqual(info.ata_version, "ATA8-ACS")
        self.assertEqual(info.version_major, 8)
        self.assertEqual(info.rotation_rate, 7200)
        self.assertEqual(info.form_factor, "3.5 inch")
        self.assertIsNone(info.sata_speed)
        self.assertFalse(info.trim_supported)
        self.assertFalse(info.ncq_supported)

    def test_parse_identify_legacy_no_ff(self):
        # ATA/ATAPI-6: kein Formfaktor/Rotationsfeld (Gate wie CDI)
        info = ata.parse_identify_device(ata_identify_device(
            word80=0x007F, word168=0x0002, rotation=7200))
        self.assertEqual(info.ata_version, "ATA/ATAPI-6")
        self.assertIsNone(info.rotation_rate)
        self.assertIsNone(info.form_factor)
        self.assertTrue(info.smart_supported)

    def test_parse_identify_short_buffer(self):
        info = ata.parse_identify_device(b"\x00" * 128)
        self.assertIsNone(info.serial_number)
        self.assertFalse(info.smart_supported)

    def test_identify_entries(self):
        info = ata.parse_identify_device(ata_identify_device())
        entries, _ = ata._build_entries({}, {}, None, identify=info)
        em = {e.key: e for e in entries}
        self.assertEqual(em["serial_number"].value, "WD-WX11A12L6789")
        self.assertEqual(em["ata_version"].value, "ACS-3")
        self.assertEqual(em["sata_speed"].value, "6.0 Gb/s")
        self.assertEqual(em["logical_sector_size"].numeric, 512)
        self.assertEqual(em["rotation_rate"].value, "SSD")
        self.assertEqual(em["form_factor"].value, "2.5 inch")
        self.assertEqual(em["lba48"].value, "supported")
        self.assertEqual(em["ncq"].value, "supported")
        self.assertEqual(em["trim"].value, "supported")
        self.assertEqual(em["aam"].value, "enabled")
        self.assertEqual(em["apm"].value, "enabled")
        self.assertEqual(em["nv_cache"].value, "supported")

    def test_extra_attributes_and_generic_dump(self):
        # Zusatz-Attribute + unbekanntes Attribut -> generischer Dump
        attrs = {0x0A: ata.SmartAttr(
                    attr_id=0x0A, flags=0, current=100, worst=100,
                    raw=9, status=0),
                 0x99: ata.SmartAttr(
                    attr_id=0x99, flags=0, current=55, worst=60,
                    raw=1234, status=0)}
        entries, _ = ata._build_entries(attrs, {}, None)
        em = {e.key: e for e in entries}
        self.assertIn("spin_retry_count", em)
        self.assertEqual(em["attr_99"].value,
                         "55/60 thr=- raw=1234")
        # 0x99 ist nicht in der Standardtabelle -> generischer Key
        self.assertEqual(em["attr_99"].numeric, 1234)

    def test_generic_dump_uses_standard_names(self):
        # 0xC3 hat keinen eigenen Eintrag -> generischer Dump;
        # der Standardname kommt aus der Render-Tabelle.
        attrs = {0xC3: ata.SmartAttr(
                    attr_id=0xC3, flags=0, current=100, worst=100,
                    raw=42, status=0)}
        entries, _ = ata._build_entries(attrs, {}, None)
        em = {e.key: e for e in entries}
        self.assertIn("attr_c3", em)
        self.assertEqual(em["attr_c3"].value, "100/100 thr=- raw=42")


# ---------------------------------------------------------------------------
# Tests: ATA-Transport (gemockte HDIO_DRIVE_CMD/TASK-ioctls)
# ---------------------------------------------------------------------------

class _FakeAtaDevice:
    """Simuliert einen ATA-Controller für HDIO_DRIVE_CMD/TASK."""

    def __init__(self, data: bytes, thresholds: bytes,
                 identify: bytes | None = None,
                 status_mid=0x4F, status_high=0xC2):
        self.data = data
        self.thresholds = thresholds
        self.identify = identify
        self.status_mid = status_mid
        self.status_high = status_high
        self.commands = []
        self.ioctls = []

    def ioctl(self, fd, request, buf):
        self.ioctls.append(request)
        if request == ata._HDIO_DRIVE_TASK:
            # SMART RETURN STATUS: Taskfile-Register ein/aus
            assert buf[ata._TASK_COMMAND] == ata.commands.ATA_CMD_SMART
            assert buf[ata._TASK_FEATURE] == 0xDA
            self.commands.append((ata.commands.ATA_CMD_SMART, 0xDA))
            buf[ata._TASK_COMMAND] = 0x50      # Status: DRDY|DSC
            buf[ata._TASK_LBA_MID] = self.status_mid
            buf[ata._TASK_LBA_HIGH] = self.status_high
        elif request == ata._HDIO_DRIVE_CMD:
            cmd = buf[ata._CMD_COMMAND]
            feat = buf[ata._CMD_FEATURE]
            if cmd == ata.commands.ATA_CMD_IDENTIFY:
                # IDENTIFY DEVICE: Sector Count=1, Feature=0, 1 Block
                assert feat == 0
                assert buf[ata._CMD_NSECTOR] == 1
                self.commands.append((cmd, feat))
                if self.identify is not None:
                    ctypes.memmove(
                        ctypes.addressof(buf) + ata._CMD_DATA,
                        self.identify, len(self.identify))
                buf[ata._CMD_COMMAND] = 0x50   # Status: DRDY|DSC
                return 0
            # SMART READ DATA / READ THRESHOLDS: 4 Header + 512 Daten
            assert cmd == ata.commands.ATA_CMD_SMART
            assert buf[ata._CMD_NSECTOR] == 1
            self.commands.append((cmd, feat))
            payload = (self.data if feat == 0xD0 else self.thresholds)
            ctypes.memmove(ctypes.addressof(buf) + ata._CMD_DATA,
                           payload, len(payload))
            buf[ata._CMD_COMMAND] = 0x50       # Status: DRDY|DSC
        else:
            raise OSError(25, "unsupported ioctl")
        return 0


class TestAtaDevice(unittest.TestCase):

    def _run_probe(self, device: _FakeAtaDevice,
                   model=None) -> SmartReport:
        def fake_open(path, flags):
            self.assertEqual(flags & os.O_ACCMODE, os.O_RDONLY)
            return 99

        def fake_close(fd):
            self.assertEqual(fd, 99)

        with mock.patch.object(ata.os, "open", side_effect=fake_open), \
                mock.patch.object(ata.os, "close", side_effect=fake_close), \
                mock.patch.object(ata.fcntl, "ioctl",
                                  side_effect=device.ioctl):
            return ata.probe("/dev/fake0", model=model)

    def test_probe_success(self):
        dev = _FakeAtaDevice(ata_smart_data(ATA_ATTRS),
                             ata_smart_thresholds(ATA_THRESHOLDS),
                             identify=ata_identify_device())
        report = self._run_probe(dev, model="WD Red SA500")
        self.assertEqual(report.status, SMART_OK)
        self.assertEqual(report.protocol, "ATA")
        em = entry_map(report)
        self.assertEqual(em["overall_health"].value, "Good")
        self.assertEqual(em["power_on_hours"].value, "12345 h")
        self.assertEqual(em["serial_number"].value,
                         "WD-WX11A12L6789")
        # Nur lesende SMART-/Identify-Kommandos wurden gesendet
        self.assertEqual(dev.commands,
                         [(0xB0, 0xDA), (0xB0, 0xD0), (0xB0, 0xD1),
                          (0xEC, 0x00)])

    def test_probe_overall_health_with_life_percent(self):
        # SMART-Gesamtzustand: Bewertung + Restlebensdauer in %
        attrs = list(ATA_ATTRS) + [
            (0xAF, 0x0012, 87, 90, 123456)]  # Wear Leveling Count
        dev = _FakeAtaDevice(ata_smart_data(attrs),
                             ata_smart_thresholds(ATA_THRESHOLDS),
                             identify=ata_identify_device())
        report = self._run_probe(dev, model="Samsung SSD 870 EVO 1TB")
        self.assertEqual(report.status, SMART_OK)
        em = entry_map(report)
        self.assertEqual(em["overall_health"].value, "Good (87 %)")
        self.assertEqual(em["overall_health"].numeric, 87)

    def test_probe_without_identify(self):
        # Identify optional: ohne Datenblock keine Identify-Einträge
        dev = _FakeAtaDevice(ata_smart_data(ATA_ATTRS),
                             ata_smart_thresholds(ATA_THRESHOLDS))
        report = self._run_probe(dev)
        self.assertEqual(report.status, SMART_OK)
        em = entry_map(report)
        self.assertNotIn("serial_number", em)
        self.assertNotIn("ata_version", em)
        self.assertIn("overall_health", em)

    def test_return_status_registers_not_written_back(self):
        # Kernel liefert keine Register zurück -> Puffer enthält noch
        # die Eingabe (0xB0, 4F/C2); das darf nicht „ok" ergeben.
        with mock.patch.object(ata.fcntl, "ioctl", return_value=0):
            self.assertEqual(ata.smart_return_status(3), "unknown")

    def test_probe_failing_health(self):
        dev = _FakeAtaDevice(ata_smart_data(ATA_ATTRS),
                             ata_smart_thresholds(ATA_THRESHOLDS),
                             status_mid=0xF4, status_high=0x2C)
        report = self._run_probe(dev)
        self.assertEqual(report.status, SMART_CRITICAL)
        self.assertEqual(entry_map(report)["overall_health"].value,
                         "Bad")

    def test_probe_permission_error(self):
        def fake_open(path, flags):
            raise PermissionError(13, "Permission denied")

        with mock.patch.object(ata.os, "open", side_effect=fake_open):
            report = ata.probe("/dev/sda")
        self.assertEqual(report.status, SMART_UNAVAILABLE)
        self.assertEqual(report.error_kind, ERR_PERMISSION)

    def test_probe_ioctl_permission_error(self):
        dev = _FakeAtaDevice(b"", b"")

        def denying_ioctl(fd, request, buf):
            raise PermissionError(13, "Permission denied")

        with mock.patch.object(ata.os, "open", return_value=99), \
                mock.patch.object(ata.os, "close", return_value=None), \
                mock.patch.object(ata.fcntl, "ioctl",
                                  side_effect=denying_ioctl):
            report = ata.probe("/dev/sda")
        self.assertEqual(report.status, SMART_UNAVAILABLE)
        self.assertEqual(report.error_kind, ERR_PERMISSION)

    def test_probe_unsupported_device(self):
        def fake_open(path, flags):
            raise OSError(25, "Inappropriate ioctl for device")

        with mock.patch.object(ata.os, "open", side_effect=fake_open):
            report = ata.probe("/dev/sr0")
        self.assertEqual(report.status, SMART_UNAVAILABLE)


# ---------------------------------------------------------------------------
# Tests: Dispatch (smart/__init__.py)
# ---------------------------------------------------------------------------

class TestDispatch(unittest.TestCase):

    def _disk(self, path, name, model=None):
        from diskinfo.model import Disk
        return Disk(name=name, path=path, model=model)

    def test_skip_pseudo_devices(self):
        for name in ("loop0", "zram0", "ram0"):
            disk = self._disk(f"/dev/{name}", name)
            self.assertIsNone(smart.probe_disk(disk))

    def test_nvme_dispatch(self):
        disk = self._disk("/dev/nvme0n1", "nvme0n1", model="NVMe SSD")
        report = SmartReport(protocol="NVMe", status=SMART_OK)
        with mock.patch.object(nvme, "probe", return_value=report) as p:
            self.assertIs(smart.probe_disk(disk), report)
        p.assert_called_once_with("/dev/nvme0n1", model="NVMe SSD")

    def test_ata_dispatch(self):
        disk = self._disk("/dev/sda", "sda", model="SATA SSD")
        report = SmartReport(protocol="ATA", status=SMART_OK)
        with mock.patch.object(ata, "probe", return_value=report) as p:
            self.assertIs(smart.probe_disk(disk), report)
        p.assert_called_once_with("/dev/sda", model="SATA SSD")

    def test_collect_isolates_failures(self):
        disks = [self._disk("/dev/nvme0n1", "nvme0n1"),
                 self._disk("/dev/sda", "sda"),
                 self._disk("/dev/zram0", "zram0")]

        def fake_probe(disk):
            if disk.name == "zram0":
                return None  # Pseudogerät: probe_disk liefert None
            if disk.name == "nvme0n1":
                raise RuntimeError("boom")
            return SmartReport(protocol="ATA", status=SMART_OK)

        with mock.patch.object(smart, "probe_disk",
                               side_effect=fake_probe):
            smart.collect(disks)
        # Fehler isoliert: Report mit error_kind=error, kein Abbruch
        self.assertEqual(disks[0].smart.status, SMART_UNAVAILABLE)
        self.assertEqual(disks[0].smart.error_kind, ERR_ERROR)
        self.assertEqual(disks[1].smart.status, SMART_OK)
        self.assertIsNone(disks[2].smart)


# ---------------------------------------------------------------------------
# Tests: CLI-Integration
# ---------------------------------------------------------------------------

def run_cli_smart(argv, blockdevices, smart_collect=None,
                  sudo_rc=0, is_root=False):
    """cli.main mit gemocktem lsblk/df/smart-Collect und sudo."""
    fake = make_fake_run(blockdevices, df_table=DF_TABLE)
    smart_fake = (smart_collect if smart_collect is not None
                  else lambda disks: None)
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(collect, "_run", side_effect=fake), \
            mock.patch.object(smart, "collect", side_effect=smart_fake), \
            mock.patch.object(cli, "_is_root", return_value=is_root), \
            mock.patch.object(cli, "_run_via_sudo",
                              return_value=sudo_rc) as sudo_mock, \
            redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue(), sudo_mock


def collect_with_report(report):
    def fake(disks):
        for disk in disks:
            disk.smart = report
    return fake


PERMISSION_REPORT = SmartReport.unavailable(
    "ATA", ERR_PERMISSION, "Permission denied")
OK_REPORT = SmartReport(protocol="NVMe", status=SMART_OK, entries=[
    SmartEntry(key="temperature", value="40 °C", numeric=40)])


class TestCliSmart(unittest.TestCase):

    def test_smart_section_in_text_output(self):
        rc, out, err, _ = run_cli_smart(
            [], [NVME_DISK], smart_collect=collect_with_report(OK_REPORT))
        self.assertEqual(rc, 0)
        self.assertIn("SMART (NVMe): OK", out)
        self.assertIn("Temperature: 40 °C", out)

    def test_smart_section_in_json_output(self):
        rc, out, err, _ = run_cli_smart(
            ["--json"], [NVME_DISK],
            smart_collect=collect_with_report(OK_REPORT))
        self.assertEqual(rc, 0)
        data = json.loads(out)
        smart_data = data["disks"][0]["smart"]
        self.assertEqual(smart_data["protocol"], "NVMe")
        self.assertEqual(smart_data["status"], "ok")
        self.assertEqual(smart_data["entries"][0]["key"], "temperature")

    def test_unavailable_shows_reason(self):
        rc, out, err, _ = run_cli_smart(
            [], [SATA_DISK],
            smart_collect=collect_with_report(PERMISSION_REPORT))
        self.assertEqual(rc, 0)
        self.assertIn("SMART (ATA): NOT AVAILABLE", out)
        self.assertIn("Permission denied", out)
        # Ohne --smart: Hinweis auf stderr, kein sudo-Aufruf
        self.assertIn("--smart", err)

    def test_smart_flag_triggers_sudo_on_permission_error(self):
        rc, out, err, sudo = run_cli_smart(
            ["--smart"], [SATA_DISK],
            smart_collect=collect_with_report(PERMISSION_REPORT),
            sudo_rc=0)
        # sudo-Lauf erfolgreich -> Exit-Code des Kindprozesses
        self.assertEqual(rc, 0)
        sudo.assert_called_once()
        sudo_argv = sudo.call_args[0][0]
        self.assertIn("--smart", sudo_argv)
        # Elternprozess rendert nicht erneut
        self.assertNotIn("DISKINFO", out)

    def test_smart_flag_no_sudo_when_not_needed(self):
        rc, out, err, sudo = run_cli_smart(
            ["--smart"], [NVME_DISK],
            smart_collect=collect_with_report(OK_REPORT))
        self.assertEqual(rc, 0)
        sudo.assert_not_called()
        self.assertIn("SMART (NVMe): OK", out)

    def test_smart_flag_sudo_missing_degrades(self):
        rc, out, err, sudo = run_cli_smart(
            ["--smart"], [SATA_DISK],
            smart_collect=collect_with_report(PERMISSION_REPORT),
            sudo_rc=None)
        self.assertEqual(rc, 0)
        sudo.assert_called_once()
        # Nach fehlgeschlagenem sudo: normale (eingeschränkte) Ausgabe
        self.assertIn("DISKINFO", out)
        self.assertIn("NOT AVAILABLE", out)

    def test_smart_flag_root_skips_sudo(self):
        rc, out, err, sudo = run_cli_smart(
            ["--smart"], [SATA_DISK],
            smart_collect=collect_with_report(PERMISSION_REPORT),
            is_root=True)
        self.assertEqual(rc, 0)
        sudo.assert_not_called()
        self.assertIn("NOT AVAILABLE", out)

    def test_no_smart_flag_keeps_old_behavior(self):
        rc, out, err, _ = run_cli_smart([], [SATA_DISK])
        self.assertEqual(rc, 0)
        self.assertNotIn("SMART", out)


# ---------------------------------------------------------------------------
# SMART-Tabellenzeilen (Desktop-Oberfläche)
# ---------------------------------------------------------------------------

class TestSmartTableRows(unittest.TestCase):
    """SmartReport.table: ATA-Attribute und NVMe-Log-Felder."""

    # --- ATA -------------------------------------------------------------
    def test_ata_table_rows_from_parsed_attrs(self):
        attrs = ata.parse_smart_attributes(ata_smart_data(ATA_ATTRS))
        thresholds = ata.parse_smart_thresholds(
            ata_smart_thresholds(ATA_THRESHOLDS))
        rows = ata._build_table(attrs, thresholds, "WD Test", None)
        self.assertEqual(len(rows), len(ATA_ATTRS))
        by_id = {r.attr_id: r for r in rows}
        # ID-Format und Spec-Name
        self.assertIn("0x05", by_id)
        self.assertIn("Reallocated", by_id["0x05"].name)
        # Rohwert bleibt erhalten
        self.assertEqual(by_id["0x09"].raw, "12345")
        # interpretierter Wert: "current/worst thr=N"
        self.assertIn("thr=10", by_id["0x05"].value)
        # Erklärungstext vorhanden
        self.assertTrue(by_id["0x05"].explain)

    def test_ata_table_row_status_warning_on_pending(self):
        attrs = {0xC5: ata.SmartAttr(
            attr_id=0xC5, flags=0x6303, current=90, worst=90,
            raw=7, status=0)}
        rows = ata._build_table(attrs, {}, None, None)
        self.assertEqual(rows[0].status, SMART_WARNING)

    def test_ata_table_ssd_rows_all_ok(self):
        """SSD-Platzhalter (0x05/0xC5/0xC6 raw>0) -> alle OK."""
        attrs = {
            0x05: ata.SmartAttr(attr_id=0x05, flags=0x6303,
                                current=100, worst=100, raw=100,
                                status=0),
            0xC5: ata.SmartAttr(attr_id=0xC5, flags=0x6303,
                                current=100, worst=100, raw=100,
                                status=0),
        }
        # Identify mit rotation_rate=1 -> SSD
        identify = ata.AtaIdentify(rotation_rate=1)
        rows = ata._build_table(attrs, {}, "Test SSD", identify)
        for row in rows:
            self.assertEqual(row.status, SMART_OK)

    def test_ata_table_unknown_attr_gets_generic_name(self):
        attrs = {0x99: ata.SmartAttr(
            attr_id=0x99, flags=0, current=50, worst=40,
            raw=1234, status=0)}
        rows = ata._build_table(attrs, {}, None, None)
        self.assertIn("0x99", rows[0].name)

    # --- NVMe ------------------------------------------------------------
    def test_nvme_table_rows_cover_spec_fields(self):
        log = nvme_smart_log(temp_kelvin=313, pct_used=45,
                             media_errors=3)
        rows = nvme._build_table(log)
        names = {r.name for r in rows}
        for expected in ("Critical Warning", "Composite Temperature",
                         "Available Spare",
                         "Available Spare Threshold",
                         "Percentage Used", "Data Units Read",
                         "Data Units Written", "Host Read Commands",
                         "Host Write Commands", "Controller Busy Time",
                         "Power Cycles", "Power On Hours",
                         "Unsafe Shutdowns",
                         "Media and Data Integrity Errors",
                         "Error Information Log Entries"):
            self.assertIn(expected, names)

    def test_nvme_table_values_and_status(self):
        log = nvme_smart_log(temp_kelvin=313, pct_used=45,
                             media_errors=3, critical_warning=0x01)
        rows = nvme._build_table(log)
        by_name = {r.name: r for r in rows}
        self.assertEqual(by_name["Composite Temperature"].value,
                         "40 °C")
        self.assertEqual(by_name["Percentage Used"].value, "45 %")
        # critical_warning=0x01 -> Warnung
        self.assertEqual(by_name["Critical Warning"].status,
                         SMART_WARNING)
        # media_errors>0 -> Warnung
        self.assertEqual(
            by_name["Media and Data Integrity Errors"].status,
            SMART_WARNING)
        # Rohwerte als Text erhalten
        self.assertEqual(by_name["Composite Temperature"].raw,
                         str(313))

    def test_nvme_table_explain_present(self):
        log = nvme_smart_log()
        rows = nvme._build_table(log)
        self.assertTrue(all(r.explain for r in rows))

    def test_report_table_attached_in_probe_paths(self):
        """_build_report soll die Tabelle nicht selbst setzen – probe()
        hängt sie an; hier prüfen wir die Tabelle direkt."""
        log = nvme_smart_log()
        self.assertIsInstance(nvme._build_table(log), list)
        self.assertTrue(nvme._build_table(log))


if __name__ == "__main__":
    unittest.main()
