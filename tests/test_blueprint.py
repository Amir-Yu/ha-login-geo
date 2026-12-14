"""Blueprint test: import it into a test config and run it as an automation."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_capture_events

BP = Path(__file__).parent.parent / "blueprints/automation/login_geo/non_allowed_country.yaml"


async def _setup(hass: HomeAssistant, only_countries: list[str]) -> None:
    dest = Path(hass.config.path("blueprints/automation/login_geo/non_allowed_country.yaml"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(BP, dest)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "use_blueprint": {
                    "path": "login_geo/non_allowed_country.yaml",
                    "input": {
                        "only_countries": only_countries,
                        "actions": [{"event": "bp_fired", "event_data": {"ip": "{{ ip }}"}}],
                    },
                }
            }
        },
    )
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("only", "data", "fires"),
    [
        ([], {"ip": "5.5.5.5", "country_iso": "RU", "allowed": False}, True),
        ([], {"ip": "1.1.1.1", "country_iso": "IL", "allowed": True}, False),
        ([], {"ip": "8.8.8.8", "country_iso": None, "allowed": None}, False),
        (["CN"], {"ip": "5.5.5.5", "country_iso": "RU", "allowed": False}, False),
        (["RU", "CN"], {"ip": "5.5.5.5", "country_iso": "RU", "allowed": False}, True),
    ],
)
async def test_blueprint(hass: HomeAssistant, only, data, fires) -> None:
    await _setup(hass, only)
    fired = async_capture_events(hass, "bp_fired")
    hass.bus.async_fire("login_geo_failed_login", data)
    await hass.async_block_till_done()
    assert (len(fired) == 1) is fires
    if fires:
        assert fired[0].data["ip"] == data["ip"]
