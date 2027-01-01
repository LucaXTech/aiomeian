"""Freschezza: quando e' stata letta l'ultima volta, davvero, la centrale.

`sensor.meian_last_successful_read` e' il contratto delle entità: la sua
politica di presenza/auto-inserimento si blocca se questo valore e' piu' vecchio
di 180 secondi. Regole (docs/HA_CONTRACT.md):

- avanza SOLO con un giro di lettura completo e riuscito (`PanelData.read_at`);
- connessione, keepalive, push, config flow non lo toccano;
- nessun RestoreEntity: dopo un riavvio o una ricarica vale "sconosciuto" finche'
  non arriva una lettura vera in questo processo;
- se le letture si fermano il valore resta quello che era, e invecchia: l'entita'
  NON diventa indisponibile per un guasto di comunicazione, perche' un'eta' che
  cresce e' proprio l'informazione che serve.
"""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import LAST_READ_ENTITY_ID
from .coordinator import MeianConfigEntry, MeianCoordinator
from .entity import MeianEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MeianConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([MeianLastReadSensor(entry.runtime_data)])


class MeianLastReadSensor(MeianEntity, SensorEntity):
    """Istante dell'ultima lettura autorevole dello stato della centrale."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "last_successful_read"

    def __init__(self, coordinator: MeianCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{self._ident}-last_successful_read"
        self.entity_id = LAST_READ_ENTITY_ID

    @property
    def available(self) -> bool:
        # disponibile appena c'e' una prova; un guasto successivo non la cancella
        return self.coordinator.data is not None

    @property
    def native_value(self) -> datetime | None:
        data = self.coordinator.data
        return None if data is None else data.read_at
