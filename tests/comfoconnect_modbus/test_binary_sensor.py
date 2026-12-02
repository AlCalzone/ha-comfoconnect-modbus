"""Tests for the Zehnder ComfoConnect PRO binary sensor platform."""

from datetime import timedelta

from comfoconnect_pro_modbus.model import address
from freezegun.api import FrozenDateTimeFactory
from modbus_connection import IllegalDataAddressError
from modbus_connection.mock import MockModbusUnit
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from custom_components.comfoconnect_modbus.const import SCAN_INTERVAL
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from . import seed

COMFOHOOD = "binary_sensor.comfoair_comfohood"
ERROR = "binary_sensor.comfoair_error"
FILTER = "binary_sensor.comfoair_filter"
STANDBY = "binary_sensor.comfoair_standby"


@pytest.fixture
def platforms() -> list[Platform]:
    """Set up only the binary sensor platform."""
    return [Platform.BINARY_SENSOR]


@pytest.fixture(autouse=True)
def freeze_before_setup(freezer: FrozenDateTimeFactory) -> None:
    """Freeze the clock so the first poll comes `SCAN_INTERVAL` after setup."""


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Run the next regular poll."""
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_binary_sensors(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the binary sensors get created with their state."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.usefixtures("init_integration")
async def test_comfohood_disabled_by_default(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test that the ComfoHood binary sensor starts disabled."""
    entry = entity_registry.async_get(COMFOHOOD)

    assert entry is not None
    # The input reads off without a ComfoHood fitted
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(COMFOHOOD) is None


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_binary_sensors_follow_the_unit(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that each binary sensor shows its discrete input after a poll."""
    # Each binary sensor flips from the seeded state
    seed(
        mock_unit,
        discrete={
            0x0001: False,  # Error flag
            0x0002: True,  # Standby
            0x0003: True,  # ComfoHood on
            0x0004: True,  # Filter dirty
        },
    )
    await _poll(hass, freezer)

    assert hass.states.get(ERROR).state == STATE_OFF
    assert hass.states.get(STANDBY).state == STATE_ON
    assert hass.states.get(COMFOHOOD).state == STATE_ON
    assert hass.states.get(FILTER).state == STATE_ON


@pytest.mark.usefixtures("init_integration")
async def test_failed_status_read(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the binary sensors are unavailable while the status read fails."""
    # The first discrete input of the status block
    mock_unit.fail_read(
        address(0x0001), IllegalDataAddressError(), register_type="discrete"
    )
    await _poll(hass, freezer)

    assert hass.states.get(ERROR).state == STATE_UNAVAILABLE
