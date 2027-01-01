# Modified 2027-01-01 by LucaXTech project contributors; original notices retained.
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.components.binary_sensor import BinarySensorDeviceClass

from . import iAlarmMkDataUpdateCoordinator

from .const import DOMAIN
from .libpyialarmmk.zone_state import flags
import logging

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]

    entities = []

    # Never remove registry entries automatically based on a single discovery.

    for sensor_id, sensor in coordinator.sensors.items():
        if len(sensor_id) == 0:
            continue
        entities.append(iAlarmMkBinarySensor(coordinator, sensor))

    async_add_entities(entities)


class iAlarmMkBinarySensor(
    CoordinatorEntity[iAlarmMkDataUpdateCoordinator], BinarySensorEntity
):
    """One independently assignable logical alarm zone."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, coordinator: iAlarmMkDataUpdateCoordinator, sensor):
        super().__init__(coordinator)
        self._sensor = sensor
        # Retain exactly the existing registry key and ID suggestion. Only
        # the logical device association and display name change.
        zone_name = str(sensor["zone"]["Name"])
        label = zone_name.strip()
        label = label[:1].upper() + label[1:]
        self._attr_unique_id = f"{coordinator.mac}_{sensor['id']}"
        self._attr_device_class = (
            BinarySensorDeviceClass.MOTION
            if "radar" in zone_name.lower()
            else BinarySensorDeviceClass.OPENING
        )
        self.entity_id = (
            f"binary_sensor.ialarmmk_{zone_name.lower().replace(' ', '_')}"
            f"_{sensor['id'].lower().replace(' ', '_')}"
        )
        # Each zone is the main entity of its own logical device. Do not reuse
        # the panel MAC connection or a shared device identifier. No parent
        # association: HA would prepend its name to unassigned child devices.
        # All devices remain grouped under the same config entry.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            manufacturer="iAlarm-MK",
            model="Alarm zone",
            name=label,
        )

    @property
    def _config(self) -> dict:
        """Return a merged dict of config_entry data + options."""
        merged = dict(self.coordinator.config_entry.data)
        merged.update(self.coordinator.config_entry.options or {})
        return merged

    @property
    def is_on(self):
        return self.coordinator.ialarmmk.is_sensor_open(self._sensor["id"])

    @property
    def available(self):
        return super().available and flags(self.coordinator.ialarmmk.get_sensor_status(self._sensor["id"])) is not None

    @property
    def extra_state_attributes(self):
        raw = self.coordinator.ialarmmk.get_sensor_status(self._sensor["id"])
        state = flags(raw)
        attrs = {
            "zone_number": self._sensor["index"] + 1,
            "raw_status": raw,
            "last_observed_transition": self._sensor.get("last_observed_transition"),
        }
        if state is not None:
            attrs.update(state)
            attrs["battery_warning"] = state["battery_low"]
            attrs["in_allarme"] = state["alarm"]
            attrs["non_risponde"] = state["loss"]
        return attrs

    async def async_will_remove_from_hass(self):
        # Remove from internal structures
        await super().async_will_remove_from_hass()
