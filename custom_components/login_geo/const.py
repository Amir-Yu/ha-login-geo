"""Constants for Login Geo."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry

DOMAIN = "login_geo"
TITLE = "Login Geo"

CONF_ACCOUNT_ID = "account_id"
CONF_LICENSE_KEY = "license_key"

OPT_REPLACE_NOTIFICATION = "replace_notification"
OPT_DETAIL = "detail"
OPT_PERSONS = "persons"
OPT_USE_LOGIN_IPS = "use_login_ips"
OPT_TRIP_DAYS = "trip_days"
OPT_EXTRA_COUNTRIES = "extra_countries"
OPT_REACTION = "reaction"
OPT_STREET_MAP = "street_map"
OPT_BAN_AFTER = "ban_after"

DETAIL_CITY = "city"
DETAIL_COUNTRY = "country"
REACTION_NOTIFY = "notify"
REACTION_BAN = "ban"

DEFAULTS: dict[str, Any] = {
    OPT_REPLACE_NOTIFICATION: True,
    OPT_STREET_MAP: True,
    OPT_DETAIL: DETAIL_CITY,
    OPT_PERSONS: [],
    OPT_USE_LOGIN_IPS: False,
    OPT_TRIP_DAYS: 7,
    OPT_EXTRA_COUNTRIES: [],
    OPT_REACTION: REACTION_NOTIFY,
    OPT_BAN_AFTER: 3,
}

EVENT_FAILED_LOGIN = "login_geo_failed_login"
SIGNAL_UPDATED = "login_geo_updated"
NOTIFICATION_ID = "http-login"

DAILY_LIMIT = 1000
# Failed logins may not burn the whole daily quota in one burst.
LOOKUPS_PER_MINUTE = 20
# Keeps a rotating-address flood from filling ip_bans.yaml.
MAX_BANS_PER_HOUR = 50
BAN_WINDOW = timedelta(hours=1)
NOTIFY_DEBOUNCE = timedelta(seconds=5)
NON_LOGIN_CUTOFF = 900
CACHE_TTL = timedelta(hours=24)
DEDUP_WINDOW = timedelta(seconds=30)
LOGIN_IP_REFRESH = timedelta(hours=6)
PRUNE_INTERVAL = timedelta(hours=1)

BAN_LOGGER = "homeassistant.components.http.ban"


def get_option(entry: ConfigEntry, key: str) -> Any:
    """Return an option value, falling back to its default."""
    return entry.options.get(key, DEFAULTS[key])
