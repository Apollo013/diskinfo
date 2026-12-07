"""Internationalisierung über gettext.

Die Sprache wird aus den üblichen Locale-Umgebungsvariablen
(``LANG``, ``LC_MESSAGES``, ``LANGUAGE``) bestimmt. Die
``.mo``-Dateien liegen entweder im Paket unter
``/usr/share/locale`` (Debian-Installation) oder direkt im
Paketverzeichnis ``locale/`` (Direktlauf aus dem Quellbaum).
"""

from __future__ import annotations

import gettext
import locale
import os

_DOMAIN = "diskinfo"
_HERE = os.path.dirname(os.path.abspath(__file__))


def _localedirs() -> list[str]:
    """Mögliche Installationsorte der Kataloge, in Prioritätsreihenfolge."""
    return [
        # Direktlauf: python3 -m diskinfo aus dem Quellbaum
        os.path.join(_HERE, "locale"),
        # Debian-Paket: /usr/share/locale/<lang>/LC_MESSAGES/diskinfo.mo
        "/usr/share/locale",
    ]


def setup() -> None:
    """Aktiviert die Umgebungs-Locale und bindet die Textdomain."""
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass  # Ungültige Locale -> C-Fallback (Englisch)
    dirs = _localedirs()
    for localedir in dirs:
        if os.path.isdir(localedir):
            gettext.bindtextdomain(_DOMAIN, localedir)
            break
    else:
        gettext.bindtextdomain(_DOMAIN, dirs[-1])
    gettext.textdomain(_DOMAIN)


setup()

_ = gettext.gettext
