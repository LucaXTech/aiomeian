"""Sola lettura per default, lista bianca, niente ritentativi delle scritture.

Ogni prova guarda il confine del trasporto (`fake_transport.FakeTransport`): non
basta che un metodo sollevi un'eccezione, deve risultare che NESSUN byte e'
partito e, se la connessione non c'era, che non e' nemmeno stata aperta.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging

import pytest

from aiomeian import (
    AccessPolicy,
    CommandRejected,
    ConnectionLost,
    MeianClient,
    MeianTimeout,
    Operation,
    OperationDenied,
    Panel,
    PanelStatus,
    WriteOutcomeUnknown,
)
from aiomeian import commands as cmd
from aiomeian.access import Kind, classify
from fake_transport import FakeTransport, default_responder, envelope

HOST = "192.0.2.10"   # RFC 5737: indirizzo di documentazione, non una casa

#: ogni scrittura raggiungibile dall'API di alto livello
WRITES = {
    "arm_away": lambda p: p.arm_away(),
    "arm_stay": lambda p: p.arm_stay(),
    "disarm": lambda p: p.disarm(),
    "cancel_alarm": lambda p: p.cancel_alarm(),
    "bypass_zone": lambda p: p.set_bypass(2, True),
    "operate_switch": lambda p: p.operate_switch(1, True),
    "subscribe_push": lambda p: p.subscribe("uid"),
}

#: le stesse, scritte a mano al livello piu' basso disponibile
RAW_WRITES = [
    (cmd.WRITE["SetAlarmStatus"].path, cmd.set_alarm_status(PanelStatus.ARMED_AWAY)),
    (cmd.WRITE["SetAlarmStatus"].path, cmd.set_alarm_status(PanelStatus.DISARMED)),
    (cmd.WRITE["SetByWay"].path, cmd.set_bypass(3, True)),
    (cmd.WRITE["OpSwitch"].path, cmd.operate_switch(1, False)),
    (cmd.WRITE["Push"].path, cmd.subscribe_push("uid")),
]

#: path che esistono nel protocollo ma non nel catalogo: mai, con nessuna politica
UNKNOWN_PATHS = ["/Root/Host/Reset", "/Root/Host/WlsStudy", "/Root/Host/DelWlsDev",
                 "/Root/Host/SetSys", "/Root/Host/SetNet", "/Root/Host/FskStudy",
                 "/Root/Host/SwScan", "/Root/Pair/Other", "/Root/Host/GetNet/X"]

TUTTO = AccessPolicy.control(*Operation)


@pytest.fixture
def transport(monkeypatch) -> FakeTransport:
    fake = FakeTransport()
    monkeypatch.setattr(asyncio, "open_connection", fake.open)
    return fake


def _client(**kwargs) -> MeianClient:
    return MeianClient(HOST, timeout=0.5, keepalive=0, **kwargs)


# ------------------------------------------------------------ default


def test_il_default_e_sola_lettura() -> None:
    assert MeianClient(HOST).policy.is_read_only
    assert AccessPolicy().writes == frozenset()


@pytest.mark.parametrize("name", sorted(WRITES))
async def test_scrittura_negata_senza_aprire_la_connessione(transport, name) -> None:
    client = _client()
    with pytest.raises(OperationDenied):
        await WRITES[name](Panel(client))
    assert transport.opened == 0
    assert transport.bytes_written == 0
    assert client.denied == 1


@pytest.mark.parametrize("name", sorted(WRITES))
async def test_scrittura_negata_su_connessione_aperta(transport, name) -> None:
    client = _client()
    panel = Panel(client)
    assert await panel.status() is PanelStatus.DISARMED
    prima = list(transport.written)
    with pytest.raises(OperationDenied):
        await WRITES[name](panel)
    assert transport.written == prima, "nessun byte dopo la negazione"
    assert client.connected, "la negazione non tocca la connessione"
    await client.close()


async def test_disarm_negato_non_interrompe_la_lettura_in_volo(monkeypatch) -> None:
    """La precedenza del disinserimento chiude la connessione occupata: in sola
    lettura non deve succedere, perche' il controllo viene prima di tutto."""
    lente: list[tuple[str, int]] = []

    def responder(xml: str, sequence: int):
        if "<GetNet>" in xml:
            lente.append((xml, sequence))
            return None
        return default_responder(xml, sequence)

    fake = FakeTransport(responder)
    monkeypatch.setattr(asyncio, "open_connection", fake.open)
    client = MeianClient(HOST, timeout=2, keepalive=0)
    lettura = asyncio.create_task(client.request("GetNet"))
    while not lente:
        await asyncio.sleep(0)
    with pytest.raises(OperationDenied):
        await Panel(client).disarm()
    assert fake.opened == 1 and client.connected
    xml, sequence = lente[0]
    client._writer._reader.feed_data(default_responder(xml, sequence))
    assert (await lettura)["Mac"] == "00:00:61:00:00:01"
    await client.close()


@pytest.mark.parametrize(("path", "fields"), RAW_WRITES)
async def test_raw_request_non_aggira_la_sola_lettura(transport, path, fields) -> None:
    client = _client()
    with pytest.raises(OperationDenied):
        await client.raw_request(path, fields, idempotent=True, retry=True)
    assert transport.opened == 0 and transport.bytes_written == 0


@pytest.mark.parametrize(("path", "fields"), RAW_WRITES)
async def test_il_confine_dei_byte_ricontrolla(transport, path, fields) -> None:
    """Anche chi chiama i metodi privati sotto raw_request non scrive nulla."""
    client = _client()
    await client.connect()
    for chiamata in (lambda: client._send(path, fields),
                     lambda: client._send_locked(path, fields, None)):
        with pytest.raises(OperationDenied):
            await chiamata()
    assert transport.bytes_written == 0
    await client.close()


async def test_request_per_nome_non_aggira(transport) -> None:
    client = _client()
    with pytest.raises(OperationDenied):
        await client.request("SetAlarmStatus", DevStatus="TYP,DISARM|1")
    assert transport.bytes_written == 0


# ------------------------------------------------------------ lista bianca


@pytest.mark.parametrize("path", UNKNOWN_PATHS)
async def test_path_sconosciuto_negato_anche_con_tutto_permesso(transport, path) -> None:
    client = _client(policy=TUTTO)
    with pytest.raises(OperationDenied):
        await client.raw_request(path, {"Err": None})
    assert transport.opened == 0


@pytest.mark.parametrize("valore", ["TYP,ARM|7", "TYP,DISARM|0", "TYP,TRIGGER|4", "", None])
def test_stato_non_riconosciuto_negato(valore) -> None:
    fields = {"DevStatus": valore, "Err": None}
    with pytest.raises(OperationDenied):
        TUTTO.authorize(cmd.WRITE["SetAlarmStatus"].path, fields)


@pytest.mark.parametrize("fields", [
    {"Pos": "S32,1,1|0", "En": "BOL|T", "Err": None},
    {"Pos": "S32,0,0|2", "En": "BOL|T", "Err": None},
    {"Pos": "S32,1,1|2", "En": "BOL|X", "Err": None},
    {"Pos": "S32,1,1|2", "En": "BOL|T", "Err": None, "Extra": "x"},
])
def test_argomenti_scrittura_fuori_forma_negati(fields) -> None:
    with pytest.raises(OperationDenied):
        TUTTO.authorize(cmd.WRITE["SetByWay"].path, fields)


@pytest.mark.parametrize("name", sorted(n for n, c in cmd.READ.items() if not c.sensitive))
def test_letture_del_catalogo_ammesse(name) -> None:
    command = cmd.READ[name]
    fields = command.with_fields(Cid="STR,4|1131") if "Cid" in command.fields else \
        dict(command.fields)
    classified = AccessPolicy().authorize(command.path, fields)
    assert classified.kind is Kind.READ and classified.name == name
    assert classified.retry_safe


@pytest.mark.parametrize("name", sorted(n for n, c in cmd.READ.items() if c.sensitive))
def test_letture_sensibili_solo_se_dichiarate(name) -> None:
    command = cmd.READ[name]
    with pytest.raises(OperationDenied):
        AccessPolicy().authorize(command.path, dict(command.fields))
    AccessPolicy.read_only(sensitive_reads=True).authorize(command.path, dict(command.fields))


def test_letture_ristrette_per_nome() -> None:
    policy = AccessPolicy.read_only(reads={"GetAlarmStatus"})
    policy.authorize(cmd.READ["GetAlarmStatus"].path, dict(cmd.READ["GetAlarmStatus"].fields))
    with pytest.raises(OperationDenied):
        policy.authorize(cmd.READ["GetLog"].path, dict(cmd.READ["GetLog"].fields))
    with pytest.raises(ValueError):
        AccessPolicy.read_only(reads={"SetAlarmStatus"})


@pytest.mark.parametrize("valore", [
    "</Mac></GetNet><SetAlarmStatus><DevStatus>TYP,DISARM|1</DevStatus>",
    "STR,3|a&b", "x>y",
])
def test_iniezione_nei_campi_negata(valore) -> None:
    """build_xml non fa escaping: un valore con markup aprirebbe un altro comando."""
    with pytest.raises(OperationDenied):
        AccessPolicy().authorize(cmd.READ["GetNet"].path, {"Mac": valore, "Err": None})


def test_campo_fuori_catalogo_negato() -> None:
    with pytest.raises(OperationDenied):
        AccessPolicy().authorize(cmd.READ["GetNet"].path, {"DevStatus": None})


def test_login_e_sessione() -> None:
    classified = classify(cmd.WRITE["Client"].path, cmd.login("u", "p", "t"))
    assert classified.kind is Kind.SESSION
    AccessPolicy().authorize(cmd.WRITE["Client"].path, cmd.login("u", "p", "t"))


def test_lista_di_controllo_granulare() -> None:
    solo_disarm = AccessPolicy.control(Operation.DISARM)
    solo_disarm.authorize(cmd.WRITE["SetAlarmStatus"].path,
                          cmd.set_alarm_status(PanelStatus.DISARMED))
    for status in (PanelStatus.ARMED_AWAY, PanelStatus.ARMED_STAY, PanelStatus.CANCEL):
        with pytest.raises(OperationDenied):
            solo_disarm.authorize(cmd.WRITE["SetAlarmStatus"].path,
                                  cmd.set_alarm_status(status))
    assert not solo_disarm.is_read_only and solo_disarm.allows("disarm")


def test_politica_immutabile_e_esplicita() -> None:
    policy = AccessPolicy()
    with pytest.raises(dataclasses.FrozenInstanceError):
        policy.writes = frozenset({Operation.DISARM})  # type: ignore[misc]
    with pytest.raises(ValueError):
        AccessPolicy.control()
    with pytest.raises(ValueError):
        AccessPolicy.control("tutto")
    client = MeianClient(HOST)
    with pytest.raises(AttributeError):
        client.policy = TUTTO  # type: ignore[misc]


async def test_negazione_registrata_senza_valori(transport, caplog) -> None:
    client = _client()
    segreto = "S32,1,1|987"
    with caplog.at_level(logging.WARNING), pytest.raises(OperationDenied):
        await client.raw_request(cmd.WRITE["SetByWay"].path,
                                 {"Pos": segreto, "En": "BOL|T", "Err": None})
    assert "bypass_zone" in caplog.text
    assert segreto not in caplog.text and "987" not in caplog.text


# ------------------------------------------------------------ esiti delle scritture


async def test_scrittura_confermata(transport) -> None:
    client = _client(policy=AccessPolicy.control(Operation.ARM_STAY))
    await Panel(client).arm_stay()
    assert transport.count("SetAlarmStatus") == 1
    await client.close()


async def test_scrittura_rifiutata_e_esito_certo(monkeypatch) -> None:
    def responder(xml: str, sequence: int):
        if "<SetAlarmStatus>" in xml:
            return envelope("<Root><Host><SetAlarmStatus><Err>ERR|05</Err>"
                            "</SetAlarmStatus></Host></Root>", sequence)
        return default_responder(xml, sequence)

    fake = FakeTransport(responder)
    monkeypatch.setattr(asyncio, "open_connection", fake.open)
    client = _client(policy=AccessPolicy.control(Operation.ARM_AWAY))
    with pytest.raises(CommandRejected):
        await Panel(client).arm_away()
    assert fake.count("SetAlarmStatus") == 1
    await client.close()


@pytest.mark.parametrize("comportamento", ["ingoia", "chiude"])
async def test_scrittura_ambigua_mai_ritentata(monkeypatch, comportamento) -> None:
    def responder(xml: str, sequence: int):
        if "<SetAlarmStatus>" in xml:
            return None if comportamento == "ingoia" else b""
        return default_responder(xml, sequence)

    fake = FakeTransport(responder)
    monkeypatch.setattr(asyncio, "open_connection", fake.open)
    client = MeianClient(HOST, timeout=0.2, keepalive=0,
                         policy=AccessPolicy.control(Operation.DISARM))
    with pytest.raises(WriteOutcomeUnknown) as info:
        # anche chiedendo esplicitamente il ritentativo, una scrittura non si ripete
        await client.raw_request(cmd.WRITE["SetAlarmStatus"].path,
                                 cmd.set_alarm_status(PanelStatus.DISARMED),
                                 retry=True, idempotent=True, priority=True)
    assert info.value.operation == "disarm"
    atteso = MeianTimeout if comportamento == "ingoia" else ConnectionLost
    assert isinstance(info.value.__cause__, atteso)
    assert fake.count("SetAlarmStatus") == 1
    # la lettura successiva riparte su una connessione nuova e funziona
    assert await Panel(client).status() is PanelStatus.DISARMED
    assert fake.count("SetAlarmStatus") == 1
    await client.close()


async def test_scrittura_mai_partita_non_e_ambigua(monkeypatch) -> None:
    fake = FakeTransport(refuse=True)
    monkeypatch.setattr(asyncio, "open_connection", fake.open)
    client = _client(policy=AccessPolicy.control(Operation.DISARM))
    with pytest.raises(ConnectionLost) as info:
        await Panel(client).disarm()
    assert not isinstance(info.value, WriteOutcomeUnknown)
    assert fake.bytes_written == 0


async def test_lettura_ritentata_una_volta_sola(monkeypatch) -> None:
    def responder(xml: str, sequence: int):
        return None if "<GetAlarmStatus>" in xml else default_responder(xml, sequence)

    fake = FakeTransport(responder)
    monkeypatch.setattr(asyncio, "open_connection", fake.open)
    client = MeianClient(HOST, timeout=0.1, keepalive=0)
    with pytest.raises(MeianTimeout):
        await Panel(client).status()
    assert fake.count("GetAlarmStatus") == 2, "una lettura si ritenta una volta, non di piu'"
    assert fake.opened == 2
    await client.close()


# ------------------------------------------------------------ igiene dei messaggi


async def test_errore_di_connessione_senza_indirizzo(monkeypatch) -> None:
    fake = FakeTransport(refuse=True)
    monkeypatch.setattr(asyncio, "open_connection", fake.open)
    with pytest.raises(ConnectionLost) as info:
        await _client().connect()
    assert HOST not in str(info.value)
    assert "ECONNREFUSED" in str(info.value)


async def test_frame_malformato_non_viene_registrato(monkeypatch, caplog) -> None:
    """Un payload non interpretabile si registra per lunghezza, mai per contenuto."""
    segreto = "Camera dei bambini"

    def responder(xml: str, sequence: int):
        if "<GetNet>" in xml:
            return envelope(f"<Root><Host><GetNet><Name>{segreto}", sequence) + \
                default_responder(xml, sequence)
        return default_responder(xml, sequence)

    fake = FakeTransport(responder)
    monkeypatch.setattr(asyncio, "open_connection", fake.open)
    client = _client()
    with caplog.at_level(logging.DEBUG):
        info = await client.request("GetNet")
    assert info["Mac"] == "00:00:61:00:00:01"
    assert "non interpretabile" in caplog.text
    assert segreto not in caplog.text
    await client.close()


async def test_header_con_lunghezza_negativa_sblocca_subito(monkeypatch) -> None:
    """Un header impossibile chiude la connessione e sblocca chi aspetta,
    invece di lasciarlo appeso fino al timeout o far morire il lettore."""
    rotti = []

    def responder(xml: str, sequence: int):
        if not rotti:
            rotti.append(1)
            return b"@ieM-001000100000"
        return default_responder(xml, sequence)

    fake = FakeTransport(responder)
    monkeypatch.setattr(asyncio, "open_connection", fake.open)
    client = MeianClient(HOST, timeout=5, keepalive=0)
    loop = asyncio.get_running_loop()
    inizio = loop.time()
    assert await Panel(client).status() is PanelStatus.DISARMED   # ritentata
    assert loop.time() - inizio < 1, "il frame rotto non deve costare un timeout"
    assert fake.opened == 2
    await client.close()
