"""Text of the enriched failed-login notification."""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .processor import LoginReport

PROXY_HINT = (
    "This is a local or private address. If every failed login shows an address "
    "like this, Home Assistant is behind a reverse proxy and sees the proxy instead "
    "of the visitor: set <code>use_x_forwarded_for: true</code> and "
    "<code>trusted_proxies</code> under <code>http:</code> in configuration.yaml."
)
UNBAN_HINT = (
    "To unban it, remove this IP from <code>ip_bans.yaml</code> in your config folder and "
    "restart Home Assistant."
)


GREEN = "#4caf50"
RED = "#ef5350"
AMBER = "#ffa726"


def _flag(iso: str | None) -> str:
    """Country flag emoji for an ISO alpha-2 code (empty when it isn't one)."""
    if iso and len(iso) == 2 and iso.isascii() and iso.isalpha():
        return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in iso.upper()) + " "
    return ""


def _row(icon: str, label: str, value: str) -> str:
    return f"<tr><td>{icon}&nbsp;<b>{label}</b></td><td>{value}</td></tr>"


def _code(text: str) -> str:
    return f"<code>{escape(text)}</code>"


def format_notification(report: LoginReport, map_uri: str | None = None) -> tuple[str, str]:
    """Return (title, message).

    The message is HTML inside markdown: Home Assistant's notification renderer
    strips style/class attributes, so layout comes from a table, colour from
    <font color>, and the map from a data-URI image. Every value that comes from
    the request or the geo service is escaped.
    """
    if report.local:
        title = "Failed login from local network"
    elif report.country_iso:
        title = f"Failed login from {report.country or report.country_iso} ({report.country_iso})"
    else:
        title = "Failed login from unknown location"

    blocks: list[str] = []
    if map_uri:
        blocks.append(
            f'<img src="{map_uri}" alt="Map of the approximate location" width="100%">'
        )

    if not report.local and report.allowed is True:
        blocks.append(f'<font color="{GREEN}"><b>✅ Allowed country</b></font>')
    elif not report.local and report.allowed is False:
        blocks.append(f'<font color="{RED}"><b>🚫 Not on the allow-list</b></font>')

    rows = [_row("🌐", "IP", _code(report.ip))]
    if report.attempts > 1:
        rows.append(_row("🔁", "Attempts", f"<mark>&nbsp;{report.attempts}&nbsp;</mark>"))

    hint = None
    if report.local:
        hint = PROXY_HINT
    elif report.country_iso:
        country = f"{_flag(report.country_iso)}{escape(report.country or '')} ({escape(report.country_iso)})"
        if report.continent:
            country += f", {escape(report.continent)}"
        rows.append(_row("🏳️", "Country", country))
        place = ", ".join(dict.fromkeys(p for p in (report.city, report.region) if p))
        if place:
            place = escape(place)
            if report.accuracy_km:
                place += f" <small>(±{report.accuracy_km} km)</small>"
            rows.append(_row("📍", "Place", place))
        if report.registered_country and report.registered_country != report.country:
            rows.append(_row("🏛️", "Registered in", escape(report.registered_country)))
        if report.network:
            rows.append(_row("🛰️", "Network", _code(report.network)))
        if report.as_org or report.asn:
            isp = escape(report.as_org or "")
            if report.asn:
                isp = f"{isp} <small>(AS{report.asn})</small>".strip()
            rows.append(_row("🏢", "ISP", isp))
        if report.allowed is False:
            allowed = ", ".join(report.allowed_countries) or "none"
            rows.append(_row("🗺️", "Allowed", escape(allowed)))
    if report.error:
        rows.append(_row("⚠️", "Geo lookup", f'<font color="{AMBER}">{escape(report.error)}</font>'))
    if report.url:
        rows.append(_row("🔗", "URL", _code(report.url)))
    if report.user_agent:
        rows.append(_row("🖥️", "Client", _code(report.user_agent)))
    blocks.append(f"<table>{''.join(rows)}</table>")

    if hint:
        blocks.append(f"<small>{hint}</small>")
    if report.banned:
        blocks.append(f'<font color="{RED}"><b>⛔ Banned by Login Geo.</b></font> <small>{UNBAN_HINT}</small>')

    links = []
    if report.latitude is not None and report.longitude is not None:
        links.append(
            f'<a href="https://www.openstreetmap.org/?mlat={report.latitude}'
            f'&mlon={report.longitude}&zoom=8">Street map</a>'
        )
    if not report.local:
        links.append(f'<a href="https://www.abuseipdb.com/check/{escape(report.ip)}">More on this IP</a>')
    if links:
        blocks.append(" · ".join(links))
    return title, "\n\n".join(blocks)
