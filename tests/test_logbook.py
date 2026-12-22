"""Activity / logbook description tests."""

from __future__ import annotations

from types import SimpleNamespace

from homeassistant.components.logbook import LOGBOOK_ENTRY_ENTITY_ID, LOGBOOK_ENTRY_MESSAGE
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.login_geo.const import EVENT_FAILED_LOGIN
from custom_components.login_geo.logbook import async_describe_events, describe

from .helpers import CITY, emit_failed_login, fx, setup_integration

IL_IP = "147.234.101.244"


def test_describe_city_event() -> None:
    text = describe(
        {"ip": "1.2.3.4", "city": "Rishon LeTsiyyon", "country": "Israel", "country_iso": "IL",
         "as_org": "Partner", "asn": 12400, "allowed": True}
    )
    assert text == "Failed login from 1.2.3.4, Rishon LeTsiyyon, Israel (IL) · Partner (AS12400) · allowed country"


def test_describe_local_and_unknown() -> None:
    assert "local network" in describe({"ip": "10.0.0.1", "local": True})
    assert "unknown location" in describe({"ip": "8.8.8.8"})
    assert describe({"ip": "5.5.5.5", "country_iso": "RU", "allowed": False, "banned": True}).endswith(
        "not on the allow-list · banned"
    )


async def test_event_is_described_in_logbook(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + IL_IP, json=fx("city_ok.json"))
    entry = await setup_integration(hass)
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    emit_failed_login(IL_IP)
    await hass.async_block_till_done()

    registered = {}
    async_describe_events(hass, lambda domain, name, fn: registered.update({(domain, name): fn}))
    describe_fn = registered[("login_geo", EVENT_FAILED_LOGIN)]
    described = describe_fn(SimpleNamespace(data=events[0].data))

    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", "login_geo", f"{entry.entry_id}_last_failed_login"
    )
    assert entity_id and described[LOGBOOK_ENTRY_ENTITY_ID] == entity_id
    assert IL_IP in described[LOGBOOK_ENTRY_MESSAGE]
    assert "Israel" in described[LOGBOOK_ENTRY_MESSAGE]
