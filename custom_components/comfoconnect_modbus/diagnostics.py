"""Diagnostics support for Zehnder ComfoConnect PRO gateways."""

from typing import Any

from comfoconnect_pro_modbus import AlarmCode
from modbus_connection import ModbusError

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_DEVICE, CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import ComfoConnectProConfigEntry

# A serial port path can hold the adapter's serial number, as in /dev/serial/by-id
TO_REDACT = {CONF_DEVICE, CONF_HOST}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ComfoConnectProConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    device = coordinator.device
    status = device.status
    raw: dict[str, dict[str, int | bool]] | None = None
    read_error = None
    try:
        raw = {
            space: {
                # Name each entry by the manual's number, which counts from 1
                f"0x{address + 1:04X}": value
                for address, value in values.items()
            }
            for space, values in (await device.async_read_raw()).items()
        }
    except ModbusError as err:
        read_error = type(err).__name__

    return {
        "entry_data": async_redact_data(dict(entry.data), TO_REDACT),
        "last_update_success": coordinator.last_update_success,
        "last_update_failed": {
            name: type(err).__name__ for name, err in coordinator.data.failed.items()
        },
        "connection_code": status.connection_code,
        "active_alarms": [
            code.name if isinstance(code, AlarmCode) else code
            for code in status.active_alarms
        ],
        "co2_zones": sorted(device.sensors.co2_zones),
        "boost_duration": coordinator.boost_duration,
        "read_error": read_error,
        "raw": raw,
    }
