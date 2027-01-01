"""Gli eventi della centrale, come entita' Event di Home Assistant.

E' la traduzione piu' fedele di quello che fa la centrale: non uno stato che si
legge, ma qualcosa che accade e che va raccontato nel momento in cui accade.

`event_type` e' una chiave STABILE (`perimeter_alarm`, `disarm`, ...), una per
codice Contact ID (`aiomeian.const.CID_EVENT_KEYS`): le automazioni dipendono solo
da quella. Il nome leggibile arriva dalle traduzioni; il codice grezzo resta
nell'attributo `codice`.
"""

from __future__ import annotations

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .aiomeian.const import CID_EVENT_KEYS, UNKNOWN_EVENT_KEY
from .coordinator import MeianConfigEntry, MeianCoordinator
from .entity import MeianEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MeianConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([MeianEventEntity(entry.runtime_data)])


class MeianEventEntity(MeianEntity, EventEntity):
    """Ultimo evento annunciato dalla centrale."""

    _attr_translation_key = "events"
    _attr_device_class = EventDeviceClass.BUTTON
    _attr_event_types = sorted({*CID_EVENT_KEYS.values(), UNKNOWN_EVENT_KEY})

    def __init__(self, coordinator: MeianCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{self._ident}-events"
        self._visto = None

    @callback
    def _handle_coordinator_update(self) -> None:
        evento = self.coordinator.data.last_event if self.coordinator.data else None
        if evento is not None and evento is not self._visto:
            self._visto = evento
            self._trigger_event(
                evento.key,
                {
                    "codice": evento.code,
                    "zona": evento.zone,
                    "nome_zona": evento.name,
                    "orario_centrale": evento.time.isoformat() if evento.time else None,
                },
            )
        super()._handle_coordinator_update()
