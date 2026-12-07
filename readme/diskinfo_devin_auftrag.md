# Entwicklungsauftrag für Devin: `diskinfo`

## 1. Ziel

Entwickle ein kleines, zuverlässiges CLI-Programm namens **`diskinfo`**,
das physische Festplatten erkennt und darunter deren Partitionen
übersichtlich auflistet.

Das Programm soll als installierbares **Debian-Paket (`.deb`)**
bereitgestellt werden und ohne grafische Oberfläche funktionieren.

Zielsysteme:

-   Debian 13 (Trixie)
-   Linux Mint 22.x (Ubuntu 24.04 / Noble als Basis)

Bevorzugte Programmiersprache: **Python 3**.

Das Programm soll möglichst ausschließlich Python-Standardbibliothek und
bereits vorhandene Linux-Systemwerkzeuge verwenden. Keine
Netzwerkverbindung und keine externen Python-Pakete zur Laufzeit.

## 2. Gewünschte Ausgabe

Die Standardausgabe soll Festplatten gruppiert darstellen. Unter jeder
Festplatte stehen ihre Partitionen.

Beispiel (Werte und Geräte sind beispielhaft):

``` text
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

--------------------------------------------------------------------------------

WD Red SA500 4TB
Gerät: /dev/sda
Festplattengröße: 3.6 TiB

  PARTITION       GESAMT      BELEGT      FREI        BELEGUNG  LABEL       MOUNTPOINT
  sda2            3.6 TiB     2.0 TiB     1.7 TiB     54%       backup      /media/user/backup

================================================================================
```

Die Beispielwerte dienen nur zur Veranschaulichung. Das Programm muss
alle Angaben bei jedem Aufruf live ermitteln.

## 3. Anforderungen an die Datenermittlung

### 3.1 Festplatten erkennen

Ermittle physische Datenträger automatisch. Beispiele:

-   SATA-SSDs und SATA-Festplatten (`/dev/sda`)
-   NVMe-SSDs (`/dev/nvme0n1`)
-   USB-Datenträger
-   weitere vom Kernel als Datenträger erkannte Geräte

Für jeden Datenträger anzeigen:

-   Modellbezeichnung
-   Gerätename als vollständiger Pfad, z. B. `/dev/nvme0n1`
-   Gesamtkapazität

Datenträger ohne Modellbezeichnung dürfen nicht zu einem Fehler führen.
In diesem Fall einen neutralen Ersatzwert anzeigen, beispielsweise
`Unbekanntes Laufwerk`.

### 3.2 Partitionen erkennen

Unter jeder Festplatte alle zugehörigen Partitionen auflisten.

Anzuzeigen sind:

1.  **Partition:** nur der Gerätename ohne `/dev/`, z. B. `nvme0n1p5`
    oder `sda2`
2.  **Gesamt:** Gesamtgröße der Partition
3.  **Belegt:** tatsächlich belegter Speicherplatz des eingehängten
    Dateisystems
4.  **Frei:** verfügbarer Speicherplatz des eingehängten Dateisystems
5.  **Belegung:** prozentuale Belegung
6.  **Label:** Dateisystem-Label, falls vorhanden
7.  **Mountpoint:** Einhängepunkt, falls vorhanden

Partitionen ohne Dateisystem oder ohne Mountpoint müssen ebenfalls
angezeigt werden. Nicht verfügbare Werte mit `-` darstellen.

Wenn eine Partition nicht eingehängt ist, beim Mountpoint
`NICHT EINGEHÄNGT` anzeigen. Belegte und freie Dateisystemwerte in
diesem Fall als `-` ausgeben. Keine Werte schätzen oder aus der
Partitionsgröße ableiten.

### 3.3 Mehrere Mountpoints

Eine Partition kann mehrere Mountpoints besitzen. Alle Mountpoints
anzeigen, vorzugsweise kommasepariert oder in einer zusätzlichen
eingerückten Zeile. Keine Mountpoints stillschweigend unterschlagen.

### 3.4 Geräte ohne Partitionen

Ein Datenträger ohne erkannte Partitionen soll trotzdem mit Modell,
Gerätename und Gesamtkapazität erscheinen. Darunter eine kurze Meldung
wie `Keine Partitionen gefunden`.

## 4. Technische Umsetzung

### 4.1 `lsblk` als Quelle für die Gerätehierarchie

Verwende `lsblk` mit JSON-Ausgabe und Byte-Werten. Beispielsweise:

``` bash
lsblk --bytes --json --paths \
  --output NAME,PATH,TYPE,SIZE,MODEL,LABEL,FSTYPE,MOUNTPOINTS,PKNAME
```

Die tatsächlichen verfügbaren Spalten sind auf den Zielsystemen zu
prüfen. Falls eine Spalte nicht unterstützt wird, soll das Programm eine
geeignete kompatible Abfrage verwenden oder eine verständliche
Fehlermeldung ausgeben.

Anforderungen:

-   JSON mit Python `json` einlesen.
-   Datenträger vom Typ `disk` als physische Datenträger behandeln.
-   Partitionen vom Typ `part` den übergeordneten Datenträgern zuordnen.
-   Loop-Geräte, optische Laufwerke (`rom`) und sonstige virtuelle
    Geräte standardmäßig nicht als physische Festplatten aufführen.
-   USB-Datenträger vom Typ `disk` nicht pauschal ausschließen.
-   Gerätenamen und Modellbezeichnungen nicht fest codieren.
-   Keine Annahmen treffen, dass Geräte immer `sdX` oder `nvmeXnY`
    heißen.

### 4.2 Speicherbelegung ermitteln

`lsblk` liefert die Gerätehierarchie und Partitionsgrößen. Die Belegung
eines eingehängten Dateisystems soll zuverlässig über `df` ermittelt
werden.

Beispiel:

``` bash
df -B1 --output=size,used,avail,pcent,target -- /mountpoint
```

Wichtig:

-   Befehle mit `subprocess.run()` und einer Argumentliste aufrufen,
    nicht über eine Shell-Zeichenkette.
-   Mountpoints mit Leerzeichen und Sonderzeichen korrekt behandeln.
-   Die Ausgabe von `df` maschinenlesbar auswerten.
-   Fehler bei einzelnen Mountpoints abfangen. Ein nicht erreichbarer
    oder zwischenzeitlich verschwundener Mountpoint darf nicht das
    gesamte Programm abbrechen.
-   Keine Root-Rechte voraussetzen. Falls Werte nicht lesbar sind, `-`
    anzeigen und gegebenenfalls eine kurze Warnung ausgeben.
-   Bei mehreren Mountpoints einer Partition die Werte des jeweiligen
    Dateisystems ermitteln und die Mountpoints korrekt darstellen.
-   Die Gesamtgröße der Partition aus `lsblk` beziehen. Die
    Dateisystemgröße aus `df` kann wegen Formatierung, Metadaten oder
    anderer Faktoren davon abweichen.
-   `df`-Werte nicht als exakte physische Belegung der gesamten
    Partition missverstehen. Insbesondere können reservierte Blöcke dazu
    führen, dass `used + avail` kleiner als `size` ist.

### 4.3 Größenformatierung

-   Intern Größen ausschließlich als Integer in Bytes verarbeiten.
-   Für die Anzeige konsistente binäre Einheiten verwenden: B, KiB, MiB,
    GiB, TiB.
-   Lesbare Nachkommastellen verwenden, beispielsweise eine
    Nachkommastelle.
-   Kleine Partitionen wie EFI-Partitionen sinnvoll in MiB anzeigen.
-   Prozentwerte aus `df` übernehmen bzw. korrekt formatieren.
-   Fehlende Werte als `-` anzeigen.

## 5. Darstellung im Terminal

Die Ausgabe soll klar, kompakt und gut lesbar sein.

-   Festplatten deutlich voneinander trennen.
-   Partitionen unter dem jeweiligen Datenträger einrücken.
-   Tabellenüberschriften anzeigen.
-   Spaltenbreiten anhand der längsten Inhalte berechnen, damit lange
    Modellnamen und Mountpoints möglichst nicht abgeschnitten werden.
-   Bei sehr langen Mountpoints darf die Ausgabe auf mehrere Zeilen
    umbrechen oder die Spaltenbreite sinnvoll erweitert werden.
-   Keine ANSI-Farbcodes ausgeben, wenn die Ausgabe in eine Datei oder
    Pipe umgeleitet wird.
-   Farben nur bei interaktivem Terminal verwenden.
-   Option `--no-color` zum Abschalten der Farben anbieten.
-   Optional Belegungsfarben: normal, Warnung und kritisch. Farben
    dürfen die Lesbarkeit nicht beeinträchtigen.

## 6. CLI-Optionen

Mindestens folgende Optionen implementieren:

``` text
diskinfo
diskinfo --no-color
diskinfo --help
diskinfo --version
```

Sinnvolle zusätzliche Optionen:

-   `--json`: vollständige Datenträger- und Partitionsdaten als JSON
    ausgeben.
-   `--all`: auch Loop-Geräte und weitere nicht standardmäßig angezeigte
    Gerätetypen aufführen, sofern sinnvoll und eindeutig.
-   `--device /dev/nvme0n1`: nur einen bestimmten Datenträger anzeigen.

Die normale Ausgabe ohne Argumente muss die gewünschte übersichtliche
Festplatten- und Partitionsliste liefern.

## 7. Fehlerbehandlung und Sicherheit

-   Keine Datenträger verändern.
-   Keine Partitionen mounten oder unmounten.
-   Keine Schreiboperationen auf Datenträgern ausführen.
-   Keine Root-Rechte verlangen.
-   Prüfen, ob `lsblk` und `df` vorhanden sind.
-   Bei fehlenden Werkzeugen eine verständliche Fehlermeldung mit
    Paketnamen ausgeben (`util-linux`, `coreutils`).
-   Bei ungültigen JSON-Daten oder fehlgeschlagenen Systembefehlen
    kontrolliert abbrechen.
-   Einzelne fehlerhafte Datenträger oder Mountpoints möglichst isoliert
    behandeln.
-   Exit-Codes sinnvoll definieren: `0` bei erfolgreicher Ausgabe,
    ungleich `0` bei einem grundsätzlichen Fehler.

## 8. Debian-Paket (`.deb`)

Erstelle ein installierbares Debian-Paket mit dem Paketnamen:

``` text
diskinfo
```

Zielarchitektur:

``` text
all
```

Installationspfad:

``` text
/usr/bin/diskinfo
```

Empfohlene Paketstruktur:

``` text
diskinfo/
├── DEBIAN/
│   └── control
└── usr/
    ├── bin/
    │   └── diskinfo
    └── share/
        ├── doc/
        │   └── diskinfo/
        │       ├── README.md
        │       ├── changelog
        │       └── copyright
        └── man/
            └── man1/
                └── diskinfo.1
```

Abhängigkeiten in `DEBIAN/control`:

``` text
Package: diskinfo
Version: 1.0.0
Section: utils
Priority: optional
Architecture: all
Depends: python3, util-linux, coreutils
Maintainer: Diskinfo Project
Description: CLI overview of physical disks and partitions
 Displays disk models, partition sizes, filesystem usage,
 labels and mountpoints in a readable terminal table.
```

Das Paket muss mit `dpkg-deb --build` oder einer geeigneten
Debian-Paketierungsumgebung gebaut werden können.

Der Installationsprozess darf keine bestehenden Systemkonfigurationen
verändern.

## 9. Projektstruktur und Quellcode

Lege ein sauberes Projektverzeichnis an, beispielsweise:

``` text
diskinfo/
├── src/
│   └── diskinfo.py
├── debian/
│   └── control
├── man/
│   └── diskinfo.1
├── tests/
│   └── test_diskinfo.py
├── README.md
├── LICENSE
└── build-deb.sh
```

Der Quellcode soll modular, gut lesbar und kommentiert sein. Trenne
insbesondere:

-   Ermittlung der Datenträger
-   Zuordnung der Partitionen
-   Ermittlung der Dateisystembelegung
-   Formatierung der Größen
-   Terminalausgabe
-   Verarbeitung der CLI-Argumente

Verwende Python 3 und möglichst nur die Standardbibliothek.

## 10. Tests

Erstelle Tests für mindestens folgende Fälle:

1.  SATA-Festplatte mit mehreren Partitionen.
2.  NVMe-Festplatte mit Partitionen wie `nvme0n1p1` und `nvme0n1p5`.
3.  Partition mit ext4.
4.  Partition mit exFAT.
5.  Partition mit NTFS.
6.  EFI-Partition ohne Label.
7.  Nicht eingehängte Partition.
8.  Datenträger ohne Partitionen.
9.  Fehlendes Modell.
10. Mountpoint mit Leerzeichen.
11. Mehrere Mountpoints.
12. Fehler eines einzelnen `df`-Aufrufs.
13. Keine Root-Rechte.
14. Ausgabe mit `--json`.
15. Ausgabe mit `--no-color`.

Tests sollen mit simulierten Kommandoausgaben arbeiten, damit sie keine
echten Datenträger benötigen und keine Änderungen am System durchführen.

## 11. Build und Installation

Erstelle ein Skript `build-deb.sh`, das das Debian-Paket reproduzierbar
baut.

Nach erfolgreichem Build muss eine Datei entstehen, beispielsweise:

``` text
dist/diskinfo_1.0.0_all.deb
```

Installation:

``` bash
sudo apt install ./dist/diskinfo_1.0.0_all.deb
```

Test:

``` bash
diskinfo
diskinfo --no-color
diskinfo --json
diskinfo --version
```

Deinstallation:

``` bash
sudo apt remove diskinfo
```

## 12. Dokumentation

Die `README.md` soll enthalten:

-   Zweck des Programms
-   Beispielausgabe
-   Voraussetzungen
-   Installation des `.deb`-Pakets
-   Verwendung aller CLI-Optionen
-   Hinweise zu nicht eingehängten Partitionen
-   Erklärung, warum Speicherbelegungswerte nur für eingehängte
    Dateisysteme verfügbar sind
-   Build- und Testanleitung

Zusätzlich eine Manpage `diskinfo(1)` erstellen.

## 13. Akzeptanzkriterien

Das Projekt gilt erst als fertig, wenn:

-   alle physischen Festplatten automatisch erkannt werden;
-   jede erkannte Partition unter ihrer Festplatte erscheint;
-   Partitionen mit dem reinen Gerätenamen angezeigt werden, z. B.
    `nvme0n1p5`;
-   Gesamtgröße, belegt, frei, Belegung, Label und Mountpoint korrekt
    angezeigt werden;
-   nicht eingehängte Partitionen trotzdem erscheinen;
-   fehlende Werte als `-` dargestellt werden;
-   Mountpoints mit Leerzeichen korrekt funktionieren;
-   das Programm ohne Root-Rechte läuft;
-   keine Änderungen an Datenträgern vorgenommen werden;
-   die Tests erfolgreich sind;
-   ein installierbares `.deb`-Paket erzeugt wird;
-   das installierte Programm unter Debian 13 und Linux Mint 22.x
    funktioniert.

## 14. Arbeitsweise für Devin

Bitte in dieser Reihenfolge arbeiten:

1.  Projektstruktur anlegen.
2.  Datenmodell und Ermittlung mit `lsblk` implementieren.
3.  Speicherbelegung mit `df` ergänzen.
4.  Terminaldarstellung implementieren.
5.  CLI-Optionen ergänzen.
6.  Tests erstellen und ausführen.
7.  Debian-Paket bauen.
8.  Paket lokal installieren und testen.
9.  README und Manpage vervollständigen.

Vorhandene Systemdateien und APT-Konfigurationen dürfen nicht verändert
werden.

**Wichtig:** Nicht nur einen Prototyp oder Beispielcode erstellen. Ziel
ist ein vollständiges, getestetes und installierbares Debian-Paket.
