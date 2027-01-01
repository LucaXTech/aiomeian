"""Modalita' controllo: opt-in esplicito, lista bianca, PIN, esiti distinti.

Tutto contro l'emulatore. Nessun comando a una centrale vera: l'unica
"centrale" che questi test inseriscono e disinseriscono e' quella finta.
"""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir

import emulator as emu_mod
from custom_components.meian.const import (
    CONF_CONTROL_OPERATIONS,
    CONF_DISARM_PIN,
    DOMAIN,
    ISSUE_OUTCOME_UNKNOWN,
)
from ha_helpers import ALARM, TEST_PIN, build_entry, setup_entry


def _set_status_count(emulator) -> int:
    return sum("<SetAlarmStatus>" in xml for xml in emulator.requests)


async def _call(hass: HomeAssistant, service: str, **data) -> None:
    await hass.services.async_call("alarm_control_panel", service,
                                   {"entity_id": ALARM, **data}, blocking=True)
    await hass.async_block_till_done()


# ------------------------------------------------------------ options flow


async def _options(hass: HomeAssistant, entry, user_input: dict):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.options.async_configure(result["flow_id"], user_input)


async def test_options_flow_lista_bianca_e_pin(hass: HomeAssistant, setup_meian) -> None:
    entry, _ = setup_meian

    # il PIN non viene mai precompilato nel form (non torna verso il browser)
    hass.config_entries.async_update_entry(
        entry, options={CONF_CONTROL_OPERATIONS: ["disarm"], CONF_DISARM_PIN: TEST_PIN})
    await hass.async_block_till_done()
    form = await hass.config_entries.options.async_init(entry.entry_id)
    pin_key = next(k for k in form["data_schema"].schema if str(k) == CONF_DISARM_PIN)
    assert pin_key.default is vol.UNDEFINED
    hass.config_entries.options.async_abort(form["flow_id"])
    hass.config_entries.async_update_entry(entry, options={CONF_CONTROL_OPERATIONS: []})
    await hass.async_block_till_done()

    r = await _options(hass, entry, {CONF_CONTROL_OPERATIONS: ["disarm"]})
    assert r["errors"] == {CONF_DISARM_PIN: "pin_required"}
    for cattivo in ("12a4", "123", " ", "12 34"):
        r = await _options(hass, entry, {CONF_CONTROL_OPERATIONS: ["disarm"],
                                         CONF_DISARM_PIN: cattivo})
        assert r["type"] is FlowResultType.FORM, cattivo
        assert r["errors"] in ({CONF_DISARM_PIN: "pin_invalid"},
                               {CONF_DISARM_PIN: "pin_required"})

    # solo inserimento parziale: niente PIN necessario, e nessuno salvato
    r = await _options(hass, entry, {CONF_CONTROL_OPERATIONS: ["arm_home"],
                                     CONF_DISARM_PIN: "9999"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options == {CONF_CONTROL_OPERATIONS: ["arm_home"]}

    # disinserimento con PIN valido
    r = await _options(hass, entry, {CONF_CONTROL_OPERATIONS: ["disarm", "arm_away"],
                                     CONF_DISARM_PIN: TEST_PIN})
    await hass.async_block_till_done()
    assert entry.options == {CONF_CONTROL_OPERATIONS: ["arm_away", "disarm"],
                             CONF_DISARM_PIN: TEST_PIN}

    # campo vuoto = tieni il PIN attuale
    r = await _options(hass, entry, {CONF_CONTROL_OPERATIONS: ["disarm"]})
    await hass.async_block_till_done()
    assert entry.options[CONF_DISARM_PIN] == TEST_PIN

    # operazione sconosciuta ignorata; tolto il disinserimento il PIN sparisce
    r = await _options(hass, entry, {CONF_CONTROL_OPERATIONS: []})
    await hass.async_block_till_done()
    assert entry.options == {CONF_CONTROL_OPERATIONS: []}
    assert entry.runtime_data.client.policy.is_read_only


# ------------------------------------------------------------ comandi


async def test_controllo_dichiara_funzioni_e_tastierino(hass: HomeAssistant,
                                                         setup_control) -> None:
    state = hass.states.get(ALARM)
    assert state.attributes["supported_features"] == 3   # ARM_HOME | ARM_AWAY
    assert state.attributes["code_format"] == "number"
    assert state.attributes["sola_lettura"] is False


async def test_comandi_arrivano_all_emulatore(hass: HomeAssistant, setup_control) -> None:
    entry, _ = setup_control
    for service, data, nome, stato in (
        ("alarm_arm_away", {}, "ARM", "armed_away"),
        ("alarm_arm_home", {}, "STAY", "armed_home"),
        ("alarm_disarm", {"code": TEST_PIN}, "DISARM", "disarmed"),
    ):
        await _call(hass, service, **data)
        assert emu_mod.STATO["nome"] == nome
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(ALARM).state == stato


@pytest.mark.parametrize("code", [None, "", "0000", TEST_PIN + "0", " " + TEST_PIN])
async def test_pin_sbagliato_non_manda_nulla(hass: HomeAssistant, setup_control,
                                             code) -> None:
    _, emulator = setup_control
    await _call(hass, "alarm_arm_away")
    prima = _set_status_count(emulator)
    data = {} if code is None else {"code": code}
    with pytest.raises(ServiceValidationError) as info:
        await _call(hass, "alarm_disarm", **data)
    assert info.value.translation_key == "invalid_pin"
    assert _set_status_count(emulator) == prima
    assert emu_mod.STATO["nome"] == "ARM"


async def test_pin_mancante_nella_voce_blocca_il_disarm(hass: HomeAssistant,
                                                        emulator) -> None:
    """Una voce modificata a mano (disarm senza PIN) non basta a disinserire."""
    entry = await setup_entry(hass, build_entry(
        emulator, options={CONF_CONTROL_OPERATIONS: ["disarm"]}))
    with pytest.raises(ServiceValidationError):
        await _call(hass, "alarm_disarm", code="")
    assert _set_status_count(emulator) == 0
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_lista_parziale(hass: HomeAssistant, emulator) -> None:
    """Solo `arm_home` ammesso: totale e disinserimento rifiutati, niente byte."""
    entry = await setup_entry(hass, build_entry(
        emulator, options={CONF_CONTROL_OPERATIONS: ["arm_home"]}))
    assert hass.states.get(ALARM).attributes["supported_features"] == 1
    assert hass.states.get(ALARM).attributes.get("code_format") is None
    with pytest.raises(HomeAssistantError):
        await _call(hass, "alarm_arm_away")
    with pytest.raises(ServiceValidationError):
        await _call(hass, "alarm_disarm", code="1234")
    entity = hass.data["alarm_control_panel"].get_entity(ALARM)
    with pytest.raises(ServiceValidationError):
        await entity.async_alarm_arm_away()
    assert _set_status_count(emulator) == 0
    await _call(hass, "alarm_arm_home")
    assert _set_status_count(emulator) == 1
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


# ------------------------------------------------------------ esiti


@pytest.mark.parametrize("modo", ["chiusura", "silenzio"])
async def test_esito_ignoto_mai_ritentato_stato_sconosciuto(
    hass: HomeAssistant, setup_control, modo
) -> None:
    entry, emulator = setup_control
    coordinator = entry.runtime_data
    if modo == "chiusura":
        emulator.close_after_command = "SetAlarmStatus"
    else:
        coordinator.client.timeout = 0.3
        emulator.swallow_next = 1

    with patch.object(coordinator, "async_request_refresh", AsyncMock()), \
            pytest.raises(HomeAssistantError) as info:
        await _call(hass, "alarm_arm_away")
    assert info.value.translation_key == "outcome_unknown"
    assert _set_status_count(emulator) == 1
    # niente stato ottimistico e niente vecchio "disarmed": sconosciuto
    assert hass.states.get(ALARM).state == STATE_UNKNOWN
    issue_id = f"{ISSUE_OUTCOME_UNKNOWN}_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    # una lettura successiva dice com'e' davvero, e la segnalazione si chiude
    coordinator.client.timeout = 5
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(ALARM).state == "armed_away"   # l'emulatore l'ha eseguito
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert _set_status_count(emulator) == 1, "una scrittura non si ripete mai"


async def test_comando_rifiutato_e_esito_certo(hass: HomeAssistant, setup_control) -> None:
    entry, emulator = setup_control
    emulator.reject_commands.add("SetAlarmStatus")
    with pytest.raises(HomeAssistantError) as info:
        await _call(hass, "alarm_arm_away")
    assert info.value.translation_key == "command_rejected"
    assert emu_mod.STATO["nome"] == "DISARM"
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(ALARM).state == "disarmed"
    assert _set_status_count(emulator) == 1


async def test_comando_non_partito(hass: HomeAssistant, setup_control) -> None:
    entry, emulator = setup_control
    await entry.runtime_data.client.close()
    await emulator.stop()
    with pytest.raises(HomeAssistantError) as info:
        await _call(hass, "alarm_arm_away")
    assert info.value.translation_key == "command_not_sent"
    assert entry.runtime_data.uncertain_since is None


async def test_ottimistico_solo_dopo_conferma(hass: HomeAssistant, setup_control) -> None:
    """Regressione dal campo: dopo una conferma lo stato cambia subito, senza
    aspettare la rilettura (che qui e' bloccata)."""
    entry, _ = setup_control
    with patch.object(entry.runtime_data, "async_request_refresh", AsyncMock()):
        await _call(hass, "alarm_arm_away")
        assert hass.states.get(ALARM).state == "armed_away"
        await _call(hass, "alarm_disarm", code=TEST_PIN)
        assert hass.states.get(ALARM).state == "disarmed"


async def test_disinserimento_prioritario_durante_inserimento_lento(
    hass: HomeAssistant, setup_control
) -> None:
    """La precedenza del disinserimento (fix dal campo) funziona anche da HA."""
    entry, emulator = setup_control
    emulator.arm_response_delay = 2.0
    arm = hass.async_create_task(_call(hass, "alarm_arm_away"))
    for _ in range(100):
        if _set_status_count(emulator):
            break
        await asyncio.sleep(0.01)
    await _call(hass, "alarm_disarm", code=TEST_PIN)
    assert emu_mod.STATO["nome"] == "DISARM"
    with pytest.raises(HomeAssistantError):
        await arm                       # interrotto: esito ignoto, non ritentato
    assert sum("TYP,ARM|0" in x for x in emulator.requests) == 1


async def test_pin_mai_nei_log(hass: HomeAssistant, setup_control, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    await _call(hass, "alarm_arm_away")
    with pytest.raises(ServiceValidationError):
        await _call(hass, "alarm_disarm", code="9876")
    await _call(hass, "alarm_disarm", code=TEST_PIN)
    assert TEST_PIN not in caplog.text
    assert "9876" not in caplog.text
