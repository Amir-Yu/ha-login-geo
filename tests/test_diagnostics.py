"""Diagnostics tests."""

from __future__ import annotations

from custom_components.login_geo.diagnostics import async_get_config_entry_diagnostics

from .helpers import setup_integration


async def test_diagnostics_redacts_key(hass) -> None:
    hass.states.async_set("person.x", "not_home", {"latitude": 37.98, "longitude": 23.72})
    entry = await setup_integration(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    text = str(diag)
    assert diag["data"]["license_key"] == "**REDACTED**"
    assert diag["data"]["account_id"] == "**REDACTED**"
    assert "37.98" not in text and "23.72" not in text
    assert diag["allowed_countries"][1]["iso"] == "GR"
    assert "lookups_today" in diag["quota"]
