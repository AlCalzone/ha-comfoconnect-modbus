"""Tests for the Zehnder ComfoConnect PRO sensor platform."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from modbus_connection.mock import MockModbusUnit
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from pytest_homeassistant.typing import WebSocketGenerator
from syrupy.assertion import SnapshotAssertion

from custom_components.comfoconnect_modbus.const import DOMAIN, SCAN_INTERVAL
from homeassistant.const import STATE_UNKNOWN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component

from . import INPUT, seed, setup_integration

CO2_ZONE_1 = "sensor.comfoair_co2_zone_1_carbon_dioxide"
CO2_ZONE_2 = "sensor.comfoair_co2_zone_2_carbon_dioxide"


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Run the next regular poll."""
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _remove_device(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, device_id: str
) -> bool:
    """Delete a device like the device page does, and return whether it worked."""
    assert await async_setup_component(hass, "config", {})
    client = await hass_ws_client(hass)
    response = await client.remove_device(device_id)
    await hass.async_block_till_done()
    return bool(response["success"])


def _device_id(entity_registry: er.EntityRegistry, entity_id: str) -> str:
    """Return the ID of the device that holds ``entity_id``."""
    entity = entity_registry.async_get(entity_id)
    assert entity
    assert entity.device_id
    return entity.device_id


@pytest.fixture
def platforms() -> list[Platform]:
    """Set up only the sensor platform."""
    return [Platform.SENSOR]


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_sensors(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    init_integration: MockConfigEntry,
) -> None:
    """Test that all sensors get created with their states."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


async def test_co2_zone_added_when_it_reports(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that a CO₂ zone sensor gets created when it first reports."""
    assert hass.states.get(CO2_ZONE_2) is None

    seed(mock_unit, input_registers={0x0013: 455})  # CO₂ zone 2
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(CO2_ZONE_2).state == "455"
    entity = entity_registry.async_get(CO2_ZONE_2)
    assert entity
    zone = device_registry.async_get(entity.device_id)
    assert zone
    assert zone.name == "CO₂ zone 2"
    gateway = device_registry.async_get_device_by_identifier(
        (DOMAIN, init_integration.entry_id), init_integration.entry_id
    )
    assert gateway
    assert zone.parent_device_id == gateway.id


@pytest.mark.usefixtures("mock_get_unit")
async def test_room_sensors_added_when_they_report(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    mock_unit: MockModbusUnit,
    platforms: list[Platform],
) -> None:
    """Test that room sensors get created when they first report."""
    # Room temperature and room humidity
    seed(mock_unit, input_registers={0x0008: 0, 0x000D: 0})
    await setup_integration(hass, mock_config_entry, platforms)

    assert hass.states.get("sensor.comfoair_room_temperature") is None
    assert hass.states.get("sensor.comfoair_room_humidity") is None
    assert hass.states.get("sensor.comfoair_extract_air_temperature").state == "21.8"

    seed(mock_unit, input_registers={0x0008: 215, 0x000D: 48})
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.comfoair_room_temperature").state == "21.5"
    assert hass.states.get("sensor.comfoair_room_humidity").state == "48"


@pytest.mark.parametrize(
    ("code", "state"),
    [
        pytest.param(0, "none", id="empty"),
        pytest.param(36, STATE_UNKNOWN, id="unlisted"),
        pytest.param(101, "comfonet_err", id="listed"),
    ],
)
async def test_active_error_states(
    hass: HomeAssistant,
    mock_unit: MockModbusUnit,
    init_integration: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    code: int,
    state: str,
) -> None:
    """Test that an alarm slot shows none, the alarm, or unknown."""
    seed(mock_unit, input_registers={**INPUT, 0x0002: code})  # Alarm slot 1
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.comfoair_active_error_1").state == state


async def test_co2_zone_reading_zero_is_unknown(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that a CO₂ zone reading 0 shows unknown."""
    seed(mock_unit, input_registers={0x0012: 0})  # CO₂ zone 1
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert (
        hass.states.get("sensor.comfoair_co2_zone_1_carbon_dioxide").state
        == STATE_UNKNOWN
    )


async def test_co2_zone_device_survives_a_reload(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that a CO₂ zone keeps its device and name across a reload."""
    seed(mock_unit, input_registers={0x0013: 455})  # CO₂ zone 2
    assert await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()
    entity = entity_registry.async_get(CO2_ZONE_2)
    assert entity
    device_id = entity.device_id

    assert await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()

    entity = entity_registry.async_get(CO2_ZONE_2)
    assert entity
    assert entity.device_id == device_id
    zone = device_registry.async_get(device_id)
    assert zone
    assert zone.name == "CO₂ zone 2"
    assert hass.states.get(CO2_ZONE_2).state == "455"


async def test_co2_zone_returns_after_a_reload_while_absent(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that a CO₂ zone keeps its entity and device when it reports after a reload."""
    seed(mock_unit, input_registers={0x0013: 455})  # CO₂ zone 2
    assert await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()
    entity = entity_registry.async_get(CO2_ZONE_2)
    assert entity
    device_id = entity.device_id

    # A zone reading 0 has no sensor, so the reload skips it
    seed(mock_unit, input_registers={0x0013: 0})  # CO₂ zone 2
    assert await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(CO2_ZONE_2).attributes.get("restored")

    seed(mock_unit, input_registers={0x0013: 455})  # CO₂ zone 2
    freezer.tick(timedelta(seconds=SCAN_INTERVAL))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(CO2_ZONE_2).state == "455"
    entity = entity_registry.async_get(CO2_ZONE_2)
    assert entity
    assert entity.device_id == device_id
    zone = device_registry.async_get(device_id)
    assert zone
    assert zone.name == "CO₂ zone 2"
    gateway = device_registry.async_get_device_by_identifier(
        (DOMAIN, init_integration.entry_id), init_integration.entry_id
    )
    assert gateway
    assert zone.parent_device_id == gateway.id


async def test_remove_silent_co2_zone_device(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that a CO₂ zone device can be deleted once its zone reads no CO₂."""
    device_id = _device_id(entity_registry, CO2_ZONE_1)
    seed(mock_unit, input_registers={0x0012: 0})  # CO₂ zone 1
    await _poll(hass, freezer)

    assert await _remove_device(hass, hass_ws_client, device_id)

    assert device_registry.async_get(device_id) is None
    assert entity_registry.async_get(CO2_ZONE_1) is None
    assert hass.states.get(CO2_ZONE_1) is None
    # Zone 1 stays deleted while it reads 0
    await _poll(hass, freezer)
    assert hass.states.get(CO2_ZONE_1) is None


async def test_removed_co2_zone_returns_when_it_reports(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that a deleted CO₂ zone gets its device back when it reports again."""
    seed(mock_unit, input_registers={0x0012: 0})  # CO₂ zone 1
    await _poll(hass, freezer)
    assert await _remove_device(
        hass, hass_ws_client, _device_id(entity_registry, CO2_ZONE_1)
    )

    seed(mock_unit, input_registers={0x0012: 702})  # CO₂ zone 1
    await _poll(hass, freezer)

    assert hass.states.get(CO2_ZONE_1).state == "702"
    zone = device_registry.async_get(_device_id(entity_registry, CO2_ZONE_1))
    assert zone
    assert zone.name == "CO₂ zone 1"


async def test_remove_reporting_co2_zone_device_refused(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a CO₂ zone device can't be deleted while its zone reports."""
    device_id = _device_id(entity_registry, CO2_ZONE_1)

    assert not await _remove_device(hass, hass_ws_client, device_id)

    assert device_registry.async_get(device_id)
    assert hass.states.get(CO2_ZONE_1).state == "640"


async def test_remove_gateway_device_refused(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_registry: dr.DeviceRegistry,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the gateway's device can't be deleted."""
    gateway = device_registry.async_get_device_by_identifier(
        (DOMAIN, init_integration.entry_id), init_integration.entry_id
    )
    assert gateway

    assert not await _remove_device(hass, hass_ws_client, gateway.id)

    assert device_registry.async_get(gateway.id)


async def test_remove_co2_zone_device_of_unloaded_entry(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a CO₂ zone device of an unloaded entry can be deleted."""
    device_id = _device_id(entity_registry, CO2_ZONE_1)
    assert await hass.config_entries.async_unload(init_integration.entry_id)

    # Zone 1 still reports. An unloaded entry can't tell.
    assert await _remove_device(hass, hass_ws_client, device_id)

    assert device_registry.async_get(device_id) is None


async def test_removed_disabled_co2_zone_returns_when_it_reports(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that a deleted CO₂ zone with a disabled sensor comes back when it reports."""
    entity_registry.async_update_entity(
        CO2_ZONE_1, disabled_by=er.RegistryEntryDisabler.USER
    )
    assert await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()
    # The disabled sensor has a registry entry but no state
    assert hass.states.get(CO2_ZONE_1) is None
    seed(mock_unit, input_registers={0x0012: 0})  # CO₂ zone 1
    await _poll(hass, freezer)
    assert await _remove_device(
        hass, hass_ws_client, _device_id(entity_registry, CO2_ZONE_1)
    )
    assert entity_registry.async_get(CO2_ZONE_1) is None

    seed(mock_unit, input_registers={0x0012: 702})  # CO₂ zone 1
    await _poll(hass, freezer)

    entity = entity_registry.async_get(CO2_ZONE_1)
    assert entity
    # The entity registry restores the settings of a deleted entity
    assert entity.disabled_by is er.RegistryEntryDisabler.USER


async def test_renamed_co2_zone_sensor_not_added_twice(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
) -> None:
    """Test that renaming a CO₂ zone sensor keeps it from being added again."""
    entity_registry.async_update_entity(CO2_ZONE_1, new_entity_id="sensor.bedroom_co2")
    await hass.async_block_till_done()

    await _poll(hass, freezer)

    assert hass.states.get("sensor.bedroom_co2").state == "640"
    assert hass.states.get(CO2_ZONE_1) is None
    assert "does not generate unique IDs" not in caplog.text
