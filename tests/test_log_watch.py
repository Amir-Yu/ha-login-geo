"""Failed-login watcher tests."""

from __future__ import annotations

import logging
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.login_geo.const import BAN_LOGGER
from custom_components.login_geo.log_watch import FailedLoginWatcher, parse_login_line

# Copied from homeassistant/components/http/ban.py (process_wrong_login), HA 2026.10.4
CURRENT_HA_LINE = (
    "Login attempt or request with invalid authentication from"
    " 147-234-101-244.example.net (147.234.101.244)."
    " Requested URL: '/auth/login_flow/abc'."
    " (Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15)"
)
NOTIFICATION_LINE = (
    "Login attempt or request with invalid authentication from 147.234.101.244"
    " (147.234.101.244). See the log for details."
)


def test_parse_current_format() -> None:
    fl = parse_login_line(CURRENT_HA_LINE)
    assert fl is not None
    assert fl.ip == "147.234.101.244"
    assert fl.host == "147-234-101-244.example.net"
    assert fl.url == "/auth/login_flow/abc"
    assert fl.user_agent == "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15"
    assert fl.source == "log"


def test_parse_without_url_and_ua() -> None:
    fl = parse_login_line(NOTIFICATION_LINE)
    assert fl is not None
    assert fl.ip == "147.234.101.244"
    assert fl.url is None and fl.user_agent is None


def test_parse_ua_none() -> None:
    fl = parse_login_line(
        "Login attempt or request with invalid authentication from h (1.2.3.4)."
        " Requested URL: '/api/'. (None)"
    )
    assert fl is not None and fl.user_agent is None and fl.url == "/api/"


def test_parse_ipv6() -> None:
    fl = parse_login_line(
        "Login attempt or request with invalid authentication from host (2001:db8::1)."
    )
    assert fl is not None and fl.ip == "2001:db8::1"


def test_parse_unrelated_line() -> None:
    assert parse_login_line("Banned IP 1.2.3.4 for too many login attempts") is None


@pytest.fixture
async def watcher(hass: HomeAssistant):
    await async_setup_component(hass, "persistent_notification", {})
    logging.getLogger(BAN_LOGGER).setLevel(logging.WARNING)
    on_new = AsyncMock()
    on_repeat = MagicMock()
    w = FailedLoginWatcher(hass, on_new, on_repeat)
    w.start()
    yield w, on_new, on_repeat
    w.stop()


async def test_watcher_calls_on_new_then_repeat(
    hass: HomeAssistant, watcher, freezer: FrozenDateTimeFactory
) -> None:
    _, on_new, on_repeat = watcher
    log = logging.getLogger(BAN_LOGGER)
    log.warning(CURRENT_HA_LINE)
    await hass.async_block_till_done()
    log.warning(CURRENT_HA_LINE)
    await hass.async_block_till_done()
    assert on_new.await_count == 1
    assert on_new.await_args.args[0].ip == "147.234.101.244"
    on_repeat.assert_called_once_with("147.234.101.244")
    freezer.tick(timedelta(seconds=31))
    log.warning(CURRENT_HA_LINE)
    await hass.async_block_till_done()
    assert on_new.await_count == 2


async def test_notification_ignored_while_log_works(hass, watcher) -> None:
    _, on_new, on_repeat = watcher
    logging.getLogger(BAN_LOGGER).warning(CURRENT_HA_LINE)
    persistent_notification.async_create(hass, NOTIFICATION_LINE, "Login attempt failed", "http-login")
    await hass.async_block_till_done()
    assert on_new.await_count == 1
    on_repeat.assert_not_called()


async def test_format_change_enables_fallback(hass, watcher, caplog) -> None:
    _, on_new, _ = watcher
    logging.getLogger(BAN_LOGGER).warning(
        "Login attempt or request with invalid authentication: weird new text"
    )
    await hass.async_block_till_done()
    assert "format" in caplog.text
    persistent_notification.async_create(hass, NOTIFICATION_LINE, "Login attempt failed", "http-login")
    await hass.async_block_till_done()
    assert on_new.await_count == 1
    assert on_new.await_args.args[0].source == "notification"


async def test_logger_silenced_uses_notification(hass, watcher) -> None:
    _, on_new, _ = watcher
    logging.getLogger(BAN_LOGGER).setLevel(logging.ERROR)
    persistent_notification.async_create(hass, NOTIFICATION_LINE, "Login attempt failed", "http-login")
    await hass.async_block_till_done()
    assert on_new.await_count == 1
    logging.getLogger(BAN_LOGGER).setLevel(logging.WARNING)


async def test_own_notification_ignored(hass, watcher) -> None:
    w, on_new, _ = watcher
    w.fallback = True
    persistent_notification.async_create(
        hass, NOTIFICATION_LINE, "Failed login from Israel (IL)", "http-login"
    )
    await hass.async_block_till_done()
    on_new.assert_not_awaited()


async def test_stop_detaches(hass: HomeAssistant) -> None:
    await async_setup_component(hass, "persistent_notification", {})
    on_new = AsyncMock()
    w = FailedLoginWatcher(hass, on_new, MagicMock())
    w.start()
    w.stop()
    logging.getLogger(BAN_LOGGER).warning(CURRENT_HA_LINE)
    await hass.async_block_till_done()
    on_new.assert_not_awaited()
