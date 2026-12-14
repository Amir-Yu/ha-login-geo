"""Catch Home Assistant failed logins (spec 6.3).

Main path: a logging handler on homeassistant.components.http.ban, whose warning
carries the IP, requested URL and user agent. Fallback path: HA's own
`http-login` persistent notification, used when the log text stops matching or
when the user's logger config hides that warning.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components import persistent_notification
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .const import BAN_LOGGER, DEDUP_WINDOW, NOTIFICATION_ID
from .maxmind import normalize_ip

_LOGGER = logging.getLogger(__name__)

MARKER = "invalid authentication"
OWN_TITLE_PREFIX = "Failed login from"
URL_MARK = " Requested URL: '"
UA_MARK = "'. ("
NOTE_MARK = " See the log for details."
MAX_TEXT = 200
_HEAD = re.compile(
    r"invalid authentication from (?P<host>.*) \((?P<ip>[0-9A-Fa-f:.]+)\)\.$"
)
_UNSAFE = re.compile(r"[\x00-\x1f\x7f`]")


def _clean(text: str | None) -> str | None:
    """Make attacker-controlled text safe to show: no control chars or backticks, capped."""
    if text is None or text == "None":
        return None
    text = _UNSAFE.sub(" ", text).strip()
    return text[:MAX_TEXT] or None


@dataclass
class FailedLogin:
    """One failed login."""

    ip: str
    host: str | None = None
    url: str | None = None
    user_agent: str | None = None
    source: str = "log"  # log | notification
    suspicious: bool = False  # reverse-DNS name looked crafted: never ban


def parse_login_line(msg: str, source: str = "log") -> FailedLogin | None:
    """Parse HA's failed-login text, or return None.

    HA writes: `... from {reverse-DNS name} ({ip}). Requested URL: '{url}'. ({ua})`.
    The URL cannot contain spaces and the reverse-DNS name comes first, so the
    IP is the last `(ip).` before the first " Requested URL: '". Anything after
    that (URL, user agent) is attacker-controlled and never parsed for the IP.
    """
    url = ua = None
    if (idx := msg.find(URL_MARK)) >= 0:
        head, tail = msg[:idx], msg[idx + len(URL_MARK) :]
        url, sep, rest = tail.partition(UA_MARK)
        if sep:
            ua = rest[:-1] if rest.endswith(")") else rest
    elif (idx := msg.find(NOTE_MARK)) >= 0:
        head = msg[:idx]
    else:
        head = msg.rstrip()
    match = _HEAD.search(head)
    if match is None:
        return None
    ip = normalize_ip(match.group("ip"))
    host = match.group("host")
    return FailedLogin(
        ip=ip,
        host=None if normalize_ip(host) == ip else _clean(host),
        url=_clean(url),
        user_agent=_clean(ua),
        source=source,
        suspicious=bool(re.search(r"[\s()]", host)),
    )


class _Handler(logging.Handler):
    def __init__(self, watcher: FailedLoginWatcher) -> None:
        super().__init__(logging.WARNING)
        self._watcher = watcher

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            return
        if MARKER not in msg:
            return
        try:
            self._watcher.hass.loop.call_soon_threadsafe(
                self._watcher.on_log_message, msg
            )
        except RuntimeError:
            # Event loop closed (shutdown): never raise into HA's logging call.
            return


class FailedLoginWatcher:
    """Turn HA's failed-login signals into on_new / on_repeat calls."""

    def __init__(
        self,
        hass: HomeAssistant,
        on_new: Callable[[FailedLogin], Awaitable[None]],
        on_repeat: Callable[[str], None],
    ) -> None:
        self.hass = hass
        self._on_new = on_new
        self._on_repeat = on_repeat
        self._handler = _Handler(self)
        self._unsub_notifications: CALLBACK_TYPE | None = None
        self._recent: dict[str, datetime] = {}
        self.fallback = False

    def start(self) -> None:
        """Attach the log handler and the notification listener."""
        logging.getLogger(BAN_LOGGER).addHandler(self._handler)
        self._unsub_notifications = persistent_notification.async_register_callback(
            self.hass, self._on_notifications
        )

    def stop(self) -> None:
        """Detach everything."""
        logging.getLogger(BAN_LOGGER).removeHandler(self._handler)
        if self._unsub_notifications is not None:
            self._unsub_notifications()
            self._unsub_notifications = None

    @property
    def _log_active(self) -> bool:
        return not self.fallback and logging.getLogger(BAN_LOGGER).isEnabledFor(
            logging.WARNING
        )

    @callback
    def on_log_message(self, msg: str) -> None:
        """Handle a failed-login log line (event loop)."""
        if self._unsub_notifications is None:
            return
        failed = parse_login_line(msg)
        if failed is None:
            if not self.fallback:
                self.fallback = True
                _LOGGER.warning(
                    "Login Geo: Home Assistant's failed-login log format changed; "
                    "using the login notification instead (less detail). Message was: %s",
                    msg,
                )
            return
        if self.fallback:
            return
        self._dispatch(failed)

    @callback
    def _on_notifications(
        self,
        update_type: persistent_notification.UpdateType,
        notifications: dict[str, persistent_notification.Notification],
    ) -> None:
        if self._log_active:
            return
        if update_type not in (
            persistent_notification.UpdateType.ADDED,
            persistent_notification.UpdateType.UPDATED,
        ):
            return
        note = notifications.get(NOTIFICATION_ID)
        if note is None or (note.get("title") or "").startswith(OWN_TITLE_PREFIX):
            return
        failed = parse_login_line(note.get("message") or "", source="notification")
        if failed is not None:
            self._dispatch(failed)

    @callback
    def _dispatch(self, failed: FailedLogin) -> None:
        now = dt_util.utcnow()
        self._recent = {
            ip: t for ip, t in self._recent.items() if now - t < DEDUP_WINDOW
        }
        if failed.ip in self._recent:
            self._on_repeat(failed.ip)
            return
        self._recent[failed.ip] = now
        self.hass.async_create_task(self._on_new(failed), eager_start=True)
