"""Tests for the Zehnder ComfoConnect PRO integration setup."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Generator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, _patch, patch

from comfoconnect_pro_modbus.model import address
from freezegun.api import FrozenDateTimeFactory
from modbus_connection import (
    GatewayPathUnavailableError,
    GatewayTargetError,
    IllegalDataAddressError,
    ModbusConnectionError,
    ModbusSerialParams,
    ModbusTcpParams,
    ModbusUnit,
)
from modbus_connection.mock import MockModbusConnection, MockModbusUnit
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from syrupy.assertion import SnapshotAssertion

from custom_components.comfoconnect_modbus.config_flow import (
    STEP_RECONFIGURE_SERIAL,
    STEP_RECONFIGURE_TCP,
)
from custom_components.comfoconnect_modbus.const import (
    CONF_BAUDRATE,
    CONF_UNIT_ID,
    DOMAIN,
    SCAN_INTERVAL,
    TYPE_SERIAL,
)
from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import (
    SOURCE_IGNORE,
    SOURCE_USER,
    ConfigEntryState,
    ConfigFlowResult,
)
from homeassistant.const import CONF_DEVICE, CONF_HOST, STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from . import (
    INPUT,
    MOCK_ENTRY_DATA,
    MOCK_SERIAL_ENTRY_DATA,
    MOCK_SERIAL_INPUT,
    MOCK_TCP_INPUT,
    MOCK_UUID,
    OTHER_UUID,
    seed,
    seed_gateway,
)

_SCAN = timedelta(seconds=SCAN_INTERVAL)
AIRFLOW = "sensor.comfoair_airflow"


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Run the next poll."""
    freezer.tick(_SCAN)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_setup_and_unload(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_get_unit: MagicMock,
) -> None:
    """Test that the entry sets up and unloads."""
    assert init_integration.state is ConfigEntryState.LOADED
    mock_get_unit.assert_called_once_with(
        hass,
        init_integration,
        ModbusTcpParams(host="192.168.1.100", port=502),
        1,
    )

    await hass.config_entries.async_unload(init_integration.entry_id)
    assert init_integration.state is ConfigEntryState.NOT_LOADED


async def test_setup_adds_every_platform(
    entity_registry: er.EntityRegistry, init_integration: MockConfigEntry
) -> None:
    """Test that setup adds the entities of every platform."""
    entries = er.async_entries_for_config_entry(
        entity_registry, init_integration.entry_id
    )

    # Each platform in `PLATFORMS` adds at least one entity
    assert {entry.domain for entry in entries} == {
        Platform.BINARY_SENSOR,
        Platform.BUTTON,
        Platform.FAN,
        Platform.NUMBER,
        Platform.SELECT,
        Platform.SENSOR,
        Platform.SWITCH,
    }


@pytest.mark.parametrize("platforms", [[]])
async def test_setup_over_serial(
    hass: HomeAssistant,
    mock_get_unit: MagicMock,
    platforms: list[Platform],
) -> None:
    """Test that a serial entry connects with its serial settings."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_SERIAL_ENTRY_DATA)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.LOADED
    mock_get_unit.assert_called_once_with(
        hass,
        entry,
        ModbusSerialParams(
            device="/dev/ttyUSB0", baudrate=19200, parity="E", stopbits=1
        ),
        1,
    )


@pytest.mark.usefixtures("mock_get_unit")
@pytest.mark.parametrize("platforms", [[]])
@pytest.mark.parametrize(
    ("uuid", "unique_id"),
    [
        pytest.param(MOCK_UUID, MOCK_UUID, id="answers"),
        pytest.param(None, None, id="no_answer"),
    ],
)
async def test_setup_adds_the_uuid_to_an_entry_without_one(
    hass: HomeAssistant,
    mock_gateway_uuid: AsyncMock,
    platforms: list[Platform],
    uuid: str | None,
    unique_id: str | None,
) -> None:
    """Test that setup makes the gateway's UUID the unique ID of a TCP entry."""
    mock_gateway_uuid.return_value = uuid
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    mock_gateway_uuid.assert_called_once_with("192.168.1.100")
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == unique_id


@pytest.mark.usefixtures("mock_get_unit")
@pytest.mark.parametrize("platforms", [[]])
async def test_setup_keeps_a_uuid_another_entry_has(
    hass: HomeAssistant,
    platforms: list[Platform],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that setup leaves the unique ID alone when another entry has the UUID."""
    MockConfigEntry(
        domain=DOMAIN,
        data={**MOCK_ENTRY_DATA, CONF_HOST: "comfoconnectpro.local"},
        unique_id=MOCK_UUID,
    ).add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id is None
    assert (
        "Another entry already has the ComfoConnect PRO at 192.168.1.100" in caplog.text
    )


@pytest.mark.usefixtures("mock_get_unit")
@pytest.mark.parametrize("platforms", [[]])
@pytest.mark.parametrize(
    ("data", "unique_id"),
    [
        pytest.param(MOCK_ENTRY_DATA, MOCK_UUID, id="has_uuid"),
        # RS-485 has no network to ask for the UUID
        pytest.param(MOCK_SERIAL_ENTRY_DATA, None, id="serial"),
    ],
)
async def test_setup_does_not_ask_for_the_uuid(
    hass: HomeAssistant,
    mock_gateway_uuid: AsyncMock,
    platforms: list[Platform],
    data: dict[str, Any],
    unique_id: str | None,
) -> None:
    """Test that setup asks for the UUID only for a TCP entry without one."""
    entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id=unique_id)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.state is ConfigEntryState.LOADED
    mock_gateway_uuid.assert_not_called()


@pytest.mark.usefixtures("mock_get_unit")
@pytest.mark.parametrize("platforms", [[]])
async def test_setup_replaces_an_ignored_discovery(
    hass: HomeAssistant, platforms: list[Platform]
) -> None:
    """Test that the entry takes the UUID from an ignored discovery of the gateway."""
    ignored = MockConfigEntry(
        domain=DOMAIN, source=SOURCE_IGNORE, data={}, unique_id=MOCK_UUID
    )
    ignored.add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.unique_id == MOCK_UUID
    assert hass.config_entries.async_get_entry(ignored.entry_id) is None


@pytest.mark.usefixtures("mock_get_unit")
@pytest.mark.parametrize("platforms", [[]])
async def test_setup_does_not_wait_for_the_uuid(
    hass: HomeAssistant, mock_gateway_uuid: AsyncMock, platforms: list[Platform]
) -> None:
    """Test that setup finishes while the gateway's UUID is still unknown."""
    answer = asyncio.Event()

    async def _wait_for_answer(host: str) -> str:
        await answer.wait()
        return MOCK_UUID

    mock_gateway_uuid.side_effect = _wait_for_answer
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA)
    entry.add_to_hass(hass)

    # The timeout fails the test if setup waits for the answer
    async with asyncio.timeout(5):
        assert await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id is None

    answer.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.unique_id == MOCK_UUID


@pytest.mark.usefixtures("mock_get_unit")
@pytest.mark.parametrize("platforms", [[]])
@pytest.mark.parametrize(
    ("changes", "unique_id"),
    [
        # A reconfigure onto another host commits before the reload
        pytest.param(
            {"data": {**MOCK_ENTRY_DATA, CONF_HOST: "192.168.1.101"}},
            None,
            id="new_data",
        ),
        # A reconfigure that read the new host's UUID itself
        pytest.param({"unique_id": OTHER_UUID}, OTHER_UUID, id="new_unique_id"),
    ],
)
async def test_setup_drops_the_uuid_of_a_reconfigured_entry(
    hass: HomeAssistant,
    mock_gateway_uuid: AsyncMock,
    platforms: list[Platform],
    changes: dict[str, Any],
    unique_id: str | None,
) -> None:
    """Test that a UUID read for the old settings doesn't land on the entry."""
    answer = asyncio.Event()

    async def _wait_for_answer(host: str) -> str:
        await answer.wait()
        return MOCK_UUID

    mock_gateway_uuid.side_effect = _wait_for_answer
    ignored = MockConfigEntry(
        domain=DOMAIN, source=SOURCE_IGNORE, data={}, unique_id=MOCK_UUID
    )
    ignored.add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)

    hass.config_entries.async_update_entry(entry, **changes)
    answer.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.unique_id == unique_id
    # The stale UUID must not remove the user's ignored discovery either
    assert hass.config_entries.async_get_entry(ignored.entry_id) is ignored


@pytest.mark.usefixtures("mock_get_unit")
@pytest.mark.parametrize("platforms", [[]])
async def test_setup_drops_the_uuid_when_reconfigured_during_cleanup(
    hass: HomeAssistant, platforms: list[Platform]
) -> None:
    """Test that a reconfigure during the ignored-entry removal keeps the UUID off."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA)
    new_data = {**MOCK_ENTRY_DATA, CONF_HOST: "192.168.1.101"}

    async def _reconfigure_meanwhile(hass: HomeAssistant, unique_id: str) -> None:
        hass.config_entries.async_update_entry(entry, data=new_data)

    entry.add_to_hass(hass)
    with patch(
        "custom_components.comfoconnect_modbus.async_remove_ignored_entry",
        side_effect=_reconfigure_meanwhile,
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.data == new_data
    assert entry.unique_id is None


async def test_device_info(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    snapshot: SnapshotAssertion,
    init_integration: MockConfigEntry,
) -> None:
    """Test that the gateway gets added to the device registry."""
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, init_integration.entry_id), init_integration.entry_id
    )
    assert device == snapshot


@pytest.mark.usefixtures("mock_get_unit")
async def test_setup_retries_when_unreachable(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that setup retries when the gateway is unreachable."""
    mock_unit.fail_requests(ModbusConnectionError())
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.usefixtures("mock_get_unit")
async def test_setup_retries_without_ventilation_unit(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that setup retries when the gateway has no ventilation unit."""
    seed(mock_unit, input_registers={0x0001: 50})  # Connection state
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.reason == (
        "The ComfoConnect PRO does not reach a supported ventilation unit "
        "(connection state 50)"
    )


async def test_failed_component_goes_unavailable(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that only the entities of a failed read go unavailable."""
    # Airflow, the first register of the sensor block
    mock_unit.fail_read(
        address(0x0007), IllegalDataAddressError(), register_type="input"
    )
    await _tick(hass, freezer)

    assert hass.states.get(AIRFLOW).state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.comfoair_active_error_1").state == (
        "filter_warning_flag"
    )

    mock_unit.fail_read(address(0x0007), None, register_type="input")
    await _tick(hass, freezer)

    assert hass.states.get(AIRFLOW).state == "175"


async def test_dead_link_makes_everything_unavailable(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that entities go unavailable while the link is down."""
    mock_unit.fail_requests(ModbusConnectionError("socket closed"))
    await _tick(hass, freezer)

    assert hass.states.get(AIRFLOW).state == STATE_UNAVAILABLE
    assert "Lost the Modbus link to the ComfoConnect PRO" in caplog.text

    mock_unit.fail_requests(None)
    await _tick(hass, freezer)

    assert hass.states.get(AIRFLOW).state == "175"


async def test_every_component_failing_marks_the_poll_failed(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the poll fails when every read fails."""
    error = IllegalDataAddressError()
    # The first registers of the status, sensor and settings blocks
    mock_unit.fail_read(address(0x0001), error, register_type="input")
    mock_unit.fail_read(address(0x0007), error, register_type="input")
    mock_unit.fail_read(address(0x0001), error, register_type="holding")
    await _tick(hass, freezer)

    assert hass.states.get(AIRFLOW).state == STATE_UNAVAILABLE
    assert "The ComfoConnect PRO refused every read" in caplog.text


async def test_lost_ventilation_unit_makes_everything_unavailable(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that entities go unavailable while the ventilation unit is lost."""
    seed(mock_unit, input_registers={0x0001: 7})  # Connection state
    await _tick(hass, freezer)

    assert hass.states.get(AIRFLOW).state == STATE_UNAVAILABLE

    seed(mock_unit, input_registers=INPUT)
    await _tick(hass, freezer)

    assert hass.states.get(AIRFLOW).state == "175"


async def test_lost_ventilation_unit_stays_lost_until_status_reads_again(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
) -> None:
    """Test that a lost unit stays unavailable while only the status read fails."""
    seed(mock_unit, input_registers={0x0001: 7})  # Connection state
    await _tick(hass, freezer)
    seed(mock_unit, input_registers=INPUT)
    # The first register of the status block
    mock_unit.fail_read(
        address(0x0001), IllegalDataAddressError(), register_type="input"
    )
    await _tick(hass, freezer)

    assert hass.states.get(AIRFLOW).state == STATE_UNAVAILABLE

    mock_unit.fail_read(address(0x0001), None, register_type="input")
    await _tick(hass, freezer)

    assert hass.states.get(AIRFLOW).state == "175"


async def test_setup_fails_when_the_link_is_held_with_other_settings(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that setup fails when the link is in use with other settings."""
    mock_config_entry.add_to_hass(hass)
    placeholders = {
        "endpoint": "192.168.1.100:502",
        "existing_params": "port 503",
        "params": "port 502",
    }
    with patch(
        "custom_components.comfoconnect_modbus.async_get_unit",
        side_effect=HomeAssistantError(
            translation_domain="modbus",
            translation_key="device_in_use",
            translation_placeholders=placeholders,
        ),
    ):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    assert mock_config_entry.error_reason_translation_domain == "modbus"
    assert mock_config_entry.error_reason_translation_key == "device_in_use"
    assert mock_config_entry.error_reason_translation_placeholders == placeholders


@pytest.mark.parametrize("error", [GatewayPathUnavailableError, GatewayTargetError])
async def test_gateway_refusing_every_read_reports_no_path(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_unit: MockModbusUnit,
    error: type[Exception],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the poll reports no path when the gateway refuses every read."""
    # The first registers of the status, sensor and settings blocks
    mock_unit.fail_read(address(0x0001), error(), register_type="discrete")
    mock_unit.fail_read(address(0x0007), error(), register_type="input")
    mock_unit.fail_read(address(0x0001), error(), register_type="holding")
    await _tick(hass, freezer)

    assert hass.states.get(AIRFLOW).state == STATE_UNAVAILABLE
    assert "The ComfoConnect PRO has no path to the ventilation unit" in caplog.text


def _bus(_params: ModbusSerialParams | ModbusTcpParams) -> MockModbusConnection:
    """Return a new RS-485 bus with gateways on unit IDs 1 to 3."""
    connection = MockModbusConnection()
    seed_gateway(connection.for_unit(1))
    seed_gateway(connection.for_unit(2))
    seed_gateway(connection.for_unit(3))
    # The gateway on unit ID 3 does not reach a ventilation unit
    seed(connection.for_unit(3), input_registers={0x0001: 50})  # Connection state
    return connection


@pytest.fixture
def connection_class() -> Generator[MagicMock]:
    """Patch `ModbusConnection` in core's modbus helper to open a new bus."""
    # Each call returns a new bus, because a closed mock connection stays closed
    with patch(
        "homeassistant.components.modbus.connection.ModbusConnection",
        side_effect=_bus,
    ) as connection_class:
        yield connection_class


async def test_two_gateways_share_one_serial_connection(
    hass: HomeAssistant, connection_class: MagicMock
) -> None:
    """Test that two gateways on one serial port share a connection."""
    first = MockConfigEntry(domain=DOMAIN, data=MOCK_SERIAL_ENTRY_DATA)
    second = MockConfigEntry(
        domain=DOMAIN, data={**MOCK_SERIAL_ENTRY_DATA, CONF_UNIT_ID: 2}
    )
    for entry in (first, second):
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert first.state is ConfigEntryState.LOADED
    assert second.state is ConfigEntryState.LOADED
    connection_class.assert_called_once()


async def _set_up(hass: HomeAssistant, *datas: dict[str, Any]) -> list[MockConfigEntry]:
    """Set up an entry for each of ``datas``."""
    entries = [MockConfigEntry(domain=DOMAIN, data=data) for data in datas]
    for entry in entries:
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entries


async def _reconfigure_serial(
    hass: HomeAssistant, entry: MockConfigEntry, user_input: dict[str, Any]
) -> ConfigFlowResult:
    """Reconfigure ``entry`` onto the serial link settings in ``user_input``."""
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": STEP_RECONFIGURE_SERIAL}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    return result


async def test_relink_onto_new_line_settings(
    hass: HomeAssistant, connection_class: MagicMock
) -> None:
    """Test that new line settings replace the ones the entry held."""
    (entry,) = await _set_up(hass, MOCK_SERIAL_ENTRY_DATA)

    result = await _reconfigure_serial(
        hass, entry, {**MOCK_SERIAL_INPUT, CONF_BAUDRATE: "9600"}
    )

    # The probe succeeds only because the entry released its hold on the old
    # settings, which the shared connection would refuse to mix
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_BAUDRATE] == 9600
    assert entry.state is ConfigEntryState.LOADED
    assert connection_class.call_args.args[0].baudrate == 9600
    # The first setup, the probe and the reload each open the port once
    assert connection_class.call_count == 3


async def test_relink_refused_while_another_entry_holds_the_port(
    hass: HomeAssistant, connection_class: MagicMock
) -> None:
    """Test that new line settings fail while another entry holds the port."""
    first, second = await _set_up(
        hass, MOCK_SERIAL_ENTRY_DATA, {**MOCK_SERIAL_ENTRY_DATA, CONF_UNIT_ID: 2}
    )

    result = await _reconfigure_serial(
        hass, first, {**MOCK_SERIAL_INPUT, CONF_BAUDRATE: "9600"}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "link_in_use"}
    assert result["description_placeholders"] == {"endpoint": "/dev/ttyUSB0"}
    # The entry is set back up on its old settings
    assert first.data == MOCK_SERIAL_ENTRY_DATA
    assert first.state is ConfigEntryState.LOADED
    assert second.state is ConfigEntryState.LOADED


@pytest.mark.parametrize(
    ("user_input", "connections"),
    [
        # Unit IDs share one link, so the entry keeps its connection
        pytest.param({**MOCK_SERIAL_INPUT, CONF_UNIT_ID: 3}, 1, id="same_link"),
        # The probe opens its own connection to the other port
        pytest.param(
            {**MOCK_SERIAL_INPUT, CONF_DEVICE: "/dev/ttyUSB1", CONF_UNIT_ID: 3},
            2,
            id="other_port",
        ),
        # The entry releases the port for the probe, then gets set back up
        pytest.param(
            {**MOCK_SERIAL_INPUT, CONF_BAUDRATE: "9600", CONF_UNIT_ID: 3},
            3,
            id="new_line_settings",
        ),
    ],
)
async def test_failed_relink_keeps_the_entry(
    hass: HomeAssistant,
    connection_class: MagicMock,
    user_input: dict[str, Any],
    connections: int,
) -> None:
    """Test that a failed probe leaves the entry loaded on its old settings."""
    (entry,) = await _set_up(hass, MOCK_SERIAL_ENTRY_DATA)

    result = await _reconfigure_serial(hass, entry, user_input)

    assert result["errors"] == {"base": "no_ventilation_unit"}
    assert entry.data == MOCK_SERIAL_ENTRY_DATA
    assert entry.state is ConfigEntryState.LOADED
    # The entry is unloaded only when it holds the port with other line settings
    assert connection_class.call_count == connections


def _patch_probe(
    hook: Callable[[], Awaitable[None]],
) -> _patch[MagicMock]:
    """Patch the config flow's probe to run ``hook`` before it connects."""
    probe = async_get_temporary_unit

    @asynccontextmanager
    async def _probe(
        hass: HomeAssistant,
        params: ModbusSerialParams | ModbusTcpParams,
        unit_id: int,
    ) -> AsyncIterator[ModbusUnit]:
        await hook()
        async with probe(hass, params, unit_id) as unit:
            yield unit

    return patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        side_effect=_probe,
    )


@pytest.mark.usefixtures("connection_class")
@pytest.mark.parametrize(
    ("real_path", "state"),
    [
        # A by-id link to the port the entry holds
        pytest.param("/dev/ttyUSB0", ConfigEntryState.NOT_LOADED, id="same_port"),
        pytest.param("/dev/ttyUSB1", ConfigEntryState.LOADED, id="other_port"),
    ],
)
async def test_relink_onto_another_path_to_the_port(
    hass: HomeAssistant, real_path: str, state: ConfigEntryState
) -> None:
    """Test that the entry releases a port the new path also leads to."""
    (entry,) = await _set_up(hass, MOCK_SERIAL_ENTRY_DATA)
    by_id = "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A10K5XYZ-if00-port0"
    states: list[ConfigEntryState] = []

    async def _record_state() -> None:
        states.append(entry.state)

    with (
        patch(
            "custom_components.comfoconnect_modbus.config_flow.os.path.realpath",
            side_effect=lambda path: real_path if path == by_id else path,
        ),
        _patch_probe(_record_state),
    ):
        result = await _reconfigure_serial(
            hass, entry, {**MOCK_SERIAL_INPUT, CONF_DEVICE: by_id}
        )

    assert result["reason"] == "reconfigure_successful"
    # The entry must not hold the port while the probe opens it again
    assert states == [state]
    assert entry.data[CONF_DEVICE] == by_id
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.usefixtures("connection_class")
async def test_relink_from_setup_retry(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that a retrying entry can't take the port during the probe."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={**MOCK_SERIAL_ENTRY_DATA, CONF_UNIT_ID: 3}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    # The gateway on unit ID 3 has no ventilation unit
    assert entry.state is ConfigEntryState.SETUP_RETRY

    async def _run_due_retry() -> None:
        freezer.tick(timedelta(minutes=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    with _patch_probe(_run_due_retry):
        result = await _reconfigure_serial(
            hass, entry, {**MOCK_SERIAL_INPUT, CONF_BAUDRATE: "9600"}
        )

    # A retry during the probe would hold the port at 19200 baud
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_BAUDRATE] == 9600
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.usefixtures("connection_class")
async def test_relink_while_the_entry_gets_set_up(hass: HomeAssistant) -> None:
    """Test that a failed probe leaves an entry alone that got set up meanwhile."""
    (entry,) = await _set_up(hass, MOCK_SERIAL_ENTRY_DATA)

    async def _set_up_entry() -> None:
        assert await hass.config_entries.async_setup(entry.entry_id)

    with _patch_probe(_set_up_entry):
        result = await _reconfigure_serial(
            hass, entry, {**MOCK_SERIAL_INPUT, CONF_BAUDRATE: "9600"}
        )

    # The entry holds the port again with its old line settings
    assert result["errors"] == {"base": "link_in_use"}
    assert entry.data == MOCK_SERIAL_ENTRY_DATA
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.usefixtures("connection_class")
async def test_relink_onto_a_link_taken_during_the_probe(hass: HomeAssistant) -> None:
    """Test that the entry gets set back up when the flow aborts after the probe."""
    (entry,) = await _set_up(hass, MOCK_SERIAL_ENTRY_DATA)
    new_data = {**MOCK_SERIAL_ENTRY_DATA, CONF_BAUDRATE: 9600}

    async def _add_entry() -> None:
        MockConfigEntry(domain=DOMAIN, data=new_data).add_to_hass(hass)

    with _patch_probe(_add_entry):
        result = await _reconfigure_serial(
            hass, entry, {**MOCK_SERIAL_INPUT, CONF_BAUDRATE: "9600"}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    # The entry is loaded again on its old settings
    assert entry.data == MOCK_SERIAL_ENTRY_DATA
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.usefixtures("connection_class")
async def test_relink_over_tcp_keeps_the_entry_loaded(hass: HomeAssistant) -> None:
    """Test that a TCP entry stays loaded while the probe checks a new host."""
    (entry,) = await _set_up(hass, MOCK_ENTRY_DATA)
    states: list[ConfigEntryState] = []

    async def _record_state() -> None:
        states.append(entry.state)

    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": STEP_RECONFIGURE_TCP}
    )
    with _patch_probe(_record_state):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**MOCK_TCP_INPUT, CONF_HOST: "192.168.1.101"}
        )
    await hass.async_block_till_done(wait_background_tasks=True)

    assert result["reason"] == "reconfigure_successful"
    # Two TCP endpoints never share a port, so the entry keeps its link
    assert states == [ConfigEntryState.LOADED]
    assert entry.data[CONF_HOST] == "192.168.1.101"


BY_ID = "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A10K5XYZ-if00-port0"


def _patch_by_id_alias() -> _patch[MagicMock]:
    """Patch path resolution so `BY_ID` leads to /dev/ttyUSB0."""
    return patch(
        "custom_components.comfoconnect_modbus.config_flow.os.path.realpath",
        side_effect=lambda path: "/dev/ttyUSB0" if path == BY_ID else path,
    )


async def _add_serial(
    hass: HomeAssistant, user_input: dict[str, Any]
) -> ConfigFlowResult:
    """Add a gateway on the serial link settings in ``user_input``."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": TYPE_SERIAL}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    return result


@pytest.mark.usefixtures("connection_class")
async def test_alias_of_another_entrys_link_is_a_duplicate(
    hass: HomeAssistant,
) -> None:
    """Test that a by-id alias of a configured port and unit ID aborts."""
    _, second = await _set_up(
        hass, MOCK_SERIAL_ENTRY_DATA, {**MOCK_SERIAL_ENTRY_DATA, CONF_UNIT_ID: 2}
    )
    # Unit ID 1 on the alias is the first entry's gateway
    user_input = {**MOCK_SERIAL_INPUT, CONF_DEVICE: BY_ID}

    with _patch_by_id_alias():
        reconfigured = await _reconfigure_serial(hass, second, user_input)
        added = await _add_serial(hass, user_input)

    assert reconfigured["reason"] == "already_configured"
    assert added["reason"] == "already_configured"
    assert second.data == {**MOCK_SERIAL_ENTRY_DATA, CONF_UNIT_ID: 2}
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


async def test_alias_of_a_port_held_with_other_line_settings(
    hass: HomeAssistant, connection_class: MagicMock
) -> None:
    """Test that a by-id alias can't open a held port with other line settings."""
    first, second = await _set_up(
        hass, MOCK_SERIAL_ENTRY_DATA, {**MOCK_SERIAL_ENTRY_DATA, CONF_UNIT_ID: 2}
    )
    alias = {**MOCK_SERIAL_INPUT, CONF_DEVICE: BY_ID, CONF_BAUDRATE: "9600"}

    with _patch_by_id_alias():
        reconfigured = await _reconfigure_serial(
            hass, second, {**alias, CONF_UNIT_ID: 2}
        )
        added = await _add_serial(hass, {**alias, CONF_UNIT_ID: 3})

    for result in (reconfigured, added):
        assert result["errors"] == {"base": "link_in_use"}
        assert result["description_placeholders"] == {"endpoint": BY_ID}
    # The first entry still holds the port, so nothing was unloaded or probed
    assert first.state is ConfigEntryState.LOADED
    assert second.state is ConfigEntryState.LOADED
    assert second.data == {**MOCK_SERIAL_ENTRY_DATA, CONF_UNIT_ID: 2}
    connection_class.assert_called_once()


@pytest.mark.usefixtures("connection_class")
@pytest.mark.parametrize(
    ("load_peer", "baudrate"),
    [
        # The same line settings can share the port
        pytest.param(True, "19200", id="same_line_settings"),
        # An entry that isn't loaded holds no port
        pytest.param(False, "9600", id="peer_not_loaded"),
    ],
)
async def test_alias_of_a_port_that_can_be_shared(
    hass: HomeAssistant, load_peer: bool, baudrate: str
) -> None:
    """Test that a by-id alias may reach a port no entry holds differently."""
    peer = MockConfigEntry(domain=DOMAIN, data=MOCK_SERIAL_ENTRY_DATA)
    peer.add_to_hass(hass)
    if load_peer:
        assert await hass.config_entries.async_setup(peer.entry_id)
    user_input = {
        **MOCK_SERIAL_INPUT,
        CONF_DEVICE: BY_ID,
        CONF_BAUDRATE: baudrate,
        CONF_UNIT_ID: 2,
    }

    with _patch_by_id_alias():
        result = await _add_serial(hass, user_input)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    # The entry keeps the path as entered
    assert result["data"][CONF_DEVICE] == BY_ID
