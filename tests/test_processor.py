"""Processor tests: lookup → decide → ban → event → notification."""

from __future__ import annotations

import pytest
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.login_geo.const import (
    DOMAIN,
    EVENT_FAILED_LOGIN,
    OPT_REACTION,
    OPT_REPLACE_NOTIFICATION,
)
from custom_components.login_geo.processor import LoginReport, should_ban

from .helpers import CITY, emit_failed_login, fx, set_ban_manager, setup_integration

RU_IP = "5.255.255.5"
IL_IP = "8.8.4.4"
EVENT_KEYS = {
    "ip", "local", "country", "country_iso", "continent", "region", "city",
    "accuracy_km", "latitude", "longitude", "network", "asn", "as_org",
    "registered_country", "url", "user_agent", "allowed", "allowed_countries",
    "banned", "lookup_error",
}


def _ru_city() -> dict:
    data = fx("city_ok.json")
    data["country"] = {"iso_code": "RU", "names": {"en": "Russia"}}
    data["city"] = {"names": {"en": "Moscow"}}
    data["traits"]["ip_address"] = RU_IP
    return data


def _notification(hass: HomeAssistant) -> dict | None:
    return persistent_notification._async_get_or_create_notifications(hass).get("http-login")


def _report(**kw) -> LoginReport:
    base = {"ip": RU_IP, "country_iso": "RU", "allowed": False}
    base.update(kw)
    return LoginReport(**base)


@pytest.mark.parametrize(
    ("report_kw", "reaction", "protected", "known", "already", "expected"),
    [
        ({}, "ban", set(), True, False, True),
        ({}, "notify", set(), True, False, False),
        ({"allowed": True}, "ban", set(), True, False, False),
        ({"allowed": None}, "ban", set(), True, False, False),
        ({"local": True}, "ban", set(), True, False, False),
        ({}, "ban", {RU_IP}, True, False, False),
        ({}, "ban", set(), False, False, False),
        ({}, "ban", set(), True, True, False),
    ],
)
def test_should_ban_matrix(report_kw, reaction, protected, known, already, expected) -> None:
    assert should_ban(_report(**report_kw), reaction, protected, known, already) is expected


async def test_handle_allowed_country_fires_event_no_ban(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + IL_IP, json=fx("city_ok.json"))
    set_ban_manager(hass)
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    entry = await setup_integration(hass, **{OPT_REACTION: "ban", "ban_after": 1})
    emit_failed_login(IL_IP)
    await hass.async_block_till_done()
    assert len(events) == 1
    data = events[0].data
    assert set(data) == EVENT_KEYS
    assert data["allowed"] is True and data["banned"] is False
    assert data["country_iso"] == "IL"
    assert data["url"] == "/auth/login_flow/x" and data["user_agent"] == "curl/8.0"
    assert entry.runtime_data.stats.count == 1


async def test_handle_foreign_country_notify_mode(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + RU_IP, json=_ru_city())
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    await setup_integration(hass)
    emit_failed_login(RU_IP)
    await hass.async_block_till_done()
    assert events[0].data["allowed"] is False
    assert events[0].data["banned"] is False
    note = _notification(hass)
    assert note["title"] == "Failed login from Russia (RU)"
    assert RU_IP in note["message"]


async def test_handle_foreign_country_ban_mode(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + RU_IP, json=_ru_city())
    await setup_integration(hass, **{OPT_REACTION: "ban", "ban_after": 1})
    manager = set_ban_manager(hass)
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    emit_failed_login(RU_IP)
    await hass.async_block_till_done()
    assert events[0].data["banned"] is True
    from ipaddress import ip_address

    assert ip_address(RU_IP) in manager.ip_bans_lookup
    message = _notification(hass)["message"]
    assert "Banned by Login Geo" in message
    assert "ip_bans.yaml" in message


async def test_ban_mode_without_ban_manager_raises_issue(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + RU_IP, json=_ru_city())
    await setup_integration(hass, **{OPT_REACTION: "ban", "ban_after": 1})
    set_ban_manager(hass, enabled=False)
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    emit_failed_login(RU_IP)
    await hass.async_block_till_done()
    assert events[0].data["banned"] is False
    assert ir.async_get(hass).async_get_issue(DOMAIN, "ban_unavailable")


async def test_protected_login_ip_not_banned(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + RU_IP, json=_ru_city())
    await hass.auth.async_create_user("Owner")
    user = await hass.auth.async_create_user("Traveller")
    token = await hass.auth.async_create_refresh_token(user, "https://example.com/")
    token.last_used_ip = RU_IP
    token.last_used_at = dt_util.utcnow()
    await setup_integration(hass, **{OPT_REACTION: "ban", "ban_after": 1})
    set_ban_manager(hass)
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    emit_failed_login(RU_IP)
    await hass.async_block_till_done()
    assert events[0].data["allowed"] is False
    assert events[0].data["banned"] is False


async def test_lookup_failure_still_notifies(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + RU_IP, exc=TimeoutError())
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    await setup_integration(hass, **{OPT_REACTION: "ban", "ban_after": 1})
    emit_failed_login(RU_IP)
    await hass.async_block_till_done()
    assert events[0].data["lookup_error"] == "timeout"
    assert events[0].data["allowed"] is None
    assert events[0].data["banned"] is False
    message = _notification(hass)["message"]
    assert "Geo lookup" in message and "timeout" in message


async def test_local_ip_notification_hints_proxy(hass, aioclient_mock) -> None:
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    await setup_integration(hass, **{OPT_REACTION: "ban", "ban_after": 1})
    emit_failed_login("172.30.32.2")
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 0
    assert events[0].data["local"] is True and events[0].data["banned"] is False
    note = _notification(hass)
    assert note["title"] == "Failed login from local network"
    assert "use_x_forwarded_for" in note["message"]


async def test_replace_notification_off(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + RU_IP, json=_ru_city())
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    await setup_integration(hass, **{OPT_REPLACE_NOTIFICATION: False})
    persistent_notification.async_create(hass, "HA original", "Login attempt failed", "http-login")
    emit_failed_login(RU_IP)
    await hass.async_block_till_done()
    assert len(events) == 1
    assert _notification(hass)["message"] == "HA original"


async def test_repeat_counts_without_lookup_and_reposts(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + RU_IP, json=_ru_city())
    entry = await setup_integration(hass)
    emit_failed_login(RU_IP)
    await hass.async_block_till_done()
    # HA overwrites the notification with its plain one on every attempt
    persistent_notification.async_create(hass, "plain", "Login attempt failed", "http-login")
    emit_failed_login(RU_IP)
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 1
    assert entry.runtime_data.stats.count == 2
    note = _notification(hass)
    assert note["title"] == "Failed login from Russia (RU)"
    assert "Attempts" in note["message"] and "&nbsp;2&nbsp;" in note["message"]


async def test_auth_error_starts_reauth(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + RU_IP, status=401, json=fx("err_auth.json"))
    await setup_integration(hass)
    emit_failed_login(RU_IP)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_stats_survive_reload(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + RU_IP, json=_ru_city())
    entry = await setup_integration(hass)
    emit_failed_login(RU_IP)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.stats.count == 1
    assert entry.runtime_data.stats.by_country == {"RU": 1}
    assert entry.runtime_data.stats.last.ip == RU_IP


async def test_notification_has_inline_map(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + IL_IP, json=fx("city_ok.json"))
    await setup_integration(hass)
    emit_failed_login(IL_IP)
    await hass.async_block_till_done()
    assert '<img src="data:image/svg+xml;base64,' in _notification(hass)["message"]


def _tile_png() -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (256, 256), (200, 220, 200)).save(out, "PNG")
    return out.getvalue()


async def test_street_map_used_when_tiles_load(hass, aioclient_mock) -> None:
    import re

    aioclient_mock.get(CITY + IL_IP, json=fx("city_ok.json"))
    aioclient_mock.get(re.compile(r"https://tile\.openstreetmap\.org/.*"), content=_tile_png())
    await setup_integration(hass)
    emit_failed_login(IL_IP)
    await hass.async_block_till_done()
    assert '<img src="data:image/jpeg;base64,' in _notification(hass)["message"]
    tile_calls = [c for c in aioclient_mock.mock_calls if "tile.openstreetmap.org" in str(c[1])]
    assert tile_calls and all("LoginGeo" in c[3]["User-Agent"] for c in tile_calls)


async def test_street_map_off_uses_offline_map(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + IL_IP, json=fx("city_ok.json"))
    await setup_integration(hass, **{"street_map": False})
    emit_failed_login(IL_IP)
    await hass.async_block_till_done()
    assert "data:image/svg+xml" in _notification(hass)["message"]
    assert not any("tile.openstreetmap.org" in str(c[1]) for c in aioclient_mock.mock_calls)
