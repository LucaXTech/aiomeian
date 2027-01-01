# Modified 2027-01-01 by LucaXTech project contributors; original notices retained.
"""Interfaces with iAlarmMk control panels."""

from __future__ import annotations

import logging
from . import libpyialarmmk as ipyialarmmk

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)


from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_CODE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import iAlarmMkDataUpdateCoordinator
from .const import DOMAIN, ATTR_CODE_DISARM_REQUIRED
from .libpyialarmmk.zone_state import flags

_LOGGER = logging.getLogger(__name__)


IALARMMK_TO_HASS = {
    ipyialarmmk.iAlarmMkInterface.ARMED_AWAY: AlarmControlPanelState.ARMED_AWAY,
    ipyialarmmk.iAlarmMkInterface.ARMED_STAY: AlarmControlPanelState.ARMED_HOME,
    ipyialarmmk.iAlarmMkInterface.DISARMED: AlarmControlPanelState.DISARMED,
    ipyialarmmk.iAlarmMkInterface.TRIGGERED: AlarmControlPanelState.TRIGGERED,
    ipyialarmmk.iAlarmMkInterface.ALARM_ARMING: AlarmControlPanelState.ARMING,
    ipyialarmmk.iAlarmMkInterface.UNAVAILABLE: None,
}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up a iAlarm-MK alarm control panel based on a config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([iAlarmMkPanel(coordinator)])


class iAlarmMkPanel(
    CoordinatorEntity[iAlarmMkDataUpdateCoordinator], AlarmControlPanelEntity
):
    """Representation of an iAlarm-MK device."""

    _attr_supported_features = (
        AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.ARM_AWAY
    )
    _attr_name = "iAlarm-MK"
    _attr_icon = "mdi:security"

    def __init__(self, coordinator: iAlarmMkDataUpdateCoordinator) -> None:
        """Initialize the alarm panel."""
        super().__init__(coordinator)
        self._attr_unique_id = coordinator.mac
        self._attr_code_arm_required = False
        self._attr_code_format = None
        self._attr_code = self._config.get(CONF_CODE)
        self._attr_device_info = DeviceInfo(
            manufacturer="iAlarm-MK",
            name=self.name,
            connections={(device_registry.CONNECTION_NETWORK_MAC, coordinator.mac)},
        )
        self.logger = _LOGGER

#    @property
#    def state(self) -> AlarmControlPanelState | None:
#        """Return the state of the device."""
#        return IALARMMK_TO_HASS.get(self.coordinator.state)

    @property
    def _config(self) -> dict:
        """Return a merged dict of config_entry data + options."""
        merged = dict(self.coordinator.config_entry.data)
        merged.update(self.coordinator.config_entry.options or {})
        return merged

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        """Return the state of the device."""
        return IALARMMK_TO_HASS.get(self.coordinator.state)

    @property
    def available(self):
        return super().available and self.alarm_state is not None

    def _require_configured_code(self, code):
        if self._config.get(ATTR_CODE_DISARM_REQUIRED, False):
            expected = self._config.get(CONF_CODE)
            if expected is None or code is None or str(code) != str(expected):
                raise HomeAssistantError("Invalid or missing alarm code")

    def alarm_disarm(self, code=None):
        self._require_configured_code(code)
        try:
            self.coordinator.ialarmmk.disarm()
        except Exception as ex:
            raise HomeAssistantError("iAlarm-MK disarm not confirmed") from ex

    def alarm_arm_home(self, code=None):
        if self.alarm_state != AlarmControlPanelState.DISARMED:
            self._require_configured_code(code)
        try:
            self.coordinator.ialarmmk.arm_stay()
        except Exception as ex:
            raise HomeAssistantError("iAlarm-MK arm home not confirmed") from ex

    def alarm_arm_away(self, code=None):
        if self.alarm_state != AlarmControlPanelState.DISARMED:
            self._require_configured_code(code)
        try:
            self.coordinator.ialarmmk.arm_away()
        except Exception as ex:
            raise HomeAssistantError("iAlarm-MK arm away not confirmed") from ex

    @property
    def code_arm_required(self):
        """Whether the code is required for arm actions."""
        # if not self._config or ATTR_CODE_ARM_REQUIRED not in self._config:
        #    return True  # assume code is needed (conservative approach)
        try:
            if (IALARMMK_TO_HASS.get(self.coordinator.state)!= AlarmControlPanelState.DISARMED):
                return self._config.get(ATTR_CODE_DISARM_REQUIRED, False)
        except:
            self.logger.debug("iAlarm-MK Unable to get code_arm_required", exc_info=True)

        return self._attr_code_arm_required

    @property
    def code_format(self):
        """Advertise a numeric keypad whenever disarm protection is configured."""
        return CodeFormat.NUMBER if self._config.get(ATTR_CODE_DISARM_REQUIRED, False) else None

    @property
    def extra_state_attributes(self):
        """Publish the complete-read timestamp with the panel state itself."""
        read_at = self.coordinator.last_successful_read
        attrs = {
            "last_successful_read": read_at.isoformat() if self.available and read_at else None,
            "zone_aperte": None,
            "zone_escluse": None,
        }
        if not self.available or not self.coordinator.sensors:
            return attrs
        result = []
        for sensor in self.coordinator.sensors.values():
            state = flags(self.coordinator.ialarmmk.get_sensor_status(sensor["id"]))
            if state is None:
                return attrs
            result.append((sensor["zone"]["Name"], state))
        attrs.update({
            "zone_aperte": [name for name, state in result if state["in_use"] and state["fault"]],
            "zone_escluse": [name for name, state in result if state["in_use"] and state["bypassed"]],
        })
        return attrs

    def _get_code(self,code: str | None = None) -> int:
        """Return code if set."""
        try:
            return int(code)
        except:
            return 0
