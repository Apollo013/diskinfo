"""Hauptfenster der diskinfo-Desktop-Anwendung.

Aufbau (CrystalDiskInfo-Orientierung):
- Menüleiste (File/Edit/Function/Theme/Disk/Help/Language)
- Bereich B: horizontale Disk-Kacheln (tiles.py)
- Bereich C: Modellname, Kapazität, 3 Detailspalten (details.py)
- Bereich D: SMART-Attribut-Tabelle (smartview.py)

Die Datenerfassung läuft in ScanWorkern (worker.py) über
backend.scan_disks; die GUI wird nie blockiert.
"""

from __future__ import annotations

import os
import sys

from .. import __version__, backend, privhelper
from ..i18n import _
from ..smart.model import ERR_PERMISSION
from . import config as config_mod
from . import theme, worker
from .details import DetailsPanel
from .qtapi import QtCore, QtGui, QtWidgets
from .smartview import SmartTable
from .tiles import DiskTileBar

# Versandte Sprachen (Sprachcode -> Eigenname für das Language-Menü)
_LANGUAGES = [
    ("de", "Deutsch"), ("en", "English"), ("es", "Español"),
    ("fr", "Français"), ("it", "Italiano"), ("ja", "日本語"),
    ("nl", "Nederlands"), ("pl", "Polski"), ("pt", "Português"),
    ("ru", "Русский"), ("zh_CN", "简体中文"),
]

_INTERVAL_LABELS = {
    10_000: "10 s", 30_000: "30 s", 60_000: "60 s", 300_000: "5 min",
}


class MainWindow(QtWidgets.QMainWindow):
    """Hauptfenster mit allen vier Bereichen."""

    def __init__(self, app: QtWidgets.QApplication,
                 privileged: bool = True) -> None:
        super().__init__()
        self._app = app
        self._config = config_mod.Config()
        self._scan: backend.ScanResult | None = None
        self._views: dict[str, backend.DeviceView] = {}
        self._worker: worker.ScanWorker | None = None
        self._selected_disk: str | None = self._config.selected_disk() \
            or None
        self._last_interval = self._config.interval_index()
        # SMART braucht Root: als Benutzer wird beim ersten Scan einmalig
        # der Lesehelfer per pkexec gestartet (polkit-Passwortdialog).
        self._priv: privhelper.PrivilegedScanner | None = (
            privhelper.PrivilegedScanner()
            if privileged and os.geteuid() != 0 else None)

        self.setWindowTitle("diskinfo")
        self.resize(1100, 760)
        self._config.restore_geometry(self)

        self._build_menu()
        self._build_central()
        self._build_statusbar()

        # Auto-Refresh-Timer (nur bei numerischem Intervall aktiv)
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh_all)

        self._apply_interval(self._config.interval_index())
        theme.apply_theme(app, self._config.theme())
        self._start_scan()

    # ==================================================================
    # Aufbau
    # ==================================================================
    def _build_menu(self) -> None:
        menubar = self.menuBar()

        # File ---------------------------------------------------------
        file_menu = menubar.addMenu(_("&File"))
        quit_action = QtGui.QAction(_("&Quit"), self)
        quit_action.setShortcut("Ctrl+Q")
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)
        file_menu.addSeparator()
        settings_action = QtGui.QAction(_("&Settings..."), self)
        settings_action.triggered.connect(self._open_settings)
        file_menu.addAction(settings_action)
        export_action = QtGui.QAction(
            _("Export Diagnostic Report..."), self)
        export_action.triggered.connect(self._export_report)
        file_menu.addAction(export_action)

        # Edit ---------------------------------------------------------
        edit_menu = menubar.addMenu(_("&Edit"))
        copy_info = QtGui.QAction(_("Copy Device Information"), self)
        copy_info.setShortcut("Ctrl+C")
        copy_info.triggered.connect(self._copy_device_info)
        edit_menu.addAction(copy_info)
        copy_smart = QtGui.QAction(_("Copy SMART Values"), self)
        copy_smart.triggered.connect(self._copy_smart_values)
        edit_menu.addAction(copy_smart)

        # Function ------------------------------------------------------
        func_menu = menubar.addMenu(_("&Function"))
        self.refresh_action = QtGui.QAction(
            _("Refresh All Disks"), self)
        self.refresh_action.setShortcut("F5")
        self.refresh_action.triggered.connect(self.refresh_all)
        func_menu.addAction(self.refresh_action)
        func_menu.addSeparator()
        self.auto_action = QtGui.QAction(
            _("Automatic Refresh"), self)
        self.auto_action.setCheckable(True)
        self.auto_action.toggled.connect(self._on_auto_toggled)
        func_menu.addAction(self.auto_action)
        self.interval_menu = func_menu.addMenu(
            _("Refresh Interval"))
        self._interval_actions: dict[int, QtGui.QAction] = {}
        for index, ms in enumerate(config_mod.INTERVALS_MS):
            action = QtGui.QAction(_INTERVAL_LABELS.get(ms, str(ms)),
                                   self)
            action.setCheckable(True)
            action.triggered.connect(
                lambda _checked=False, i=index: self._set_interval(i))
            self.interval_menu.addAction(action)
            self._interval_actions[index] = action
        manual_action = QtGui.QAction(_("Manual"), self)
        manual_action.setCheckable(True)
        manual_action.setChecked(
            self._config.interval_index() == config_mod.INTERVAL_MANUAL)
        manual_action.triggered.connect(
            lambda _checked=False: self._set_interval(
                config_mod.INTERVAL_MANUAL))
        self.interval_menu.addAction(manual_action)
        self._interval_actions[config_mod.INTERVAL_MANUAL] = manual_action

        # Theme ----------------------------------------------------------
        theme_menu = menubar.addMenu(_("&Theme"))
        self.theme_actions: dict[str, QtGui.QAction] = {}
        for name, label in (("dark", _("Dark Theme")),
                            ("light", _("Light Theme"))):
            action = QtGui.QAction(label, self)
            action.setCheckable(True)
            action.setChecked(self._config.theme() == name)
            action.triggered.connect(
                lambda _checked=False, t=name: self._set_theme(t))
            theme_menu.addAction(action)
            self.theme_actions[name] = action

        # Disk ------------------------------------------------------------
        disk_menu = menubar.addMenu(_("&Disk"))
        self.disk_select_menu = disk_menu.addMenu(
            _("Select Disk"))
        refresh_disks = QtGui.QAction(
            _("Refresh Disk List"), self)
        refresh_disks.triggered.connect(self.refresh_all)
        disk_menu.addAction(refresh_disks)
        disk_menu.addSeparator()
        self.root_action = QtGui.QAction(
            _("Read SMART Data with Root Privileges"), self)
        self.root_action.triggered.connect(self._retry_root)
        self.root_action.setVisible(False)
        disk_menu.addAction(self.root_action)

        # Help -------------------------------------------------------------
        help_menu = menubar.addMenu(_("&Help"))
        help_action = QtGui.QAction(_("&Help"), self)
        help_action.setShortcut("F1")
        help_action.triggered.connect(self._show_help)
        help_menu.addAction(help_action)
        about_action = QtGui.QAction(_("&About"), self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

        # Language -----------------------------------------------------------
        lang_menu = menubar.addMenu(_("&Language"))
        current = self._config.language() or os.environ.get(
            "LANGUAGE", "").split(":")[0].split(".")[0]
        for code, native in _LANGUAGES:
            action = QtGui.QAction(native, self)
            action.setCheckable(True)
            action.setChecked(current == code)
            action.triggered.connect(
                lambda _checked=False, c=code: self._set_language(c))
            lang_menu.addAction(action)

    def _build_central(self) -> None:
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        layout = QtWidgets.QVBoxLayout(central)
        layout.setContentsMargins(6, 6, 6, 4)
        layout.setSpacing(6)

        # Bereich B: Disk-Kacheln
        self.tile_bar = DiskTileBar()
        self.tile_bar.disk_selected.connect(self._on_disk_selected)
        layout.addWidget(self.tile_bar)

        # SMART-Hinweiszeile (Fehler/Root-Hinweis)
        self.smart_msg = QtWidgets.QLabel("")
        self.smart_msg.setObjectName("SmartHint")
        self.smart_msg.setWordWrap(True)
        self.smart_msg.setVisible(False)
        layout.addWidget(self.smart_msg)

        # Vertikaler Splitter: Details oben, SMART-Tabelle unten
        self.splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self.details = DetailsPanel()
        self.smart_table = SmartTable()
        self.splitter.addWidget(self.details)
        self.splitter.addWidget(self.smart_table)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 3)
        layout.addWidget(self.splitter, 1)

    def _build_statusbar(self) -> None:
        self.statusBar().showMessage(_("Ready"))

    # ==================================================================
    # Datenerfassung
    # ==================================================================
    def _start_scan(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        priv = self._priv
        if priv is not None and priv.available and not priv.authorized \
                and not priv.denied:
            self.statusBar().showMessage(
                _("Waiting for administrator authorization..."))
        else:
            self.statusBar().showMessage(_("Loading..."))
        # Parent = Fenster: das C++-Objekt lebt, bis Qt es per
        # deleteLater() freigibt – ohne Parent würde der Python-GC den
        # QThread bei ``self._worker = None`` evtl. noch laufend zerstören
        # („QThread: Destroyed while thread is still running" -> Abort).
        self._worker = worker.ScanWorker(self._run_scan, parent=self)
        self._worker.scan_done.connect(self._on_scan_done)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()

    def _run_scan(self) -> backend.ScanResult:
        """Scan im Worker-Thread: als root direkt, sonst über den Helfer.

        Ist der Helfer nicht verfügbar (abgelehnt, kein pkexec), wird
        ohne Root gescannt – Laufwerke und Partitionen erscheinen dann
        trotzdem, nur SMART fehlt (mit Hinweis).
        """
        if self._priv is None:
            return backend.scan_disks()
        try:
            return self._priv.scan()
        except privhelper.HelperError as exc:
            result = backend.scan_disks()
            result.warnings.insert(0, str(exc))
            return result

    def refresh_all(self) -> None:
        self._start_scan()

    def _on_worker_finished(self) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
        self._worker = None

    def _on_scan_done(self, result: backend.ScanResult) -> None:
        self._scan = result
        # Views für alle Disks bauen
        self._views = {d.disk.name: d
                       for d in (backend.device_view(disk)
                                 for disk in result.disks)}
        views = list(self._views.values())
        prev_selected = self._selected_disk
        self.tile_bar.set_disks(views)
        self._rebuild_disk_menu(views)

        # Auswahl: vorherige Kachel, sonst erste
        names = [v.disk.name for v in views]
        if prev_selected in names:
            self.tile_bar.select_disk(prev_selected, emit=False)
            self._selected_disk = prev_selected
            self._show_disk(prev_selected)
        elif names:
            self.tile_bar.select_disk(names[0], emit=False)
            self._selected_disk = names[0]
            self._show_disk(names[0])
        else:
            self._selected_disk = None
            self.details.clear()
            self.smart_table.set_report(None)

        # Statusmeldungen
        if result.error:
            self.statusBar().showMessage(result.error)
        elif result.warnings:
            self.statusBar().showMessage(
                "; ".join(result.warnings[:3]))
        else:
            self.statusBar().showMessage(_("Ready"))

        # Timer für nächstes Auto-Refresh
        self._arm_timer()

    def _arm_timer(self) -> None:
        idx = self._config.interval_index()
        if idx == config_mod.INTERVAL_MANUAL:
            self._timer.stop()
            return
        ms = config_mod.INTERVALS_MS[idx]
        self._timer.start(ms)

    # ==================================================================
    # Anzeige
    # ==================================================================
    def _on_disk_selected(self, name: str) -> None:
        self._selected_disk = name
        self._config.set_selected_disk(name)
        self._show_disk(name)

    def _show_disk(self, name: str) -> None:
        view = self._views.get(name)
        if view is None:
            return
        self.details.set_view(view)
        self.smart_table.set_report(view.disk.smart)
        # SMART-Fehlerhinweis
        if view.smart_error:
            self.smart_msg.setText(view.smart_error)
            self.smart_msg.setVisible(True)
        else:
            self.smart_msg.setText("")
            self.smart_msg.setVisible(False)
        # Root-Button nur bei Berechtigungsfehlern
        has_perm_error = any(
            v.disk.smart is not None
            and v.disk.smart.error_kind == ERR_PERMISSION
            for v in self._views.values())
        self.root_action.setVisible(has_perm_error
                                    and self._priv is not None)

    def _rebuild_disk_menu(self, views) -> None:
        self.disk_select_menu.clear()
        for view in views:
            action = QtGui.QAction(view.disk.name, self)
            action.setCheckable(True)
            action.setChecked(view.disk.name == self._selected_disk)
            action.triggered.connect(
                lambda _c=False, n=view.disk.name:
                self.tile_bar.select_disk(n))
            self.disk_select_menu.addAction(action)

    # ==================================================================
    # Aktionen
    # ==================================================================
    def _set_interval(self, index: int) -> None:
        self._config.set_interval_index(index)
        if index != config_mod.INTERVAL_MANUAL:
            self._last_interval = index
        self._apply_interval(index)
        self._arm_timer()

    def _apply_interval(self, index: int) -> None:
        for i, action in self._interval_actions.items():
            action.setChecked(i == index)
        # Haken bei „Automatische Aktualisierung" synchron halten, ohne
        # _on_auto_toggled erneut auszulösen
        blocked = self.auto_action.blockSignals(True)
        self.auto_action.setChecked(index != config_mod.INTERVAL_MANUAL)
        self.auto_action.blockSignals(blocked)

    def _on_auto_toggled(self, checked: bool) -> None:
        if checked:
            idx = self._config.interval_index()
            if idx == config_mod.INTERVAL_MANUAL:
                idx = (self._last_interval
                       if self._last_interval
                       != config_mod.INTERVAL_MANUAL else 1)
                self._set_interval(idx)
            self._arm_timer()
        else:
            self._set_interval(config_mod.INTERVAL_MANUAL)

    def _set_theme(self, name: str) -> None:
        self._config.set_theme(name)
        for key, action in self.theme_actions.items():
            action.setChecked(key == name)
        theme.apply_theme(self._app, name)
        # Auslastungsfarben der Partitionstabelle neu berechnen
        if self._selected_disk is not None:
            self._show_disk(self._selected_disk)

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self._config, self)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            dialog.apply(self)

    def _export_report(self) -> None:
        if self._selected_disk is None:
            self.statusBar().showMessage(_("No disk selected."))
            return
        path, _flt = QtWidgets.QFileDialog.getSaveFileName(
            self, _("Export Diagnostic Report"),
            f"diskinfo-{self._selected_disk}.txt",
            "Text (*.txt);;All files (*)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self._report_text())
            self.statusBar().showMessage(
                _("Report exported to {path}").format(path=path))
        except OSError as exc:
            QtWidgets.QMessageBox.warning(
                self, _("Export failed"), str(exc))

    def _report_text(self) -> str:
        view = self._views.get(self._selected_disk or "")
        if view is None:
            return ""
        lines = [f"diskinfo {__version__} — {view.disk.model or ''}",
                 f"Device: {view.disk.path}", ""]
        tech = view.tech
        for label, key in (("Firmware", "firmware"),
                           ("Serial Number", "serial_number"),
                           ("Interface", "interface"),
                           ("Transfer Mode", "transfer_mode"),
                           ("Standard", "standard")):
            lines.append(f"{label}: {tech.get(key) or '-'}")
        lines.append("")
        lines.append(view.health_text)
        if view.disk.smart is not None:
            lines.append("")
            lines.append("SMART:")
            for row in view.disk.smart.table:
                lines.append(
                    f"  {row.attr_id} {row.name}: {row.value} "
                    f"(raw {row.raw})")
        return "\n".join(lines) + "\n"

    def _copy_device_info(self) -> None:
        text = self._report_text()
        if text:
            self._app.clipboard().setText(text)
            self.statusBar().showMessage(_("Information copied."))

    def _copy_smart_values(self) -> None:
        view = self._views.get(self._selected_disk or "")
        if view is None or view.disk.smart is None:
            self.statusBar().showMessage(_("No SMART data available."))
            return
        lines = [f"SMART ({view.disk.smart.protocol}): "
                 f"{view.health_text}", ""]
        for entry in view.disk.smart.entries:
            value = entry.value
            if entry.note:
                value = f"{value} ({entry.note})"
            lines.append(f"{entry.key}: {value}")
        self._app.clipboard().setText("\n".join(lines))
        self.statusBar().showMessage(_("SMART values copied."))

    def _set_language(self, code: str) -> None:
        self._config.set_language(code)
        os.environ["LANGUAGE"] = code
        self._config.save_geometry(self)
        if self._priv is not None:
            self._priv.close()
        # Neustart nötig: gettext-Kataloge werden beim Start geladen
        try:
            os.execv(sys.executable,
                     [sys.executable, "-m", "diskinfo", "--gui"])
        except OSError as exc:
            self.statusBar().showMessage(str(exc))

    def _retry_root(self) -> None:
        """Erneuter Versuch, SMART mit Root-Rechten zu lesen."""
        if self._priv is not None:
            self._priv.reset()
        self.refresh_all()

    def _show_help(self) -> None:
        QtWidgets.QMessageBox.information(
            self, _("diskinfo Help"),
            _("diskinfo shows physical disks, partitions and SMART "
              "health data.\n\n"
              "F5 refreshes all disks. The SMART table shows every "
              "attribute reported by the drive; double-click an "
              "attribute for an explanation.\n\n"
              "All SMART access is read-only."))

    def _show_about(self) -> None:
        QtWidgets.QMessageBox.about(
            self, _("About diskinfo"),
            _("diskinfo {version}\n\n"
              "Disk and partition overview with SMART health "
              "diagnosis.\n"
              "Licensed under GPL-3.0-or-later.").format(
                  version=__version__))

    # ==================================================================
    # Fenster-Events
    # ==================================================================
    def closeEvent(self, event) -> None:
        self._config.save_geometry(self)
        self._timer.stop()
        # Helfer zuerst beenden: ein im Passwortdialog wartender Worker
        # erhält dadurch EOF und endet.
        if self._priv is not None:
            self._priv.close()
        # Laufenden ScanWorker sauber beenden: Signale trennen, dann
        # auf Thread-Ende warten (SMART-Scans sind schnell).
        if self._worker is not None:
            try:
                self._worker.scan_done.disconnect()
                self._worker.finished.disconnect()
            except (TypeError, RuntimeError):
                pass
            if self._worker.isRunning() and not self._worker.wait(15000):
                # Thread hängt (z. B. blockierender ioctl): Prozess
                # hart beenden statt den laufenden QThread zu zerstören.
                os._exit(0)
        super().closeEvent(event)


class SettingsDialog(QtWidgets.QDialog):
    """Einstellungsdialog: Aktualisierungsintervall + Theme."""

    def __init__(self, config: config_mod.Config, parent=None) -> None:
        super().__init__(parent)
        self._config = config
        self.setWindowTitle(_("Settings"))
        layout = QtWidgets.QFormLayout(self)

        self.interval_combo = QtWidgets.QComboBox()
        idx = config.interval_index()
        options = list(config_mod.INTERVALS_MS) + [
            config_mod.INTERVAL_MANUAL]
        for i, ms in enumerate(options):
            label = _INTERVAL_LABELS.get(ms, _("Manual"))
            self.interval_combo.addItem(label, ms)
        current_ms = (config_mod.INTERVALS_MS[idx]
                      if idx != config_mod.INTERVAL_MANUAL
                      else config_mod.INTERVAL_MANUAL)
        pos = options.index(current_ms) if current_ms in options else 0
        self.interval_combo.setCurrentIndex(pos)
        layout.addRow(_("Refresh interval"), self.interval_combo)

        self.theme_combo = QtWidgets.QComboBox()
        self.theme_combo.addItem(_("Dark Theme"), "dark")
        self.theme_combo.addItem(_("Light Theme"), "light")
        self.theme_combo.setCurrentIndex(
            0 if config.theme() == "dark" else 1)
        layout.addRow(_("Theme"), self.theme_combo)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def apply(self, window: MainWindow) -> None:
        ms = self.interval_combo.currentData()
        index = (config_mod.INTERVALS_MS.index(ms)
                 if ms in config_mod.INTERVALS_MS
                 else config_mod.INTERVAL_MANUAL)
        window._set_interval(index)
        window._set_theme(self.theme_combo.currentData())
