"""Tests for the Zehnder ComfoConnect PRO select platform."""

from datetime import timedelta

from comfoconnect_pro_modbus.model import address
from freezegun.api import FrozenDateTimeFactory
from modbus_connection import IllegalDataValueError
from modbus_connection.mock import MockModbusUnit, WriteEvent
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from custom_components.comfoconnect_modbus.const import SCAN_INTERVAL
from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from . import seed, wait_for_write_refresh

PROFILE = "select.comfoair_temperature_profile"
PROFILE_MODE = "select.comfoair_temperature_profile_mode"
# The registers the selects write, by the manual's numbers
PROFILE_REGISTER = address(0x0002)  # Holding: temperature profile
PROFILE_MODE_REGISTER = address(0x0003)  # Holding: temperature profile mode
# Modbus function code
WRITE_REGISTER = 0x06


@pytest.fixture
def platforms() -> list[Platform]:
    """Set up only the select platform."""
    return [Platform.SELECT]


@pytest.fixture(autouse=True)
def freeze_before_setup(freezer: FrozenDateTimeFactory) -> None:
    """Freeze the clock so the first poll comes `SCAN_INTERVAL` after setup."""


async def _select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    """Choose ``option`` on a select through its service."""
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
        blocking=True,
    )


async def test_selects(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the selects get created with their state."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("entity_id", "option", "register", "value"),
    [
        # The unit starts on the normal profile and the adaptive mode
        pytest.param(PROFILE, "cold", PROFILE_REGISTER, 1, id="cold"),
        pytest.param(PROFILE, "warm", PROFILE_REGISTER, 2, id="warm"),
        pytest.param(PROFILE_MODE, "fixed", PROFILE_MODE_REGISTER, 1, id="fixed"),
        pytest.param(
            PROFILE_MODE,
            "external_setpoint",
            PROFILE_MODE_REGISTER,
            2,
            id="external_setpoint",
        ),
    ],
)
async def test_select_option(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    entity_id: str,
    option: str,
    register: int,
    value: int,
) -> None:
    """Test that an option writes its register and shows once the unit reports it."""
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    await _select(hass, entity_id, option)

    assert writes == [WriteEvent("holding", register, [value], WRITE_REGISTER)]
    # The select shows what the unit reports, so the option shows after the
    # refresh the write scheduled
    assert hass.states.get(entity_id).state != option
    await wait_for_write_refresh(hass, freezer)
    assert hass.states.get(entity_id).state == option


@pytest.mark.usefixtures("init_integration")
async def test_refused_write(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that a write the gateway refuses raises and the state stays."""
    mock_unit.fail_write(PROFILE_REGISTER, IllegalDataValueError())

    with pytest.raises(
        HomeAssistantError, match="Could not write to the ComfoConnect PRO"
    ):
        await _select(hass, PROFILE, "cold")
    await wait_for_write_refresh(hass, freezer)

    assert hass.states.get(PROFILE).state == "normal"


@pytest.mark.usefixtures("init_integration")
async def test_unknown_value(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a value the manual does not list shows as unknown."""
    seed(mock_unit, holding={0x0002: 7})  # Temperature profile
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(PROFILE).state == STATE_UNKNOWN
    assert "TemperatureProfile has no mapping for value 7" in caplog.text
