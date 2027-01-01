"""Centrale finta: parla il protocollo vero, con i dati e le stranezze di una vera.

Serve a sviluppare e a far girare i test in CI senza puntare l'antifurto di casa.
Le risposte sono modellate su una centrale reale a 40 zone (nomi in GBA, log con
il nome zona in esadecimale dentro un campo dichiarato STR, comandi non supportati
che rispondono "vuoto" invece che con un errore).
"""

from __future__ import annotations

import asyncio
import contextlib
import re

from aiomeian.protocol import (
    HEADER_SIZE,
    KIND_SIZE,
    MSG_KEEPALIVE,
    MSG_PUSH,
    MSG_REQUEST,
    PUSH_TERMINATOR,
    TRAILER_SIZE,
    crypt,
    decode_header,
    decode_payload,
)

#: (nome, tipo, bitmask di stato). Come sulla centrale vera: le prime zone sono
#: radio, quelle oltre la tabella sensori sono gli ingressi cablati sulla scheda.
ZONES = [
    ("INGRESSO", 1, 1),
    ("FINESTRA CUCINA", 2, 1),
    ("RADAR SOGGIORNO", 3, 1),
    ("Anta Port.Fin", 2, 9),
]
#: tabella dei sensori radio: 3 slot, i primi due appresi, il terzo vuoto.
#: La zona 4 sta oltre la tabella: e' un ingresso cablato.
SENSOR_SLOTS = ["123456789", "987654321", ""]
#: uscite comandate: (codice attuatore, nome, accensione, spegnimento, stato).
#: Formato verificato sulla centrale vera (GetSwitch = codici NUM,9,9; GetSwitchInfo
#: = Name GBA + Open/Close HMA + Status TYP). Sulla centrale reale erano tutte
#: vuote; qui la prima e' configurata per esercitare il parsing, la seconda no.
SWITCH_TABLE = [
    ("135790246", "Luce Giardino", "02:00", "09:00", 3),
    ("", "", "00:00", "00:00", 3),
]
PAGE = 2  # la centrale vera pagina GetZone e GetLog a due elementi per volta


def _hex(text: str) -> str:
    return text.encode("utf-8").hex().upper()


def _envelope(body: str, kind: bytes = MSG_REQUEST, sequence: int = 0) -> bytes:
    payload = crypt(body.encode("utf-8"))
    return b"%s%04d%04d0000%s%04d" % (kind, len(payload), sequence, payload, len(payload))


SIMPLE = {
    "GetNet": "<Root><Host><GetNet><Mac>MAC,17|00:00:61:00:00:01</Mac>"
              "<Name>STR,15|TCPIP_PANEL    </Name><Ip>IPA,16|192.0.2.10</Ip>"
              "<Gate>IPA,16|192.0.2.1</Gate><Subnet/><Dns1>IPA,16|192.0.2.53</Dns1>"
              "<Dns2>IPA,16|0.0.0.0</Dns2><Err>ERR|00</Err></GetNet></Host></Root>",

    "GetSys": "<Root><Host><GetSys><InDelay>S32,0,255|20</InDelay>"
              "<OutDelay>S32,0,255|10</OutDelay><AlarmTime>S32,0,30|5</AlarmTime>"
              "<ForceArm>BOL|T</ForceArm><AlarmLimit>BOL|T</AlarmLimit>"
              "<Err>ERR|00</Err></GetSys></Host></Root>",
    # firmware che non implementa il comando: risponde vuoto, non con un errore
    "GetWlsList": "<Root><Host><GetWlsList><Total/><Offset>S32,0,0|0</Offset>"
                  "<Ln></Ln><Err></Err></GetWlsList></Host></Root>",
    "GetArea": "<Root><Host><GetArea><Total/><Offset>S32,0,0|0</Offset>"
               "<Ln></Ln><Err></Err></GetArea></Host></Root>",
}

ZONE_TYPES = ("NO", "DE", "SI", "IN", "FO", "HO24", "FI", "KE")

#: stato corrente, modificabile da SetAlarmStatus: cosi' si puo' provare un
#: inserimento e verificarlo rileggendo, senza toccare una centrale vera
STATO = {"valore": 1, "nome": "DISARM"}
BYPASS: set[int] = set()
#: stato delle uscite comandate (OpSwitch), 1-based -> acceso/spento. La centrale
#: vera le tiene; qui si tracciano cosi' un OpSwitch si puo' verificare rileggendo
#: lo stato dell'emulatore, senza toccare un'uscita fisica.
SWITCHES: dict[int, bool] = {}


def _page(command: str, offset: int, rows: list[str], total: int) -> str:
    items = "".join(f"<L{i}>{row}</L{i}>" if not row.startswith("<")
                    else f"<L{i}>{row}</L{i}>" for i, row in enumerate(rows))
    return (f"<Root><Host><{command}><Total>S32,0,40|{total}</Total>"
            f"<Offset>S32,0,40|{offset}</Offset><Ln>S32,0,40|{len(rows)}</Ln>"
            f"{items}<Err>ERR|00</Err></{command}></Host></Root>")


def paginated(command: str, offset: int) -> str:
    if command == "GetByWay":
        rows = [f"S32,1,255|{z[2] | (4 if offset + i + 1 in BYPASS else 0)}"
                for i, z in enumerate(ZONES[offset:offset + PAGE])]
        return _page(command, offset, rows, len(ZONES))
    if command == "GetZone":
        rows = [f"<Type>TYP,SI|{z[1]}</Type><Voice>TYP,CX|1</Voice>"
                f"<Name>GBA,16|{_hex(z[0])}</Name><Bell>BOL|F</Bell>"
                for z in ZONES[offset:offset + PAGE]]
        return _page(command, offset, rows, len(ZONES))
    if command == "GetSensor":
        rows = [f"NUM,9,9|{code}" for code in SENSOR_SLOTS[offset:offset + PAGE]]
        return _page(command, offset, rows, len(SENSOR_SLOTS))
    if command == "GetZoneType":
        rows = [f"STR,8|{t}" for t in ZONE_TYPES[offset:offset + 8]]
        return _page(command, offset, rows, len(ZONE_TYPES))
    if command == "GetSwitch":
        rows = [f"NUM,9,9|{s[0]}" for s in SWITCH_TABLE[offset:offset + PAGE]]
        return _page(command, offset, rows, len(SWITCH_TABLE))
    if command == "GetSwitchInfo":
        rows = [f"<Name>GBA,16|{_hex(s[1])}</Name><Open>HMA,5|{s[2]}</Open>"
                f"<Close>HMA,5|{s[3]}</Close><Status>TYP,NO|{s[4]}</Status>"
                for s in SWITCH_TABLE[offset:offset + PAGE]]
        return _page(command, offset, rows, len(SWITCH_TABLE))
    if command == "GetLog":
        entries = [("2026.09.11.11.02.09", "3401", "User/Zone 70"),
                   ("2026.09.11.11.02.00", "1570", _hex("Anta Port.Fin"))]
        rows = [f"<Time>DTA,19|{t}</Time><Area>S32,1,40|70</Area>"
                f"<Event>STR,4|{code}</Event><Name>STR,16|{name}</Name>"
                for t, code, name in entries[offset:offset + PAGE]]
        return _page(command, offset, rows, len(entries))
    return _page(command, offset, [], 0)


PUSH_EVENT = ("<Root><Host><Alarm><Cid>STR,4|1131</Cid>"
              "<Content>STR,12|Zona aperta</Content>"
              "<Time>DTA|2026.09.11.13.00.00</Time><Zone>S32,0,99|4</Zone>"
              f"<ZoneName>STR,16|{_hex('Anta Port.Fin')}</ZoneName>"
              "<Name>STR,15|TCPIP_PANEL</Name><Err/></Alarm></Host></Root>")


class PanelEmulator:
    """Server asyncio da usare nei test."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.host, self.port = host, port
        self.server: asyncio.AbstractServer | None = None
        self.requests: list[str] = []
        self._writers: list[asyncio.StreamWriter] = []
        self._handlers: set[asyncio.Task] = set()
        self.connections = 0
        self.close_after_command: str | None = None
        self.status_override: int | None = None
        self.response_delays: dict[str, float] = {}
        #: se attivo, infila un keepalive di 4 byte prima di ogni risposta, come
        #: fa la centrale vera dopo qualche minuto di connessione aperta
        self.keepalive_before_reply = False
        #: quante richieste ingoiare senza rispondere: la centrale vera lo fa
        #: mentre gestisce un evento radio, e il client deve riprendersi
        self.swallow_next = 0
        #: secondi di silenzio DOPO un comando di inserimento prima di rispondere.
        #: La centrale vera tace per qualche secondo mentre elabora l'inserimento:
        #: se il client tiene il lucchetto in attesa della risposta, un
        #: disinserimento premuto subito dopo resta in coda. Verificato sul campo.
        self.arm_response_delay = 0.0
        #: comandi a cui rispondere con un errore applicativo (ERR|05) SENZA
        #: eseguirli: e' l'esito "rifiutato", certo e negativo
        self.reject_commands: set[str] = set()

    async def start(self) -> PanelEmulator:
        # stato globale azzerato a ogni avvio: i test non devono ereditare
        # un impianto lasciato inserito da quello prima
        STATO.update(valore=1, nome="DISARM")
        BYPASS.clear()
        SWITCHES.clear()
        self.server = await asyncio.start_server(self._handle, self.host, self.port)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self) -> None:
        """Ferma il server chiudendo PRIMA le connessioni ancora aperte.

        Da Python 3.12.1 `Server.wait_closed()` non torna finche' non sono finiti
        anche tutti i gestori delle connessioni gia' stabilite. I nostri gestori
        stanno fermi su `readexactly`, quindi se un client e' ancora attaccato
        `stop()` non torna mai — e la suite si pianta. Su 3.11 tornava subito, il
        che rende il guasto invisibile a chi sviluppa su una versione vecchia.
        """
        for writer in list(self._writers):
            with contextlib.suppress(Exception):
                writer.close()
        self._writers.clear()
        # un gestore puo' essere fermo in un ritardo simulato (arm_response_delay):
        # chiudere il socket non lo sveglia, va cancellato
        for task in list(self._handlers):
            task.cancel()
        for task in list(self._handlers):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if self.server:
            self.server.close()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.server.wait_closed(), 2)

    async def send_push(self, cid: str = "1131") -> None:
        """Evento spontaneo, nel formato vero: lunghezza dichiarata SBAGLIATA e
        frame chiuso dal marcatore FFFF.

        La centrale vera dichiara una lunghezza che non corrisponde ai byte che
        manda. Chi si fida di quel numero lascia il resto nel socket e da li' in
        poi legge tutto storto. Qui la lunghezza e' volutamente assurda: se il
        client la usa, il test fallisce."""
        evento = PUSH_EVENT.replace("STR,4|1131", f"STR,{len(cid)}|{cid}")
        payload = crypt(evento.encode("utf-8"))
        frame = b"%s%04d%04d0000%s%s" % (MSG_PUSH, 20, 0, payload, PUSH_TERMINATOR)
        for writer in list(self._writers):
            writer.write(frame)
            await writer.drain()

    def disconnect_clients(self) -> None:
        """Simula la chiusura del socket decisa dalla centrale."""
        for writer in list(self._writers):
            writer.close()

    async def _handle(self, reader: asyncio.StreamReader,
                      writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._writers.append(writer)
        task = asyncio.current_task()
        self._handlers.add(task)
        try:
            while True:
                kind = await reader.readexactly(KIND_SIZE)
                if kind == MSG_KEEPALIVE:      # il client puo' mandarlo a sua volta
                    continue
                header = kind + await reader.readexactly(HEADER_SIZE - KIND_SIZE)
                kind, size, sequence = decode_header(header)
                payload = await reader.readexactly(size)
                await reader.readexactly(TRAILER_SIZE)
                xml = decode_payload(payload)
                self.requests.append(xml)

                command = re.search(r"<(?:Host|Pair)><(\w+)>", xml)
                command = command.group(1) if command else ""
                offset = re.search(r"<Offset>S32,0,0\|(\d+)</Offset>", xml)
                offset = int(offset.group(1)) if offset else 0

                if command == "GetWlsStatus":
                    # Come il firmware vero: rimanda i campi vuoti, senza errore.
                    # Un comando che esiste ma non e' implementato, e non lo dice.
                    body = ("<Root><Host><GetWlsStatus><Num/><Bat></Bat><Tamp></Tamp>"
                            "<Status></Status><Err></Err></GetWlsStatus></Host></Root>")
                elif command in SIMPLE:
                    body = SIMPLE[command]
                elif command in ("GetByWay", "GetZone", "GetZoneType", "GetLog",
                                 "GetSensor", "GetSwitch", "GetSwitchInfo"):
                    body = paginated(command, offset)
                elif command == "GetSendby":
                    # arg Cid -> come viene inoltrato l'evento. Sulla centrale vera
                    # il telefono e' sempre attivo; per gli allarmi (11xx) anche
                    # voce e SMS. Verificato: 1131 -> Tel/Voice/Sms T, Email F.
                    trovato = re.search(r"<Cid>STR,\d+\|(\w+)</Cid>", xml)
                    cid = trovato.group(1) if trovato else ""
                    allarme = cid.startswith("11")
                    vs = "T" if allarme else "F"
                    body = (f"<Root><Host><GetSendby><Cid>STR,4|{cid}</Cid>"
                            f"<Tel>BOL|T</Tel><Voice>BOL|{vs}</Voice>"
                            f"<Sms>BOL|{vs}</Sms><Email>BOL|F</Email>"
                            "<Err>ERR|00</Err></GetSendby></Host></Root>")
                elif command in ("Client", "Push"):
                    body = (f"<Root><Pair><{command}><Err>ERR|00</Err>"
                            f"</{command}></Pair></Root>")
                elif command == "GetAlarmStatus":
                    status = self.status_override
                    if status is None:
                        status = STATO["valore"]
                    body = ("<Root><Host><GetAlarmStatus>"
                            f"<DevStatus>TYP,{STATO['nome']}|{status}</DevStatus>"
                            "<Err>ERR|00</Err></GetAlarmStatus></Host></Root>")
                elif command in self.reject_commands:
                    body = (f"<Root><Host><{command}><Err>ERR|05</Err>"
                            f"</{command}></Host></Root>")
                elif command == "SetAlarmStatus":
                    scelto = re.search(r"<DevStatus>TYP,(\w+)\|(\d+)</DevStatus>", xml)
                    inserimento = False
                    if scelto:
                        STATO["nome"], STATO["valore"] = scelto.group(1), int(scelto.group(2))
                        inserimento = int(scelto.group(2)) in (0, 2)  # ARM / STAY
                    # come la centrale vera: dopo un inserimento resta muta qualche
                    # secondo prima di confermare (durante il tempo di uscita)
                    if inserimento and self.arm_response_delay:
                        await asyncio.sleep(self.arm_response_delay)
                    body = ("<Root><Host><SetAlarmStatus><Err>ERR|00</Err>"
                            "</SetAlarmStatus></Host></Root>")
                elif command in ("SetByWay", "OpSwitch"):
                    pos = re.search(r"<Pos>S32,1,1\|(\d+)</Pos>", xml)
                    acceso = "<En>BOL|T</En>" in xml
                    if command == "SetByWay" and pos:
                        zona = int(pos.group(1))
                        BYPASS.add(zona) if acceso else BYPASS.discard(zona)
                    elif command == "OpSwitch" and pos:
                        SWITCHES[int(pos.group(1))] = acceso
                    body = (f"<Root><Host><{command}><Err>ERR|00</Err>"
                            f"</{command}></Host></Root>")
                else:
                    body = (f"<Root><Host><{command}><Err>ERR|02</Err>"
                            f"</{command}></Host></Root>")

                if command == self.close_after_command:
                    self.close_after_command = None
                    writer.close()
                    return

                if self.swallow_next > 0:
                    self.swallow_next -= 1
                    continue          # zitta, come la centrale quando e' occupata

                if delay := self.response_delays.get(command, 0):
                    await asyncio.sleep(delay)

                if self.keepalive_before_reply:
                    writer.write(MSG_KEEPALIVE)   # 4 byte, nient'altro
                writer.write(_envelope(body, MSG_REQUEST, sequence))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError):
            pass
        finally:
            self._handlers.discard(task)
            if writer in self._writers:
                self._writers.remove(writer)
            writer.close()
