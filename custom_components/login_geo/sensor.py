"""Login Geo sensors (spec 6.10)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import LoginGeoConfigEntry, LoginGeoData
from .const import DAILY_LIMIT, DOMAIN, SIGNAL_UPDATED, TITLE


@dataclass(frozen=True, kw_only=True)
class LoginGeoSensorDescription(SensorEntityDescription):
    """Describes a Login Geo sensor."""

    value_fn: Callable[[LoginGeoData], Any]
    attrs_fn: Callable[[LoginGeoData], dict[str, Any] | None] = lambda _: None


def _last_attrs(data: LoginGeoData) -> dict[str, Any] | None:
    last = data.stats.last
    if last is None:
        return None
    attrs = last.event_data()
    attrs["time"] = last.time.isoformat() if last.time else None
    attrs["attempts"] = last.attempts
    return attrs


SENSORS: tuple[LoginGeoSensorDescription, ...] = (
    LoginGeoSensorDescription(
        key="last_failed_login",
        translation_key="last_failed_login",
        icon="mdi:shield-alert",
        value_fn=lambda d: d.stats.last.ip if d.stats.last else None,
        attrs_fn=_last_attrs,
    ),
    LoginGeoSensorDescription(
        key="failed_logins",
        translation_key="failed_logins",
        icon="mdi:counter",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda d: d.stats.count,
        attrs_fn=lambda d: {"by_country": dict(d.stats.by_country)},
    ),
    LoginGeoSensorDescription(
        key="allowed_countries",
        translation_key="allowed_countries",
        icon="mdi:earth",
        value_fn=lambda d: len(d.allowlist.entries(dt_util.utcnow())),
        attrs_fn=lambda d: {
            "countries": [e.as_dict() for e in d.allowlist.entries(dt_util.utcnow())]
        },
    ),
    LoginGeoSensorDescription(
        key="maxmind_lookups_today",
        translation_key="maxmind_lookups_today",
        icon="mdi:web",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda d: d.client.lookups_today,
        attrs_fn=lambda d: {"limit": DAILY_LIMIT, "quota_exhausted": d.client.quota_exhausted},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LoginGeoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add sensors."""
    async_add_entities(LoginGeoSensor(entry, d) for d in SENSORS)


class LoginGeoSensor(SensorEntity):
    """A Login Geo sensor."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    entity_description: LoginGeoSensorDescription

    def __init__(self, entry: LoginGeoConfigEntry, description: LoginGeoSensorDescription) -> None:
        self.entity_description = description
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=TITLE,
            entry_type=DeviceEntryType.SERVICE,
            manufacturer="MaxMind GeoLite data",
        )

    async def async_added_to_hass(self) -> None:
        """Listen for updates."""
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_UPDATED, self._on_update)
        )

    @callback
    def _on_update(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> Any:
        """Current value."""
        return self.entity_description.value_fn(self._entry.runtime_data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Extra attributes."""
        return self.entity_description.attrs_fn(self._entry.runtime_data)
