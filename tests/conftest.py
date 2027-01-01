"""Configurazione pytest condivisa.

I test dell'integrazione Home Assistant (in `tests/ha/`) girano solo dove
Home Assistant e' installato: sul Python di Windows non c'e', e la libreria +
l'emulatore devono restare testabili con la sola standard library. Se
`homeassistant` non e' importabile, quella cartella viene semplicemente saltata,
senza far fallire la raccolta dei test.
"""

from __future__ import annotations

collect_ignore: list[str] = []

try:
    import homeassistant  # noqa: F401
except ImportError:
    collect_ignore.append("ha")
