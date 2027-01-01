"""Entita' evento: `event_type` e' una chiave stabile, non una descrizione.

Le automazioni dipendono solo dalla chiave (`perimeter_alarm`, `disarm`, ...).
Il nome leggibile viene dalle traduzioni; il codice Contact ID grezzo resta
nell'attributo `codice`.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.meian.aiomeian.const import CID_EVENT_KEYS, UNKNOWN_EVENT_KEY
from custom_components.meian.const import DOMAIN
from ha_helpers import EMULATOR_MAC, wait_for


def _event_entity(hass: HomeAssistant) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        "event", DOMAIN, f"{EMULATOR_MAC}-events")
    assert entity_id is not None
    return entity_id


async def test_tipi_evento_sono_chiavi_stabili(hass: HomeAssistant, setup_meian) -> None:
    stato = hass.states.get(_event_entity(hass))
    assert stato.attributes["event_types"] == sorted(
        {*CID_EVENT_KEYS.values(), UNKNOWN_EVENT_KEY})


async def test_push_diventa_evento_con_chiave(hass: HomeAssistant, setup_meian) -> None:
    _, emulator = setup_meian
    eid = _event_entity(hass)
    await emulator.send_push()                   # Cid 1131 sulla zona 4
    assert await wait_for(
        hass, lambda: hass.states.get(eid).attributes.get("codice") == "1131")
    stato = hass.states.get(eid)
    assert stato.attributes["event_type"] == "perimeter_alarm"
    assert stato.attributes["zona"] == 4


async def test_chiave_indipendente_dalla_lingua(hass: HomeAssistant, emulator) -> None:
    from ha_helpers import build_entry, setup_entry

    hass.config.language = "it"
    entry = await setup_entry(hass, build_entry(emulator))
    eid = _event_entity(hass)
    await emulator.send_push("3401")             # inserito totale da utente
    assert await wait_for(
        hass, lambda: hass.states.get(eid).attributes.get("codice") == "3401")
    assert hass.states.get(eid).attributes["event_type"] == "arm_away"
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_codice_sconosciuto(hass: HomeAssistant, setup_meian) -> None:
    _, emulator = setup_meian
    eid = _event_entity(hass)
    await emulator.send_push("1999")
    assert await wait_for(
        hass, lambda: hass.states.get(eid).attributes.get("codice") == "1999")
    assert hass.states.get(eid).attributes["event_type"] == UNKNOWN_EVENT_KEY
