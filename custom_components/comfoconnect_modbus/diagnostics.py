"""Diagnostics support for Zehnder ComfoConnect PRO gateways."""

from typing import Any

from comfoconnect_pro_modbus import AlarmCode, ComfoConnectPro
from comfoconnect_pro_modbus.device import COMPONENTS
from modbus_connection import ModbusError, ModbusExceptionError

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_DEVICE, CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .coordinator import ComfoConnectProConfigEntry

# A serial port path can hold the adapter's serial number, as in /dev/serial/by-id
TO_REDACT = {CONF_DEVICE, CONF_HOST}


def _manual_number(address: int) -> str:
    """Return the manual's number for a protocol address, which counts from 0."""
    return f"0x{address + 1:04X}"


def _error(err: BaseException) -> dict[str, Any]:
    """Describe a read error without its message."""
    described: dict[str, Any] = {"type": type(err).__name__}
    if isinstance(err, ModbusExceptionError):
        described["exception_code"] = err.exception_code
        if (block := err.block) is not None:
            described["block"] = {
                "space": block.space,
                "address": _manual_number(block.address),
                "count": block.count,
            }
    return described


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ComfoConnectProConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    device = coordinator.device
    status = device.status
    # Copy the values from the last poll first, because a poll can run during the
    # raw read
    last_poll = {
        "connection_code": status.connection_code,
        "active_alarms": [
            code.name if isinstance(code, AlarmCode) else code
            for code in status.active_alarms
        ],
        "co2_zones": sorted(device.sensors.co2_zones),
        # `coordinator.data` holds the report of the last poll that succeeded
        "failed_components": {
            name: _error(err) for name, err in coordinator.data.failed.items()
        },
    }

    raw: dict[str, dict[str, dict[str, int | bool]]] = {}
    raw_errors: dict[str, dict[str, Any]] = {}
    # Read through a device of its own on the same unit, because a raw read
    # stores the values it reads
    reader = ComfoConnectPro(device.modbus_unit)
    for name in COMPONENTS:
        try:
            values = await reader.async_read_raw((name,))
        except ModbusError as err:
            raw_errors[name] = _error(err)
            continue
        raw[name] = {
            space: {
                _manual_number(address): value for address, value in by_address.items()
            }
            for space, by_address in values.items()
        }

    last_exception = None
    if (exception := coordinator.last_exception) is not None:
        last_exception = {
            "type": type(exception).__name__,
            "translation_key": (
                exception.translation_key
                if isinstance(exception, HomeAssistantError)
                else None
            ),
            "cause": None
            if exception.__cause__ is None
            else type(exception.__cause__).__name__,
        }

    return {
        "entry_data": async_redact_data(dict(entry.data), TO_REDACT),
        "last_update_success": coordinator.last_update_success,
        "last_exception": last_exception,
        "last_poll": last_poll,
        "boost_duration": coordinator.boost_duration,
        "raw": raw,
        "raw_errors": raw_errors,
    }
