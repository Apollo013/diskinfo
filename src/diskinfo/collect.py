"""Ermittlung von Datenträgern, Partitionen und Dateisystembelegung.

Die Gerätehierarchie stammt aus ``lsblk --json`` (util-linux), die
Belegung eingehängter Dateisysteme aus ``df -B1 --output=...``
(coreutils). Beide Werkzeuge werden ohne Shell als Argumentliste
aufgerufen.
"""

from __future__ import annotations

import json
import os
import re
import subprocess

from .i18n import _
from .model import Disk, FsUsage, Partition


class CollectError(Exception):
    """Grundsätzlicher Fehler bei der Kommunikation mit lsblk/df."""


# Obergrenze pro Werkzeugaufruf: ein hängender Mount darf die
# Datenerfassung (und damit den GUI-Worker) nicht endlos blockieren.
_TIMEOUT_S = 20


def _run(argv: list[str]) -> str:
    """Führt einen Befehl aus und gibt stdout als Text zurück.

    Wirft :class:`CollectError` bei einem nicht verschwindenden
    Exit-Code oder fehlender Ausgabe.
    """
    try:
        # errors="replace": ungültiges UTF-8 (z. B. in Mountpoints) darf
        # keinen UnicodeDecodeError auslösen
        proc = subprocess.run(argv, capture_output=True, text=True,
                              errors="replace", timeout=_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise CollectError(_("{cmd} did not respond within {sec} s").format(
            cmd=argv[0], sec=_TIMEOUT_S)) from None
    except OSError as exc:
        raise CollectError(str(exc)) from None
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise CollectError(
            _("{cmd} failed (exit {code}): {detail}").format(
                cmd=argv[0], code=proc.returncode, detail=detail)
        )
    return proc.stdout


# Spalten für lsblk. MOUNTPOINTS (Plural) existiert erst ab
# util-linux 2.37, TRAN/SUBSYSTEMS ab 2.33 – daher Fallback-Listen.
# SERIAL/WWN/ROTA sind Ur-Spalten und in allen Versionen vorhanden.
_LSBLK_VARIANTS: list[list[str]] = [
    ["NAME", "PATH", "TYPE", "SIZE", "MODEL", "LABEL", "FSTYPE",
     "MOUNTPOINTS", "PKNAME", "TRAN", "SUBSYSTEMS",
     "SERIAL", "WWN", "ROTA"],
    ["NAME", "PATH", "TYPE", "SIZE", "MODEL", "LABEL", "FSTYPE",
     "MOUNTPOINT", "PKNAME", "TRAN", "SUBSYSTEMS",
     "SERIAL", "WWN", "ROTA"],
    ["NAME", "PATH", "TYPE", "SIZE", "MODEL", "LABEL", "FSTYPE",
     "MOUNTPOINT", "PKNAME",
     "SERIAL", "WWN", "ROTA"],
]


def lsblk_blockdevices(include_all: bool = False) -> list[Disk]:
    """Ermittelt die Datenträger samt Partitionen über lsblk.

    ``include_all`` nimmt zusätzlich Loop-, ROM- und sonstige
    typischerweise ausgeblendete Gerätetypen auf.
    """
    last_error: Exception | None = None
    for columns in _LSBLK_VARIANTS:
        try:
            cmd = ["lsblk", "--bytes", "--json", "--paths",
                   "--output", ",".join(columns)]
            raw = json.loads(_run(cmd))
        except (CollectError, json.JSONDecodeError) as exc:
            last_error = exc
            continue
        blockdevices = raw.get("blockdevices") or []
        return _parse_blockdevices(blockdevices, include_all)
    raise CollectError(
        _("lsblk returned no usable device list ({error}). "
          "Please update util-linux.").format(error=last_error)
    )


def _parse_blockdevices(blockdevices: list[dict],
                        include_all: bool) -> list[Disk]:
    disks: list[Disk] = []
    for dev in blockdevices:
        if not isinstance(dev, dict):
            continue
        dtype = (dev.get("type") or "").lower()
        if dtype == "disk":
            pass
        elif include_all and dtype in {"loop", "rom"}:
            pass
        else:
            continue
        if not include_all and _is_virtual(dev):
            continue
        disk = _make_disk(dev)
        if disk.name:
            disks.append(disk)
    return disks


def _is_virtual(dev: dict) -> bool:
    """Heuristische Erkennung virtueller Pseudo-Blockgeräte.

    Physische USB-Datenträger werden bewusst nicht ausgeschlossen:
    ihre ``subsystems`` enthalten ``usb`` und sind damit nie exakt
    ``"block"``.
    """
    subsystems = (dev.get("subsystems") or "").strip()
    tran = (dev.get("tran") or "").strip().lower()
    name = os.path.basename(dev.get("path") or dev.get("name") or "")
    if subsystems == "block":
        return True
    if tran == "loop":
        return True
    if name.startswith(("loop", "zram", "ram")):
        return True
    return False


def _make_disk(dev: dict) -> Disk:
    path = _device_path(dev)
    disk = Disk(
        name=os.path.basename(path),
        path=path,
        model=_clean(dev.get("model")),
        size=_parse_size(dev.get("size")),
        serial=_clean(dev.get("serial")),
        tran=_clean(dev.get("tran")),
        wwn=_clean(dev.get("wwn")),
        rota=_parse_bool(dev.get("rota")),
    )
    _collect_partitions(dev, disk.partitions)
    return disk


def _collect_partitions(node: dict, out: list[Partition]) -> None:
    """Sammelt die physischen Partitionen eines Datenträgers.

    Darüberliegende Ebenen (md-RAID, LVM, LUKS/dm-crypt) werden nicht
    als eigene Partitionen gelistet; ihre Mountpoints erscheinen bei
    der darunterliegenden Partition (z. B. ``sda2`` -> ``/`` via LVM).
    Nur wenn ein Datenträger selbst keine Partitionstabelle hat (z. B.
    ganzes Laufwerk als RAID-Mitglied), wird in diese Ebenen
    abgestiegen, damit deren Partitionen sichtbar bleiben.
    """
    for child in node.get("children") or []:
        if not isinstance(child, dict):
            continue
        if (child.get("type") or "").lower() == "part":
            out.append(_make_partition(child))
        else:
            _collect_partitions(child, out)


def _make_partition(dev: dict) -> Partition:
    path = _device_path(dev)
    return Partition(
        name=os.path.basename(path),
        path=path,
        size=_parse_size(dev.get("size")),
        fstype=_clean(dev.get("fstype")),
        label=_clean(dev.get("label")),
        mountpoints=_subtree_mountpoints(dev),
    )


def _subtree_mountpoints(dev: dict) -> list[str]:
    """Eigene Mountpoints plus die aller darüberliegenden Geräte
    (RAID/LVM/LUKS), ohne Duplikate, in Baumreihenfolge."""
    result: list[str] = []

    def walk(node: dict) -> None:
        for mountpoint in _mountpoints(node):
            if mountpoint not in result:
                result.append(mountpoint)
        for child in node.get("children") or []:
            if isinstance(child, dict):
                walk(child)

    walk(dev)
    return result


def _device_path(dev: dict) -> str:
    """Liefert den Gerätepfad; ohne ``--paths`` bleibt ``name`` kurz."""
    path = dev.get("path") or ""
    if path:
        return path
    raw = dev.get("name") or ""
    if raw.startswith("/"):
        return raw
    return f"/dev/{raw}" if raw else ""


def _mountpoints(dev: dict) -> list[str]:
    """Normalisiert ``mountpoints`` (Liste) bzw. ``mountpoint`` (Str)."""
    raw = dev.get("mountpoints")
    if raw is None:
        raw = dev.get("mountpoint")
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw] if raw else []
    if isinstance(raw, list):
        return [m for m in raw if isinstance(m, str) and m]
    return []


def _parse_bool(value) -> bool | None:
    """lsblk liefert ROTA je nach Version als bool oder "0"/"1"."""
    if isinstance(value, bool):
        return value
    if value in ("0", "1", 0, 1):
        return value in ("1", 1)
    return None


def _clean(value) -> str | None:
    """Bereinigt Texte: Whitespace entfernen, leer -> None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


_SIZE_MULTIPLIERS = {
    "B": 1,
    "K": 1024,
    "M": 1024 ** 2,
    "G": 1024 ** 3,
    "T": 1024 ** 4,
    "P": 1024 ** 5,
    "E": 1024 ** 6,
}
_SIZE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]*)\s*$")


def _parse_size(value) -> int | None:
    """Parst lsblk-Größen; mit ``--bytes`` sind das Integer-Bytes.

    Der Suffix-Fallback (z. B. ``"1.8T"``) ist nur eine Sicherheit
    für abweichende lsblk-Versionen.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    match = _SIZE_RE.match(str(value))
    if not match:
        return None
    number = float(match.group(1))
    suffix = match.group(2).upper()[:1]
    multiplier = _SIZE_MULTIPLIERS.get(suffix, 1)
    return int(number * multiplier)


def df_usage(mountpoint: str) -> FsUsage | None:
    """Ermittelt die Dateisystembelegung eines Mountpoints via df.

    Gibt ``None`` zurück, wenn df fehlschlägt (z. B. Mountpoint nicht
    erreichbar oder inzwischen verschwunden). Die Spaltenreihenfolge
    ist durch ``--output`` festgelegt; der Mountpoint steht zuerst und
    darf daher Leerzeichen enthalten.
    """
    try:
        out = _run(["df", "-B1", "--output=target,size,used,avail,pcent",
                    "--", mountpoint])
    except CollectError:
        return None
    lines = [line for line in out.splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    tokens = lines[-1].split()
    if len(tokens) < 5:
        return None
    size_s, used_s, avail_s, pcent_s = tokens[-4:]
    try:
        size, used, avail = int(size_s), int(used_s), int(avail_s)
    except ValueError:
        return None
    percent = None
    try:
        percent = int(pcent_s.rstrip("%"))
    except ValueError:
        pass
    return FsUsage(size=size, used=used, avail=avail, percent=percent)


def add_usage(disks: list[Disk]) -> list[str]:
    """Ergänzt pro Partition die df-Werte je Mountpoint.

    Fehler einzelner df-Aufrufe werden isoliert behandelt und als
    Warnungen zurückgegeben – ein Fehler bricht die gesamte
    Verarbeitung nicht ab.
    """
    warnings: list[str] = []
    for disk in disks:
        for part in disk.partitions:
            for mountpoint in part.mountpoints:
                # Pseudo-Einträge wie „[SWAP]" sind keine Dateisysteme
                if not mountpoint.startswith("/"):
                    continue
                usage = df_usage(mountpoint)
                if usage is None:
                    warnings.append(
                        _("Could not determine filesystem usage "
                          "for '{mountpoint}'.").format(
                              mountpoint=mountpoint)
                    )
                else:
                    part.usage[mountpoint] = usage
    return warnings
