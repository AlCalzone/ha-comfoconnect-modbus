"""Support for Zehnder ComfoConnect PRO binary sensors."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import override

from comfoconnect_pro_modbus import Status

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import ComfoConnectProConfigEntry
from .entity import ComfoConnectProEntity, ComfoConnectProEntityDescription

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class ComfoConnectProBinarySensorDescription(
    BinarySensorEntityDescription, ComfoConnectProEntityDescription
):
    """Describe a ComfoConnect PRO binary sensor."""

    value_fn: Callable[[Status], bool | None]


BINARY_SENSOR_DESCRIPTIONS: tuple[ComfoConnectProBinarySensorDescription, ...] = (
    ComfoConnectProBinarySensorDescription(
        key="error",
        translation_key="error",
        component="status",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda status: status.error_flag,
    ),
    ComfoConnectProBinarySensorDescription(
        key="filter_dirty",
        translation_key="filter_dirty",
        component="status",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda status: status.filter_dirty,
    ),
    ComfoConnectProBinarySensorDescription(
        key="standby",
        translation_key="standby",
        component="status",
        value_fn=lambda status: status.standby,
    ),
)

# The binary sensors in `OPTIONAL_BINARY_SENSOR_DESCRIPTIONS` are added the first
# time they read on. Later setups add them right away, because a fitted ComfoHood
# reads off while it is idle. The gateway can't tell whether one is fitted.
OPTIONAL_BINARY_SENSOR_DESCRIPTIONS: tuple[
    ComfoConnectProBinarySensorDescription, ...
] = (
    ComfoConnectProBinarySensorDescription(
        key="comfohood",
        translation_key="comfohood",
        component="status",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=lambda status: status.comfohood,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComfoConnectProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the ComfoConnect PRO binary sensor platform."""
    coordinator = entry.runtime_data
    entity_registry = er.async_get(hass)
    added: set[str] = set()
    async_add_entities(
        ComfoConnectProBinarySensor(coordinator, description)
        for description in BINARY_SENSOR_DESCRIPTIONS
    )

    @callback
    def _async_known(description: ComfoConnectProBinarySensorDescription) -> bool:
        """Return whether an earlier setup added the binary sensor."""
        return (
            entity_registry.async_get_entity_id(
                BINARY_SENSOR_DOMAIN, DOMAIN, f"{entry.entry_id}_{description.key}"
            )
            is not None
        )

    @callback
    def _async_add_optional_binary_sensors() -> None:
        """Add an optional binary sensor the first time it reads on."""
        new = [
            description
            for description in OPTIONAL_BINARY_SENSOR_DESCRIPTIONS
            if description.key not in added
            and (
                description.value_fn(coordinator.device.status)
                or _async_known(description)
            )
        ]
        if not new:
            return
        added.update(description.key for description in new)
        async_add_entities(
            ComfoConnectProBinarySensor(coordinator, description) for description in new
        )

    _async_add_optional_binary_sensors()
    entry.async_on_unload(
        coordinator.async_add_listener(_async_add_optional_binary_sensors)
    )


class ComfoConnectProBinarySensor(ComfoConnectProEntity, BinarySensorEntity):
    """Defines a ComfoConnect PRO binary sensor."""

    entity_description: ComfoConnectProBinarySensorDescription

    @property
    @override
    def is_on(self) -> bool | None:
        """Return the state of the binary sensor."""
        return self.entity_description.value_fn(self.coordinator.device.status)
