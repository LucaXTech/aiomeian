# Added 2027-01-01 by LucaXTech project contributors.
"""Diagnostic timestamp for the last complete, authenticated snapshot."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers import device_registry
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([LastSuccessfulRead(coordinator)])


class LastSuccessfulRead(CoordinatorEntity, SensorEntity):
    _attr_name = "iAlarm MK Last Successful Read"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.mac}-last-successful-read"
        self.entity_id = "sensor.ialarm_mk_last_successful_read"
        self._attr_device_info = DeviceInfo(
            manufacturer="iAlarm-MK",
            name="iAlarm-MK",
            connections={(device_registry.CONNECTION_NETWORK_MAC, coordinator.mac)},
        )

    @property
    def native_value(self):
        return self.coordinator.last_successful_read

    @property
    def available(self):
        # A failed read must not manufacture a new timestamp. Keep the last
        # real value visible so consumers can measure its increasing age.
        return self.native_value is not None
