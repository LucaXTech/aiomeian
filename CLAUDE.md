# aiomeian — note per la contribuzione

Libreria Python asincrona e integrazione Home Assistant legacy, con il sottoprogetto iAlarm-MK. Le due famiglie usano protocolli diversi.

## Sicurezza e privacy

- Tutti i test automatici devono usare esclusivamente emulatori e mock offline. I test su impianti reali richiedono l'autorizzazione del proprietario.
- Non committare identificativi, credenziali, indirizzi di rete privati, catture, dump, configurazioni domestiche o log di impianti reali. Usare dati sintetici e indirizzi RFC 5737.
- Mantenere la politica fail-closed, la sola lettura predefinita della libreria legacy e la verifica degli esiti. Non registrare segreti nei log.
- Segnalazioni di vulnerabilità non pubbliche devono essere comunicate privatamente al produttore o ai manutentori.

## Regole del protocollo (non negoziabili, ognuna ha un test)

1. **Una richiesta per volta sul filo.** La centrale non regge il pipelining:
   risponde con frame troncati e la connessione si disallinea. Il lock in
   `_send` copre scrittura E risposta. `max_in_flight` deve restare 1.
2. **Il keepalive `%maI` è di 4 byte in tutto.** Si legge prima il tipo, poi si
   decide quanti byte restano.
3. **I push `@alA` finiscono al marcatore `FFFF`**, non alla lunghezza dichiarata.
   Il parser deve gestire gli eventi senza disallineare il flusso.
4. **"Vuoto" non vuol dire "non supportato", e un errore non è una conclusione.**
   `GetWlsStatus`/`GetWlsList` esistono ma rimandano campi vuoti. Radio o cablato
   si legge da `GetSensor` (slot con codice = radio, zone oltre gli slot = filo).
5. **I comandi di scrittura non si ritentano mai.** Lo decide la classificazione
   della politica di accesso (`access.py`), non il flag `idempotent` di chi chiama.
   Se non arriva risposta si solleva `WriteOutcomeUnknown`: si dice, non si nasconde.
6. La centrale **tace** per qualche secondo durante gli eventi radio e **sparisce**
   dalla rete nei blackout: tutto va tradotto in `ConnectionLost`/`MeianTimeout`,
   mai un `OSError` grezzo verso chi usa la libreria.
7. Nomi zona in `GBA` (esadecimale): cascata utf-8 → gbk → latin-1. Il campo
   `Name` del log è `STR` ma a volte contiene esadecimale: `maybe_hex`, prudente.
8. **Sola lettura per default, anche sotto l'interfaccia.** `MeianClient` senza
   `policy=` non scrive nulla: ogni scrittura va elencata in `AccessPolicy.control`.
   Non aggiungere scorciatoie (flag "tutto permesso", path liberi, servizi HA
   generici): lista bianca, sempre.

## Come si lavora

```
py -m venv .venv ; .venv\Scripts\Activate.ps1 ; pip install -e ".[dev]"
pytest
```

- Ogni comportamento nuovo della centrale si insegna **prima all'emulatore**
  (`tests/emulator.py`), poi si scrive il test che lo blocca, poi il codice.
  L'emulatore è volutamente "cattivo": lunghezze push sbagliate, keepalive
  infilati, richieste ingoiate. Non renderlo più educato per far passare un test.
- Python 3.11–3.13 (la CI li prova tutti). Attenzione alle differenze di asyncio:
  da 3.12.1 `Server.wait_closed()` aspetta anche le connessioni aperte.
- La CLI resta **di sola lettura** per scelta. Le scritture stanno nella libreria
  e in `examples/comandi.py`, dietro una conferma battuta a mano.
- Commenti e documentazione in italiano, come il resto del codice.


## Sottoprogetto iAlarm-MK

Vedi `integrations/ialarm-mk/README.md` per test, installazione, licenze e limiti. I test non richiedono un allarme reale.
