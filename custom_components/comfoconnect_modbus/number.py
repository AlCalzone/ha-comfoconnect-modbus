"""Support for Zehnder ComfoConnect PRO numbers."""

from dataclasses import dataclass
import math
from typing import override

from comfoconnect_pro_modbus import (
    EXTERNAL_SETPOINT_MAX,
    EXTERNAL_SETPOINT_MIN,
    TemperatureProfileMode,
)

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
    RestoreNumber,
)
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import BOOST_DURATION_MAX, BOOST_DURATION_MIN, DOMAIN
from .coordinator import ComfoConnectProConfigEntry
from .entity import ComfoConnectProEntity, ComfoConnectProEntityDescription

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class ComfoConnectProNumberDescription(
    NumberEntityDescription, ComfoConnectProEntityDescription
):
    """Describe a ComfoConnect PRO number."""

    component: str = "controls"


EXTERNAL_SETPOINT_NUMBER = ComfoConnectProNumberDescription(
    key="external_setpoint",
    translation_key="external_setpoint",
    entity_category=EntityCategory.CONFIG,
    device_class=NumberDeviceClass.TEMPERATURE,
    native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    native_min_value=EXTERNAL_SETPOINT_MIN,
    native_max_value=EXTERNAL_SETPOINT_MAX,
    native_step=0.1,
    mode=NumberMode.BOX,
)

BOOST_DURATION_NUMBER = ComfoConnectProNumberDescription(
    key="boost_duration",
    translation_key="boost_duration",
    entity_category=EntityCategory.CONFIG,
    # The number has no duration device class, because the frontend can
    # show a duration in hours and round 1800 s to 0 h
    native_unit_of_measurement=UnitOfTime.SECONDS,
    native_min_value=BOOST_DURATION_MIN,
    native_max_value=BOOST_DURATION_MAX,
    native_step=1,
    mode=NumberMode.BOX,
)


def _require_finite(value: float) -> None:
    """Raise a ServiceValidationError for NaN or infinity."""
    # The number service's range check lets NaN through
    if not math.isfinite(value):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_a_number"
        )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComfoConnectProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the ComfoConnect PRO number platform."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            ComfoConnectProExternalSetpointNumber(
                coordinator, EXTERNAL_SETPOINT_NUMBER
            ),
            ComfoConnectProBoostDurationNumber(coordinator, BOOST_DURATION_NUMBER),
        ]
    )


# The gateway reads back the comfort temperature in effect. That is the
# external setpoint only in the external setpoint mode.
class ComfoConnectProExternalSetpointNumber(ComfoConnectProEntity, NumberEntity):
    """The comfort temperature the unit follows in the external setpoint mode."""

    entity_description: ComfoConnectProNumberDescription

    @property
    @override
    def available(self) -> bool:
        """Return whether the unit is in the external setpoint mode."""
        return (
            super().available
            and self.coordinator.device.controls.temperature_profile_mode
            is TemperatureProfileMode.EXTERNAL_SETPOINT
        )

    @property
    @override
    def native_value(self) -> float | None:
        """Return the external setpoint."""
        return self.coordinator.device.controls.comfort_temperature

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Write the external setpoint to the gateway."""
        _require_finite(value)
        await self._async_write(
            self.coordinator.device.controls.async_write_external_setpoint(value)
        )


# The gateway reads back the time left on a boost, so Home Assistant keeps the
# length itself. Setting the number writes nothing, because a write during a
# boost may change the running boost. The fan writes the length before each
# boost.
class ComfoConnectProBoostDurationNumber(ComfoConnectProEntity, RestoreNumber):
    """How long a boost started from Home Assistant lasts."""

    entity_description: ComfoConnectProNumberDescription

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the boost duration."""
        await super().async_added_to_hass()
        if (
            (last := await self.async_get_last_number_data()) is not None
            and (seconds := last.native_value) is not None
            and float(seconds).is_integer()
            and BOOST_DURATION_MIN <= seconds <= BOOST_DURATION_MAX
        ):
            self.coordinator.boost_duration = int(seconds)

    @property
    @override
    def available(self) -> bool:
        """Return True, because Home Assistant keeps the value."""
        return True

    @property
    @override
    def native_value(self) -> int:
        """Return the boost duration."""
        return self.coordinator.boost_duration

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Keep the boost duration for the next boost."""
        _require_finite(value)
        # The service checks only the range, so round a fraction to whole seconds
        self.coordinator.boost_duration = round(value)
        self.async_write_ha_state()
