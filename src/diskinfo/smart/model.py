"""Dataclasses und Konstanten für SMART-Abfrageergebnisse."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..i18n import _

# Statuswerte eines SMART-Reports
SMART_OK = "ok"
SMART_WARNING = "warning"
SMART_CRITICAL = "critical"
SMART_UNAVAILABLE = "unavailable"

# Fehlerarten (``error_kind``) – wichtig für die sudo-Elevation:
# nur ERR_PERMISSION löst bei ``--smart`` einen Re-Exec aus.
ERR_PERMISSION = "permission"      # EPERM/EACCES
ERR_UNSUPPORTED = "unsupported"    # Gerät unterstützt SMART nicht
ERR_IO = "io"                      # Kommando fehlgeschlagen (EIO o. ä.)
ERR_ERROR = "error"                # sonstiger unerwarteter Fehler


class SmartError(Exception):
    """SMART-Abfragefehler mit maschineller Fehlerart."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass
class SmartEntry:
    """Ein einzelner SMART-Wert.

    ``key`` ist ein stabiler maschineller Schlüssel (i18n-Lookup und
    JSON), ``value`` der formatierte Anzeigetext und ``numeric`` ein
    optionaler numerischer Rohwert. ``note`` hält eine optionale
    Zusatzbemerkung (z. B. „vendor-spezifisch").
    """

    key: str
    value: str
    numeric: int | float | None = None
    note: str | None = None


@dataclass
class SmartTableRow:
    """Eine Zeile der SMART-Attribut-Tabelle (Desktop-Oberfläche).

    ``attr_id`` ist die ATA-Attribut-ID (``"0xE6"``) bzw. für NVMe
    das Offset des Feldes im SMART/Health-Log. ``name`` ist ein
    englischer Anzeigename (msgid für gettext); ``value`` der
    interpretierte Wert, ``raw`` der Original-Rohwert als Text.
    ``status`` trägt die Zeilenfarbe (SMART_*-Konstante),
    ``numeric`` dient der Sortierung.
    """

    attr_id: str
    name: str
    value: str
    raw: str
    status: str = SMART_OK
    numeric: int | float | None = None
    explain: str | None = None    # msgid der Attribut-Erklärung


@dataclass
class SmartReport:
    """Ergebnis einer SMART-Abfrage für einen Datenträger."""

    protocol: str                            # "NVMe" oder "ATA"
    status: str                              # SMART_*-Konstante
    entries: list[SmartEntry] = field(default_factory=list)
    table: list[SmartTableRow] = field(default_factory=list)
    error_kind: str | None = None            # ERR_*-Konstante
    message: str | None = None               # z. B. Unavailable-Grund

    @classmethod
    def unavailable(cls, protocol: str, error_kind: str,
                    message: str) -> "SmartReport":
        return cls(protocol=protocol, status=SMART_UNAVAILABLE,
                   error_kind=error_kind, message=message)


# Standard-Namen der ATA-SMART-Attribute (SFF-8035); werden für die
# generischen attr_0xXX-Einträge und die SMART-Tabelle verwendet und
# bleiben als Spezifikationsbezeichnungen unübersetzt.
# Hersteller-spezifische IDs ohne eindeutige Standardbedeutung
# erscheinen als „Attribute 0xXX".
ATA_ATTR_NAMES = {
    0x01: "Raw Read Error Rate",
    0x02: "Throughput Performance",
    0x03: "Spin-Up Time",
    0x04: "Start/Stop Count",
    0x05: "Reallocated Sector Count",
    0x06: "Read Channel Margin",
    0x07: "Seek Error Rate",
    0x08: "Seek Time Performance",
    0x09: "Power-On Hours",
    0x0A: "Spin Retry Count",
    0x0B: "Calibration Retry Count",
    0x0C: "Power Cycle Count",
    0x0D: "Soft Read Error Rate",
    0xBB: "Reported Uncorrectable Errors",
    0xBC: "Command Timeout",
    0xBD: "High Fly Writes",
    0xBE: "Airflow Temperature",
    0xBF: "G-sense Error Rate",
    0xC0: "Power-Off Retract Count",
    0xC1: "Load/Unload Cycle Count",
    0xC2: "Temperature",
    0xC3: "Hardware ECC Recovered",
    0xC4: "Reallocation Event Count",
    0xC5: "Current Pending Sector Count",
    0xC6: "Offline Uncorrectable",
    0xC7: "Interface CRC Error Count",
    0xC9: "Soft Read Error Rate",
    0xF0: "Head Flying Hours",
    0xF1: "Total Host Writes",
    0xF2: "Total Host Reads",
    0xF3: "Total LBAs Written",
    0xF4: "Unused Reserve NAND Blocks",
    0xF5: "Program Fail Count",
    0xF6: "Total Uncorrected Errors",
    0xF7: "SATA Downshift Count",
    0xFA: "Read Error Retry Rate",
}


# Bewertungsworte für den SMART-Gesamtzustand nach dem Vorbild von
# CrystalDiskInfo (Good / Caution / Bad)
def _health_words() -> dict[str, str]:
    return {
        SMART_OK: _("Good"),
        SMART_WARNING: _("Caution"),
        SMART_CRITICAL: _("Bad"),
    }


def overall_health_entry(status: str,
                         entries: list[SmartEntry]) -> SmartEntry:
    """Erzeugt den ``overall_health``-Eintrag.

    Der Wert enthält eine Bewertung (``Good``/``Caution``/``Bad``)
    und, sofern ein ``life_remaining``-Eintrag mit numerischem Wert
    vorhanden ist, zusätzlich die Restlebensdauer in Prozent
    (z. B. ``Good (100 %)`` nach Übersetzung).
    """
    life_pct = next(
        (e.numeric for e in entries
         if e.key == "life_remaining" and e.numeric is not None),
        None)
    word = _health_words().get(status, status)
    value = (f"{word} ({life_pct} %)"
             if life_pct is not None else word)
    return SmartEntry(key="overall_health", value=value,
                      numeric=life_pct)
