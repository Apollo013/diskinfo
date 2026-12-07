"""CLI-Argumente und Programmablauf von diskinfo."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys

from . import __version__, collect, render, smart
from .i18n import _
from .model import Disk
from .smart.model import ERR_PERMISSION

PROG = "diskinfo"

# (Werkzeug, Debian-Paket) für verständliche Fehlermeldungen
_REQUIRED_TOOLS = (("lsblk", "util-linux"), ("df", "coreutils"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=_("Overview of physical disks and their partitions."),
        epilog=_("Examples:\n"
                 "  diskinfo                        show all disks\n"
                 "  diskinfo --json                 machine-readable output\n"
                 "  diskinfo --device /dev/nvme0n1 show a single disk"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--no-color", action="store_true",
        help=_("do not use colors"))
    parser.add_argument(
        "--json", action="store_true",
        help=_("output disks and partitions as JSON"))
    parser.add_argument(
        "--all", action="store_true",
        help=_("also show loop and other virtual devices"))
    parser.add_argument(
        "--device", metavar="DEVICE",
        help=_("show only the given disk, e.g. /dev/nvme0n1"))
    parser.add_argument(
        "--smart", action="store_true",
        help=_("read full SMART data; asks for the sudo password "
               "if required"))
    parser.add_argument(
        "--gui", action="store_true",
        help=_("open the graphical user interface"))
    parser.add_argument(
        "--gui-tk", action="store_true",
        help=_("open the basic tkinter interface (fallback)"))
    parser.add_argument(
        "--version", action="version",
        version=f"{PROG} {__version__}")
    return parser


def _filter_device(disks: list[Disk], selector: str) -> list[Disk]:
    """Filtert Datenträger nach ``--device``.

    Akzeptiert ``/dev/nvme0n1`` ebenso wie den kurzen Namen
    ``nvme0n1``.
    """
    wanted = selector.strip()
    if not wanted.startswith("/"):
        wanted = f"/dev/{wanted}"
    short = os.path.basename(wanted)
    return [disk for disk in disks
            if disk.path == wanted or disk.name == short]


def _has_permission_errors(disks: list[Disk]) -> bool:
    """True, wenn mindestens ein SMART-Report an Rechten scheiterte."""
    return any(
        disk.smart is not None and disk.smart.error_kind == ERR_PERMISSION
        for disk in disks
    )


def _is_root() -> bool:
    geteuid = getattr(os, "geteuid", None)
    return geteuid is not None and geteuid() == 0


def _run_via_sudo(argv: list[str]) -> int | None:
    """Führt das Programm über sudo neu aus (fragt das Passwort ab).

    Gibt den Exit-Code des sudo-Laufs zurück oder ``None``, wenn sudo
    nicht verfügbar ist. Die Kind-Ausgabe läuft direkt auf die
    Standard-Streams durch.
    """
    if shutil.which("sudo") is None:
        return None
    sudo_argv = ["sudo", "env", "DISKINFO_SUDO_REEXEC=1"]
    # Für Direktstarts aus dem Quellbaum PYTHONPATH durchreichen;
    # sudo entfernt Umgebungsvariablen sonst.
    pythonpath = os.environ.get("PYTHONPATH")
    if pythonpath:
        sudo_argv.append(f"PYTHONPATH={pythonpath}")
    sudo_argv += [sys.executable, "-m", "diskinfo"] + list(argv)
    try:
        return subprocess.run(sudo_argv).returncode
    except OSError:
        return None


def _handle_smart_permissions(args: argparse.Namespace,
                              disks: list[Disk],
                              argv: list[str] | None) -> int | None:
    """Kümmert sich um SMART-Berechtigungsfehler.

    Mit ``--smart`` wird das Programm über sudo neu gestartet, wenn
    SMART-Daten nur mit Root-Rechten lesbar sind. Der Exit-Code des
    sudo-Laufs wird dann zurückgegeben (``None`` = normal weiterlaufen).
    Ohne ``--smart`` erscheint ein Hinweis auf ``--smart``.
    """
    if not _has_permission_errors(disks):
        return None
    # DISKINFO_SUDO_REEXEC verhindert eine Endlosschleife, falls der
    # sudo-Kindprozess wider Erwarten wieder ohne Root-Rechte läuft.
    already_elevated = bool(os.environ.get("DISKINFO_SUDO_REEXEC"))
    if args.smart and not _is_root() and not already_elevated:
        raw_argv = sys.argv[1:] if argv is None else argv
        rc = _run_via_sudo(raw_argv)
        if rc == 0:
            return rc
        if rc is None:
            print(_("Error: 'sudo' was not found or could not be "
                    "started; SMART data that requires root is "
                    "unavailable."), file=sys.stderr)
        # sudo abgebrochen/fehlgeschlagen -> mit den vorhandenen
        # (eingeschränkten) Daten normal weiterlaufen.
        return None
    if not args.smart:
        print(_("Hint: SMART data for some disks requires root "
                "privileges; run 'diskinfo --smart' to read it via "
                "sudo."), file=sys.stderr)
    return None


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    for tool, package in _REQUIRED_TOOLS:
        if shutil.which(tool) is None:
            print(_("Error: '{tool}' was not found. "
                    "Please install the '{package}' package.").format(
                        tool=tool, package=package),
                  file=sys.stderr)
            return 1

    if args.gui or args.gui_tk:
        if args.gui_tk:
            # schlanke tkinter-Variante ohne Qt-Abhängigkeit
            try:
                from . import gui
            except ImportError:
                print(_("Error: the graphical interface requires "
                        "tkinter (package 'python3-tk')."),
                      file=sys.stderr)
                return 1
            return gui.main()
        # Primäre Oberfläche: Qt-Desktop-App (PySide6/PyQt6)
        try:
            from .desktop import app as desktop_app
        except ImportError:
            print(_("Error: the graphical interface requires PySide6 "
                    "or PyQt6 (Debian package: python3-pyqt6)."),
                  file=sys.stderr)
            return 1
        return desktop_app.main()

    try:
        disks = collect.lsblk_blockdevices(include_all=args.all)
    except collect.CollectError as exc:
        print(_("Error: {exc}").format(exc=exc), file=sys.stderr)
        return 1

    if args.device:
        disks = _filter_device(disks, args.device)
        if not disks:
            print(_("Error: disk '{device}' not found.").format(
                device=args.device), file=sys.stderr)
            return 1

    for warning in collect.add_usage(disks):
        print(_("Warning: {warning}").format(warning=warning),
              file=sys.stderr)

    smart.collect(disks)
    smart_rc = _handle_smart_permissions(args, disks, argv)
    if smart_rc is not None:
        return smart_rc

    if args.json:
        sys.stdout.write(render.render_json(disks) + "\n")
    else:
        use_color = sys.stdout.isatty() and not args.no_color
        sys.stdout.write(render.render_text(disks, use_color=use_color))
    return 0
