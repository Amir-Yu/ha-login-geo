"""Show failed logins, with their geo details, in the Activity / logbook."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.logbook import (
    LOGBOOK_ENTRY_ENTITY_ID,
    LOGBOOK_ENTRY_MESSAGE,
    LOGBOOK_ENTRY_NAME,
    LazyEventPartialState,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, EVENT_FAILED_LOGIN, TITLE


def describe(data: dict[str, Any]) -> str:
    """One readable line for a login_geo_failed_login event."""
    ip = data.get("ip")
    if data.get("local"):
        where = "the local network"
    else:
        place = ", ".join(p for p in (data.get("city"), data.get("country")) if p)
        iso = data.get("country_iso")
        where = f"{place} ({iso})" if place and iso else place or iso or "an unknown location"
    parts = [f"Failed login from {ip}, {where}"]
    if data.get("as_org"):
        isp = data["as_org"]
        if data.get("asn"):
            isp += f" (AS{data['asn']})"
        parts.append(isp)
    if data.get("allowed") is True:
        parts.append("allowed country")
    elif data.get("allowed") is False:
        parts.append("not on the allow-list")
    if data.get("banned"):
        parts.append("banned")
    return " · ".join(parts)


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[
        [str, str, Callable[[LazyEventPartialState], dict[str, Any]]], None
    ],
) -> None:
    """Describe the failed-login event."""

    @callback
    def _describe(event: LazyEventPartialState) -> dict[str, Any]:
        entity_id = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{_entry_id(hass)}_last_failed_login"
        )
        return {
            LOGBOOK_ENTRY_NAME: TITLE,
            LOGBOOK_ENTRY_MESSAGE: describe(event.data),
            LOGBOOK_ENTRY_ENTITY_ID: entity_id,
        }

    async_describe_event(DOMAIN, EVENT_FAILED_LOGIN, _describe)


def _entry_id(hass: HomeAssistant) -> str | None:
    entries = hass.config_entries.async_entries(DOMAIN)
    return entries[0].entry_id if entries else None
