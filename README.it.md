# aiomeian

![Logo aiomeian](custom_components/meian/brand/icon.png)

**Il tuo antifurto, nel tuo Home Assistant.**

Integrazioni open source, indipendenti e non ufficiali, per le centrali Meian / iAlarm e GUARD iALARM-MK (MK7).

[English](README.md) · [Segnala un problema](https://github.com/LucaXTech/aiomeian/issues)

## Quale integrazione scegliere?

| | Meian / iAlarm precedente | GUARD iALARM-MK / MK7 |
|---|---|---|
| Versione | 0.2.0 | 1.0.4 |
| Connessione | TCP locale con eventi push | Servizio remoto autenticato |
| Internet | Non necessario | Necessario |
| Monitoraggio | Zone, eventi, stato e freschezza | Zone filari e radio, stato e freschezza |
| Controllo | Opzionale, sola lettura predefinita | Totale, in casa e disinserimento |
| Guida | [Installazione Meian](docs/HACS.md) | [Installazione MK7](integrations/ialarm-mk/README.md) |

**La MK7 non usa l'API locale delle vecchie centrali.** Le due integrazioni sono distinte.

## Novità MK7 1.0.4

- Organizzazione delle zone in dispositivi indipendenti, assegnabili alle aree di Home Assistant.
- Conservazione delle chiavi delle entità esistenti.
- Lettura paginata delle zone, comprese quelle filari con numerazione elevata.
- Timestamp dell'ultima lettura completa e dei cambiamenti osservati.

## Installazione

1. Fai un backup di Home Assistant.
2. Copia la cartella del componente appropriato in `custom_components`: [meian](custom_components/meian/) oppure [ialarm-mk](integrations/ialarm-mk/custom_components/ialarm-mk/).
3. Controlla la configurazione e riavvia.
4. Aggiungi l'integrazione da **Impostazioni → Dispositivi e servizi** e inserisci i dati della tua centrale.
5. Verifica gli stati e la freschezza delle letture prima di attivare le automazioni.

Per gli aggiornamenti conserva la configurazione già esistente. Consulta la guida specifica prima di ripristinare una versione precedente. L'installazione MK7 via HACS non è ancora validata.

## Sviluppo, sicurezza e licenze

Il progetto include una libreria Python asincrona per i modelli legacy, un emulatore, test offline, scanner privacy e workflow CI. Vedi la [documentazione principale](README.md) per i comandi e i limiti.

Non esporre la centrale locale a Internet; usa soltanto impianti autorizzati. Non pubblicare password, seriali, dati di installazione o dump contenenti informazioni personali. La disponibilità del servizio remoto MK7 non è garantita.

- Biblioteca e integrazione legacy: [Apache 2.0](LICENSE).
- MK7: [GPL 3.0-or-later](integrations/ialarm-mk/LICENSE), con [attribuzioni e licenze originali](integrations/ialarm-mk/NOTICE.md).
- [Come contribuire](CONTRIBUTING.md) · [Sicurezza](SECURITY.md)

Progetto indipendente, mantenuto da [LucaXTech](https://github.com/LucaXTech).
