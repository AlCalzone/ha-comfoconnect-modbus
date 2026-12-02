"""Tests for the Zehnder ComfoConnect PRO number platform."""

from collections.abc import Callable
from datetime import timedelta

from comfoconnect_pro_modbus.model import address
from freezegun.api import FrozenDateTimeFactory
from modbus_connection import (
    IllegalDataAddressError,
    IllegalDataValueError,
    ModbusConnectionError,
)
from modbus_connection.mock import MockModbusUnit, WriteEvent
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from custom_components.comfoconnect_modbus.const import SCAN_INTERVAL
from homeassistant.components.fan import (
    ATTR_PRESET_MODE,
    DOMAIN as FAN_DOMAIN,
    SERVICE_SET_PRESET_MODE,
)
from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from . import seed, setup_integration, wait_for_write_refresh

BOOST_DURATION = "number.comfoair_boost_duration"
EXTERNAL_SETPOINT = "number.comfoair_external_setpoint"
FAN = "fan.comfoair"
# The registers the numbers write, by the manual's numbers
SETPOINT_REGISTER = address(0x0004)  # Holding: external setpoint, 0.1 °C
BOOST_TIME = address(0x0005)  # Holding: length of the next boost, in seconds
# Modbus function code
WRITE_REGISTER = 0x06


@pytest.fixture
def platforms() -> list[Platform]:
    """Set up only the number platform."""
    return [Platform.NUMBER]


@pytest.fixture(autouse=True)
def freeze_before_setup(freezer: FrozenDateTimeFactory) -> None:
    """Freeze the clock so the first poll comes `SCAN_INTERVAL` after setup."""


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Run the next regular poll."""
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _set_value(hass: HomeAssistant, entity_id: str, value: float) -> None:
    """Set a number through its service."""
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: value},
        blocking=True,
    )


async def _start_boost(hass: HomeAssistant) -> None:
    """Start a boost through the fan."""
    await hass.services.async_call(
        FAN_DOMAIN,
        SERVICE_SET_PRESET_MODE,
        {ATTR_ENTITY_ID: FAN, ATTR_PRESET_MODE: "boost"},
        blocking=True,
    )


def _restore_boost_duration(hass: HomeAssistant, seconds: float) -> None:
    """Store ``seconds`` as the boost duration from before a restart."""
    mock_restore_cache_with_extra_data(
        hass,
        (
            (
                State(BOOST_DURATION, str(seconds)),
                {
                    "native_max_value": 65534,
                    "native_min_value": 60,
                    "native_step": 1,
                    "native_unit_of_measurement": "s",
                    "native_value": seconds,
                },
            ),
        ),
    )


async def test_numbers(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the numbers get created with their state."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.usefixtures("init_integration")
async def test_external_setpoint_follows_the_mode(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the external setpoint is available only in its mode."""
    # The unit starts in the adaptive mode
    assert hass.states.get(EXTERNAL_SETPOINT).state == STATE_UNAVAILABLE

    seed(mock_unit, holding={0x0003: 2})  # Profile mode: external setpoint
    await _poll(hass, freezer)
    # Holding register 0x0004 holds 220, in 0.1 °C
    assert hass.states.get(EXTERNAL_SETPOINT).state == "22.0"

    seed(mock_unit, holding={0x0003: 1})  # Profile mode: fixed
    await _poll(hass, freezer)
    assert hass.states.get(EXTERNAL_SETPOINT).state == STATE_UNAVAILABLE


@pytest.mark.usefixtures("init_integration")
async def test_set_external_setpoint(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the external setpoint writes the register and shows once read."""
    seed(mock_unit, holding={0x0003: 2})  # Profile mode: external setpoint
    await _poll(hass, freezer)
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    await _set_value(hass, EXTERNAL_SETPOINT, 23.5)

    assert writes == [WriteEvent("holding", SETPOINT_REGISTER, [235], WRITE_REGISTER)]
    # The number shows the register as of the last read
    assert hass.states.get(EXTERNAL_SETPOINT).state == "22.0"
    await wait_for_write_refresh(hass, freezer)
    # The refresh after the write reads the new setpoint
    assert hass.states.get(EXTERNAL_SETPOINT).state == "23.5"


@pytest.mark.usefixtures("init_integration")
async def test_refused_setpoint_write(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that a setpoint write the gateway refuses raises the write error."""
    seed(mock_unit, holding={0x0003: 2})  # Profile mode: external setpoint
    await _poll(hass, freezer)
    mock_unit.fail_write(SETPOINT_REGISTER, IllegalDataValueError())

    with pytest.raises(
        HomeAssistantError, match="Could not write to the ComfoConnect PRO"
    ):
        await _set_value(hass, EXTERNAL_SETPOINT, 21)

    # The register kept the setpoint from before
    assert hass.states.get(EXTERNAL_SETPOINT).state == "22.0"


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("value", "shown"),
    [
        pytest.param(600, "600", id="minutes"),
        pytest.param(65534, "65534", id="longest"),
        # The service checks only the range
        pytest.param(90.5, "90", id="fraction"),
    ],
)
async def test_set_boost_duration(
    hass: HomeAssistant, mock_unit: MockModbusUnit, value: float, shown: str
) -> None:
    """Test that the boost duration is kept without a write to the gateway."""
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    await _set_value(hass, BOOST_DURATION, value)

    # A write during a running boost could change that boost
    assert writes == []
    # The number shows the whole seconds it keeps
    assert hass.states.get(BOOST_DURATION).state == shown


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    "value",
    [
        pytest.param(59, id="too_short"),
        # The gateway reads 65535 as 24 hours
        pytest.param(65535, id="too_long"),
    ],
)
async def test_boost_duration_out_of_range_is_refused(
    hass: HomeAssistant, value: float
) -> None:
    """Test that a boost duration outside 60 to 65534 s is refused."""
    with pytest.raises(ServiceValidationError, match="outside valid range 60 - 65534"):
        await _set_value(hass, BOOST_DURATION, value)

    # The number keeps the default
    assert hass.states.get(BOOST_DURATION).state == "1800"


@pytest.mark.usefixtures("mock_get_unit")
@pytest.mark.parametrize(
    ("restored", "shown"),
    [
        pytest.param(900, "900", id="valid"),
        # Values outside the range or with a fraction fall back to the default
        pytest.param(30, "1800", id="too_short"),
        pytest.param(86400, "1800", id="too_long"),
        pytest.param(900.5, "1800", id="fraction"),
    ],
)
async def test_boost_duration_is_restored(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    platforms: list[Platform],
    restored: float,
    shown: str,
) -> None:
    """Test that a valid boost duration survives a restart."""
    _restore_boost_duration(hass, restored)

    await setup_integration(hass, mock_config_entry, platforms)

    assert hass.states.get(BOOST_DURATION).state == shown


@pytest.mark.usefixtures("mock_get_unit")
@pytest.mark.parametrize(
    ("restored", "first"),
    [
        pytest.param(900, 900, id="restored"),
        pytest.param(86400, 1800, id="default"),
    ],
)
async def test_boost_writes_the_boost_duration(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_unit: MockModbusUnit,
    platforms: list[Platform],
    restored: int,
    first: int,
) -> None:
    """Test that the fan's boost writes the duration the number holds."""
    _restore_boost_duration(hass, restored)
    await setup_integration(hass, mock_config_entry, [Platform.FAN, *platforms])
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    await _start_boost(hass)
    await _set_value(hass, BOOST_DURATION, 600)
    await _start_boost(hass)

    boost_times = [
        write.values
        for write in writes
        if write.register_type == "holding" and write.address == BOOST_TIME
    ]
    # Each boost writes the duration the number held at that moment
    assert boost_times == [[first], [600]]


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("entity_id", "shown"),
    [
        pytest.param(EXTERNAL_SETPOINT, "22.0", id="external_setpoint"),
        pytest.param(BOOST_DURATION, "1800", id="boost_duration"),
    ],
)
async def test_nan_is_refused(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    entity_id: str,
    shown: str,
) -> None:
    """Test that NaN is refused before anything is written or kept."""
    seed(mock_unit, holding={0x0003: 2})  # Profile mode: external setpoint
    await _poll(hass, freezer)
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    with pytest.raises(
        ServiceValidationError, match="^The value must be a finite number$"
    ):
        await _set_value(hass, entity_id, float("nan"))

    assert writes == []
    # The number keeps the value from before
    assert hass.states.get(entity_id).state == shown


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    "fail",
    [
        pytest.param(
            # The first register of the settings block, which holds the
            # controls
            lambda unit: unit.fail_read(
                address(0x0001), IllegalDataAddressError(), register_type="holding"
            ),
            id="controls_read",
        ),
        pytest.param(
            lambda unit: unit.fail_requests(ModbusConnectionError("socket closed")),
            id="link_down",
        ),
    ],
)
async def test_boost_duration_stays_available(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    fail: Callable[[MockModbusUnit], None],
) -> None:
    """Test that the boost duration can be set while the gateway fails to answer."""
    fail(mock_unit)
    await _poll(hass, freezer)
    # The external setpoint shows the gateway's register
    assert hass.states.get(EXTERNAL_SETPOINT).state == STATE_UNAVAILABLE

    await _set_value(hass, BOOST_DURATION, 600)

    # Home Assistant keeps the boost duration, so it needs no gateway
    assert hass.states.get(BOOST_DURATION).state == "600"
