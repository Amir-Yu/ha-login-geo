"""Config, reauth and options flow tests."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.login_geo.const import (
    CONF_ACCOUNT_ID,
    CONF_LICENSE_KEY,
    DOMAIN,
    OPT_DETAIL,
    OPT_EXTRA_COUNTRIES,
    OPT_PERSONS,
    OPT_REACTION,
    OPT_REPLACE_NOTIFICATION,
    OPT_STREET_MAP,
    OPT_TRIP_DAYS,
    OPT_USE_LOGIN_IPS,
)
from custom_components.login_geo.maxmind import CannotConnect, InvalidAuth

VALIDATE = "custom_components.login_geo.config_flow.MaxMindClient.validate"
SETUP = "custom_components.login_geo.async_setup_entry"
USER = {CONF_ACCOUNT_ID: "123", CONF_LICENSE_KEY: "secret"}


async def test_user_flow_success(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    with patch(VALIDATE, return_value=None), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Login Geo"
    assert result["data"] == USER


@pytest.mark.parametrize(
    ("exc", "error"), [(InvalidAuth, "invalid_auth"), (CannotConnect, "cannot_connect")]
)
async def test_user_flow_errors(hass: HomeAssistant, exc, error) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(VALIDATE, side_effect=exc):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}


async def test_single_instance(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, data=USER).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def test_reauth_updates_key(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=USER)
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    with patch(VALIDATE, return_value=None), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_LICENSE_KEY: "new"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_LICENSE_KEY] == "new"
    assert entry.data[CONF_ACCOUNT_ID] == "123"


async def test_reauth_invalid(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=USER)
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    with patch(VALIDATE, side_effect=InvalidAuth):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_LICENSE_KEY: "bad"}
        )
    assert result["errors"] == {"base": "invalid_auth"}


async def test_options_flow_saves_all_keys(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=USER)
    entry.add_to_hass(hass)
    hass.states.async_set("person.amir", "home")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    opts = {
        OPT_REPLACE_NOTIFICATION: False,
        OPT_STREET_MAP: False,
        OPT_DETAIL: "country",
        OPT_PERSONS: ["person.amir"],
        OPT_USE_LOGIN_IPS: True,
        OPT_TRIP_DAYS: 14,
        OPT_EXTRA_COUNTRIES: ["DE", "GR"],
        OPT_REACTION: "ban",
        "ban_after": 5,
    }
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.options.async_configure(result["flow_id"], opts)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == opts
