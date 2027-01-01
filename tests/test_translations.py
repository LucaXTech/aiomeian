"""Traduzioni: stesse chiavi e stessi segnaposto in strings.json, en e it."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent / "custom_components" / "meian"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _flat(obj, prefix=""):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from _flat(value, f"{prefix}.{key}" if prefix else key)
    else:
        yield prefix, obj


def _load(name: str) -> dict:
    return dict(_flat(json.loads((BASE / name).read_text(encoding="utf-8"))))


@pytest.mark.parametrize("name", ["translations/en.json", "translations/it.json"])
def test_stesse_chiavi_e_segnaposto(name):
    canonico, tradotto = _load("strings.json"), _load(name)
    assert canonico.keys() == tradotto.keys()
    for key, text in canonico.items():
        assert set(_PLACEHOLDER.findall(text)) == set(_PLACEHOLDER.findall(tradotto[key])), key


def test_en_coincide_con_strings():
    assert _load("strings.json") == _load("translations/en.json")


def test_chiavi_usate_dal_codice_esistono():
    codice = "\n".join(p.read_text(encoding="utf-8") for p in BASE.glob("*.py"))
    # chiavi delle eccezioni (translation_key="...") e delle entita'
    # (_attr_translation_key = "...")
    eccezioni = set(re.findall(r'\btranslation_key="(\w+)"', codice))
    entita = set(re.findall(r'_attr_translation_key = "(\w+)"', codice))
    chiavi = _load("strings.json")
    assert eccezioni and entita
    for key in eccezioni:
        assert f"exceptions.{key}.message" in chiavi, key
    for key in entita:
        assert any(k.startswith("entity.") and f".{key}." in k for k in chiavi), key


def test_ogni_tipo_evento_ha_un_nome_tradotto():
    """Le automazioni usano le chiavi; l'interfaccia mostra i nomi tradotti."""
    import sys

    sys.path.insert(0, str(BASE))
    from aiomeian.const import CID_EVENT_KEYS, UNKNOWN_EVENT_KEY

    tipi = {*CID_EVENT_KEYS.values(), UNKNOWN_EVENT_KEY}
    for name in ("strings.json", "translations/en.json", "translations/it.json"):
        dati = json.loads((BASE / name).read_text(encoding="utf-8"))
        stati = dati["entity"]["event"]["events"]["state_attributes"]["event_type"]["state"]
        assert set(stati) == tipi, name


def test_tabella_del_contratto_coincide_col_codice():
    """docs/HA_CONTRACT.md elenca le chiavi evento: non deve divergere dal codice."""
    import sys

    sys.path.insert(0, str(BASE))
    from aiomeian.const import CID_EVENT_KEYS

    contratto = (BASE.parent.parent / "docs" / "HA_CONTRACT.md").read_text(encoding="utf-8")
    righe = dict(re.findall(r"^\| (\d{4}) \| `(\w+)` \|$", contratto, re.M))
    assert righe == CID_EVENT_KEYS
