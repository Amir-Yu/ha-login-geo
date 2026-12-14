"""Every use of Home Assistant internals lives here.

Verified against HA 2026.10.4:
- homeassistant.components.http.ban.KEY_BAN_MANAGER (aiohttp AppKey)
- IpBanManager.async_add_ban(IPv4Address | IPv6Address), IpBanManager.ip_bans_lookup
- homeassistant.auth.models.RefreshToken.last_used_ip / last_used_at
- homeassistant.auth.models.User.system_generated / is_active

None of these functions raise: on failure they log once and return a safe fallback.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from ipaddress import ip_address
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .maxmind import normalize_ip

_LOGGER = logging.getLogger(__name__)
_warned: set[str] = set()


def _warn_once(key: str, msg: str, *args: Any) -> None:
    if key not in _warned:
        _warned.add(key)
        _LOGGER.warning(msg, *args)


def _ban_manager(hass: HomeAssistant) -> Any | None:
    try:
        from homeassistant.components.http.ban import KEY_BAN_MANAGER  # noqa: PLC0415

        http = getattr(hass, "http", None)
        if http is None:
            return None
        manager = http.app.get(KEY_BAN_MANAGER)
    except Exception:  # noqa: BLE001
        _warn_once("ban_import", "Login Geo: Home Assistant's ban manager is not reachable")
        return None
    if manager is None:
        return None
    if not hasattr(manager, "async_add_ban") or not hasattr(manager, "ip_bans_lookup"):
        _warn_once(
            "ban_shape", "Login Geo: Home Assistant's ban manager changed; banning disabled"
        )
        return None
    return manager


def ban_manager_available(hass: HomeAssistant) -> bool:
    """True when HA's ban manager exists (http: ip_ban_enabled: true)."""
    return _ban_manager(hass) is not None


def is_banned(hass: HomeAssistant, ip: str) -> bool:
    """True when the IP is already on HA's ban list."""
    manager = _ban_manager(hass)
    if manager is None:
        return False
    try:
        return ip_address(ip) in manager.ip_bans_lookup
    except Exception:  # noqa: BLE001
        return False


async def ban_ip(hass: HomeAssistant, ip: str) -> bool:
    """Add the IP to HA's ban list. Returns True on success."""
    manager = _ban_manager(hass)
    if manager is None:
        return False
    try:
        await manager.async_add_ban(ip_address(ip))
    except ValueError:
        return False
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Login Geo: banning %s failed", ip)
        return False
    return True


def protected_ips_known(hass: HomeAssistant) -> bool:
    """False when the last read of users' login IPs failed (then never ban)."""
    return hass.data.get(DOMAIN, {}).get("protected_known", True)


async def login_ips(hass: HomeAssistant, within: timedelta | None) -> set[str]:
    """IPs that active, non-system users' refresh tokens were last used from.

    `within=None` means any age.
    """
    flags = hass.data.setdefault(DOMAIN, {})
    try:
        users = await hass.auth.async_get_users()
        cutoff = dt_util.utcnow() - within if within is not None else None
        ips: set[str] = set()
        for user in users:
            if user.system_generated or not user.is_active:
                continue
            for token in user.refresh_tokens.values():
                ip = token.last_used_ip
                if not ip:
                    continue
                if cutoff is not None and (
                    token.last_used_at is None or token.last_used_at < cutoff
                ):
                    continue
                ips.add(normalize_ip(ip))
    except Exception:  # noqa: BLE001
        _warn_once("tokens", "Login Geo: could not read users' login IPs; banning paused")
        flags["protected_known"] = False
        return set()
    flags["protected_known"] = True
    return ips
