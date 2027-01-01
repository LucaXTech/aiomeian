# Changelog

Tutte le modifiche degne di nota a `aiomeian` sono annotate qui.

Il formato segue [Keep a Changelog](https://keepachangelog.com/it/1.1.0/) e il
progetto adotta il [versionamento semantico](https://semver.org/lang/it/).

## [Non rilasciato]

Ancora niente da elencare qui.

## [0.2.0] — 2027-01-01

### Aggiunto

- `AccessPolicy` (`aiomeian.access`): sola lettura per default, lista bianca di
  operazioni, controllo prima della connessione e prima dei byte; campi fuori
  catalogo e valori con markup negati.
- Esiti distinti per le scritture: `CommandRejected`, `WriteOutcomeUnknown`.
- `MeianClient.on_disconnect()`, `connected_since`, contatore `denied`.
- Integrazione: `sensor.meian_last_successful_read` (freschezza), opzione
  `control_operations`, PIN obbligatorio per disinserire, segnalazioni nelle
  Riparazioni, icona locale, diagnostica redatta per costruzione.
- `scripts/sync_vendored.py`, `scripts/privacy_scan.py`, test HA a versione fissata
  (2026.9.4 e 2026.2.3).

### Cambiato

- **Le scritture non si ritentano mai**, qualunque cosa dica `idempotent`.
- L'integrazione parte in sola lettura; le voci 0.1 migrano in sola lettura (PIN
  rimosso, segnalazione nelle Riparazioni).
- ID entita' del contratto fissi (`alarm_control_panel.meian`), nome dispositivo
  `Meian`; traduzioni inglese (canonica) e italiano.
- La CLI non costruisce piu' comandi fuori catalogo e non sottoscrive i push.
- **Entita' evento: `event_type` e' una chiave stabile** per codice Contact ID
  (`CID_EVENT_KEYS`, es. `perimeter_alarm`, `arm_away`, `disarm`, `unknown`) invece
  della descrizione italiana; i nomi leggibili sono nelle traduzioni. Le automazioni
  che confrontavano le descrizioni (es. "allarme perimetrale") vanno aggiornate.
  Aggiunto `Event.key` nella libreria.
- Messaggi d'errore e log senza indirizzi ne' contenuto dei frame.

### Corretto

- Timer del debouncer rimasto attivo dopo lo scarico; client non chiuso all'arresto
  di HA; lettore che moriva su un header con lunghezza negativa.

## [0.1.0] — non ancora pubblicata su PyPI

Prima versione della libreria. Verificata sul campo su una centrale reale per
lettura zone/nomi, distinzione radio/filo, log, eventi push in tempo reale,
inserimento parziale e disinserimento, e resilienza a silenzi e blackout di rete.

### Aggiunto

- Client asincrono `MeianClient` sul protocollo proprietario Meian (porta 18034):
  una sola richiesta per volta sul filo (niente pipelining), lock su scrittura e
  risposta, `max_in_flight = 1`.
- `Panel`: interfaccia di alto livello per stato, zone (con nome e distinzione
  radio/filo tramite `GetSensor`), log eventi, e ascolto degli eventi push.
- Gestione dei push `@alA` fino al marcatore `FFFF`, senza login né sottoscrizione;
  la sottoscrizione esplicita è opzionale e tollerante al rifiuto.
- Riconoscimento del keepalive `%maI` (4 byte) e degli altri tipi di frame.
- Errori di rete tradotti in `ConnectionLost` / `MeianTimeout`: mai un `OSError`
  grezzo verso chi usa la libreria.
- Comandi di scrittura (inserimento totale/parziale, disinserimento, esclusione
  zone) con `idempotent=False`: non vengono mai ritentati in automatico.
- Decodifica dei nomi zona in `GBA` con cascata utf-8 → gbk → latin-1 e `maybe_hex`
  prudente per i campi di log.
- Scoperta della centrale sulla LAN (`discover`).
- CLI di sola lettura `python -m aiomeian` (`discover`, `info`, `zones`, `log`,
  `watch`, `monitor`, `dump`, `capabilities`).
- Integrazione Home Assistant in `custom_components/meian` (config flow,
  coordinator, `alarm_control_panel`, `binary_sensor`, entità evento), con copia
  vendored della libreria per l'installazione a dipendenze zero.
- Emulatore della centrale (`tests/emulator.py`) e suite di test del protocollo.
- Marcatore `py.typed`: il package è tipizzato (PEP 561).

### Note

- `aiomeian` non è ancora su PyPI: il manifest dell'integrazione dichiara
  `aiomeian==0.1.0`, ma per ora l'integrazione usa la copia vendored.

[Non rilasciato]: https://github.com/LucaXTech/aiomeian/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/LucaXTech/aiomeian/releases/tag/v0.2.0
[0.1.0]: https://github.com/LucaXTech/aiomeian/releases/tag/v0.1.0

