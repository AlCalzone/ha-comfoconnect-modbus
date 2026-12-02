"""Integrate Zehnder ventilation units through a ComfoConnect PRO gateway."""

import logging

from comfoconnect_pro_modbus import CO2_ZONES, ComfoConnectPro

from homeassistant.components.modbus import async_get_unit
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_TYPE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import device_registry as dr

from . import lan_discovery
from .config_flow import async_remove_ignored_entry, create_modbus_params
from .const import CONF_UNIT_ID, DOMAIN, TYPE_TCP
from .coordinator import (
    ComfoConnectProConfigEntry,
    ComfoConnectProDataUpdateCoordinator,
)
from .sensor import co2_sensor, co2_zone_identifier

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.FAN,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(
    hass: HomeAssistant, entry: ComfoConnectProConfigEntry
) -> None:
    """Set up a ComfoConnect PRO from a config entry."""
    try:
        unit = async_get_unit(
            hass, entry, create_modbus_params(entry.data), entry.data[CONF_UNIT_ID]
        )
    except HomeAssistantError as err:
        raise ConfigEntryError(
            translation_domain=err.translation_domain,
            translation_key=err.translation_key,
            translation_placeholders=err.translation_placeholders,
        ) from err
    coordinator = ComfoConnectProDataUpdateCoordinator(
        hass, entry, ComfoConnectPro(unit)
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    if entry.unique_id is None and entry.data[CONF_TYPE] == TYPE_TCP:
        # Ask in the background, because a blocked UDP port delays the answer 2 s
        entry.async_create_background_task(
            hass, _async_set_unique_id(hass, entry), "comfoconnect_modbus UUID"
        )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(
    hass: HomeAssistant, entry: ComfoConnectProConfigEntry
) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    entry: ComfoConnectProConfigEntry,
    device_entry: dr.AnyDeviceEntry,
) -> bool:
    """Allow deleting a CO₂ zone device whose zone reports no CO₂ level."""
    for zone in range(1, CO2_ZONES + 1):
        if co2_zone_identifier(entry.entry_id, zone) not in device_entry.identifiers:
            continue
        # Without a poll, nothing tells whether the zone still reports. A zone
        # that does gets its device back once the entry is set up.
        if entry.state is not ConfigEntryState.LOADED:
            return True
        return co2_sensor(zone).value_fn(entry.runtime_data.device) is None
    return False


async def _async_set_unique_id(
    hass: HomeAssistant, entry: ComfoConnectProConfigEntry
) -> None:
    """Make the gateway's UUID the unique ID of an entry that has none."""
    data = dict(entry.data)

    def _entry_changed() -> bool:
        """Return whether a reconfigure changed the entry since the lookup began."""
        return entry.data != data or entry.unique_id is not None

    uuid = await lan_discovery.async_get_gateway_uuid(data[CONF_HOST])
    if uuid is None or _entry_changed():
        return
    await async_remove_ignored_entry(hass, uuid)
    if _entry_changed():
        return
    if hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, uuid):
        _LOGGER.warning(
            "Another entry already has the ComfoConnect PRO at %s. "
            "Remove one of the two entries",
            entry.data[CONF_HOST],
        )
        return
    hass.config_entries.async_update_entry(entry, unique_id=uuid)
