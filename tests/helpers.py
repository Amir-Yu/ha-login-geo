"""Test helpers."""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from homeassistant.components.http.ban import KEY_BAN_MANAGER, IpBanManager
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import current_request
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.login_geo.const import BAN_LOGGER, CONF_ACCOUNT_ID, CONF_LICENSE_KEY, DOMAIN

FIX = Path(__file__).parent / "fixtures"
CITY = "https://geolite.info/geoip/v2.1/city/"
COUNTRY = "https://geolite.info/geoip/v2.1/country/"


def fx(name: str) -> dict:
    return json.loads((FIX / name).read_text())


def ha_line(ip: str, url: str = "/auth/login_flow/x", ua: str = "curl/8.0") -> str:
    return (
        f"Login attempt or request with invalid authentication from {ip} ({ip})."
        f" Requested URL: '{url}'. ({ua})"
    )


@contextmanager
def in_request(ip: str, url: str = "/auth/login_flow/x", ua: str = "curl/8.0"):
    """HA logs a failed login while the request is current; do the same."""
    request = SimpleNamespace(remote=ip, rel_url=url, headers={"user-agent": ua})
    token = current_request.set(request)
    try:
        yield
    finally:
        current_request.reset(token)


def emit_failed_login(ip: str, url: str = "/auth/login_flow/x", ua: str = "curl/8.0") -> None:
    with in_request(ip, url, ua):
        logging.getLogger(BAN_LOGGER).warning(ha_line(ip, url, ua))


def set_ban_manager(hass: HomeAssistant, enabled: bool = True) -> IpBanManager | None:
    manager = IpBanManager(hass) if enabled else None
    hass.http = SimpleNamespace(app={KEY_BAN_MANAGER: manager} if enabled else {})
    return manager


async def setup_integration(hass: HomeAssistant, **options) -> MockConfigEntry:
    logging.getLogger(BAN_LOGGER).setLevel(logging.WARNING)
    if hass.config.country is None:
        hass.config.country = "IL"
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_ACCOUNT_ID: "1", CONF_LICENSE_KEY: "k"}, options=options
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
