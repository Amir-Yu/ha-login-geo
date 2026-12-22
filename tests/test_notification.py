"""Notification text tests."""

from __future__ import annotations

from custom_components.login_geo.notification import format_notification
from custom_components.login_geo.processor import LoginReport


def _city() -> LoginReport:
    return LoginReport(
        ip="147.234.101.244", country="Israel", country_iso="IL", continent="Asia",
        region="Tel Aviv", city="Tel Aviv", accuracy_km=20, latitude=32.08,
        longitude=34.78, network="147.234.0.0/16", asn=8551,
        as_org="Bezeq International Ltd.", registered_country="Israel",
        url="/auth/token", user_agent="curl/8.0", allowed=True, allowed_countries=["IL"],
    )


def test_format_city_detail() -> None:
    title, msg = format_notification(_city())
    assert title == "Failed login from Israel (IL)"
    assert "Tel Aviv" in msg and "±20 km" in msg
    assert "AS8551" in msg and "Bezeq" in msg
    assert "147.234.0.0/16" in msg
    assert "openstreetmap.org/?mlat=32.08&mlon=34.78" in msg
    assert "abuseipdb.com/check/147.234.101.244" in msg
    assert "/auth/token" in msg and "curl/8.0" in msg
    assert "Allowed country" in msg
    assert "<table>" in msg and "🇮🇱" in msg


def test_format_country_only_omits_city_and_isp() -> None:
    r = LoginReport(ip="5.255.255.5", country="Russia", country_iso="RU",
                    continent="Europe", allowed=False, allowed_countries=["IL"])
    title, msg = format_notification(r)
    assert title == "Failed login from Russia (RU)"
    assert "Place" not in msg and "ISP" not in msg and "openstreetmap" not in msg
    assert "Not on the allow-list" in msg and "IL" in msg


def test_format_unknown_location() -> None:
    title, msg = format_notification(LoginReport(ip="8.8.8.8", error="quota_exhausted"))
    assert title == "Failed login from unknown location"
    assert "quota_exhausted" in msg


def test_map_embedded_inline_without_external_image() -> None:
    uri = "data:image/svg+xml;base64,AAAA"
    _, msg = format_notification(_city(), uri)
    assert f'<img src="{uri}"' in msg
    _, plain = format_notification(_city())
    assert "<img" not in plain


def test_untrusted_fields_are_escaped() -> None:
    r = _city()
    r.user_agent = "<script>alert(1)</script>"
    r.url = "/x?<b>"
    _, msg = format_notification(r)
    assert "<script>" not in msg and "&lt;script&gt;" in msg
    assert "<b>" not in msg.split("/x?")[1].split("</code>")[0]
