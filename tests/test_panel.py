"""Test del client e dell'API di alto livello contro la centrale finta."""

import asyncio
import contextlib

import pytest
import pytest_asyncio

from aiomeian import AccessPolicy, MeianClient, Operation, Panel, PanelStatus, ZoneFlag
from aiomeian.client import (
    ConnectionLost,
    MeianError,
    MeianTimeout,
    WriteOutcomeUnknown,
)
from emulator import PanelEmulator

pytestmark = pytest.mark.asyncio

#: Questi test esercitano la meccanica delle scritture contro l'emulatore, quindi
#: il client dichiara esplicitamente le operazioni (il default e' sola lettura,
#: provato in test_access.py). La sottoscrizione push resta fuori di proposito.
CONTROLLO = AccessPolicy.control(
    Operation.ARM_AWAY, Operation.ARM_STAY, Operation.DISARM, Operation.CANCEL_ALARM,
    Operation.BYPASS_ZONE, Operation.OPERATE_SWITCH,
)


@pytest_asyncio.fixture
async def panel():
    emulator = await PanelEmulator().start()
    client = MeianClient("127.0.0.1", emulator.port, timeout=5, keepalive=0,
                         policy=CONTROLLO)
    await client.connect()
    try:
        yield Panel(client), emulator
    finally:
        await client.close()
        await emulator.stop()


async def test_stato(panel):
    p, _ = panel
    assert await p.status() is PanelStatus.DISARMED


async def test_identita(panel):
    p, _ = panel
    info = await p.info()
    assert info["Mac"] == "00:00:61:00:00:01"
    assert info["Name"].strip() == "TCPIP_PANEL"


async def test_zone_con_nomi_e_stato(panel):
    """Le pagine sono da due elementi: qui si verifica che vengano unite tutte."""
    p, _ = panel
    zones = await p.zones()
    assert [z.name for z in zones] == [
        "INGRESSO", "FINESTRA CUCINA", "RADAR SOGGIORNO", "Anta Port.Fin"
    ]
    assert zones[0].in_use
    assert zones[3].flags & ZoneFlag.FAULT and zones[3].open


async def test_radio_dalla_tabella_sensori(panel):
    """Slot con codice = sensore radio appreso su quella zona."""
    p, _ = panel
    zones = await p.wireless_status(await p.zones())
    assert [z.wireless for z in zones] == [True, True, False, False]
    assert zones[0].rf_code == "123456789"
    assert zones[2].wireless_detail == "slot radio vuoto: ingresso cablato"


async def test_zone_oltre_la_tabella_sono_cablate(panel):
    """Le zone oltre gli slot radio sono gli ingressi cablati sulla scheda."""
    p, _ = panel
    zones = await p.wireless_status(await p.zones())
    assert zones[3].wireless is False
    assert "oltre i 3 slot" in zones[3].wireless_detail


async def test_getwlsstatus_non_e_implementato(panel):
    """Regressione: GetWlsStatus risponde coi campi vuoti e SENZA errore.

    La prima versione ne deduceva "zona cablata" e dichiarava cablato un impianto
    quasi tutto radio. Un comando che non risponde non e' una risposta.
    """
    p, _ = panel
    esito = await p.probe_wls_commands(zone=2)
    assert esito["GetWlsStatus"]["Bat"] == ""
    assert not esito["GetWlsList"].get("Total")


async def test_log_decodifica_nome_esadecimale(panel):
    p, _ = panel
    events = await p.log(limit=8)
    assert events[0].description == "inserito totale da utente"
    assert events[1].description == "zona esclusa (bypass)"
    assert events[1].name == "Anta Port.Fin"


async def test_comando_non_supportato_alza_errore(panel):
    p, _ = panel
    with pytest.raises(MeianError):
        await p.client.request("GetEmail")


async def test_lista_vuota_non_e_errore(panel):
    """GetArea risponde 'vuoto' perche' il firmware non ha partizioni: non e' un errore."""
    p, _ = panel
    assert await p.client.request_list("GetArea") == []


async def test_evento_push_arriva_senza_interrogare(panel):
    p, emulator = panel
    ricevuti = []
    p.on_event(ricevuti.append)
    await emulator.send_push()          # nessuna sottoscrizione: non serve
    for _ in range(50):
        if ricevuti:
            break
        await asyncio.sleep(0.02)
    assert ricevuti, "nessun evento push ricevuto"
    evento = ricevuti[0]
    assert evento.code == "1131"
    assert evento.description == "allarme perimetrale"
    assert evento.name == "Anta Port.Fin"
    assert evento.zone == 4


async def test_keepalive_da_4_byte_non_rompe_il_lettore(panel):
    """Regressione: il keepalive della centrale e' un frame di SOLI 4 byte.

    Leggendone 16 come per gli altri messaggi si mangiano i primi 12 byte del
    messaggio successivo, e la connessione muore dopo qualche minuto con
    "header non numerico: b'%maI@ieM03480085'". Visto sulla centrale vera.
    """
    p, emulator = panel
    emulator.keepalive_before_reply = True
    assert await p.status() is PanelStatus.DISARMED
    assert await p.status() is PanelStatus.DISARMED
    info = await p.info()
    assert info["Mac"] == "00:00:61:00:00:01"


async def test_mai_due_richieste_insieme_sul_filo(panel):
    """Regressione: la centrale non regge il pipelining.

    Mandandole due richieste ravvicinate risponde con frame troncati e la
    connessione si disallinea ("tipo messaggio sconosciuto: b'g\\x0c\\x150'",
    cioe' si sta leggendo dentro il payload cifrato di un altro messaggio).
    Chi chiama puo' usare gather: il client le mette in fila lui.
    """
    p, _ = panel
    p.client.max_in_flight = 0
    await asyncio.gather(p.status(), p.info(), p.zones(), p.log(limit=4))
    assert p.client.max_in_flight == 1, "richieste sovrapposte sul filo"


async def test_richieste_concorrenti(panel):
    """Il task lettore smista per numero di sequenza: le richieste possono accavallarsi."""
    p, _ = panel
    risultati = await asyncio.gather(
        p.status(), p.info(), p.status(), p.info()
    )
    assert risultati[0] is PanelStatus.DISARMED
    assert risultati[1]["Name"].strip() == "TCPIP_PANEL"


async def test_riconnessione_dopo_caduta(panel):
    """Se la centrale chiude la connessione, la richiesta successiva la riapre."""
    p, _ = panel
    await p.status()
    await p.client.close()
    assert await p.status() is PanelStatus.DISARMED


async def test_chiusura_remota_in_idle_riapre_la_connessione(panel):
    p, emulator = panel
    assert await p.status() is PanelStatus.DISARMED
    old_reader = p.client._reader_task
    emulator.disconnect_clients()
    await asyncio.wait_for(old_reader, 2)
    assert not p.client.connected
    assert p.client._writer is None
    assert await p.status() is PanelStatus.DISARMED
    assert emulator.connections == 2


async def test_chiusura_remota_durante_richiesta_non_espone_oserror(panel):
    p, emulator = panel
    emulator.close_after_command = "SetByWay"
    with pytest.raises(WriteOutcomeUnknown) as info:
        await p.set_bypass(2, True)
    assert isinstance(info.value.__cause__, ConnectionLost)
    assert info.value.operation == "bypass_zone"
    assert not p.client.connected
    assert await p.status() is PanelStatus.DISARMED
    assert emulator.connections == 2


async def test_request_generica_non_ritenta_attuazione_ambigua(panel):
    p, emulator = panel
    emulator.close_after_command = "SetAlarmStatus"
    with pytest.raises(WriteOutcomeUnknown):
        await p.client.request("SetAlarmStatus", DevStatus="TYP,ARM|0")
    assert sum("<SetAlarmStatus>" in xml for xml in emulator.requests) == 1


async def test_request_generica_non_ritenta_scrittura_in_timeout(panel):
    p, emulator = panel
    p.client.timeout = 0.1
    emulator.swallow_next = 1
    with pytest.raises(WriteOutcomeUnknown) as info:
        await p.client.request("SetByWay", Pos="S32,1,1|2", En="BOL|T")
    assert isinstance(info.value.__cause__, MeianTimeout)
    assert sum("<SetByWay>" in xml for xml in emulator.requests) == 1
    assert await p.status() is PanelStatus.DISARMED
    assert emulator.connections == 2


async def test_cold_start_concorrente_apre_un_solo_socket():
    emulator = await PanelEmulator().start()
    client = MeianClient("127.0.0.1", emulator.port, timeout=2, keepalive=30)
    try:
        results = await asyncio.gather(*(client.request("GetNet") for _ in range(8)))
        assert all(result["Mac"] == "00:00:61:00:00:01" for result in results)
        assert emulator.connections == 1
        assert client.max_in_flight == 1
        readers = [task for task in asyncio.all_tasks()
                   if task.get_coro().__qualname__ == "MeianClient._read_loop"]
        keepalives = [task for task in asyncio.all_tasks()
                      if task.get_coro().__qualname__ == "MeianClient._keepalive_loop"]
        assert readers == [client._reader_task]
        assert keepalives == [client._keepalive_task]
    finally:
        await client.close()
        await emulator.stop()


async def test_stato_sconosciuto_e_errore_applicativo(panel):
    p, emulator = panel
    emulator.status_override = 99
    with pytest.raises(MeianError, match="stato centrale sconosciuto: 99"):
        await p.status()


async def test_silenzio_della_centrale_viene_recuperato(panel):
    """Regressione: la centrale a volte non risponde, senza chiudere la connessione.

    Succede mentre gestisce un evento radio. Prima il timeout risaliva fino a
    terminare il programma; ora la richiesta viene ritentata su una connessione
    nuova.
    """
    p_, emulator = panel
    p_.client.timeout = 0.4
    emulator.swallow_next = 1
    assert await p_.status() is PanelStatus.DISARMED


async def test_il_monitor_non_muore_se_la_centrale_tace(panel):
    """Un monitor che gira per giorni non puo' terminare per un intoppo."""
    import emulator as emu_mod

    p_, emulator = panel
    p_.client.timeout = 0.3
    problemi, cambi = [], []
    task = asyncio.create_task(p_.watch_changes(
        lambda zona, prima: cambi.append(zona.number),
        interval=0.1,
        on_problem=lambda err, attesa: problemi.append(attesa)))
    await asyncio.sleep(0.3)
    emulator.swallow_next = 3
    await asyncio.sleep(1.6)
    originale = emu_mod.ZONES[1]
    emu_mod.ZONES[1] = ("FINESTRA CUCINA", 2, 9)      # apertura dopo il disturbo
    try:
        await asyncio.sleep(0.8)
    finally:
        emu_mod.ZONES[1] = originale
        task.cancel()
    assert problemi, "il silenzio non e' stato notato"
    assert 2 in cambi, "il monitor non si e' ripreso dopo il silenzio"


async def test_push_senza_sottoscrizione_e_connessione_ancora_allineata(panel):
    """Regressione doppia, la scoperta piu' importante di tutte.

    1. La centrale manda gli eventi `@alA` a chiunque sia connesso: niente login,
       niente sottoscrizione. Basta tenere aperta la connessione e leggere.
    2. Quei frame NON rispettano la lunghezza dichiarata nel loro header: finiscono
       al marcatore FFFF. Fidandosi della lunghezza restano byte nel socket e la
       connessione si disallinea subito dopo ogni evento — che e' esattamente
       quello che si vedeva sul campo: un allarme vero, e poi
       "stream disallineato: tipo messaggio sconosciuto".
    """
    p_, emulator = panel
    eventi = []
    p_.on_event(eventi.append)

    await emulator.send_push()          # nessuna subscribe, di proposito
    for _ in range(50):
        if eventi:
            break
        await asyncio.sleep(0.02)
    assert eventi, "evento push non ricevuto"
    assert eventi[0].code == "1131"

    # la meta' che contava davvero: dopo l'evento si continua a parlare
    assert await p_.status() is PanelStatus.DISARMED
    assert len(await p_.zones()) == 4


async def test_centrale_sparita_dalla_rete(panel):
    """Regressione: se la centrale sparisce, il fallimento deve essere un
    ConnectionLost, non un OSError grezzo.

    Sul campo: dopo tre ore e mezza di monitor la centrale e' uscita dalla rete,
    la riconnessione ha alzato `OSError: [WinError 1232] Impossibile raggiungere
    la destinazione del percorso di rete`, e siccome nessuno lo catturava il ciclo
    e' morto dopo aver retto tutto il resto della serata.
    """
    p_, emulator = panel
    p_.client.timeout = 0.4
    await p_.client.close()
    await emulator.stop()               # la centrale sparisce
    with pytest.raises(ConnectionLost):
        await p_.status()


async def test_il_monitor_riprende_quando_la_centrale_ritorna(panel):
    """Il ciclo sopravvive alla sparizione e riparte da solo al ritorno."""
    p_, emulator = panel
    porta = emulator.port
    p_.client.timeout = 0.3
    problemi = []
    task = asyncio.create_task(p_.watch_changes(
        lambda zona, prima: None, interval=0.1,
        on_problem=lambda err, attesa: problemi.append(err)))
    await asyncio.sleep(0.3)

    await p_.client.close()
    await emulator.stop()               # via dalla rete
    await asyncio.sleep(1.2)
    assert problemi, "la sparizione non e' stata notata"
    assert task.done() is False, "il monitor e' morto invece di aspettare"

    ritornata = await PanelEmulator(port=porta).start()   # e rieccola
    try:
        await asyncio.sleep(2.5)
        assert await p_.status() is PanelStatus.DISARMED
    finally:
        task.cancel()
        await p_.client.close()   # prima il client, poi il server: vedi stop()
        await ritornata.stop()


async def test_comandi_di_scrittura_hanno_effetto(panel):
    """Inserimento, disinserimento ed esclusione, verificati rileggendo.

    Il numero di zona va codificato `S32,1,1|N`: e' la forma usata da
    meian-client e node-ialarm contro centrali vere. L'emulatore accetta solo
    quella, cosi' se qualcuno la cambia il test lo dice subito.
    """
    p_, _ = panel

    await p_.arm_stay()
    assert await p_.status() is PanelStatus.ARMED_STAY
    await p_.arm_away()
    assert await p_.status() is PanelStatus.ARMED_AWAY
    await p_.disarm()
    assert await p_.status() is PanelStatus.DISARMED

    await p_.set_bypass(2, True)
    zone = {z.number: z for z in await p_.zones()}
    assert zone[2].flags & ZoneFlag.BYPASS
    await p_.set_bypass(2, False)
    zone = {z.number: z for z in await p_.zones()}
    assert not zone[2].flags & ZoneFlag.BYPASS


async def test_switches_lette_dalla_tabella(panel):
    """Le uscite si leggono unendo GetSwitch (codici) e GetSwitchInfo (nome, orari).

    Formato verificato sulla centrale vera: la prima uscita dell'emulatore e'
    configurata, la seconda no, quindi torna solo la prima.
    """
    p, _ = panel
    uscite = await p.switches()
    assert len(uscite) == 1
    u = uscite[0]
    assert u.number == 1
    assert u.name == "Luce Giardino"
    assert u.code == "135790246"
    assert u.open_time == "02:00" and u.close_time == "09:00"
    assert u.configured


async def test_event_routing_da_getsendby(panel):
    """GetSendby (arg Cid) dice come viene inoltrato un evento.

    Verificato sul campo: un allarme (11xx) esce su telefono, voce e SMS; un
    inserimento/disinserimento solo su telefono.
    """
    p, _ = panel
    allarme = await p.event_routing("1131")
    assert allarme == {"tel": True, "voice": True, "sms": True, "email": False}
    inser = await p.event_routing("3401")
    assert inser == {"tel": True, "voice": False, "sms": False, "email": False}


async def test_disinserimento_ha_precedenza_su_inserimento_lento(panel):
    """Regressione dal campo: il disinserimento non deve restare in coda.

    La centrale tace per qualche secondo dopo un inserimento. Siccome una richiesta
    per volta tiene il lucchetto fino alla risposta, un disinserimento premuto
    subito dopo l'inserimento resterebbe bloccato fino al timeout — ed e' proprio
    quello che rendeva il pannello "in pausa" in Home Assistant. Con la precedenza
    il disinserimento chiude la connessione occupata, riapre e parte subito.
    """
    p_, emulator = panel
    emulator.arm_response_delay = 3.0     # centrale muta 3s dopo l'inserimento
    p_.client.timeout = 10
    loop = asyncio.get_running_loop()

    arm = asyncio.create_task(p_.arm_away())
    await asyncio.sleep(0.3)              # l'inserimento parte e tiene il lucchetto

    inizio = loop.time()
    await p_.disarm()                    # prioritario: non aspetta i 3s dell'arm
    assert loop.time() - inizio < 1.5, "il disinserimento e' rimasto in coda"
    assert await p_.status() is PanelStatus.DISARMED

    # l'inserimento e' stato interrotto dalla precedenza: non deve restare appeso
    with contextlib.suppress(Exception):
        await asyncio.wait_for(arm, 2)


async def test_disinserimento_prioritario_con_richieste_in_coda(panel):
    p, emulator = panel
    emulator.arm_response_delay = 3.0
    emulator.response_delays["GetNet"] = 2.0
    p.client.timeout = 5
    arm = asyncio.create_task(p.arm_away())
    for _ in range(100):
        if any("<SetAlarmStatus>" in xml for xml in emulator.requests):
            break
        await asyncio.sleep(0.01)
    assert p.client._send_lock.locked()
    queued = [asyncio.create_task(p.info()) for _ in range(3)]
    await asyncio.sleep(0)
    await asyncio.wait_for(p.disarm(), 1.5)
    # l'inserimento interrotto e' partito senza conferma: esito ignoto, non ritentato
    with pytest.raises(WriteOutcomeUnknown):
        await asyncio.wait_for(arm, 2)
    await asyncio.wait_for(asyncio.gather(*queued), 7)
    assert await p.status() is PanelStatus.DISARMED
    assert emulator.connections >= 2
    assert p.client.max_in_flight == 1


async def test_retry_lettura_interrotta_non_chiude_il_disarm(panel):
    p, emulator = panel
    emulator.response_delays["GetNet"] = 2.0
    slow_read = asyncio.create_task(p.info())
    for _ in range(100):
        if any("<GetNet>" in xml for xml in emulator.requests):
            break
        await asyncio.sleep(0.01)
    assert p.client._send_lock.locked()
    queued = asyncio.create_task(p.status())
    await asyncio.sleep(0)
    await asyncio.wait_for(p.disarm(), 1.5)
    await asyncio.wait_for(asyncio.gather(slow_read, queued), 5)
    assert await p.status() is PanelStatus.DISARMED
    assert p.client.max_in_flight == 1


async def test_disarm_prioritario_con_login_configurato():
    emulator = await PanelEmulator().start()
    client = MeianClient("127.0.0.1", emulator.port, timeout=5, keepalive=0,
                         uid="test", password="test", policy=CONTROLLO)
    p = Panel(client)
    try:
        await client.connect()
        emulator.arm_response_delay = 2.0
        arm = asyncio.create_task(p.arm_away())
        for _ in range(100):
            if any("<SetAlarmStatus>" in xml for xml in emulator.requests):
                break
            await asyncio.sleep(0.01)
        await asyncio.wait_for(p.disarm(), 1.5)
        with pytest.raises(WriteOutcomeUnknown):
            await asyncio.wait_for(arm, 2)
        assert await p.status() is PanelStatus.DISARMED
        assert sum("<SetAlarmStatus>" in x and "ARM|0" in x for x in emulator.requests) == 1
    finally:
        await client.close()
        await emulator.stop()


async def test_operate_switch_ha_effetto(panel):
    """Accensione/spegnimento di un'uscita comandata (OpSwitch).

    Come per l'esclusione zona, il numero dell'uscita va codificato `S32,1,1|N`:
    l'emulatore traccia lo stato solo se il comando arriva in quella forma, cosi'
    se qualcuno cambia la codifica il test lo dice subito. Nessuna uscita fisica
    viene toccata: si verifica sullo stato dell'emulatore.
    """
    import emulator as emu_mod

    p_, _ = panel
    await p_.operate_switch(1, True)
    assert emu_mod.SWITCHES == {1: True}
    await p_.operate_switch(1, False)
    assert emu_mod.SWITCHES == {1: False}
