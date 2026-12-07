# diskinfo

`diskinfo` ist ein kleines Programm, das physische Festplatten
erkennt und darunter deren Partitionen übersichtlich auflistet –
inklusive Größe, belegtem und freiem Speicher, prozentualer Belegung,
Dateisystem-Label und Mountpoints. Es funktioniert ohne Root-Rechte
und ist als Kommandozeilenprogramm (`diskinfo`) ebenso verfügbar
wie mit grafischer Oberfläche (`diskinfo --gui` oder `diskinfo-gui`).

Zusätzlich zeigt `diskinfo` unter jedem Datenträger den SMART-Status
(Gesundheit, Temperatur, Lebensdauer, Fehlerzähler), soweit er ohne
Root-Rechte lesbar ist. Die SMART-Abfrage erfolgt über eigene
Kernel-Schnittstellen (NVMe-Admin-Commands, ATA-Taskfile-ioctls) –
`smartmontools` wird nicht benötigt und es finden ausschließlich
lesende Kommandos statt.

Zielsysteme: Debian 13 (Trixie) und Linux Mint 22.x
(Ubuntu 24.04 / Noble als Basis).

## Beispielausgabe

```text
DISKINFO - Festplattenübersicht
================================================================================

Samsung SSD 990 PRO 2TB
Gerät: /dev/nvme0n1
Festplattengröße: 1.8 TiB

  PARTITION       GESAMT      BELEGT      FREI        BELEGUNG  LABEL       MOUNTPOINT
  nvme0n1p1       781.3 GiB   374.0 GiB   407.3 GiB   48%       Windows     /media/user/Windows
  nvme0n1p3       495.8 GiB   253.5 GiB   242.3 GiB   51%       home        /media/user/home
  nvme0n1p5       585.9 GiB   397.0 GiB   152.2 GiB   68%       -           /

--------------------------------------------------------------------------------

WD_BLACK SN850X 2000GB
Gerät: /dev/nvme1n1
Festplattengröße: 1.8 TiB

  PARTITION       GESAMT      BELEGT      FREI        BELEGUNG  LABEL       MOUNTPOINT
  nvme1n1p1       512 MiB     -           -           -         -           /boot/efi
  nvme1n1p2       1.3 TiB     1.1 TiB     238 GiB     82%       Data        /media/user/Data
  nvme1n1p4       558.3 GiB   -           -           -         -           NICHT EINGEHÄNGT

================================================================================
```

## Voraussetzungen

- Debian 13 (Trixie) oder Linux Mint 22.x
- `python3` (nur Standardbibliothek, keine externen Python-Pakete)
- `util-linux` (für `lsblk`)
- `coreutils` (für `df`)
- `python3-pyqt6` (grafische Oberfläche; vom Debian-Paket als
  Empfehlung mitinstalliert)
- `pkexec` (polkit; Passwortdialog für SMART-Daten in der GUI; als
  Empfehlung mitinstalliert)
- `python3-tk` (optional, nur für die schlanke `--gui-tk`-Oberfläche)

`python3`, `util-linux` und `coreutils` sind harte Abhängigkeiten;
die Empfehlungen installiert `apt` standardmäßig mit.

## Installation

Aus dem Quellbaum das Paket bauen:

```bash
./build-deb.sh
```

Dadurch entsteht `dist/diskinfo_<version>_all.deb` – die Version wird
bei jedem Build automatisch um den Patch-Teil erhöht
(`src/diskinfo/__init__.py` ist die einzige Versionsquelle).
Installieren:

```bash
sudo apt install ./dist/diskinfo_<version>_all.deb
```

Das Installationsprogramm verändert keine bestehenden
Systemkonfigurationen. Deinstallation:

```bash
sudo apt remove diskinfo
```

## Verwendung

```text
diskinfo [OPTIONEN]
```

| Option            | Beschreibung                                                        |
|-------------------|---------------------------------------------------------------------|
| `--no-color`      | Farben deaktivieren                                                 |
| `--json`          | Vollständige Datenträger- und Partitionsdaten als JSON ausgeben     |
| `--all`           | Auch Loop-Geräte, optische Laufwerke und sonstige virtuelle Geräte  |
|                   | anzeigen                                                            |
| `--device GERÄT`  | Nur einen bestimmten Datenträger anzeigen, z. B. `/dev/nvme0n1`    |
|                   | (Kurzname `nvme0n1` funktioniert ebenfalls)                          |
| `--smart`         | Vollständige SMART-Daten anfordern; fragt bei Bedarf das           |
|                   | Root-Passwort über `sudo` ab (SATA/ATA benötigt i. d. R. Root)      |
| `--gui`           | Grafische Oberfläche öffnen (Qt6; alternativ das Kommando          |
|                   | `diskinfo-gui`)                                                    |
| `--gui-tk`        | Einfache tkinter-Oberfläche öffnen (Fallback ohne Qt)              |
| `--help`          | Hilfe anzeigen                                                      |
| `--version`       | Versionsnummer anzeigen                                             |

Ohne Argumente werden alle erkannten physischen Datenträger mit ihren
Partitionen aufgelistet. Unter jedem Datenträger erscheint zusätzlich
ein SMART-Block (Status `OK`, `WARNING`, `CRITICAL` oder
`NOT AVAILABLE` samt Begründung), sofern die SMART-Daten lesbar sind.
Farben werden nur bei einem interaktiven Terminal ausgegeben; die
Belegung wird bei Werten unter 70 % grün, unter 90 % gelb und ab
90 % rot markiert.

## Grafische Oberfläche

`diskinfo --gui` bzw. `diskinfo-gui` öffnet eine Qt6-basierte
Desktop-Anwendung (PySide6 oder PyQt6), die auf CrystalDiskInfo
ausgerichtet ist und denselben Datenumfang wie die Kommandozeile
zeigt:

- **Menüleiste** mit Date, Bearbeiten, Funktion, Design, Laufwerk,
  Hilfe und Sprache (10 Sprachen).
- **Laufwerk-Kacheln**: eine anklickbare Kachel pro physischem
  Datenträger mit Statusfarbe (blau = gut, gelb = Vorsicht,
  rot = schlecht, grau = unbekannt), Temperatur und Modell –
  horizontal scrollbar bei vielen Laufwerken.
- **Detailbereich** in drei Spalten: Gesundheitszustand mit
  Restlebensdauer in Prozent und Temperatur, technische Daten
  (Firmware, Seriennummer, Schnittstelle, WWN, Partitionen,
  Mountpoints, Standard, Features) und Betriebsinformationen
  (Host-Lese-/Schreibvorgänge, Drehzahl, Power-Cycles,
  Betriebsstunden).
- **SMART-Tabelle**: alle ATA-Attribute bzw. NVMe-Log-Felder mit
  Statusfarbe, interpretiertem Wert, Original-Rohwert und
  Doppelklick-Erklärung. Sortierbar und spaltenverstellbar.

Die Datenerfassung läuft in Hintergrund-Threads und blockiert die
Oberfläche nicht. Die automatische Aktualisierung ist per Menü
aktivierbar (10 s, 30 s, 60 s, 5 min oder manuell); Fenstergröße
und zuletzt gewählter Datenträger werden gespeichert. Diagnosebericht
und Zwischenablage-Aktionen stehen über das Menü zur Verfügung.

### SMART-Daten und Root-Rechte

SMART-Abfragen benötigen unter Linux Root-Rechte. Die GUI selbst läuft
bewusst als normaler Benutzer; beim Start fragt ein
polkit-Passwortdialog (`pkexec`) einmalig nach dem
Administratorpasswort und startet den kleinen, nur lesenden Helfer
`/usr/libexec/diskinfo/diskinfo-smart-helper`. Er bleibt bis zum
Schließen des Fensters aktiv, sodass auch die automatische
Aktualisierung kein weiteres Passwort braucht. Die polkit-Aktion
heißt `org.diskinfo.smart-helper`.

Wird der Dialog abgebrochen, zeigt die GUI Laufwerke, Partitionen und
Belegung trotzdem an; SMART-Werte fehlen dann mit Hinweis. Über
**Laufwerk → SMART-Daten mit Root-Rechten lesen** lässt sich die
Abfrage jederzeit wiederholen. Wird die GUI direkt als root gestartet,
entfällt der Helfer. Alle SMART-Zugriffe sind ausschließlich lesend.

Voraussetzung ist eine Qt6-Bindung: `PySide6` (bevorzugt, z. B. via
pip) oder `PyQt6` (Debian-Paket `python3-pyqt6`, standardmäßig über
`Recommends` installiert). Ohne Qt erscheint eine Fehlermeldung und
die Kommandozeilenversion bleibt nutzbar; `--gui-tk` öffnet eine
schlanke tkinter-Alternative (Debian-Paket `python3-tk`).

## SMART-Status

`diskinfo` enthält eine eigene SMART-Engine (`src/diskinfo/smart/`),
die direkt über Kernel-ioctls kommuniziert:

- **NVMe**: Admin-Commands `Identify` und `Get Log Page`
  (SMART/Health Information) über `NVME_IOCTL_ADMIN_CMD`. Neben den
  Vitalwerten (Spare, Verschleiß, Temperatur, Fehlerzähler) werden
  auch Host-Lese-/Schreibbefehle, die Controller-Auslastungszeit,
  Temperatur-Überschreitungszeiten, bis zu acht zusätzliche
  Temperatursensoren und die Thermischen-Management-Werte ausgegeben.
- **ATA/SATA**: `SMART READ DATA`, `SMART READ THRESHOLDS`,
  `SMART RETURN STATUS` und `IDENTIFY DEVICE` über
  `HDIO_DRIVE_CMD`/`HDIO_DRIVE_TASK`. Neben den vitalen SMART-
  Attributen (u. a. umverlegte/pending/unkorrigierbare Sektoren,
  Betriebsstunden, Temperatur, Host-Schreib-/Lesevolumen und
  herstellerspezifischer Verschleiß) werden Seriennummer,
  Firmware-Revision, ATA-Version, SATA-Übertragungsrate,
  logische Sektorgröße, Drehzahl bzw. SSD-Kennzeichnung, Formfaktor
  sowie Feature-Flags (LBA48, NCQ, TRIM, NV-Cache, Device Sleep,
  ATA-Streaming, GPL, AAM, APM) ausgegeben. Die Sektor-Heuristiken
  (umverlegte/pending/unkorrigierbare Sektoren) werden nur bei
  Nicht-SSD ausgewertet, da SSDs diese Rohwerte als Platzhalter
  melden. Die Restlebensdauer wird bei bekannten
  Hersteller-Kodierungen (z. B. WD/SanDisk Attribut 0xE6)
  in Prozent berechnet. Alle vom Laufwerk gemeldeten
  SMART-Attribute erscheinen zusätzlich im generischen
  Dump (`Attribut 0xNN`).

Es werden ausschließlich lesende Kommandos aus einer im Code
technisch durchgesetzten Positivliste gesendet – keine Schreibzugriffe,
keine Selbsttests, keine Änderungen an Laufwerkseinstellungen.
`smartmontools`/`smartctl` wird nicht verwendet und es gibt keine
externen Python-Abhängigkeiten.

SMART-Daten für NVMe-Laufwerke sind oft auch ohne Root lesbar
(Gerätegruppe `disk`); SATA-/ATA-Abfragen erfordern i. d. R.
`CAP_SYS_RAWIO` (Root). Ohne ausreichende Rechte zeigt `diskinfo`
einen Hinweis; `diskinfo --smart` startet das Programm über `sudo`
neu, sodass sudo selbst nach dem Passwort fragt. Schlägt die
Authentifizierung fehl oder wird abgebrochen, erscheint weiterhin
die normale Ausgabe mit den verfügbaren SMART-Daten.

## RAID, LVM und verschlüsselte Partitionen

Liegt auf einer Partition ein md-RAID, ein LVM-Volume oder ein
LUKS-Container, werden diese Ebenen nicht als eigene Partitionen
aufgeführt. Ihre Mountpoints erscheinen stattdessen bei der
darunterliegenden physischen Partition (z. B. `sda2` → `/` über LVM);
bei einem RAID1 zeigen beide Mitgliedsplatten denselben Mountpoint.
Liegen mehrere eingehängte Volumes auf einer Partition, beziehen sich
`BELEGT`, `FREI` und `BELEGUNG` auf den ersten Mountpoint.

## Hinweise zu nicht eingehängten Partitionen

Partitionen ohne Mountpoint werden trotzdem aufgelistet. Der
Mountpoint wird als `NICHT EINGEHÄNGT` angezeigt, die Spalten
`BELEGT`, `FREI` und `BELEGUNG` erhalten den Wert `-`.

**Warum keine Belegungswerte?** Die Belegung (belegt/frei) ist eine
Eigenschaft des *eingehängten Dateisystems*, nicht der Partition
selbst. `diskinfo` ermittelt diese Werte über `df` für jeden
Mountpoint. Ohne Mountpoint existiert kein eingehängtes
Dateisystem, dessen Füllstand abgefragt werden könnte – eine
Schätzung aus der Partitionsgröße wäre unzuverlässig (Dateisystem-
Overhead, reservierte Blöcke, unformatierte Bereiche). Daher wird
bewusst `-` ausgegeben. Ebenso kann `used + avail` kleiner als die
Dateisystemgröße sein, weil Dateisysteme Blöcke für Metadaten und
Root-reservierte Anteile reservieren.

Mehrere Mountpoints einer Partition werden kommasepariert in der
`MOUNTPOINT`-Spalte angezeigt. Datenträger ganz ohne erkannte
Partitionen erscheinen mit der Meldung `Keine Partitionen gefunden`.

## Sprachen

`diskinfo` ist über gettext lokalisiert und passt sich der
Systemsprache an (`LANG`, `LC_MESSAGES` oder `LANGUAGE`).
Mitgelieferte Übersetzungen: Deutsch, Englisch (Fallback),
Französisch, Spanisch, Italienisch, Portugiesisch, Niederländisch,
Polnisch, Russisch, Japanisch und Chinesisch (vereinfacht).

Beispiele:

```bash
LANGUAGE=fr_FR.UTF-8 diskinfo   # Ausgabe auf Französisch
LC_ALL=C diskinfo               # immer Englisch
```

## Fehlerbehebung

| Problem | Ursache / Lösung |
|---|---|
| GUI startet nicht: „benötigt PySide6 oder PyQt6" | `sudo apt install python3-pyqt6` |
| Qt meldet `xcb`-Plugin-Fehler (nur pip-PySide6) | `sudo apt install libxcb-cursor0` oder Debian-PyQt6 verwenden |
| Kein Passwortdialog, SMART fehlt | `pkexec` bzw. ein polkit-Agent fehlt: `sudo apt install pkexec`; in Desktop-Umgebungen läuft der Agent automatisch |
| Passwortdialog abgebrochen | Menü **Laufwerk → SMART-Daten mit Root-Rechten lesen** |
| „SMART nicht unterstützt" bei USB-Gehäusen | Viele USB-SATA-Bridges reichen keine ATA-Befehle durch; das Laufwerk direkt anschließen |
| SMART-Wert fehlt / „Nicht verfügbar" | Das Laufwerk meldet diesen Wert nicht – es werden keine Werte geschätzt |
| Laufwerk während der Abfrage entfernt | Wird beim nächsten Aktualisieren (F5) aus der Liste entfernt |
| Unerwarteter Fehler | Die GUI zeigt einen Fehlerdialog mit Details und läuft weiter; Details zusätzlich auf stderr (`diskinfo-gui` im Terminal starten) |

## Build und Test

Voraussetzung für den Build: `dpkg-deb` (Paket `dpkg-dev` auf Debian
bzw. `dpkg` auf Ubuntu/Mint).

```bash
./build-deb.sh          # erzeugt dist/diskinfo_<version>_all.deb
python3 -m unittest discover -s tests -v   # Testsuite ausführen
# GUI-Tests gegen beide Qt-Bindungen (offscreen):
QT_QPA_PLATFORM=offscreen /usr/bin/python3 -m unittest discover -s tests
```

Die Tests arbeiten vollständig mit simulierten `lsblk`-/`df`-Ausgaben
und synthetischen SMART-Daten – sie benötigen weder echte Datenträger
noch Root-Rechte und führen keine Geräte-ioctls aus.

Alternativ kann das Programm direkt aus dem Quellbaum gestartet
werden:

```bash
PYTHONPATH=src python3 -m diskinfo
```

## Lizenz

GPL-3.0-or-later – siehe `LICENSE`.
