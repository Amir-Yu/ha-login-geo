"""Dynamic country allow-list (spec 6.5)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_LATITUDE, ATTR_LONGITUDE, EVENT_STATE_CHANGED
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    DETAIL_COUNTRY,
    DOMAIN,
    LOGIN_IP_REFRESH,
    OPT_EXTRA_COUNTRIES,
    OPT_PERSONS,
    OPT_TRIP_DAYS,
    OPT_USE_LOGIN_IPS,
    PRUNE_INTERVAL,
    SIGNAL_UPDATED,
    get_option,
)
from .geo_offline import CountryLocator
from .ha_compat import login_ips
from .maxmind import MaxMindClient

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = f"{DOMAIN}.allowlist"
STORAGE_VERSION = 1
SAVE_DELAY = 10


@dataclass
class AllowEntry:
    """One allowed country."""

    iso: str
    source: str  # home | manual | person | login_ip
    who: str | None
    last_seen: datetime | None
    expires: datetime | None  # None = never

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly dict (for sensor attributes)."""
        return {
            "iso": self.iso,
            "source": self.source,
            "who": self.who,
            "last_seen": self.last_seen.isoformat() if self.last_seen else None,
            "expires": self.expires.isoformat() if self.expires else None,
        }


class AllowList:
    """Countries where the household is, or recently was."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        locator: CountryLocator,
        client: MaxMindClient,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.locator = locator
        self.client = client
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        # iso -> {"source", "who", "last_seen": datetime}
        self._seen: dict[str, dict[str, Any]] = {}
        # person entity_id -> iso where they are right now
        self._present: dict[str, str] = {}
        self._unsubs: list[CALLBACK_TYPE] = []
        self._last_isos: list[str] = []

    # ---- options -------------------------------------------------------
    @property
    def _trip(self) -> timedelta:
        return timedelta(days=int(get_option(self.entry, OPT_TRIP_DAYS)))

    def _tracked(self, entity_id: str) -> bool:
        persons = get_option(self.entry, OPT_PERSONS)
        if persons:
            return entity_id in persons
        return entity_id.startswith("person.")

    # ---- storage -------------------------------------------------------
    async def async_load(self) -> None:
        """Load stored entries."""
        data = await self._store.async_load() or {}
        for iso, item in (data.get("seen") or {}).items():
            last_seen = dt_util.parse_datetime(item.get("last_seen") or "")
            if last_seen is None:
                continue
            self._seen[iso] = {
                "source": item.get("source", "person"),
                "who": item.get("who"),
                "last_seen": last_seen,
            }

    def _data(self) -> dict[str, Any]:
        return {
            "seen": {
                iso: {
                    "source": v["source"],
                    "who": v["who"],
                    "last_seen": v["last_seen"].isoformat(),
                }
                for iso, v in self._seen.items()
            }
        }

    async def async_save(self) -> None:
        """Save now."""
        await self._store.async_save(self._data())

    # ---- lifecycle -----------------------------------------------------
    async def async_start(self) -> None:
        """Initial refresh and start tracking."""
        await self.refresh()
        self._unsubs.append(
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED, self._on_state_changed, self._event_filter
            )
        )
        self._unsubs.append(
            async_track_time_interval(self.hass, self._on_prune, PRUNE_INTERVAL)
        )
        if get_option(self.entry, OPT_USE_LOGIN_IPS):
            self._unsubs.append(
                async_track_time_interval(
                    self.hass, self._on_login_ip_refresh, LOGIN_IP_REFRESH
                )
            )

    @callback
    def async_stop(self) -> None:
        """Stop tracking and schedule a final save."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._store.async_delay_save(self._data, 0)

    # ---- sources -------------------------------------------------------
    def mark_seen(self, iso: str, source: str, who: str | None, now: datetime) -> None:
        """Record that a country was seen now."""
        self._seen[iso] = {"source": source, "who": who, "last_seen": now}

    def _country_of(self, state: State | None) -> str | None:
        if state is None:
            return None
        lat = state.attributes.get(ATTR_LATITUDE)
        lon = state.attributes.get(ATTR_LONGITUDE)
        if lat is None or lon is None:
            return None
        try:
            return self.locator.country_at(float(lat), float(lon))
        except (TypeError, ValueError):
            return None

    def _update_person(
        self, entity_id: str, state: State | None, now: datetime
    ) -> None:
        previous = self._present.pop(entity_id, None)
        if previous is not None:
            # They were there until now.
            self.mark_seen(previous, "person", entity_id, now)
        iso = self._country_of(state)
        if iso is not None:
            self._present[entity_id] = iso
            self.mark_seen(iso, "person", entity_id, now)

    async def refresh(self) -> None:
        """Rebuild from all sources."""
        now = dt_util.utcnow()
        self._check_home_country()
        for state in self.hass.states.async_all("person"):
            if self._tracked(state.entity_id):
                self._update_person(state.entity_id, state, now)
        if get_option(self.entry, OPT_USE_LOGIN_IPS):
            await self._refresh_login_ips(now)
        self._prune(now)
        self._changed()

    async def _refresh_login_ips(self, now: datetime) -> None:
        trip = self._trip
        if trip <= timedelta(0):
            return
        for ip in sorted(await login_ips(self.hass, trip)):
            result = await self.client.lookup(
                ip, detail=DETAIL_COUNTRY, purpose="other"
            )
            if result.country_iso:
                current = self._seen.get(result.country_iso)
                if current is None or current["source"] == "login_ip":
                    self.mark_seen(result.country_iso, "login_ip", None, now)
                else:
                    current["last_seen"] = max(current["last_seen"], now)

    def _check_home_country(self) -> None:
        if self.hass.config.country:
            ir.async_delete_issue(self.hass, DOMAIN, "home_country_missing")
        else:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                "home_country_missing",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="home_country_missing",
            )

    # ---- callbacks -----------------------------------------------------
    @callback
    def _event_filter(self, data: EventStateChangedData) -> bool:
        return self._tracked(data["entity_id"])

    @callback
    def _on_state_changed(self, event: Event[EventStateChangedData]) -> None:
        now = dt_util.utcnow()
        self._update_person(event.data["entity_id"], event.data["new_state"], now)
        self._changed()

    @callback
    def _on_prune(self, _now: datetime) -> None:
        now = dt_util.utcnow()
        for entity_id, iso in self._present.items():
            self.mark_seen(iso, "person", entity_id, now)
        self._prune(now)
        self._changed()

    async def _on_login_ip_refresh(self, _now: datetime) -> None:
        await self._refresh_login_ips(dt_util.utcnow())
        self._changed()

    # ---- queries -------------------------------------------------------
    def _live(self, iso: str, last_seen: datetime, now: datetime) -> bool:
        if iso in self._present.values():
            return True
        return now - last_seen <= self._trip

    def _prune(self, now: datetime) -> None:
        for iso in [
            i for i, v in self._seen.items() if not self._live(i, v["last_seen"], now)
        ]:
            del self._seen[iso]

    def entries(self, now: datetime) -> list[AllowEntry]:
        """Unexpired entries: home first, then manual, then seen countries."""
        out: list[AllowEntry] = []
        isos: set[str] = set()
        home = self.hass.config.country
        if home:
            out.append(AllowEntry(home, "home", None, None, None))
            isos.add(home)
        for iso in get_option(self.entry, OPT_EXTRA_COUNTRIES):
            if iso not in isos:
                out.append(AllowEntry(iso, "manual", None, None, None))
                isos.add(iso)
        for iso, v in sorted(self._seen.items()):
            if iso in isos or not self._live(iso, v["last_seen"], now):
                continue
            out.append(
                AllowEntry(
                    iso,
                    v["source"],
                    v["who"],
                    v["last_seen"],
                    v["last_seen"] + self._trip,
                )
            )
            isos.add(iso)
        return out

    def has_anchor(self) -> bool:
        """True when the list is grounded in where the household really is.

        Without a home country, manual countries or a person with a GPS fix,
        every country would look foreign, so Login Geo must not ban.
        """
        return bool(
            self.hass.config.country
            or get_option(self.entry, OPT_EXTRA_COUNTRIES)
            or self._present
        )

    def iso_list(self, now: datetime) -> list[str]:
        """Allowed ISO codes."""
        return [e.iso for e in self.entries(now)]

    def is_allowed(self, iso: str | None, now: datetime) -> bool | None:
        """True/False, or None when the country is unknown."""
        if iso is None:
            return None
        return iso in self.iso_list(now)

    @callback
    def _changed(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY)
        isos = self.iso_list(dt_util.utcnow())
        if isos != self._last_isos:
            self._last_isos = isos
            async_dispatcher_send(self.hass, SIGNAL_UPDATED)
