"""NVMe SMART-Abfrage über den Admin-Command-Pfad.

Kommuniziert direkt mit dem NVMe-Admin-Character-Device ``/dev/nvmeX``
über ``NVME_IOCTL_ADMIN_CMD`` (siehe ``<linux/nvme_ioctl.h``). Es werden
ausschließlich lesende Kommandos aus der Positivliste in
``commands.py`` gesendet: Identify Controller, Identify Namespace und
Get Log Page (SMART/Health Information).
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import os
import re

from ..format import format_bytes
from ..i18n import _
from . import commands, explain
from .commands import SmartCommandNotAllowed
from .model import (ERR_ERROR, ERR_IO, ERR_PERMISSION, ERR_UNSUPPORTED,
                    SMART_CRITICAL, SMART_OK, SMART_UNAVAILABLE,
                    SMART_WARNING, SmartEntry, SmartError, SmartReport,
                    SmartTableRow, overall_health_entry)

# ---------------------------------------------------------------------------
# Kernel-UAPI: struct nvme_passthru_cmd (nvme_ioctl.h)
# ---------------------------------------------------------------------------


class _NvmePassthruCmd(ctypes.Structure):
    _fields_ = [
        ("opcode", ctypes.c_uint8),
        ("flags", ctypes.c_uint8),
        ("rsvd1", ctypes.c_uint16),
        ("nsid", ctypes.c_uint32),
        ("cdw2", ctypes.c_uint32),
        ("cdw3", ctypes.c_uint32),
        ("metadata", ctypes.c_uint64),
        ("addr", ctypes.c_uint64),
        ("metadata_len", ctypes.c_uint32),
        ("data_len", ctypes.c_uint32),
        ("cdw10", ctypes.c_uint32),
        ("cdw11", ctypes.c_uint32),
        ("cdw12", ctypes.c_uint32),
        ("cdw13", ctypes.c_uint32),
        ("cdw14", ctypes.c_uint32),
        ("cdw15", ctypes.c_uint32),
        ("timeout_ms", ctypes.c_uint32),
        ("result", ctypes.c_uint32),
    ]


# NVME_IOCTL_ADMIN_CMD = _IOWR('N', 0x41, struct nvme_passthru_cmd)
_NVME_IOCTL_ADMIN_CMD = (
    (3 << 30)                      # _IOC_READ | _IOC_WRITE
    | (ord("N") << 8)
    | 0x41
    | (ctypes.sizeof(_NvmePassthruCmd) << 16)
)

_ADMIN_TIMEOUT_MS = 10000
_NS_ALL = 0xFFFFFFFF

_IDENTIFY_SIZE = 4096
_SMART_LOG_SIZE = 512
_SMART_LOG_LID = commands.NVME_LOGPAGE_SMART_HEALTH

_CNS_CONTROLLER = 1
_CNS_NAMESPACE = 0

# Offsets im SMART/Health-Log (NVMe Base Specification, Log Page 0x02)
_OFF_CRITICAL_WARNING = 0
_OFF_COMPOSITE_TEMP = 1      # u16, Kelvin
_OFF_AVAIL_SPARE = 3
_OFF_AVAIL_SPARE_THRESH = 4
_OFF_PERCENTAGE_USED = 5
# 128-bit-Zähler (je 16 Byte, little-endian)
_OFF_DATA_UNITS_READ = 32
_OFF_DATA_UNITS_WRITTEN = 48
_OFF_HOST_READ_COMMANDS = 64
_OFF_HOST_WRITE_COMMANDS = 80
_OFF_CONTROLLER_BUSY_TIME = 96    # Minuten
_OFF_POWER_CYCLES = 112
_OFF_POWER_ON_HOURS = 128
_OFF_UNSAFE_SHUTDOWNS = 144
_OFF_MEDIA_ERRORS = 160
_OFF_ERR_LOG_ENTRIES = 176
_OFF_WARNING_TEMP_TIME = 192      # u32, Minuten
_OFF_CRITICAL_TEMP_TIME = 196     # u32, Minuten
_OFF_TEMP_SENSORS = 200           # 8 × u16, Kelvin
_OFF_THERMAL_COUNT1 = 216         # u32, Übergänge in TMT1
_OFF_THERMAL_COUNT2 = 220         # u32, Übergänge in TMT2
_OFF_THERMAL_TIME1 = 224          # u32, Sekunden
_OFF_THERMAL_TIME2 = 228          # u32, Sekunden

# Identify Controller: Serial (4:24), Model (24:64), Firmware (64:72)
_ID_SERIAL = slice(4, 24)
_ID_MODEL = slice(24, 64)
_ID_FIRMWARE = slice(64, 72)
# Identify Namespace: NGUID (0:16), EUI64 (16:24)
_NS_NGUID = slice(0, 16)
_NS_EUI64 = slice(16, 24)

# Critical-Warning-Bits (Byte 0 des SMART-Logs)
_CRIT_WARNING_BITS = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40]
# Bits, die einen kritischen Gesamtzustand bedeuten
_CRIT_SEVERE_MASK = 0x3C  # degraded | read-only | backup | pmem-readonly

_NVME_NAME_RE = re.compile(r"^nvme(\d+)n(\d+)$")


# ---------------------------------------------------------------------------
# Gerätezugriff
# ---------------------------------------------------------------------------

def split_device(path: str) -> tuple[str, int] | None:
    """Bildet ``/dev/nvme0n1`` auf Admin-Device und Namespace-ID ab.

    Rückgabe: ``("/dev/nvme0", 1)`` oder ``None``, wenn der Name nicht
    dem NVMe-Schema entspricht.
    """
    match = _NVME_NAME_RE.match(os.path.basename(path))
    if not match:
        return None
    return f"/dev/nvme{match.group(1)}", int(match.group(2))


def is_nvme_device(path: str) -> bool:
    return split_device(path) is not None


def _errno_kind(exc: OSError) -> str:
    if exc.errno in (errno.EPERM, errno.EACCES):
        return ERR_PERMISSION
    if exc.errno in (errno.ENOTTY, errno.EINVAL, errno.ENODEV,
                     errno.ENOMSG, errno.EOPNOTSUPP):
        return ERR_UNSUPPORTED
    if exc.errno == errno.EIO:
        return ERR_IO
    return ERR_ERROR


def _admin_command(ctrl_path: str, opcode: int, nsid: int,
                   cdw10: int = 0, cdw11: int = 0,
                   data_len: int = 0) -> bytes:
    """Sendet ein NVMe-Admin-Kommando und gibt die Datenphase zurück.

    Die Positivliste wird vor dem ioctl erzwungen; andere Kommandos
    werden abgelehnt.
    """
    commands.require_nvme_opcode(opcode)
    # data_buf muss bis nach dem ioctlreferenziert bleiben: der Kernel
    # schreibt die Nutzdaten über cmd.addr in diesen Puffer.
    data_buf = (ctypes.c_uint8 * data_len)() if data_len else None
    cmd = _NvmePassthruCmd()
    cmd.opcode = opcode
    cmd.nsid = nsid
    cmd.addr = ctypes.addressof(data_buf) if data_buf is not None else 0
    cmd.data_len = data_len
    cmd.cdw10 = cdw10
    cmd.cdw11 = cdw11
    cmd.timeout_ms = _ADMIN_TIMEOUT_MS
    try:
        fd = os.open(ctrl_path, os.O_RDWR)
    except OSError as exc:
        raise SmartError(_errno_kind(exc),
                         _("cannot open {path}: {err}").format(
                             path=ctrl_path, err=exc.strerror)) from exc
    # Puffer-Sicht auf die Struktur: der Kernel kopiert das
    # nvme_passthru_cmd per copy_from/to_user und schreibt die
    # Ergebnis-Register (result) zurück an dieselbe Adresse.
    io_buf = (ctypes.c_char * ctypes.sizeof(cmd)).from_buffer(cmd)
    try:
        fcntl.ioctl(fd, _NVME_IOCTL_ADMIN_CMD, io_buf)
    except OSError as exc:
        raise SmartError(_errno_kind(exc),
                         _("NVMe admin command 0x{op:02x} failed: "
                           "{err}").format(op=opcode, err=exc.strerror)
                         ) from exc
    finally:
        os.close(fd)
    return bytes(data_buf) if data_buf is not None else b""


def identify_controller(ctrl_path: str) -> bytes:
    """Identify Controller (Opcode 0x06, CNS = 1)."""
    # CNS steht in CDW10 Bits 7:0 (CNTID in Bits 31:16)
    commands.require_nvme_identify_cns(_CNS_CONTROLLER)
    return _admin_command(ctrl_path, commands.NVME_ADMIN_IDENTIFY,
                          nsid=0, cdw10=_CNS_CONTROLLER,
                          data_len=_IDENTIFY_SIZE)


def identify_namespace(ctrl_path: str, nsid: int) -> bytes:
    """Identify Namespace (Opcode 0x06, CNS = 0)."""
    commands.require_nvme_identify_cns(_CNS_NAMESPACE)
    return _admin_command(ctrl_path, commands.NVME_ADMIN_IDENTIFY,
                          nsid=nsid, cdw10=_CNS_NAMESPACE,
                          data_len=_IDENTIFY_SIZE)


def get_smart_log(ctrl_path: str) -> bytes:
    """Get Log Page SMART/Health Information (LID 0x02, global)."""
    commands.require_nvme_log_page(_SMART_LOG_LID)
    num_dwords = _SMART_LOG_SIZE // 4
    cdw10 = _SMART_LOG_LID | ((num_dwords - 1) << 16)
    return _admin_command(ctrl_path, commands.NVME_ADMIN_GET_LOG_PAGE,
                          nsid=_NS_ALL, cdw10=cdw10,
                          data_len=_SMART_LOG_SIZE)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _ascii_field(data: bytes, span: slice) -> str | None:
    """Dekodiert ein ASCII-Feld; Leerzeichen-/NUL-Padding wird entfernt."""
    text = (data[span].decode("ascii", errors="replace")
            .replace("\x00", " ").strip())
    return text or None


def _u16le(data: bytes, off: int) -> int:
    return int.from_bytes(data[off:off + 2], "little")


def _u32le(data: bytes, off: int) -> int:
    return int.from_bytes(data[off:off + 4], "little")


def _counter128(data: bytes, off: int) -> int:
    """128-bit little-endian Zähler."""
    return int.from_bytes(data[off:off + 16], "little")


def _critical_warnings(flags: int) -> list[str]:
    """Übersetzt die gesetzten Critical-Warning-Bits (Late Binding)."""
    texts = {
        0x01: _("available spare below threshold"),
        0x02: _("temperature above threshold"),
        0x04: _("reliability degraded"),
        0x08: _("media read-only"),
        0x10: _("volatile memory backup failed"),
        0x20: _("persistent memory read-only"),
        0x40: _("indeterminate controller personality"),
    }
    return [texts[bit] for bit in _CRIT_WARNING_BITS if flags & bit]


def _entry(key: str, value: str, numeric=None, note: str | None = None):
    return SmartEntry(key=key, value=value, numeric=numeric, note=note)


def _data_units_entry(key: str, raw_units: int) -> SmartEntry:
    """Data Units: gezählt in Tausendern von 512-Byte-Einheiten.

    0 bedeutet „nicht gemeldet" (NVMe-Spezifikation).
    """
    if raw_units == 0:
        return _entry(key, "-")
    return _entry(key, format_bytes(raw_units * 512_000),
                  numeric=raw_units * 512_000)


def _build_report(log: bytes, ident: bytes | None,
                  ns_ident: bytes | None) -> SmartReport:
    entries: list[SmartEntry] = []
    notes: list[str] = []
    status = SMART_OK

    def escalate(new_status: str) -> None:
        nonlocal status
        order = {SMART_OK: 0, SMART_WARNING: 1,
                 SMART_CRITICAL: 2, SMART_UNAVAILABLE: 3}
        if order[new_status] > order[status]:
            status = new_status

    crit = log[_OFF_CRITICAL_WARNING]
    warnings = _critical_warnings(crit)
    entries.append(_entry("critical_warning",
                          ", ".join(warnings) if warnings else "-",
                          numeric=crit))
    if crit & _CRIT_SEVERE_MASK:
        escalate(SMART_CRITICAL)
    elif crit:
        escalate(SMART_WARNING)

    temp_k = _u16le(log, _OFF_COMPOSITE_TEMP)
    temp_c = temp_k - 273 if temp_k else None
    entries.append(_entry("temperature",
                          f"{temp_c} °C" if temp_c is not None else "-",
                          numeric=temp_c))

    spare = log[_OFF_AVAIL_SPARE]
    spare_thresh = log[_OFF_AVAIL_SPARE_THRESH]
    pct_used = log[_OFF_PERCENTAGE_USED]
    entries.append(_entry("available_spare", f"{spare} %", numeric=spare))
    entries.append(_entry("available_spare_threshold",
                          f"{spare_thresh} %", numeric=spare_thresh))
    entries.append(_entry("percentage_used", f"{pct_used} %",
                          numeric=pct_used))
    # Verbleibende Lebensdauer = 100 - Percentage Used; bei Werten
    # über 100 darf das Ergebnis nicht negativ werden.
    remaining = max(0, 100 - pct_used)
    entries.append(_entry("life_remaining", f"{remaining} %",
                          numeric=remaining))
    if pct_used > 100:
        escalate(SMART_CRITICAL)
        notes.append(_("specified endurance exceeded"))
    elif pct_used >= 100:
        escalate(SMART_WARNING)
    # Schwellwert 0 = nicht gesetzt. Laut Spezifikation gilt die
    # Reserve erst als kritisch, wenn sie unter die Schwelle fällt.
    if spare_thresh > 0 and spare < spare_thresh:
        escalate(SMART_WARNING)

    entries.append(_data_units_entry("data_units_read",
                                     _counter128(log, _OFF_DATA_UNITS_READ)))
    entries.append(_data_units_entry("data_units_written",
                                     _counter128(log, _OFF_DATA_UNITS_WRITTEN)))
    entries.append(_entry("host_read_commands",
                          str(_counter128(log, _OFF_HOST_READ_COMMANDS)),
                          numeric=_counter128(log, _OFF_HOST_READ_COMMANDS)))
    entries.append(_entry("host_write_commands",
                          str(_counter128(log, _OFF_HOST_WRITE_COMMANDS)),
                          numeric=_counter128(log, _OFF_HOST_WRITE_COMMANDS)))
    entries.append(_entry("controller_busy_time",
                          f"{_counter128(log, _OFF_CONTROLLER_BUSY_TIME)} min",
                          numeric=_counter128(
                              log, _OFF_CONTROLLER_BUSY_TIME)))
    entries.append(_entry("power_cycles",
                          str(_counter128(log, _OFF_POWER_CYCLES)),
                          numeric=_counter128(log, _OFF_POWER_CYCLES)))
    entries.append(_entry("power_on_hours",
                          f"{_counter128(log, _OFF_POWER_ON_HOURS)} h",
                          numeric=_counter128(log, _OFF_POWER_ON_HOURS)))
    entries.append(_entry("unsafe_shutdowns",
                          str(_counter128(log, _OFF_UNSAFE_SHUTDOWNS)),
                          numeric=_counter128(log, _OFF_UNSAFE_SHUTDOWNS)))
    media_errors = _counter128(log, _OFF_MEDIA_ERRORS)
    entries.append(_entry("media_errors", str(media_errors),
                          numeric=media_errors))
    if media_errors:
        escalate(SMART_WARNING)
    entries.append(_entry("error_log_entries",
                          str(_counter128(log, _OFF_ERR_LOG_ENTRIES)),
                          numeric=_counter128(log, _OFF_ERR_LOG_ENTRIES)))

    # Temperatur-Überschreitungszeiten (Minuten)
    for key, off in (("warning_temperature_time", _OFF_WARNING_TEMP_TIME),
                     ("critical_temperature_time",
                      _OFF_CRITICAL_TEMP_TIME)):
        minutes = _u32le(log, off)
        entries.append(_entry(key, f"{minutes} min", numeric=minutes))

    # Zusätzliche Temperatursensoren (Kelvin; 0 = nicht gemeldet)
    for i in range(8):
        sensor_k = _u16le(log, _OFF_TEMP_SENSORS + i * 2)
        if sensor_k == 0 or sensor_k == 0xFFFF:
            continue
        sensor_c = sensor_k - 273
        entries.append(_entry(f"temp_sensor_{i + 1}",
                              f"{sensor_c} °C", numeric=sensor_c))

    # Thermisches Management (TMT1/TMT2): Anzahl der Übergänge und
    # Gesamtzeit in Sekunden
    for key, off, unit in (
            ("thermal_mgmt_count_1", _OFF_THERMAL_COUNT1, ""),
            ("thermal_mgmt_count_2", _OFF_THERMAL_COUNT2, ""),
            ("thermal_mgmt_time_1", _OFF_THERMAL_TIME1, " s"),
            ("thermal_mgmt_time_2", _OFF_THERMAL_TIME2, " s")):
        raw = _u32le(log, off)
        if raw == 0:
            continue
        entries.append(_entry(key, f"{raw}{unit}", numeric=raw))

    if ident is not None and len(ident) >= 72:
        serial = _ascii_field(ident, _ID_SERIAL)
        firmware = _ascii_field(ident, _ID_FIRMWARE)
        if serial:
            entries.append(_entry("serial_number", serial))
        if firmware:
            entries.append(_entry("firmware_revision", firmware))
    if ns_ident is not None and len(ns_ident) >= 24:
        eui64 = ns_ident[_NS_EUI64]
        nguid = ns_ident[_NS_NGUID]
        if any(eui64):
            eui_text = ":".join(f"{b:02X}" for b in eui64)
            entries.append(_entry("namespace_eui64", eui_text))
        elif any(nguid):
            entries.append(_entry("namespace_nguid", nguid.hex()))

    entries.insert(0, overall_health_entry(status, entries))
    return SmartReport(protocol="NVMe", status=status, entries=entries,
                       message="; ".join(notes) if notes else None)


def _nvme_row(attr_off: int, key: str, name: str, value: str,
              raw, numeric, status: str = SMART_OK) -> SmartTableRow:
    """Erzeugt eine SMART-Tabellenzeile für ein NVMe-Log-Feld."""
    return SmartTableRow(
        attr_id=f"0x{attr_off:02X}", name=name, value=value,
        raw=str(raw), status=status, numeric=numeric,
        explain=explain.nvme_explain(key))


def _build_table(log: bytes) -> list[SmartTableRow]:
    """Erzeugt die SMART-Tabelle aus dem NVMe SMART/Health-Log.

    Die ``attr_id`` ist das Byte-Offset des Feldes im Log (laut
    NVMe-Spezifikation); ``raw`` enthält den Originalwert.
    """
    rows: list[SmartTableRow] = []

    crit = log[_OFF_CRITICAL_WARNING]
    crit_status = (SMART_CRITICAL if crit & _CRIT_SEVERE_MASK
                   else SMART_WARNING if crit else SMART_OK)
    warnings = _critical_warnings(crit)
    rows.append(_nvme_row(
        _OFF_CRITICAL_WARNING, "critical_warning",
        _("Critical Warning"),
        ", ".join(warnings) if warnings else "-",
        crit, crit, crit_status))

    temp_k = _u16le(log, _OFF_COMPOSITE_TEMP)
    temp_c = temp_k - 273 if temp_k else None
    rows.append(_nvme_row(
        _OFF_COMPOSITE_TEMP, "temperature",
        _("Composite Temperature"),
        f"{temp_c} °C" if temp_c is not None else "-",
        temp_k, temp_c))

    spare = log[_OFF_AVAIL_SPARE]
    spare_thresh = log[_OFF_AVAIL_SPARE_THRESH]
    pct_used = log[_OFF_PERCENTAGE_USED]
    rows.append(_nvme_row(
        _OFF_AVAIL_SPARE, "available_spare",
        _("Available Spare"), f"{spare} %", spare, spare))
    rows.append(_nvme_row(
        _OFF_AVAIL_SPARE_THRESH, "available_spare_threshold",
        _("Available Spare Threshold"), f"{spare_thresh} %",
        spare_thresh, spare_thresh))
    pct_status = (SMART_CRITICAL if pct_used > 100
                  else SMART_WARNING if pct_used >= 100 else SMART_OK)
    rows.append(_nvme_row(
        _OFF_PERCENTAGE_USED, "percentage_used",
        _("Percentage Used"), f"{pct_used} %", pct_used, pct_used,
        pct_status))

    rows.append(_nvme_row(
        _OFF_DATA_UNITS_READ, "data_units_read",
        _("Data Units Read"),
        _data_units_entry("data_units_read",
                          _counter128(log, _OFF_DATA_UNITS_READ)).value,
        _counter128(log, _OFF_DATA_UNITS_READ),
        _counter128(log, _OFF_DATA_UNITS_READ) * 512_000))
    rows.append(_nvme_row(
        _OFF_DATA_UNITS_WRITTEN, "data_units_written",
        _("Data Units Written"),
        _data_units_entry("data_units_written",
                          _counter128(log, _OFF_DATA_UNITS_WRITTEN)).value,
        _counter128(log, _OFF_DATA_UNITS_WRITTEN),
        _counter128(log, _OFF_DATA_UNITS_WRITTEN) * 512_000))

    for off, key, name in (
            (_OFF_HOST_READ_COMMANDS, "host_read_commands",
             _("Host Read Commands")),
            (_OFF_HOST_WRITE_COMMANDS, "host_write_commands",
             _("Host Write Commands")),
            (_OFF_CONTROLLER_BUSY_TIME, "controller_busy_time",
             _("Controller Busy Time")),
            (_OFF_POWER_CYCLES, "power_cycles", _("Power Cycles")),
            (_OFF_UNSAFE_SHUTDOWNS, "unsafe_shutdowns",
             _("Unsafe Shutdowns"))):
        raw_val = _counter128(log, off)
        if key == "controller_busy_time":
            value = f"{raw_val} min"
        else:
            value = str(raw_val)
        rows.append(_nvme_row(off, key, name, value, raw_val, raw_val))

    poh = _counter128(log, _OFF_POWER_ON_HOURS)
    rows.append(_nvme_row(
        _OFF_POWER_ON_HOURS, "power_on_hours",
        _("Power On Hours"), f"{poh} h", poh, poh))

    media_errors = _counter128(log, _OFF_MEDIA_ERRORS)
    rows.append(_nvme_row(
        _OFF_MEDIA_ERRORS, "media_errors",
        _("Media and Data Integrity Errors"), str(media_errors),
        media_errors, media_errors,
        SMART_WARNING if media_errors else SMART_OK))
    rows.append(_nvme_row(
        _OFF_ERR_LOG_ENTRIES, "error_log_entries",
        _("Error Information Log Entries"),
        str(_counter128(log, _OFF_ERR_LOG_ENTRIES)),
        _counter128(log, _OFF_ERR_LOG_ENTRIES),
        _counter128(log, _OFF_ERR_LOG_ENTRIES)))

    for off, key, name in (
            (_OFF_WARNING_TEMP_TIME, "warning_temperature_time",
             _("Warning Composite Temperature Time")),
            (_OFF_CRITICAL_TEMP_TIME, "critical_temperature_time",
             _("Critical Composite Temperature Time"))):
        minutes = _u32le(log, off)
        rows.append(_nvme_row(off, key, name, f"{minutes} min",
                              minutes, minutes))

    for i in range(8):
        sensor_k = _u16le(log, _OFF_TEMP_SENSORS + i * 2)
        if sensor_k == 0 or sensor_k == 0xFFFF:
            continue
        sensor_c = sensor_k - 273
        rows.append(_nvme_row(
            _OFF_TEMP_SENSORS + i * 2, f"temp_sensor_{i + 1}",
            _("Temperature Sensor {n}").format(n=i + 1),
            f"{sensor_c} °C", sensor_k, sensor_c))

    for off, key, name, unit in (
            (_OFF_THERMAL_COUNT1, "thermal_mgmt_count_1",
             _("Thermal Management Temperature 1 Transition Count"), ""),
            (_OFF_THERMAL_COUNT2, "thermal_mgmt_count_2",
             _("Thermal Management Temperature 2 Transition Count"), ""),
            (_OFF_THERMAL_TIME1, "thermal_mgmt_time_1",
             _("Thermal Management Time 1"), " s"),
            (_OFF_THERMAL_TIME2, "thermal_mgmt_time_2",
             _("Thermal Management Time 2"), " s")):
        raw_val = _u32le(log, off)
        if raw_val == 0:
            continue
        rows.append(_nvme_row(off, key, name, f"{raw_val}{unit}",
                              raw_val, raw_val))

    return rows


def _optional(func):
    """Führt eine optionale Abfrage aus; Fehler -> (None, exception)."""
    try:
        return func(), None
    except (SmartError, OSError, SmartCommandNotAllowed) as exc:
        return None, exc


def probe(path: str, model: str | None = None) -> SmartReport:
    """Liest den SMART-Status eines NVMe-Namensraumgeräts."""
    device = split_device(path)
    if device is None:
        return SmartReport.unavailable(
            "NVMe", ERR_UNSUPPORTED,
            _("'{path}' is not an NVMe namespace device.").format(
                path=path))
    ctrl_path, nsid = device
    try:
        log = get_smart_log(ctrl_path)
    except SmartError as exc:
        return SmartReport.unavailable("NVMe", exc.kind, exc.message)
    except OSError as exc:
        return SmartReport.unavailable(
            "NVMe", _errno_kind(exc),
            _("SMART log page read failed: {err}").format(
                err=exc.strerror))
    ident, ident_err = _optional(
        lambda: identify_controller(ctrl_path))
    ns_ident, _ns_err = _optional(
        lambda: identify_namespace(ctrl_path, nsid))
    if ident is not None and not any(ident):
        ident = None
        ident_err = SmartError(ERR_IO, _("empty identify data"))
    report = _build_report(log, ident, ns_ident)
    report.table = _build_table(log)
    if ident_err is not None:
        note = _("Controller identify data unavailable: {err}").format(
            err=ident_err)
        report.message = (f"{report.message}; {note}"
                          if report.message else note)
    return report
