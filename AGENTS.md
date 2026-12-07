# diskinfo – Hinweise für Agenten

## Verifikation
- Tests: `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests`
  (pytest ist nicht installiert; Qt-Tests brauchen PySide6 oder PyQt6)
- CLI-Lauf ohne Root: `PYTHONPATH=src python3 -m diskinfo --no-color`
- Übersetzungen: `for f in po/*.po; do msgfmt --check --statistics -o /dev/null "$f"; msgcmp "$f" po/diskinfo.pot; done`
- .pot neu erzeugen: `fd -e py . src | sort > /tmp/f && xgettext --language=Python --keyword=_ --from-code=UTF-8 --package-name=diskinfo -o po/diskinfo.pot -f /tmp/f`,
  danach `msgmerge --update --backup=off po/<lang>.po po/diskinfo.pot`
- `.desktop`: `desktop-file-validate debian/diskinfo.desktop`

## Fallstricke
- `.po`-Dateien nur mit gettext-Werkzeugen (msgmerge/msgcat) umbrechen; ein
  früheres Werkzeug hat beim Umbruch Leerzeichen verloren und msgids zerstört.
- SMART-Test-Fixtures müssen das Spezifikationslayout abbilden
  (ATA-Attribut: ID, Flags[2], Current, Worst, Raw[6], Reserved;
  Threshold: ID, Threshold, Reserved[10]) – sonst verdecken sie Parserfehler.
- `build-deb.sh` erhöht bei jedem Lauf die Version und ändert Quelldateien.
- Kein Git-Repository im Projektordner.
