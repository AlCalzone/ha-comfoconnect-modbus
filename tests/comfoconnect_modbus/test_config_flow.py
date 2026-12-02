"""Tests for the Zehnder ComfoConnect PRO config flow."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, _patch, patch

from comfoconnect_pro_modbus.model import address
from modbus_connection import (
    GatewayPathUnavailableError,
    ModbusSerialParams,
    ModbusTcpParams,
    ModbusTimeoutError,
)
from modbus_connection.mock import MockModbusConnection, MockModbusUnit
import pytest
from pytest_homeassistant.common import MockConfigEntry, get_schema_suggested_value

from custom_components.comfoconnect_modbus.config_flow import (
    STEP_RECONFIGURE_SERIAL,
    STEP_RECONFIGURE_TCP,
)
from custom_components.comfoconnect_modbus.const import (
    CONF_BAUDRATE,
    CONF_PARITY,
    CONF_UNIT_ID,
    DEFAULT_NAME,
    DOMAIN,
    TYPE_SERIAL,
    TYPE_TCP,
)
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError

from . import (
    INPUT,
    MOCK_ENTRY_DATA,
    MOCK_SERIAL_ENTRY_DATA,
    MOCK_SERIAL_INPUT,
    MOCK_TCP_INPUT,
    seed,
    seed_gateway,
)


def _patch_temporary_unit(connection: MockModbusConnection) -> _patch[AsyncMock]:
    """Patch `async_get_temporary_unit` to return a unit of ``connection``."""

    @asynccontextmanager
    async def _get_temporary_unit(
        hass: HomeAssistant,
        params: ModbusSerialParams | ModbusTcpParams,
        unit_id: int,
    ) -> AsyncIterator[MockModbusUnit]:
        yield connection.for_unit(unit_id)

    return patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        side_effect=_get_temporary_unit,
    )


class _RaisingTemporaryUnit:
    """Mock a temporary unit context that raises ``error`` on entry."""

    def __init__(self, error: Exception) -> None:
        """Initialize with the error to raise on entry."""
        self._error = error

    async def __aenter__(self) -> None:
        raise self._error

    async def __aexit__(self, *args: object) -> None:
        """Do nothing because entering never succeeded."""


def _gateway() -> MockModbusConnection:
    """A connection to a gateway that reaches its ventilation unit."""
    connection = MockModbusConnection()
    seed_gateway(connection.for_unit(1))
    return connection


async def _start_flow(hass: HomeAssistant, connection_type: str) -> str:
    """Open the flow, pick a connection type, and return the flow ID."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "user"
    assert result["menu_options"] == [TYPE_TCP, TYPE_SERIAL]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": connection_type}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == connection_type
    assert result["errors"] == {}

    return result["flow_id"]


@pytest.mark.parametrize(
    ("connection_type", "user_input", "expected_params", "expected_data"),
    [
        pytest.param(
            TYPE_TCP,
            {**MOCK_TCP_INPUT, CONF_PORT: 1502},
            ModbusTcpParams(host="192.168.1.100", port=1502),
            {**MOCK_ENTRY_DATA, CONF_PORT: 1502},
            id="tcp",
        ),
        pytest.param(
            TYPE_SERIAL,
            MOCK_SERIAL_INPUT,
            ModbusSerialParams(
                device="/dev/ttyUSB0", baudrate=19200, parity="E", stopbits=1
            ),
            MOCK_SERIAL_ENTRY_DATA,
            id="serial_even",
        ),
        pytest.param(
            TYPE_SERIAL,
            {**MOCK_SERIAL_INPUT, CONF_BAUDRATE: "115200", CONF_PARITY: "none"},
            ModbusSerialParams(
                device="/dev/ttyUSB0", baudrate=115200, parity="N", stopbits=2
            ),
            {**MOCK_SERIAL_ENTRY_DATA, CONF_BAUDRATE: 115200, CONF_PARITY: "none"},
            id="serial_no_parity",
        ),
    ],
)
async def test_user_step_success(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    connection_type: str,
    user_input: dict[str, Any],
    expected_params: ModbusSerialParams | ModbusTcpParams,
    expected_data: dict[str, Any],
) -> None:
    """Test that both connection types create an entry."""
    flow_id = await _start_flow(hass, connection_type)

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await hass.config_entries.flow.async_configure(flow_id, user_input)

    mock_temporary_unit.assert_called_once_with(hass, expected_params, 1)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == DEFAULT_NAME
    assert result["data"] == expected_data
    assert result["result"].unique_id is None
    assert len(mock_setup_entry.mock_calls) == 1


@pytest.mark.parametrize(
    ("error", "base"),
    [
        (ModbusTimeoutError("timed out"), "cannot_connect"),
        (HomeAssistantError("in use"), "cannot_connect"),
        (RuntimeError("boom"), "unknown"),
    ],
)
async def test_user_step_probe_error(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, error: Exception, base: str
) -> None:
    """Test that the flow shows an error and recovers when the probe fails."""
    flow_id = await _start_flow(hass, TYPE_TCP)

    with patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        return_value=_RaisingTemporaryUnit(error),
    ):
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": base}
    assert (
        get_schema_suggested_value(result["data_schema"].schema, CONF_HOST)
        == (MOCK_TCP_INPUT[CONF_HOST])
    )

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_serial_step_error_suggests_the_baud_rate_option(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that the serial form keeps the baud rate after a failed probe."""
    flow_id = await _start_flow(hass, TYPE_SERIAL)

    with patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        return_value=_RaisingTemporaryUnit(ModbusTimeoutError("timed out")),
    ):
        result = await hass.config_entries.flow.async_configure(
            flow_id, MOCK_SERIAL_INPUT
        )

    assert result["errors"] == {"base": "cannot_connect"}
    # The schema stores the baud rate as an int, but the selector offers strings
    assert (
        get_schema_suggested_value(result["data_schema"].schema, CONF_BAUDRATE)
        == "19200"
    )

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(
            flow_id, MOCK_SERIAL_INPUT
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(("code", "state"), [(50, "50"), (7, "7")])
async def test_user_step_no_ventilation_unit(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, code: int, state: str
) -> None:
    """Test that the flow shows the connection state when no unit is reachable."""
    connection = _gateway()
    seed(
        connection.for_unit(1), input_registers={**INPUT, 0x0001: code}
    )  # Connection state
    flow_id = await _start_flow(hass, TYPE_TCP)

    with _patch_temporary_unit(connection):
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "no_ventilation_unit"}
    assert result["description_placeholders"] == {"state": state}

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("data", "connection_type", "user_input"),
    [
        (MOCK_ENTRY_DATA, TYPE_TCP, MOCK_TCP_INPUT),
        (
            MOCK_SERIAL_ENTRY_DATA,
            TYPE_SERIAL,
            {**MOCK_SERIAL_INPUT, CONF_BAUDRATE: "9600"},
        ),
    ],
)
async def test_user_step_already_configured(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    data: dict[str, Any],
    connection_type: str,
    user_input: dict[str, Any],
) -> None:
    """Test that the flow aborts when the link is already configured."""
    MockConfigEntry(domain=DOMAIN, data=data).add_to_hass(hass)
    flow_id = await _start_flow(hass, connection_type)

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await hass.config_entries.flow.async_configure(flow_id, user_input)

    mock_temporary_unit.assert_not_called()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    "user_input",
    [
        pytest.param({**MOCK_TCP_INPUT, CONF_UNIT_ID: 2}, id="other_unit_id"),
        pytest.param({**MOCK_TCP_INPUT, CONF_HOST: " 192.168.1.100 "}, id="spaces"),
    ],
)
async def test_user_step_same_tcp_gateway_is_a_duplicate(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, user_input: dict[str, Any]
) -> None:
    """Test that another unit ID or host spelling is the same TCP gateway."""
    MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA).add_to_hass(hass)
    flow_id = await _start_flow(hass, TYPE_TCP)

    result = await hass.config_entries.flow.async_configure(flow_id, user_input)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_step_gateway_added_during_the_probe(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that the flow aborts when the gateway gets added during the probe."""
    flow_id = await _start_flow(hass, TYPE_TCP)
    connection = _gateway()

    @asynccontextmanager
    async def _get_temporary_unit(
        hass: HomeAssistant,
        params: ModbusSerialParams | ModbusTcpParams,
        unit_id: int,
    ) -> AsyncIterator[MockModbusUnit]:
        MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA).add_to_hass(hass)
        yield connection.for_unit(unit_id)

    with patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        side_effect=_get_temporary_unit,
    ):
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert not mock_setup_entry.mock_calls


async def test_user_step_normalizes_the_host(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that the host gets stored stripped and in lowercase."""
    flow_id = await _start_flow(hass, TYPE_TCP)

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {**MOCK_TCP_INPUT, CONF_HOST: " Gateway.LOCAL "}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == "gateway.local"


async def test_user_step_serial_other_unit_id_is_new(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that another unit ID on the same serial port is a new gateway."""
    MockConfigEntry(domain=DOMAIN, data=MOCK_SERIAL_ENTRY_DATA).add_to_hass(hass)
    flow_id = await _start_flow(hass, TYPE_SERIAL)

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {**MOCK_SERIAL_INPUT, CONF_UNIT_ID: 2}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    "register_type",
    [
        # The connection state, read first
        pytest.param("input", id="state"),
        # The error flag, read with the status once the state reads OK
        pytest.param("discrete", id="status"),
    ],
)
async def test_user_step_no_path_to_unit(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, register_type: str
) -> None:
    """Test that the flow shows an error when the gateway has no path to the unit."""
    connection = _gateway()
    connection.for_unit(1).fail_read(
        address(0x0001), GatewayPathUnavailableError(), register_type=register_type
    )
    flow_id = await _start_flow(hass, TYPE_TCP)

    with _patch_temporary_unit(connection):
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "no_path_to_unit"}

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_step_keeps_an_ipv6_scope_id(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that an IPv6 host gets lowercased except for its scope ID."""
    flow_id = await _start_flow(hass, TYPE_TCP)

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {**MOCK_TCP_INPUT, CONF_HOST: "FE80::1%Eth0"}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == "fe80::1%Eth0"


async def _start_reconfigure(
    hass: HomeAssistant, entry: MockConfigEntry, step_id: str
) -> dict[str, Any]:
    """Open the reconfigure flow, pick ``step_id`` from its menu, return the form."""
    result = await entry.start_reconfigure_flow(hass)

    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == [STEP_RECONFIGURE_TCP, STEP_RECONFIGURE_SERIAL]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": step_id}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == step_id
    assert result["errors"] == {}
    return result


@pytest.mark.parametrize(
    ("data", "step_id", "user_input", "expected_data"),
    [
        pytest.param(
            MOCK_ENTRY_DATA,
            STEP_RECONFIGURE_TCP,
            {**MOCK_TCP_INPUT, CONF_HOST: " Gateway.LOCAL "},
            {**MOCK_ENTRY_DATA, CONF_HOST: "gateway.local"},
            id="new_host",
        ),
        pytest.param(
            MOCK_ENTRY_DATA,
            STEP_RECONFIGURE_TCP,
            {**MOCK_TCP_INPUT, CONF_UNIT_ID: 2},
            {**MOCK_ENTRY_DATA, CONF_UNIT_ID: 2},
            # The entry's own link must not count as a duplicate
            id="same_gateway_other_unit_id",
        ),
        pytest.param(
            MOCK_ENTRY_DATA,
            STEP_RECONFIGURE_SERIAL,
            MOCK_SERIAL_INPUT,
            MOCK_SERIAL_ENTRY_DATA,
            id="tcp_to_serial",
        ),
        pytest.param(
            MOCK_SERIAL_ENTRY_DATA,
            STEP_RECONFIGURE_TCP,
            MOCK_TCP_INPUT,
            MOCK_ENTRY_DATA,
            id="serial_to_tcp",
        ),
    ],
)
async def test_reconfigure(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    data: dict[str, Any],
    step_id: str,
    user_input: dict[str, Any],
    expected_data: dict[str, Any],
) -> None:
    """Test that reconfiguring replaces the link settings and reloads the entry."""
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, entry, step_id)

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input
        )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert dict(entry.data) == expected_data
    assert len(mock_setup_entry.mock_calls) == 1


@pytest.mark.parametrize(
    ("data", "step_id", "field", "suggested"),
    [
        pytest.param(
            MOCK_ENTRY_DATA, STEP_RECONFIGURE_TCP, CONF_HOST, "192.168.1.100", id="tcp"
        ),
        # The selector offers the baud rates as strings
        pytest.param(
            MOCK_SERIAL_ENTRY_DATA,
            STEP_RECONFIGURE_SERIAL,
            CONF_BAUDRATE,
            "19200",
            id="serial",
        ),
        # A form for the other link type suggests nothing, even for the unit ID
        # both types share
        pytest.param(
            MOCK_ENTRY_DATA, STEP_RECONFIGURE_SERIAL, CONF_UNIT_ID, None, id="other"
        ),
    ],
)
async def test_reconfigure_suggests_the_current_settings(
    hass: HomeAssistant,
    data: dict[str, Any],
    step_id: str,
    field: str,
    suggested: str | None,
) -> None:
    """Test that the form suggests the entry's settings for its own link type."""
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)

    result = await _start_reconfigure(hass, entry, step_id)

    assert get_schema_suggested_value(result["data_schema"].schema, field) == suggested


async def test_reconfigure_onto_another_entrys_link(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that reconfiguring onto another entry's link aborts without a probe."""
    MockConfigEntry(domain=DOMAIN, data=MOCK_SERIAL_ENTRY_DATA).add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA)
    entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, entry, STEP_RECONFIGURE_SERIAL)

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], MOCK_SERIAL_INPUT
        )

    mock_temporary_unit.assert_not_called()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert dict(entry.data) == MOCK_ENTRY_DATA


async def test_reconfigure_link_taken_during_the_probe(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that reconfiguring aborts when another entry takes the link meanwhile."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA)
    entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, entry, STEP_RECONFIGURE_SERIAL)
    connection = _gateway()

    @asynccontextmanager
    async def _get_temporary_unit(
        hass: HomeAssistant,
        params: ModbusSerialParams | ModbusTcpParams,
        unit_id: int,
    ) -> AsyncIterator[MockModbusUnit]:
        MockConfigEntry(domain=DOMAIN, data=MOCK_SERIAL_ENTRY_DATA).add_to_hass(hass)
        yield connection.for_unit(unit_id)

    with patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        side_effect=_get_temporary_unit,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], MOCK_SERIAL_INPUT
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert dict(entry.data) == MOCK_ENTRY_DATA


async def test_reconfigure_probe_error(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that a failed probe keeps the entry as it was and the form recovers."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_SERIAL_ENTRY_DATA)
    entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, entry, STEP_RECONFIGURE_SERIAL)
    user_input = {**MOCK_SERIAL_INPUT, CONF_BAUDRATE: "9600"}

    with patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        return_value=_RaisingTemporaryUnit(ModbusTimeoutError("timed out")),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input
        )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    assert dict(entry.data) == MOCK_SERIAL_ENTRY_DATA
    # The entry was not loaded, so the failed probe must not set it up
    assert entry.state is config_entries.ConfigEntryState.NOT_LOADED
    assert not mock_setup_entry.mock_calls
    # The form keeps the input
    assert (
        get_schema_suggested_value(result["data_schema"].schema, CONF_BAUDRATE)
        == "9600"
    )

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_BAUDRATE] == 9600


@pytest.mark.parametrize(
    ("connection_type", "user_input", "error", "endpoint"),
    [
        pytest.param(
            TYPE_SERIAL, MOCK_SERIAL_INPUT, "link_in_use", "/dev/ttyUSB0", id="serial"
        ),
        pytest.param(
            TYPE_TCP, MOCK_TCP_INPUT, "tcp_link_in_use", "192.168.1.100:502", id="tcp"
        ),
        pytest.param(
            TYPE_TCP,
            {**MOCK_TCP_INPUT, CONF_HOST: "fe80::1"},
            "tcp_link_in_use",
            "[fe80::1]:502",
            id="ipv6",
        ),
    ],
)
async def test_user_step_link_in_use(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    connection_type: str,
    user_input: dict[str, Any],
    error: str,
    endpoint: str,
) -> None:
    """Test that the flow names the endpoint another entry holds differently."""
    flow_id = await _start_flow(hass, connection_type)
    in_use = HomeAssistantError(
        translation_domain="modbus",
        translation_key="device_in_use",
        translation_placeholders={
            "endpoint": "('serial', '/dev/ttyUSB0')",
            "existing_params": "baudrate 9600",
            "params": "baudrate 19200",
        },
    )

    with patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        return_value=_RaisingTemporaryUnit(in_use),
    ):
        result = await hass.config_entries.flow.async_configure(flow_id, user_input)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    # The flow names the endpoint as the user entered it
    assert result["description_placeholders"] == {"endpoint": endpoint}


async def test_user_step_other_device_in_use_error(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that only core's modbus helper's in-use error counts as a held link."""
    flow_id = await _start_flow(hass, TYPE_TCP)
    in_use = HomeAssistantError(
        translation_domain="other", translation_key="device_in_use"
    )

    with patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        return_value=_RaisingTemporaryUnit(in_use),
    ):
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    # Another integration's error with the same key is a plain connection failure
    assert result["errors"] == {"base": "cannot_connect"}
