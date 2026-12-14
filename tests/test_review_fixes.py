"""Regression tests for the final-review findings."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock

from homeassistant.components import persistent_notification
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.login_geo.const import EVENT_FAILED_LOGIN, OPT_REACTION
from custom_components.login_geo.diagnostics import async_get_config_entry_diagnostics
from custom_components.login_geo.ha_compat import login_ips
from custom_components.login_geo.log_watch import FailedLoginWatcher, parse_login_line
from custom_components.login_geo.maxmind import normalize_ip

from .helpers import CITY, fx, set_ban_manager, setup_integration

PREFIX = "Login attempt or request with invalid authentication from "


# --- markdown injection / size -------------------------------------------
def test_user_agent_and_url_sanitised() -> None:
    evil_ua = "x` ![](https://evil/b.png) [Unban](https://evil)\n" + "A" * 5000
    fl = parse_login_line(
        f"{PREFIX}h (8.8.8.8). Requested URL: '/a`b\nc'. ({evil_ua})"
    )
    assert fl is not None
    assert "`" not in fl.user_agent and "\n" not in fl.user_agent
    assert len(fl.user_agent) <= 200
    assert "`" not in fl.url and "\n" not in fl.url


# --- PTR spoofing --------------------------------------------------------
def test_spoofed_ptr_parses_real_ip_and_is_suspicious() -> None:
    fl = parse_login_line(
        f"{PREFIX}x (203.0.113.9). (5.255.255.5). Requested URL: '/api/'. (curl)"
    )
    assert fl is not None
    assert fl.ip == "5.255.255.5"
    assert fl.suspicious is True


def test_ua_cannot_inject_ip() -> None:
    fl = parse_login_line(
        f"{PREFIX}5.255.255.5 (5.255.255.5). Requested URL: '/api/'."
        " (x (1.1.1.1). Requested URL: 'y'. (z))"
    )
    assert fl is not None and fl.ip == "5.255.255.5" and fl.suspicious is False


def test_normal_ptr_not_suspicious() -> None:
    fl = parse_login_line(f"{PREFIX}host.example.net (5.255.255.5). Requested URL: '/'. (ua)")
    assert fl is not None and fl.suspicious is False


async def test_suspicious_login_not_banned(hass, aioclient_mock) -> None:
    data = fx("city_ok.json")
    data["country"] = {"iso_code": "RU", "names": {"en": "Russia"}}
    aioclient_mock.get(CITY + "5.255.255.5", json=data)
    await setup_integration(hass, **{OPT_REACTION: "ban"})
    set_ban_manager(hass)
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    logging.getLogger("homeassistant.components.http.ban").warning(
        f"{PREFIX}x (203.0.113.9). (5.255.255.5). Requested URL: '/api/'. (curl)"
    )
    await hass.async_block_till_done()
    assert events[0].data["ip"] == "5.255.255.5"
    assert events[0].data["allowed"] is False
    assert events[0].data["banned"] is False


# --- empty allow-list ----------------------------------------------------
async def test_no_ban_without_allowlist_anchor(hass, aioclient_mock) -> None:
    data = fx("city_ok.json")
    data["country"] = {"iso_code": "RU", "names": {"en": "Russia"}}
    aioclient_mock.get(CITY + "5.255.255.5", json=data)
    hass.config.country = None
    entry = await setup_integration(hass, **{OPT_REACTION: "ban"})
    hass.config.country = None
    set_ban_manager(hass)
    assert entry.runtime_data.allowlist.iso_list(dt_util.utcnow()) == []
    events = async_capture_events(hass, EVENT_FAILED_LOGIN)
    logging.getLogger("homeassistant.components.http.ban").warning(
        f"{PREFIX}5.255.255.5 (5.255.255.5). Requested URL: '/api/'. (curl)"
    )
    await hass.async_block_till_done()
    assert events[0].data["banned"] is False


# --- IPv4-mapped IPv6 normalisation --------------------------------------
def test_normalize_ip() -> None:
    assert normalize_ip("::ffff:8.8.8.8") == "8.8.8.8"
    assert normalize_ip("2001:0db8:0000::0001") == "2001:db8::1"
    assert normalize_ip("8.8.8.8") == "8.8.8.8"
    assert normalize_ip("junk") == "junk"


def test_parse_normalises_mapped_ip() -> None:
    fl = parse_login_line(f"{PREFIX}h (::ffff:5.255.255.5). Requested URL: '/'. (u)")
    assert fl is not None and fl.ip == "5.255.255.5"


async def test_login_ips_normalised(hass) -> None:
    await hass.auth.async_create_user("Owner")
    user = await hass.auth.async_create_user("U")
    token = await hass.auth.async_create_refresh_token(user, "https://example.com/")
    token.last_used_ip = "::ffff:1.2.3.4"
    token.last_used_at = dt_util.utcnow()
    assert await login_ips(hass, None) == {"1.2.3.4"}


# --- handler must never raise into HA logging ----------------------------
async def test_handler_survives_closed_loop(hass) -> None:
    w = FailedLoginWatcher(hass, AsyncMock(), MagicMock())
    w.hass = MagicMock()
    w.hass.loop.call_soon_threadsafe.side_effect = RuntimeError("Event loop is closed")
    record = logging.LogRecord("x", logging.WARNING, "", 0, f"{PREFIX}h (8.8.8.8).", None, None)
    w._handler.emit(record)  # must not raise


# --- diagnostics carry no travel history ---------------------------------
async def test_diagnostics_no_travel_history(hass) -> None:
    hass.states.async_set("person.amir", "not_home", {"latitude": 37.98, "longitude": 23.72})
    entry = await setup_integration(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    text = str(diag)
    assert "person.amir" not in text
    assert "last_seen" not in text
