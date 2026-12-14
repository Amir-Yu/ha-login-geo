"""Offline coordinates -> country tests."""

from __future__ import annotations

import pytest

from custom_components.login_geo.geo_offline import DATA_FILE, CountryLocator, async_get_locator


@pytest.fixture(scope="module")
def locator() -> CountryLocator:
    return CountryLocator.load(DATA_FILE)


@pytest.mark.parametrize(
    ("name", "lat", "lon", "iso"),
    [
        ("Tel Aviv", 32.0853, 34.7818, "IL"),
        ("Jerusalem", 31.7683, 35.2137, "IL"),
        ("Eilat", 29.5577, 34.9519, "IL"),
        ("Haifa", 32.7940, 34.9896, "IL"),
        ("Kiryat Shmona", 33.2073, 35.5700, "IL"),
        ("Beirut", 33.8938, 35.5018, "LB"),
        ("Athens", 37.9838, 23.7275, "GR"),
        ("Amman", 31.9539, 35.9106, "JO"),
        ("Nuweiba", 29.0333, 34.6667, "EG"),
        ("Gaza", 31.5017, 34.4668, "PS"),
        ("New York", 40.7128, -74.0060, "US"),
        ("Sydney", -33.8688, 151.2093, "AU"),
        ("Mid-Atlantic", 30.0, -40.0, None),
    ],
)
def test_known_points(locator: CountryLocator, name, lat, lon, iso) -> None:
    assert locator.country_at(lat, lon) == iso, name


def test_file_size() -> None:
    assert DATA_FILE.stat().st_size <= 1.5 * 1024 * 1024


async def test_async_get_locator_cached(hass) -> None:
    a = await async_get_locator(hass)
    b = await async_get_locator(hass)
    assert a is b
    assert a.country_at(32.0853, 34.7818) == "IL"
