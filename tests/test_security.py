"""Regression tests for the security audit."""

from __future__ import annotations

import copy
import logging
import re
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.components import persistent_notification
from homeassistant.components.http import ban
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockUser,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.login_geo.const import (
    BAN_LOGGER,
    DOMAIN,
    EVENT_FAILED_LOGIN,
    OPT_PERSONS,
    OPT_REACTION,
    OPT_STREET_MAP,
)
from custom_components.login_geo.diagnostics import async_get_config_entry_diagnostics
from custom_components.login_geo.maxmind import MaxMindClient, _parse
from custom_components.login_geo.notification import format_notification
from custom_components.login_geo.processor import LoginReport
from custom_components.login_geo.tile_map import MAX_TILE_BYTES, TileMapper

from .helpers import CITY, emit_failed_login, fx, ha_line, in_request, set_ban_manager, setup_integration

ATTACKER = "9.9.9.9"
VICTIM = "5.255.255.5"
SPOOF_PTR = f"x ({VICTIM}). Requested URL: '"


def _ru() -> dict:
    data = copy.deepcopy(fx("city_ok.json"))
    data["country"] = {"iso_code": "RU", "names": {"en": "Russia"}}
    return data


def _bans(manager) -> set[str]:
    return {str(ip) for ip in manager.ip_bans_lookup}


def _note(hass: HomeAssistant) -> dict:
    return persistent_notification._async_get_or_create_notifications(hass)["http-login"]


@pytest.mark.parametrize("ptr", [SPOOF_PTR, "a\nb", "a Requested URL: 'b"])
async def test_crafted_ptr_through_real_http_bans_only_the_attacker(
    hass: HomeAssistant, hass_client_no_auth, aioclient_mock, socket_enabled, ptr
) -> None:
    aioclient_mock.get(re.compile(r"https://geolite\.info/.*"), json=_ru())
    assert await async_setup_component(
        hass, "http", {"http": {"use_x_forwarded_for": True, "trusted_proxies": ["127.0.0.1"]}}
    )
    assert await async_setup_component(hass, "api", {})
    await setup_integration(hass, **{OPT_REACTION: "ban", OPT_STREET_MAP: False, "ban_after": 1})
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    client = await hass_client_no_auth()
    with patch.object(ban, "gethostbyaddr", return_value=(ptr, [], [])):
        resp = await client.get(
            "/api/?authSig=SECRET",
            headers={"X-Forwarded-For": ATTACKER, "Authorization": "Bearer bad", "User-Agent": "evil"},
        )
    await hass.async_block_till_done()
    assert resp.status == 401
    assert [e.data["ip"] for e in events] == [ATTACKER]
    assert events[0].data["user_agent"] == "evil"
    assert events[0].data["url"] == "/api/?…"
    assert _bans(hass.http.app[ban.KEY_BAN_MANAGER]) == {ATTACKER}


async def test_notification_fallback_also_uses_the_request(
    hass: HomeAssistant, hass_client_no_auth, aioclient_mock, socket_enabled
) -> None:
    aioclient_mock.get(re.compile(r"https://geolite\.info/.*"), json=_ru())
    assert await async_setup_component(
        hass, "http", {"http": {"use_x_forwarded_for": True, "trusted_proxies": ["127.0.0.1"]}}
    )
    assert await async_setup_component(hass, "api", {})
    await setup_integration(hass, **{OPT_REACTION: "ban", OPT_STREET_MAP: False, "ban_after": 1})
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    client = await hass_client_no_auth()
    logger = logging.getLogger(BAN_LOGGER)
    logger.setLevel(logging.ERROR)  # the user hid the warning
    try:
        with patch.object(ban, "gethostbyaddr", return_value=(SPOOF_PTR, [], [])):
            await client.get(
                "/api/", headers={"X-Forwarded-For": ATTACKER, "Authorization": "Bearer bad"}
            )
        await hass.async_block_till_done()
    finally:
        logger.setLevel(logging.WARNING)
    assert [e.data["ip"] for e in events] == [ATTACKER]
    assert _bans(hass.http.app[ban.KEY_BAN_MANAGER]) == {ATTACKER}


async def test_no_request_context_never_bans(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + VICTIM, json=_ru())
    await setup_integration(hass, **{OPT_REACTION: "ban", OPT_STREET_MAP: False, "ban_after": 1})
    manager = set_ban_manager(hass)
    logging.getLogger(BAN_LOGGER).warning(ha_line(VICTIM))
    await hass.async_block_till_done()
    assert _bans(manager) == set()


async def test_ban_needs_repeated_failures(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + VICTIM, json=_ru())
    await setup_integration(hass, **{OPT_REACTION: "ban", OPT_STREET_MAP: False})
    manager = set_ban_manager(hass)
    for _ in range(2):
        emit_failed_login(VICTIM)
        await hass.async_block_till_done()
    assert _bans(manager) == set()
    emit_failed_login(VICTIM)
    await hass.async_block_till_done()
    assert _bans(manager) == {VICTIM}
    assert "Banned by Login Geo" in _note(hass)["message"]


async def test_bans_per_hour_are_capped(hass, aioclient_mock) -> None:
    from custom_components.login_geo.const import MAX_BANS_PER_HOUR

    aioclient_mock.get(re.compile(r"https://geolite\.info/.*"), json=_ru())
    await setup_integration(hass, **{OPT_REACTION: "ban", OPT_STREET_MAP: False, "ban_after": 1})
    manager = set_ban_manager(hass)
    for i in range(MAX_BANS_PER_HOUR + 5):
        emit_failed_login(f"2606:4700:1::{i + 1:x}")
    await hass.async_block_till_done()
    assert len(_bans(manager)) == MAX_BANS_PER_HOUR


async def test_ipv6_64_shares_one_lookup(hass, aioclient_mock) -> None:
    aioclient_mock.get(re.compile(r"https://geolite\.info/.*"), json=_ru())
    client = (await setup_integration(hass)).runtime_data.client
    first = await client.lookup("2606:4700:1::1")
    second = await client.lookup("2606:4700:1::2")
    assert client.lookups_today == 1
    assert (first.ip, second.ip) == ("2606:4700:1::1", "2606:4700:1::2")
    assert second.country_iso == "RU"


async def test_login_lookups_have_a_per_minute_budget(hass, aioclient_mock) -> None:
    from custom_components.login_geo.const import LOOKUPS_PER_MINUTE

    aioclient_mock.get(re.compile(r"https://geolite\.info/.*"), json=_ru())
    client = (await setup_integration(hass)).runtime_data.client
    results = [await client.lookup(f"5.255.{i}.1") for i in range(LOOKUPS_PER_MINUTE + 3)]
    assert client.lookups_today == LOOKUPS_PER_MINUTE
    assert results[-1].error == "rate_limited"


async def test_exhausted_quota_raises_repair(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + VICTIM, status=402, json=fx("err_quota.json"))
    await setup_integration(hass)
    emit_failed_login(VICTIM)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, "quota_exhausted")


async def test_diagnostics_hide_who_and_where(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + VICTIM, json=_ru())
    hass.states.async_set("person.alice", "home", {"latitude": 32.0, "longitude": 34.8})
    entry = await setup_integration(hass, **{OPT_PERSONS: ["person.alice"], OPT_STREET_MAP: False})
    emit_failed_login(VICTIM, url="/api/private", ua="AliceBrowser")
    await hass.async_block_till_done()
    text = str(await async_get_config_entry_diagnostics(hass, entry))
    city = _ru()["city"]["names"]["en"]
    for secret in ("alice", "Alice", VICTIM, city, "/api/private", str(_ru()["location"]["latitude"])):
        assert secret not in text, secret


async def test_query_string_is_not_kept(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + VICTIM, json=_ru())
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    await setup_integration(hass, **{OPT_STREET_MAP: False})
    emit_failed_login(VICTIM, url="/api/x?token=SECRET")
    await hass.async_block_till_done()
    assert events[0].data["url"] == "/api/x?…"
    assert "SECRET" not in _note(hass)["message"]
    stored = LoginReport.from_store({"ip": VICTIM, "url": "/api/x?token=SECRET"})
    assert stored.url == "/api/x?…"


async def test_repeat_flood_posts_the_map_once(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + VICTIM, json=_ru())
    await setup_integration(hass, **{OPT_STREET_MAP: False})
    emit_failed_login(VICTIM)
    await hass.async_block_till_done()
    assert "data:image" in _note(hass)["message"]
    emit_failed_login(VICTIM)
    await hass.async_block_till_done()
    assert "data:image" not in _note(hass)["message"]
    assert "Attempts" in _note(hass)["message"]


async def test_map_comes_back_after_the_debounce(hass, aioclient_mock, freezer) -> None:
    aioclient_mock.get(CITY + VICTIM, json=_ru())
    await setup_integration(hass, **{OPT_STREET_MAP: False})
    for _ in range(2):
        emit_failed_login(VICTIM)
        await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=6))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert "data:image" in _note(hass)["message"]


def test_geo_fields_cannot_break_out_of_the_html() -> None:
    data = _ru()
    evil = "ISP\n\n![x](https://evil.example/t.png)"
    data["traits"]["autonomous_system_organization"] = evil
    data["city"] = {"names": {"en": evil}}
    data["traits"]["autonomous_system_number"] = "1<img src=x>"
    data["location"]["latitude"] = "0\"><a href=x>"
    data["location"]["accuracy_radius"] = "<b>"
    geo = _parse(VICTIM, data, "city")
    assert "\n" not in geo.as_org and "\n" not in geo.city
    assert (geo.asn, geo.latitude, geo.accuracy_km) == (None, None, None)
    _, message = format_notification(LoginReport(**geo.to_dict(), allowed=False))
    assert all(part.startswith(("<", "http")) for part in message.split("\n\n"))


async def test_lookup_service_is_admin_only(hass, aioclient_mock) -> None:
    await setup_integration(hass)
    user = MockUser().add_to_hass(hass)
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN, "lookup_ip", {"ip": "10.0.0.1"},
            blocking=True, return_response=True, context=Context(user_id=user.id),
        )
    result = await hass.services.async_call(
        DOMAIN, "lookup_ip", {"ip": "10.0.0.1"}, blocking=True, return_response=True
    )
    assert result["local"] is True


async def test_allowed_countries_sensor_names_nobody(hass) -> None:
    hass.states.async_set("person.alice", "not_home", {"latitude": 37.98, "longitude": 23.72})
    await setup_integration(hass)
    state = hass.states.get("sensor.login_geo_allowed_countries")
    assert "alice" not in str(state.attributes)


async def test_oversized_tile_is_rejected(hass, aioclient_mock) -> None:
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    aioclient_mock.get(
        re.compile(r"https://tile\.openstreetmap\.org/.*"), content=b"x" * (MAX_TILE_BYTES + 1)
    )
    mapper = TileMapper(async_get_clientsession(hass), hass.async_add_executor_job)
    assert await mapper.render(32.0, 34.8, 10) is None
    assert not mapper._tiles
