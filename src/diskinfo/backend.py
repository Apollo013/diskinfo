"""Backend-Fassade für die Desktop-Oberfläche.

Kapselt Datenermittlung (``collect``) und SMART-Auswertung
(``smart``) zu einer für die GUI Convenience-Schicht:
``scan_disks`` liefert ein ScanResult, ``device_view`` baut pro
Datenträger eine flache Ansicht mit allen Feldern, die die
Oberfläche anzeigt (Gesundheit, Lebensdauer, Temperatur, Technik-
und Betriebsdaten). Die GUI importiert ausschließlich dieses Modul
für die Datenbeschaffung – die Erfassung bleibt vom GUI-Code
getrennt und läuft in Worker-Threads.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import collect, smart
from .i18n import _
from .model import Disk
from .smart.model import (SMART_CRITICAL, SMART_OK, SMART_UNAVAILABLE,
                          SMART_WARNING, SmartEntry, SmartReport)

# Maschinenlesbare Gesundheitskategorien für die GUI
HEALTH_UNKNOWN = "unknown"
HEALTH_GOOD = "good"
HEALTH_CAUTION = "caution"
HEALTH_BAD = "bad"

_HEALTH_BY_STATUS = {
    SMART_OK: HEALTH_GOOD,
    SMART_WARNING: HEALTH_CAUTION,
    SMART_CRITICAL: HEALTH_BAD,
    SMART_UNAVAILABLE: HEALTH_UNKNOWN,
}


@dataclass
class ScanResult:
    """Ergebnis einer vollständigen Datenerhebung."""

    disks: list[Disk] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


def scan_disks(include_all: bool = False) -> ScanResult:
    """Erfasst alle Datenträger samt Partitionen, df-Werten und SMART.

    Fehler werden nicht geworfen, sondern in ``ScanResult.error``
    bzw. ``warnings`` zurückgegeben, damit die GUI sie anzeigen kann.
    """
    result = ScanResult()
    try:
        disks = collect.lsblk_blockdevices(include_all=include_all)
    except collect.CollectError as exc:
        result.error = str(exc)
        return result
    except Exception as exc:  # lsblk fehlt, JSON kaputt o. ä.
        result.error = str(exc)
        return result

    result.warnings = collect.add_usage(disks)
    smart.collect(disks)
    result.disks = disks
    return result


def _entry(report: SmartReport | None, key: str) -> SmartEntry | None:
    if report is None:
        return None
    return next((e for e in report.entries if e.key == key), None)


def _entry_text(report: SmartReport | None, key: str) -> str | None:
    entry = _entry(report, key)
    return entry.value if entry is not None else None


def _entry_numeric(report: SmartReport | None, key: str
                   ) -> int | float | None:
    entry = _entry(report, key)
    return entry.numeric if entry is not None else None


def health_category(disk: Disk) -> str:
    """Maschinenlesbarer Gesundheitszustand (good/caution/bad/unknown)."""
    if disk.smart is None:
        return HEALTH_UNKNOWN
    return _HEALTH_BY_STATUS.get(disk.smart.status, HEALTH_UNKNOWN)


def health_percent(disk: Disk) -> int | None:
    """Restlebensdauer in Prozent, sofern ein Wert vorhanden ist."""
    if disk.smart is None:
        return None
    pct = _entry_numeric(disk.smart, "life_remaining")
    if pct is not None:
        return int(pct)
    return _entry_numeric(disk.smart, "overall_health")


def temperature_celsius(disk: Disk) -> int | float | None:
    """Komposit-Temperatur in °C, sofern SMART sie liefert."""
    if disk.smart is None:
        return None
    temp = _entry_numeric(disk.smart, "temperature")
    if temp is not None:
        return temp
    # Fallback: erster verfügbarer Temperatursensor (NVMe)
    for entry in disk.smart.entries:
        if entry.key.startswith("temp_sensor_") \
                and entry.numeric is not None:
            return entry.numeric
    return None


def interface_name(disk: Disk) -> str:
    """Interface-Bezeichnung: Bevorzugt lsblk-TRAN, sonst SMART-Protokoll."""
    if disk.tran:
        return disk.tran.upper()
    if disk.smart is not None:
        return disk.smart.protocol
    return "-"


def transfer_mode(disk: Disk) -> str | None:
    """Übertragungsmodus: SATA-Speed bzw. NVMe."""
    report = disk.smart
    if report is None:
        return None
    if report.protocol == "ATA":
        return _entry_text(report, "sata_speed")
    if report.protocol == "NVMe":
        return _("NVMe")
    return None


def standard_name(disk: Disk) -> str | None:
    """Standard/Protokollversion (ATA-Version bzw. NVMe)."""
    report = disk.smart
    if report is None:
        return None
    if report.protocol == "ATA":
        return _entry_text(report, "ata_version")
    if report.protocol == "NVMe":
        return "NVM Express"
    return None


def feature_list(disk: Disk) -> list[str]:
    """Unterstützte Features: ATA-Flags bzw. NVMe-Platzhalter."""
    report = disk.smart
    if report is None or report.protocol != "ATA":
        return []
    keys = ("lba48", "ncq", "trim", "nv_cache", "device_sleep",
            "ata_streaming", "gpl", "aam", "apm")
    features = []
    for key in keys:
        text = _entry_text(report, key)
        if text and text not in (_("not supported"), "-"):
            features.append(f"{_feature_label(key)}: {text}")
    return features


def _feature_label(key: str) -> str:
    labels = {
        "lba48": "48-bit LBA",
        "ncq": "NCQ",
        "trim": "TRIM",
        "nv_cache": "NV Cache",
        "device_sleep": "Device Sleep",
        "ata_streaming": "ATA Streaming",
        "gpl": "GPL",
        "aam": "AAM",
        "apm": "APM",
    }
    return labels.get(key, key)


def rotation_text(disk: Disk) -> str | None:
    """Drehzahl bzw. SSD-Kennzeichnung."""
    if disk.smart is not None:
        text = _entry_text(disk.smart, "rotation_rate")
        if text:
            return text
    if disk.rota is False:
        return "SSD"
    if disk.rota is True:
        return _("HDD")
    return None


def operating_stats(disk: Disk) -> dict[str, str | None]:
    """Betriebsinformationen für die rechte Detailspalte."""
    report = disk.smart
    reads = writes = None
    power_cycles = power_hours = None
    if report is not None:
        if report.protocol == "ATA":
            reads = _entry_text(report, "host_reads")
            writes = _entry_text(report, "total_host_writes")
            power_cycles = _entry_text(report, "power_cycle_count")
        elif report.protocol == "NVMe":
            reads = _entry_text(report, "data_units_read")
            writes = _entry_text(report, "data_units_written")
            power_cycles = _entry_text(report, "power_cycles")
        power_hours = _entry_text(report, "power_on_hours")
    return {
        "host_reads": reads,
        "host_writes": writes,
        "rotation_rate": rotation_text(disk),
        "power_on_count": power_cycles,
        "power_on_hours": power_hours,
    }


def _sysfs_device_text(disk: Disk, attr: str) -> str | None:
    """Liest ``/sys/block/<dev>/device/<attr>`` (ohne Root lesbar).

    Der Kernel befüllt diese Felder aus den Identify-Daten des
    Laufwerks; sie dienen als Fallback, wenn SMART Identify nicht
    verfügbar ist (z. B. ohne Root oder bei NVMe-Fehlern).
    """
    name = disk.path.rsplit("/", 1)[-1]
    try:
        text = (Path("/sys/block") / name / "device" / attr
                ).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return text or None


def technical_info(disk: Disk) -> dict[str, str | None]:
    """Technische Informationen für die mittlere Detailspalte."""
    report = disk.smart
    firmware = serial_number = None
    if report is not None:
        firmware = _entry_text(report, "firmware_revision")
        serial_number = _entry_text(report, "serial_number")
    if firmware is None:
        # NVMe: firmware_rev, ATA: rev (letztere als Notlösung)
        firmware = (_sysfs_device_text(disk, "firmware_rev")
                    or _sysfs_device_text(disk, "rev"))
    mountpoints = sorted({mp for part in disk.partitions
                          for mp in part.mountpoints})
    return {
        "firmware": firmware,
        "serial_number": serial_number or disk.serial,
        "wwn": disk.wwn,
        "interface": interface_name(disk),
        "transfer_mode": transfer_mode(disk),
        "device_path": disk.path,
        "partitions": ", ".join(p.name for p in disk.partitions) or None,
        "mountpoints": ", ".join(mountpoints) or None,
        "standard": standard_name(disk),
        "features": feature_list(disk),
    }


def health_overall_text(disk: Disk) -> str:
    """Bewertungstext (z. B. „Good (100 %)") für die Statusanzeige."""
    if disk.smart is None:
        return _("Unknown")
    entry = _entry(disk.smart, "overall_health")
    if entry is not None:
        return entry.value
    words = {SMART_OK: _("Good"), SMART_WARNING: _("Caution"),
             SMART_CRITICAL: _("Bad")}
    return words.get(disk.smart.status, _("Unknown"))


@dataclass
class DeviceView:
    """Flache, GUI-fertige Ansicht eines Datenträgers."""

    disk: Disk
    health: str                     # HEALTH_*-Konstante
    health_text: str                # lokalisierter Bewertungstext
    health_pct: int | None          # Restlebensdauer in %
    temperature_c: int | float | None
    tech: dict[str, object]         # technical_info()
    ops: dict[str, str | None]      # operating_stats()
    smart_error: str | None = None  # SMART-Fehlertext (permission o. ä.)
    warnings: list[str] = field(default_factory=list)


def device_view(disk: Disk) -> DeviceView:
    """Bündelt alle GUI-relevanten Daten eines Datenträgers."""
    report = disk.smart
    error = None
    if report is not None and report.status == SMART_UNAVAILABLE \
            and report.message:
        error = report.message
    return DeviceView(
        disk=disk,
        health=health_category(disk),
        health_text=health_overall_text(disk),
        health_pct=health_percent(disk),
        temperature_c=temperature_celsius(disk),
        tech=technical_info(disk),
        ops=operating_stats(disk),
        smart_error=error,
    )
