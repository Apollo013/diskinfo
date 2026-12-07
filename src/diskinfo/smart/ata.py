"""ATA SMART- und Identify-Abfrage über HDIO_DRIVE_CMD- und
HDIO_DRIVE_TASK-ioctls.

Kommuniziert direkt mit dem Blockdevice (``/dev/sdX`` o. ä.). Die
ioctls werden vom ATA-Libata-Layer entgegengenommen
(``ata_cmd_ioctl``/``ata_task_ioctl`` in ``drivers/ata/libata-scsi.c``)
und in ATA-Pass-Through-Befehle übersetzt. Es werden ausschließlich
die lesenden Befehle aus der Positivliste in ``commands.py``
gesendet: SMART READ DATA (0xB0/0xD0), SMART READ THRESHOLDS
(0xB0/0xD1), SMART RETURN STATUS (0xB0/0xDA) und IDENTIFY DEVICE
(0xEC).

- ``HDIO_DRIVE_CMD`` liefert die 512-Byte-Datenblöcke (READ DATA,
  READ THRESHOLDS, IDENTIFY DEVICE).
- ``HDIO_DRIVE_TASK`` liefert die Taskfile-Register (RETURN STATUS).
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import os
from dataclasses import dataclass

from ..format import format_bytes
from ..i18n import _
from . import commands, explain
from .model import (ATA_ATTR_NAMES, ERR_ERROR, ERR_IO, ERR_PERMISSION,
                    ERR_UNSUPPORTED, SMART_CRITICAL, SMART_OK,
                    SMART_WARNING, SmartEntry, SmartError, SmartReport,
                    SmartTableRow, overall_health_entry)

# ---------------------------------------------------------------------------
# Kernel-UAPI: HDIO_DRIVE_CMD / HDIO_DRIVE_TASK
# ---------------------------------------------------------------------------

_HDIO_DRIVE_CMD = 0x031F   # Daten tragende ATA-Befehle
_HDIO_DRIVE_TASK = 0x031E  # reine Taskfile-Registerbefehle

# ATA-Statusregister: Bit 0 = ERR, Bit 7 = BSY
_ATA_STATUS_ERR = 0x01
_ATA_STATUS_BSY = 0x80

# SMART-Kommandosignatur (ATA-8): LBA Mid = 4Fh, LBA High = C2h;
# LBA Low und Sector Count sind „not applicable" (Spezifikation).
_SMART_LBA_MID = 0x4F
_SMART_LBA_HIGH = 0xC2

# SMART RETURN STATUS: Registerwerte im LBA Mid/High der Antwort
_STATUS_OK_MID = 0x4F
_STATUS_OK_HIGH = 0xC2
_STATUS_FAIL_MID = 0xF4
_STATUS_FAIL_HIGH = 0x2C

_SMART_DATA_SIZE = 512
_SMART_ATTR_COUNT = 30
_SMART_ATTR_SIZE = 12
_SMART_ATTRS_OFFSET = 2


# Indizes im HDIO_DRIVE_CMD-Puffer (4 Header-Byte + Daten)
_CMD_COMMAND = 0   # ATA-Kommando (0xB0)
_CMD_LBA_LOW = 1   # LBA Low (für SMART „n/a", smartmontools: 0/1)
_CMD_FEATURE = 2   # ATA-Feature (0xD0/0xD1)
_CMD_NSECTOR = 3   # Sector Count -> Anzahl 512-Byte-Blöcke
_CMD_DATA = 4      # Datencoffset

# Indizes im HDIO_DRIVE_TASK-Puffer (7 Taskfile-Register)
_TASK_COMMAND = 0   # ATA-Kommando
_TASK_FEATURE = 1   # ATA-Feature
_TASK_NSECTOR = 2   # Sector Count
_TASK_LBA_LOW = 3   # LBA Low
_TASK_LBA_MID = 4   # LBA Mid (CYL LO)
_TASK_LBA_HIGH = 5  # LBA High (CYL HI)
_TASK_DEVICE = 6    # Device Head

# LBA-Low-Werte je SMART-Unterkommando (smartmontools-Kompatibilität:
# READ DATA -> 0, READ THRESHOLDS -> 1; beide sind „n/a" lt. Spec)
_LBA_LOW_BY_FEATURE = {0xD0: 0, 0xD1: 1}


@dataclass
class SmartAttr:
    """Ein SMART-Attribut aus dem 512-Byte-Datenblock."""

    attr_id: int
    flags: int
    current: int
    worst: int
    raw: int
    status: int


def _errno_kind(exc: OSError) -> str:
    if exc.errno in (errno.EPERM, errno.EACCES):
        return ERR_PERMISSION
    if exc.errno in (errno.ENOTTY, errno.EINVAL, errno.ENODEV,
                     errno.ENOMSG, errno.EOPNOTSUPP):
        return ERR_UNSUPPORTED
    if exc.errno == errno.EIO:
        return ERR_IO
    return ERR_ERROR


def _open_device(path: str) -> int:
    # O_NONBLOCK wie smartmontools: verhindert u. a., dass optische
    # Laufwerke (--all) beim Öffnen die Lade schließen/auf Medien warten.
    try:
        return os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as exc:
        raise SmartError(_errno_kind(exc),
                         _("cannot open {path}: {err}").format(
                             path=path, err=exc.strerror)) from exc


def _drive_cmd(fd: int, feature: int) -> bytes:
    """HDIO_DRIVE_CMD für SMART READ DATA (0xD0) bzw. READ THRESHOLDS
    (0xD1); liefert den 512-Byte-Datenblock."""
    commands.require_ata_command(commands.ATA_CMD_SMART, feature)
    buf = (ctypes.c_uint8 * (4 + _SMART_DATA_SIZE))()
    buf[_CMD_COMMAND] = commands.ATA_CMD_SMART
    buf[_CMD_LBA_LOW] = _LBA_LOW_BY_FEATURE.get(feature, 0)
    buf[_CMD_FEATURE] = feature
    buf[_CMD_NSECTOR] = 1
    try:
        fcntl.ioctl(fd, _HDIO_DRIVE_CMD, buf)
    except OSError as exc:
        raise SmartError(_errno_kind(exc),
                         _("ATA SMART command 0x{feat:02x} failed: "
                           "{err}").format(feat=feature,
                                           err=exc.strerror)) from exc
    if buf[_CMD_COMMAND] & _ATA_STATUS_ERR:
        raise SmartError(ERR_IO,
                         _("ATA SMART command 0x{feat:02x} reported "
                           "an error status").format(feat=feature))
    return bytes(buf[_CMD_DATA:_CMD_DATA + _SMART_DATA_SIZE])


def _drive_task_status(fd: int) -> tuple[int, int, int]:
    """HDIO_DRIVE_TASK für SMART RETURN STATUS (0xB0/0xDA).

    Rückgabe: ``(status_reg, lba_mid, lba_high)`` der Antwortregister.
    """
    feature = commands.ATA_SMART_RETURN_STATUS[1]
    commands.require_ata_command(commands.ATA_CMD_SMART, feature)
    buf = (ctypes.c_uint8 * 7)()
    buf[_TASK_COMMAND] = commands.ATA_CMD_SMART
    buf[_TASK_FEATURE] = feature
    buf[_TASK_NSECTOR] = 0
    buf[_TASK_LBA_LOW] = 0
    buf[_TASK_LBA_MID] = _SMART_LBA_MID
    buf[_TASK_LBA_HIGH] = _SMART_LBA_HIGH
    buf[_TASK_DEVICE] = 0xA0
    try:
        fcntl.ioctl(fd, _HDIO_DRIVE_TASK, buf)
    except OSError as exc:
        raise SmartError(_errno_kind(exc),
                         _("ATA SMART command 0x{feat:02x} failed: "
                           "{err}").format(feat=feature,
                                           err=exc.strerror)) from exc
    return buf[_TASK_COMMAND], buf[_TASK_LBA_MID], buf[_TASK_LBA_HIGH]


def smart_read_data(fd: int) -> bytes:
    """SMART READ DATA (0xB0/0xD0) -> 512 Byte Attributwerte."""
    return _drive_cmd(fd, commands.ATA_SMART_READ_DATA[1])


def smart_read_thresholds(fd: int) -> bytes:
    """SMART READ THRESHOLDS (0xB0/0xD1) -> 512 Byte Schwellenwerte."""
    return _drive_cmd(fd, commands.ATA_SMART_READ_THRESHOLDS[1])


def smart_return_status(fd: int) -> str:
    """SMART RETURN STATUS (0xB0/0xDA).

    Rückgabe: ``"ok"``, ``"failing"`` oder ``"unknown"``.
    """
    status_reg, mid, high = _drive_task_status(fd)
    # BSY ist bei einem abgeschlossenen Kommando nie gesetzt. Hat der
    # Kernel die Register nicht zurückgeschrieben, steht im Puffer noch
    # die Eingabe (0xB0 = BSY-Bit gesetzt, LBA Mid/High = 4F/C2) – das
    # darf nicht als „OK" gewertet werden.
    if status_reg & (_ATA_STATUS_ERR | _ATA_STATUS_BSY):
        return "unknown"
    if mid == _STATUS_FAIL_MID and high == _STATUS_FAIL_HIGH:
        return "failing"
    if mid == _STATUS_OK_MID and high == _STATUS_OK_HIGH:
        return "ok"
    return "unknown"


def identify_device(fd: int) -> bytes:
    """ATA IDENTIFY DEVICE (0xEC) -> 512 Byte Identify-Datenblock.

    Im ``HDIO_DRIVE_CMD``-Puffer landen für Nicht-SMART-Kommandos
    ``buf[1]`` im ATA-SECTOR-COUNT-Register und ``buf[3]`` legt die
    Länge der Datenphase in 512-Byte-Blöcken fest (siehe
    ``ata_cmd_ioctl`` in ``drivers/ata/libata-scsi.c``); die
    LBA-Register bleiben 0.
    """
    commands.require_ata_command(commands.ATA_CMD_IDENTIFY, 0)
    buf = (ctypes.c_uint8 * (4 + _SMART_DATA_SIZE))()
    buf[_CMD_COMMAND] = commands.ATA_CMD_IDENTIFY
    buf[_CMD_LBA_LOW] = 1      # ATA Sector Count (Kernel: CDB[6])
    buf[_CMD_FEATURE] = 0      # ATA Feature
    buf[_CMD_NSECTOR] = 1      # Datenlänge: 1 Block à 512 Byte
    try:
        fcntl.ioctl(fd, _HDIO_DRIVE_CMD, buf)
    except OSError as exc:
        raise SmartError(_errno_kind(exc),
                         _("ATA IDENTIFY DEVICE failed: {err}").format(
                             err=exc.strerror)) from exc
    if buf[_CMD_COMMAND] & _ATA_STATUS_ERR:
        raise SmartError(ERR_IO,
                         _("ATA IDENTIFY DEVICE reported an error status"))
    return bytes(buf[_CMD_DATA:_CMD_DATA + _SMART_DATA_SIZE])


# ---------------------------------------------------------------------------
# Parsing der 512-Byte-Blöcke
# ---------------------------------------------------------------------------

def parse_smart_attributes(buf: bytes) -> dict[int, SmartAttr]:
    """Parsed SMART READ DATA: 30 Attribute à 12 Byte ab Offset 2.

    Layout je Attribut (SFF-8035, wie ``SMART_ATTRIBUTE`` bei
    CrystalDiskInfo): ID (1), Flags (2), Current (1), Worst (1),
    Raw (6, little-endian), Reserved (1).
    """
    attrs: dict[int, SmartAttr] = {}
    for i in range(_SMART_ATTR_COUNT):
        off = _SMART_ATTRS_OFFSET + i * _SMART_ATTR_SIZE
        if off + _SMART_ATTR_SIZE > len(buf):
            break
        attr_id = buf[off]
        if attr_id in (0x00, 0xFF):
            continue
        attrs[attr_id] = SmartAttr(
            attr_id=attr_id,
            flags=int.from_bytes(buf[off + 1:off + 3], "little"),
            current=buf[off + 3],
            worst=buf[off + 4],
            raw=int.from_bytes(buf[off + 5:off + 11], "little"),
            status=buf[off + 11],
        )
    return attrs


def parse_smart_thresholds(buf: bytes) -> dict[int, int]:
    """Parsed SMART READ THRESHOLDS: Attribut-ID -> Schwellenwert.

    Layout je Eintrag: ID (1), Threshold (1), Reserved (10).
    """
    thresholds: dict[int, int] = {}
    for i in range(_SMART_ATTR_COUNT):
        off = _SMART_ATTRS_OFFSET + i * _SMART_ATTR_SIZE
        if off + _SMART_ATTR_SIZE > len(buf):
            break
        attr_id = buf[off]
        if attr_id in (0x00, 0xFF):
            continue
        thresholds[attr_id] = buf[off + 1]
    return thresholds


# ---------------------------------------------------------------------------
# ATA IDENTIFY DEVICE (0xEC)
# ---------------------------------------------------------------------------

@dataclass
class AtaIdentify:
    """Relevante Felder aus dem 512-Byte-Identify-Device-Datenblock."""

    serial_number: str | None = None
    firmware_revision: str | None = None
    ata_version: str | None = None
    version_major: int = 0       # höchstes gesetztes Bit in Word 80
    sata_speed: str | None = None
    logical_sector_bytes: int | None = None
    rotation_rate: int | None = None   # 1 = SSD, sonst RPM
    form_factor: str | None = None
    smart_supported: bool = False
    lba48_supported: bool = False
    ncq_supported: bool = False
    trim_supported: bool = False
    nv_cache_supported: bool = False
    device_sleep_supported: bool = False
    streaming_supported: bool = False
    gpl_supported: bool = False
    aam_supported: bool = False
    aam_enabled: bool = False
    apm_supported: bool = False
    apm_enabled: bool = False


def _id_word(buf: bytes, word: int) -> int:
    """Liest ein 16-Bit-Wort (little-endian) aus dem Identify-Block."""
    off = word * 2
    if off + 2 > len(buf):
        return 0
    return int.from_bytes(buf[off:off + 2], "little")


def _id_string(buf: bytes, word: int, words: int) -> str | None:
    """Dekodiert ein ATA-Stringfeld (ASCII, Bytepaare getauscht)."""
    raw = bytearray()
    for i in range(words):
        value = _id_word(buf, word + i)
        raw.append((value >> 8) & 0xFF)   # High-Byte = erstes Zeichen
        raw.append(value & 0xFF)
    text = raw.decode("ascii", errors="replace").strip(" \x00")
    return text or None


def _ata_major_version(word80: int) -> tuple[int, str | None]:
    """Bestimmt die ATA-Hauptversion aus der Bitmaske in Word 80.

    Das höchste gesetzte Bit ergibt die Versionsstufe (Schema wie
    bei CrystalDiskInfo/smartmontools).
    """
    if word80 in (0x0000, 0xFFFF):
        return 0, None
    major = 0
    for bit in range(14, 0, -1):
        if (word80 >> bit) & 1:
            major = bit
            break
    if major >= 9:
        return major, f"ACS-{major - 7}"
    if major == 8:
        return major, "ATA8-ACS"
    if major >= 4:
        return major, f"ATA/ATAPI-{major}"
    if major:
        return major, f"ATA-{major}"
    return 0, None


_SATA_SPEEDS = {1: "1.5 Gb/s", 2: "3.0 Gb/s", 3: "6.0 Gb/s"}

_FORM_FACTORS = {
    1: "5.25 inch", 2: "3.5 inch", 3: "2.5 inch", 4: "1.8 inch",
    5: "< 1.8 inch",
}


def parse_identify_device(buf: bytes) -> AtaIdentify:
    """Parst den 512-Byte-IDENTIFY-DEVICE-Datenblock.

    Die Bit-Interpretationen folgen der ATA/ATAPI-Spezifikation und
    dem Vorgehen von CrystalDiskInfo (u. a. Versions-Gating der
    Feature-Flags).
    """
    info = AtaIdentify()
    if len(buf) < 512:
        return info

    info.serial_number = _id_string(buf, 10, 10)
    info.firmware_revision = _id_string(buf, 23, 4)
    # Das Modell liefert lsblk bereits; es wird hier nicht dupliziert.

    w76 = _id_word(buf, 76)    # Serial ATA Capabilities
    w77 = _id_word(buf, 77)    # Serial ATA Additional Capabilities
    w78 = _id_word(buf, 78)    # Serial ATA Features Supported
    w82 = _id_word(buf, 82)    # Command Set Supported 1
    w83 = _id_word(buf, 83)    # Command Set Supported 2
    w84 = _id_word(buf, 84)    # Command Set Supported 3
    w86 = _id_word(buf, 86)    # Command Set Enabled 2
    w168 = _id_word(buf, 168)  # Device Nominal Form Factor
    w169 = _id_word(buf, 169)  # Data Set Management
    w214 = _id_word(buf, 214)  # NV Cache Capabilities
    w217 = _id_word(buf, 217)  # Nominal Media Rotation Rate

    info.version_major, info.ata_version = _ata_major_version(
        _id_word(buf, 80))
    major = info.version_major

    # Aktuell ausgehandelte SATA-Signalgesschwindigkeit
    # (Word 77, Bits 3:1; Code -> Gb/s)
    info.sata_speed = _SATA_SPEEDS.get((w77 >> 1) & 0x07)

    # Logische Sektorgröße: Words 117-118 = Words pro logischem
    # Sektor (Wert * 2 = Byte)
    words_per_sector = _id_word(buf, 117) | (_id_word(buf, 118) << 16)
    if words_per_sector:
        info.logical_sector_bytes = words_per_sector * 2

    # Umdrehungsrate (Word 217): 0x0001 = SSD, 0x0401-0xFFFE = RPM
    if major >= 7:
        if w217 == 0x0001:
            info.rotation_rate = 1
        elif 0x0401 <= w217 < 0xFFFF:
            info.rotation_rate = w217
        ff = w168 & 0x0F
        info.form_factor = _FORM_FACTORS.get(ff)

    # Feature-Flags mit Versions-Gating (wie CrystalDiskInfo)
    if major >= 3 and (w82 & 0x0001):
        info.smart_supported = True
    if major >= 3 and (w83 & 0x0008):
        info.apm_supported = True
        info.apm_enabled = bool(w86 & 0x0008)
    if major >= 5 and (w83 & 0x0200):
        info.aam_supported = True
        info.aam_enabled = bool(w86 & 0x0200)
    if major >= 5 and (w83 & 0x0400):
        info.lba48_supported = True
    if major >= 6 and (w76 & 0x0100):
        info.ncq_supported = True
    if major >= 7 and (w214 & 0x0001):
        info.nv_cache_supported = True
    if major >= 7 and (w169 & 0x0001):
        info.trim_supported = True
    if major >= 7 and (w78 & 0x0100):
        info.device_sleep_supported = True
    if major >= 7 and (w84 & 0x0010):
        info.streaming_supported = True
    if major >= 7 and (w84 & 0x0020):
        info.gpl_supported = True

    return info


# ---------------------------------------------------------------------------
# interpretation bekannter Attribute
# ---------------------------------------------------------------------------

# Attribut-ID -> Eintrags-Schlüssel für die Standardfelder
_KNOWN_ATTRIBUTES = {
    0x05: "reallocated_sectors",
    0x09: "power_on_hours",
    0x0C: "power_cycle_count",
    0xC2: "temperature",
    0xC5: "current_pending_sectors",
    0xC6: "offline_uncorrectable",
    0xF1: "total_host_writes",
}

# Kritische Attribute für die Zustandsbewertung
_ATTR_REALLOCATED = 0x05
_ATTR_POWER_ON_HOURS = 0x09
_ATTR_POWER_CYCLES = 0x0C
_ATTR_TEMPERATURE = 0xC2
_ATTR_PENDING_SECTORS = 0xC5
_ATTR_OFFLINE_UNCORRECTABLE = 0xC6
_ATTR_TOTAL_HOST_WRITES = 0xF1
_ATTR_HOST_READS = 0xF2

# Weitere Standard-Attribute mit bekannter Zähler-Bedeutung
_EXTRA_ATTRIBUTES = [
    (0x04, "start_stop_count"),
    (0x0A, "spin_retry_count"),
    (0x0B, "calibration_retry_count"),
    (0xBC, "command_timeout"),
    (0xC0, "power_off_retract_count"),
    (0xC1, "load_unload_cycle_count"),
    (0xC4, "reallocation_event_count"),
    (0xC7, "interface_crc_errors"),
    (0xF6, "total_uncorrected_errors"),
]

# Weitere Temperatur-Attribute (gleiche Wert-Kodierung wie 0xC2);
# 0xFA bleibt dem generischen Dump überlassen, da die Bedeutung
# herstellerabhängig ist (z. B. Head Flying Hours bei Seagate).
_EXTRA_TEMP_ATTRIBUTES = [
    (0xBE, "airflow_temperature"),
]

# Bit 0 des 16-Bit-Attribut-Flags: „prefailure"-Attribut
# (SFF-8035; smartmontools: ATTRIBUTE_FLAGS_PREFAILURE = flags & 0x01)
_ATTR_FLAG_PREFFAILURE = 0x01

# Herstellerspezifische Wear-Level-Attribute (Modell-Substring → IDs,
# Kandidaten in Prioritätsreihenfolge). Die Zuordnung orientiert
# sich an CrystalDiskInfo; die Interpretation des normierten Werts
# bleibt herstellerspezifisch (deshalb Hinweis im Eintrag).
_VENDOR_WEAR_ATTRS = {
    "samsung": (0xAF, 0xB1),
    "micron": (0xCA,),
    "crucial": (0xCA,),
    "intel": (0xE9,),
    "sandisk": (0xE6, 0xE7),
    "western digital": (0xE6, 0xE7),
    "wd": (0xE6, 0xE7),
    "kingston": (0xE7, 0xE9),
    "sk hynix": (0xE9, 0xE7),
    "skhynix": (0xE9, 0xE7),
    "kioxia": (0xAD,),
    "toshiba": (0xAD,),
    "plextor": (0xE8,),
    "mtron": (0xBB,),
    "ocz": (0xE9,),
    "phison": (0xE7,),
    "adata": (0xE7,),
    "seagate": (0xE7,),
    "corsair": (0xE7,),
}
_GENERIC_WEAR_ATTR_IDS = (0xAF,)


def _attr(attrs: dict[int, SmartAttr], attr_id: int) -> SmartAttr | None:
    return attrs.get(attr_id)


def _count_value(raw: int) -> str:
    return str(raw)


def _temperature_bytes(attr: SmartAttr,
                        model: str | None = None) -> tuple[int, int, int]:
    """(aktuell, min, max) in °C aus einem Temperatur-Rohwert.

    Layout der 6 Rohbytes (little-endian), wie CrystalDiskInfo
    (``RawValue[0]``) und smartctl (``tempminmax``) es auswerten:
    Byte 0 = aktuell; Min/Max stehen herstellerabhängig in zwei der
    Bytes 1–5 (z. B. ``00 HH 00 LL 00 TT``, ``00 00 HH LL 00 TT``,
    ``00 00 00 HH LL TT``). Wie bei smartctl werden sie nur übernommen,
    wenn genau zwei dieser Bytes belegt sind und
    ``min <= aktuell <= max`` gilt. Herstellerabweichungen:

    - Samsung-HDDs: 16-Bit-Wert in Byte 0/1, Angabe in Zehntel-Grad
    - Kelvin-Kodierung (°C + 273): 16-Bit-Wert in Byte 0/1, übrige
      Bytes leer

    Werte >= 100 °C gelten als ungültig; nicht gelieferte Min/Max
    sind 0.
    """
    data = attr.raw.to_bytes(6, "little")
    if model and model.upper().startswith("SAMSUNG SV") and data[0]:
        word = data[0] | (data[1] << 8)
        temp = word // 10
        return (temp, 0, 0) if 0 < temp < 100 else (0, 0, 0)
    if data[2] == data[3] == data[4] == data[5] == 0:
        word = data[0] | (data[1] << 8)
        if 273 <= word < 373:
            return word - 273, 0, 0
    current = data[0]
    if not 0 < current < 100:
        return 0, 0, 0
    candidates = [b for b in data[1:] if b]
    if len(candidates) == 2:
        low, high = sorted(candidates)
        if low <= current <= high < 128:
            return current, low, high
    return current, 0, 0


def _temperature_celsius(attr: SmartAttr,
                         model: str | None = None) -> int | None:
    """Aktuelle Temperatur in °C; None = vom Laufwerk nicht geliefert."""
    current, _minimum, _maximum = _temperature_bytes(attr, model)
    return current or None


def _temperature_min_max(attr: SmartAttr,
                         model: str | None = None) -> tuple[int, int] | None:
    """Min/Max in °C, sofern das Laufwerk sie liefert."""
    _current, minimum, maximum = _temperature_bytes(attr, model)
    if 0 < minimum and maximum > minimum:
        return minimum, maximum
    return None


def _power_on_hours(attr: SmartAttr) -> int:
    """Betriebsstunden aus den unteren 32 Bit (wie CrystalDiskInfo).

    Einige Hersteller (z. B. Seagate) legen in den oberen Bytes
    Minuten/Millisekunden ab; der volle 48-Bit-Wert wäre absurd groß.
    """
    return attr.raw & 0xFFFFFFFF


def _vendor_key(model: str | None) -> str | None:
    """Ermittelt den Hersteller-Schlüssel aus dem Modellstring."""
    if model:
        lowered = model.lower()
        for vendor in _VENDOR_WEAR_ATTRS:
            if vendor in lowered:
                return vendor
    return None


def _vendor_wear_attr_ids(model: str | None) -> tuple[int, ...]:
    """Liefert die Wear-Level-Kandidaten-IDs (Hersteller zuerst)."""
    vendor = _vendor_key(model)
    if vendor is not None:
        return _VENDOR_WEAR_ATTRS[vendor] + _GENERIC_WEAR_ATTR_IDS
    return _GENERIC_WEAR_ATTR_IDS


def _life_percent(vendor: str | None, attr_id: int,
                  attr: SmartAttr) -> int | None:
    """Restlebensdauer in Prozent, sofern die Kodierung bekannt ist.

    Die Berechnung folgt CrystalDiskInfo: WD/SanDisk nutzen
    Attribut 0xE6 mit ``Life = 100 - RawValue[1]``; bei den meisten
    anderen Herstellern ist der normalisierte Current-Wert (1–100)
    die Restlebensdauer.
    """
    if (vendor in ("western digital", "wd", "sandisk")
            and attr_id == 0xE6):
        # RawValue[1] = zweites Byte des 48-Bit-Rohwerts
        used = (attr.raw >> 8) & 0xFF
        return max(0, min(100, 100 - used))
    if 0 < attr.current <= 100:
        return attr.current
    return None


def _wear_attr_and_life(attrs: dict[int, SmartAttr],
                        model: str | None
                        ) -> tuple[int | None, SmartAttr | None,
                                   int | None]:
    """Findet das Wear-Attribut; liefert (ID, Attribut, Lebensdauer-%)."""
    vendor = _vendor_key(model)
    for wear_id in _vendor_wear_attr_ids(model):
        attr = _attr(attrs, wear_id)
        if attr is not None:
            return wear_id, attr, _life_percent(vendor, wear_id, attr)
    return None, None, None


def _below_threshold(attr: SmartAttr, threshold: int) -> bool:
    """Schwelle erreicht/unterschritten (ATA-Spezifikation, smartctl).

    Laut Spezifikation gilt ein Attribut als überschritten, wenn der
    normalisierte Wert kleiner oder gleich der Schwelle ist; die
    Schwelle 0 bedeutet „immer bestanden".
    """
    return threshold > 0 and attr.current <= threshold


def _is_ssd(identify: "AtaIdentify | None") -> bool:
    """SSD-Erkennung über die Identify-Drehzahl (1 = SSD).

    Ohne Identify-Daten wird konservativ „kein SSD" angenommen,
    damit die sektorbasierten Warnungen nicht unterdrückt werden.
    """
    return (identify is not None
            and identify.rotation_rate == 1)


def _entry(key: str, value: str, numeric=None,
           note: str | None = None) -> SmartEntry:
    return SmartEntry(key=key, value=value, numeric=numeric, note=note)


def _temp_text(attr: SmartAttr, model: str | None = None) -> str | None:
    """„30 °C" bzw. „30 °C (Min/Max 18/40 °C)"; None = unbekannt."""
    temp = _temperature_celsius(attr, model)
    if temp is None:
        return None
    minmax = _temperature_min_max(attr, model)
    if minmax is None:
        return f"{temp} °C"
    return _("{temp} °C (min/max {low}/{high} °C)").format(
        temp=temp, low=minmax[0], high=minmax[1])


def _temp_entry(key: str, attr: SmartAttr | None,
                model: str | None = None) -> SmartEntry:
    """Temperatur-Eintrag; ``numeric`` ist nie der gepackte Rohwert."""
    if attr is None:
        return _entry(key, "-")
    temp = _temperature_celsius(attr, model)
    return _entry(key, _temp_text(attr, model) or "-", numeric=temp)


def _feature_entry(entries: list[SmartEntry], key: str,
                   supported: bool, enabled: bool | None = None) -> None:
    """Feature-Flag-Eintrag: supported/not supported bzw.
    enabled/disabled/not supported (Dreiwert für AAM/APM)."""
    if enabled is None:
        value = _("supported") if supported else _("not supported")
    elif not supported:
        value = _("not supported")
    else:
        value = _("enabled") if enabled else _("disabled")
    entries.append(_entry(key, value))


def _identify_entries(identify: "AtaIdentify") -> list[SmartEntry]:
    """Erzeugt die Eintragsliste aus den ATA-Identify-Daten."""
    entries: list[SmartEntry] = []
    if identify.serial_number:
        entries.append(_entry("serial_number",
                              identify.serial_number))
    if identify.firmware_revision:
        entries.append(_entry("firmware_revision",
                              identify.firmware_revision))
    if identify.ata_version:
        entries.append(_entry("ata_version", identify.ata_version))
    if identify.sata_speed:
        entries.append(_entry("sata_speed", identify.sata_speed))
    if identify.logical_sector_bytes:
        entries.append(_entry(
            "logical_sector_size",
            format_bytes(identify.logical_sector_bytes),
            numeric=identify.logical_sector_bytes))
    if identify.rotation_rate == 1:
        entries.append(_entry("rotation_rate", "SSD", numeric=1))
    elif identify.rotation_rate:
        entries.append(_entry("rotation_rate",
                              f"{identify.rotation_rate} rpm",
                              numeric=identify.rotation_rate))
    else:
        entries.append(_entry("rotation_rate", "-"))
    entries.append(_entry("form_factor", identify.form_factor or "-"))

    _feature_entry(entries, "lba48", identify.lba48_supported)
    _feature_entry(entries, "ncq", identify.ncq_supported)
    _feature_entry(entries, "trim", identify.trim_supported)
    _feature_entry(entries, "nv_cache", identify.nv_cache_supported)
    _feature_entry(entries, "device_sleep",
                   identify.device_sleep_supported)
    _feature_entry(entries, "ata_streaming",
                   identify.streaming_supported)
    _feature_entry(entries, "gpl", identify.gpl_supported)
    _feature_entry(entries, "aam",
                   identify.aam_supported, identify.aam_enabled)
    _feature_entry(entries, "apm",
                   identify.apm_supported, identify.apm_enabled)
    return entries


def _build_entries(attrs: dict[int, SmartAttr],
                   thresholds: dict[int, int],
                   model: str | None,
                   identify: "AtaIdentify | None" = None
                   ) -> tuple[list[SmartEntry], str]:
    """Erzeugt die Eintragsliste und den Gesamtstatus."""
    entries: list[SmartEntry] = []
    status = SMART_OK
    shown_attr_ids: set[int] = set()

    def attr_entry(key: str, attr_id: int, fmt) -> SmartEntry:
        shown_attr_ids.add(attr_id)
        attr = _attr(attrs, attr_id)
        if attr is None:
            return _entry(key, "-")
        return _entry(key, fmt(attr), numeric=attr.raw)

    entries.append(attr_entry(
        "reallocated_sectors", _ATTR_REALLOCATED,
        lambda a: _count_value(a.raw)))
    entries.append(attr_entry(
        "current_pending_sectors", _ATTR_PENDING_SECTORS,
        lambda a: _count_value(a.raw)))
    entries.append(attr_entry(
        "offline_uncorrectable", _ATTR_OFFLINE_UNCORRECTABLE,
        lambda a: _count_value(a.raw)))
    entries.append(attr_entry(
        "power_on_hours", _ATTR_POWER_ON_HOURS,
        lambda a: f"{_power_on_hours(a)} h"))
    entries.append(attr_entry(
        "power_cycle_count", _ATTR_POWER_CYCLES,
        lambda a: _count_value(a.raw)))

    # Temperatur aus 0xC2; fehlt sie, dient 0xBE (Airflow) als Ersatz
    temp_attr = _attr(attrs, _ATTR_TEMPERATURE)
    if temp_attr is None or _temperature_celsius(temp_attr, model) is None:
        airflow = _attr(attrs, 0xBE)
        if airflow is not None and _temperature_celsius(airflow) is not None:
            temp_attr = airflow
    entries.append(_temp_entry("temperature", temp_attr, model))
    shown_attr_ids.add(_ATTR_TEMPERATURE)

    # SSD-Verschleiß: herstellerspezifisches Attribut
    wear_id, wear_attr, life_pct = _wear_attr_and_life(attrs, model)
    if wear_attr is None:
        entries.append(_entry("ssd_wear_level", "-"))
        entries.append(_entry("life_remaining", "-"))
    else:
        shown_attr_ids.add(wear_id)
        entries.append(_entry(
            "ssd_wear_level",
            f"0x{wear_id:02X}: {wear_attr.current} "
            f"(raw {wear_attr.raw})",
            numeric=wear_attr.raw,
            note=_("vendor-specific attribute")))
        entries.append(_entry(
            "life_remaining",
            f"{life_pct} %" if life_pct is not None else "-",
            numeric=life_pct))

    writes_attr = _attr(attrs, _ATTR_TOTAL_HOST_WRITES)
    shown_attr_ids.add(_ATTR_TOTAL_HOST_WRITES)
    if writes_attr is None:
        entries.append(_entry("total_host_writes", "-"))
    else:
        entries.append(_entry(
            "total_host_writes",
            format_bytes(writes_attr.raw * 512),
            numeric=writes_attr.raw * 512,
            note=_("interpreted as LBA count")))

    reads_attr = _attr(attrs, _ATTR_HOST_READS)
    shown_attr_ids.add(_ATTR_HOST_READS)
    if reads_attr is None:
        entries.append(_entry("host_reads", "-"))
    else:
        entries.append(_entry(
            "host_reads",
            format_bytes(reads_attr.raw * 512),
            numeric=reads_attr.raw * 512,
            note=_("interpreted as LBA count")))

    # Weitere Standard-Attribute (Zähler)
    for attr_id, key in _EXTRA_ATTRIBUTES:
        entries.append(attr_entry(key, attr_id,
                                  lambda a: _count_value(a.raw)))

    # Weitere Temperatur-Attribute
    for attr_id, key in _EXTRA_TEMP_ATTRIBUTES:
        shown_attr_ids.add(attr_id)
        entries.append(_temp_entry(key, _attr(attrs, attr_id)))

    if identify is not None:
        entries.extend(_identify_entries(identify))

    # Übrige Attribute ohne eigene Interpretation: roh ausgeben,
    # damit keine vom Laufwerk gemeldeten Werte verloren gehen.
    for attr_id in sorted(attrs):
        if attr_id in shown_attr_ids:
            continue
        attr = attrs[attr_id]
        threshold = thresholds.get(attr_id)
        thr_text = str(threshold) if threshold is not None else "-"
        entries.append(_entry(
            f"attr_{attr_id:02x}",
            f"{attr.current}/{attr.worst} thr={thr_text} "
            f"raw={attr.raw}",
            numeric=attr.raw))

    # --- Zustandsbewertung ---
    # Wie bei CrystalDiskInfo werden die sektorbasierten Heuristiken
    # (0x05/0xC5/0xC6 und Schwellenwertverletzungen) nur für
    # Nicht-SSD ausgewertet: auf SSDs sind diese Rohwerte oft
    # ungenutzte Platzhalter und kein Fehlerindikator.
    is_ssd = _is_ssd(identify)
    if not is_ssd:
        pending = _attr(attrs, _ATTR_PENDING_SECTORS)
        if pending is not None and pending.raw > 0:
            status = SMART_WARNING
        offline = _attr(attrs, _ATTR_OFFLINE_UNCORRECTABLE)
        if offline is not None and offline.raw > 0:
            status = SMART_CRITICAL
        realloc = _attr(attrs, _ATTR_REALLOCATED)
        if (realloc is not None and realloc.raw > 0
                and status == SMART_OK):
            status = SMART_WARNING

        # Schwellenwertverletzungen bei „prefailure"-Attributen
        for attr_id, threshold in thresholds.items():
            attr = _attr(attrs, attr_id)
            if (attr is not None
                    and attr.flags & _ATTR_FLAG_PREFFAILURE
                    and _below_threshold(attr, threshold)):
                if status == SMART_OK:
                    status = SMART_WARNING

    return entries, status


# Attribute, deren Rohwert als Temperatur in °C interpretiert wird
_TABLE_TEMP_ATTRS = {_ATTR_TEMPERATURE, 0xBE}

# reine Zähler: normalisierter Wert und Schwelle sind hier ohne
# Bedeutung, angezeigt wird der Rohwert (wie in den Einträgen)
_TABLE_COUNTER_ATTRS = {
    0x04,  # Start/Stop Count
    0x0C,  # Power Cycle Count
    0xC1,  # Load/Unload Cycle Count
    0xC7,  # Interface CRC Error Count
    0xF6,  # Total Uncorrected Errors
}


def _table_value(attr_id: int, attr: SmartAttr,
                 threshold: int | None, wear_id: int | None,
                 life_pct: int | None, model: str | None = None) -> str:
    """Interpretierter Wert für die SMART-Tabelle."""
    if attr_id == wear_id and life_pct is not None:
        return f"{life_pct} %"
    if attr_id in _TABLE_TEMP_ATTRS:
        text = _temp_text(attr, model)
        if text is not None:
            return text
    if attr_id == _ATTR_POWER_ON_HOURS:
        return f"{_power_on_hours(attr)} h"
    if attr_id in (_ATTR_TOTAL_HOST_WRITES, _ATTR_HOST_READS, 0xF3):
        return format_bytes(attr.raw * 512)
    if attr_id == wear_id or attr_id in _TABLE_COUNTER_ATTRS:
        return str(attr.raw)
    # Standard: normalisierter Wert + Schwelle (smartctl-Stil)
    text = f"{attr.current}/{attr.worst}"
    if threshold is not None:
        text += f" thr={threshold}"
    return text


def _table_status(attr_id: int, attr: SmartAttr,
                  threshold: int | None, is_ssd: bool) -> str:
    """Zeilenstatus der SMART-Tabelle (spiegelt die Gesamtbewertung)."""
    if is_ssd:
        return SMART_OK
    if attr_id == _ATTR_OFFLINE_UNCORRECTABLE and attr.raw > 0:
        return SMART_CRITICAL
    if attr_id in (_ATTR_REALLOCATED, _ATTR_PENDING_SECTORS) \
            and attr.raw > 0:
        return SMART_WARNING
    if (threshold is not None
            and attr.flags & _ATTR_FLAG_PREFFAILURE
            and _below_threshold(attr, threshold)):
        return SMART_WARNING
    return SMART_OK


def _build_table(attrs: dict[int, SmartAttr],
                 thresholds: dict[int, int],
                 model: str | None,
                 identify: "AtaIdentify | None" = None
                 ) -> list[SmartTableRow]:
    """Erzeugt die SMART-Attribut-Tabelle für die Desktop-Oberfläche.

    Enthält alle vom Laufwerk gemeldeten Attribute (wie ``smartctl
    -A``) mit ID, Spec-Name, interpretiertem Wert, Original-Rohwert,
    Zeilenstatus und Erklärungstext.
    """
    is_ssd = _is_ssd(identify)
    wear_id, _wear_attr, life_pct = _wear_attr_and_life(attrs, model)
    rows: list[SmartTableRow] = []
    for attr_id in sorted(attrs):
        attr = attrs[attr_id]
        threshold = thresholds.get(attr_id)
        name = ATA_ATTR_NAMES.get(attr_id) or _(
            "Attribute 0x{id:02X}").format(id=attr_id)
        rows.append(SmartTableRow(
            attr_id=f"0x{attr_id:02X}",
            name=name,
            value=_table_value(attr_id, attr, threshold,
                               wear_id, life_pct, model),
            raw=str(attr.raw),
            status=_table_status(attr_id, attr, threshold, is_ssd),
            numeric=attr.raw,
            explain=explain.ata_explain(attr_id)))
    return rows


# ---------------------------------------------------------------------------
# Öffentliche Schnittstelle
# ---------------------------------------------------------------------------

def probe(path: str, model: str | None = None) -> SmartReport:
    """Liest den SMART-Status eines ATA/SATA-Blockdevices."""
    try:
        fd = _open_device(path)
    except SmartError as exc:
        return SmartReport.unavailable("ATA", exc.kind, exc.message)
    try:
        # SMART RETURN STATUS ist optional: schlägt es fehl, wird die
        # Abfrage der Attribute trotzdem fortgesetzt.
        health = "unknown"
        try:
            health = smart_return_status(fd)
        except SmartError:
            pass

        try:
            data = smart_read_data(fd)
        except SmartError as exc:
            return SmartReport.unavailable("ATA", exc.kind, exc.message)

        thresholds_buf = b""
        try:
            thresholds_buf = smart_read_thresholds(fd)
        except SmartError:
            pass  # Schwellenwerte sind optional

        identify_buf = b""
        try:
            identify_buf = identify_device(fd)
        except SmartError:
            pass  # Identify-Daten sind optional

        attrs = parse_smart_attributes(data)
        thresholds = (parse_smart_thresholds(thresholds_buf)
                      if thresholds_buf else {})
        identify = (parse_identify_device(identify_buf)
                    if identify_buf else None)
        entries, status = _build_entries(attrs, thresholds, model,
                                         identify)
        table = _build_table(attrs, thresholds, model, identify)

        if health == "failing":
            status = SMART_CRITICAL
        elif health == "unknown" and status == SMART_OK:
            status = SMART_WARNING
        entries.insert(0, overall_health_entry(status, entries))

        return SmartReport(protocol="ATA", status=status, entries=entries,
                           table=table)
    finally:
        os.close(fd)
