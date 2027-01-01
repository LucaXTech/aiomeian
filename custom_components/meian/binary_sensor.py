"""Un sensore per zona, piu' la batteria di quelle radio."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .aiomeian import Zone, ZoneFlag
from .const import ZONE_DEVICE_CLASS
from .coordinator import MeianConfigEntry, MeianCoordinator
from .entity import MeianEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MeianConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entita: list[BinarySensorEntity] = []
    for zona in coordinator.data.zones:
        entita.append(MeianZoneSensor(coordinator, zona))
        if zona.wireless:
            # la batteria ha senso solo dove c'e' una batteria: le zone cablate
            # non ne hanno una, e un sensore sempre "ok" e' rumore
            entita.append(MeianZoneBattery(coordinator, zona))
    async_add_entities(entita)


PARALLEL_UPDATES = 0


class _ZoneBase(MeianEntity):
    def __init__(self, coordinator: MeianCoordinator, zona: Zone) -> None:
        super().__init__(coordinator)
        self._numero = zona.number
        self._attr_name = zona.name or f"Zona {zona.number}"

    @property
    def _zona(self) -> Zone | None:
        dati = self.coordinator.data
        if dati is None:
            return None
        return next((z for z in dati.zones if z.number == self._numero), None)


class MeianZoneSensor(_ZoneBase, BinarySensorEntity):
    """Aperta / chiusa, oppure movimento rilevato."""

    def __init__(self, coordinator: MeianCoordinator, zona: Zone) -> None:
        super().__init__(coordinator, zona)
        self._attr_unique_id = f"{self._ident}-zone-{zona.number}"
        classe = ZONE_DEVICE_CLASS.get(zona.type_id or 0)
        if classe:
            self._attr_device_class = BinarySensorDeviceClass(classe)

    @property
    def is_on(self) -> bool | None:
        zona = self._zona
        return None if zona is None else zona.open

    @property
    def extra_state_attributes(self) -> dict:
        zona = self._zona
        if zona is None:
            return {}
        return {
            "numero_zona": zona.number,
            "tipo": zona.type_name,
            "esclusa": bool(zona.flags & ZoneFlag.BYPASS),
            "in_allarme": bool(zona.flags & ZoneFlag.ALARM),
            "radio": zona.wireless,
            "non_risponde": zona.lost,
        }


class MeianZoneBattery(_ZoneBase, BinarySensorEntity):
    """Batteria scarica di un sensore radio.

    Non esiste un comando per chiederlo: e' un bit della maschera di stato che
    leggiamo gia' per sapere se la zona e' aperta.
    """

    _attr_device_class = BinarySensorDeviceClass.BATTERY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: MeianCoordinator, zona: Zone) -> None:
        super().__init__(coordinator, zona)
        self._attr_unique_id = f"{self._ident}-battery-{zona.number}"
        # nome tradotto ("<zona> batteria"): via il nome fisso messo da _ZoneBase
        del self._attr_name
        self._attr_translation_key = "zone_battery"
        self._attr_translation_placeholders = {"zone": zona.name or str(zona.number)}

    @property
    def is_on(self) -> bool | None:
        zona = self._zona
        return None if zona is None else zona.low_battery
