"""Support for the Zehnder ComfoConnect PRO ventilation fan."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, override

from comfoconnect_pro_modbus import VentilationPreset

from homeassistant.components.fan import (
    FanEntity,
    FanEntityDescription,
    FanEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.util.percentage import (
    ordered_list_item_to_percentage,
    percentage_to_ordered_list_item,
)

from .const import DOMAIN, WRITE_SETTLE_TIME
from .coordinator import ComfoConnectProConfigEntry
from .entity import ComfoConnectProEntity, ComfoConnectProEntityDescription

PARALLEL_UPDATES = 1

PRESET_AUTO = "auto"
PRESET_AWAY = "away"
PRESET_BOOST = "boost"
PRESET_MODES = [PRESET_AUTO, PRESET_AWAY, PRESET_BOOST]
# `SPEEDS` leaves out the away preset because the away function runs on top
# of a speed
SPEEDS = [VentilationPreset.LOW, VentilationPreset.MEDIUM, VentilationPreset.HIGH]


@dataclass(frozen=True, kw_only=True)
class ComfoConnectProFanDescription(
    FanEntityDescription, ComfoConnectProEntityDescription
):
    """Describe the ComfoConnect PRO fan."""


VENTILATION = ComfoConnectProFanDescription(
    key="ventilation",
    translation_key="ventilation",
    name=None,
    component="controls",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComfoConnectProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the ComfoConnect PRO fan platform."""
    async_add_entities([ComfoConnectProFan(entry.runtime_data, VENTILATION)])


# The unit can't be turned off over Modbus. The fan shows off only while the
# unit is in standby, which is set on the unit itself. Away and boost run
# on top of auto mode or a manual speed. The unit returns to that mode when
# they end.
class ComfoConnectProFan(ComfoConnectProEntity, FanEntity):
    """The ventilation unit's fans with three speeds, auto mode, away and boost."""

    entity_description: ComfoConnectProFanDescription
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.PRESET_MODE
        | FanEntityFeature.TURN_ON
    )
    _attr_speed_count = len(SPEEDS)
    _attr_preset_modes = PRESET_MODES
    # `_optimistic` holds the preset mode and percentage a write just set. They
    # show until the first poll after `_optimistic_until`, because a poll
    # before then can read the state from before the write.
    _optimistic: tuple[str | None, int | None] | None = None
    _optimistic_until: datetime | None = None
    # `_auto_speed` is the speed auto mode last ran at, outside a boost or
    # away. Auto mode returns to it. The unit reports it only seconds after
    # the write.
    _auto_speed: int | None = None
    # `_boost_seen` is the boost coil from the last poll
    _boost_seen = False

    @override
    async def async_added_to_hass(self) -> None:
        """Remember the speed auto mode runs at on startup."""
        await super().async_added_to_hass()
        self._remember_auto_speed()
        self._boost_seen = bool(self.coordinator.device.controls.boost)

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Show the reported state again once the unit had time to show a write."""
        boost = bool(self.coordinator.device.controls.boost)
        boost_just_ended = self._boost_seen and not boost
        self._boost_seen = boost
        if self._optimistic_until is None or dt_util.utcnow() >= self._optimistic_until:
            self._optimistic = None
            self._optimistic_until = None
            # Remember only after the window, because a poll inside it can pair
            # auto mode with the old speed. Skip the first poll after a boost
            # because the preset register stays on high for about 2 s.
            if not boost_just_ended:
                self._remember_auto_speed()
        super()._handle_coordinator_update()

    @callback
    def _remember_auto_speed(self) -> None:
        """Remember the speed the unit reports while auto mode alone runs."""
        controls = self.coordinator.device.controls
        if not controls.auto_mode or controls.boost or controls.away_function:
            return
        if (percentage := self._reported_percentage()) is not None:
            self._auto_speed = percentage

    @property
    @override
    def available(self) -> bool:
        """Return whether the last poll read the settings and the status."""
        # `is_on` reads the standby input from the status block
        return super().available and "status" not in self.coordinator.data.failed

    @property
    @override
    def is_on(self) -> bool:
        """Return False while the unit is in standby."""
        return not self.coordinator.device.status.standby

    @property
    @override
    def percentage(self) -> int | None:
        """Return the speed in effect as a percentage, 0 in standby or None while away."""
        # Home Assistant shows the percentage while the fan is off too
        if self.coordinator.device.status.standby:
            return 0
        if self._optimistic is not None:
            return self._optimistic[1]
        return self._reported_percentage()

    @property
    @override
    def preset_mode(self) -> str | None:
        """Return boost or away while one runs, else auto while auto mode is on."""
        if self._optimistic is not None:
            return self._optimistic[0]
        controls = self.coordinator.device.controls
        if controls.boost:
            return PRESET_BOOST
        if controls.away_function:
            return PRESET_AWAY
        return PRESET_AUTO if controls.auto_mode else None

    def _reported_percentage(self) -> int | None:
        """Return the speed the unit last reported, as a percentage."""
        # The coils decide, because the unit moves the preset register to high
        # for a boost and to away for the away function only seconds after the
        # coil turns on
        controls = self.coordinator.device.controls
        if controls.boost:
            return 100
        if controls.away_function:
            return None
        preset = controls.ventilation_preset
        if preset not in SPEEDS:
            return None
        return ordered_list_item_to_percentage(SPEEDS, preset)

    @callback
    def _async_set_optimistic(
        self, preset_mode: str | None, percentage: int | None
    ) -> None:
        """Show what a write set until the unit had time to show it."""
        self._optimistic = (preset_mode, percentage)
        self._optimistic_until = dt_util.utcnow() + timedelta(seconds=WRITE_SETTLE_TIME)
        self.async_write_ha_state()

    @override
    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Switch to ``preset_mode`` or ``percentage``, if given."""
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
        elif percentage is not None:
            await self.async_set_percentage(percentage)
        elif self.coordinator.device.status.standby:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="in_standby"
            )

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Refuse, because the unit can't be turned off over Modbus."""
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="cannot_turn_off"
        )

    @override
    async def async_set_percentage(self, percentage: int) -> None:
        """Leave auto mode, then switch to the speed closest to ``percentage``."""
        if percentage == 0:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="cannot_turn_off"
            )
        controls = self.coordinator.device.controls
        preset = percentage_to_ordered_list_item(SPEEDS, percentage)

        async def _set_speed() -> None:
            # Write every mode off, because the cached state can be stale. Boost,
            # away and auto mode each override the preset.
            await controls.async_write_boost(False)
            await controls.async_write_away_function(False)
            await controls.async_write_auto_mode(False)
            await controls.async_write_ventilation_preset(preset)
            self._async_set_optimistic(
                None, ordered_list_item_to_percentage(SPEEDS, preset)
            )

        await self._async_write(_set_speed())

    @override
    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Hand the speed to auto mode, or start away or a boost."""
        controls = self.coordinator.device.controls

        async def _set_preset() -> None:
            if preset_mode == PRESET_BOOST:
                await controls.async_write_away_function(False)
                # Write the length before each boost, because Zehnder's app
                # writes a length of its own
                await controls.async_write_boost_time(self.coordinator.boost_duration)
                await controls.async_write_boost(True)
                self._async_set_optimistic(PRESET_BOOST, 100)
                return
            await controls.async_write_boost(False)
            if preset_mode == PRESET_AWAY:
                await controls.async_write_away_function(True)
                self._async_set_optimistic(PRESET_AWAY, None)
                return
            await controls.async_write_away_function(False)
            await controls.async_write_auto_mode(True)
            # Show the speed auto mode last ran at until a poll shows the one
            # it picks
            self._async_set_optimistic(PRESET_AUTO, self._auto_speed)

        await self._async_write(_set_preset())
