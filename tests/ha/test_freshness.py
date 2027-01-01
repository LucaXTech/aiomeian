"""AM-11: `sensor.meian_last_successful_read`.

Avanza solo con un giro di lettura completo e riuscito. Non lo fanno avanzare:
connessione, keepalive, push, letture d'altro tipo, config flow, un giro a meta'.
Riavvio/ricarica ripartono da "nessuna prova"; quando le letture si fermano il
valore resta e invecchia, e il pannello smette di affermare uno stato.

Niente freezegun qui: congela anche l'orologio monotono del loop asyncio, e i
test parlano con l'emulatore su socket veri. Il tempo si fa avanzare con
`async_fire_time_changed` (timer di HA) e si confrontano i `read_at` a piena
precisione; lo stato del sensore e' al secondo.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.meian.aiomeian import ConnectionLost
from custom_components.meian.aiomeian.protocol import MSG_KEEPALIVE
from custom_components.meian.sensor import MeianLastReadSensor
from ha_helpers import ALARM, LAST_READ, build_entry, setup_entry, wait_for


def _letto(hass: HomeAssistant):
    state = hass.states.get(LAST_READ)
    assert state is not None and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)
    return dt_util.parse_datetime(state.state)


def _futuro(seconds: float):
    return dt_util.utcnow() + timedelta(seconds=seconds)


def _stesso_istante(hass: HomeAssistant, read_at) -> bool:
    """Lo stato del sensore e' l'istante della fotografia (troncato al secondo)."""
    return _letto(hass) == read_at.replace(microsecond=0) or _letto(hass) == read_at


async def test_sensore_timestamp_diagnostico(hass: HomeAssistant, setup_meian) -> None:
    entry, _ = setup_meian
    state = hass.states.get(LAST_READ)
    assert state.attributes["device_class"] == "timestamp"
    assert er.async_get(hass).async_get(LAST_READ).entity_category is EntityCategory.DIAGNOSTIC
    assert "restored" not in state.attributes
    # stesso istante della fotografia pubblicata: aggiornati insieme
    assert _stesso_istante(hass, entry.runtime_data.data.read_at)


async def test_avanza_con_una_lettura_completa(hass: HomeAssistant, setup_meian) -> None:
    entry, _ = setup_meian
    coordinator = entry.runtime_data
    prima = coordinator.data.read_at
    async_fire_time_changed(hass, _futuro(61))     # il giro periodico
    assert await wait_for(hass, lambda: coordinator.data.read_at > prima)
    assert _stesso_istante(hass, coordinator.data.read_at)


async def test_non_avanza_per_push_keepalive_connessione_o_altre_letture(
    hass: HomeAssistant, setup_meian
) -> None:
    entry, emulator = setup_meian
    coordinator = entry.runtime_data
    prima = coordinator.data.read_at

    # push: lo stato visibile cambia (evento), la freschezza no
    await emulator.send_push()
    assert await wait_for(hass, lambda: coordinator.data.last_event is not None)
    # keepalive dalla centrale
    for writer in list(emulator._writers):
        writer.write(MSG_KEEPALIVE)
    # una lettura riuscita ma non di stato
    await coordinator.panel.info()
    # connessione chiusa e riaperta
    await coordinator.client.close()
    await coordinator.client.connect()
    await hass.async_block_till_done()

    assert coordinator.data.read_at == prima
    assert _stesso_istante(hass, prima)


async def test_giro_a_meta_non_conta(hass: HomeAssistant, setup_meian) -> None:
    """GetAlarmStatus riuscito ma GetByWay fallito: niente freschezza nuova."""
    entry, _ = setup_meian
    coordinator = entry.runtime_data
    prima = coordinator.data.read_at
    with patch.object(coordinator.client, "request_list",
                      AsyncMock(side_effect=ConnectionLost("caduta"))):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not coordinator.last_update_success
    assert coordinator.data.read_at == prima
    assert _stesso_istante(hass, prima)
    assert hass.states.get(ALARM).state == STATE_UNAVAILABLE


async def test_risposta_malformata_non_conta(hass: HomeAssistant, setup_meian) -> None:
    entry, emulator = setup_meian
    prima = entry.runtime_data.data.read_at
    emulator.status_override = 99            # stato inesistente
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert entry.runtime_data.data.read_at == prima
    assert hass.states.get(ALARM).state == STATE_UNAVAILABLE


async def test_senza_letture_il_valore_invecchia(hass: HomeAssistant, setup_meian) -> None:
    """Centrale sparita: il sensore resta disponibile con il vecchio istante
    (l'eta' cresce), il pannello diventa indisponibile, e al ritorno la prova si
    riguadagna con una lettura nuova."""
    entry, emulator = setup_meian
    coordinator = entry.runtime_data
    prima = coordinator.data.read_at
    porta = emulator.port
    await emulator.stop()
    for giro in range(1, 5):
        async_fire_time_changed(hass, _futuro(61 * giro))
        await hass.async_block_till_done()
    assert not coordinator.last_update_success
    assert coordinator.data.read_at == prima
    assert _stesso_istante(hass, prima)          # resta, e invecchia
    assert hass.states.get(LAST_READ).state != STATE_UNAVAILABLE
    assert hass.states.get(ALARM).state == STATE_UNAVAILABLE

    from emulator import PanelEmulator
    tornata = await PanelEmulator(port=porta).start()
    try:
        async_fire_time_changed(hass, _futuro(61 * 6))
        assert await wait_for(hass, lambda: hass.states.get(ALARM).state == "disarmed")
        assert coordinator.data.read_at > prima
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        await tornata.stop()


async def test_ricarica_riparte_da_zero(hass: HomeAssistant, setup_meian) -> None:
    entry, emulator = setup_meian
    prima = entry.runtime_data.data.read_at

    # ricarica con la centrale che non risponde bene: nessun valore vecchio
    emulator.status_override = 99
    assert not await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    state = hass.states.get(LAST_READ)
    assert state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    # ricarica riuscita: valore nuovo, guadagnato in questo setup
    emulator.status_override = None
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.data.read_at > prima
    assert _stesso_istante(hass, entry.runtime_data.data.read_at)


async def test_riavvio_non_ripristina_la_prova(hass: HomeAssistant, emulator) -> None:
    """Uno stato salvato da un processo precedente non torna in vita."""
    assert not issubclass(MeianLastReadSensor, RestoreEntity)
    vecchio = "2026-01-01T00:00:00+00:00"
    mock_restore_cache(hass, [State(LAST_READ, vecchio), State(ALARM, "disarmed")])
    emulator.status_override = 99            # il primo giro dopo l'avvio fallisce
    entry = build_entry(emulator)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    state = hass.states.get(LAST_READ)
    assert state is None or state.state != vecchio

    emulator.status_override = None
    async_fire_time_changed(hass, _futuro(120))
    assert await wait_for(hass, lambda: entry.state is ConfigEntryState.LOADED)
    assert _letto(hass) > dt_util.parse_datetime(vecchio)
    assert dt_util.utcnow() - _letto(hass) < timedelta(seconds=5)
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_stato_troppo_vecchio_non_si_afferma(hass: HomeAssistant, emulator) -> None:
    """Se la fotografia supera 180 s il pannello dice "sconosciuto", anche senza
    un errore registrato (difesa in profondita' oltre all'indisponibilita')."""
    entry = await setup_entry(hass, build_entry(emulator))
    coordinator = entry.runtime_data
    # fotografia di 181 s fa, nessun errore registrato: letture semplicemente ferme
    coordinator.data = dataclasses.replace(
        coordinator.data, read_at=coordinator.data.read_at - timedelta(seconds=181))
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(ALARM).state == STATE_UNKNOWN
    assert hass.states.get(LAST_READ).state != STATE_UNAVAILABLE
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
