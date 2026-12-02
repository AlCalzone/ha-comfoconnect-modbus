"""Support for Zehnder ComfoConnect PRO switches."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, override

from comfoconnect_pro_modbus import AlarmCode, Controls

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ComfoConnectProConfigEntry
from .entity import ComfoConnectProEntity, ComfoConnectProEntityDescription

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class ComfoConnectProSwitchDescription(
    SwitchEntityDescription, ComfoConnectProEntityDescription
):
    """Describe a ComfoConnect PRO switch."""

    component: str = "controls"
    value_fn: Callable[[Controls], bool | None]
    write_fn: Callable[[Controls, bool], Awaitable[None]]
    # `missing_alarm` is the alarm the unit raises once the hardware behind the
    # switch is no longer detected
    missing_alarm: AlarmCode


SWITCH_DESCRIPTIONS: tuple[ComfoConnectProSwitchDescription, ...] = (
    ComfoConnectProSwitchDescription(
        key="comfocool",
        translation_key="comfocool",
        entity_category=EntityCategory.CONFIG,
        # Disable by default because the coil reads on without a ComfoCool fitted.
        # The gateway can't tell whether one is fitted.
        entity_registry_enabled_default=False,
        value_fn=lambda controls: controls.comfocool,
        write_fn=lambda controls, on: controls.async_write_comfocool(on),
        missing_alarm=AlarmCode.PRESENT_CCOOL_ERR,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComfoConnectProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the ComfoConnect PRO switch platform."""
    async_add_entities(
        ComfoConnectProSwitch(entry.runtime_data, description)
        for description in SWITCH_DESCRIPTIONS
    )


class ComfoConnectProSwitch(ComfoConnectProEntity, SwitchEntity):
    """Defines a ComfoConnect PRO switch."""

    entity_description: ComfoConnectProSwitchDescription

    @property
    @override
    def available(self) -> bool:
        """Return False while the unit reports the hardware as no longer detected."""
        if not super().available:
            return False
        # The alarm check must use a fresh status read
        return (
            "status" not in self.coordinator.data.failed
            and self.entity_description.missing_alarm
            not in self.coordinator.device.status.active_alarms
        )

    @property
    @override
    def is_on(self) -> bool | None:
        """Return the state of the switch."""
        return self.entity_description.value_fn(self.coordinator.device.controls)

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the switch on."""
        await self._async_write(
            self.entity_description.write_fn(self.coordinator.device.controls, True)
        )

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the switch off."""
        await self._async_write(
            self.entity_description.write_fn(self.coordinator.device.controls, False)
        )
