"""API di alto livello: zone con i nomi, stato, eventi. Quello che serve davvero.

Il client parla il protocollo; qui si parla di antifurto.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from . import commands as cmd
from .client import MeianClient
from .const import (
    CID_EVENT_KEYS,
    CID_EVENTS,
    UNKNOWN_EVENT_KEY,
    ZONE_TYPES,
    PanelStatus,
    ZoneFlag,
)
from .errors import MeianError
from .protocol import maybe_hex, s32


@dataclass(slots=True)
class Zone:
    """Una zona, con nome leggibile e stato corrente."""

    number: int
    name: str = ""
    type_id: int | None = None
    chime: bool = False
    flags: ZoneFlag = ZoneFlag(0)
    wireless: bool | None = None   # None = non determinato (vedi wireless_detail)
    wireless_detail: str = ""
    rf_code: str = ""              # codice del sensore radio appreso, se c'e'
    battery: int | None = None
    tamper: int | None = None

    @property
    def in_use(self) -> bool:
        return bool(self.flags & ZoneFlag.IN_USE)

    @property
    def low_battery(self) -> bool:
        """Per i sensori radio la batteria scarica arriva qui, non da un comando
        dedicato: e' un bit della maschera di GetByWay."""
        return bool(self.flags & ZoneFlag.LOW_BATTERY)

    @property
    def lost(self) -> bool:
        """Sensore radio che non si fa piu' sentire (supervisione persa)."""
        return bool(self.flags & ZoneFlag.LOSS)

    @property
    def open(self) -> bool:
        return bool(self.flags & ZoneFlag.FAULT)

    @property
    def type_name(self) -> str:
        return ZONE_TYPES.get(self.type_id or 0, str(self.type_id))

    def __str__(self) -> str:
        state = ", ".join(f.name.lower() for f in ZoneFlag if self.flags & f) or "-"
        name = self.name or "(senza nome)"
        return f"{self.number:>3} {name:<22} {self.type_name:<12} {state}"


@dataclass(slots=True)
class Switch:
    """Un'uscita comandata (relè/attuatore), come la descrive la centrale.

    Attenzione: la centrale NON riporta lo stato acceso/spento leggibile di
    un'uscita — solo il codice dell'attuatore, il nome e la fascia oraria di
    accensione programmata. `OpSwitch` la comanda, ma non c'e' un modo di
    rileggerne lo stato reale con questi comandi.
    """

    number: int
    name: str = ""
    code: str = ""            # codice dell'attuatore appreso, se c'e'
    open_time: str = ""       # accensione programmata (hh:mm), "00:00" = nessuna
    close_time: str = ""      # spegnimento programmato (hh:mm)
    status_id: int | None = None

    @property
    def configured(self) -> bool:
        """Uno slot uscita e' configurato se ha un codice o un nome."""
        return bool(self.code or self.name)


@dataclass(slots=True)
class Event:
    """Una riga del log eventi, o un evento push."""

    time: datetime | None
    code: str
    description: str
    zone: int | None = None
    name: str = ""

    @property
    def key(self) -> str:
        """Chiave stabile e indipendente dalla lingua (vedi CID_EVENT_KEYS)."""
        return CID_EVENT_KEYS.get(self.code, UNKNOWN_EVENT_KEY)

    @classmethod
    def from_log(cls, entry: dict) -> Event:
        code = str(entry.get("Event", ""))
        return cls(
            time=parse_time(entry.get("Time")),
            code=code,
            description=CID_EVENTS.get(code, f"codice {code}"),
            zone=entry.get("Area") if isinstance(entry.get("Area"), int) else None,
            # nel log il nome zona arriva in esadecimale ma dichiarato STR
            name=maybe_hex(entry.get("Name", "")),
        )

    @classmethod
    def from_push(cls, data: dict) -> Event | None:
        alarm = (data.get("Root", {}).get("Host", {}) or {}).get("Alarm")
        if not isinstance(alarm, dict):
            return None
        code = str(alarm.get("Cid", ""))
        return cls(
            time=parse_time(alarm.get("Time")),
            code=code,
            description=CID_EVENTS.get(code, alarm.get("Content") or f"codice {code}"),
            zone=alarm.get("Zone") if isinstance(alarm.get("Zone"), int) else None,
            name=maybe_hex(alarm.get("ZoneName", "")),
        )

    def __str__(self) -> str:
        when = self.time.strftime("%d/%m %H:%M:%S") if self.time else "?"
        return f"{when}  {self.description}" + (f"  [{self.name}]" if self.name else "")


def parse_time(value) -> datetime | None:
    """'2026.09.11.13.34.35' -> datetime."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y.%m.%d.%H.%M.%S")
    except ValueError:
        return None


class Panel:
    """Vista di alto livello su una centrale."""

    def __init__(self, client: MeianClient) -> None:
        self.client = client
        self._zone_types: list[str] | None = None

    # ---------------------------------------------------------------- stato
    async def info(self) -> dict:
        """Identita' della centrale: nome, MAC, rete."""
        return await self.client.request("GetNet")

    async def status(self) -> PanelStatus:
        data = await self.client.request("GetAlarmStatus")
        value = data.get("DevStatus", -1)
        try:
            return PanelStatus(int(value))
        except (TypeError, ValueError) as err:
            raise MeianError(f"stato centrale sconosciuto: {value!r}") from err

    async def arm_away(self) -> None:
        await self._set_status(PanelStatus.ARMED_AWAY)

    async def arm_stay(self) -> None:
        await self._set_status(PanelStatus.ARMED_STAY)

    async def disarm(self) -> None:
        # priority=True: il disinserimento non aspetta in coda dietro un
        # inserimento a cui la centrale non ha ancora risposto (vedi raw_request).
        await self._set_status(PanelStatus.DISARMED, priority=True)

    async def cancel_alarm(self) -> None:
        # anche l'annullamento e' uno "stop": ha la precedenza come il disinserimento.
        await self._set_status(PanelStatus.CANCEL, priority=True)

    async def _set_status(self, status: PanelStatus, *, priority: bool = False) -> None:
        # Un comando che cambia lo stato dell'impianto non viene mai rimandato di
        # nascosto: se non arriva risposta il client solleva WriteOutcomeUnknown e
        # chi ha chiamato deve rileggere lo stato. La politica di accesso del
        # client decide se il comando puo' partire (default: sola lettura).
        await self.client.raw_request(
            cmd.WRITE["SetAlarmStatus"].path, cmd.set_alarm_status(status),
            idempotent=False, priority=priority,
        )

    # ---------------------------------------------------------------- zone
    async def zones(self, *, include_unused: bool = False) -> list[Zone]:
        """Elenco zone con nome, tipo e stato, in una sola passata."""
        config = await self.client.request_list("GetZone")
        states = await self.client.request_list("GetByWay")
        zones: list[Zone] = []
        for index in range(max(len(config), len(states))):
            entry = config[index] if index < len(config) else {}
            state = states[index] if index < len(states) else 0
            zone = Zone(
                number=index + 1,
                name=entry.get("Name", "") if isinstance(entry, dict) else "",
                type_id=entry.get("Type") if isinstance(entry, dict) else None,
                chime=bool(entry.get("Bell")) if isinstance(entry, dict) else False,
                flags=ZoneFlag(state if isinstance(state, int) else 0),
            )
            if include_unused or zone.in_use or zone.name:
                zones.append(zone)
        return zones

    async def set_bypass(self, zone: int, bypassed: bool = True) -> None:
        """Esclude o reinserisce una zona."""
        await self.client.raw_request(
            cmd.WRITE["SetByWay"].path, cmd.set_bypass(zone, bypassed),
            idempotent=False,
        )

    async def operate_switch(self, output: int, on: bool) -> None:
        """Accende o spegne un'uscita comandata (presa/relè). `output` e' 1-based.

        `idempotent=False`: come per l'inserimento, un comando che aziona un'uscita
        fisica non viene rimandato di nascosto se la risposta non arriva.

        Attenzione: un'uscita pilota un carico fisico il cui effetto non e' ovvio
        (vedi CLAUDE.md: non si aziona un'uscita senza sapere cosa comanda). Chi
        chiama deve sapere cosa c'e' collegato.
        """
        await self.client.raw_request(
            cmd.WRITE["OpSwitch"].path, cmd.operate_switch(output, on),
            idempotent=False,
        )

    # -------------------------------------------------------------- uscite
    async def switches(self, *, include_unused: bool = False) -> list[Switch]:
        """Elenco delle uscite comandate, con nome, codice e fascia oraria.

        Di sola lettura: la centrale non espone lo stato acceso/spento (vedi
        `Switch`). `GetSwitch` da' i codici degli attuatori, `GetSwitchInfo` nome,
        orari e stato. Le due tabelle sono allineate per posizione.
        """
        codici = await self.client.request_list("GetSwitch")
        info = await self.client.request_list("GetSwitchInfo")
        uscite: list[Switch] = []
        for index in range(max(len(codici), len(info))):
            code = codici[index] if index < len(codici) else None
            riga = info[index] if index < len(info) else {}
            if not isinstance(riga, dict):
                riga = {}
            stato = riga.get("Status")
            uscita = Switch(
                number=index + 1,
                name=riga.get("Name", "") or "",
                code="" if code in (None, "", 0) else str(code),
                open_time=riga.get("Open", "") or "",
                close_time=riga.get("Close", "") or "",
                status_id=stato if isinstance(stato, int) else None,
            )
            if include_unused or uscita.configured:
                uscite.append(uscita)
        return uscite

    async def event_routing(self, cid: str) -> dict:
        """Come la centrale inoltra un evento Contact ID: telefono, voce, SMS, email.

        `cid` e' il codice dell'evento (es. '1131' allarme perimetrale). Utile per
        capire se un allarme finisce davvero a qualcuno.
        """
        data = await self.client.raw_request(
            cmd.READ["GetSendby"].path, cmd.get_sendby(cid)
        )
        return {
            "tel": bool(data.get("Tel")),
            "voice": bool(data.get("Voice")),
            "sms": bool(data.get("Sms")),
            "email": bool(data.get("Email")),
        }

    async def wireless_status(self, zones: list[Zone]) -> list[Zone]:
        """Distingue le zone radio da quelle cablate leggendo la tabella sensori.

        `GetSensor` restituisce N slot (32 sulle centrali provate), uno per zona
        radio: se lo slot contiene un codice, su quella zona e' stato appreso un
        sensore via radio. Le zone oltre la tabella sono gli ingressi cablati
        sulla scheda — su una centrale a 40 zone con 32 slot, le zone 33-40.

        La strada che sembrava ovvia (`GetWlsStatus` zona per zona) e' un vicolo
        cieco: il firmware rimanda indietro i campi vuoti, senza errore, e
        `GetWlsList` fa lo stesso. Sono comandi che esistono ma non sono
        implementati, e non lo dichiarano: rispondono "niente". Vedi
        `probe_wls_commands()` se vuoi verificarlo su un altro modello.

        Batteria scarica e supervisione persa non hanno un comando dedicato: sono
        bit della maschera di `GetByWay`, gia' letta da `zones()`.
        """
        sensors = await self.client.request_list("GetSensor", max_items=128)
        slots = len(sensors)
        for zone in zones:
            if zone.number > slots:
                zone.wireless = False
                zone.wireless_detail = f"oltre i {slots} slot radio: ingresso cablato"
                continue
            code = sensors[zone.number - 1]
            if code not in (None, "", 0):
                zone.wireless = True
                zone.rf_code = str(code)
            else:
                zone.wireless = False
                zone.wireless_detail = "slot radio vuoto: ingresso cablato"
        return zones

    async def probe_wls_commands(self, zone: int = 1) -> dict:
        """Diagnostica: cosa rispondono davvero GetWlsList e GetWlsStatus.

        Su altri firmware potrebbero essere implementati davvero; questo e' il modo
        di scoprirlo senza rimettere mano al codice.
        """
        out: dict = {}
        for name, fields in (
            ("GetWlsList", dict(cmd.READ["GetWlsList"].fields)),
            ("GetWlsStatus", cmd.READ["GetWlsStatus"].with_fields(Num=s32(zone))),
        ):
            try:
                out[name] = await self.client.raw_request(cmd.READ[name].path, fields)
            except MeianError as err:
                out[name] = f"errore: {err}"
        return out

    async def watch_changes(self, handler, interval: float = 1.0,
                            on_problem=None) -> None:
        """Ripiego quando gli eventi push non arrivano: rilegge lo stato delle zone
        e segnala solo quello che cambia.

        Limite da conoscere: il campionamento vede solo quello che dura piu' di un
        intervallo. Una finestra aperta e richiusa in un secondo, con `interval=2`,
        non esiste mai. Si puo' scendere con `interval`, ma non si puo' accelerare
        chiedendo le pagine in parallelo: la centrale non regge due richieste
        insieme (vedi MeianClient._send).
        """
        previous: dict[int, ZoneFlag] = {}
        names = {z.number: z.name for z in await self.zones()}
        problemi = 0
        while True:
            try:
                stati = await self.client.request_list("GetByWay")
                problemi = 0
            except (MeianError, OSError) as err:
                # OSError in coda per prudenza: il client li traduce gia' in
                # ConnectionLost, ma un ciclo che deve girare per giorni non muore
                # per un'eccezione che non avevamo previsto.
                # La centrale ogni tanto tace per qualche secondo, tipicamente
                # mentre gestisce un evento radio. Un monitor che gira per giorni
                # non puo' morire per questo: si aspetta e si riprova, allungando
                # l'attesa se il silenzio continua.
                problemi += 1
                attesa = min(interval * 2 ** problemi, 30.0)
                if on_problem is not None:
                    on_problem(err, attesa)
                await asyncio.sleep(attesa)
                continue

            for index, raw in enumerate(stati, start=1):
                flags = ZoneFlag(raw if isinstance(raw, int) else 0)
                if not flags & ZoneFlag.IN_USE:
                    continue
                before = previous.get(index)
                if before is not None and before != flags:
                    handler(Zone(number=index, name=names.get(index, ""), flags=flags),
                            before)
                previous[index] = flags
            await asyncio.sleep(interval)

    # ---------------------------------------------------------------- eventi
    async def log(self, limit: int = 32) -> list[Event]:
        """Storico eventi, dal piu' recente. La centrale ne tiene 512, due per pagina."""
        entries = await self.client.request_list("GetLog", max_items=limit)
        return [Event.from_log(e) for e in entries if isinstance(e, dict)]

    def on_event(self, handler: Callable[[Event], None]) -> Callable[[], None]:
        """Callback sugli eventi push. Da usare dopo `subscribe_push()`."""

        def _wrapped(data: dict) -> None:
            event = Event.from_push(data)
            if event is not None:
                handler(event)

        return self.client.on_push(_wrapped)

    async def subscribe(self, uid: str | None = None) -> None:
        await self.client.subscribe_push(uid)
