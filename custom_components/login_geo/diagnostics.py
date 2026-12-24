"""Diagnostics: key and account ID redacted; no person names, coordinates or travel dates."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from . import LoginGeoConfigEntry
from .const import CONF_ACCOUNT_ID, CONF_LICENSE_KEY, OPT_PERSONS

TO_REDACT = {
    CONF_ACCOUNT_ID,
    CONF_LICENSE_KEY,
    OPT_PERSONS,
    "ip",
    "city",
    "region",
    "latitude",
    "longitude",
    "network",
    "url",
    "user_agent",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: LoginGeoConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for the config entry."""
    data = entry.runtime_data
    stats = data.stats
    return {
        "data": async_redact_data(dict(entry.data), TO_REDACT),
        "options": async_redact_data(dict(entry.options), TO_REDACT),
        "home_country": hass.config.country,
        "allowed_countries": [
            {"iso": e.iso, "source": e.source}
            for e in data.allowlist.entries(dt_util.utcnow())
        ],
        "stats": {
            "count": stats.count,
            "by_country": stats.by_country,
            "last": async_redact_data(stats.last.event_data(), TO_REDACT)
            if stats.last
            else None,
        },
        "quota": {
            "lookups_today": data.client.lookups_today,
            "quota_exhausted": data.client.quota_exhausted,
        },
        "log_fallback_active": data.watcher.fallback,
    }
