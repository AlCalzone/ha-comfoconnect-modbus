"""Tests for the Zehnder ComfoConnect PRO fan platform."""

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import patch

from comfoconnect_pro_modbus.controls import Controls
from comfoconnect_pro_modbus.model import address
from freezegun.api import FrozenDateTimeFactory
from modbus_connection import IllegalDataAddressError, IllegalDataValueError
from modbus_connection.mock import MockModbusUnit, WriteEvent
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from custom_components.comfoconnect_modbus.const import SCAN_INTERVAL
from homeassistant.components.fan import (
    ATTR_PERCENTAGE,
    ATTR_PRESET_MODE,
    DOMAIN as FAN_DOMAIN,
    SERVICE_SET_PERCENTAGE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_TOGGLE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
)
from homeassistant.components.homeassistant import SERVICE_UPDATE_ENTITY
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import DOMAIN as HOMEASSISTANT_DOMAIN, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceNotSupported,
    ServiceValidationError,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import REQUEST_REFRESH_DEFAULT_COOLDOWN
from homeassistant.setup import async_setup_component

from . import COIL, seed, wait_for_write_refresh

FAN = "fan.comfoair"
# The registers the fan writes, by the manual's numbers
PRESET = address(0x0001)  # Holding: ventilation preset, 0 away to 3 high
BOOST_TIME = address(0x0005)  # Holding: length of the next boost, in seconds
AUTO_MODE = address(0x0006)  # Coil: auto mode
BOOST = address(0x0007)  # Coil: boost
AWAY = address(0x0008)  # Coil: away function
# Modbus function codes
WRITE_COIL = 0x05
WRITE_REGISTER = 0x06


@pytest.fixture
def platforms() -> list[Platform]:
    """Set up only the fan platform."""
    return [Platform.FAN]


@pytest.fixture(autouse=True)
async def setup_homeassistant(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Freeze the clock and set up the update_entity action before the entry."""
    # Requesting `freezer` before the entry sets up keeps the first regular
    # poll at `SCAN_INTERVAL` after setup
    assert await async_setup_component(hass, HOMEASSISTANT_DOMAIN, {})


async def _wait(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float
) -> None:
    """Move the clock forward by ``seconds`` and run what comes due."""
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any]) -> None:
    """Call a fan service on the fan."""
    await _call_entity(hass, FAN, service, data)


async def _call_entity(
    hass: HomeAssistant, entity_id: str, service: str, data: dict[str, Any]
) -> None:
    """Call a fan service on ``entity_id``."""
    await hass.services.async_call(
        FAN_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


async def _poll(hass: HomeAssistant) -> None:
    """Poll the gateway now through the update_entity action."""
    await hass.services.async_call(
        HOMEASSISTANT_DOMAIN,
        SERVICE_UPDATE_ENTITY,
        {ATTR_ENTITY_ID: FAN},
        blocking=True,
    )


def _shown(hass: HomeAssistant) -> tuple[str | None, int | None]:
    """Return the preset mode and percentage the fan shows."""
    state = hass.states.get(FAN)
    assert state
    return state.attributes[ATTR_PRESET_MODE], state.attributes[ATTR_PERCENTAGE]


async def test_fan(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the fan gets created with its state."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.usefixtures("init_integration")
async def test_set_percentage_leaves_auto_mode(
    hass: HomeAssistant, mock_unit: MockModbusUnit
) -> None:
    """Test that a speed ends boost, away and auto mode, then writes its preset."""
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    await _call(hass, SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 100})

    assert writes == [
        WriteEvent("coil", BOOST, [False], WRITE_COIL),
        WriteEvent("coil", AWAY, [False], WRITE_COIL),
        WriteEvent("coil", AUTO_MODE, [False], WRITE_COIL),
        WriteEvent("holding", PRESET, [3], WRITE_REGISTER),  # High
    ]
    assert _shown(hass) == (None, 100)


@pytest.mark.usefixtures("init_integration")
async def test_set_percentage_with_stale_auto_mode(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that a speed writes auto mode off even when the last poll read it off."""
    seed(mock_unit, coil={**COIL, 0x0006: False})  # Auto mode
    await _wait(hass, freezer, SCAN_INTERVAL)
    assert _shown(hass) == (None, 66)
    # Someone turns auto mode back on at the unit before the next poll
    seed(mock_unit, coil=COIL)
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    await _call(hass, SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 33})

    assert writes == [
        WriteEvent("coil", BOOST, [False], WRITE_COIL),
        WriteEvent("coil", AWAY, [False], WRITE_COIL),
        WriteEvent("coil", AUTO_MODE, [False], WRITE_COIL),
        WriteEvent("holding", PRESET, [1], WRITE_REGISTER),  # Low
    ]
    assert _shown(hass) == (None, 33)


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("service", "data"),
    [
        pytest.param(SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 0}, id="zero"),
        # The fan is always on, so a toggle turns it off
        pytest.param(SERVICE_TOGGLE, {}, id="toggle"),
    ],
)
async def test_turning_off_is_refused(
    hass: HomeAssistant, mock_unit: MockModbusUnit, service: str, data: dict[str, Any]
) -> None:
    """Test that the fan refuses to turn off."""
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    with pytest.raises(
        ServiceValidationError,
        match="The ventilation unit cannot be turned off over Modbus",
    ):
        await _call(hass, service, data)

    assert writes == []
    assert _shown(hass) == ("auto", 66)


@pytest.mark.usefixtures("init_integration")
async def test_turn_off_is_not_offered(
    hass: HomeAssistant, mock_unit: MockModbusUnit
) -> None:
    """Test that the fan does not offer the turn_off action."""
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    with pytest.raises(ServiceNotSupported):
        await _call(hass, SERVICE_TURN_OFF, {})

    assert writes == []

    assert writes == []
    assert _shown(hass) == ("auto", 66)


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("preset_mode", "expected", "shown"),
    [
        pytest.param(
            "auto",
            [
                WriteEvent("coil", BOOST, [False], WRITE_COIL),
                WriteEvent("coil", AWAY, [False], WRITE_COIL),
                WriteEvent("coil", AUTO_MODE, [True], WRITE_COIL),
            ],
            ("auto", 66),
            id="auto",
        ),
        pytest.param(
            "away",
            [
                WriteEvent("coil", BOOST, [False], WRITE_COIL),
                WriteEvent("coil", AWAY, [True], WRITE_COIL),
            ],
            ("away", None),
            id="away",
        ),
        pytest.param(
            "boost",
            [
                WriteEvent("coil", AWAY, [False], WRITE_COIL),
                WriteEvent("holding", BOOST_TIME, [1800], WRITE_REGISTER),
                WriteEvent("coil", BOOST, [True], WRITE_COIL),
            ],
            ("boost", 100),
            id="boost",
        ),
    ],
)
async def test_set_preset_mode(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    preset_mode: str,
    expected: list[WriteEvent],
    shown: tuple[str | None, int | None],
) -> None:
    """Test that each preset ends the others and leaves auto mode to auto alone."""
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    await _call(hass, SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: preset_mode})

    # The boost writes its length first, because the gateway reads back the
    # time left on a boost
    assert writes == expected
    assert _shown(hass) == shown


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("coil", "preset", "shown"),
    [
        # Coil 0x0007 is boost, coil 0x0008 is away and coil 0x0006 is auto
        # mode. Preset 0 is away, 1 low, 2 medium and 3 high.
        pytest.param({0x0007: True}, 3, ("boost", 100), id="boost"),
        # The unit moves the preset seconds after the coil turns on
        pytest.param({0x0007: True}, 2, ("boost", 100), id="boost_starting"),
        pytest.param({0x0008: True}, 0, ("away", None), id="away"),
        pytest.param({0x0008: True}, 2, ("away", None), id="away_starting"),
        # The unit leaves the preset on away for seconds after the coil turns off
        pytest.param({0x0006: True}, 0, ("auto", None), id="away_ending"),
        pytest.param({0x0006: True}, 2, ("auto", 66), id="auto"),
        pytest.param({0x0006: False}, 1, (None, 33), id="manual"),
        pytest.param({0x0006: False}, 0, (None, None), id="manual_away_ending"),
    ],
)
async def test_state_follows_the_unit(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    coil: dict[int, bool],
    preset: int,
    shown: tuple[str | None, int | None],
) -> None:
    """Test that the fan shows boost and away over auto mode."""
    # Holding register 0x0001 is the ventilation preset
    seed(mock_unit, coil={**COIL, **coil}, holding={0x0001: preset})
    await _wait(hass, freezer, SCAN_INTERVAL)

    assert _shown(hass) == shown
    # The unit is not in standby
    assert hass.states.get(FAN).state == STATE_ON


@pytest.mark.usefixtures("init_integration")
async def test_half_applied_speed_change_refreshes(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the state follows the unit when only part of a write went through."""
    mock_unit.fail_write(PRESET, IllegalDataValueError())

    with pytest.raises(
        HomeAssistantError, match="Could not write to the ComfoConnect PRO"
    ):
        await _call(hass, SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 100})
    assert _shown(hass) == ("auto", 66)
    await wait_for_write_refresh(hass, freezer)

    # Auto mode went off, but the preset stayed on medium
    assert _shown(hass) == (None, 66)


@pytest.mark.usefixtures("init_integration")
async def test_write_after_rename_refreshes(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a write still schedules a refresh after the entity is renamed."""
    renamed = "fan.ventilation"
    # A rename removes the entity and adds it back
    entity_registry.async_update_entity(FAN, new_entity_id=renamed)
    await hass.async_block_till_done()
    mock_unit.fail_write(PRESET, IllegalDataValueError())

    with pytest.raises(HomeAssistantError):
        await _call_entity(
            hass, renamed, SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 100}
        )
    await wait_for_write_refresh(hass, freezer)

    # The refresh shows that auto mode went off
    state = hass.states.get(renamed)
    assert state
    assert state.attributes[ATTR_PRESET_MODE] is None


@pytest.mark.usefixtures("init_integration")
async def test_rename_keeps_the_refresh_of_an_earlier_write(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a rename right after a write keeps the write's refresh."""
    renamed = "fan.ventilation"
    mock_unit.fail_write(PRESET, IllegalDataValueError())
    with pytest.raises(HomeAssistantError):
        await _call(hass, SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 100})

    # A rename removes the entity and adds it back
    entity_registry.async_update_entity(FAN, new_entity_id=renamed)
    await hass.async_block_till_done()
    await wait_for_write_refresh(hass, freezer)

    # The refresh shows that auto mode went off
    state = hass.states.get(renamed)
    assert state
    assert state.attributes[ATTR_PRESET_MODE] is None


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("service", "data", "shown"),
    [
        pytest.param(
            SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 33}, (None, 33), id="speed"
        ),
        pytest.param(
            SERVICE_SET_PRESET_MODE,
            {ATTR_PRESET_MODE: "boost"},
            ("boost", 100),
            id="boost",
        ),
        pytest.param(
            SERVICE_SET_PRESET_MODE,
            {ATTR_PRESET_MODE: "away"},
            ("away", None),
            id="away",
        ),
    ],
)
async def test_poll_before_the_unit_shows_a_write_keeps_it(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    service: str,
    data: dict[str, Any],
    shown: tuple[str | None, int | None],
) -> None:
    """Test that the fan shows a write until a poll after the settle time."""
    await _call(hass, service, data)
    # The unit has not applied the write yet when a poll runs right after it
    seed(mock_unit, coil=COIL, holding={0x0001: 2})  # Preset: medium
    await _poll(hass)

    assert _shown(hass) == shown

    # The refresh the write scheduled runs once the coordinator's cooldown ends
    await _wait(hass, freezer, REQUEST_REFRESH_DEFAULT_COOLDOWN)

    assert _shown(hass) == ("auto", 66)


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("service", "data", "preset"),
    [
        pytest.param(
            SERVICE_SET_PERCENTAGE,
            {ATTR_PERCENTAGE: 100},
            3,  # High
            id="manual_speed",
        ),
        pytest.param(
            SERVICE_SET_PRESET_MODE,
            {ATTR_PRESET_MODE: "away"},
            0,  # Away
            id="away",
        ),
        pytest.param(
            SERVICE_SET_PRESET_MODE,
            {ATTR_PRESET_MODE: "boost"},
            3,  # High
            id="boost",
        ),
    ],
)
async def test_auto_shows_the_speed_it_last_ran_at(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    service: str,
    data: dict[str, Any],
    preset: int,
) -> None:
    """Test that choosing auto shows the speed auto mode ran at before."""
    await _call(hass, service, data)
    seed(mock_unit, holding={0x0001: preset})  # Preset
    await wait_for_write_refresh(hass, freezer)

    await _call(hass, SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: "auto"})

    # Auto mode returns to medium, but the unit reports that only seconds later
    assert _shown(hass) == ("auto", 66)


@pytest.mark.usefixtures("init_integration")
async def test_auto_ignores_polls_before_the_unit_shows_a_write(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that a poll pairing auto mode with the old manual speed is not kept."""
    await _call(hass, SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 100})
    await wait_for_write_refresh(hass, freezer)
    assert _shown(hass) == (None, 100)
    await _wait(hass, freezer, REQUEST_REFRESH_DEFAULT_COOLDOWN)
    await _call(hass, SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: "auto"})
    # The poll reads auto mode on while the preset still reads high
    await _poll(hass)
    assert _shown(hass) == ("auto", 66)

    await _call(hass, SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 33})
    await _call(hass, SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: "auto"})

    assert _shown(hass) == ("auto", 66)


async def test_unload_cancels_the_refresh_after_a_write(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test that unloading the entry cancels the refresh a write scheduled."""
    await _call(hass, SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: "away"})

    await hass.config_entries.async_unload(init_integration.entry_id)

    # The test fails at teardown if the refresh is still scheduled
    assert init_integration.state is ConfigEntryState.NOT_LOADED


async def test_write_finishing_after_unload_schedules_no_refresh(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test that a write still running at unload schedules no refresh."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def _slow_write(_controls: Controls, _on: bool) -> None:
        started.set()
        await release.wait()

    with patch.object(Controls, "async_write_away_function", _slow_write):
        task = hass.async_create_task(
            _call(hass, SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: "away"})
        )
        await started.wait()
        await hass.config_entries.async_unload(init_integration.entry_id)
        release.set()
        await task

    # The test fails at teardown if the write scheduled a refresh
    assert init_integration.state is ConfigEntryState.NOT_LOADED


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("data", "expected", "shown"),
    [
        pytest.param(
            {ATTR_PERCENTAGE: 100},
            [
                WriteEvent("coil", BOOST, [False], WRITE_COIL),
                WriteEvent("coil", AWAY, [False], WRITE_COIL),
                WriteEvent("coil", AUTO_MODE, [False], WRITE_COIL),
                WriteEvent("holding", PRESET, [3], WRITE_REGISTER),  # High
            ],
            (None, 100),
            id="percentage",
        ),
        pytest.param(
            {ATTR_PERCENTAGE: 100, ATTR_PRESET_MODE: "away"},
            [
                WriteEvent("coil", BOOST, [False], WRITE_COIL),
                WriteEvent("coil", AWAY, [True], WRITE_COIL),
            ],
            ("away", None),
            id="preset_mode",
        ),
        pytest.param({}, [], ("auto", 66), id="nothing"),
    ],
)
async def test_turn_on(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    data: dict[str, Any],
    expected: list[WriteEvent],
    shown: tuple[str | None, int | None],
) -> None:
    """Test that turning on applies the preset mode first, else the percentage."""
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    await _call(hass, SERVICE_TURN_ON, data)

    assert writes == expected
    assert _shown(hass) == shown


@pytest.mark.usefixtures("init_integration")
async def test_auto_speed_skips_the_poll_right_after_a_boost(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the poll right after a boost ends does not set the auto speed."""
    # A boost runs on top of auto mode. Coil 0x0007 is boost and holding
    # register 0x0001 is the preset, with 3 for high.
    seed(mock_unit, coil={**COIL, 0x0007: True}, holding={0x0001: 3})
    await _wait(hass, freezer, SCAN_INTERVAL)
    assert _shown(hass) == ("boost", 100)
    # The boost coil turned off, but the preset register still reads high
    seed(mock_unit, coil=COIL)
    await _wait(hass, freezer, SCAN_INTERVAL)
    assert _shown(hass) == ("auto", 100)
    await _call(hass, SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 33})

    await _call(hass, SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: "auto"})

    assert _shown(hass) == ("auto", 66)


@pytest.mark.parametrize(
    ("standby", "state"),
    [
        pytest.param(True, STATE_OFF, id="standby"),
        pytest.param(False, STATE_ON, id="running"),
    ],
)
async def test_off_while_in_standby(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    standby: bool,
    state: str,
) -> None:
    """Test that the fan shows off while the unit is in standby."""
    seed(mock_unit, discrete={0x0002: standby})  # Standby
    await _wait(hass, freezer, SCAN_INTERVAL)

    assert hass.states.get(FAN).state == state


@pytest.mark.usefixtures("init_integration")
async def test_standby_shows_no_speed(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the fan shows 0 % in standby, even right after a speed write."""
    await _call(hass, SERVICE_SET_PERCENTAGE, {ATTR_PERCENTAGE: 100})
    seed(mock_unit, discrete={0x0002: True})  # Standby
    # The poll comes within the settle window, which keeps the written speed
    await _poll(hass)

    assert hass.states.get(FAN).attributes[ATTR_PERCENTAGE] == 0


@pytest.mark.usefixtures("init_integration")
async def test_turn_on_in_standby(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that a bare turn on in standby asks to end standby at the unit."""
    seed(mock_unit, discrete={0x0002: True})  # Standby
    await _wait(hass, freezer, SCAN_INTERVAL)
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    with pytest.raises(ServiceValidationError) as exc_info:
        await _call(hass, SERVICE_TURN_ON, {})

    assert exc_info.value.translation_key == "in_standby"
    assert writes == []

    await _call(hass, SERVICE_TURN_ON, {ATTR_PERCENTAGE: 33})

    # A speed still gets written in standby
    assert writes[-1] == WriteEvent("holding", PRESET, [1], WRITE_REGISTER)  # Low


@pytest.mark.usefixtures("init_integration")
async def test_unavailable_while_the_status_read_fails(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the fan is unavailable while the status read fails."""
    # Discrete input 0x0001 is the first entry of the status block
    mock_unit.fail_read(
        address(0x0001), IllegalDataAddressError(), register_type="discrete"
    )
    await _wait(hass, freezer, SCAN_INTERVAL)

    # The fan reads standby from the status block
    assert hass.states.get(FAN).state == STATE_UNAVAILABLE
