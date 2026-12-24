"""Config, reauth and options flows for Login Geo."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.generated.countries import COUNTRIES
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_ACCOUNT_ID,
    CONF_LICENSE_KEY,
    DETAIL_CITY,
    DETAIL_COUNTRY,
    DOMAIN,
    OPT_BAN_AFTER,
    OPT_DETAIL,
    OPT_EXTRA_COUNTRIES,
    OPT_PERSONS,
    OPT_REACTION,
    OPT_REPLACE_NOTIFICATION,
    OPT_STREET_MAP,
    OPT_TRIP_DAYS,
    OPT_USE_LOGIN_IPS,
    REACTION_BAN,
    REACTION_NOTIFY,
    TITLE,
    get_option,
)
from .maxmind import CannotConnect, InvalidAuth, MaxMindClient

KEY_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)


async def _validate(hass: HomeAssistant, account_id: str, license_key: str) -> str | None:
    """Return an error key, or None when the credentials work."""
    client = MaxMindClient(async_get_clientsession(hass), account_id, license_key)
    try:
        await client.validate()
    except InvalidAuth:
        return "invalid_auth"
    except CannotConnect:
        return "cannot_connect"
    return None


class LoginGeoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Login Geo."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the MaxMind account ID and license key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = {
                CONF_ACCOUNT_ID: str(user_input[CONF_ACCOUNT_ID]).strip(),
                CONF_LICENSE_KEY: user_input[CONF_LICENSE_KEY].strip(),
            }
            error = await _validate(
                self.hass, user_input[CONF_ACCOUNT_ID], user_input[CONF_LICENSE_KEY]
            )
            if error is None:
                return self.async_create_entry(title=TITLE, data=user_input)
            errors["base"] = error
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ACCOUNT_ID): str,
                    vol.Required(CONF_LICENSE_KEY): KEY_SELECTOR,
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauth after MaxMind rejected the key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new license key."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_LICENSE_KEY].strip()
            error = await _validate(self.hass, entry.data[CONF_ACCOUNT_ID], key)
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_LICENSE_KEY: key}
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_LICENSE_KEY): KEY_SELECTOR}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> LoginGeoOptionsFlow:
        """Return the options flow."""
        return LoginGeoOptionsFlow()


class LoginGeoOptionsFlow(OptionsFlowWithReload):
    """Per-installer options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options form."""
        if user_input is not None:
            user_input[OPT_TRIP_DAYS] = int(user_input[OPT_TRIP_DAYS])
            user_input[OPT_BAN_AFTER] = int(user_input[OPT_BAN_AFTER])
            return self.async_create_entry(data=user_input)

        entry = self.config_entry
        schema = vol.Schema(
            {
                vol.Required(
                    OPT_REPLACE_NOTIFICATION,
                    default=get_option(entry, OPT_REPLACE_NOTIFICATION),
                ): selector.BooleanSelector(),
                vol.Required(
                    OPT_STREET_MAP, default=get_option(entry, OPT_STREET_MAP)
                ): selector.BooleanSelector(),
                vol.Required(
                    OPT_DETAIL, default=get_option(entry, OPT_DETAIL)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[DETAIL_CITY, DETAIL_COUNTRY],
                        translation_key=OPT_DETAIL,
                    )
                ),
                vol.Optional(
                    OPT_PERSONS, default=get_option(entry, OPT_PERSONS)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="person", multiple=True)
                ),
                vol.Required(
                    OPT_TRIP_DAYS, default=get_option(entry, OPT_TRIP_DAYS)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0,
                        max=365,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                        unit_of_measurement="days",
                    )
                ),
                vol.Required(
                    OPT_USE_LOGIN_IPS, default=get_option(entry, OPT_USE_LOGIN_IPS)
                ): selector.BooleanSelector(),
                vol.Optional(
                    OPT_EXTRA_COUNTRIES, default=get_option(entry, OPT_EXTRA_COUNTRIES)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=sorted(COUNTRIES),
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    OPT_REACTION, default=get_option(entry, OPT_REACTION)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[REACTION_NOTIFY, REACTION_BAN],
                        translation_key=OPT_REACTION,
                    )
                ),
                vol.Required(
                    OPT_BAN_AFTER, default=get_option(entry, OPT_BAN_AFTER)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=20, step=1, mode=selector.NumberSelectorMode.BOX
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
