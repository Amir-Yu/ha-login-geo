"""Text of the enriched failed-login notification."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .processor import LoginReport

PROXY_HINT = (
    "This is a local or private address. If every failed login shows an address "
    "like this, Home Assistant is behind a reverse proxy and sees the proxy instead "
    "of the visitor: set `use_x_forwarded_for: true` and `trusted_proxies` under "
    "`http:` in configuration.yaml."
)
UNBAN_HINT = (
    "To unban it, remove this IP from `ip_bans.yaml` in your config folder and "
    "restart Home Assistant."
)


def format_notification(report: LoginReport) -> tuple[str, str]:
    """Return (title, markdown message)."""
    if report.local:
        title = "Failed login from local network"
    elif report.country_iso:
        title = f"Failed login from {report.country or report.country_iso} ({report.country_iso})"
    else:
        title = "Failed login from unknown location"

    lines = [f"**IP:** {report.ip}"]
    if report.attempts > 1:
        lines.append(f"**Attempts:** {report.attempts}")

    if report.local:
        lines.append(PROXY_HINT)
    elif report.country_iso:
        country = f"**Country:** {report.country} ({report.country_iso})"
        if report.continent:
            country += f", {report.continent}"
        lines.append(country)
        place = ", ".join(p for p in (report.city, report.region) if p)
        if place:
            if report.accuracy_km:
                place += f" (±{report.accuracy_km} km)"
            lines.append(f"**Place:** {place}")
        if report.registered_country and report.registered_country != report.country:
            lines.append(f"**Registered in:** {report.registered_country}")
        if report.network:
            lines.append(f"**Network:** {report.network}")
        if report.as_org or report.asn:
            isp = report.as_org or ""
            if report.asn:
                isp = f"{isp} (AS{report.asn})".strip()
            lines.append(f"**ISP / ASN:** {isp}")
        if report.allowed is True:
            lines.append("**Allowed country:** yes")
        elif report.allowed is False:
            allowed = ", ".join(report.allowed_countries) or "none"
            lines.append(f"**Allowed country:** no, not on the allow-list ({allowed})")
    if report.error:
        lines.append(f"**Geo lookup:** {report.error}")

    if report.url:
        lines.append(f"**Requested URL:** `{report.url}`")
    if report.user_agent:
        lines.append(f"**User agent:** `{report.user_agent}`")
    if report.banned:
        lines.append(f"**Banned by Login Geo.** {UNBAN_HINT}")

    links = []
    if report.latitude is not None and report.longitude is not None:
        links.append(
            f"[Map](https://www.openstreetmap.org/?mlat={report.latitude}"
            f"&mlon={report.longitude}&zoom=8)"
        )
    if not report.local:
        links.append(f"[More on this IP](https://www.abuseipdb.com/check/{report.ip})")
    if links:
        lines.append(" · ".join(links))
    return title, "\n\n".join(lines)
