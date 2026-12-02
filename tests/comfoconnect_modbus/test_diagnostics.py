"""Tests for the Zehnder ComfoConnect PRO diagnostics."""

from datetime import timedelta
import json

from comfoconnect_pro_modbus.model import address
from freezegun.api import FrozenDateTimeFactory
from modbus_connection import IllegalDataAddressError, ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator
from syrupy.assertion import SnapshotAssertion

from custom_components.comfoconnect_modbus.const import DOMAIN, SCAN_INTERVAL
from homeassistant.const import CONF_DEVICE, Platform
from homeassistant.core import HomeAssistant

from . import MOCK_SERIAL_ENTRY_DATA, seed, setup_integration

SERIAL_PORT = "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A10K5XYZ-if00-port0"


@pytest.fixture
def platforms() -> list[Platform]:
    """Set up the sensor platform, because the coordinator polls only for entities."""
    return [Platform.SENSOR]


@pytest.fixture(autouse=True)
def freeze_before_setup(freezer: FrozenDateTimeFactory) -> None:
    """Freeze the clock so the first poll comes `SCAN_INTERVAL` after setup."""


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Run the next regular poll."""
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    snapshot: SnapshotAssertion,
    init_integration: MockConfigEntry,
) -> None:
    """Test that diagnostics hold the decoded state and the raw registers."""
    result = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)

    assert result == snapshot
    # The gateway's address appears nowhere, including the raw registers
    assert "192.168.1.100" not in json.dumps(result)


@pytest.mark.usefixtures("mock_get_unit")
async def test_diagnostics_redact_the_serial_port(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    platforms: list[Platform],
) -> None:
    """Test that diagnostics redact the serial port, which can name the adapter."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={**MOCK_SERIAL_ENTRY_DATA, CONF_DEVICE: SERIAL_PORT}
    )
    await setup_integration(hass, entry, platforms)

    result = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    assert result["entry_data"][CONF_DEVICE] == "**REDACTED**"
    # The adapter's serial number appears nowhere
    assert "A10K5XYZ" not in json.dumps(result)


async def test_diagnostics_read_error(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that diagnostics name each failed raw read and still return the rest."""
    mock_unit.fail_requests(ModbusTimeoutError())

    result = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)

    # Every component's raw read timed out
    assert result["raw_errors"] == {
        name: {"type": "ModbusTimeoutError"}
        for name in ("status", "sensors", "controls")
    }
    assert result["raw"] == {}
    # The decoded values from the last poll stay
    assert result["last_poll"]["active_alarms"] == ["FILTER_WARNING_FLAG"]


async def test_diagnostics_failed_component(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that diagnostics name the component that failed and keep the others."""
    # Input register 0x0007 holds the airflow, the first entry of the sensor block
    mock_unit.fail_read(
        address(0x0007), IllegalDataAddressError(), register_type="input"
    )
    await _poll(hass, freezer)

    result = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)

    refused = {
        "type": "IllegalDataAddressError",
        "exception_code": 2,
        "block": {"space": "input", "address": "0x0007", "count": 20},
    }
    assert result["last_poll"]["failed_components"] == {"sensors": refused}
    # The other components still read, so the poll counts as a success
    assert result["last_update_success"] is True
    assert result["raw_errors"] == {"sensors": refused}
    # The raw read keeps the components that read
    assert set(result["raw"]) == {"status", "controls"}


async def test_diagnostics_unlisted_alarm(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that diagnostics show an alarm the manual does not list as its code."""
    seed(mock_unit, input_registers={0x0003: 999})  # Alarm slot 2
    await _poll(hass, freezer)

    result = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)

    # The manual lists no alarm 999, so it shows as its code
    assert result["last_poll"]["active_alarms"] == ["FILTER_WARNING_FLAG", 999]


async def test_diagnostics_with_the_link_down(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that diagnostics report a failed poll."""
    mock_unit.fail_requests(ModbusTimeoutError())
    await _poll(hass, freezer)

    result = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)

    assert result["last_update_success"] is False
    # The coordinator wraps the timeout in its own error
    assert result["last_exception"] == {
        "type": "UpdateFailed",
        "translation_key": "modbus_error",
        "cause": "ModbusTimeoutError",
    }


async def test_raw_read_leaves_the_polled_values(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that the raw read changes neither the polled values nor an entity."""
    seed(mock_unit, input_registers={0x0002: 0, 0x0007: 90})  # Alarm slot 1, airflow

    first = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    second = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)

    # The raw read sees the new registers
    assert first["raw"]["status"]["input"]["0x0002"] == 0
    # Both downloads show the alarm from the last poll
    assert first["last_poll"]["active_alarms"] == ["FILTER_WARNING_FLAG"]
    assert second["last_poll"]["active_alarms"] == ["FILTER_WARNING_FLAG"]
    await hass.async_block_till_done()
    # The airflow sensor keeps the polled value until the next poll
    assert hass.states.get("sensor.comfoair_airflow").state == "175"
