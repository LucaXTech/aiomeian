"""Diagnostica: utile per capire cosa succede, inutile per capire dove si abita.

Redazione per costruzione: l'output si COMPONE campo per campo da una lista di
cose innocue. Niente viene copiato in blocco dalla configurazione o dai frame,
quindi un campo nuovo non puo' finirci dentro per sbaglio. Mai presenti:
indirizzo, porta, MAC, utente, password, PIN, nomi delle zone, codici radio,
nome dichiarato dalla centrale, contenuto dei frame.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .aiomeian import ZoneFlag
from .const import CONF_CONTROL_OPERATIONS, CONF_DISARM_PIN
from .coordinator import MeianConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MeianConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    dati = coordinator.data
    policy = coordinator.client.policy
    return {
        "voce": {
            "versione": f"{entry.version}.{entry.minor_version}",
            "operazioni_ammesse": sorted(entry.options.get(CONF_CONTROL_OPERATIONS) or []),
            "pin_disinserimento_impostato": bool(entry.options.get(CONF_DISARM_PIN)),
            "login_configurato": bool(entry.data.get("username")),
        },
        "politica_client": {
            "sola_lettura": policy.is_read_only,
            "scritture": sorted(op.value for op in policy.writes),
            "letture": sorted(policy.reads) if policy.reads is not None else "catalogo",
            "letture_sensibili": policy.sensitive_reads,
            "richieste_negate": coordinator.client.denied,
        },
        "comunicazione": {
            "connesso": coordinator.client.connected,
            "ultimo_aggiornamento_riuscito": coordinator.last_update_success,
            "ultima_lettura": dati.read_at.isoformat() if dati else None,
            "eta_lettura_s": round(dati.age(dt_util.utcnow()), 1) if dati else None,
            "stato_autorevole": coordinator.state_is_authoritative(),
            "esito_ignoto_dal": coordinator.uncertain_since.isoformat()
            if coordinator.uncertain_since else None,
            "riconnessioni_pianificate": coordinator.reconnects_scheduled,
            "max_richieste_in_volo": coordinator.client.max_in_flight,
        },
        "centrale": {
            "stato": dati.status.name if dati else None,
            "allarme_in_corso": dati.triggered if dati else None,
            "zone_totali": len(dati.zones) if dati else 0,
            "ultimo_evento_codice": dati.last_event.code
            if dati and dati.last_event else None,
        },
        "zone": [
            {
                "numero": z.number,
                "tipo": z.type_name,
                "radio": z.wireless,
                "aperta": z.open,
                "esclusa": bool(z.flags & ZoneFlag.BYPASS),
                "in_allarme": bool(z.flags & ZoneFlag.ALARM),
                "batteria_scarica": z.low_battery,
                "non_risponde": z.lost,
            }
            for z in (dati.zones if dati else ())
        ],
    }
