"""HA internals adapter tests."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.components.http.ban import KEY_BAN_MANAGER, IpBanManager
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.login_geo import ha_compat


def _with_ban_manager(hass: HomeAssistant) -> IpBanManager:
    manager = IpBanManager(hass)
    hass.http = SimpleNamespace(app={KEY_BAN_MANAGER: manager})
    return manager


async def test_ban_ip_with_ban_enabled(hass: HomeAssistant) -> None:
    _with_ban_manager(hass)
    assert ha_compat.ban_manager_available(hass) is True
    assert ha_compat.is_banned(hass, "5.255.255.5") is False
    assert await ha_compat.ban_ip(hass, "5.255.255.5") is True
    assert ha_compat.is_banned(hass, "5.255.255.5") is True


async def test_ban_ip_without_ban_manager(hass: HomeAssistant) -> None:
    hass.http = SimpleNamespace(app={})
    assert ha_compat.ban_manager_available(hass) is False
    assert await ha_compat.ban_ip(hass, "5.255.255.5") is False
    assert ha_compat.is_banned(hass, "5.255.255.5") is False


async def test_ban_ip_no_http(hass: HomeAssistant) -> None:
    hass.http = None
    assert ha_compat.ban_manager_available(hass) is False
    assert await ha_compat.ban_ip(hass, "5.255.255.5") is False


async def test_ban_ip_internal_changed(hass: HomeAssistant) -> None:
    hass.http = SimpleNamespace(app={KEY_BAN_MANAGER: object()})
    assert ha_compat.ban_manager_available(hass) is False
    assert await ha_compat.ban_ip(hass, "5.255.255.5") is False
    assert ha_compat.is_banned(hass, "5.255.255.5") is False


async def test_ban_ip_invalid_ip(hass: HomeAssistant) -> None:
    _with_ban_manager(hass)
    assert await ha_compat.ban_ip(hass, "not-an-ip") is False


async def _token(hass, user, ip: str, age: timedelta) -> None:
    token = await hass.auth.async_create_refresh_token(user, "https://example.com/")
    token.last_used_ip = ip
    token.last_used_at = dt_util.utcnow() - age


async def test_login_ips_any_age_and_window(hass: HomeAssistant) -> None:
    alice = await hass.auth.async_create_user("Alice")
    bob = await hass.auth.async_create_user("Bob")
    system = await hass.auth.async_create_system_user("Supervisor")
    await _token(hass, alice, "147.234.1.1", timedelta(days=1))
    await _token(hass, bob, "80.1.1.1", timedelta(days=40))
    sys_token = await hass.auth.async_create_refresh_token(system)
    sys_token.last_used_ip = "9.9.9.9"
    sys_token.last_used_at = dt_util.utcnow()

    assert await ha_compat.login_ips(hass, None) == {"147.234.1.1", "80.1.1.1"}
    assert await ha_compat.login_ips(hass, timedelta(days=7)) == {"147.234.1.1"}
    assert ha_compat.protected_ips_known(hass) is True


async def test_login_ips_inactive_user_excluded(hass: HomeAssistant) -> None:
    await hass.auth.async_create_user("Owner")
    carol = await hass.auth.async_create_user("Carol")
    await _token(hass, carol, "1.2.3.4", timedelta(days=1))
    await hass.auth.async_deactivate_user(carol)
    assert await ha_compat.login_ips(hass, None) == set()


async def test_login_ips_failure_flags_unknown(hass: HomeAssistant) -> None:
    with patch.object(hass.auth, "async_get_users", side_effect=RuntimeError):
        assert await ha_compat.login_ips(hass, None) == set()
    assert ha_compat.protected_ips_known(hass) is False
