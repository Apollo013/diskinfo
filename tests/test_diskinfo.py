"""Tests für diskinfo – alle Systemaufrufe werden simuliert.

Es werden keine echten Datenträger gelesen und keine Änderungen am
System vorgenommen: ``diskinfo.collect._run`` wird durch eine
Fake-Implementierung ersetzt, die je nach argv[0] vorgegebene
lsblk-JSON- bzw. df-Ausgaben liefert.
"""

from __future__ import annotations

import gettext
import io
import json
import locale
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from diskinfo import cli, collect, format as fmt, i18n, render  # noqa: E402
from diskinfo import smart  # noqa: E402
from diskinfo.collect import CollectError  # noqa: E402
from diskinfo.i18n import _  # noqa: E402

# Deterministische Ausgabe: unter der C-Locale liefert gettext
# die englischen msgids. Zusätzlich wird die Textdomain an ein
# leeres Verzeichnis gebunden, damit auch LANGUAGE – das gettext
# sonst Vorrang hätte – keine Übersetzung findet.
_NO_LOCALE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "_no_locale")
locale.setlocale(locale.LC_ALL, "C")
gettext.bindtextdomain("diskinfo", _NO_LOCALE_DIR)


# ---------------------------------------------------------------------------
# Fixture-Helfer
# ---------------------------------------------------------------------------

def blk(path, type_, size=None, model=None, label=None, fstype=None,
        mountpoints=None, pkname=None, tran=None, subsystems=None,
        children=None):
    """Erzeugt einen lsblk-Blockdevice-Dict (JSON-Stil, --paths)."""
    dev = {
        "name": path,  # mit --paths ist name der volle Pfad
        "path": path,
        "type": type_,
        "size": size,
        "model": model,
        "label": label,
        "fstype": fstype,
        "mountpoints": mountpoints if mountpoints is not None else [],
        "pkname": pkname,
        "tran": tran,
        "subsystems": subsystems,
    }
    if children:
        dev["children"] = children
    return dev


def part(path, size, fstype=None, label=None, mountpoints=None,
         pkname="/dev/disk", tran="sata", subsystems="block:scsi:pci"):
    return blk(path, "part", size=size, fstype=fstype, label=label,
               mountpoints=mountpoints or [], pkname=pkname,
               tran=tran, subsystems=subsystems)


def df_out(mountpoint, size, used, avail, percent):
    """Erzeugt eine df-ähnliche Ausgabe (Header + Datenzeile)."""
    return ("Ziel Größe Benutzt Verf. Verw%\n"
            f"{mountpoint} {size} {used} {avail} {percent}%\n")


def make_fake_run(blockdevices, df_table=None, df_errors=None):
    """Fake für collect._run: dispatcht anhand argv[0]."""
    df_calls = []

    def fake_run(argv):
        if argv[0] == "lsblk":
            return json.dumps({"blockdevices": blockdevices})
        if argv[0] == "df":
            mountpoint = argv[-1]
            df_calls.append(mountpoint)
            if df_errors and mountpoint in df_errors:
                raise CollectError("df: Fehler (simuliert)")
            if df_table and mountpoint in df_table:
                return df_table[mountpoint]
            raise CollectError(f"df: '{mountpoint}': Datei nicht gefunden")
        raise AssertionError(f"unerwarteter Befehl: {argv}")

    fake_run.df_calls = df_calls
    return fake_run


def run_cli(argv, blockdevices, df_table=None, df_errors=None,
            smart_collect=None):
    """Führt cli.main mit gemockten Systemaufrufen aus.

    ``smart_collect`` ersetzt ``diskinfo.smart.collect``; Standard ist
    ein No-op, damit in Tests keine echten Geräte-ioctls stattfinden.
    """
    fake = make_fake_run(blockdevices, df_table, df_errors)
    smart_fake = (smart_collect if smart_collect is not None
                  else lambda disks: None)
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(collect, "_run", side_effect=fake), \
            mock.patch.object(smart, "collect", side_effect=smart_fake), \
            redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue(), fake.df_calls


# Standardsysteme für die Tests
SATA_DISK = blk("/dev/sda", "disk", size=4000787030016,
                model="WD Red SA500 2.5 4TB", tran="sata",
                subsystems="block:scsi:pci",
                children=[
                    part("/dev/sda1", 16759808, fstype="vfat",
                         mountpoints=["/boot/efi"], pkname="/dev/sda"),
                    part("/dev/sda2", 4000768327680, fstype="ext4",
                         label="root", mountpoints=["/"], pkname="/dev/sda"),
                ])

NVME_DISK = blk("/dev/nvme0n1", "disk", size=2000398934016,
                model="Samsung SSD 990 PRO 2TB", tran="nvme",
                subsystems="block:nvme:pci",
                children=[
                    part("/dev/nvme0n1p1", 838860800000, fstype="ntfs",
                         label="Windows",
                         mountpoints=["/media/user/Windows"],
                         pkname="/dev/nvme0n1", tran="nvme",
                         subsystems="block:nvme:pci"),
                    part("/dev/nvme0n1p5", 629144551424, fstype="ext4",
                         mountpoints=["/"], pkname="/dev/nvme0n1",
                         tran="nvme", subsystems="block:nvme:pci"),
                ])

DF_TABLE = {
    "/": df_out("/", 629144551424, 400000000000, 229144551424, 64),
    "/boot/efi": df_out("/boot/efi", 536854528, 60 * 1024 * 1024,
                        476870656, 12),
    "/media/user/Windows": df_out("/media/user/Windows",
                                  838860795904, 400713863168,
                                  438146932736, 48),
}


# ---------------------------------------------------------------------------
# Tests: Datenermittlung (lsblk)
# ---------------------------------------------------------------------------

class TestLsblkParsing(unittest.TestCase):

    def _parse(self, blockdevices, include_all=False):
        return collect._parse_blockdevices(blockdevices, include_all)

    def test_parse_sata_disk(self):
        disks = self._parse([SATA_DISK])
        self.assertEqual(len(disks), 1)
        disk = disks[0]
        self.assertEqual(disk.name, "sda")
        self.assertEqual(disk.path, "/dev/sda")
        self.assertEqual(disk.model, "WD Red SA500 2.5 4TB")
        self.assertEqual(disk.size, 4000787030016)
        self.assertEqual([p.name for p in disk.partitions], ["sda1", "sda2"])

    def test_parse_nvme_disk(self):
        disks = self._parse([NVME_DISK])
        names = [p.name for p in disks[0].partitions]
        self.assertEqual(names, ["nvme0n1p1", "nvme0n1p5"])

    def test_filesystem_types(self):
        disks = self._parse([NVME_DISK, SATA_DISK])
        fstypes = {p.fstype for d in disks for p in d.partitions}
        self.assertIn("ntfs", fstypes)
        self.assertIn("ext4", fstypes)
        self.assertIn("vfat", fstypes)
        exfat = part("/dev/sdb1", 1000, fstype="exfat")
        disk = blk("/dev/sdb", "disk", children=[exfat])
        self.assertEqual(self._parse([disk])[0].partitions[0].fstype,
                         "exfat")

    def test_efi_partition_without_label(self):
        disks = self._parse([SATA_DISK])
        efi = disks[0].partitions[0]
        self.assertIsNone(efi.label)
        self.assertEqual(efi.fstype, "vfat")

    def test_unmounted_partition_has_no_mountpoints(self):
        unmounted = part("/dev/sdc1", 500, mountpoints=[])
        disk = blk("/dev/sdc", "disk", children=[unmounted])
        part_obj = self._parse([disk])[0].partitions[0]
        self.assertEqual(part_obj.mountpoints, [])
        self.assertFalse(part_obj.mounted)

    def test_disk_without_partitions(self):
        disk = blk("/dev/sdz", "disk", model="EmptyDisk", size=10)
        parsed = self._parse([disk])[0]
        self.assertEqual(parsed.partitions, [])

    def test_missing_model(self):
        disk = blk("/dev/sde", "disk", model=None)
        self.assertIsNone(self._parse([disk])[0].model)

    def test_mountpoint_with_spaces(self):
        mp = "/media/user/Meine Passport"
        p = part("/dev/sdf1", 100, mountpoints=[mp])
        disk = blk("/dev/sdf", "disk", children=[p])
        parsed = self._parse([disk])[0].partitions[0]
        self.assertEqual(parsed.mountpoints, [mp])

    def test_multiple_mountpoints(self):
        p = part("/dev/sdg1", 100,
                 mountpoints=["/mnt/first", "/mnt/second"])
        disk = blk("/dev/sdg", "disk", children=[p])
        parsed = self._parse([disk])[0].partitions[0]
        self.assertEqual(parsed.mountpoints, ["/mnt/first", "/mnt/second"])

    def test_loop_and_rom_excluded_by_default(self):
        loop = blk("/dev/loop0", "loop", size=100)
        rom = blk("/dev/sr0", "rom", size=100, model="DVD")
        disks = self._parse([loop, rom, SATA_DISK])
        self.assertEqual([d.name for d in disks], ["sda"])

    def test_all_includes_loop_and_rom(self):
        loop = blk("/dev/loop0", "loop", size=100)
        rom = blk("/dev/sr0", "rom", size=100, model="DVD")
        disks = self._parse([loop, rom, SATA_DISK], include_all=True)
        self.assertEqual({d.name for d in disks},
                         {"loop0", "sr0", "sda"})

    def test_virtual_disk_excluded_unless_all(self):
        # zram o. ä.: type disk, aber keine physischen subsystems
        zram = blk("/dev/zram0", "disk", size=100,
                   subsystems="block", tran=None)
        self.assertEqual(self._parse([zram]), [])
        self.assertEqual(len(self._parse([zram], include_all=True)), 1)

    def test_size_parsing(self):
        self.assertEqual(collect._parse_size(1024), 1024)
        self.assertEqual(collect._parse_size("2048"), 2048)
        self.assertEqual(collect._parse_size("1.5T"), int(1.5 * 1024 ** 4))
        self.assertIsNone(collect._parse_size(None))
        self.assertIsNone(collect._parse_size("keine Zahl"))


# ---------------------------------------------------------------------------
# Tests: df / Speicherbelegung
# ---------------------------------------------------------------------------

class TestDfUsage(unittest.TestCase):

    def test_df_usage_parsing(self):
        fake = make_fake_run([], df_table={"/data": df_out(
            "/data", 1000, 400, 600, 40)})
        with mock.patch.object(collect, "_run", side_effect=fake):
            usage = collect.df_usage("/data")
        self.assertIsNotNone(usage)
        self.assertEqual((usage.size, usage.used, usage.avail,
                          usage.percent), (1000, 400, 600, 40))

    def test_df_failure_returns_none(self):
        fake = make_fake_run([], df_errors={"/gone": True})
        with mock.patch.object(collect, "_run", side_effect=fake):
            self.assertIsNone(collect.df_usage("/gone"))

    def test_add_usage_isolates_failures(self):
        devices = [NVME_DISK]
        table = {"/": df_out("/", 100, 50, 50, 50),
                 "/boot/efi": df_out("/boot/efi", 60, 30, 30, 50)}
        errors = {"/media/user/Windows": True}
        fake = make_fake_run(devices, df_table=table, df_errors=errors)
        parsed = collect._parse_blockdevices(devices, False)
        with mock.patch.object(collect, "_run", side_effect=fake):
            warnings = collect.add_usage(parsed)
        self.assertEqual(len(warnings), 1)
        self.assertIn("/media/user/Windows", warnings[0])
        # erfolgreiche Mountpoints sind befüllt
        win = parsed[0].partitions[0]
        root = parsed[0].partitions[1]
        self.assertIsNone(win.usage_for_display())
        self.assertEqual(root.usage_for_display().percent, 50)

    def test_unmounted_partition_never_calls_df(self):
        unmounted = part("/dev/sdh1", 100, mountpoints=[])
        disk = blk("/dev/sdh", "disk", children=[unmounted])
        fake = make_fake_run([disk])
        with mock.patch.object(collect, "_run", side_effect=fake):
            collect.add_usage(collect._parse_blockdevices([disk], False))
        self.assertEqual(fake.df_calls, [])

    def test_swap_pseudo_mountpoint_skipped(self):
        swap = part("/dev/sdh2", 100, mountpoints=["[SWAP]"])
        disk = blk("/dev/sdh", "disk", children=[swap])
        fake = make_fake_run([disk])
        with mock.patch.object(collect, "_run", side_effect=fake):
            warnings = collect.add_usage(
                collect._parse_blockdevices([disk], False))
        self.assertEqual(fake.df_calls, [])
        self.assertEqual(warnings, [])

    def test_run_timeout_and_missing_tool_raise_collect_error(self):
        import subprocess
        with mock.patch.object(collect.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired(
                                   "df", 20)):
            with self.assertRaises(collect.CollectError):
                collect._run(["df"])
        with mock.patch.object(collect.subprocess, "run",
                               side_effect=FileNotFoundError("lsblk")):
            with self.assertRaises(collect.CollectError):
                collect._run(["lsblk"])

    def test_rota_string_values(self):
        self.assertIs(collect._parse_bool("1"), True)
        self.assertIs(collect._parse_bool("0"), False)
        self.assertIs(collect._parse_bool(False), False)
        self.assertIsNone(collect._parse_bool(None))


# ---------------------------------------------------------------------------
# Tests: Formatierung
# ---------------------------------------------------------------------------

class TestFormat(unittest.TestCase):

    def test_format_bytes(self):
        self.assertEqual(fmt.format_bytes(None), "-")
        self.assertEqual(fmt.format_bytes(0), "0 B")
        self.assertEqual(fmt.format_bytes(512 * 1024 ** 2), "512 MiB")
        self.assertEqual(fmt.format_bytes(781_300_000_000), "727.6 GiB")
        self.assertEqual(fmt.format_bytes(256 * 1024 ** 4), "256 TiB")
        self.assertEqual(fmt.format_bytes(1024), "1 KiB")

    def test_format_bytes_strips_trailing_zero(self):
        self.assertEqual(fmt.format_bytes(238 * 1024 ** 3), "238 GiB")
        self.assertEqual(fmt.format_bytes(1610612736), "1.5 GiB")

    def test_format_bytes_rounding_promotes_unit(self):
        # 1023.97 MiB rundet auf 1024.0 -> Anzeige wechselt zu GiB
        self.assertEqual(fmt.format_bytes(1073710366), "1 GiB")


# ---------------------------------------------------------------------------
# Tests: Terminalausgabe
# ---------------------------------------------------------------------------

class TestRender(unittest.TestCase):

    def _disks(self):
        fake = make_fake_run([SATA_DISK, NVME_DISK], df_table=DF_TABLE)
        with mock.patch.object(collect, "_run", side_effect=fake):
            disks = collect.lsblk_blockdevices()
            collect.add_usage(disks)
        return disks

    def test_text_output_contains_disks_and_partitions(self):
        text = render.render_text(self._disks(), use_color=False)
        self.assertIn("WD Red SA500 2.5 4TB", text)
        self.assertIn("/dev/sda", text)
        self.assertIn("sda2", text)
        self.assertIn("nvme0n1p5", text)
        self.assertIn("PARTITION", text)
        self.assertIn("MOUNTPOINT", text)

    def test_unmounted_shows_placeholder(self):
        unmounted = part("/dev/sdz1", 100, mountpoints=[])
        disk = collect._parse_blockdevices(
            [blk("/dev/sdz", "disk", children=[unmounted])], False)[0]
        text = render.render_text([disk], use_color=False)
        self.assertIn("NOT MOUNTED", text)
        self.assertNotIn("No partitions found", text)

    def test_lvm_mountpoints_passed_to_partition(self):
        lv_root = blk("/dev/mapper/vg-root", "lvm", mountpoints=["/"])
        lv_home = blk("/dev/mapper/vg-home", "lvm",
                      mountpoints=["/home"])
        pv = part("/dev/sda2", 100, fstype="LVM2_member")
        pv["children"] = [lv_root, lv_home]
        disk = collect._parse_blockdevices(
            [blk("/dev/sda", "disk", children=[pv])], False)[0]
        self.assertEqual([p.name for p in disk.partitions], ["sda2"])
        self.assertEqual(disk.partitions[0].mountpoints, ["/", "/home"])

    def test_luks_in_lvm_mountpoints_passed_through(self):
        lv = blk("/dev/mapper/vg-root", "lvm", mountpoints=["/"])
        crypt = blk("/dev/mapper/luks", "crypt", children=[lv])
        p = part("/dev/nvme0n1p3", 100, fstype="crypto_LUKS")
        p["children"] = [crypt]
        disk = collect._parse_blockdevices(
            [blk("/dev/nvme0n1", "disk", children=[p])], False)[0]
        self.assertEqual(disk.partitions[0].mountpoints, ["/"])

    def test_raid_partitions_not_duplicated(self):
        def member(disk_path):
            md_part = part("/dev/md0p1", 50, mountpoints=["/srv"])
            md = blk("/dev/md0", "raid1", children=[md_part])
            p = part(f"{disk_path}1", 100, fstype="linux_raid_member")
            p["children"] = [md]
            return blk(disk_path, "disk", children=[p])

        disks = collect._parse_blockdevices(
            [member("/dev/sda"), member("/dev/sdb")], False)
        for disk in disks:
            self.assertEqual([p.name for p in disk.partitions],
                             [f"{disk.name}1"])
            self.assertEqual(disk.partitions[0].mountpoints, ["/srv"])

    def test_whole_disk_raid_member_shows_array_partitions(self):
        md_part = part("/dev/md126p1", 50, mountpoints=["/data"])
        md = blk("/dev/md126", "raid0", children=[md_part])
        disk = collect._parse_blockdevices(
            [blk("/dev/sdc", "disk", children=[md])], False)[0]
        self.assertEqual([p.name for p in disk.partitions], ["md126p1"])

    def test_disk_without_partitions_message(self):
        disk = collect._parse_blockdevices(
            [blk("/dev/sdy", "disk", model="Empty")], False)[0]
        text = render.render_text([disk], use_color=False)
        self.assertIn("No partitions found", text)
        self.assertNotIn("Unknown drive", text)  # Modell vorhanden

    def test_missing_model_fallback(self):
        disk = collect._parse_blockdevices(
            [blk("/dev/sdx", "disk", model=None)], False)[0]
        text = render.render_text([disk], use_color=False)
        self.assertIn("Unknown drive", text)

    def test_efi_label_dash(self):
        disks = self._disks()
        text = render.render_text(disks, use_color=False)
        # sda1 (vfat, /boot/efi) hat kein Label -> "-" in LABEL-Spalte
        lines = [l for l in text.splitlines() if l.strip().startswith("sda1")]
        self.assertTrue(lines)
        self.assertIn("/boot/efi", lines[0])

    def test_multiple_mountpoints_in_output(self):
        p = part("/dev/sdm1", 100,
                 mountpoints=["/mnt/first", "/mnt/second"])
        disk = collect._parse_blockdevices(
            [blk("/dev/sdm", "disk", children=[p])], False)[0]
        text = render.render_text([disk], use_color=False)
        self.assertIn("/mnt/first, /mnt/second", text)

    def test_table_alignment_uses_display_width(self):
        # Vollbreitenzeichen (CJK) belegen zwei Terminalspalten
        p1 = part("/dev/sdq1", 100, label="データ", mountpoints=["/a"])
        p2 = part("/dev/sdq2", 100, label="abcdefg", mountpoints=["/b"])
        disk = collect._parse_blockdevices(
            [blk("/dev/sdq", "disk", children=[p1, p2])], False)[0]
        text = render.render_text([disk], use_color=False)
        rows = [l for l in text.splitlines()
                if l.strip().startswith(("sdq1", "sdq2"))]
        cols = [render._display_width(r[:r.index("/")]) for r in rows]
        self.assertEqual(cols[0], cols[1])

    def test_no_color_has_no_ansi(self):
        text = render.render_text(self._disks(), use_color=False)
        self.assertNotIn("\x1b[", text)

    def test_color_only_when_enabled(self):
        colored = render.render_text(self._disks(), use_color=True)
        self.assertIn("\x1b[", colored)

    def test_json_output_structure(self):
        disks = self._disks()
        data = json.loads(render.render_json(disks))
        self.assertIn("disks", data)
        self.assertEqual(len(data["disks"]), 2)
        sda = next(d for d in data["disks"] if d["name"] == "sda")
        sda2 = sda["partitions"][1]
        self.assertEqual(sda2["fstype"], "ext4")
        self.assertEqual(sda2["label"], "root")
        self.assertEqual(sda2["usage"]["/"]["percent"], 64)
        sda1 = sda["partitions"][0]
        self.assertEqual(sda1["mountpoints"], ["/boot/efi"])
        self.assertEqual(sda1["usage"]["/boot/efi"]["percent"], 12)


# ---------------------------------------------------------------------------
# Tests: CLI
# ---------------------------------------------------------------------------

class TestCli(unittest.TestCase):

    def test_default_exit_code_zero(self):
        rc, out, err, _ = run_cli([], [SATA_DISK], df_table=DF_TABLE)
        self.assertEqual(rc, 0)
        self.assertIn("DISKINFO", out)

    def test_json_option(self):
        rc, out, err, _ = run_cli(["--json"], [SATA_DISK],
                                  df_table=DF_TABLE)
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["disks"][0]["name"], "sda")

    def test_no_color_option(self):
        rc, out, err, _ = run_cli(["--no-color"], [SATA_DISK],
                                  df_table=DF_TABLE)
        self.assertEqual(rc, 0)
        self.assertNotIn("\x1b[", out)

    def test_all_option_shows_loop(self):
        loop = blk("/dev/loop0", "loop", size=100)
        rc, out, err, _ = run_cli(["--all"], [loop], df_table={})
        self.assertEqual(rc, 0)
        self.assertIn("loop0", out)

    def test_device_filter(self):
        rc, out, err, _ = run_cli(["--device", "/dev/nvme0n1"],
                                  [SATA_DISK, NVME_DISK], df_table=DF_TABLE)
        self.assertEqual(rc, 0)
        self.assertIn("nvme0n1", out)
        self.assertNotIn("WD Red", out)

    def test_device_short_name(self):
        rc, out, err, _ = run_cli(["--device", "nvme0n1"],
                                  [SATA_DISK, NVME_DISK], df_table=DF_TABLE)
        self.assertEqual(rc, 0)
        self.assertIn("nvme0n1", out)

    def test_device_not_found(self):
        rc, out, err, _ = run_cli(["--device", "/dev/nope"],
                                  [SATA_DISK], df_table=DF_TABLE)
        self.assertEqual(rc, 1)
        self.assertIn("not found", err)

    def test_single_df_failure_keeps_exit_zero(self):
        # Nur ein Mountpoint schlägt fehl -> Warnung, aber rc = 0
        devices = [NVME_DISK]
        table = {"/": df_out("/", 100, 50, 50, 50)}
        errors = {"/media/user/Windows": True}
        rc, out, err, _ = run_cli([], devices, df_table=table,
                                  df_errors=errors)
        self.assertEqual(rc, 0)
        self.assertIn("Warning", err)
        # nvme0n1p1 (Windows) ist mounted, df schlug fehl -> Werte "-"
        win_line = [l for l in out.splitlines()
                    if l.strip().startswith("nvme0n1p1")][0]
        self.assertIn("/media/user/Windows", win_line)
        self.assertNotIn("%", win_line)

    def test_all_df_failures_still_exit_zero(self):
        # Auch ohne Root lesbare Werte: df-Fehler -> "-", Programm läuft
        devices = [SATA_DISK]
        errors = {"/": True, "/boot/efi": True}
        rc, out, err, _ = run_cli([], devices, df_table={},
                                  df_errors=errors)
        self.assertEqual(rc, 0)
        self.assertIn("Warning", err)

    def test_missing_lsblk_tool(self):
        with mock.patch("shutil.which", return_value=None):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = cli.main([])
        self.assertEqual(rc, 1)
        self.assertIn("util-linux", err.getvalue())

    def test_version(self):
        out = io.StringIO()
        with redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("diskinfo", out.getvalue())

    def test_no_root_required_commands_have_no_sudo(self):
        # Sicherstellung: es werden nur lsblk/df ohne sudo aufgerufen
        seen = []

        def spy(argv):
            seen.append(argv[0])
            return make_fake_run([SATA_DISK], df_table=DF_TABLE)(argv)

        with mock.patch.object(collect, "_run", side_effect=spy), \
                mock.patch.object(smart, "collect", lambda disks: None):
            cli.main([])
        self.assertTrue(seen)
        self.assertTrue(all(cmd in {"lsblk", "df"} for cmd in seen))


# ---------------------------------------------------------------------------
# Tests: Internationalisierung
# ---------------------------------------------------------------------------

class TestI18n(unittest.TestCase):

    def test_gettext_returns_msgid_under_c_locale(self):
        # Unter der C-Locale (siehe Modul-Kopf) liefert _() die msgids.
        self.assertEqual(_("NOT MOUNTED"), "NOT MOUNTED")
        self.assertEqual(_("Unknown drive"), "Unknown drive")

    def test_german_catalog_if_available(self):
        localedir = os.path.join(os.path.dirname(i18n.__file__),
                                 "locale")
        mo = os.path.join(localedir, "de", "LC_MESSAGES",
                          "diskinfo.mo")
        if not os.path.exists(mo):
            self.skipTest("locale-Kataloge nicht gebaut "
                          "(./build-deb.sh)")
        try:
            locale.setlocale(locale.LC_ALL, "de_DE.UTF-8")
        except locale.Error:
            self.skipTest("de_DE.UTF-8 nicht verfügbar")
        try:
            gettext.bindtextdomain("diskinfo", localedir)
            gettext.textdomain("diskinfo")
            self.assertEqual(_("NOT MOUNTED"), "NICHT EINGEHÄNGT")
            self.assertEqual(_("Unknown drive"), "Unbekanntes Laufwerk")
        finally:
            locale.setlocale(locale.LC_ALL, "C")
            # LANGUAGE hat Vorrang vor LC_ALL=C und würde die
            # deutsche Übersetzung weiter liefern
            os.environ.pop("LANGUAGE", None)
            gettext.bindtextdomain("diskinfo", _NO_LOCALE_DIR)


if __name__ == "__main__":
    unittest.main()
