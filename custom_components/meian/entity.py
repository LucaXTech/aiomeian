"""Base comune: tutte le entita' appartengono all'unico dispositivo centrale."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEVICE_NAME, DOMAIN
from .coordinator import MeianCoordinator


class MeianEntity(CoordinatorEntity[MeianCoordinator]):
    """Entita' agganciata alla centrale."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MeianCoordinator) -> None:
        super().__init__(coordinator)
        # Identita' stabile = unique_id della voce (il MAC verificato in setup),
        # mai l'IP: con il DHCP cambia, e finirebbe negli ID del registro.
        ident = coordinator.config_entry.unique_id or coordinator.config_entry.entry_id
        self._ident = ident
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, ident)},
            connections={(CONNECTION_NETWORK_MAC, coordinator.mac)} if coordinator.mac
            else set(),
            manufacturer="Shenzhen Meian Technology",
            name=DEVICE_NAME,
            model="Meian / iAlarm panel",
        )
