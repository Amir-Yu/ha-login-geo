"""Handle one failed login: lookup, decide, ban, event, notification (spec 6.7)."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field, fields
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .allowlist import AllowList
from .const import (
    BAN_WINDOW,
    DOMAIN,
    EVENT_FAILED_LOGIN,
    MAX_BANS_PER_HOUR,
    NOTIFICATION_ID,
    NOTIFY_DEBOUNCE,
    OPT_BAN_AFTER,
    OPT_DETAIL,
    OPT_REACTION,
    OPT_REPLACE_NOTIFICATION,
    OPT_STREET_MAP,
    REACTION_BAN,
    SIGNAL_UPDATED,
    get_option,
)
from .ha_compat import (
    ban_ip,
    ban_manager_available,
    is_banned,
    login_ips,
    protected_ips_known,
)
from .geo_offline import async_get_locator
from .log_watch import FailedLogin, clean_url
from .map_render import render_map_svg, svg_data_uri
from .tile_map import TileMapper
from .maxmind import GeoResult, MaxMindClient, is_local_ip

_LOGGER = logging.getLogger(__name__)

STATS_KEY = f"{DOMAIN}.stats"
EVENT_GEO_KEYS = (
    "ip", "local", "country", "country_iso", "continent", "region", "city",
    "accuracy_km", "latitude", "longitude", "network", "asn", "as_org",
    "registered_country",
)  # fmt: skip


@dataclass
class LoginReport(GeoResult):
    """A GeoResult plus what Login Geo decided about the attempt."""

    url: str | None = None
    user_agent: str | None = None
    allowed: bool | None = None
    allowed_countries: list[str] = field(default_factory=list)
    banned: bool = False
    time: datetime | None = None
    attempts: int = 1
    verified: bool = False  # IP came from the request itself

    def event_data(self) -> dict[str, Any]:
        """Exactly the spec 6.9 event fields."""
        data = {key: getattr(self, key) for key in EVENT_GEO_KEYS}
        data.update(
            url=self.url,
            user_agent=self.user_agent,
            allowed=self.allowed,
            allowed_countries=list(self.allowed_countries),
            banned=self.banned,
            lookup_error=self.error,
        )
        return data

    def as_store(self) -> dict[str, Any]:
        """Serialisable form."""
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        data["time"] = self.time.isoformat() if self.time else None
        return data

    @classmethod
    def from_store(cls, data: dict[str, Any]) -> LoginReport:
        """Inverse of as_store (ignores unknown keys)."""
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in known}
        values["url"] = clean_url(values.get("url"))
        values["time"] = (
            dt_util.parse_datetime(values["time"]) if values.get("time") else None
        )
        return cls(**values)


@dataclass
class Stats:
    """Counters kept across restarts."""

    count: int = 0
    by_country: dict[str, int] = field(default_factory=dict)
    last: LoginReport | None = None


def should_ban(
    report: LoginReport,
    reaction: str,
    protected_ips: set[str],
    protected_known: bool,
    already_banned: bool,
) -> bool:
    """Spec 6.7 step 4 plus the guardrails of 9a-2."""
    return (
        reaction == REACTION_BAN
        and report.allowed is False
        and not report.local
        and protected_known
        and report.ip not in protected_ips
        and not already_banned
    )


def _country_key(report: LoginReport) -> str:
    if report.local:
        return "local"
    return report.country_iso or "unknown"


class LoginProcessor:
    """Glue between the watcher and everything a failed login triggers."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: MaxMindClient,
        allowlist: AllowList,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.client = client
        self.allowlist = allowlist
        self.stats = Stats()
        self._store: Store[dict[str, Any]] = Store(hass, 1, STATS_KEY)
        self._recent: dict[str, LoginReport] = {}
        self._maps: dict[tuple[float, float], str] = {}
        self._tiles = TileMapper(async_get_clientsession(hass), hass.async_add_executor_job)
        self._failures: dict[str, deque[datetime]] = {}
        self._bans: deque[datetime] = deque()
        self._tasks: set[asyncio.Task] = set()
        self._posted: tuple[str, datetime] | None = None
        self._cancel_post = None

    # ---- stats storage -------------------------------------------------
    async def async_load(self) -> None:
        """Load counters."""
        data = await self._store.async_load() or {}
        last = data.get("last")
        self.stats = Stats(
            count=int(data.get("count", 0)),
            by_country=dict(data.get("by_country") or {}),
            last=LoginReport.from_store(last) if last else None,
        )

    def _data(self) -> dict[str, Any]:
        return {
            "count": self.stats.count,
            "by_country": self.stats.by_country,
            "last": self.stats.last.as_store() if self.stats.last else None,
        }

    async def async_save(self) -> None:
        """Save counters now."""
        await self._store.async_save(self._data())

    # ---- ban availability ----------------------------------------------
    @callback
    def check_ban_issue(self) -> bool:
        """Raise or clear the ban_unavailable repair. Returns availability."""
        wants_ban = get_option(self.entry, OPT_REACTION) == REACTION_BAN
        available = ban_manager_available(self.hass)
        if wants_ban and not available:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                "ban_unavailable",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="ban_unavailable",
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, "ban_unavailable")
        return available

    @callback
    def stop(self) -> None:
        """Drop pending work on unload."""
        if self._cancel_post is not None:
            self._cancel_post()
            self._cancel_post = None
        for task in list(self._tasks):
            task.cancel()

    # ---- main flow -----------------------------------------------------
    async def handle(self, failed: FailedLogin) -> LoginReport:
        """Process a new failed login. Never raises."""
        now = dt_util.utcnow()
        self._record_failure(failed.ip, now)
        try:
            report = await self._build(failed, now)
        except Exception:
            _LOGGER.exception(
                "Login Geo: processing the failed login from %s failed", failed.ip
            )
            report = LoginReport(
                ip=failed.ip,
                local=is_local_ip(failed.ip),
                error="internal_error",
                url=failed.url,
                user_agent=failed.user_agent,
                time=now,
            )
        self._check_quota_issue(report)
        self._recent[failed.ip] = report
        if len(self._recent) > 500:
            self._recent.pop(next(iter(self._recent)))
        await self._prepare_map(report)
        self._count(report)
        self.stats.last = report
        self.hass.bus.async_fire(EVENT_FAILED_LOGIN, report.event_data())
        self._notify(report)
        self._changed()
        return report

    async def _build(self, failed: FailedLogin, now: datetime) -> LoginReport:
        geo = await self.client.lookup(
            failed.ip, detail=get_option(self.entry, OPT_DETAIL), purpose="login"
        )
        allowed = (
            None
            if geo.local or geo.country_iso is None
            else self.allowlist.is_allowed(geo.country_iso, now)
        )
        report = LoginReport(
            **geo.to_dict(),
            url=failed.url,
            user_agent=failed.user_agent,
            allowed=allowed,
            allowed_countries=self.allowlist.iso_list(now),
            time=now,
            verified=failed.verified,
        )
        await self._maybe_ban(report)
        return report

    def _record_failure(self, ip: str, now: datetime) -> None:
        if len(self._failures) >= 1000:
            self._failures = {
                k: v for k, v in self._failures.items() if now - v[-1] < BAN_WINDOW
            }
            while len(self._failures) >= 1000:
                self._failures.pop(next(iter(self._failures)))
        times = self._failures.setdefault(ip, deque(maxlen=100))
        times.append(now)

    def _enough_failures(self, ip: str) -> bool:
        now = dt_util.utcnow()
        recent = sum(now - t < BAN_WINDOW for t in self._failures.get(ip, ()))
        return recent >= get_option(self.entry, OPT_BAN_AFTER)

    def _wants_ban(self, report: LoginReport) -> bool:
        return (
            get_option(self.entry, OPT_REACTION) == REACTION_BAN
            and report.allowed is False
            and not report.local
            and not report.banned
            and self._enough_failures(report.ip)
        )

    async def _maybe_ban(self, report: LoginReport) -> None:
        if not self._wants_ban(report):
            return
        if not report.verified:
            _LOGGER.warning(
                "Login Geo: not banning %s, the address was read from log text, "
                "not from the request",
                report.ip,
            )
        elif not self.allowlist.has_anchor():
            _LOGGER.warning(
                "Login Geo: not banning %s, the allow-list has no home country, "
                "manual country or located person yet",
                report.ip,
            )
        elif self.check_ban_issue():
            protected = await login_ips(self.hass, None)
            if not should_ban(
                report,
                REACTION_BAN,
                protected,
                protected_ips_known(self.hass),
                is_banned(self.hass, report.ip),
            ):
                return
            now = dt_util.utcnow()
            while self._bans and now - self._bans[0] >= timedelta(hours=1):
                self._bans.popleft()
            if len(self._bans) >= MAX_BANS_PER_HOUR:
                _LOGGER.warning(
                    "Login Geo: not banning %s, already banned %s addresses this hour",
                    report.ip,
                    MAX_BANS_PER_HOUR,
                )
                return
            self._bans.append(now)
            report.banned = await ban_ip(self.hass, report.ip)
            if report.banned:
                _LOGGER.warning(
                    "Login Geo banned %s (%s): failed logins from a country "
                    "that is not on the allow-list",
                    report.ip,
                    report.country_iso,
                )

    async def _ban_repeat(self, report: LoginReport) -> None:
        await self._maybe_ban(report)
        if report.banned:
            self._notify(report)
            self._changed()

    @callback
    def _check_quota_issue(self, report: LoginReport) -> None:
        if report.error == "quota_exhausted":
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                "quota_exhausted",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="quota_exhausted",
            )
        elif report.error is None and not report.local:
            ir.async_delete_issue(self.hass, DOMAIN, "quota_exhausted")

    @callback
    def on_repeat(self, ip: str) -> None:
        """Another attempt from an IP processed moments ago."""
        self._record_failure(ip, dt_util.utcnow())
        report = self._recent.get(ip)
        if report is None:
            report = LoginReport(ip=ip, local=is_local_ip(ip), time=dt_util.utcnow())
            self._recent[ip] = report
        report.attempts += 1
        self._count(report)
        # HA has just replaced the notification with its plain one again.
        self._renotify(report)
        self._changed()
        if self._wants_ban(report):
            task = self.hass.async_create_task(self._ban_repeat(report), eager_start=True)
            if not task.done():
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    # ---- helpers -------------------------------------------------------
    def _count(self, report: LoginReport) -> None:
        self.stats.count += 1
        key = _country_key(report)
        self.stats.by_country[key] = self.stats.by_country.get(key, 0) + 1

    async def _prepare_map(self, report: LoginReport) -> None:
        """Draw the offline map for a located report and cache it by position."""
        if report.latitude is None or report.longitude is None:
            return
        key = (report.latitude, report.longitude)
        if key in self._maps or not get_option(self.entry, OPT_REPLACE_NOTIFICATION):
            return
        uri = None
        if get_option(self.entry, OPT_STREET_MAP):
            uri = await self._tiles.render(
                report.latitude, report.longitude, report.accuracy_km
            )
        if uri is None:
            try:
                locator = await async_get_locator(self.hass)
                svg = await self.hass.async_add_executor_job(
                    render_map_svg,
                    locator,
                    report.latitude,
                    report.longitude,
                    report.country_iso,
                    report.accuracy_km,
                )
            except Exception:
                _LOGGER.exception("Login Geo: drawing the map for %s failed", report.ip)
                return
            uri = svg_data_uri(svg)
        if len(self._maps) >= 50:
            self._maps.pop(next(iter(self._maps)))
        self._maps[key] = uri

    def _renotify(self, report: LoginReport) -> None:
        """Repost at once, but send the (large) map at most once per debounce."""
        posted = self._posted
        if (
            posted is None
            or posted[0] != report.ip
            or dt_util.utcnow() - posted[1] >= NOTIFY_DEBOUNCE
        ):
            self._notify(report)
            return
        self._notify(report, with_map=False)
        if self._cancel_post is None:

            @callback
            def _post(_now: datetime) -> None:
                self._cancel_post = None
                self._notify(report)

            self._cancel_post = async_call_later(self.hass, NOTIFY_DEBOUNCE, _post)

    def _notify(self, report: LoginReport, with_map: bool = True) -> None:
        if not get_option(self.entry, OPT_REPLACE_NOTIFICATION):
            return
        from .notification import format_notification  # noqa: PLC0415

        map_uri = None
        if with_map:
            if self._cancel_post is not None:  # a delayed repost is now stale
                self._cancel_post()
                self._cancel_post = None
            map_uri = self._maps.get((report.latitude, report.longitude))
            self._posted = (report.ip, dt_util.utcnow())
        title, message = format_notification(report, map_uri)
        persistent_notification.async_create(self.hass, message, title, NOTIFICATION_ID)

    @callback
    def _changed(self) -> None:
        self._store.async_delay_save(self._data, 5)
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)
