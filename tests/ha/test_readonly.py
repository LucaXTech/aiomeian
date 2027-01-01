"""Sola lettura (default): nessun servizio puo' cambiare lo stato della centrale.

Si prova a ogni livello raggiungibile da Home Assistant — servizi, metodi
dell'entita' chiamati direttamente, Panel e client del coordinator — e ogni
volta si guarda l'emulatore: zero richieste di scrittura arrivate.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.meian.aiomeian import OperationDenied, PanelStatus
from custom_components.meian.aiomeian import commands as cmd
from ha_helpers import ALARM, writes_received

SERVICES = [
    ("alarm_disarm", {}),
    ("alarm_disarm", {"code": "0000"}),
    ("alarm_arm_away", {}),
    ("alarm_arm_home", {}),
    ("alarm_arm_night", {}),
    ("alarm_arm_vacation", {}),
    ("alarm_arm_custom_bypass", {}),
    ("alarm_trigger", {}),
]


async def test_pannello_senza_funzioni_ne_tastierino(hass: HomeAssistant,
                                                     setup_meian) -> None:
    stato = hass.states.get(ALARM)
    assert stato.state == "disarmed"            # lo stato si vede
    assert stato.attributes["supported_features"] == 0
    assert stato.attributes.get("code_format") is None
    assert stato.attributes["sola_lettura"] is True
    entry, _ = setup_meian
    assert entry.runtime_data.client.policy.is_read_only


@pytest.mark.parametrize(("service", "extra"), SERVICES)
async def test_ogni_servizio_rifiutato_senza_byte(hass: HomeAssistant, setup_meian,
                                                  service, extra) -> None:
    _, emulator = setup_meian
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("alarm_control_panel", service,
                                       {"entity_id": ALARM, **extra}, blocking=True)
    await hass.async_block_till_done()
    assert writes_received(emulator) == []
    assert hass.states.get(ALARM).state == "disarmed"


async def test_disarm_rifiutato_con_motivo_sola_lettura(hass: HomeAssistant,
                                                        setup_meian) -> None:
    with pytest.raises(ServiceValidationError) as info:
        await hass.services.async_call("alarm_control_panel", "alarm_disarm",
                                       {"entity_id": ALARM}, blocking=True)
    assert info.value.translation_key == "read_only"


async def test_metodi_dell_entita_chiamati_direttamente(hass: HomeAssistant,
                                                        setup_meian) -> None:
    """Saltando il controllo delle funzioni del livello servizi."""
    _, emulator = setup_meian
    entity = hass.data["alarm_control_panel"].get_entity(ALARM)
    for method in (entity.async_alarm_arm_away, entity.async_alarm_arm_home,
                   entity.async_alarm_disarm):
        with pytest.raises(ServiceValidationError):
            await method("0000")
    assert writes_received(emulator) == []


async def test_panel_e_client_del_coordinator_negano(hass: HomeAssistant,
                                                     setup_meian) -> None:
    """Anche raggiungendo la libreria dentro HA, la politica nega prima dei byte."""
    entry, emulator = setup_meian
    coordinator = entry.runtime_data
    richieste_prima = len(emulator.requests)
    for chiamata in (coordinator.panel.arm_away, coordinator.panel.arm_stay,
                     coordinator.panel.disarm, coordinator.panel.cancel_alarm,
                     lambda: coordinator.panel.set_bypass(1, True),
                     lambda: coordinator.panel.operate_switch(1, True),
                     coordinator.panel.subscribe,
                     lambda: coordinator.client.raw_request(
                         cmd.WRITE["SetAlarmStatus"].path,
                         cmd.set_alarm_status(PanelStatus.DISARMED))):
        with pytest.raises(OperationDenied):
            await chiamata()
    assert len(emulator.requests) == richieste_prima
    assert writes_received(emulator) == []
    assert coordinator.client.denied == 8


async def test_letture_sensibili_negate_anche_in_ha(hass: HomeAssistant,
                                                    setup_meian) -> None:
    """La politica dell'integrazione elenca le sue letture: niente credenziali."""
    entry, emulator = setup_meian
    client = entry.runtime_data.client
    for name in ("GetPairServ", "GetServ", "GetEmail", "GetPhone", "GetLog", "GetSys"):
        with pytest.raises(OperationDenied):
            await client.request(name)
    assert not any("<GetPairServ>" in x for x in emulator.requests)
