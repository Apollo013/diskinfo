#!/usr/bin/env bash
# Baut das Debian-Paket diskinfo_<version>_all.deb reproduzierbar.
#
# Layout im Paket:
#   /usr/bin/diskinfo                          kleiner Wrapper (sh)
#   /usr/bin/diskinfo-gui                      GUI-Wrapper (sh)
#   /usr/lib/python3/dist-packages/diskinfo/   Python-Module (inkl. smart/, desktop/)
#   /usr/libexec/diskinfo/diskinfo-smart-helper  SMART-Lesehelfer (pkexec)
#   /usr/share/polkit-1/actions/org.diskinfo.smart-helper.policy
#   /usr/share/applications/diskinfo.desktop  Desktop-Starter
#   /usr/share/icons/hicolor/scalable/apps/diskinfo.svg  Icon
#   /usr/share/doc/diskinfo/                   README, changelog, copyright
#   /usr/share/man/man1/diskinfo.1.gz          Manpage
#
# Versionierung: src/diskinfo/__init__.py ist die einzige
# Versionsquelle. Jeder Build erhöht den Patch-Teil automatisch
# (1.0.0 -> 1.0.1 -> 1.0.2, ...) und synchronisiert Debian-Metadaten,
# Manpage und Paketdateinamen. Optional kann eine Änderungsbeschreibung
# als Argument übergeben werden; sie landet im Debian-Changelog:
#
#   ./build-deb.sh "SMART-Engine hinzugefügt"
#
# Aufruf: ./build-deb.sh   (kein Root nötig, dpkg-deb reicht)

set -euo pipefail
cd "$(dirname "$0")"

PKG="diskinfo"
INIT_PY="src/$PKG/__init__.py"
DIST="dist"
CHANGELOG_NOTE="${1:-Automatischer Build}"

# --- Version aus der einzigen Quelle lesen und Patch-Teil erhöhen ---
VERSION="$(sed -n 's/^__version__ = "\([0-9][0-9.]*\)"/\1/p' "$INIT_PY" \
    | head -n1)"
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Fehler: keine gültige Version in $INIT_PY" >&2
    exit 1
fi
IFS='.' read -r MAJOR MINOR PATCH <<<"$VERSION"
PATCH=$((PATCH + 1))
VERSION="${MAJOR}.${MINOR}.${PATCH}"
sed -i "s/^__version__ = \"[0-9][0-9.]*\"/__version__ = \"$VERSION\"/" \
    "$INIT_PY"

OUT="$DIST/${PKG}_${VERSION}_all.deb"

# --- Repository-Metadaten synchron halten ---
sed -i "s/^Version:.*/Version: $VERSION/" debian/control
sed -i "s/diskinfo [0-9][0-9.]*/diskinfo $VERSION/" man/diskinfo.1
# Manpage-Datum = Build-Datum (SOURCE_DATE_EPOCH für reproduzierbare Builds)
MAN_DATE="$(date -u -d "@${SOURCE_DATE_EPOCH:-$(date +%s)}" +%Y-%m-%d)"
sed -i "1s/^\(\.TH DISKINFO 1 \)\"[^\"]*\"/\1\"$MAN_DATE\"/" man/diskinfo.1

# --- Debian-Changelog: neuen Eintrag oben einfügen ---
CHANGELOG_DATE="$(date -R)"
CHANGELOG_TMP="$(mktemp)"
{
    echo "$PKG ($VERSION) unstable; urgency=low"
    echo
    echo "  * $CHANGELOG_NOTE"
    echo
    echo " -- Diskinfo Project <diskinfo@localhost>  $CHANGELOG_DATE"
    echo
    cat debian/changelog
} > "$CHANGELOG_TMP"
mv "$CHANGELOG_TMP" debian/changelog

# Das Staging-Verzeichnis liegt in /tmp, damit die Dateirechte
# (644/755) korrekt in das Paket übernommen werden – das Projekt
# kann auch auf Dateisystemen ohne Unix-Permissions liegen
# (z. B. exFAT).
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT

mkdir -p "$ROOT/DEBIAN" \
         "$ROOT/usr/bin" \
         "$ROOT/usr/lib/python3/dist-packages/$PKG" \
         "$ROOT/usr/libexec/$PKG" \
         "$ROOT/usr/share/polkit-1/actions" \
         "$ROOT/usr/share/applications" \
         "$ROOT/usr/share/icons/hicolor/scalable/apps" \
         "$ROOT/usr/share/doc/$PKG" \
         "$ROOT/usr/share/man/man1"

# Python-Module samt Unterpaketen (smart/) nach dist-packages;
# __pycache__ und die für Direktstarts gebauten .mo-Kataloge unter
# locale/ werden nicht mitgeliefert (Locales liegen in
# /usr/share/locale).
cp -r "src/$PKG/." "$ROOT/usr/lib/python3/dist-packages/$PKG/"
find "$ROOT/usr/lib/python3/dist-packages/$PKG" \
    -type d -name "__pycache__" -prune -exec rm -rf {} +
find "$ROOT/usr/lib/python3/dist-packages/$PKG" \
    -name "*.pyc" -delete
rm -rf "$ROOT/usr/lib/python3/dist-packages/$PKG/locale"

# Kleine Wrapper als Einstiegspunkte
cat > "$ROOT/usr/bin/$PKG" <<'EOF'
#!/bin/sh
exec /usr/bin/python3 -m diskinfo "$@"
EOF
chmod 0755 "$ROOT/usr/bin/$PKG"

cat > "$ROOT/usr/bin/${PKG}-gui" <<'EOF'
#!/bin/sh
exec /usr/bin/python3 -m diskinfo --gui "$@"
EOF
chmod 0755 "$ROOT/usr/bin/${PKG}-gui"

# Privilegierter SMART-Lesehelfer: die GUI startet ihn per pkexec;
# -I isoliert ihn von PYTHONPATH und Benutzer-site-packages.
cat > "$ROOT/usr/libexec/$PKG/${PKG}-smart-helper" <<'EOF'
#!/usr/bin/python3 -I
import sys

from diskinfo.privhelper import main

sys.exit(main())
EOF
cp data/org.diskinfo.smart-helper.policy \
    "$ROOT/usr/share/polkit-1/actions/org.diskinfo.smart-helper.policy"

# Debian-Metadaten
cp debian/control "$ROOT/DEBIAN/control"
sed -i "s/^Version:.*/Version: $VERSION/" "$ROOT/DEBIAN/control"

# Übersetzungen kompilieren (gettext): po/<lang>.po -> .mo
#   $ROOT/usr/share/locale/...   für die Debian-Installation
#   src/diskinfo/locale/...      für Direktstarts (PYTHONPATH=src)
if ! command -v msgfmt >/dev/null 2>&1; then
    echo "Fehler: msgfmt nicht gefunden (Paket: gettext)" >&2
    exit 1
fi
compile_locales() {
    local dest="$1" po lang
    mkdir -p "$dest"
    for po in po/*.po; do
        lang="$(basename "$po" .po)"
        mkdir -p "$dest/$lang/LC_MESSAGES"
        msgfmt --check -o "$dest/$lang/LC_MESSAGES/${PKG}.mo" "$po"
    done
}
compile_locales "$ROOT/usr/share/locale"
compile_locales src/diskinfo/locale

gzip -9 -n -c debian/changelog \
    > "$ROOT/usr/share/doc/$PKG/changelog.gz"
cp debian/copyright "$ROOT/usr/share/doc/$PKG/copyright"
cp README.md "$ROOT/usr/share/doc/$PKG/README.md"

# Manpage (Versionsstring wurde oben in man/diskinfo.1 synchronisiert)
gzip -9 -n -c man/diskinfo.1 \
    > "$ROOT/usr/share/man/man1/diskinfo.1.gz"

# Desktop-Starter + Icon
cp debian/diskinfo.desktop \
    "$ROOT/usr/share/applications/diskinfo.desktop"
cp data/diskinfo.svg \
    "$ROOT/usr/share/icons/hicolor/scalable/apps/diskinfo.svg"

# Einheitliche Rechte: Verzeichnisse 755, Dateien 644,
# nur die Wrapper ausführbar (unabhängig vom Quell-Dateisystem)
find "$ROOT" -type d -exec chmod 0755 {} +
find "$ROOT" -type f -exec chmod 0644 {} +
chmod 0755 "$ROOT/usr/bin/$PKG" "$ROOT/usr/bin/${PKG}-gui" \
    "$ROOT/usr/libexec/$PKG/${PKG}-smart-helper"

mkdir -p "$DIST"
dpkg-deb --build --root-owner-group "$ROOT" "$OUT"

echo "Paket gebaut: $OUT (Version $VERSION)"
