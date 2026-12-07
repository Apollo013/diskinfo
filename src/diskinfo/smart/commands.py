"""Positivliste der für SMART-Abfragen erlaubten Kommandos.

Die Liste wird technisch durchgesetzt: ``nvme.py`` und ``ata.py``
rufen vor jedem ioctl :func:`require_nvme_opcode`,
:func:`require_nvme_log_page` bzw. :func:`require_ata_command` auf.
Jedes nicht freigegebene Kommando wird so mit
:class:`SmartCommandNotAllowed` abgelehnt – unabhängig davon, welche
Funktion aufgerufen wird.
"""

from __future__ import annotations


class SmartCommandNotAllowed(Exception):
    """Ein nicht freigegebenes Kommando wurde angefordert."""


# --- NVMe Admin-Commands (NVMe Base Specification, NVM Command Set) ---
NVME_ADMIN_IDENTIFY = 0x06
NVME_ADMIN_GET_LOG_PAGE = 0x02

ALLOWED_NVME_OPCODES = frozenset({
    NVME_ADMIN_IDENTIFY,
    NVME_ADMIN_GET_LOG_PAGE,
})

# Log Page Identifier: ausschließlich SMART/Health Information (0x02)
NVME_LOGPAGE_SMART_HEALTH = 0x02
ALLOWED_NVME_LOG_PAGES = frozenset({NVME_LOGPAGE_SMART_HEALTH})

# --- ATA Commands (ATA/ATAPI Command Set) ---
# (COMMAND, FEATURES)-Paare; ausschließlich lesende Befehle:
# SMART-Zugriffe (WIN_SMART = 0xB0) und IDENTIFY DEVICE (0xEC).
ATA_CMD_SMART = 0xB0
ATA_SMART_READ_DATA = (ATA_CMD_SMART, 0xD0)
ATA_SMART_READ_THRESHOLDS = (ATA_CMD_SMART, 0xD1)
ATA_SMART_RETURN_STATUS = (ATA_CMD_SMART, 0xDA)
ATA_CMD_IDENTIFY = 0xEC
ATA_IDENTIFY_DEVICE = (ATA_CMD_IDENTIFY, 0x00)

ALLOWED_ATA_COMMANDS = frozenset({
    ATA_SMART_READ_DATA,
    ATA_SMART_READ_THRESHOLDS,
    ATA_SMART_RETURN_STATUS,
    ATA_IDENTIFY_DEVICE,
})


# Identify-Controller (CNS = 1) und Identify-Namespace (CNS = 0);
# andere CNS-Werte (z. B. Active Namespace List) sind nicht freigegeben.
ALLOWED_NVME_IDENTIFY_CNS = frozenset({0, 1})


def require_nvme_opcode(opcode: int) -> None:
    """Erlaubt nur Identify und Get Log Page."""
    if opcode not in ALLOWED_NVME_OPCODES:
        raise SmartCommandNotAllowed(
            f"NVMe-Admin-Opcode 0x{opcode:02x} ist nicht freigegeben")


def require_nvme_identify_cns(cns: int) -> None:
    """Erlaubt nur Identify Controller und Identify Namespace."""
    if cns not in ALLOWED_NVME_IDENTIFY_CNS:
        raise SmartCommandNotAllowed(
            f"NVMe-Identify-CNS {cns} ist nicht freigegeben")


def require_nvme_log_page(log_page_id: int) -> None:
    """Erlaubt nur die Log Page SMART/Health Information."""
    if log_page_id not in ALLOWED_NVME_LOG_PAGES:
        raise SmartCommandNotAllowed(
            f"NVMe-Log-Page 0x{log_page_id:02x} ist nicht freigegeben")


def require_ata_command(command: int, feature: int) -> None:
    """Erlaubt nur die lesenden SMART-Unterkommandos und IDENTIFY."""
    if (command, feature) not in ALLOWED_ATA_COMMANDS:
        raise SmartCommandNotAllowed(
            f"ATA-Kommando 0x{command:02x}/Feature 0x{feature:02x} "
            "ist nicht freigegeben")
