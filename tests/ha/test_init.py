"""Ciclo di vita dell'integrazione e contratto degli ID entita'.

Setup, scarico, ricarica, arresto di Home Assistant, avvio con la centrale
irraggiungibile, centrale sbagliata all'indirizzo configurato, migrazione 1.1.
Ogni prova controlla anche che non restino socket, task o ascoltatori orfani.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.meian.aiomeian import ConnectionLost
from custom_components.meian.const import (
    CONF_CONTROL_OPERATIONS,
    CONF_DISARM_PIN,
    DOMAIN,
    ISSUE_CONTROL_DISABLED,
)
from custom_components.meian.coordinator import MeianCoordinator
from emulator import PanelEmulator
from ha_helpers import ALARM, LAST_READ, build_entry, meian_tasks, setup_entry, wait_for


def _assert_client_closed(coordinator: MeianCoordinator) -> None:
    client = coordinator.client
    assert not client.connected
    assert client._reader_task is None
    assert client._keepalive_task is None
    assert client._push_handlers == []
    assert client._disconnect_handlers == []
    assert not coordinator.reconnect_pending


# ------------------------------------------------------------ setup


async def test_setup_crea_le_entita(hass: HomeAssistant, setup_meian, emulator_mac) -> None:
    entry, _ = setup_meian
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(ALARM).state == "disarmed"

    # quattro zone in uso -> quattro sensori; due sono radio -> due batterie
    assert len(hass.states.async_all("binary_sensor")) == 6
    ent_reg = er.async_get(hass)
    aperta = ent_reg.async_get_entity_id("binary_sensor", DOMAIN, f"{emulator_mac}-zone-4")
    assert hass.states.get(aperta).state == STATE_ON
    chiusa = ent_reg.async_get_entity_id("binary_sensor", DOMAIN, f"{emulator_mac}-zone-1")
    assert hass.states.get(chiusa).state == STATE_OFF
    assert ent_reg.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{emulator_mac}-battery-1") is not None
    assert ent_reg.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{emulator_mac}-battery-3") is None
    client = entry.runtime_data.client
    assert sorted(id(t) for t in meian_tasks()) == sorted(
        [id(client._reader_task), id(client._keepalive_task)])


@pytest.mark.parametrize("language", ["en", "it", "de"])
async def test_contratto_id_entita(hass: HomeAssistant, emulator, emulator_mac,
                                   language) -> None:
    """Il contratto delle entità prevede questi due ID, in qualunque lingua di HA.

    L'italiano e' una lingua con ID entita' "nativi": senza il suggerimento
    esplicito il sensore diventerebbe sensor.meian_ultima_lettura_riuscita.
    """
    hass.config.language = language
    entry = await setup_entry(hass, build_entry(emulator))
    ent_reg = er.async_get(hass)
    assert ent_reg.async_get_entity_id(
        "alarm_control_panel", DOMAIN, f"{emulator_mac}-panel") == ALARM
    assert ent_reg.async_get_entity_id(
        "sensor", DOMAIN, f"{emulator_mac}-last_successful_read") == LAST_READ
    assert hass.states.get(ALARM) is not None
    assert hass.states.get(LAST_READ) is not None
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert [d.name for d in devices] == ["Meian"]
    assert (DOMAIN, emulator_mac) in devices[0].identifiers
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_id_esistente_nel_registro_vince(hass: HomeAssistant, emulator,
                                               emulator_mac) -> None:
    """Una voce di registro preesistente (es. rinominata dall'utente) non viene
    sovrascritta: e' il motivo della procedura di accettazione documentata."""
    ent_reg = er.async_get(hass)
    entry = build_entry(emulator)
    entry.add_to_hass(hass)
    ent_reg.async_get_or_create("alarm_control_panel", DOMAIN, f"{emulator_mac}-panel",
                                suggested_object_id="tcpip_panel", config_entry=entry)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("alarm_control_panel.tcpip_panel") is not None
    assert hass.states.get(ALARM) is None
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_nessun_servizio_proprio(hass: HomeAssistant, setup_meian) -> None:
    """Nessun servizio "raw", "send_command" o simili: l'integrazione non ne
    registra nessuno nel suo dominio."""
    assert hass.services.async_services_for_domain(DOMAIN) == {}


# ------------------------------------------------------------ setup che fallisce


@pytest.mark.parametrize("stage", ["info", "first_refresh"])
async def test_setup_fallito_dopo_connect_chiude_tutto(
    hass: HomeAssistant, emulator, stage
) -> None:
    entry = build_entry(emulator)
    entry.add_to_hass(hass)
    coordinator = MeianCoordinator(hass, entry)
    if stage == "info":
        coordinator.panel.info = AsyncMock(side_effect=ConnectionLost("caduta"))
    else:
        emulator.status_override = 99      # risposta malformata: stato inesistente

    with patch("custom_components.meian.MeianCoordinator", return_value=coordinator):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert emulator.connections == 1
    _assert_client_closed(coordinator)
    assert coordinator._remove_push is None
    assert meian_tasks() == []


async def test_avvio_prima_che_la_centrale_ci_sia(
    hass: HomeAssistant, unused_tcp_port_factory
) -> None:
    """Centrale spenta all'avvio: SETUP_RETRY con i tempi di HA, poi si aggancia
    da sola quando torna. Nessuna entita' e nessuna "freschezza" nel frattempo."""
    port = unused_tcp_port_factory()
    entry = build_entry(port)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert hass.states.get(LAST_READ) is None
    assert meian_tasks() == []

    emu = await PanelEmulator(port=port).start()
    try:
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=2))
        assert await wait_for(hass, lambda: entry.state is ConfigEntryState.LOADED)
        assert hass.states.get(ALARM).state == "disarmed"
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    finally:
        await emu.stop()


async def test_centrale_diversa_all_indirizzo(hass: HomeAssistant, emulator) -> None:
    """Il DHCP ha dato l'indirizzo a un'altra centrale: non se ne mostra lo stato."""
    entry = build_entry(emulator, unique_id="00:00:61:00:00:99")
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert hass.states.get(ALARM) is None
    assert meian_tasks() == []


# ------------------------------------------------------------ scarico e ricarica


async def test_scarico_chiude_socket_task_e_ascoltatori(
    hass: HomeAssistant, emulator
) -> None:
    entry = await setup_entry(hass, build_entry(emulator))
    coordinator = entry.runtime_data
    assert coordinator.client.connected
    assert len(coordinator.client._push_handlers) == 1

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    _assert_client_closed(coordinator)
    assert meian_tasks() == []
    assert await wait_for(hass, lambda: emulator._writers == [])


async def test_ricarica_senza_doppioni(hass: HomeAssistant, emulator) -> None:
    """Dopo N ricariche: un solo client, un solo lettore, un solo ascoltatore
    push, una sola connessione aperta verso la centrale."""
    entry = await setup_entry(hass, build_entry(emulator))
    vecchi = [entry.runtime_data]
    for _ in range(3):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        vecchi.append(entry.runtime_data)

    attuale = entry.runtime_data
    assert len({id(c) for c in vecchi}) == 4
    for coordinator in vecchi[:-1]:
        _assert_client_closed(coordinator)
    assert len(attuale.client._push_handlers) == 1
    assert len(attuale.client._disconnect_handlers) == 1
    readers = [t for t in meian_tasks() if "read_loop" in t.get_coro().__qualname__]
    assert readers == [attuale.client._reader_task]
    assert await wait_for(hass, lambda: len(emulator._writers) == 1)
    assert len(hass.states.async_all("alarm_control_panel")) == 1

    # un push dopo le ricariche arriva una volta sola
    eventi = []
    hass.bus.async_listen("state_changed", lambda e: eventi.append(e)
                          if e.data["entity_id"].startswith("event.") else None)
    await emulator.send_push()
    assert await wait_for(hass, lambda: len(eventi) >= 1)
    await hass.async_block_till_done()
    assert len(eventi) == 1

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert meian_tasks() == []


async def test_arresto_di_home_assistant_chiude_il_client(
    hass: HomeAssistant, emulator
) -> None:
    """All'arresto HA non scarica le voci: il client va chiuso lo stesso."""
    entry = await setup_entry(hass, build_entry(emulator))
    coordinator = entry.runtime_data
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    _assert_client_closed(coordinator)
    assert meian_tasks() == []
    # lo scarico successivo resta pulito (chiusura idempotente)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_cambio_opzioni_ricarica(hass: HomeAssistant, setup_meian) -> None:
    entry, _ = setup_meian
    prima = entry.runtime_data
    hass.config_entries.async_update_entry(
        entry, options={CONF_CONTROL_OPERATIONS: ["arm_home"]})
    await hass.async_block_till_done()
    assert entry.runtime_data is not prima
    _assert_client_closed(prima)
    assert entry.runtime_data.control_operations == {"arm_home"}


# ------------------------------------------------------------ migrazione


async def test_migrazione_1_1_passa_a_sola_lettura(hass: HomeAssistant, emulator) -> None:
    """Le installazioni 1.1 avevano il controllo sempre attivo: dopo
    l'aggiornamento sono in sola lettura, il PIN e' rimosso, e resta una
    segnalazione nelle Riparazioni (il cambio non e' silenzioso)."""
    entry = build_entry(emulator, options={CONF_DISARM_PIN: "1357"}, minor_version=1)
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.minor_version == 2
    assert entry.options == {CONF_CONTROL_OPERATIONS: []}
    assert entry.runtime_data.client.policy.is_read_only
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"{ISSUE_CONTROL_DISABLED}_{entry.entry_id}")
    assert issue is not None and issue.translation_key == ISSUE_CONTROL_DISABLED
    assert hass.states.get(ALARM).attributes.get("supported_features") == 0
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_versione_futura_non_si_carica(hass: HomeAssistant, emulator) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=dict(build_entry(emulator).data),
                            unique_id="00:00:61:00:00:01", version=2)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR
