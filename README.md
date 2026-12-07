# diskinfo

**English** | [Deutsch](README.de.md)

`diskinfo` is a small program that detects physical disks and lists
their partitions below them in a clear overview - including size,
used and free space, percentage usage, filesystem label and
mountpoints. It works without root privileges and is available as a
command-line program (`diskinfo`) as well as with a graphical
interface (`diskinfo --gui` or `diskinfo-gui`).

In addition, `diskinfo` shows the SMART status (health, temperature,
remaining lifespan, error counters) below each disk, as far as it
can be read without root privileges. SMART queries use dedicated
kernel interfaces (NVMe admin commands, ATA taskfile ioctls) -
`smartmontools` is not required and only read-only commands are
issued.

Target systems: Debian 13 (Trixie) and Linux Mint 22.x
(based on Ubuntu 24.04 / Noble).

## Example output

```text
DISKINFO - Disk overview
================================================================================

Samsung SSD 990 PRO 2TB
Device: /dev/nvme0n1
Disk size: 1.8 TiB

  PARTITION       TOTAL       USED        FREE        USAGE  LABEL       MOUNTPOINT
  nvme0n1p1       781.3 GiB   374.0 GiB   407.3 GiB   48%    Windows     /media/user/Windows
  nvme0n1p3       495.8 GiB   253.5 GiB   242.3 GiB   51%    home        /media/user/home
  nvme0n1p5       585.9 GiB   397.0 GiB   152.2 GiB   68%    -           /

--------------------------------------------------------------------------------

WD_BLACK SN850X 2000GB
Device: /dev/nvme1n1
Disk size: 1.8 TiB

  PARTITION       TOTAL       USED        FREE        USAGE  LABEL       MOUNTPOINT
  nvme1n1p1       512 MiB     -           -           -      -           /boot/efi
  nvme1n1p2       1.3 TiB     1.1 TiB     238 GiB     82%    Data        /media/user/Data
  nvme1n1p4       558.3 GiB   -           -           -      -           NOT MOUNTED

================================================================================
```

## Requirements

- Debian 13 (Trixie) or Linux Mint 22.x
- `python3` (standard library only, no external Python packages)
- `util-linux` (for `lsblk`)
- `coreutils` (for `df`)
- `python3-pyqt6` (graphical interface; installed by the Debian
  package as a recommendation)
- `pkexec` (polkit; password dialog for SMART data in the GUI;
  installed as a recommendation)
- `python3-tk` (optional, only for the lightweight `--gui-tk`
  interface)

`python3`, `util-linux` and `coreutils` are hard dependencies;
`apt` installs the recommendations by default.

## Installation

Download the latest `.deb` from [GitHub Releases](https://github.com/Apollo013/diskinfo/releases) if you do not want to build from source.

Build the package from the source tree:

```bash
bash build-deb.sh
```

This produces `dist/diskinfo_<version>_all.deb` - the version is
automatically incremented by the patch component on every build
(`src/diskinfo/__init__.py` is the single source of truth for the
version). Install (replace `<version>` with the actual version):

```bash
sudo apt install './dist/diskinfo_<version>_all.deb'
```

The installer does not modify any existing system configuration.
Uninstall:

```bash
sudo apt remove diskinfo
```

## Usage

```text
diskinfo [OPTIONS]
```

| Option            | Description                                                         |
|-------------------|---------------------------------------------------------------------|
| `--no-color`      | Disable colors                                                      |
| `--json`          | Output complete disk and partition data as JSON                     |
| `--all`           | Also show loop devices, optical drives and other virtual devices    |
| `--device DEVICE` | Show only a specific disk, e.g. `/dev/nvme0n1` (the short name `nvme0n1` works as well) |
| `--smart`         | Request full SMART data; asks for the root password via `sudo` if needed (SATA/ATA usually requires root) |
| `--gui`           | Open the graphical interface (Qt6; alternatively the command `diskinfo-gui`) |
| `--gui-tk`        | Open a simple tkinter interface (fallback without Qt)               |
| `--help`          | Show help                                                           |
| `--version`       | Show version number                                                 |

Without arguments, all detected physical disks are listed with their
partitions. Below each disk, a SMART block also appears (status `OK`,
`WARNING`, `CRITICAL` or `NOT AVAILABLE` with a reason), provided the
SMART data is readable. Colors are only output on an interactive
terminal; usage is marked green below 70 %, yellow below 90 % and
red from 90 % upwards.

## Graphical interface

`diskinfo --gui` or `diskinfo-gui` opens a Qt6-based desktop
application (PySide6 or PyQt6) modeled on CrystalDiskInfo, showing
the same range of data as the command line:

- **Menu bar** with File, Edit, Function, Theme, Disk, Help and
  Language (11 languages).
- **Drive tiles**: one clickable tile per physical disk with status
  color (blue = good, yellow = caution, red = bad, gray = unknown),
  temperature and model - horizontally scrollable when many drives
  are present.
- **Detail area** in three columns: health status with remaining
  lifespan in percent and temperature, technical data (firmware,
  serial number, interface, WWN, partitions, mountpoints, standard,
  features) and operating information (host reads/writes, rotation
  rate, power cycles, power-on hours).
- **SMART table**: all ATA attributes or NVMe log fields with status
  color, interpreted value, original raw value and a double-click
  explanation. Sortable, with adjustable columns.

Data collection runs in background threads and does not block the
interface. Automatic refresh can be enabled via the menu (10 s,
30 s, 60 s, 5 min or manual); window size and the last selected disk
are remembered. A diagnosis report and clipboard actions are
available via the menu.

### SMART data and root privileges

SMART queries require root privileges on Linux. The GUI itself
deliberately runs as a normal user; on startup a polkit password
dialog (`pkexec`) asks once for the administrator password and starts
the small, read-only helper
`/usr/libexec/diskinfo/diskinfo-smart-helper`. It stays active until
the window is closed, so even automatic refresh needs no further
password. The polkit action is called `org.diskinfo.smart-helper`.

If the dialog is cancelled, the GUI still shows drives, partitions
and usage; SMART values are then missing, with a note. The query can
be repeated at any time via **Disk -> Read SMART Data with Root
Privileges**. If the GUI is started directly as root, the helper is
not needed. All SMART access is strictly read-only.

A Qt6 binding is required: `PySide6` (preferred, e.g. via pip) or
`PyQt6` (Debian package `python3-pyqt6`, installed by default through
`Recommends`). Without Qt an error message appears and the
command-line version remains usable; `--gui-tk` opens a lightweight
tkinter alternative (Debian package `python3-tk`).

## SMART status

`diskinfo` contains its own SMART engine (`src/diskinfo/smart/`)
that communicates directly via kernel ioctls:

- **NVMe**: admin commands `Identify` and `Get Log Page`
  (SMART/Health Information) via `NVME_IOCTL_ADMIN_CMD`. In addition
  to the vital values (spare, wear, temperature, error counters),
  host read/write commands, controller busy time, temperature
  threshold exceedance times, up to eight additional temperature
  sensors and the thermal management values are reported.
- **ATA/SATA**: `SMART READ DATA`, `SMART READ THRESHOLDS`,
  `SMART RETURN STATUS` and `IDENTIFY DEVICE` via
  `HDIO_DRIVE_CMD`/`HDIO_DRIVE_TASK`. In addition to the vital SMART
  attributes (including reallocated/pending/uncorrectable sectors,
  power-on hours, temperature, host write/read volume and
  vendor-specific wear), the serial number, firmware revision, ATA
  version, SATA transfer rate, logical sector size, rotation rate or
  SSD flag, form factor and feature flags (LBA48, NCQ, TRIM,
  NV-Cache, Device Sleep, ATA streaming, GPL, AAM, APM) are reported.
  The sector heuristics (reallocated/pending/uncorrectable sectors)
  are only evaluated for non-SSDs, because SSDs report these raw
  values as placeholders. The remaining lifespan is calculated as a
  percentage for known vendor encodings (e.g. WD/SanDisk attribute
  0xE6). All SMART attributes reported by the drive additionally
  appear in the generic dump (`Attribute 0xNN`).

Only read-only commands from an allowlist technically enforced in
the code are sent - no write access, no self-tests, no changes to
drive settings. `smartmontools`/`smartctl` is not used and there are
no external Python dependencies.

SMART data for NVMe drives is often readable even without root
(device group `disk`); SATA/ATA queries generally require
`CAP_SYS_RAWIO` (root). Without sufficient privileges `diskinfo`
shows a note; `diskinfo --smart` restarts the program via `sudo`,
so sudo itself asks for the password. If authentication fails or is
cancelled, the normal output with the available SMART data still
appears.

## RAID, LVM and encrypted partitions

If a partition holds an md RAID, an LVM volume or a LUKS container,
these layers are not listed as separate partitions. Their
mountpoints appear instead at the underlying physical partition
(e.g. `sda2` -> `/` via LVM); with RAID1 both member disks show the
same mountpoint. If several mounted volumes reside on one partition,
`USED`, `FREE` and `USAGE` refer to the first mountpoint.

## Notes on partitions that are not mounted

Partitions without a mountpoint are still listed. The mountpoint is
shown as `NOT MOUNTED`, and the columns `USED`, `FREE` and `USAGE`
are set to `-`.

**Why no usage values?** Usage (used/free) is a property of the
*mounted filesystem*, not of the partition itself. `diskinfo`
determines these values via `df` for each mountpoint. Without a
mountpoint there is no mounted filesystem whose fill level could be
queried - an estimate from the partition size would be unreliable
(filesystem overhead, reserved blocks, unformatted areas). That is
why `-` is deliberately output. Likewise, `used + avail` can be
smaller than the filesystem size because filesystems reserve blocks
for metadata and root-reserved portions.

Multiple mountpoints of one partition are shown comma-separated in
the `MOUNTPOINT` column. Disks with no detected partitions at all
appear with the message `No partitions found`.

## Languages

`diskinfo` is localized via gettext and adapts to the system
language (`LANG`, `LC_MESSAGES` or `LANGUAGE`). Bundled
translations: German, English (fallback), French, Spanish, Italian,
Portuguese, Dutch, Polish, Russian, Japanese and Chinese
(simplified).

Examples:

```bash
LANGUAGE=fr_FR.UTF-8 diskinfo   # output in French
LC_ALL=C diskinfo               # always English
```

## Troubleshooting

| Problem | Cause / solution |
|---|---|
| GUI does not start: "requires PySide6 or PyQt6" | `sudo apt install python3-pyqt6` |
| Qt reports an `xcb` plugin error (pip PySide6 only) | `sudo apt install libxcb-cursor0` or use Debian PyQt6 |
| No password dialog, SMART missing | `pkexec` or a polkit agent is missing: `sudo apt install pkexec`; in desktop environments the agent runs automatically |
| Password dialog cancelled | Menu **Disk -> Read SMART Data with Root Privileges** |
| "SMART not supported" with USB enclosures | Many USB-SATA bridges do not pass ATA commands through; connect the drive directly |
| SMART value missing / "not available" | The drive does not report this value - no values are estimated |
| Drive removed during query | It is removed from the list at the next refresh (F5) |
| Unexpected error | The GUI shows an error dialog with details and keeps running; details additionally on stderr (start `diskinfo-gui` in a terminal) |

## Build and test

The build requires `dpkg-deb` (package `dpkg`) and `msgfmt`
(package `gettext`).

```bash
bash build-deb.sh          # produces dist/diskinfo_<version>_all.deb
PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests -v   # run the test suite
```

The Qt tests need PySide6 or PyQt6. The tests work entirely with
simulated `lsblk`/`df` output and synthetic SMART data - they need
neither real disks nor root privileges and execute no device ioctls.

Alternatively, the program can be started directly from the source
tree:

```bash
PYTHONPATH=src python3 -m diskinfo
```

## License

GPL-3.0-or-later - see `LICENSE`.
