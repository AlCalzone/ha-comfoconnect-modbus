"""Tests for the Zehnder ComfoConnect PRO button platform."""

from datetime import timedelta

from comfoconnect_pro_modbus.model import address
from freezegun.api import FrozenDateTimeFactory
from modbus_connection import IllegalDataAddressError, ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit, WriteEvent
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from custom_components.comfoconnect_modbus.const import SCAN_INTERVAL
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from . import seed, wait_for_write_refresh

RESET_ERRORS = "button.comfoair_reset_errors"
ACTIVE_ERROR = "sensor.comfoair_active_error_1"
RESET_COIL = address(0x0001)  # Coil: reset errors, clears itself
# Modbus function code
WRITE_COIL = 0x05


@pytest.fixture
def platforms() -> list[Platform]:
    """Set up the button platform, and the sensors that show the alarms."""
    return [Platform.BUTTON, Platform.SENSOR]


@pytest.fixture(autouse=True)
def freeze_before_setup(freezer: FrozenDateTimeFactory) -> None:
    """Freeze the clock so the first poll comes `SCAN_INTERVAL` after setup."""


async def _press(hass: HomeAssistant) -> None:
    """Press the reset errors button."""
    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: RESET_ERRORS}, blocking=True
    )


@pytest.mark.parametrize("platforms", [[Platform.BUTTON]])
async def test_buttons(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the buttons get created."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.usefixtures("init_integration")
async def test_reset_errors(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that pressing the button writes the reset coil, then reads the alarms."""
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    await _press(hass)
    # The unit clears the alarm slots once it has reset
    seed(mock_unit, input_registers={0x0002: 0})  # Alarm slot 1

    assert writes == [WriteEvent("coil", RESET_COIL, [True], WRITE_COIL)]
    assert hass.states.get(ACTIVE_ERROR).state == "filter_warning_flag"
    await wait_for_write_refresh(hass, freezer)
    # The refresh the press scheduled reads the cleared slot
    assert hass.states.get(ACTIVE_ERROR).state == "none"


@pytest.mark.usefixtures("init_integration")
async def test_refused_reset(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that a reset the gateway refuses raises and the alarm stays."""
    mock_unit.fail_write(RESET_COIL, ModbusTimeoutError(), register_type="coil")

    with pytest.raises(
        HomeAssistantError, match="Could not write to the ComfoConnect PRO"
    ):
        await _press(hass)
    await wait_for_write_refresh(hass, freezer)

    assert hass.states.get(ACTIVE_ERROR).state == "filter_warning_flag"


@pytest.mark.usefixtures("init_integration")
async def test_failed_settings_read(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the button is unavailable while the settings read fails."""
    # The first register of the settings block
    mock_unit.fail_read(
        address(0x0001), IllegalDataAddressError(), register_type="holding"
    )
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(RESET_ERRORS).state == STATE_UNAVAILABLE
