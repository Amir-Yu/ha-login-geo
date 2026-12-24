"""Login Geo: GeoIP enrichment for Home Assistant failed logins."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .allowlist import AllowList
from .const import CONF_ACCOUNT_ID, CONF_LICENSE_KEY, DOMAIN
from .geo_offline import CountryLocator, async_get_locator
from .log_watch import FailedLoginWatcher
from .maxmind import MaxMindClient
from .processor import LoginProcessor, Stats
from .services import async_setup_services

PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class LoginGeoData:
    """Runtime objects for one config entry."""

    client: MaxMindClient
    locator: CountryLocator
    allowlist: AllowList
    processor: LoginProcessor
    watcher: FailedLoginWatcher

    @property
    def stats(self) -> Stats:
        """Counters (owned by the processor)."""
        return self.processor.stats


type LoginGeoConfigEntry = ConfigEntry[LoginGeoData]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register services."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: LoginGeoConfigEntry) -> bool:
    """Set up Login Geo from a config entry."""

    @callback
    def _reauth() -> None:
        entry.async_start_reauth(hass)

    client = MaxMindClient(
        async_get_clientsession(hass),
        entry.data[CONF_ACCOUNT_ID],
        entry.data[CONF_LICENSE_KEY],
        on_auth_error=_reauth,
    )
    locator = await async_get_locator(hass)
    allowlist = AllowList(hass, entry, locator, client)
    await allowlist.async_load()
    processor = LoginProcessor(hass, entry, client, allowlist)
    await processor.async_load()
    watcher = FailedLoginWatcher(hass, processor.handle, processor.on_repeat)

    entry.runtime_data = LoginGeoData(client, locator, allowlist, processor, watcher)

    await allowlist.async_start()
    watcher.start()
    processor.check_ban_issue()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LoginGeoConfigEntry) -> bool:
    """Unload a config entry."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    data = entry.runtime_data
    data.watcher.stop()
    data.processor.stop()
    data.allowlist.async_stop()
    await data.allowlist.async_save()
    await data.processor.async_save()
    return True
