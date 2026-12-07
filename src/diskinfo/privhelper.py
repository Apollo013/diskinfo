"""Privilegierter SMART-Lesehelfer für die Desktop-Oberfläche.

SMART-ioctls (``/dev/nvme0``, ``/dev/sdX``) erfordern Root-Rechte. Statt
die komplette Qt-Oberfläche als root zu starten, startet die GUI beim
Programmstart einmalig diesen Helfer über ``pkexec`` (ein polkit-Dialog
fragt das Passwort ab). Der Helfer führt ausschließlich
``backend.scan_disks`` aus – also nur lesende Abfragen – und liefert das
Ergebnis über eine Pipe zurück. Die GUI selbst läuft weiter als normaler
Benutzer.

Protokoll (eine Anfrage pro Zeile auf stdin):
    ``scan <0|1> <sprache>``  – 0/1 = ``include_all``
Antwort auf stdout: 4 Byte Länge (big endian) + pickle(``ScanResult``).
EOF auf stdin beendet den Helfer.

Sicherheit: Der Root-Prozess deserialisiert nie Daten des Benutzers –
er akzeptiert nur die streng geprüfte Textzeile oben. Die GUI
deserialisiert nur die Datenklassen eines ``ScanResult`` (Positivliste).
"""

from __future__ import annotations

import io
import os
import pickle
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading

from .i18n import _

# Installationsort des Helfers im Debian-Paket (polkit-Policy verweist
# auf genau diesen Pfad).
HELPER_PATH = "/usr/libexec/diskinfo/diskinfo-smart-helper"

_HEADER = struct.Struct(">I")
_MAX_FRAME = 64 * 1024 * 1024
_REQUEST_RE = re.compile(r"scan ([01])(?: ([A-Za-z_@.:-]{0,64}))?")

# pkexec-Exitcodes (pkexec(1))
_PKEXEC_DISMISSED = 126
_PKEXEC_NOT_AUTHORIZED = 127


class HelperError(Exception):
    """Der privilegierte Helfer ist nicht verfügbar."""

    def __init__(self, message: str, denied: bool = False):
        super().__init__(message)
        self.denied = denied


# ----------------------------------------------------------------------
# Root-Seite
# ----------------------------------------------------------------------
def serve(stdin: io.BufferedReader, stdout: io.BufferedWriter) -> int:
    """Bearbeitet Anfragen bis EOF; gibt den Exitcode zurück."""
    from . import backend

    for raw in stdin:
        line = raw.decode("ascii", "replace").strip()
        match = _REQUEST_RE.fullmatch(line)
        if match is None:
            sys.stderr.write("diskinfo-smart-helper: invalid request\n")
            return 2
        include_all = match.group(1) == "1"
        language = match.group(2) or ""
        if language:
            os.environ["LANGUAGE"] = language
        else:
            os.environ.pop("LANGUAGE", None)
        data = pickle.dumps(backend.scan_disks(include_all), protocol=4)
        stdout.write(_HEADER.pack(len(data)) + data)
        stdout.flush()
    return 0


def main() -> int:
    """Einstiegspunkt des Helfers (läuft als root via pkexec)."""
    if os.geteuid() != 0:
        sys.stderr.write("diskinfo-smart-helper: must run as root\n")
        return 1
    # stdout gehört exklusiv dem Protokoll; versehentliche print()-
    # Ausgaben landen auf stderr statt den Datenstrom zu zerstören.
    out = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    sys.stdout = sys.stderr
    try:
        return serve(sys.stdin.buffer, out)
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 130


# ----------------------------------------------------------------------
# Benutzer-Seite (GUI)
# ----------------------------------------------------------------------
# Genau die Datenklassen, aus denen ein ScanResult besteht. Eine
# Freigabe des ganzen Pakets würde auch Funktionen wie
# ``diskinfo.collect._run`` (Befehlsausführung) zulassen.
_ALLOWED_CLASSES = frozenset({
    ("diskinfo.backend", "ScanResult"),
    ("diskinfo.model", "Disk"),
    ("diskinfo.model", "Partition"),
    ("diskinfo.model", "FsUsage"),
    ("diskinfo.smart.model", "SmartReport"),
    ("diskinfo.smart.model", "SmartEntry"),
    ("diskinfo.smart.model", "SmartTableRow"),
})


class _SafeUnpickler(pickle.Unpickler):
    """Erlaubt nur die Datenklassen eines ScanResult."""

    def find_class(self, module: str, name: str):
        if (module, name) in _ALLOWED_CLASSES:
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"forbidden class {module}.{name}")


def _running_installed() -> bool:
    return os.path.abspath(__file__).startswith("/usr/")


def helper_command() -> list[str] | None:
    """pkexec-Kommando für den Helfer; ``None`` ohne pkexec."""
    pkexec = shutil.which("pkexec")
    if pkexec is None:
        return None
    if _running_installed() and os.path.exists(HELPER_PATH):
        return [pkexec, HELPER_PATH]
    # Direktlauf aus dem Quellbaum: pkexec leert die Umgebung, daher
    # den Paketpfad explizit über env weitergeben.
    src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [pkexec, "/usr/bin/env", f"PYTHONPATH={src}",
            sys.executable, "-m", "diskinfo.privhelper"]


class PrivilegedScanner:
    """Hält den per pkexec gestarteten Helfer und fragt ihn ab.

    Das Passwort wird nur beim ersten ``scan`` abgefragt; danach bleibt
    der Helfer bis ``close`` aktiv. Nach einer Ablehnung wird nicht
    erneut gefragt, bis ``reset`` aufgerufen wird (Menüaktion).
    """

    def __init__(self, command: list[str] | None = None) -> None:
        self._command = command if command is not None else helper_command()
        self._proc: subprocess.Popen | None = None
        self._stderr = None
        self._lock = threading.Lock()
        self.denied = False

    @property
    def available(self) -> bool:
        return self._command is not None

    @property
    def authorized(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def reset(self) -> None:
        self.denied = False

    def _start(self) -> None:
        if self._command is None:
            raise HelperError(_(
                "pkexec was not found (package 'pkexec'); SMART data "
                "that requires root is unavailable."), denied=True)
        self._stderr = tempfile.TemporaryFile()
        self._proc = subprocess.Popen(
            self._command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self._stderr, close_fds=True)

    def _release(self, proc: subprocess.Popen | None) -> str:
        """Schließt Pipes und stderr-Puffer; liefert stderr-Ende."""
        for stream in (proc.stdin, proc.stdout) if proc else ():
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        detail = ""
        if self._stderr is not None:
            self._stderr.seek(0)
            detail = self._stderr.read()[-500:].decode(
                "utf-8", "replace").strip()
            self._stderr.close()
            self._stderr = None
        return detail

    def _fail(self) -> HelperError:
        proc, self._proc = self._proc, None
        rc = None
        if proc is not None:
            try:
                rc = proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                rc = proc.wait()
        detail = self._release(proc)
        if rc in (_PKEXEC_DISMISSED, _PKEXEC_NOT_AUTHORIZED):
            self.denied = True
            return HelperError(_(
                "Root authorization was cancelled or denied; SMART data "
                "that requires root is unavailable."), denied=True)
        return HelperError(_(
            "The privileged SMART helper stopped unexpectedly: "
            "{detail}").format(detail=detail or f"exit {rc}"))

    def _read_exact(self, size: int) -> bytes:
        assert self._proc is not None and self._proc.stdout is not None
        data = b""
        while len(data) < size:
            chunk = self._proc.stdout.read(size - len(data))
            if not chunk:
                raise EOFError
            data += chunk
        return data

    def scan(self, include_all: bool = False):
        """Fordert einen vollständigen Scan als root an.

        Blockiert (Worker-Thread!) bis zur Antwort bzw. bis der
        Benutzer den polkit-Dialog beantwortet hat.
        """
        with self._lock:
            if self.denied:
                raise HelperError(_(
                    "Root authorization was cancelled or denied; SMART "
                    "data that requires root is unavailable."),
                    denied=True)
            if not self.authorized:
                self._start()
            assert self._proc is not None and self._proc.stdin is not None
            language = os.environ.get("LANGUAGE", "").split(":")[0]
            if not re.fullmatch(r"[A-Za-z_@.:-]{0,64}", language):
                language = ""
            request = f"scan {1 if include_all else 0} {language}\n"
            try:
                self._proc.stdin.write(request.encode("ascii"))
                self._proc.stdin.flush()
                (size,) = _HEADER.unpack(self._read_exact(_HEADER.size))
                if size > _MAX_FRAME:
                    raise EOFError
                payload = self._read_exact(size)
            except (BrokenPipeError, EOFError, OSError):
                raise self._fail() from None
            return _SafeUnpickler(io.BytesIO(payload)).load()

    def close(self) -> None:
        """Beendet den Helfer (EOF auf stdin)."""
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            # Wartet pkexec noch auf das Passwort, läuft es mit der
            # realen UID des Benutzers und darf beendet werden; den
            # bereits laufenden Root-Helfer beendet das EOF oben.
            try:
                proc.kill()
                proc.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self._release(proc)


if __name__ == "__main__":
    sys.exit(main())
