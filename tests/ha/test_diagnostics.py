"""Diagnostica redatta per costruzione, scaricata dal vero endpoint di HA.

Si cercano nell'intero JSON (busta di Home Assistant compresa) i valori che non
devono mai uscire: indirizzo, porta, MAC, utente, password, PIN, nomi delle
zone, codici radio dei sensori, nome dichiarato dalla centrale.
"""

from __future__ import annotations

import json

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.components.diagnostics import (
    _get_diagnostics_for_config_entry as get_full_diagnostics,
)

import emulator as emu_mod
from custom_components.meian.const import CONF_CONTROL_OPERATIONS, CONF_DISARM_PIN
from ha_helpers import EMULATOR_MAC, TEST_PIN, build_entry, setup_entry


def _scalari(obj) -> list:
    if isinstance(obj, dict):
        return [v for x in obj.values() for v in _scalari(x)]
    if isinstance(obj, list):
        return [v for x in obj for v in _scalari(x)]
    return [obj]


async def test_diagnostica_senza_dati_sensibili(hass: HomeAssistant, hass_client,
                                                emulator) -> None:
    assert await async_setup_component(hass, "diagnostics", {})
    entry = build_entry(emulator, options={CONF_CONTROL_OPERATIONS: ["disarm"],
                                           CONF_DISARM_PIN: TEST_PIN})
    entry = await setup_entry(hass, entry)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_USERNAME: "utente-finto",
                     CONF_PASSWORD: "password-finta"})
    await hass.async_block_till_done()

    diag = await get_full_diagnostics(hass, hass_client, entry)
    testo = json.dumps(diag, ensure_ascii=False)

    vietati = [
        "127.0.0.1", EMULATOR_MAC, EMULATOR_MAC.replace(":", ""),
        TEST_PIN, "utente-finto", "password-finta", "TCPIP_PANEL",
        *[nome for nome, *_ in emu_mod.ZONES],
        *[codice for codice in emu_mod.SENSOR_SLOTS if codice],
    ]
    for valore in vietati:
        assert valore not in testo, f"la diagnostica contiene {valore!r}"
    # la porta come VALORE (una sottostringa di 5 cifre puo' comparire per caso
    # nei tempi di setup della busta di HA)
    assert emulator.port not in _scalari(diag)
    assert str(emulator.port) not in _scalari(diag)

    dati = diag["data"]
    assert dati["voce"]["pin_disinserimento_impostato"] is True
    assert dati["voce"]["login_configurato"] is True
    assert dati["voce"]["operazioni_ammesse"] == ["disarm"]
    assert dati["politica_client"]["scritture"] == ["disarm"]
    assert dati["comunicazione"]["ultima_lettura"] is not None
    assert dati["centrale"]["zone_totali"] == 4
    assert set(dati["zone"][0]) == {"numero", "tipo", "radio", "aperta", "esclusa",
                                    "in_allarme", "batteria_scarica", "non_risponde"}

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_diagnostica_prima_di_ogni_lettura(hass: HomeAssistant, hass_client,
                                                 emulator) -> None:
    """Nessun valore inventato se non c'e' ancora una fotografia."""
    from custom_components.meian.diagnostics import async_get_config_entry_diagnostics

    entry = await setup_entry(hass, build_entry(emulator))
    coordinator = entry.runtime_data
    coordinator.data = None
    dati = await async_get_config_entry_diagnostics(hass, entry)
    assert dati["comunicazione"]["ultima_lettura"] is None
    assert dati["centrale"]["stato"] is None
    assert dati["zone"] == []
    assert entry.data[CONF_HOST] not in json.dumps(dati)
    assert str(entry.data[CONF_PORT]) not in json.dumps(dati)
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
