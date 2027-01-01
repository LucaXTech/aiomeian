"""La copia vendorizzata dentro l'integrazione deve restare identica a src/aiomeian.

L'integrazione Home Assistant include una copia di `aiomeian` in
`custom_components/meian/aiomeian/` per installarsi a dipendenze zero (senza PyPI).
Se qualcuno tocca la libreria ma non ri-vendorizza, questo test lo blocca in CI:
la fonte di verita' e' `src/aiomeian`, la copia va riallineata con

    python scripts/sync_vendored.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("sync_vendored",
                                               ROOT / "scripts" / "sync_vendored.py")
sync_vendored = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sync_vendored)


def test_copia_vendorizzata_identica():
    diff = sync_vendored.differences()
    assert diff == [], (
        "src/aiomeian e la copia vendorizzata divergono "
        f"({'; '.join(diff)}): esegui `python scripts/sync_vendored.py`"
    )


def test_la_copia_contiene_la_politica_di_accesso():
    """La sola lettura dell'integrazione dipende da access.py: deve esserci."""
    assert (sync_vendored.VENDOR / "access.py").is_file()
    assert (sync_vendored.VENDOR / "py.typed").is_file()
