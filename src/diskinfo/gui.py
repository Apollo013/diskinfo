"""Grafische Oberfläche für diskinfo (tkinter).

Schlanke Alternative zur Qt-Oberfläche, gestartet über
``diskinfo --gui-tk``. tkinter ist Teil der Python-Standardbibliothek; die
Datenerhebung läuft unverändert über ``collect`` und ``smart`` –
also dieselben lsblk/df-Werte und SMART-ioctls wie in der
Kommandozeilenversion.
"""

from __future__ import annotations

import os
import threading

import tkinter as tk
from tkinter import ttk

from . import collect, privhelper, render, smart
from .format import format_bytes
from .i18n import _
from .model import Disk
from .smart.model import (ERR_PERMISSION, SMART_CRITICAL, SMART_OK,
                          SMART_UNAVAILABLE, SMART_WARNING)

# Statusfarben (foreground) für SMART und Listbox-Einträge
_STATUS_COLORS = {
    SMART_OK: "#1e8e3e",
    SMART_WARNING: "#d97706",
    SMART_CRITICAL: "#c0392b",
    SMART_UNAVAILABLE: "#888888",
}
_STATUS_FALLBACK = "#888888"

def _status_color(status: str) -> str:
    return _STATUS_COLORS.get(status, _STATUS_FALLBACK)


def _disk_label(disk: Disk) -> str:
    """Einzeilige Beschreibung für die Laufwerksliste."""
    model = disk.model or _("Unknown drive")
    parts = [disk.name, model]
    if disk.size is not None:
        parts.append(format_bytes(disk.size))
    return "  ".join(parts)


def _smart_status_text(report) -> str:
    """Kopfzeile des SMART-Blocks: Protokoll + Gesamtzustand."""
    overall = next((e.value for e in report.entries
                    if e.key == "overall_health"), None)
    if report.status == SMART_UNAVAILABLE:
        return f"SMART ({report.protocol}): " + render._smart_status_text(
            report.status)
    if overall is not None:
        return f"SMART ({report.protocol}): {overall}"
    return (f"SMART ({report.protocol}): "
            + render._smart_status_text(report.status))


def _smart_rows(report) -> list[tuple[str, str]]:
    """SMART-Einträge als (Bezeichnung, Wert)-Zeilen für die Tabelle."""
    rows = []
    for entry in report.entries:
        value = entry.value
        if entry.note:
            value = f"{value} ({entry.note})"
        rows.append((render._smart_label(entry.key), value))
    return rows


class DiskInfoApp:
    """Hauptfenster: Laufwerksliste + Detail-Notebook."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.disks: list[Disk] = []
        # SMART mit Root-Rechten über den pkexec-Lesehelfer (wie die
        # Qt-Oberfläche); die GUI selbst läuft nie als root. Der Helfer
        # wird erst auf Knopfdruck gestartet.
        self._priv: privhelper.PrivilegedScanner | None = (
            privhelper.PrivilegedScanner() if os.geteuid() != 0 else None)
        self._use_priv = False
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._build_ui()
        self._start_collection()

    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.root.title("diskinfo")
        self.root.geometry("980x640")
        self.root.minsize(720, 480)

        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        # Linke Seitenleiste: Laufwerksliste + Aktionsknöpfe
        side = ttk.Frame(paned, width=240)
        paned.add(side, weight=0)
        side.pack_propagate(False)

        ttk.Label(side, text=_("Disks")).pack(
            anchor=tk.W, padx=4, pady=(4, 2))
        self.disk_list = tk.Listbox(side, exportselection=False)
        self.disk_list.pack(fill=tk.BOTH, expand=True, padx=4)
        self.disk_list.bind("<<ListboxSelect>>", self._on_select)

        btn_row = ttk.Frame(side)
        btn_row.pack(fill=tk.X, padx=4, pady=4)
        self.refresh_button = ttk.Button(
            btn_row, text=_("Refresh"), command=self._refresh)
        self.refresh_button.pack(side=tk.LEFT)

        # Rechter Bereich: Kopfzeile + Notebook
        right = ttk.Frame(paned)
        paned.add(right, weight=1)

        self.header_var = tk.StringVar(value=_("Loading..."))
        ttk.Label(right, textvariable=self.header_var,
                  font=("", 11, "bold")).pack(
            anchor=tk.W, padx=8, pady=(8, 0))
        self.subheader_var = tk.StringVar()
        ttk.Label(right, textvariable=self.subheader_var,
                  foreground="#555555").pack(anchor=tk.W, padx=8)

        self.notebook = ttk.Notebook(right)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        self._build_smart_tab()
        self._build_partitions_tab()

        self.status_var = tk.StringVar()
        ttk.Label(right, textvariable=self.status_var,
                  foreground="#555555").pack(anchor=tk.W, padx=8, pady=(0, 6))

    def _build_smart_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text=_("SMART"))

        top = ttk.Frame(tab)
        top.pack(fill=tk.X, padx=6, pady=6)
        self.smart_status_var = tk.StringVar(value="-")
        self.smart_status_label = ttk.Label(
            top, textvariable=self.smart_status_var,
            font=("", 12, "bold"))
        self.smart_status_label.pack(side=tk.LEFT)

        self.root_button = ttk.Button(
            top, text=_("Read SMART Data with Root Privileges"),
            command=self._read_as_root)
        # wird nur bei Berechtigungsfehlern sichtbar

        self.smart_tree = ttk.Treeview(tab, columns=("value",),
                                       show="tree headings")
        self.smart_tree.heading("#0", text="")
        self.smart_tree.heading("value", text=_("Value"))
        self.smart_tree.column("#0", width=320, stretch=False)
        self.smart_tree.column("value", width=420, stretch=True)
        scroll = ttk.Scrollbar(tab, orient=tk.VERTICAL,
                               command=self.smart_tree.yview)
        self.smart_tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.smart_tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))

        self.smart_msg_var = tk.StringVar()
        ttk.Label(tab, textvariable=self.smart_msg_var,
                  foreground="#8a6d00").pack(anchor=tk.W, padx=6)

    def _build_partitions_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text=_("Partitions"))
        headers = render._headers()
        self.part_tree = ttk.Treeview(
            tab, columns=tuple(render._COLUMNS), show="headings")
        for index, col in enumerate(render._COLUMNS):
            self.part_tree.heading(col, text=headers[index])
            self.part_tree.column(col, width=110, stretch=(
                col in ("PARTITION", "MOUNTPOINT")))
        scroll = ttk.Scrollbar(tab, orient=tk.VERTICAL,
                               command=self.part_tree.yview)
        self.part_tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.part_tree.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        # Zeilenfarben nach Belegungsgrad
        self.part_tree.tag_configure("ok", foreground=_STATUS_COLORS[
            SMART_OK])
        self.part_tree.tag_configure("warn", foreground=_STATUS_COLORS[
            SMART_WARNING])
        self.part_tree.tag_configure("crit", foreground=_STATUS_COLORS[
            SMART_CRITICAL])

    # ------------------------------------------------------------------
    # Datenerhebung (Hintergrund-Thread)
    # ------------------------------------------------------------------
    def _collect_disks(self) -> tuple[list[Disk], str | None]:
        """Erfasst die Datenträger; liefert (Disks, Hinweistext).

        Nach Freigabe läuft die Erfassung über den Root-Helfer;
        scheitert er (abgelehnt, kein pkexec), wird ohne Root erfasst.
        """
        notice = None
        if self._use_priv and self._priv is not None:
            try:
                result = self._priv.scan()
            except privhelper.HelperError as exc:
                notice = str(exc)
            else:
                if result.error:
                    raise collect.CollectError(result.error)
                return result.disks, None
        disks = collect.lsblk_blockdevices()
        collect.add_usage(disks)
        smart.collect(disks)
        return disks, notice

    def _start_collection(self) -> None:
        self._set_loading(True)
        threading.Thread(target=self._collect_worker,
                         daemon=True).start()

    def _collect_worker(self) -> None:
        notice = None
        try:
            disks, notice = self._collect_disks()
            error = None
        except Exception as exc:  # lsblk/df-Ausfall o. ä.
            disks, error = [], exc
        self.root.after(0, lambda: self._on_collected(disks, error, notice))

    def _set_loading(self, loading: bool) -> None:
        state = tk.DISABLED if loading else tk.NORMAL
        self.disk_list.configure(state=state)
        self.refresh_button.configure(state=state)
        self.status_var.set(_("Loading...") if loading else "")

    def _on_collected(self, disks: list[Disk], error,
                      notice: str | None = None) -> None:
        self._set_loading(False)
        self.disks = disks
        self.disk_list.delete(0, tk.END)
        for disk in disks:
            self.disk_list.insert(tk.END, _disk_label(disk))
            color = _status_color(
                disk.smart.status if disk.smart else SMART_UNAVAILABLE)
            self.disk_list.itemconfig(tk.END, foreground=color)
        if error is not None:
            self.status_var.set(str(error))
        elif not disks:
            self.status_var.set(_("No disks found."))
        elif notice:
            self.status_var.set(notice)
        if self.disk_list.size():
            self.disk_list.selection_set(0)
            self._show_disk(0)
        else:
            self.header_var.set("")
            self.subheader_var.set("")

    def _refresh(self) -> None:
        self._start_collection()

    def _on_select(self, _event=None) -> None:
        selection = self.disk_list.curselection()
        if selection:
            self._show_disk(selection[0])

    # ------------------------------------------------------------------
    # Anzeige
    # ------------------------------------------------------------------
    def _show_disk(self, index: int) -> None:
        disk = self.disks[index]
        self.header_var.set(disk.model or _("Unknown drive"))
        size = format_bytes(disk.size)
        self.subheader_var.set(_("Device: {path}").format(path=disk.path)
                               + (f"   ·   " + _("Disk size: {size}")
                                  .format(size=size)
                                  if size != "-" else ""))
        self._show_smart(disk)
        self._show_partitions(disk)

    def _show_smart(self, disk: Disk) -> None:
        report = disk.smart
        for item in self.smart_tree.get_children():
            self.smart_tree.delete(item)
        self.root_button.pack_forget()
        self.smart_msg_var.set("")
        if report is None:
            self.smart_status_var.set("-")
            self.smart_status_label.configure(
                foreground=_STATUS_FALLBACK)
            return
        self.smart_status_var.set(_smart_status_text(report))
        self.smart_status_label.configure(
            foreground=_status_color(report.status))
        for label, value in _smart_rows(report):
            self.smart_tree.insert("", tk.END, text=label, values=(value,))
        if report.status == SMART_UNAVAILABLE and report.message:
            self.smart_msg_var.set(report.message)
        needs_root = any(
            disk.smart is not None
            and disk.smart.error_kind == ERR_PERMISSION
            for disk in self.disks)
        if needs_root and self._priv is not None:
            self.smart_msg_var.set(
                _("SMART data requires root privileges to read "
                  "all values."))
            self.root_button.pack(side=tk.LEFT, padx=(12, 0))

    def _show_partitions(self, disk: Disk) -> None:
        for item in self.part_tree.get_children():
            self.part_tree.delete(item)
        if not disk.partitions:
            self.part_tree.insert("", tk.END,
                                  values=(_("No partitions found"),)
                                  + ("-",) * (len(render._COLUMNS) - 1))
            return
        for part in disk.partitions:
            cells, percent = render._row_cells(part)
            tag = ("ok" if percent is not None and percent < 70
                   else "warn" if percent is not None and percent < 90
                   else "crit" if percent is not None else "")
            self.part_tree.insert("", tk.END, values=cells, tags=(tag,))

    # ------------------------------------------------------------------
    # Root-Zugriff über den Lesehelfer
    # ------------------------------------------------------------------
    def _read_as_root(self) -> None:
        """SMART erneut lesen, diesmal über den pkexec-Lesehelfer."""
        if self._priv is None:
            return
        self._use_priv = True
        self._priv.reset()
        self._refresh()

    def _on_close(self) -> None:
        if self._priv is not None:
            self._priv.close()
        self.root.destroy()


def main() -> int:
    """Startet die GUI (Hauptschleife)."""
    root = tk.Tk()
    DiskInfoApp(root)
    root.mainloop()
    return 0
