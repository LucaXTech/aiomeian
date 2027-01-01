"""Costanti dell'integrazione."""

from __future__ import annotations

from .aiomeian import Operation

DOMAIN = "meian"

#: Nome fisso del dispositivo. Non il nome che la centrale dichiara ("TCPIP_PANEL"
#: su meta' delle centrali del pianeta, o un nome scelto dall'utente che dice dove
#: si abita): gli ID entita' derivano da qui e devono essere prevedibili.
DEVICE_NAME = "Meian"

#: Contratto delle entità (vedi docs/HA_CONTRACT.md). Questi due ID entita'
#: sono suggeriti esplicitamente all'entity registry: non dipendono dalla lingua
#: di Home Assistant (l'italiano genera ID "nativi" dai nomi tradotti) ne' dal
#: nome del dispositivo. Una voce di registro gia' esistente vince sempre.
ALARM_ENTITY_ID = "alarm_control_panel.meian"
LAST_READ_ENTITY_ID = "sensor.meian_last_successful_read"

#: Opzioni. `control_operations` e' la LISTA BIANCA delle operazioni che Home
#: Assistant puo' mandare alla centrale: vuota (default) = sola lettura.
CONF_CONTROL_OPERATIONS = "control_operations"
#: PIN richiesto per disinserire. Obbligatorio se il disinserimento e' ammesso.
#: E' un controllo di Home Assistant, NON un'autenticazione della centrale (che
#: non ne ha): serve a non far bastare un telefono sbloccato o un token di troppo.
CONF_DISARM_PIN = "disarm_pin"

CONTROL_ARM_AWAY = "arm_away"
CONTROL_ARM_HOME = "arm_home"
CONTROL_DISARM = "disarm"
#: Le sole operazioni che l'integrazione sa esporre, gia' riviste. Annullamento
#: allarme, esclusione zone e uscite esistono nella libreria ma NON qui.
CONTROL_OPERATIONS: dict[str, Operation] = {
    CONTROL_ARM_AWAY: Operation.ARM_AWAY,
    CONTROL_ARM_HOME: Operation.ARM_STAY,
    CONTROL_DISARM: Operation.DISARM,
}
PIN_MIN_LENGTH = 4

#: Le uniche letture di cui l'integrazione ha bisogno. La politica del client le
#: elenca per nome: niente letture sensibili (credenziali, telefoni, telecomandi).
HA_READS = frozenset({"GetNet", "GetAlarmStatus", "GetZone", "GetByWay", "GetSensor"})

#: La lettura periodica serve solo a riallineare: gli eventi arrivano da soli.
#: Un intervallo aggressivo qui non migliora la reattivita', peggiora solo la
#: vita alla centrale, che non ama essere interrogata mentre lavora.
SCAN_INTERVAL_SECONDS = 60

#: Oltre quest'eta' lo stato letto non viene piu' presentato come stato del
#: pannello (diventa "sconosciuto"). Limite di freschezza documentato.
STALE_AFTER_SECONDS = 180

#: Riconnessione dopo una caduta spontanea: attese crescenti 2, 4, ... 60 s. Il
#: conteggio riparte solo se la connessione caduta era rimasta su almeno
#: STABLE_CONNECTION_SECONDS: una centrale che accetta e chiude subito non
#: produce un giro stretto di riconnessioni.
RECONNECT_MIN_SECONDS = 2.0
RECONNECT_MAX_SECONDS = 60.0
STABLE_CONNECTION_SECONDS = 60.0

ISSUE_OUTCOME_UNKNOWN = "outcome_unknown"
ISSUE_CONTROL_DISABLED = "control_disabled_by_upgrade"

#: Codici Contact ID che significano "allarme in corso" (prefisso 11xx + tamper).
ALARM_EVENT_CODES = frozenset(
    {"1100", "1110", "1120", "1121", "1130", "1131", "1132", "1133", "1134", "1137"}
)

#: Tipi di zona della centrale -> device_class del sensore in Home Assistant.
#: Gli indici vengono da GetZoneType: NO, DE, SI, IN, FO, HO24, FI, KE.
ZONE_DEVICE_CLASS = {
    1: "door",      # ritardata: e' la porta d'ingresso
    2: "window",    # perimetrale
    3: "motion",    # interna
    4: "motion",    # seguimi
    5: "safety",    # 24 ore
    6: "smoke",     # incendio
    7: "lock",      # chiave
}
