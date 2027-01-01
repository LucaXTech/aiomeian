"""Configurazione guidata e opzioni.

Configurazione: indirizzo, e basta (utente e password solo su alcuni firmware).
La verifica parla davvero con la centrale, ma con un client di SOLA LETTURA che
puo' chiedere soltanto `GetNet`: il config flow non puo' mandare altro.

Opzioni: sola lettura (default) oppure una lista bianca di operazioni. Se il
disinserimento e' tra queste il PIN e' obbligatorio. Il PIN non viene mai
mostrato: il campo vuoto significa "tieni quello che c'e'".
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .aiomeian import DEFAULT_PORT, AccessPolicy, MeianClient, MeianError, Panel
from .const import (
    CONF_CONTROL_OPERATIONS,
    CONF_DISARM_PIN,
    CONTROL_DISARM,
    CONTROL_OPERATIONS,
    DEVICE_NAME,
    DOMAIN,
    PIN_MIN_LENGTH,
)

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): cv.string,
        vol.Optional(CONF_PORT, default=DEFAULT_PORT): cv.port,
        vol.Optional(CONF_USERNAME): cv.string,
        vol.Optional(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)),
    }
)


class MeianConfigFlow(ConfigFlow, domain=DOMAIN):
    """Chiede l'indirizzo e verifica parlando davvero con la centrale."""

    VERSION = 1
    #: 1.2: controllo esplicito (opzione `control_operations`), sola lettura default
    MINOR_VERSION = 2

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MeianOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errori: dict[str, str] = {}
        if user_input is not None:
            try:
                mac = await self._verifica(user_input)
            except MeianError:
                errori["base"] = "cannot_connect"
            else:
                # Il MAC e' l'unica identita' stabile: l'IP cambia col DHCP e il
                # nome e' "TCPIP_PANEL" su meta' delle centrali del pianeta.
                await self.async_set_unique_id(mac)
                self._abort_if_unique_id_configured(updates=user_input)
                return self.async_create_entry(
                    title=DEVICE_NAME,
                    data=user_input,
                    # installazione nuova: sola lettura, scelta esplicita per uscirne
                    options={CONF_CONTROL_OPERATIONS: []},
                )

        return self.async_show_form(
            step_id="user", data_schema=SCHEMA, errors=errori
        )

    async def _verifica(self, user_input: dict[str, Any]) -> str:
        client = MeianClient(
            user_input[CONF_HOST],
            user_input.get(CONF_PORT, DEFAULT_PORT),
            uid=user_input.get(CONF_USERNAME),
            password=user_input.get(CONF_PASSWORD),
            timeout=8,
            keepalive=0,
            policy=AccessPolicy.read_only(reads={"GetNet"}),
        )
        async with client:
            info = await Panel(client).info()
        mac = info.get("Mac")
        if not mac:
            raise MeianError("la centrale non ha restituito un MAC")
        return mac


class MeianOptionsFlow(OptionsFlow):
    """Sola lettura o lista bianca di operazioni; PIN per disinserire."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errori: dict[str, str] = {}
        attuali = list(self.config_entry.options.get(CONF_CONTROL_OPERATIONS) or [])
        pin_attuale = (self.config_entry.options.get(CONF_DISARM_PIN) or "").strip()

        if user_input is not None:
            scelte = [op for op in user_input.get(CONF_CONTROL_OPERATIONS) or []
                      if op in CONTROL_OPERATIONS]
            nuovo = (user_input.get(CONF_DISARM_PIN) or "").strip()
            pin = nuovo or pin_attuale
            if nuovo and (not nuovo.isdigit() or len(nuovo) < PIN_MIN_LENGTH):
                # code_format numerico: il tastierino di Home Assistant da' cifre
                errori[CONF_DISARM_PIN] = "pin_invalid"
            elif CONTROL_DISARM in scelte and not pin:
                errori[CONF_DISARM_PIN] = "pin_required"
            else:
                options: dict[str, Any] = {CONF_CONTROL_OPERATIONS: sorted(scelte)}
                if CONTROL_DISARM in scelte:
                    # il PIN si conserva solo se serve: in sola lettura non resta
                    # in giro nella configurazione (e nei backup)
                    options[CONF_DISARM_PIN] = pin
                return self.async_create_entry(data=options)

        schema = vol.Schema(
            {
                vol.Optional(CONF_CONTROL_OPERATIONS, default=attuali): SelectSelector(
                    SelectSelectorConfig(
                        options=list(CONTROL_OPERATIONS),
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                        translation_key=CONF_CONTROL_OPERATIONS,
                    )
                ),
                # mai precompilato: il PIN non torna indietro verso il browser
                vol.Optional(CONF_DISARM_PIN): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errori,
        )
