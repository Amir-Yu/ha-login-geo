"""Allow-list tests."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.login_geo.allowlist import AllowList
from custom_components.login_geo.const import (
    DOMAIN,
    OPT_EXTRA_COUNTRIES,
    OPT_PERSONS,
    OPT_TRIP_DAYS,
    OPT_USE_LOGIN_IPS,
    SIGNAL_UPDATED,
)
from custom_components.login_geo.geo_offline import async_get_locator
from custom_components.login_geo.maxmind import GeoResult

ATHENS = {"latitude": 37.9838, "longitude": 23.7275}
TEL_AVIV = {"latitude": 32.0853, "longitude": 34.7818}
SEA = {"latitude": 30.0, "longitude": -40.0}


@pytest.fixture
def client() -> AsyncMock:
    return AsyncMock()


async def _make(hass, client, **options) -> AllowList:
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=options)
    entry.add_to_hass(hass)
    al = AllowList(hass, entry, await async_get_locator(hass), client)
    await al.async_load()
    await al.async_start()
    await hass.async_block_till_done()
    return al


@pytest.fixture(autouse=True)
def home_il(hass: HomeAssistant) -> None:
    hass.config.country = "IL"


async def test_home_and_manual_always_allowed(hass, client, freezer) -> None:
    al = await _make(hass, client, **{OPT_EXTRA_COUNTRIES: ["DE"]})
    freezer.tick(timedelta(days=400))
    now = dt_util.utcnow()
    assert al.is_allowed("IL", now) is True
    assert al.is_allowed("DE", now) is True
    assert al.is_allowed("RU", now) is False
    assert al.is_allowed(None, now) is None
    entries = al.entries(now)
    assert [e.iso for e in entries[:2]] == ["IL", "DE"]
    assert entries[0].source == "home" and entries[0].expires is None
    assert entries[1].source == "manual"
    al.async_stop()


async def test_person_location_adds_country(hass, client) -> None:
    hass.states.async_set("person.x", "not_home", ATHENS)
    al = await _make(hass, client)
    now = dt_util.utcnow()
    assert al.is_allowed("GR", now) is True
    gr = next(e for e in al.entries(now) if e.iso == "GR")
    assert (gr.source, gr.who) == ("person", "person.x")
    al.async_stop()


async def test_person_moves_while_running(hass, client) -> None:
    hass.states.async_set("person.x", "home", TEL_AVIV)
    al = await _make(hass, client)
    signals: list[int] = []
    async_dispatcher_connect(hass, SIGNAL_UPDATED, lambda: signals.append(1))
    hass.states.async_set("person.x", "not_home", ATHENS)
    await hass.async_block_till_done()
    assert al.is_allowed("GR", dt_util.utcnow()) is True
    assert signals
    al.async_stop()


async def test_trip_country_expires(hass, client, freezer: FrozenDateTimeFactory) -> None:
    hass.states.async_set("person.x", "not_home", ATHENS)
    al = await _make(hass, client, **{OPT_TRIP_DAYS: 7})
    hass.states.async_set("person.x", "home", TEL_AVIV)
    await hass.async_block_till_done()
    freezer.tick(timedelta(days=6))
    assert al.is_allowed("GR", dt_util.utcnow()) is True
    freezer.tick(timedelta(days=2))
    assert al.is_allowed("GR", dt_util.utcnow()) is False
    al.async_stop()


async def test_present_country_never_expires(hass, client, freezer) -> None:
    hass.states.async_set("person.x", "not_home", ATHENS)
    al = await _make(hass, client, **{OPT_TRIP_DAYS: 7})
    freezer.tick(timedelta(days=30))
    assert al.is_allowed("GR", dt_util.utcnow()) is True
    al.async_stop()


async def test_trip_days_zero(hass, client, freezer) -> None:
    hass.states.async_set("person.x", "not_home", ATHENS)
    al = await _make(hass, client, **{OPT_TRIP_DAYS: 0})
    hass.states.async_set("person.x", "home", TEL_AVIV)
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=1))
    assert al.is_allowed("GR", dt_util.utcnow()) is False
    al.async_stop()


async def test_person_without_gps_adds_nothing(hass, client) -> None:
    hass.states.async_set("person.x", "not_home", {})
    hass.states.async_set("person.y", "not_home", SEA)
    al = await _make(hass, client)
    assert al.iso_list(dt_util.utcnow()) == ["IL"]
    al.async_stop()


async def test_only_selected_persons_count(hass, client) -> None:
    hass.states.async_set("person.x", "not_home", ATHENS)
    hass.states.async_set("person.guest", "not_home", {"latitude": 48.8566, "longitude": 2.3522})
    al = await _make(hass, client, **{OPT_PERSONS: ["person.x"]})
    assert al.iso_list(dt_util.utcnow()) == ["IL", "GR"]
    al.async_stop()


async def test_persisted_entry_survives_reload(hass, client, freezer) -> None:
    hass.states.async_set("person.x", "not_home", ATHENS)
    al = await _make(hass, client)
    hass.states.async_set("person.x", "home", TEL_AVIV)
    await hass.async_block_till_done()
    al.async_stop()
    await al.async_save()

    freezer.tick(timedelta(days=3))
    al2 = AllowList(hass, al.entry, al.locator, client)
    await al2.async_load()
    await al2.async_start()
    assert al2.is_allowed("GR", dt_util.utcnow()) is True
    freezer.tick(timedelta(days=5))
    assert al2.is_allowed("GR", dt_util.utcnow()) is False
    al2.async_stop()


async def test_login_ip_source_off_by_default(hass, client) -> None:
    with patch(
        "custom_components.login_geo.allowlist.login_ips",
        AsyncMock(return_value={"80.1.1.1"}),
    ):
        al = await _make(hass, client)
    client.lookup.assert_not_called()
    al.async_stop()


async def test_login_ip_source_on(hass, client) -> None:
    client.lookup.return_value = GeoResult(ip="80.1.1.1", country="France", country_iso="FR")
    with patch(
        "custom_components.login_geo.allowlist.login_ips",
        AsyncMock(return_value={"80.1.1.1"}),
    ):
        al = await _make(hass, client, **{OPT_USE_LOGIN_IPS: True})
    now = dt_util.utcnow()
    fr = next(e for e in al.entries(now) if e.iso == "FR")
    assert fr.source == "login_ip"
    client.lookup.assert_called_once_with("80.1.1.1", detail="country", purpose="other")
    al.async_stop()


async def test_missing_home_country_raises_issue(hass, client) -> None:
    hass.config.country = None
    al = await _make(hass, client)
    assert ir.async_get(hass).async_get_issue(DOMAIN, "home_country_missing")
    assert al.iso_list(dt_util.utcnow()) == []
    al.async_stop()
