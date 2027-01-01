"""Client asincrono: una connessione persistente, richieste concorrenti, eventi push.

Differenza architetturale rispetto alle librerie esistenti: qui c'e' un task lettore
che smista i messaggi in arrivo. Le altre fanno send + recv in sequenza, e quindi non
possono ricevere gli eventi spontanei della centrale (`@alA`) — devono interrogarla a
intervalli e perdono tutto quello che succede tra un giro e l'altro.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import uuid
from collections.abc import Callable

from . import commands as cmd
from .access import AccessPolicy, Classified, Kind
from .const import DEFAULT_PORT
from .errors import (
    CommandRejected,
    ConnectionLost,
    MeianError,
    MeianTimeout,
    OperationDenied,
    WriteOutcomeUnknown,
)
from .protocol import (
    HEADER_SIZE,
    KIND_SIZE,
    MSG_KEEPALIVE,
    MSG_PUSH,
    PUSH_TERMINATOR,
    TRAILER_SIZE,
    ProtocolError,
    build_xml,
    decode_header,
    decode_payload,
    encode_message,
    extract,
    parse_xml,
    s32,
)

_LOG = logging.getLogger(__name__)

__all__ = [
    "CommandRejected",
    "ConnectionLost",
    "MeianClient",
    "MeianError",
    "MeianTimeout",
    "OperationDenied",
    "WriteOutcomeUnknown",
]


def describe_error(err: BaseException) -> str:
    """Descrizione di un errore di rete SENZA indirizzi.

    `str(OSError)` di asyncio contiene host e porta ("Connect call failed
    ('192.0.2.10', 18034)"): finirebbe in log, messaggi di Home Assistant e
    segnalazioni. Qui resta solo il tipo e, se c'e', il codice errno.
    """
    code = getattr(err, "errno", None)
    if isinstance(code, int) and code in errno.errorcode:
        return f"{type(err).__name__} ({errno.errorcode[code]})"
    return type(err).__name__


class MeianClient:
    """Connessione a una centrale Meian/iAlarm.

    Si usa come context manager asincrono::

        async with MeianClient("192.0.2.10") as panel:
            print(await panel.request("GetAlarmStatus"))

    Per default il client e' di SOLA LETTURA: ogni scrittura viene negata con
    `OperationDenied` prima di aprire la connessione e prima di scrivere un byte.
    Per comandare la centrale si passa una politica esplicita, che elenca una
    per una le operazioni ammesse::

        MeianClient(host, policy=AccessPolicy.control(Operation.DISARM))
    """

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        *,
        timeout: float = 10.0,
        uid: str | None = None,
        password: str | None = None,
        keepalive: float = 30.0,
        keep_raw: bool = False,
        policy: AccessPolicy | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.uid = uid
        self.password = password
        self.keepalive = keepalive
        #: con keep_raw l'ultimo XML decifrato resta disponibile: serve a capire
        #: cosa risponde davvero un firmware sconosciuto, senza sniffare il traffico
        self.keep_raw = keep_raw
        self.last_raw: str = ""
        self._policy = policy if policy is not None else AccessPolicy()
        #: richieste negate dalla politica (nessuna e' arrivata sul filo)
        self.denied = 0

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task | None = None
        self._keepalive_task: asyncio.Task | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._send_lock = asyncio.Lock()
        self._connection_lock = asyncio.Lock()
        self._priority_lock = asyncio.Lock()
        self._priority_done = asyncio.Event()
        self._priority_done.set()
        self._priority_owner: asyncio.Task | None = None
        self._sequence = 0
        self._in_flight = 0
        #: massimo numero di richieste contemporanee finite sul filo. Deve restare
        #: 1: i test lo controllano, perche' se risale la centrale si disallinea.
        self.max_in_flight = 0
        self._push_handlers: list[Callable[[dict], None]] = []
        self._disconnect_handlers: list[Callable[[], None]] = []
        self._closing = False
        #: istante (orologio monotono del loop) dell'ultima connessione riuscita:
        #: serve a chi decide un backoff per capire se una connessione era stabile
        self.connected_since: float | None = None

    @property
    def policy(self) -> AccessPolicy:
        """Politica di accesso, fissata alla creazione (immutabile)."""
        return self._policy

    def _authorize(self, path: str, fields: dict) -> Classified:
        try:
            return self._policy.authorize(path, fields)
        except OperationDenied as err:
            self.denied += 1
            # il motivo nomina comando/operazione, mai i valori dei campi
            _LOG.warning("richiesta negata dalla politica di accesso: %s", err)
            raise

    # ------------------------------------------------------------- ciclo vita
    async def __aenter__(self) -> MeianClient:
        await self.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    @property
    def connected(self) -> bool:
        return (self._writer is not None and not self._writer.is_closing()
                and self._reader_task is not None and not self._reader_task.done())

    async def connect(self) -> None:
        async with self._connection_lock:
            if self.connected:
                return
            if self._reader_task or self._writer:
                await self._close_connection()
            self._closing = False
            try:
                self._reader, self._writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port), self.timeout
                )
            except (TimeoutError, OSError) as err:
                # niente host:porta nel messaggio: finisce nei log e nelle UI
                raise ConnectionLost(
                    f"centrale non raggiungibile: {describe_error(err)}") from err
            self._sequence = 0
            self.connected_since = asyncio.get_running_loop().time()
            self._reader_task = asyncio.create_task(self._read_loop())
            if self.keepalive:
                self._keepalive_task = asyncio.create_task(self._keepalive_loop())
        if self.uid and self.password:
            await self.login()

    async def close(self) -> None:
        async with self._connection_lock:
            await self._close_connection()

    async def _close_connection(self) -> None:
        """Chiude le risorse con il lock del ciclo vita gia' acquisito."""
        self._closing = True
        for task in (self._reader_task, self._keepalive_task):
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._reader_task = self._keepalive_task = None
        writer = self._writer
        self._writer = self._reader = None
        self._fail_pending(ConnectionLost("connessione chiusa"))
        if writer:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    def _fail_pending(self, error: Exception) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(error)
        self._pending.clear()

    # ------------------------------------------------------------- lettura
    async def _read_message(self) -> tuple[bytes, int, str]:
        """Legge un frame. Il tipo si legge per primo perche' decide tutto il resto.

        Tre formati diversi, non uno:
        - `%maI` keepalive: 4 byte in tutto, non c'e' nient'altro da leggere;
        - `@ieM` richiesta/risposta: 16 byte di header, payload della lunghezza
          dichiarata, 4 byte di coda;
        - `@alA` evento push: la lunghezza dichiarata NON e' affidabile, il frame
          finisce al marcatore `FFFF`. Fidarsi della lunghezza lascia dei byte nel
          socket e disallinea tutto il resto della connessione.
        """
        kind = await self._reader.readexactly(KIND_SIZE)
        if kind == MSG_KEEPALIVE:
            return kind, 0, ""
        header = kind + await self._reader.readexactly(HEADER_SIZE - KIND_SIZE)
        kind, size, sequence = decode_header(header)

        if kind == MSG_PUSH:
            try:
                chunk = await self._reader.readuntil(PUSH_TERMINATOR)
                return kind, sequence, decode_payload(chunk[:-len(PUSH_TERMINATOR)])
            except (asyncio.LimitOverrunError, ValueError):
                # nessun marcatore in vista: si ripiega sulla lunghezza dichiarata
                _LOG.debug("frame push senza marcatore %r, uso la lunghezza",
                           PUSH_TERMINATOR)

        payload = await self._reader.readexactly(size)
        await self._reader.readexactly(TRAILER_SIZE)
        return kind, sequence, decode_payload(payload)

    async def _read_loop(self) -> None:
        """Unico lettore del socket: smista risposte ed eventi spontanei."""
        try:
            while True:
                kind, sequence, text = await self._read_message()
                if self.keep_raw:
                    self.last_raw = text
                if kind == MSG_KEEPALIVE:
                    continue
                try:
                    data = parse_xml(text)
                except ProtocolError:
                    # Mai il contenuto: un frame decifrato contiene nomi delle zone,
                    # MAC, indirizzi, codici radio. Per la diagnosi c'e' keep_raw.
                    _LOG.warning("messaggio non interpretabile (%d caratteri)",
                                 len(text))
                    continue

                future = self._pending.pop(sequence, None)
                if future is None and kind != MSG_PUSH and len(self._pending) == 1:
                    # Alcuni firmware non rispettano il numero di sequenza: se c'e'
                    # una sola richiesta in volo la risposta e' per forza la sua.
                    _, future = self._pending.popitem()
                    _LOG.debug("sequenza non corrispondente, associata all'unica attesa")
                if future is not None:
                    if not future.done():
                        future.set_result(data)
                    continue
                self._dispatch_push(data)
        except ProtocolError as err:
            # Stream disallineato: da qui in poi ogni byte letto e' spazzatura.
            # Si chiude e si lascia riaprire alla richiesta successiva, invece di
            # continuare a interpretare payload cifrati come header.
            _LOG.warning("stream disallineato (%s): riparto con una connessione nuova",
                         err)
            self._fail_pending(ConnectionLost(f"stream disallineato: {err}"))
        except (asyncio.IncompleteReadError, ConnectionResetError, OSError) as err:
            if not self._closing:
                _LOG.info("connessione persa: %s", describe_error(err))
            self._fail_pending(ConnectionLost(describe_error(err)))
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - il lettore non muore in silenzio
            # Qualunque altro guasto (frame impossibile, bug) chiude la connessione
            # e sblocca subito chi aspetta, invece di lasciarlo fino al timeout.
            _LOG.exception("lettore della connessione fermato da un errore inatteso")
            self._fail_pending(ConnectionLost(f"lettore fermato: {type(err).__name__}"))
        finally:
            if self._reader_task is asyncio.current_task():
                writer = self._writer
                self._writer = self._reader = None
                self._reader_task = None
                if self._keepalive_task:
                    self._keepalive_task.cancel()
                    self._keepalive_task = None
                if writer:
                    writer.close()
                if not self._closing:
                    self._dispatch_disconnect()

    def _dispatch_push(self, data: dict) -> None:
        for handler in list(self._push_handlers):
            try:
                handler(data)
            except Exception:  # noqa: BLE001 - un handler rotto non ferma il lettore
                _LOG.exception("handler push fallito")

    def _dispatch_disconnect(self) -> None:
        for handler in list(self._disconnect_handlers):
            try:
                handler()
            except Exception:  # noqa: BLE001
                _LOG.exception("handler disconnessione fallito")

    def on_disconnect(self, handler: Callable[[], None]) -> Callable[[], None]:
        """Callback quando la connessione cade DA SOLA (non per `close()`).

        La libreria non si riconnette di sua iniziativa: lo fa alla richiesta
        successiva. Chi vuole riprendere subito ad ascoltare i push (es. Home
        Assistant) usa questo aggancio per pianificare una rilettura, con il suo
        ritmo e il suo backoff. Ritorna come rimuoverla (idempotente).
        """
        self._disconnect_handlers.append(handler)

        def _remove() -> None:
            with contextlib.suppress(ValueError):
                self._disconnect_handlers.remove(handler)

        return _remove

    def on_push(self, handler: Callable[[dict], None]) -> Callable[[], None]:
        """Registra una callback per gli eventi spontanei. Ritorna come rimuoverla.

        Il rimuovi-handler e' idempotente: chiamarlo due volte non solleva. Serve
        perche' chi coordina piu' entita' (es. Home Assistant) puo' passare per
        spegnimento E scaricamento, e la seconda rimozione non deve far rumore.
        """
        self._push_handlers.append(handler)

        def _remove() -> None:
            with contextlib.suppress(ValueError):
                self._push_handlers.remove(handler)

        return _remove

    async def _keepalive_loop(self) -> None:
        while True:
            await asyncio.sleep(self.keepalive)
            if not self.connected:
                return
            if self._send_lock.locked():
                continue  # mai infilare byte in mezzo a una richiesta in corso
            with contextlib.suppress(Exception):
                # esattamente 4 byte, come li manda la centrale: aggiungere zeri
                # di riempimento le fa interpretare l'eccesso come un frame nuovo
                self._writer.write(MSG_KEEPALIVE)
                await self._writer.drain()

    # ------------------------------------------------------------- richieste
    async def _send(self, path: str, fields: dict, *, priority: bool = False,
                    used_writer: list[asyncio.StreamWriter] | None = None) -> dict:
        """Una richiesta per volta sul filo, dalla scrittura fino alla risposta.

        Il lock si tiene per tutto il giro, non solo per la scrittura: la centrale
        NON regge il pipelining. Mandandole due richieste ravvicinate risponde con
        frame troncati e lo stream si disallinea — si finisce a leggere l'header
        dentro il payload cifrato di un altro messaggio. Verificato sul campo.

        Chi chiama puo' comunque lanciare richieste concorrenti: vengono messe in
        fila qui. Il task lettore resta separato perche' serve per i frame che la
        centrale manda di sua iniziativa (keepalive ed eventi push).
        """
        while True:
            if not priority and self._priority_owner is not asyncio.current_task():
                await self._priority_done.wait()
            if not self.connected:
                await self.connect()
            async with self._send_lock:
                if (not priority and self._priority_owner is not asyncio.current_task()
                        and not self._priority_done.is_set()):
                    continue
                if not self.connected:
                    continue
                return await self._send_locked(path, fields, used_writer)

    async def _send_locked(self, path: str, fields: dict,
                           used_writer: list[asyncio.StreamWriter] | None) -> dict:
        """Invia e attende con il lock del filo gia' acquisito.

        Ultimo punto prima dei byte: la politica si ricontrolla qui, cosi' anche
        chi arrivasse a `_send` saltando `raw_request` non scrive nulla di negato.
        """
        self._authorize(path, fields)
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._sequence = (self._sequence % 9999) + 1
        sequence = self._sequence
        self._pending[sequence] = future
        self._in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self._in_flight)
        writer = self._writer
        frame = encode_message(build_xml(path, fields), sequence)
        if used_writer is not None:
            # da qui in poi i byte possono essere partiti: per una scrittura un
            # errore non vuol piu' dire "non eseguita" (vedi WriteOutcomeUnknown)
            used_writer.append(writer)
        try:
            writer.write(frame)
            await writer.drain()
            return await asyncio.wait_for(future, self.timeout)
        except TimeoutError:
            # Una risposta tardiva non deve essere associata alla prossima richiesta.
            writer.close()
            raise MeianTimeout(
                f"nessuna risposta a {path} entro {self.timeout}s") from None
        except OSError as err:
            writer.close()
            raise ConnectionLost(
                f"connessione persa durante {path}: {describe_error(err)}") from err
        finally:
            self._in_flight -= 1
            self._pending.pop(sequence, None)
            if future.done() and not future.cancelled():
                future.exception()
            elif not future.done():
                future.cancel()

    async def raw_request(self, path: str, fields: dict, *, retry: bool = True,
                          idempotent: bool = True, priority: bool = False) -> dict:
        """Invia una richiesta, se la politica di accesso la ammette.

        Il controllo della politica e' la prima cosa che succede: una richiesta
        negata non apre connessioni, non chiude quella in corso, non scrive byte.

        Le LETTURE si ritentano una volta, con una connessione nuova, su linea
        caduta o silenzio della centrale. Le SCRITTURE non si ritentano mai,
        qualunque cosa dicano `retry` e `idempotent`: la classificazione la fa la
        politica guardando la richiesta vera, non chi chiama. Se una scrittura e'
        partita e la conferma no, si solleva `WriteOutcomeUnknown`: la centrale
        puo' averla eseguita, e lo si scopre solo rileggendo lo stato.
        `idempotent=False` resta per vietare il ritentativo anche a una lettura.

        `priority=True` per i comandi che non possono aspettare in coda, cioe' il
        disinserimento. La centrale tace per qualche secondo dopo un inserimento e,
        siccome una richiesta per volta tiene il lucchetto fino alla risposta
        (niente pipelining, vedi `_send`), un disinserimento premuto subito dopo
        resterebbe bloccato fino al timeout dell'inserimento. Con la precedenza, se
        c'e' gia' una richiesta in volo si chiude la connessione (interrompendola) e
        si riapre, cosi' il disinserimento parte subito. Su un antifurto lo "stop"
        deve avere sempre la precedenza sull'"avvia".
        """
        classified = self._authorize(path, fields)
        can_retry = retry and idempotent and classified.retry_safe
        if priority:
            async with self._priority_lock:
                self._priority_owner = asyncio.current_task()
                self._priority_done.clear()
                try:
                    if self._send_lock.locked():
                        _LOG.info("comando prioritario su %s: chiudo la connessione "
                                  "occupata e riapro per non restare in coda", path)
                        await self.close()
                        await self.connect()
                    response = await self._request_with_retry(
                        path, fields, classified=classified, retry=can_retry,
                        priority=True)
                finally:
                    self._priority_owner = None
                    self._priority_done.set()
        else:
            response = await self._request_with_retry(
                path, fields, classified=classified, retry=can_retry)
        data = extract(response, path)
        if isinstance(data, dict):
            err = data.get("Err")
            if isinstance(err, int) and err:
                raise CommandRejected(f"{path} ha risposto ERR|{err:02d}")
        return data

    async def _request_with_retry(self, path: str, fields: dict, *,
                                  classified: Classified, retry: bool,
                                  priority: bool = False) -> dict:
        used_writer: list[asyncio.StreamWriter] = []
        try:
            return await self._send(path, fields, priority=priority,
                                    used_writer=used_writer)
        except (ConnectionLost, MeianTimeout) as err:
            if classified.kind is Kind.WRITE:
                if used_writer:
                    # Partita, non confermata: NON si sa se ha avuto effetto.
                    raise WriteOutcomeUnknown(
                        f"{classified.name}: comando inviato, conferma non ricevuta "
                        f"({type(err).__name__}); verificare lo stato",
                        operation=classified.name) from err
                raise  # mai partita: esito certo, nessun effetto
            if not retry:
                raise
            _LOG.info("%s: riprovo con una connessione nuova", err)
            if priority or self._priority_owner is asyncio.current_task():
                if not self.connected or (used_writer and self._writer is used_writer[-1]):
                    await self.close()
                    await self.connect()
            else:
                async with self._priority_lock:
                    if not self.connected or (used_writer and self._writer is used_writer[-1]):
                        await self.close()
                        await self.connect()
            return await self._send(path, fields, priority=priority)

    async def request(self, name: str, **overrides) -> dict:
        """Esegue un comando del catalogo per nome: `await client.request('GetNet')`."""
        command = cmd.READ.get(name) or cmd.WRITE.get(name)
        if command is None:
            raise KeyError(f"comando sconosciuto: {name}")
        return await self.raw_request(
            command.path, command.with_fields(**overrides),
            idempotent=command.retry_safe,
        )

    @staticmethod
    def _page_items(data: dict) -> list:
        count = data.get("Ln") or 0
        return [data.get(f"L{i}") for i in range(count)] if isinstance(count, int) else []

    async def request_list(self, name: str, *, max_items: int = 512) -> list:
        """Comandi paginati: la centrale risponde a pagine di 2-10 elementi.

        Le pagine sono minuscole (2 per GetZone, 2 per il log), quindi qui si
        continua finche' serve invece di fermarsi alla prima come fa pyialarm.

        Una pagina per volta, in sequenza. Chiederle tutte insieme sembra la mossa
        ovvia — il task lettore saprebbe rimetterle in ordine — ma la centrale
        risponde con frame troncati e disallinea la connessione: vedi `_send`.
        Leggere 40 zone costa quattro scambi, ed e' il prezzo del firmware.
        """
        command = cmd.READ[name]
        if not command.paginated:
            raise ValueError(f"{name} non e' un comando paginato")
        items: list = []
        position = 0
        while position < max_items:
            data = await self.raw_request(
                command.path, command.with_fields(Offset=s32(position))
            )
            if not isinstance(data, dict):
                break
            total = data.get("Total") or 0
            chunk = self._page_items(data)
            if not isinstance(total, int) or not chunk:
                break
            items.extend(chunk)
            position += len(chunk)
            if position >= total:
                break
        return items[:max_items]

    def supports(self, name: str) -> bool:
        """Un comando "vuoto" non e' un comando assente: qui la differenza conta.

        Va usato dopo una chiamata reale; serve a documentare l'intenzione nel
        codice chiamante, non a indovinare.
        """
        return name in cmd.READ or name in cmd.WRITE

    # ------------------------------------------------------------- sessione
    async def login(self) -> dict:
        """Molte centrali eseguono i comandi anche senza login: si tenta comunque
        perche' e' il prerequisito degli eventi push su alcuni firmware."""
        token = str(uuid.uuid4())
        return await self.raw_request(
            cmd.WRITE["Client"].path,
            cmd.login(self.uid or "", self.password or "", token),
        )

    async def subscribe_push(self, uid: str | None = None) -> dict:
        """Chiede alla centrale di mandare gli eventi su questa connessione."""
        return await self.raw_request(
            cmd.WRITE["Push"].path, cmd.subscribe_push(uid or self.uid or "")
        )
