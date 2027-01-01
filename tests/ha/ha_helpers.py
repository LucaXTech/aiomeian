"""Costanti e funzioni condivise dai test dell'integrazione (non fixture).

Stanno qui e non in conftest.py perche' i moduli di test le importano, e un
`import conftest` sarebbe ambiguo (c'e' anche tests/conftest.py).
"""

from __future__ import annotations

import asyncio

from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.meian.const import CONF_CONTROL_OPERATIONS, DOMAIN
from emulator import PanelEmulator

#: MAC finto restituito dall'emulatore (GetNet): e' l'unique_id del dispositivo.
EMULATOR_MAC = "00:00:61:00:00:01"
#: PIN finto per i test della modalita' controllo
TEST_PIN = "4826"
ALL_CONTROL = ["arm_away", "arm_home", "disarm"]
ALARM = "alarm_control_panel.meian"
LAST_READ = "sensor.meian_last_successful_read"


def build_entry(emulator_or_port, *, options: dict | None = None,
                unique_id: str = EMULATOR_MAC, minor_version: int = 2) -> MockConfigEntry:
    """Voce di configurazione che punta all'emulatore invece che alla centrale."""
    port = getattr(emulator_or_port, "port", emulator_or_port)
    return MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: "127.0.0.1", CONF_PORT: port},
        options={CONF_CONTROL_OPERATIONS: []} if options is None else options,
        unique_id=unique_id,
        title="Meian",
        version=1,
        minor_version=minor_version,
    )


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def writes_received(emulator: PanelEmulator) -> list[str]:
    """Richieste di scrittura arrivate all'emulatore (qualunque Set*/Op*/Push)."""
    return [xml for xml in emulator.requests
            if any(f"<{tag}>" in xml for tag in
                   ("SetAlarmStatus", "SetByWay", "OpSwitch", "Push"))]


async def wait_for(hass: HomeAssistant, condition, rounds: int = 100) -> bool:
    """Aspetta che una condizione diventi vera dando fiato al loop (eventi push)."""
    for _ in range(rounds):
        await hass.async_block_till_done()
        if condition():
            return True
        await asyncio.sleep(0.02)
    return False


def meian_tasks() -> list[asyncio.Task]:
    """Task vivi della libreria (lettore e keepalive), per scovare orfani."""
    names = {"MeianClient._read_loop", "MeianClient._keepalive_loop"}
    return [t for t in asyncio.all_tasks()
            if not t.done() and t.get_coro().__qualname__ in names]
