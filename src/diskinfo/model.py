"""Dataclasses für das Datenmodell von diskinfo."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .smart.model import SmartReport


@dataclass
class FsUsage:
    """Dateisystem-Belegung eines Mountpoints, wie von df(1) geliefert.

    Alle Größen in Bytes. ``percent`` ist der von df ausgegebene
    Belegungswert in Prozent (``Use%``).
    """

    size: int | None = None
    used: int | None = None
    avail: int | None = None
    percent: int | None = None


@dataclass
class Partition:
    """Eine Partition (``type == "part"`` in lsblk)."""

    name: str                       # Gerätebasename, z. B. "nvme0n1p1"
    path: str                       # Vollständiger Pfad, z. B. "/dev/nvme0n1p1"
    size: int | None = None         # Partitionsgröße in Bytes (aus lsblk)
    fstype: str | None = None
    label: str | None = None
    mountpoints: list[str] = field(default_factory=list)
    # Dateisystem-Belegung je Mountpoint (gleicher Mountpoint -> gleicher fs)
    usage: dict[str, FsUsage] = field(default_factory=dict)

    @property
    def mounted(self) -> bool:
        return bool(self.mountpoints)

    def usage_for_display(self) -> FsUsage | None:
        """Liefert die ersten erfolgreich ermittelten df-Werte.

        Mountpoints direkt auf der Partition liegen auf demselben
        Dateisystem. Bei durchgereichten Mountpoints (z. B. mehrere
        LVM-Volumes auf einer Partition) gilt der erste Mountpoint.
        """
        for mp in self.mountpoints:
            usage = self.usage.get(mp)
            if usage is not None:
                return usage
        return None


@dataclass
class Disk:
    """Ein physisches Dataträgergerät (``type == "disk"`` in lsblk)."""

    name: str                       # Gerätebasename, z. B. "nvme0n1"
    path: str                       # Vollständiger Pfad, z. B. "/dev/nvme0n1"
    model: str | None = None
    size: int | None = None         # Gesamtgröße in Bytes
    serial: str | None = None       # Seriennummer (lsblk SERIAL)
    tran: str | None = None         # Transport: sata/nvme/usb/… (lsblk TRAN)
    wwn: str | None = None          # World Wide Name (lsblk WWN)
    rota: bool | None = None        # True = rotierend (HDD), False = SSD
    partitions: list[Partition] = field(default_factory=list)
    smart: SmartReport | None = None  # SMART-Status (smart.collect)
