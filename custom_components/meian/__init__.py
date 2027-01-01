"""Integrazione Home Assistant per le centrali Meian / iAlarm."""

from __future__ import annotations

import logging

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir

from .aiomeian import MeianError
from .const import (
    CONF_CONTROL_OPERATIONS,
    CONF_DISARM_PIN,
    DOMAIN,
    ISSUE_CONTROL_DISABLED,
)
from .coordinator import MeianConfigEntry, MeianCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.EVENT,
    Platform.SENSOR,
]


async def async_setup_entry(hass: HomeAssistant, entry: MeianConfigEntry) -> bool:
    coordinator = MeianCoordinator(hass, entry)
    try:
        await coordinator.async_prepare()
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryNotReady:
        await coordinator.async_shutdown()
        raise
    except MeianError as err:
        # La centrale sparisce dalla rete per motivi normalissimi (blackout, riavvio
        # del modulo IP). ConfigEntryNotReady dice a Home Assistant di riprovare da
        # solo, con le sue attese crescenti, invece di marcare l'integrazione rotta.
        await coordinator.async_shutdown()
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="cannot_connect",
            translation_placeholders={"error": str(err)},
        ) from err
    except BaseException:
        await coordinator.async_shutdown()
        raise

    entry.runtime_data = coordinator

    async def _on_stop(_event: Event) -> None:
        # All'arresto Home Assistant non scarica le integrazioni: senza questo il
        # socket e il task lettore resterebbero vivi fino alla fine del processo.
        await coordinator.async_shutdown()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _on_stop))
    # cambiare le opzioni (sola lettura/controllo, PIN) ricarica l'integrazione:
    # client, politica e funzioni del pannello nascono di nuovo, coerenti
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: MeianConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: MeianConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        # gia' registrato dal coordinator su async_on_unload; qui e' esplicito
        # e idempotente, cosi' l'ordine "prima le entita', poi il socket" e' certo
        await entry.runtime_data.async_shutdown()
    return unloaded


async def async_migrate_entry(hass: HomeAssistant, entry: MeianConfigEntry) -> bool:
    """1.1 -> 1.2: il controllo diventa una scelta esplicita.

    Fino alla 1.1 inserimento e disinserimento erano sempre attivi. Dalla 1.2 la
    sola lettura e' il default, anche per chi aggiorna: il controllo si riattiva
    dalle opzioni, scegliendo le operazioni e (per il disinserimento) un PIN.
    Il cambio non e' silenzioso: resta una segnalazione nelle Riparazioni.
    """
    if entry.version > 1:
        return False   # downgrade da una versione futura: non si indovina
    if entry.version == 1 and entry.minor_version < 2:
        had_pin = bool(entry.options.get(CONF_DISARM_PIN))
        # Il PIN si conserva solo dove il disinserimento e' ammesso: qui non lo e'.
        hass.config_entries.async_update_entry(
            entry, options={CONF_CONTROL_OPERATIONS: []}, minor_version=2)
        # nella 1.1 il controllo era sempre attivo: chi aggiorna lo perde, e lo
        # deve sapere
        ir.async_create_issue(
            hass, DOMAIN, f"{ISSUE_CONTROL_DISABLED}_{entry.entry_id}",
            is_fixable=False, is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_CONTROL_DISABLED,
        )
        _LOGGER.info("voce %s migrata alla 1.2: sola lettura (PIN rimosso: %s)",
                     entry.entry_id, had_pin)
    return True
