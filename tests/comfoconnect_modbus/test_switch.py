"""Tests for the Zehnder ComfoConnect PRO switch platform."""

from datetime import timedelta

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
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from . import seed, setup_integration, wait_for_write_refresh

COMFOCOOL = "switch.comfoair_comfocool"
COMFOCOOL_COIL = address(0x0009)  # Coil: ComfoCool may cool
# Modbus function code
WRITE_COIL = 0x05


@pytest.fixture
def platforms() -> list[Platform]:
    """Set up only the switch platform."""
    return [Platform.SWITCH]


@pytest.fixture(autouse=True)
def freeze_before_setup(freezer: FrozenDateTimeFactory) -> None:
    """Freeze the clock so the first poll comes `SCAN_INTERVAL` after setup."""


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Run the next regular poll."""
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _switch(hass: HomeAssistant, service: str) -> None:
    """Call ``service`` on the ComfoCool switch."""
    await hass.services.async_call(
        SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: COMFOCOOL}, blocking=True
    )


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_switches(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the switches get created with their state."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.usefixtures("init_integration")
async def test_comfocool_disabled_by_default(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test that the ComfoCool switch starts disabled."""
    entry = entity_registry.async_get(COMFOCOOL)

    assert entry is not None
    # The coil reads on without a ComfoCool fitted
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(COMFOCOOL) is None


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "mock_get_unit")
@pytest.mark.parametrize(
    ("before", "service", "after"),
    [
        pytest.param(True, SERVICE_TURN_OFF, False, id="off"),
        pytest.param(False, SERVICE_TURN_ON, True, id="on"),
    ],
)
async def test_turn_on_and_off(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_unit: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    platforms: list[Platform],
    before: bool,
    service: str,
    after: bool,
) -> None:
    """Test that the switch writes its coil and shows once the unit reports it."""
    seed(mock_unit, coil={0x0009: before})  # ComfoCool
    await setup_integration(hass, mock_config_entry, platforms)
    writes: list[WriteEvent] = []
    mock_unit.on_write(writes.append)

    await _switch(hass, service)

    assert writes == [WriteEvent("coil", COMFOCOOL_COIL, [after], WRITE_COIL)]
    # The switch shows what the unit reports, so the change shows after the
    # refresh the write scheduled
    assert hass.states.get(COMFOCOOL).state == (STATE_ON if before else STATE_OFF)
    await wait_for_write_refresh(hass, freezer)
    assert hass.states.get(COMFOCOOL).state == (STATE_ON if after else STATE_OFF)


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_failed_settings_read(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the switch is unavailable while the settings read fails."""
    # The first register of the settings block
    mock_unit.fail_read(
        address(0x0001), IllegalDataAddressError(), register_type="holding"
    )
    await _poll(hass, freezer)

    # The ComfoCool switch belongs to the settings block
    assert hass.states.get(COMFOCOOL).state == STATE_UNAVAILABLE


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_refused_write(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that a write the gateway refuses raises and the state stays."""
    mock_unit.fail_write(COMFOCOOL_COIL, IllegalDataValueError(), register_type="coil")

    with pytest.raises(
        HomeAssistantError, match="Could not write to the ComfoConnect PRO"
    ):
        await _switch(hass, SERVICE_TURN_OFF)
    await wait_for_write_refresh(hass, freezer)

    # The refresh after the refused write reads the coil unchanged
    assert hass.states.get(COMFOCOOL).state == STATE_ON


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_unavailable_while_comfocool_is_missing(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the switch is unavailable while the ComfoCool is not detected."""
    # Alarm slot 2: ComfoCool was present and is no longer detected
    seed(mock_unit, input_registers={0x0003: 75})
    await _poll(hass, freezer)

    assert hass.states.get(COMFOCOOL).state == STATE_UNAVAILABLE

    seed(mock_unit, input_registers={0x0003: 0})  # Alarm slot 2: empty
    await _poll(hass, freezer)

    assert hass.states.get(COMFOCOOL).state == STATE_ON


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_unavailable_while_the_status_read_fails(
    hass: HomeAssistant, mock_unit: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the switch is unavailable while its alarm can't be read."""
    # Input register 0x0001 is the first register of the status block
    mock_unit.fail_read(
        address(0x0001), IllegalDataAddressError(), register_type="input"
    )
    await _poll(hass, freezer)

    # The settings block still reads, but the ComfoCool alarm is unknown
    assert hass.states.get(COMFOCOOL).state == STATE_UNAVAILABLE
