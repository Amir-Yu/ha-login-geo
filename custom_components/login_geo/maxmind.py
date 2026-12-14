"""MaxMind GeoLite web-service client with caching and quota tracking."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from ipaddress import IPv6Address, ip_address
from typing import Any

import aiohttp

from homeassistant.util import dt as dt_util

from .const import CACHE_TTL, DAILY_LIMIT, DETAIL_CITY, NON_LOGIN_CUTOFF

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://geolite.info/geoip/v2.1"
TIMEOUT = aiohttp.ClientTimeout(total=10)
VALIDATE_IP = "8.8.8.8"

AUTH_CODES = {
    "AUTHORIZATION_INVALID",
    "LICENSE_KEY_REQUIRED",
    "ACCOUNT_ID_REQUIRED",
    "ACCOUNT_ID_UNKNOWN",
    "PERMISSION_REQUIRED",
}
QUOTA_CODES = {"OUT_OF_QUERIES", "INSUFFICIENT_FUNDS"}


class InvalidAuth(Exception):
    """The account ID or license key was rejected."""


class CannotConnect(Exception):
    """MaxMind could not be reached."""


def normalize_ip(ip: str) -> str:
    """Canonical text form; IPv4-mapped IPv6 becomes plain IPv4. Invalid input is returned as is."""
    try:
        addr = ip_address(ip.strip())
    except ValueError:
        return ip
    if isinstance(addr, IPv6Address) and addr.ipv4_mapped is not None:
        return str(addr.ipv4_mapped)
    return addr.compressed


def is_local_ip(ip: str) -> bool:
    """Return True for addresses that must not be looked up (or are invalid)."""
    try:
        addr = ip_address(ip)
    except ValueError:
        return True
    if isinstance(addr, IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return not addr.is_global or addr.is_multicast


@dataclass
class GeoResult:
    """Normalised lookup result."""

    ip: str
    local: bool = False
    country: str | None = None
    country_iso: str | None = None
    continent: str | None = None
    region: str | None = None
    city: str | None = None
    accuracy_km: int | None = None
    latitude: float | None = None
    longitude: float | None = None
    network: str | None = None
    asn: int | None = None
    as_org: str | None = None
    registered_country: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the result as a plain dict."""
        return asdict(self)


def _name(obj: dict[str, Any] | None) -> str | None:
    return ((obj or {}).get("names") or {}).get("en")


def _parse(ip: str, data: dict[str, Any], detail: str) -> GeoResult:
    traits = data.get("traits") or {}
    result = GeoResult(
        ip=ip,
        country=_name(data.get("country")),
        country_iso=(data.get("country") or {}).get("iso_code"),
        continent=_name(data.get("continent")),
        registered_country=_name(data.get("registered_country")),
    )
    if detail != DETAIL_CITY:
        return result
    location = data.get("location") or {}
    subdivisions = data.get("subdivisions") or [{}]
    result.city = _name(data.get("city"))
    result.region = _name(subdivisions[0])
    result.accuracy_km = location.get("accuracy_radius")
    result.latitude = location.get("latitude")
    result.longitude = location.get("longitude")
    result.network = traits.get("network")
    result.asn = traits.get("autonomous_system_number")
    result.as_org = traits.get("autonomous_system_organization")
    return result


class MaxMindClient:
    """Look up IPs in the GeoLite web service. `lookup` never raises."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        account_id: str,
        license_key: str,
        on_auth_error: Callable[[], None] | None = None,
    ) -> None:
        self._session = session
        self._auth = aiohttp.BasicAuth(str(account_id), license_key)
        self.on_auth_error = on_auth_error
        self._cache: dict[tuple[str, str], tuple[datetime, GeoResult]] = {}
        self._day: date = dt_util.utcnow().date()
        self._lookups = 0
        self._exhausted = False

    def _roll(self) -> None:
        today = dt_util.utcnow().date()
        if today != self._day:
            self._day = today
            self._lookups = 0
            self._exhausted = False

    @property
    def lookups_today(self) -> int:
        """Lookups sent to MaxMind today (UTC)."""
        self._roll()
        return self._lookups

    @lookups_today.setter
    def lookups_today(self, value: int) -> None:
        self._roll()
        self._lookups = value

    @property
    def quota_exhausted(self) -> bool:
        """True after MaxMind reported the daily quota is used up."""
        self._roll()
        return self._exhausted

    async def _request(self, ip: str, detail: str) -> tuple[int, dict[str, Any]]:
        async with self._session.get(
            f"{BASE_URL}/{detail}/{ip}", auth=self._auth, timeout=TIMEOUT
        ) as resp:
            try:
                body = await resp.json(content_type=None)
            except (ValueError, aiohttp.ContentTypeError):
                body = {}
            return resp.status, body if isinstance(body, dict) else {}

    async def validate(self) -> None:
        """Check the credentials. Raises InvalidAuth or CannotConnect."""
        try:
            status, body = await self._request(VALIDATE_IP, "country")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CannotConnect from err
        if status == 401 or body.get("code") in AUTH_CODES:
            raise InvalidAuth
        if status != 200:
            raise CannotConnect(body.get("code") or f"HTTP {status}")

    async def lookup(
        self, ip: str, detail: str = DETAIL_CITY, purpose: str = "login"
    ) -> GeoResult:
        """Look up an IP. `purpose` is "login" or "other" (subject to the reserve)."""
        ip = normalize_ip(ip)
        if is_local_ip(ip):
            return GeoResult(ip=ip, local=True)

        now = dt_util.utcnow()
        cached = self._cache.get((ip, detail))
        if cached and cached[0] > now:
            return cached[1]

        if self.quota_exhausted or self.lookups_today >= DAILY_LIMIT:
            return GeoResult(ip=ip, error="quota_exhausted")
        if purpose != "login" and self.lookups_today >= NON_LOGIN_CUTOFF:
            return GeoResult(ip=ip, error="quota_reserved")

        self._lookups += 1
        try:
            status, body = await self._request(ip, detail)
        except TimeoutError:
            return GeoResult(ip=ip, error="timeout")
        except aiohttp.ClientError as err:
            _LOGGER.debug("MaxMind request failed: %s", err)
            return GeoResult(ip=ip, error="cannot_connect")

        code = body.get("code")
        if status == 401 or code in AUTH_CODES:
            if self.on_auth_error:
                self.on_auth_error()
            return GeoResult(ip=ip, error="auth")
        if status in (402, 429) or code in QUOTA_CODES:
            self._exhausted = True
            return GeoResult(ip=ip, error="quota_exhausted")
        if status != 200:
            return GeoResult(ip=ip, error=code or f"HTTP {status}")

        result = _parse(ip, body, detail)
        self._cache[(ip, detail)] = (now + CACHE_TTL, result)
        if len(self._cache) > 2000:
            self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
        return result
