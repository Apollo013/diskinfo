"""Terminal- und JSON-Ausgabe."""

from __future__ import annotations

import json
import unicodedata
from dataclasses import asdict

from .format import format_bytes, format_percent
from .i18n import _
from .model import Disk, Partition
from .smart.model import ATA_ATTR_NAMES as _ATA_ATTR_NAMES

SEP_LINE_EQ = "=" * 80
SEP_LINE_DASH = "-" * 80

# Feste Spaltenreihenfolge; die sichtbaren Überschriften werden
# in _headers() zur Laufzeit übersetzt.
_COLUMNS = ["PARTITION", "TOTAL", "USED", "FREE", "USAGE",
            "LABEL", "MOUNTPOINT"]
_COL_USAGE = _COLUMNS.index("USAGE")

_ANSI_RESET = "\x1b[0m"


def _headers() -> list[str]:
    """Übersetzte Spaltenüberschriften in _COLUMNS-Reihenfolge."""
    return [_("PARTITION"), _("TOTAL"), _("USED"), _("FREE"),
            _("USAGE"), _("LABEL"), _("MOUNTPOINT")]


def _display_width(text: str) -> int:
    """Terminal-Spaltenbreite: CJK-Vollbreitenzeichen belegen zwei
    Spalten, kombinierende Zeichen keine."""
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def _pad(text: str, width: int) -> str:
    """``ljust`` nach Anzeigebreite statt Zeichenanzahl."""
    return text + " " * max(0, width - _display_width(text))


def _paint(text: str, *codes: str) -> str:
    """Setzt ANSI-Farbcodes; muss erst nach der Breitenberechnung
    aufgerufen werden, da Escape-Sequenzen die sichtbare Länge
    verfälschen."""
    if not codes:
        return text
    prefix = "".join(f"\x1b[{code}m" for code in codes)
    return f"{prefix}{text}{_ANSI_RESET}"


def _usage_cells(part: Partition) -> tuple[str, str, str, int | None]:
    """Liefert (BELEGT, FREI, BELEGUNG, Prozentzahl|None)."""
    usage = part.usage_for_display()
    if usage is None:
        return "-", "-", "-", None
    return (
        format_bytes(usage.used),
        format_bytes(usage.avail),
        format_percent(usage.percent),
        usage.percent,
    )


def _row_cells(part: Partition) -> tuple[list[str], int | None]:
    belegt, frei, belegung, percent = _usage_cells(part)
    mountpoints = (", ".join(part.mountpoints)
                   if part.mountpoints else _("NOT MOUNTED"))
    cells = [
        part.name,
        format_bytes(part.size),
        belegt,
        frei,
        belegung,
        part.label or "-",
        mountpoints,
    ]
    return cells, percent


def _usage_color(percent: int) -> str:
    """Belegungsfarben: unter 70 % grün, unter 90 % gelb, sonst rot."""
    if percent < 70:
        return "32"
    if percent < 90:
        return "33"
    return "31"


# SMART-Anzeige: die Labels werden erst beim Rendern über gettext
# aufgelöst (Late Binding), damit ein Locale-Wechsel zur Laufzeit
# funktioniert; die Literale sind für xgettext sichtbar.
# Die ATA-Attributnamen (SFF-8035) werden von render.py und der
# SMART-Tabelle gemeinsam aus smart.model bezogen.


def _smart_label(key: str) -> str:
    labels = {
        "critical_warning": _("Critical Warning"),
        "temperature": _("Temperature"),
        "available_spare": _("Available Spare"),
        "available_spare_threshold": _("Available Spare Threshold"),
        "percentage_used": _("Percentage Used"),
        "life_remaining": _("Life Remaining"),
        "data_units_read": _("Data Units Read"),
        "data_units_written": _("Data Units Written"),
        "host_read_commands": _("Host Read Commands"),
        "host_write_commands": _("Host Write Commands"),
        "controller_busy_time": _("Controller Busy Time"),
        "power_cycles": _("Power Cycles"),
        "power_on_hours": _("Power On Hours"),
        "unsafe_shutdowns": _("Unsafe Shutdowns"),
        "media_errors": _("Media and Data Integrity Errors"),
        "error_log_entries": _("Error Log Entries"),
        "warning_temperature_time": _("Warning Temperature Time"),
        "critical_temperature_time": _("Critical Temperature Time"),
        "thermal_mgmt_count_1": _(
            "Thermal Management Temperature 1 Transition Count"),
        "thermal_mgmt_count_2": _(
            "Thermal Management Temperature 2 Transition Count"),
        "thermal_mgmt_time_1": _("Thermal Management Time 1"),
        "thermal_mgmt_time_2": _("Thermal Management Time 2"),
        "serial_number": _("Serial Number"),
        "firmware_revision": _("Firmware Revision"),
        "namespace_eui64": _("Namespace EUI-64"),
        "namespace_nguid": _("Namespace NGUID"),
        "overall_health": _("SMART Overall Health"),
        "reallocated_sectors": _("Reallocated Sector Count"),
        "current_pending_sectors": _("Current Pending Sector Count"),
        "offline_uncorrectable": _("Offline Uncorrectable"),
        "power_cycle_count": _("Power Cycle Count"),
        "ssd_wear_level": _("SSD Wear Level"),
        "total_host_writes": _("Total Host Writes"),
        "host_reads": _("Host Reads"),
        "start_stop_count": _("Start/Stop Count"),
        "spin_retry_count": _("Spin Retry Count"),
        "calibration_retry_count": _("Calibration Retry Count"),
        "command_timeout": _("Command Timeout Count"),
        "power_off_retract_count": _("Power-Off Retract Count"),
        "load_unload_cycle_count": _("Load/Unload Cycle Count"),
        "reallocation_event_count": _("Reallocation Event Count"),
        "interface_crc_errors": _("Interface CRC Error Count"),
        "total_uncorrected_errors": _("Total Uncorrected Errors"),
        "airflow_temperature": _("Airflow Temperature"),
        "ata_version": _("ATA Version"),
        "sata_speed": _("SATA Speed"),
        "logical_sector_size": _("Logical Sector Size"),
        "rotation_rate": _("Rotation Rate"),
        "form_factor": _("Form Factor"),
        "lba48": _("48-bit LBA"),
        "ncq": _("NCQ"),
        "trim": _("TRIM"),
        "nv_cache": _("NV Cache"),
        "device_sleep": _("Device Sleep"),
        "ata_streaming": _("ATA Streaming"),
        "gpl": _("General Purpose Logging"),
        "aam": _("AAM"),
        "apm": _("APM"),
    }
    if key in labels:
        return labels[key]
    if key.startswith("temp_sensor_"):
        suffix = key[len("temp_sensor_"):]
        if suffix.isdigit():
            return _("Temperature Sensor {n}").format(n=suffix)
    if key.startswith("attr_"):
        try:
            attr_id = int(key[len("attr_"):], 16)
        except ValueError:
            return key
        name = _ATA_ATTR_NAMES.get(attr_id)
        if name:
            return name
        return _("Attribute 0x{id:02X}").format(id=attr_id)
    return key


def _smart_status_text(status: str) -> str:
    texts = {
        "ok": _("OK"),
        "warning": _("WARNING"),
        "critical": _("CRITICAL"),
        "unavailable": _("NOT AVAILABLE"),
    }
    return texts.get(status, status.upper())


_SMART_STATUS_COLORS = {
    "ok": "32",
    "warning": "33",
    "critical": "31",
}


def _render_smart(report, use_color: bool) -> list[str]:
    """Rendert den SMART-Block eines Datenträgers."""
    status_text = _smart_status_text(report.status)
    header = f"  SMART ({report.protocol}): {status_text}"
    color = _SMART_STATUS_COLORS.get(report.status)
    lines = [_paint(header, color) if use_color and color else header]

    for entry in report.entries:
        line = f"    {_smart_label(entry.key)}: {entry.value}"
        if entry.note:
            line += f" ({entry.note})"
        lines.append(line)
    if report.message:
        lines.append(f"    {report.message}")
    return lines


def _render_table(parts: list[Partition], use_color: bool) -> list[str]:
    """Rendert die Partitions-Tabelle eines Datenträgers."""
    rows: list[list[str]] = []
    percents: list[int | None] = []
    for part in parts:
        cells, percent = _row_cells(part)
        rows.append(cells)
        percents.append(percent)

    headers = _headers()
    widths = [_display_width(header) for header in headers]
    for cells in rows:
        for index, cell in enumerate(cells):
            widths[index] = max(widths[index], _display_width(cell))

    lines: list[str] = []
    header = "  " + "  ".join(
        _pad(header, width) for header, width in zip(headers, widths)
    ).rstrip()
    lines.append(_paint(header, "1") if use_color else header)

    for cells, percent in zip(rows, percents):
        rendered: list[str] = []
        for index, cell in enumerate(cells):
            if (use_color and index == _COL_USAGE
                    and percent is not None):
                colored = _paint(cell, _usage_color(percent))
                rendered.append(colored + " " * (
                    widths[index] - _display_width(cell)))
            else:
                rendered.append(_pad(cell, widths[index]))
        lines.append(("  " + "  ".join(rendered)).rstrip())
    return lines


def _render_disk(disk: Disk, use_color: bool) -> str:
    """Rendert einen Datenträgerblock inklusive Partitionstabelle."""
    lines: list[str] = []
    model = disk.model or _("Unknown drive")
    lines.append(_paint(model, "1") if use_color else model)
    lines.append(_("Device: {path}").format(path=disk.path))
    lines.append(_("Disk size: {size}").format(
        size=format_bytes(disk.size)))
    lines.append("")
    if disk.partitions:
        lines.extend(_render_table(disk.partitions, use_color))
    else:
        lines.append("  " + _("No partitions found"))
    if disk.smart is not None:
        lines.append("")
        lines.extend(_render_smart(disk.smart, use_color))
    return "\n".join(lines)


def render_text(disks: list[Disk], use_color: bool = True) -> str:
    """Erzeugt die komplette Terminalausgabe."""
    title = _("DISKINFO - Disk overview")
    eq = _paint(SEP_LINE_EQ, "2") if use_color else SEP_LINE_EQ
    dash = _paint(SEP_LINE_DASH, "2") if use_color else SEP_LINE_DASH
    head = _paint(title, "1") if use_color else title

    if disks:
        body = f"\n\n{dash}\n\n".join(
            _render_disk(disk, use_color) for disk in disks
        )
    else:
        body = _("No disks found.")
    return f"{head}\n{eq}\n\n{body}\n\n{eq}\n"


def render_json(disks: list[Disk]) -> str:
    """Erzeugt die vollständigen Daten als JSON."""
    return json.dumps(
        {"disks": [asdict(disk) for disk in disks]},
        ensure_ascii=False,
        indent=2,
    )
