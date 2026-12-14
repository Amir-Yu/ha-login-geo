"""MaxMind client tests."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.login_geo.maxmind import (
    CannotConnect,
    InvalidAuth,
    MaxMindClient,
    is_local_ip,
)

FIX = Path(__file__).parent / "fixtures"
CITY = "https://geolite.info/geoip/v2.1/city/"
COUNTRY = "https://geolite.info/geoip/v2.1/country/"


def fx(name: str) -> dict:
    return json.loads((FIX / name).read_text())


def make(hass: HomeAssistant, **kw) -> MaxMindClient:
    return MaxMindClient(async_get_clientsession(hass), "1", "k", **kw)


@pytest.mark.parametrize(
    ("ip", "local"),
    [
        ("10.0.0.1", True),
        ("192.168.1.5", True),
        ("127.0.0.1", True),
        ("172.30.32.1", True),
        ("::1", True),
        ("fe80::1", True),
        ("fd00::1", True),
        ("::ffff:192.168.1.5", True),
        ("garbage", True),
        ("147.234.101.244", False),
        ("8.8.8.8", False),
        ("2001:4860:4860::8888", False),
    ],
)
def test_is_local_ip(ip: str, local: bool) -> None:
    assert is_local_ip(ip) is local


async def test_lookup_city_parses_fields(hass, aioclient_mock: AiohttpClientMocker) -> None:
    ip = "147.234.101.244"
    aioclient_mock.get(CITY + ip, json=fx("city_ok.json"))
    r = await make(hass).lookup(ip)
    assert r.error is None
    assert r.local is False
    assert (r.country, r.country_iso, r.city, r.region) == ("Israel", "IL", "Tel Aviv", "Tel Aviv")
    assert (r.asn, r.as_org, r.network) == (8551, "Bezeq International Ltd.", "147.234.0.0/16")
    assert r.accuracy_km == 20
    assert r.continent == "Asia"
    assert r.registered_country == "Israel"
    assert r.latitude == 32.0809


async def test_lookup_country_detail_nulls(hass, aioclient_mock) -> None:
    ip = "5.255.255.5"
    aioclient_mock.get(COUNTRY + ip, json=fx("country_ok.json"))
    r = await make(hass).lookup(ip, detail="country")
    assert r.country_iso == "RU"
    assert r.city is None and r.asn is None and r.latitude is None
    assert r.network is None
    assert aioclient_mock.call_count == 1


async def test_local_ip_skips_http(hass, aioclient_mock) -> None:
    r = await make(hass).lookup("192.168.1.5")
    assert r.local is True
    assert r.error is None
    assert r.country is None
    assert aioclient_mock.call_count == 0


async def test_cache_hits(hass, aioclient_mock, freezer: FrozenDateTimeFactory) -> None:
    ip = "147.234.101.244"
    aioclient_mock.get(CITY + ip, json=fx("city_ok.json"))
    c = make(hass)
    await c.lookup(ip)
    await c.lookup(ip)
    assert aioclient_mock.call_count == 1
    freezer.tick(timedelta(hours=25))
    await c.lookup(ip)
    assert aioclient_mock.call_count == 2


async def test_quota_reserve(hass, aioclient_mock) -> None:
    ip = "147.234.101.244"
    aioclient_mock.get(CITY + ip, json=fx("city_ok.json"))
    c = make(hass)
    c.lookups_today = 900
    r = await c.lookup(ip, purpose="other")
    assert r.error == "quota_reserved"
    assert aioclient_mock.call_count == 0
    r = await c.lookup(ip, purpose="login")
    assert r.error is None
    assert aioclient_mock.call_count == 1
    assert c.lookups_today == 901


async def test_daily_limit_blocks_login_too(hass, aioclient_mock) -> None:
    c = make(hass)
    c.lookups_today = 1000
    r = await c.lookup("8.8.8.8")
    assert r.error == "quota_exhausted"
    assert aioclient_mock.call_count == 0


async def test_quota_error_stops_until_midnight(
    hass, aioclient_mock, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-12-14 10:00:00+00:00")
    aioclient_mock.get(CITY + "8.8.8.8", status=402, json=fx("err_quota.json"))
    c = make(hass)
    r = await c.lookup("8.8.8.8")
    assert r.error == "quota_exhausted"
    assert c.quota_exhausted is True
    r = await c.lookup("1.1.1.1")
    assert r.error == "quota_exhausted"
    assert aioclient_mock.call_count == 1
    freezer.move_to("2026-12-15 00:00:01+00:00")
    aioclient_mock.clear_requests()
    aioclient_mock.get(CITY + "1.1.1.1", json=fx("city_ok.json"))
    assert c.quota_exhausted is False
    assert c.lookups_today == 0
    r = await c.lookup("1.1.1.1")
    assert r.error is None


async def test_timeout_returns_error(hass, aioclient_mock) -> None:
    aioclient_mock.get(CITY + "8.8.8.8", exc=TimeoutError())
    r = await make(hass).lookup("8.8.8.8")
    assert r.error == "timeout"
    assert r.country is None


async def test_auth_error_calls_hook(hass, aioclient_mock) -> None:
    calls: list[int] = []
    aioclient_mock.get(CITY + "8.8.8.8", status=401, json=fx("err_auth.json"))
    r = await make(hass, on_auth_error=lambda: calls.append(1)).lookup("8.8.8.8")
    assert r.error == "auth"
    assert calls == [1]


async def test_reserved_ip_error_code(hass, aioclient_mock) -> None:
    aioclient_mock.get(
        CITY + "8.8.8.8",
        status=400,
        json={"code": "IP_ADDRESS_RESERVED", "error": "reserved"},
    )
    r = await make(hass).lookup("8.8.8.8")
    assert r.error == "IP_ADDRESS_RESERVED"


async def test_validate_errors(hass, aioclient_mock) -> None:
    aioclient_mock.get(COUNTRY + "8.8.8.8", status=401, json=fx("err_auth.json"))
    with pytest.raises(InvalidAuth):
        await make(hass).validate()
    aioclient_mock.clear_requests()
    aioclient_mock.get(COUNTRY + "8.8.8.8", exc=aiohttp.ClientError())
    with pytest.raises(CannotConnect):
        await make(hass).validate()
    aioclient_mock.clear_requests()
    aioclient_mock.get(COUNTRY + "8.8.8.8", json=fx("country_ok.json"))
    await make(hass).validate()


async def test_to_dict_has_all_fields(hass, aioclient_mock) -> None:
    r = await make(hass).lookup("10.0.0.1")
    d = r.to_dict()
    assert set(d) >= {"ip", "local", "country", "country_iso", "asn", "error"}
