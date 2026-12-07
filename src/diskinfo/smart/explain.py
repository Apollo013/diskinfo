"""Erklärtexte für SMART-Attribute und NVMe-Felder.

Die Texte sind englische msgids für gettext; die Desktop-Oberfläche
zeigt sie beim Doppelklick auf eine Tabellenzeile an.
"""

from __future__ import annotations

from ..i18n import _


def ata_explain(attr_id: int) -> str:
    """Erklärung für eine ATA-Attribut-ID (Hex-String oder generisch)."""
    texts = {
        0x01: _("Number of read errors corrected by ECC. High raw "
                "values are common on many drives; the normalized "
                "value is the meaningful one."),
        0x02: _("Overall throughput performance of the drive."),
        0x03: _("Time the spindle needs to reach operating speed "
                "(rotating drives only)."),
        0x04: _("Number of start/stop cycles of the spindle "
                "(rotating drives only)."),
        0x05: _("Sectors that had to be remapped to the spare area "
                "after read errors. Growing values indicate surface "
                "defects; on SSDs this is usually a placeholder."),
        0x06: _("Number of retries needed to spin up "
                "(rotating drives only)."),
        0x07: _("Seek positioning errors of the head actuator "
                "(rotating drives only)."),
        0x08: _("Average seek time performance "
                "(rotating drives only)."),
        0x09: _("Total time the drive has been powered on, in hours."),
        0x0A: _("Number of spin retries "
                "(rotating drives only)."),
        0x0B: _("Number of head calibration retries "
                "(rotating drives only)."),
        0x0C: _("Number of power-on cycles of the drive."),
        0x0D: _("Number of head park events at power-off."),
        0x0E: _("Number of head load/unload cycles."),
        0x0F: _("Temperature reported by the drive firmware."),
        0xBB: _("Errors reported by the drive that could not be "
                "corrected by ECC. On Mtron drives this attribute "
                "instead carries the wear-level indicator."),
        0xBC: _("Commands aborted because they timed out."),
        0xBD: _("Emergency head parking events triggered by shock "
                "sensors."),
        0xBE: _("Airflow or drive temperature reported by the "
                "firmware."),
        0xBF: _("Shock sensor events of the free-fall protection."),
        0xC0: _("Number of head park events at power-off."),
        0xC1: _("Number of head load/unload cycles."),
        0xC2: _("Composite temperature of the drive."),
        0xC3: _("Errors corrected by the hardware ECC engine."),
        0xC4: _("Number of reallocation events (groups of sectors "
                "remapped at once)."),
        0xC5: _("Sectors that could not be read and are waiting to "
                "be reallocated on the next access. On SSDs this is "
                "usually a placeholder value."),
        0xC6: _("Sectors that could not be recovered by the "
                "offline scan. On SSDs this is usually a "
                "placeholder value."),
        0xC7: _("Communication errors detected on the SATA "
                "interface (cable or connector issues)."),
        0xC9: _("Read errors that could be recovered by retries."),
        0xF0: _("Time the heads spent flying over the media "
                "(Seagate drives)."),
        0xF1: _("Total amount of data written by the host."),
        0xF2: _("Total amount of data read by the host."),
        0xF3: _("Total number of logical blocks written."),
        0xF4: _("Remaining reserve NAND blocks available for wear "
                "leveling and bad-block replacement."),
        0xF5: _("Number of NAND program failures."),
        0xF6: _("Total number of errors that could not be corrected."),
        0xF7: _("Number of times the SATA link negotiated a lower "
                "transfer speed."),
        0xFA: _("Airflow or head flying hours depending on the "
                "vendor (e.g. Seagate reports head flying hours)."),
        0xE6: _("Vendor-specific wear/life attribute "
                "(Western Digital/SanDisk): remaining life is "
                "derived from the raw value."),
        0xE7: _("Vendor-specific wear/life attribute; the "
                "normalized value usually represents the remaining "
                "life percentage."),
        0xE8: _("Vendor-specific wear/life attribute (Plextor)."),
        0xE9: _("Vendor-specific wear/life attribute; the "
                "normalized value usually represents the remaining "
                "life percentage."),
        0xAD: _("Vendor-specific wear/life attribute "
                "(Kioxia/Toshiba)."),
        0xAF: _("Vendor-specific wear/life attribute; the "
                "normalized value usually represents the remaining "
                "life percentage (e.g. Samsung)."),
        0xB1: _("Vendor-specific wear/life attribute (Samsung)."),
        0xCA: _("Vendor-specific wear/life attribute "
                "(Micron/Crucial)."),
    }
    return texts.get(
        attr_id,
        _("Vendor-specific SMART attribute; the raw value is shown "
          "without interpretation."))


def nvme_explain(key: str) -> str:
    """Erklärung für ein NVMe-SMART-Feld (Schlüssel wie in den
    SmartEntry-Werten)."""
    texts = {
        "critical_warning": _("Bitfield of critical warnings "
                              "reported by the controller; any "
                              "non-zero bit means the drive reports "
                              "a problem."),
        "temperature": _("Composite temperature measured by the "
                         "controller, in degrees Celsius."),
        "available_spare": _("Percentage of spare capacity "
                             "remaining for the NAND, in percent."),
        "available_spare_threshold": _("Threshold below which the "
                                       "controller raises a "
                                       "critical warning."),
        "percentage_used": _("Percentage of the rated endurance "
                             "already consumed, in percent."),
        "life_remaining": _("Remaining life derived as "
                            "100 minus Percentage Used."),
        "data_units_read": _("Total data read by the host, in "
                             "units of 512,000 bytes."),
        "data_units_written": _("Total data written by the host, "
                                "in units of 512,000 bytes."),
        "host_read_commands": _("Total number of read commands "
                                "issued by the host."),
        "host_write_commands": _("Total number of write commands "
                                 "issued by the host."),
        "controller_busy_time": _("Total time the controller was "
                                  "busy processing commands, in "
                                  "minutes."),
        "power_cycles": _("Number of power cycles of the "
                          "controller."),
        "power_on_hours": _("Total time the controller has been "
                            "powered on, in hours."),
        "unsafe_shutdowns": _("Number of shutdowns without a "
                              "proper flush/notify command."),
        "media_errors": _("Number of media and data integrity "
                          "errors reported by the controller."),
        "error_log_entries": _("Number of entries in the "
                               "controller error log."),
        "warning_temperature_time": _("Total time the composite "
                                      "temperature stayed above "
                                      "the warning threshold, in "
                                      "minutes."),
        "critical_temperature_time": _("Total time the composite "
                                       "temperature stayed above "
                                       "the critical threshold, in "
                                       "minutes."),
        "thermal_mgmt_count_1": _("Number of times the controller "
                                  "entered thermal management "
                                  "state 1 (light throttling)."),
        "thermal_mgmt_count_2": _("Number of times the controller "
                                  "entered thermal management "
                                  "state 2 (heavy throttling)."),
        "thermal_mgmt_time_1": _("Time spent in thermal management "
                                 "state 1, in seconds."),
        "thermal_mgmt_time_2": _("Time spent in thermal management "
                                 "state 2, in seconds."),
    }
    if key.startswith("temp_sensor_"):
        return _("Additional temperature sensor value reported "
                 "by the controller, in degrees Celsius.")
    return texts.get(
        key,
        _("NVMe SMART/Health log field; the value is read "
          "directly from the controller."))
