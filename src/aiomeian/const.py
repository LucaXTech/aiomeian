"""Costanti del dominio: stati, flag di zona, codici evento Contact ID."""

from __future__ import annotations

from enum import IntEnum, IntFlag

DEFAULT_PORT = 18034


class PanelStatus(IntEnum):
    """Valore di DevStatus in GetAlarmStatus."""

    ARMED_AWAY = 0
    DISARMED = 1
    ARMED_STAY = 2
    CANCEL = 3
    TRIGGERED = 4


#: Comandi accettati da SetAlarmStatus, nella forma che la centrale si aspetta.
ARM_COMMANDS = {
    PanelStatus.ARMED_AWAY: "TYP,ARM|0",
    PanelStatus.DISARMED: "TYP,DISARM|1",
    PanelStatus.ARMED_STAY: "TYP,STAY|2",
    PanelStatus.CANCEL: "TYP,CLEAR|3",
}


class ZoneFlag(IntFlag):
    """Bitmask restituita da GetByWay per ogni zona."""

    IN_USE = 1 << 0
    ALARM = 1 << 1
    BYPASS = 1 << 2
    FAULT = 1 << 3        # aperta, o guasto sulla linea
    LOW_BATTERY = 1 << 4
    LOSS = 1 << 5         # sensore radio non risponde piu'


#: Indici della lista restituita da GetZoneType (l'ordine e' quello del firmware).
ZONE_TYPES = {
    0: "non usata",
    1: "ritardata",
    2: "perimetrale",
    3: "interna",
    4: "seguimi",
    5: "24 ore",
    6: "incendio",
    7: "chiave",
}

#: Codici Contact ID nel log e negli eventi push.
#: Prefisso 1 = evento nuovo, 3 = ripristino o chiusura.
CID_EVENTS = {
    "1100": "emergenza medica",
    "1110": "incendio",
    "1120": "panico",
    "1121": "coercizione",
    "1130": "allarme intrusione",
    "1131": "allarme perimetrale",
    "1132": "allarme interno",
    "1133": "allarme 24 ore",
    "1134": "allarme ingresso/uscita",
    "1137": "manomissione (tamper)",
    "1301": "assenza rete elettrica",
    "1302": "batteria centrale scarica",
    "1350": "guasto comunicazione",
    "1381": "sensore radio non risponde",
    "1384": "batteria sensore scarica",
    "1401": "disinserito da utente",
    "1441": "disinserito parziale",
    "1455": "inserimento fallito",
    "1570": "zona esclusa (bypass)",
    "1602": "test periodico",
    "3401": "inserito totale da utente",
    "3441": "inserito parziale (stay)",
    "3570": "esclusione zona rimossa",
    # Ripristini: stesso codice dell'evento col prefisso 3. `3301` e' quello che
    # la centrale scrive quando torna la corrente — ed e' il modo di verificare a
    # posteriori che un buco nel monitoraggio fosse un blackout e non un guasto.
    "3110": "incendio rientrato",
    "3130": "allarme intrusione rientrato",
    "3131": "allarme perimetrale rientrato",
    "3132": "allarme interno rientrato",
    "3133": "allarme 24 ore rientrato",
    "3134": "allarme ingresso/uscita rientrato",
    "3137": "manomissione rientrata",
    "3301": "rete elettrica tornata",
    "3302": "batteria centrale ricaricata",
    "3350": "comunicazione ripristinata",
    "3381": "sensore radio torna a rispondere",
    "3384": "batteria sensore sostituita",
}

#: Chiave STABILE per ogni codice Contact ID: e' quella che vede chi automatizza
#: (Home Assistant `event_type`), quindi non dipende dalla lingua e non cambia se
#: cambia la descrizione. Una per codice, ricavata dalla tabella qui sopra: niente
#: semantica che la centrale non manda (per esempio non esiste un "zona aperta":
#: a impianto disinserito l'apertura non arriva come evento).
CID_EVENT_KEYS = {
    "1100": "medical_alarm",
    "1110": "fire_alarm",
    "1120": "panic_alarm",
    "1121": "duress_alarm",
    "1130": "burglary_alarm",
    "1131": "perimeter_alarm",
    "1132": "interior_alarm",
    "1133": "alarm_24h",
    "1134": "entry_exit_alarm",
    "1137": "tamper",
    "1301": "ac_power_lost",
    "1302": "panel_battery_low",
    "1350": "communication_trouble",
    "1381": "sensor_supervision_lost",
    "1384": "sensor_battery_low",
    "1401": "disarm",
    "1441": "disarm_partial",
    "1455": "arm_failed",
    "1570": "zone_bypassed",
    "1602": "periodic_test",
    "3401": "arm_away",
    "3441": "arm_home",
    "3570": "zone_bypass_removed",
    "3110": "fire_alarm_restored",
    "3130": "burglary_alarm_restored",
    "3131": "perimeter_alarm_restored",
    "3132": "interior_alarm_restored",
    "3133": "alarm_24h_restored",
    "3134": "entry_exit_alarm_restored",
    "3137": "tamper_restored",
    "3301": "ac_power_restored",
    "3302": "panel_battery_restored",
    "3350": "communication_restored",
    "3381": "sensor_supervision_restored",
    "3384": "sensor_battery_restored",
}
#: chiave per un codice che la tabella non conosce (il codice resta negli attributi)
UNKNOWN_EVENT_KEY = "unknown"

#: Eventi che rappresentano un allarme in corso, non una normale operazione.
ALARM_EVENTS = frozenset(
    code for code in CID_EVENTS if code.startswith("11") and code != "1137"
) | {"1137"}
