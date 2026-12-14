"""Sensor tests."""

from __future__ import annotations

from homeassistant.helpers import entity_registry as er

from .helpers import CITY, emit_failed_login, fx, setup_integration

IL_IP = "147.234.101.244"
LAST = "sensor.login_geo_last_failed_login"
COUNT = "sensor.login_geo_failed_logins"
ALLOWED = "sensor.login_geo_allowed_countries"
LOOKUPS = "sensor.login_geo_maxmind_lookups_today"


async def test_sensors_created(hass) -> None:
    await setup_integration(hass)
    for entity_id in (LAST, COUNT, ALLOWED):
        assert hass.states.get(entity_id) is not None, entity_id
    reg = er.async_get(hass)
    lookups = reg.async_get(LOOKUPS)
    assert lookups is not None
    assert lookups.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_last_failed_login_updates(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + IL_IP, json=fx("city_ok.json"))
    await setup_integration(hass)
    emit_failed_login(IL_IP)
    await hass.async_block_till_done()
    state = hass.states.get(LAST)
    assert state.state == IL_IP
    assert state.attributes["country_iso"] == "IL"
    assert state.attributes["allowed"] is True
    assert "time" in state.attributes
    count = hass.states.get(COUNT)
    assert count.state == "1"
    assert count.attributes["by_country"] == {"IL": 1}
    assert count.attributes["state_class"] == "total_increasing"


async def test_failed_logins_survives_reload(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + IL_IP, json=fx("city_ok.json"))
    entry = await setup_integration(hass)
    emit_failed_login(IL_IP)
    await hass.async_block_till_done()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(COUNT).state == "1"
    assert hass.states.get(LAST).state == IL_IP


async def test_allowed_countries_attributes(hass) -> None:
    hass.states.async_set("person.x", "not_home", {"latitude": 37.98, "longitude": 23.72})
    await setup_integration(hass)
    state = hass.states.get(ALLOWED)
    assert state.state == "2"
    countries = state.attributes["countries"]
    assert [c["iso"] for c in countries] == ["IL", "GR"]
    assert countries[1]["source"] == "person" and countries[1]["who"] == "person.x"
