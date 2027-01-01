# Il protocollo Meian, e le trappole trovate sul campo

Note tecniche raccolte sviluppando questa libreria contro una centrale reale.
Le specifiche di partenza vengono da [wildstray/meian-client](https://github.com/wildstray/meian-client);
Le note seguenti descrivono i formati necessari all'interoperabilità della libreria.

> Questo documento descrive un protocollo di rete locale. Non contiene la
> configurazione di nessun impianto specifico: i dump di diagnostica restano fuori
> dal repository (vedi `.gitignore`).

## Trasporto

TCP, porta **18034**. Un messaggio è fatto di 16 byte di header, il payload e 4 byte di coda:

```
@ieM | %04d lunghezza | %04d sequenza | 0000 | payload | %04d
```

Tre tipi di messaggio:

| tipo | significato |
|---|---|
| `@ieM` | richiesta e relativa risposta |
| `@alA` | evento spontaneo dalla centrale (allarme, apertura, inserimento) |
| `%maI` | keepalive — **frame di 4 byte in tutto**, vedi trappola 8 |

Il payload è XML passato in XOR con una **chiave fissa di 128 byte** (indice `i & 0x7f`,
quindi riparte ogni 128 byte). La chiave è pubblica in tutti i progetti open source:
la cifratura non protegge niente, rende solo illeggibile il traffico a un occhio distratto.

La lunghezza è dichiarata nell'header e **va usata**: leggere un blocco di dimensione
fissa (`recv(1024)`) funziona finché le risposte sono corte e si rompe sulle liste.

## Tipi di dato

I valori non sono stringhe nude ma tipizzati:

```
STR,16|Cucina        S32,0,99|7           TYP,ARM|0         BOL|T
MAC,17|00:11:22:..   IPA,16|192.0.2.5   HMA,5|08:30       ERR|02
DTA,19|2026.09.11.13.34.35                GBA,16|494E47524553534F
```

`GBA` e `NEA` sono **byte in esadecimale**: `494E47524553534F` → `INGRESSO`.
È così che viaggiano i nomi delle zone.

## Le dieci trappole

1. **I nomi zona sono in `GBA`.** `pyialarm` non gestisce affatto il tipo, ed è il
   motivo per cui l'integrazione Home Assistant mostra zone senza nome. Le altre
   librerie decodificano in UTF-8 con `errors="ignore"`: le centrali cinesi scrivono
   in GB2312/GBK, quindi un nome accentato perde caratteri in silenzio. Serve una
   cascata utf-8 → gbk → latin-1, e in ultima istanza tenere il dato grezzo.

2. **Lo stesso campo cambia codifica.** Nel log eventi `Name` è dichiarato `STR,16`
   ma contiene testo per gli eventi utente (`User/Zone 70`) ed esadecimale per gli
   eventi di zona. Va riconosciuto a runtime — controllando che la decodifica
   produca testo stampabile, altrimenti un nome legittimo come `ABBA` viene
   interpretato come esadecimale.

3. **I tipi variano col firmware.** `AlarmLimit` arriva come `BOL` dove la
   documentazione della community dice `S32`. Il parser deve essere tollerante:
   decodificare per prefisso, non per schema atteso.

4. **"Vuoto" non significa "assente".** I comandi non implementati dal firmware
   rispondono con `Total` vuoto invece di un errore. Collassare le due cose in una
   lista vuota porta a conclusioni sbagliate — per esempio a dedurre che un impianto
   non ha sensori radio quando è quasi tutto radio.

5. **Ogni risposta è preceduta da `<Err>ERR|00</Err>` fuori dal root.** È XML non
   valido: va ripulito prima del parsing.

6. **Le pagine sono minuscole.** `GetByWay` risponde 10 elementi per volta, `GetZone`
   e `GetLog` **due**. Leggere i 512 eventi di log richiede 256 round-trip: senza
   cache e connessione persistente è inutilizzabile.

7. **Il numero di sequenza non è sempre rispettato.** Alcuni firmware rispondono con
   una sequenza diversa da quella richiesta. Se c'è una sola richiesta in volo la
   risposta è per forza la sua, ma va gestito esplicitamente.

8. **Il keepalive è un frame di 4 byte.** `%maI` e basta: niente lunghezza, niente
   payload, niente coda. La centrale lo manda da sola dopo qualche minuto di
   connessione aperta. Chi legge sempre 16 byte di header si mangia i primi 12 byte
   del messaggio successivo e muore così:

   ```
   ProtocolError: header non numerico: b'%maI@ieM03480085'
                                         ^^^^ il battito, poi l'header vero
   ```

   È il motivo per cui qui si leggono prima i 4 byte del tipo e solo dopo si decide
   quanti byte restano da leggere. Vale anche in scrittura: mandare `%maI` seguito da
   zeri di riempimento fa interpretare l'eccesso come l'inizio di un frame nuovo.

   Questa trappola scatta solo su connessioni **persistenti**: chi apre e chiude un
   socket per ogni comando non la incontra mai, ed è probabilmente il motivo per cui
   non è documentata da nessuna parte.

9. **Niente pipelining: una richiesta per volta.** Mandare due comandi senza
   aspettare la prima risposta sembra sicuro — c'è il numero di sequenza, un task
   lettore sa rimettere in ordine — e invece la centrale risponde con frame
   troncati. La lunghezza dichiarata nell'header non corrisponde ai byte che
   arrivano, la connessione si disallinea e si finisce a leggere un header dentro
   il payload cifrato di un altro messaggio:

   ```
   WARNING: messaggio non interpretabile: <Err>ERR|00</Err><Root>...<L0>S32
   ProtocolError: tipo messaggio sconosciuto: b'g\x0c\x150'
   ```

   Leggere le 4 pagine delle 40 zone in parallelo sembrava il modo di campionare
   ogni secondo senza costi. Non si può: il costo è quattro scambi in fila, punto.
   Il task lettore resta comunque necessario, ma per i frame non sollecitati
   (keepalive e push), non per parallelizzare le richieste.

10. **I frame push non rispettano la lunghezza che dichiarano.** Un `@alA` finisce
    al marcatore `FFFF`, non dopo i byte annunciati nel suo header. Chi si fida
    della lunghezza lascia il resto del frame nel socket, e la connessione si
    disallinea **subito dopo ogni evento** — cioè proprio nel momento in cui
    serviva di più. Va letto fino al marcatore.

    Questo spiega anche perché nelle altre librerie questi frame, al massimo,
    vengono *scartati* cercando `FFFF` invece che letti.

## Comandi

55 comandi noti: 27 di lettura (`Get*`) e 28 di scrittura o azione. Il catalogo è in
`src/aiomeian/commands.py`. Quelli di lettura sono generati dal reverse engineering;
quelli di scrittura sono scritti a mano, uno per uno, e sono solo cinque: login, push,
inserimento/disinserimento, esclusione zona, comando uscite.

**Non implementati di proposito**: `WlsStudy`, `FskStudy`, `SwScan`, `Reset`,
`DelWlsDev`. Mettono la centrale in apprendimento o la riportano ai valori di
fabbrica: non hanno posto in una libreria di automazione.

### Radio o cablata: dove sta davvero l'informazione

`GetWlsStatus` (numero di zona → batteria, tamper, stato del dispositivo radio) e
`GetWlsList` sembrano i comandi giusti — in node-ialarm sono commentati con `// ????`
e nessuna libreria Python li usa. Verificati sul campo: **esistono ma non sono
implementati**. Rispondono rimandando indietro i campi vuoti, `<Num/><Bat></Bat>`,
senza errore. Dedurne "zona cablata" porta a dichiarare cablato un impianto quasi
tutto radio (errore fatto e corretto, vedi trappola 4).

L'informazione sta altrove:

- **`GetSensor`** è la tabella dei sensori radio appresi: N slot (32 sulla centrale
  provata), uno per zona, contenenti il codice a 9 cifre del dispositivo
  (`NUM,9,9|123456789`). Slot pieno = su quella zona c'è un sensore radio; slot
  vuoto = ingresso cablato. Le zone **oltre** la tabella (33-40 su una centrale a 40
  zone con 32 slot) sono gli ingressi cablati sulla scheda.
- **Batteria scarica e supervisione persa** non hanno un comando dedicato: sono i
  bit 4 e 5 della maschera di `GetByWay`, che si legge già per lo stato delle zone.

Da qui una regola pratica per leggere una centrale sconosciuta: contare gli slot di
`GetSensor` e confrontarli col totale di `GetByWay`. La differenza sono gli ingressi
cablati.

### Uscite comandate: GetSwitch e GetSwitchInfo

Verificato sul campo (centrale ST-IVCGT, 25 set 2026, XML grezzo in `recon_out/`).
Le uscite sono 16 slot, letti da due comandi paginati allineati per posizione:

- **`GetSwitch`** — la tabella dei **codici** degli attuatori, come `GetSensor` per
  le zone: righe `NUM,9,9|<codice>` (vuoto = slot non configurato).

  ```
  <GetSwitch><Total>S32,0,16|16</Total><Offset>S32,0,16|0</Offset>
  <Ln>S32,0,16|8</Ln><L0>NUM,9,9|</L0>...<L7>NUM,9,9|</L7><Err></Err></GetSwitch>
  ```

- **`GetSwitchInfo`** — nome, fascia oraria e stato di ogni uscita:

  ```
  <L0><Name>GBA,16|</Name><Open>HMA,5|02:00</Open>
  <Close>HMA,5|09:00</Close><Status>TYP,NO|3</Status></L0>
  ```

  `Name` è GBA (esadecimale, come i nomi zona); `Open`/`Close` sono orari `HMA`
  (accensione/spegnimento programmati, `00:00`/`00:00` = nessuna programmazione);
  `Status` è un `TYP`.

**Quello che questi comandi NON danno è lo stato acceso/spento reale dell'uscita.**
`OpSwitch` la comanda, ma non c'è modo di rileggerne lo stato con questi comandi.
Per questo `Panel.switches()` è di sola lettura (nome/codice/orari) e in Home
Assistant le uscite, per ora, non diventano né `switch` né `binary_sensor`: non
c'è uno stato affidabile da mostrare.

### A chi arriva un evento: GetSendby

`GetSendby` prende un **Cid** (codice Contact ID di un evento) e dice su quali
canali la centrale lo inoltra:

```
<GetSendby><Cid>STR,4|1131</Cid><Tel>BOL|T</Tel><Voice>BOL|T</Voice>
<Sms>BOL|T</Sms><Email>BOL|F</Email><Err></Err></GetSendby>
```

Verificato: gli allarmi (`11xx`) escono su telefono, voce e SMS; inserimento,
disinserimento ed esclusione zona solo su telefono. È il modo di controllare se un
allarme finisce davvero a qualcuno. Esposto da `Panel.event_routing(cid)`.

### GetWlsStatus, di nuovo

Ricontrollato il 25 set 2026 su una zona radio (1) e una cablata (33): **entrambe
rispondono coi campi vuoti** (`<Num/><Bat></Bat><Tamp></Tamp><Status></Status>`),
senza errore. Conferma definitiva che il comando non è implementato su questo
firmware, radio o cablata che sia la zona.

## Eventi push

**Non serve né login né sottoscrizione.** La centrale manda i messaggi `@alA` a
chiunque abbia una connessione TCP aperta, appena succede qualcosa. I comandi
`/Root/Pair/Client` e `/Root/Pair/Push` esistono, ma sulla centrale provata la
sottoscrizione esplicita viene rifiutata chiudendo la connessione — con l'effetto
paradossale che *tentare* di sottoscriversi fa perdere gli eventi, perché si resta
in ascolto di un socket morto.

La ricetta è quindi banale, una volta che la si conosce: apri la connessione,
tienila viva, leggi. Gli eventi arrivano così:

```xml
<Root><Host><Alarm>
  <Cid>STR,4|1131</Cid><Content>STR,12|...</Content>
  <Time>DTA|2026.09.11.13.00.00</Time><Zone>S32,0,99|4</Zone>
  <ZoneName>STR,16|...</ZoneName><Name>STR,15|...</Name>
</Alarm></Host></Root>
```

`Cid` è un codice **Contact ID**: prefisso `1` = evento, `3` = ripristino o chiusura.
`1401` disinserito, `3401` inserito totale, `3441` inserito parziale, `1570` zona
esclusa, `1131` allarme perimetrale, `1384` batteria sensore scarica. La tabella è
in `const.py`.

Ricevere i push richiede che qualcuno legga il socket mentre nessuna richiesta è in
corso: è il motivo per cui questa libreria ha un task lettore separato invece del
solito `send` + `recv`.

## Sicurezza

Usare la libreria solo su dispositivi autorizzati, con una rete segregata. Il protocollo legacy non va esposto su Internet. La politica di accesso del client è descritta in [HA_CONTRACT.md](HA_CONTRACT.md).
