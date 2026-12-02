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

from . import seed, setup_integration

COMFOHOOD = "binary_sensor.comfoair_comfohood"
ERROR = "binary_sensor.comfoair_error"
FILTER = "binary_sensor.comfoair_filter"
STANDBY = "binary_sensor.comfoair_standby"
ALL = (ERROR, FILTER, STANDBY, COMFOHOOD)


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


@pytest.mark.usefixtures("mock_get_unit")
async def test_binary_sensors(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: MockConfigEntry,
    mock_unit: MockModbusUnit,
    platforms: list[Platform],
) -> None:
    """Test that the binary sensors get created with their state."""
    seed(mock_unit, discrete={0x0003: True})  # ComfoHood on
    await setup_integration(hass, mock_config_entry, platforms)

    await snapshot_platform(hass, entity_registry, snapshot, mock_config_entry.entry_id)


@pytest.mark.usefixtures("init_integration")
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
async def test_comfohood_added_when_it_runs(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the ComfoHood sensor appears once the hood runs and stays after."""
    # The seeded ComfoHood input reads off, which a unit without a hood also reads
    assert entity_registry.async_get(COMFOHOOD) is None

    seed(mock_unit, discrete={0x0003: True})  # ComfoHood on
    await _poll(hass, freezer)
    await _poll(hass, freezer)

    assert hass.states.get(COMFOHOOD).state == STATE_ON
    # The second poll with the hood on must not add the sensor again
    assert "already exists" not in caplog.text

    seed(mock_unit, discrete={0x0003: False})  # ComfoHood off
    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    # The reload adds the sensor again because an earlier setup added it
    assert hass.states.get(COMFOHOOD).state == STATE_OFF


@pytest.mark.usefixtures("mock_get_unit")
async def test_failed_status_read(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    platforms: list[Platform],
) -> None:
    """Test that the binary sensors are unavailable while the status read fails."""
    seed(mock_unit, discrete={0x0003: True})  # ComfoHood on
    await setup_integration(hass, mock_config_entry, platforms)
    # Discrete input 0x0001 is the first entry of the status block
    mock_unit.fail_read(
        address(0x0001), IllegalDataAddressError(), register_type="discrete"
    )
    await _poll(hass, freezer)

    # Every binary sensor reads the status block
    assert [hass.states.get(entity_id).state for entity_id in ALL] == [
        STATE_UNAVAILABLE
    ] * len(ALL)

    mock_unit.fail_read(address(0x0001), None, register_type="discrete")
    await _poll(hass, freezer)

    # The error flag and the hood read on, the others off
    assert [hass.states.get(entity_id).state for entity_id in ALL] == [
        STATE_ON,
        STATE_OFF,
        STATE_OFF,
        STATE_ON,
    ]
