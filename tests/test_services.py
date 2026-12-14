"""Service tests."""

from __future__ import annotations

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.login_geo.const import DOMAIN

from .helpers import CITY, fx, setup_integration

IL_IP = "147.234.101.244"


async def test_lookup_ip_returns_response(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + IL_IP, json=fx("city_ok.json"))
    await setup_integration(hass)
    resp = await hass.services.async_call(
        DOMAIN, "lookup_ip", {"ip": IL_IP}, blocking=True, return_response=True
    )
    assert resp["country_iso"] == "IL"
    assert resp["asn"] == 8551


async def test_lookup_ip_invalid_ip(hass) -> None:
    await setup_integration(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "lookup_ip", {"ip": "nope"}, blocking=True, return_response=True
        )


async def test_lookup_ip_respects_reserve(hass, aioclient_mock) -> None:
    entry = await setup_integration(hass)
    entry.runtime_data.client.lookups_today = 900
    resp = await hass.services.async_call(
        DOMAIN, "lookup_ip", {"ip": IL_IP}, blocking=True, return_response=True
    )
    assert resp["error"] == "quota_reserved"
    assert aioclient_mock.call_count == 0


async def test_refresh_allowed_countries(hass) -> None:
    await setup_integration(hass)
    hass.states.async_set("person.x", "not_home", {"latitude": 37.98, "longitude": 23.72})
    await hass.async_block_till_done()
    hass.config.country = "DE"
    await hass.services.async_call(DOMAIN, "refresh_allowed_countries", {}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.login_geo_allowed_countries").attributes["countries"][0]["iso"] == "DE"
