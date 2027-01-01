"""Una sola connessione alla centrale, condivisa da tutte le entita'.

Il cuore dell'integrazione: la connessione resta aperta e gli eventi della
centrale entrano in Home Assistant nel momento in cui succedono. Il giro di
lettura periodico c'e' lo stesso, ma serve solo a riallineare — non e' il modo
in cui si scopre che e' successo qualcosa.

E' il motivo per cui nel manifest c'e' `iot_class: local_push` e non
`local_polling` come nell'integrazione ufficiale iAlarm.

Freschezza (contratto delle entità, vedi docs/HA_CONTRACT.md): l'unico
evento che produce un `read_at` nuovo e' un giro di lettura COMPLETO e riuscito
(`GetAlarmStatus` con uno stato valido + `GetByWay`). Connessione aperta,
keepalive, push, config flow, letture d'altro tipo: nessuno di questi tocca
`read_at`. Il valore nasce con il coordinator, quindi un riavvio o una
ricarica ripartono da "nessuna lettura".
"""

from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .aiomeian import (
    DEFAULT_PORT,
    AccessPolicy,
    Event,
    MeianClient,
    MeianError,
    Panel,
    PanelStatus,
    Zone,
    ZoneFlag,
)
from .const import (
    ALARM_EVENT_CODES,
    CONF_CONTROL_OPERATIONS,
    CONF_DISARM_PIN,
    CONTROL_OPERATIONS,
    DOMAIN,
    HA_READS,
    ISSUE_OUTCOME_UNKNOWN,
    RECONNECT_MAX_SECONDS,
    RECONNECT_MIN_SECONDS,
    SCAN_INTERVAL_SECONDS,
    STABLE_CONNECTION_SECONDS,
    STALE_AFTER_SECONDS,
)

_LOGGER = logging.getLogger(__name__)

type MeianConfigEntry = ConfigEntry[MeianCoordinator]


def control_operations(entry: ConfigEntry) -> frozenset[str]:
    """Operazioni ammesse dalle opzioni; quelle sconosciute si ignorano (negate)."""
    chosen = entry.options.get(CONF_CONTROL_OPERATIONS) or []
    return frozenset(op for op in chosen if op in CONTROL_OPERATIONS)


def build_policy(operations: frozenset[str]) -> AccessPolicy:
    """Politica del client: sola lettura salvo operazioni elencate nelle opzioni."""
    if not operations:
        return AccessPolicy.read_only(reads=HA_READS)
    return AccessPolicy.control(*(CONTROL_OPERATIONS[op] for op in sorted(operations)),
                                reads=HA_READS)


@dataclass(frozen=True, slots=True)
class PanelData:
    """Fotografia dell'impianto, pubblicata tutta insieme.

    Immutabile: un push o una lettura producono una fotografia nuova, mai una
    modifica a meta' di quella che le entita' stanno leggendo.
    """

    status: PanelStatus
    #: istante (UTC) della risposta a GetAlarmStatus del giro che ha prodotto
    #: questa fotografia. Lo stato non e' mai piu' vecchio di cosi'.
    read_at: datetime
    zones: tuple[Zone, ...] = field(default_factory=tuple)
    last_event: Event | None = None

    @property
    def triggered(self) -> bool:
        """Allarme in corso: una zona in allarme mentre l'impianto e' inserito.

        La centrale non lo dice in `GetAlarmStatus`, che resta su ARM: va dedotto
        dai bit delle zone, come fa anche pyialarm.
        """
        if self.status is PanelStatus.TRIGGERED:
            return True
        if self.status not in (PanelStatus.ARMED_AWAY, PanelStatus.ARMED_STAY):
            return False
        return any(zone.flags & ZoneFlag.ALARM for zone in self.zones)

    def age(self, now: datetime | None = None) -> float:
        return ((now or dt_util.utcnow()) - self.read_at).total_seconds()


class MeianCoordinator(DataUpdateCoordinator[PanelData]):
    """Tiene la connessione, ascolta gli eventi, rilegge lo stato ogni tanto."""

    def __init__(self, hass: HomeAssistant, entry: MeianConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
            # Un push non fa partire subito una rilettura: la centrale ne manda
            # spesso due o tre di fila (allarme, esclusione, stato) e interrogarla
            # mentre e' occupata e' il modo migliore per farsi ignorare. Il
            # debouncer e' quello del coordinator: si spegne con lui allo scarico.
            request_refresh_debouncer=Debouncer(
                hass, _LOGGER, cooldown=1.5, immediate=False),
            always_update=True,
        )
        self.control_operations = control_operations(entry)
        self.client = MeianClient(
            entry.data[CONF_HOST],
            entry.data.get(CONF_PORT, DEFAULT_PORT),
            uid=entry.data.get(CONF_USERNAME),
            password=entry.data.get(CONF_PASSWORD),
            policy=build_policy(self.control_operations),
        )
        self.panel = Panel(self.client)
        self.mac: str | None = None
        self._zone_config: tuple[Zone, ...] = ()
        self._remove_push: CALLBACK_TYPE | None = None
        self._remove_disconnect: CALLBACK_TYPE | None = None
        self._cancel_reconnect: CALLBACK_TYPE | None = None
        self._reconnect_attempt = 0
        self._stopping = False
        #: dopo una scrittura dall'esito ignoto lo stato non si afferma piu'
        #: finche' una lettura successiva a questo istante non lo riconferma
        self.uncertain_since: datetime | None = None
        #: diagnostica: riconnessioni pianificate dopo cadute spontanee
        self.reconnects_scheduled = 0

    @property
    def disarm_pin(self) -> str:
        """PIN configurato (stringa vuota se nessuno). Mai da registrare nei log."""
        return (self.config_entry.options.get(CONF_DISARM_PIN) or "").strip()

    # ---------------------------------------------------------------- ciclo vita
    async def async_prepare(self) -> None:
        """Apre la connessione, verifica l'identita' e si mette in ascolto."""
        await self.client.connect()
        info = await self.panel.info()
        self.mac = info.get("Mac") or None
        expected = self.config_entry.unique_id
        if expected and self.mac and self.mac.lower() != expected.lower():
            # L'indirizzo ora risponde con un'altra centrale (DHCP): mostrarne lo
            # stato come se fosse la nostra sarebbe peggio che non mostrare nulla.
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="unexpected_device")
        self._remove_push = self.client.on_push(self._handle_push_payload)
        self._remove_disconnect = self.client.on_disconnect(self._handle_disconnect)

    async def async_shutdown(self) -> None:
        """Chiude tutto. Idempotente: scarico, arresto di HA e setup fallito."""
        self._stopping = True
        self._cancel_reconnect_timer()
        for remove in (self._remove_push, self._remove_disconnect):
            if remove:
                remove()
        self._remove_push = self._remove_disconnect = None
        await self.client.close()
        await super().async_shutdown()

    # ---------------------------------------------------------------- push
    @callback
    def _handle_push_payload(self, payload: dict) -> None:
        """Chiamata dal task lettore della libreria, per ogni evento spontaneo.

        Il push aggiorna subito quello che si vede (evento, zona in allarme) ma
        NON e' una lettura dello stato: `read_at` resta quello di prima e la
        disponibilita' non cambia. Poi chiede una rilettura (debounced).
        """
        if self._stopping:
            return
        event = Event.from_push(payload)
        if event is None:
            return
        # niente nomi di zona nei log: dicono dove si abita
        _LOGGER.debug("evento dalla centrale: codice %s, zona %s", event.code, event.zone)

        if self.data is not None:
            # Lo stato visibile cambia subito; la rilettura che arriva dopo
            # conferma. Aspettare il giro di polling per mostrare un allarme
            # sarebbe esattamente il difetto che questa integrazione evita.
            zones = self.data.zones
            if event.code in ALARM_EVENT_CODES:
                zones = tuple(
                    dataclasses.replace(z, flags=z.flags | ZoneFlag.ALARM)
                    if z.number == event.zone else z
                    for z in zones
                )
            self.data = dataclasses.replace(self.data, zones=zones, last_event=event)
            self.async_update_listeners()

        self.config_entry.async_create_background_task(
            self.hass, self.async_request_refresh(), "meian: rilettura dopo push")

    # ---------------------------------------------------------------- riconnessione
    @callback
    def _handle_disconnect(self) -> None:
        """La connessione e' caduta da sola: si riprende ad ascoltare presto, ma
        con attese crescenti e un solo timer alla volta."""
        if self._stopping:
            return
        loop_time = self.hass.loop.time()
        since = self.client.connected_since
        if since is not None and loop_time - since >= STABLE_CONNECTION_SECONDS:
            self._reconnect_attempt = 0
        delay = min(RECONNECT_MAX_SECONDS,
                    RECONNECT_MIN_SECONDS * 2 ** self._reconnect_attempt)
        self._reconnect_attempt += 1
        self._cancel_reconnect_timer()
        self.reconnects_scheduled += 1
        _LOGGER.info("connessione alla centrale caduta: nuova lettura tra %.0f s", delay)
        self._cancel_reconnect = async_call_later(
            self.hass, delay, HassJob(self._reconnect_now, cancel_on_shutdown=True))

    @callback
    def _reconnect_now(self, _now: datetime) -> None:
        self._cancel_reconnect = None
        if self._stopping:
            return
        self.config_entry.async_create_background_task(
            self.hass, self.async_request_refresh(), "meian: riconnessione")

    @callback
    def _cancel_reconnect_timer(self) -> None:
        if self._cancel_reconnect:
            self._cancel_reconnect()
            self._cancel_reconnect = None

    @property
    def reconnect_pending(self) -> bool:
        return self._cancel_reconnect is not None

    # ---------------------------------------------------------------- scritture
    @callback
    def async_mark_uncertain(self, operation: str) -> None:
        """Una scrittura e' partita senza conferma: lo stato non e' piu' noto."""
        self.uncertain_since = dt_util.utcnow()
        ir.async_create_issue(
            self.hass, DOMAIN, f"{ISSUE_OUTCOME_UNKNOWN}_{self.config_entry.entry_id}",
            is_fixable=False, is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_OUTCOME_UNKNOWN,
            translation_placeholders={"operation": operation},
        )
        self.async_update_listeners()

    @callback
    def _clear_uncertain(self) -> None:
        self.uncertain_since = None
        ir.async_delete_issue(
            self.hass, DOMAIN, f"{ISSUE_OUTCOME_UNKNOWN}_{self.config_entry.entry_id}")

    # ---------------------------------------------------------------- stato
    def state_is_authoritative(self) -> bool:
        """Lo stato in `data` si puo' presentare come stato del pannello?"""
        data = self.data
        if data is None or not self.last_update_success:
            return False
        if self.uncertain_since is not None:
            return False
        return data.age() <= STALE_AFTER_SECONDS

    async def _async_update_data(self) -> PanelData:
        try:
            if not self._zone_config:
                # nomi e tipi cambiano solo quando qualcuno riconfigura la
                # centrale: si leggono una volta, non a ogni giro
                zones = await self.panel.zones()
                self._zone_config = tuple(await self.panel.wireless_status(zones))

            status = await self.panel.status()
            read_at = dt_util.utcnow()
            states = await self.client.request_list("GetByWay")
        except MeianError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        zones = tuple(
            dataclasses.replace(
                zone,
                flags=ZoneFlag(
                    states[zone.number - 1]
                    if zone.number <= len(states)
                    and isinstance(states[zone.number - 1], int) else 0),
            )
            for zone in self._zone_config
        )
        if self.uncertain_since is not None and read_at > self.uncertain_since:
            self._clear_uncertain()
        previous = self.data.last_event if self.data else None
        return PanelData(status=status, read_at=read_at, zones=zones, last_event=previous)
