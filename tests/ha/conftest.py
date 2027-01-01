"""Fixture per i test dell'integrazione Home Assistant.

Nessun mock della centrale: le prove girano contro l'emulatore vero
(`tests/emulator.py`) in ascolto su 127.0.0.1, cosi' l'integrazione parla il
protocollo reale dall'inizio alla fine. L'emulatore e' l'unica "centrale" che i
test toccano: nessun dispositivo reale, nessuna rete fuori da localhost.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
import pytest_asyncio
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.meian.const import CONF_CONTROL_OPERATIONS, CONF_DISARM_PIN
from emulator import PanelEmulator
from ha_helpers import ALL_CONTROL, EMULATOR_MAC, TEST_PIN, build_entry, setup_entry


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Senza questa fixture Home Assistant non carica le integrazioni custom."""
    yield


@pytest.fixture(autouse=True)
def _enable_sockets(socket_enabled):
    """L'emulatore usa socket TCP veri su localhost: vanno riabilitati."""
    yield


@pytest_asyncio.fixture
async def emulator():
    """Una centrale finta in ascolto su una porta locale libera."""
    emu = await PanelEmulator().start()
    try:
        yield emu
    finally:
        await emu.stop()


@pytest.fixture
def emulator_mac() -> str:
    return EMULATOR_MAC


@pytest.fixture
def make_entry() -> Callable[..., MockConfigEntry]:
    return build_entry


@pytest_asyncio.fixture
async def setup_meian(hass: HomeAssistant, emulator: PanelEmulator):
    """Integrazione avviata IN SOLA LETTURA (il default) contro l'emulatore."""
    entry = await setup_entry(hass, build_entry(emulator))
    try:
        yield entry, emulator
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest_asyncio.fixture
async def setup_control(hass: HomeAssistant, emulator: PanelEmulator):
    """Integrazione con il controllo esplicitamente attivato (tutte e tre le
    operazioni ammesse, PIN impostato). Solo contro l'emulatore."""
    entry = await setup_entry(hass, build_entry(
        emulator, options={CONF_CONTROL_OPERATIONS: ALL_CONTROL,
                           CONF_DISARM_PIN: TEST_PIN}))
    try:
        yield entry, emulator
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
