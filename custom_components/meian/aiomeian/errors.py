"""Eccezioni della libreria, tutte figlie di `MeianError`.

Stanno in un modulo a parte perche' le usano sia il client sia la politica di
accesso (`access.py`), e il client dipende dalla politica: tenerle nel client
creerebbe un import circolare. `aiomeian.client` le ri-esporta, quindi i vecchi
`from aiomeian.client import MeianError` continuano a funzionare.

Per i comandi di scrittura conta distinguere tre esiti, non due:

- **confermato**: la centrale ha risposto `Err` = 0 (nessuna eccezione);
- **rifiutato**: la centrale ha risposto con un errore (`CommandRejected`):
  il comando e' arrivato e NON ha avuto effetto;
- **ignoto**: i byte sono partiti ma la risposta no (`WriteOutcomeUnknown`):
  il comando PUO' aver avuto effetto. Non si ritenta mai: si rilegge lo stato.

Un comando che non e' nemmeno partito (connessione impossibile prima della
scrittura) solleva `ConnectionLost` senza ambiguita'.
"""

from __future__ import annotations


class MeianError(Exception):
    """Errore della centrale o del dialogo con la centrale."""


class ConnectionLost(MeianError):
    """La connessione e' caduta (o non si e' aperta)."""


class MeianTimeout(MeianError):
    """La centrale non ha risposto in tempo.

    Succede davvero, senza che la connessione cada: la centrale resta zitta per
    qualche secondo — tipicamente mentre sta gestendo un evento radio o parlando
    col server di vigilanza — e poi riprende. Va trattato come un intoppo da cui
    ci si riprende, non come un errore fatale.
    """


class CommandRejected(MeianError):
    """La centrale ha risposto con `Err` diverso da zero: esito certo, negativo."""


class OperationDenied(MeianError):
    """La politica di accesso del client vieta l'operazione.

    Viene sollevata PRIMA di aprire la connessione e prima di scrivere un solo
    byte: un'operazione negata non arriva mai sul filo.
    """


class WriteOutcomeUnknown(MeianError):
    """Un comando di scrittura e' partito ma la conferma non e' arrivata.

    La centrale puo' averlo eseguito oppure no. Non viene ritentato (mai, per
    nessuna scrittura): chi chiama deve rileggere lo stato prima di affermare
    qualunque cosa sull'impianto.
    """

    def __init__(self, message: str, *, operation: str) -> None:
        super().__init__(message)
        #: operazione della politica di accesso (es. "disarm"), mai i campi grezzi
        self.operation = operation
