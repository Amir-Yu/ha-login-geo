"""Login Geo services (spec 6.11)."""

from __future__ import annotations

from ipaddress import ip_address

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service

from .const import DOMAIN, OPT_DETAIL, get_option

SERVICE_LOOKUP_IP = "lookup_ip"
SERVICE_REFRESH = "refresh_allowed_countries"


def _entry(hass: HomeAssistant):
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_loaded"
        )
    return entries[0]


def async_setup_services(hass: HomeAssistant) -> None:
    """Register services."""

    async def lookup_ip(call: ServiceCall) -> ServiceResponse:
        ip = call.data["ip"].strip()
        try:
            ip_address(ip)
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_ip",
                translation_placeholders={"ip": ip},
            ) from err
        entry = _entry(hass)
        result = await entry.runtime_data.client.lookup(
            ip, detail=get_option(entry, OPT_DETAIL), purpose="other"
        )
        return result.to_dict()

    async def refresh(call: ServiceCall) -> None:
        await _entry(hass).runtime_data.allowlist.refresh()

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_LOOKUP_IP,
        lookup_ip,
        schema=vol.Schema({vol.Required("ip"): cv.string}),
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(hass, DOMAIN, SERVICE_REFRESH, refresh)
