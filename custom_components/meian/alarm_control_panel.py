"""Il pannello d'allarme: stato sempre, comandi solo se scelti esplicitamente.

Sola lettura (default): il pannello mostra lo stato, non dichiara funzioni di
inserimento ne' un tastierino, e ogni servizio (compreso `alarm_disarm`, che Home
Assistant registra comunque per tutti i pannelli) viene rifiutato prima di
arrivare alla libreria. Sotto c'e' comunque la politica di accesso del client,
che nega la scrittura prima di scrivere un byte: due cancelli indipendenti.

Controllo (opzione esplicita): solo le operazioni della lista bianca scelta
nelle opzioni; il disinserimento richiede sempre il PIN.
"""

from __future__ import annotations

import hmac

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .aiomeian import (
    CommandRejected,
    MeianError,
    OperationDenied,
    PanelStatus,
    WriteOutcomeUnknown,
    ZoneFlag,
)
from .const import (
    ALARM_ENTITY_ID,
    CONTROL_ARM_AWAY,
    CONTROL_ARM_HOME,
    CONTROL_DISARM,
    DOMAIN,
)
from .coordinator import MeianConfigEntry, MeianCoordinator
from .entity import MeianEntity

#: 0 = nessun semaforo di Home Assistant sulle chiamate di servizio. NON 1: HA
#: userebbe lo stesso semaforo per i servizi, e un disinserimento resterebbe in
#: coda dietro un inserimento a cui la centrale non ha ancora risposto — cioe'
#: il guasto visto sul campo che la precedenza della libreria risolve. La
#: serializzazione sul filo la fa gia' la libreria (una richiesta per volta).
PARALLEL_UPDATES = 0

STATI = {
    PanelStatus.DISARMED: AlarmControlPanelState.DISARMED,
    PanelStatus.ARMED_AWAY: AlarmControlPanelState.ARMED_AWAY,
    PanelStatus.ARMED_STAY: AlarmControlPanelState.ARMED_HOME,
    PanelStatus.TRIGGERED: AlarmControlPanelState.TRIGGERED,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MeianConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([MeianAlarmPanel(entry.runtime_data)])


class MeianAlarmPanel(MeianEntity, AlarmControlPanelEntity):
    """La centrale come pannello d'allarme."""

    _attr_name = None      # prende il nome del dispositivo
    _attr_code_arm_required = False

    def __init__(self, coordinator: MeianCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{self._ident}-panel"
        self.entity_id = ALARM_ENTITY_ID
        operations = coordinator.control_operations
        features = AlarmControlPanelEntityFeature(0)
        if CONTROL_ARM_AWAY in operations:
            features |= AlarmControlPanelEntityFeature.ARM_AWAY
        if CONTROL_ARM_HOME in operations:
            features |= AlarmControlPanelEntityFeature.ARM_HOME
        self._attr_supported_features = features
        # Il tastierino compare solo se il disinserimento e' ammesso (e allora il
        # PIN c'e' per forza, lo impone l'options flow). In sola lettura niente.
        self._attr_code_format = (
            CodeFormat.NUMBER if CONTROL_DISARM in operations else None)
        #: Stato "ottimistico": dopo una conferma ESPLICITA della centrale (Err=0)
        #: si mostra subito lo stato richiesto. Mai dopo un esito ignoto. Lo
        #: azzera la prima lettura fresca (vedi _handle_coordinator_update).
        self._optimistic: AlarmControlPanelState | None = None

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        if self._optimistic is not None:
            return self._optimistic
        coordinator = self.coordinator
        if not coordinator.state_is_authoritative():
            # dopo una scrittura ambigua, o con una lettura troppo vecchia, lo
            # stato e' "sconosciuto": mai l'ultimo valore spacciato per attuale
            return None
        data = coordinator.data
        if data.triggered:
            return AlarmControlPanelState.TRIGGERED
        return STATI.get(data.status)

    @callback
    def _handle_coordinator_update(self) -> None:
        # una lettura fresca dalla centrale ha la precedenza sullo stato ottimistico
        self._optimistic = None
        super()._handle_coordinator_update()

    @property
    def extra_state_attributes(self) -> dict:
        dati = self.coordinator.data
        if dati is None:
            return {}
        escluse = [z.name or z.number for z in dati.zones if z.flags & ZoneFlag.BYPASS]
        aperte = [z.name or z.number for z in dati.zones if z.open]
        attributi = {
            "zone_aperte": aperte,
            "zone_escluse": escluse,
            "sola_lettura": not self.coordinator.control_operations,
        }
        if dati.last_event:
            attributi["ultimo_evento"] = str(dati.last_event)
        return attributi

    # ---------------------------------------------------------------- servizi
    def _require(self, operation: str) -> None:
        """Primo cancello: l'operazione deve essere nella lista bianca."""
        if operation not in self.coordinator.control_operations:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="read_only",
                translation_placeholders={"operation": operation},
            )

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        self._require(CONTROL_DISARM)
        pin = self.coordinator.disarm_pin
        # Senza PIN configurato il disinserimento non parte: l'options flow non
        # permette di arrivarci, ma una voce modificata a mano non deve bastare.
        if not pin or not isinstance(code, str) or not hmac.compare_digest(
                code.encode(), pin.encode()):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="invalid_pin")
        await self._command(CONTROL_DISARM, self.coordinator.panel.disarm,
                            AlarmControlPanelState.DISARMED)

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        self._require(CONTROL_ARM_AWAY)
        await self._command(CONTROL_ARM_AWAY, self.coordinator.panel.arm_away,
                            AlarmControlPanelState.ARMED_AWAY)

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        self._require(CONTROL_ARM_HOME)
        await self._command(CONTROL_ARM_HOME, self.coordinator.panel.arm_stay,
                            AlarmControlPanelState.ARMED_HOME)

    async def _command(self, operation: str, action,
                       expected: AlarmControlPanelState) -> None:
        coordinator = self.coordinator
        try:
            await action()
        except OperationDenied as err:
            # secondo cancello (politica del client): non dovrebbe mai scattare
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="read_only",
                translation_placeholders={"operation": operation},
            ) from err
        except WriteOutcomeUnknown as err:
            # Partito, non confermato: la centrale PUO' averlo eseguito. Non si
            # ritenta; lo stato diventa sconosciuto finche' una lettura successiva
            # non dice com'e' davvero, e resta una segnalazione nelle Riparazioni.
            coordinator.async_mark_uncertain(operation)
            await coordinator.async_request_refresh()
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="outcome_unknown",
                translation_placeholders={"operation": operation},
            ) from err
        except CommandRejected as err:
            await coordinator.async_request_refresh()
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_rejected",
                translation_placeholders={"operation": operation},
            ) from err
        except MeianError as err:
            # non partito (connessione impossibile prima della scrittura)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_not_sent",
                translation_placeholders={"operation": operation},
            ) from err
        # confermato dalla centrale: feedback immediato, poi la rilettura conferma
        self._optimistic = expected
        self.async_write_ha_state()
        await coordinator.async_request_refresh()
