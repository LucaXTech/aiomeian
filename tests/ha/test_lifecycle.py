"""Concorrenza e riconnessione dentro Home Assistant, contro l'emulatore.

- push e richieste convivono sulla stessa connessione, una richiesta per volta;
- una caduta spontanea pianifica UNA rilettura, con attese crescenti e senza
  giri stretti se la centrale accetta e chiude subito;
- silenzio e caduta durante una lettura: ritentativo limitato, poi indisponibile;
- lo scarico cancella anche il timer di riconnessione in attesa.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.meian.const import RECONNECT_MAX_SECONDS
from ha_helpers import ALARM, build_entry, meian_tasks, setup_entry, wait_for


async def test_push_e_lettura_insieme(hass: HomeAssistant, setup_meian) -> None:
    entry, emulator = setup_meian
    coordinator = entry.runtime_data
    emulator.response_delays["GetByWay"] = 0.2
    emulator.keepalive_before_reply = True
    refresh = hass.async_create_task(coordinator.async_refresh())
    await asyncio.sleep(0.05)              # la lettura e' in volo
    await emulator.send_push()
    await refresh
    assert coordinator.last_update_success
    assert await wait_for(hass, lambda: coordinator.data.last_event is not None)
    assert coordinator.data.last_event.code == "1131"
    assert coordinator.client.max_in_flight == 1
    assert emulator.connections == 1       # niente disallineamento, niente riapertura


async def test_push_triggered_con_impianto_inserito(hass: HomeAssistant, setup_meian) -> None:
    """Il push d'allarme porta subito il pannello in triggered (senza polling)."""
    import emulator as emu_mod

    entry, emulator = setup_meian
    emu_mod.STATO.update(valore=0, nome="ARM")       # inserito "dall'app"
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(ALARM).state == "armed_away"
    await emulator.send_push()                       # Cid 1131 sulla zona 4
    assert await wait_for(hass, lambda: hass.states.get(ALARM).state == "triggered")


async def test_caduta_spontanea_riconnette_con_una_rilettura(
    hass: HomeAssistant, setup_meian
) -> None:
    entry, emulator = setup_meian
    coordinator = entry.runtime_data
    prima = coordinator.data.read_at
    emulator.disconnect_clients()
    assert await wait_for(hass, lambda: coordinator.reconnect_pending)
    assert coordinator.reconnects_scheduled == 1
    assert not coordinator.client.connected

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    assert await wait_for(hass, lambda: coordinator.data.read_at > prima)
    assert coordinator.client.connected
    assert emulator.connections == 2
    assert not coordinator.reconnect_pending
    # di nuovo in ascolto: un push arriva senza aspettare il polling
    await emulator.send_push()
    assert await wait_for(hass, lambda: coordinator.data.last_event is not None)


async def test_attese_crescenti_e_limitate(hass: HomeAssistant, setup_meian) -> None:
    entry, _ = setup_meian
    coordinator = entry.runtime_data
    attese: list[float] = []

    def finto_call_later(_hass, delay, _job):
        attese.append(delay)
        return lambda: None

    with patch("custom_components.meian.coordinator.async_call_later", finto_call_later):
        # connessioni che cadono appena aperte: le attese crescono fino al tetto
        coordinator.client.connected_since = hass.loop.time()
        for _ in range(8):
            coordinator._handle_disconnect()
        assert attese == [2, 4, 8, 16, 32, RECONNECT_MAX_SECONDS, RECONNECT_MAX_SECONDS,
                          RECONNECT_MAX_SECONDS]
        # una connessione rimasta su a lungo azzera il conteggio
        coordinator.client.connected_since = hass.loop.time() - 3600
        coordinator._handle_disconnect()
        assert attese[-1] == 2
    coordinator._cancel_reconnect = None


async def test_centrale_che_chiude_subito_non_crea_un_giro_stretto(
    hass: HomeAssistant, setup_meian
) -> None:
    entry, emulator = setup_meian
    coordinator = entry.runtime_data
    connessioni = emulator.connections
    for _ in range(5):
        emulator.disconnect_clients()
        await asyncio.sleep(0.05)
        await hass.async_block_till_done()
    # senza far avanzare il tempo non parte nessuna riconnessione: un solo timer
    assert emulator.connections == connessioni
    assert coordinator.reconnect_pending


async def test_scarico_cancella_la_riconnessione_in_attesa(
    hass: HomeAssistant, emulator
) -> None:
    entry = await setup_entry(hass, build_entry(emulator))
    coordinator = entry.runtime_data
    emulator.disconnect_clients()
    assert await wait_for(hass, lambda: coordinator.reconnect_pending)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert not coordinator.reconnect_pending
    connessioni = emulator.connections
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
    await hass.async_block_till_done()
    assert emulator.connections == connessioni       # nessuno riapre
    assert meian_tasks() == []


async def test_silenzio_durante_la_lettura(hass: HomeAssistant, setup_meian) -> None:
    """Centrale muta: un ritentativo (letture si', scritture mai), poi
    indisponibile; al ritorno della voce si riprende."""
    entry, emulator = setup_meian
    coordinator = entry.runtime_data
    coordinator.client.timeout = 0.2
    emulator.swallow_next = 2
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not coordinator.last_update_success
    assert hass.states.get(ALARM).state == STATE_UNAVAILABLE
    stati = sum("<GetAlarmStatus>" in x for x in emulator.requests)

    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success
    assert hass.states.get(ALARM).state == "disarmed"
    assert sum("<GetAlarmStatus>" in x for x in emulator.requests) == stati + 1


async def test_caduta_durante_la_lettura_ritentata_una_volta(
    hass: HomeAssistant, setup_meian
) -> None:
    entry, emulator = setup_meian
    coordinator = entry.runtime_data
    emulator.close_after_command = "GetAlarmStatus"
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success     # lettura: ritentata, riuscita
    assert emulator.connections >= 2
