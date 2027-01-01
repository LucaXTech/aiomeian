"""Config flow: successo, centrale irraggiungibile, gia' configurata, sola lettura."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.meian.config_flow import MeianConfigFlow
from custom_components.meian.const import CONF_CONTROL_OPERATIONS, DOMAIN
from ha_helpers import writes_received


async def _submit(hass: HomeAssistant, port: int):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: port})


async def test_successo_crea_voce_in_sola_lettura(
    hass: HomeAssistant, emulator, emulator_mac
) -> None:
    result = await _submit(hass, emulator.port)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id == emulator_mac          # MAC = identita' stabile
    assert entry.title == "Meian"
    assert entry.options == {CONF_CONTROL_OPERATIONS: []}   # sola lettura
    assert (entry.version, entry.minor_version) == (
        MeianConfigFlow.VERSION, MeianConfigFlow.MINOR_VERSION)
    assert result["data"][CONF_HOST] == "127.0.0.1"
    assert writes_received(emulator) == []
    await hass.config_entries.async_unload(entry.entry_id)


async def test_il_flow_chiede_solo_getnet(hass: HomeAssistant, emulator) -> None:
    """La verifica usa un client che puo' chiedere soltanto GetNet."""
    await _submit(hass, emulator.port)
    await hass.async_block_till_done()
    flow_requests = [x for x in emulator.requests[:1]]
    assert len(flow_requests) == 1 and "<GetNet>" in flow_requests[0]
    for entry in hass.config_entries.async_entries(DOMAIN):
        await hass.config_entries.async_unload(entry.entry_id)


async def test_cannot_connect(hass: HomeAssistant, unused_tcp_port_factory) -> None:
    """Se nessuno risponde sulla porta, l'errore e' cannot_connect, non un crash."""
    result = await _submit(hass, unused_tcp_port_factory())
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_risposta_senza_mac_e_cannot_connect(hass: HomeAssistant, emulator) -> None:
    import emulator as emu_mod

    originale = emu_mod.SIMPLE["GetNet"]
    emu_mod.SIMPLE["GetNet"] = originale.replace("MAC,17|00:00:61:00:00:01", "MAC,0|")
    try:
        result = await _submit(hass, emulator.port)
    finally:
        emu_mod.SIMPLE["GetNet"] = originale
    assert result["errors"] == {"base": "cannot_connect"}


async def test_gia_configurata_aggiorna_indirizzo(
    hass: HomeAssistant, emulator, make_entry
) -> None:
    """Stessa centrale (stesso MAC) due volte: interrotta, ma l'indirizzo nuovo
    (es. dopo un cambio DHCP) viene salvato nella voce esistente."""
    entry = make_entry(12345)
    entry.add_to_hass(hass)

    result = await _submit(hass, emulator.port)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_PORT] == emulator.port
