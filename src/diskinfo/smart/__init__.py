"""Eigene SMART-Engine für diskinfo.

Lesende SMART-Abfragen ohne smartmontools und ohne externe
Python-Bibliotheken. Die Kommunikation läuft direkt über Kernel-ioctls:

- NVMe: ``NVME_IOCTL_ADMIN_CMD`` auf ``/dev/nvmeX``
- ATA/SATA: ``HDIO_DRIVE_CMD``/``HDIO_DRIVE_TASK`` auf ``/dev/sdX`` o. ä.

Es werden ausschließlich Kommandos aus der Positivliste in
``commands.py`` gesendet – keine Schreibzugriffe, keine Selbsttests,
keine Firmware- oder Konfigurationsänderungen.
"""

from __future__ import annotations

from ..i18n import _
from ..model import Disk
from . import ata, nvme
from .model import ERR_ERROR, SmartReport

# Geräte ohne sinnvolle SMART-Abfrage (Pseudogeräte)
_SKIP_PREFIXES = ("loop", "zram", "ram")


def _skip_device(name: str) -> bool:
    return any(name.startswith(prefix) for prefix in _SKIP_PREFIXES)


def probe_disk(disk: Disk) -> SmartReport | None:
    """Ermittelt den SMART-Report für einen Datenträger.

    ``None`` für Geräte ohne SMART-Schnittstelle (z. B. Loop-Devices).
    Fehler werden als ``SmartReport`` mit ``status="unavailable"``
    zurückgegeben, nicht als Exception.
    """
    if _skip_device(disk.name):
        return None
    if nvme.is_nvme_device(disk.path):
        return nvme.probe(disk.path, model=disk.model)
    return ata.probe(disk.path, model=disk.model)


def collect(disks: list[Disk]) -> None:
    """Füllt ``disk.smart`` für alle Datenträger.

    Fehler einzelner Geräte werden isoliert behandelt: ein defektes
    oder nicht unterstütztes Gerät führt nie zum Abbruch der gesamten
    SMART-Erfassung.
    """
    for disk in disks:
        try:
            disk.smart = probe_disk(disk)
        except Exception as exc:  # absichern: SMART darf nie abstürzen
            protocol = ("NVMe" if nvme.is_nvme_device(disk.path)
                        else "ATA")
            disk.smart = SmartReport.unavailable(
                protocol, ERR_ERROR,
                _("SMART query failed unexpectedly: {err}").format(
                    err=exc))
