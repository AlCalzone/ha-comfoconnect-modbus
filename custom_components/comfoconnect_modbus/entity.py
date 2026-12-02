"""Base entity for Zehnder ComfoConnect PRO gateways."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import override

from modbus_connection import ModbusError

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, WRITE_SETTLE_TIME
from .coordinator import ComfoConnectProDataUpdateCoordinator


@dataclass(frozen=True, kw_only=True)
class ComfoConnectProEntityDescription(EntityDescription):
    """Describe a ComfoConnect PRO entity."""

    # `component` is the attribute of `ComfoConnectPro` that holds the entity's data
    component: str


class ComfoConnectProEntity(CoordinatorEntity[ComfoConnectProDataUpdateCoordinator]):
    """Defines a base ComfoConnect PRO entity."""

    _attr_has_entity_name = True
    entity_description: ComfoConnectProEntityDescription
    _unsub_refresh: Callable[[], None] | None = None
    _removed = False
    # `_refresh_cancelled` marks a refresh that removal cancelled. A rename
    # adds the entity back, which schedules the refresh again.
    _refresh_cancelled = False

    def __init__(
        self,
        coordinator: ComfoConnectProDataUpdateCoordinator,
        entity_description: ComfoConnectProEntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = entity_description
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_{entity_description.key}"
        )
        self._attr_device_info = coordinator.device_info

    @property
    @override
    def available(self) -> bool:
        """Return whether the last poll read this entity's component."""
        if not super().available:
            return False
        return self.entity_description.component not in self.coordinator.data.failed

    @override
    async def async_added_to_hass(self) -> None:
        """Allow refreshes again, because a renamed entity gets added back."""
        await super().async_added_to_hass()
        self._removed = False
        if self._refresh_cancelled:
            self._refresh_cancelled = False
            self._async_schedule_refresh()

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Cancel a pending refresh."""
        await super().async_will_remove_from_hass()
        self._removed = True
        if self._unsub_refresh is not None:
            self._unsub_refresh()
            self._unsub_refresh = None
            self._refresh_cancelled = True

    @callback
    def _async_schedule_refresh(self) -> None:
        """Request a refresh once the unit had time to show a write."""
        # The refresh timer must not outlive the entity, because a write can
        # finish after removal
        if self._removed:
            return
        if self._unsub_refresh is not None:
            self._unsub_refresh()

        async def _async_refresh(_now: datetime) -> None:
            self._unsub_refresh = None
            await self.coordinator.async_request_refresh()

        # Wait because a refresh right after a write reads the state from before it
        self._unsub_refresh = async_call_later(
            self.hass, WRITE_SETTLE_TIME, _async_refresh
        )

    async def _async_write(self, write: Awaitable[None]) -> None:
        """Send a write sequence to the gateway, then schedule a refresh."""
        try:
            await write
        except ModbusError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
            ) from err
        finally:
            # Refresh after a failed write too, because part of the sequence
            # may have reached the gateway
            self._async_schedule_refresh()
