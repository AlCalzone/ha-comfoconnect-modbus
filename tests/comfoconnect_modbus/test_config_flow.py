"""Tests for the Zehnder ComfoConnect PRO config flow."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, _patch, patch

from comfoconnect_pro_modbus.model import address
from modbus_connection import (
    GatewayPathUnavailableError,
    ModbusConnectionError,
    ModbusSerialParams,
    ModbusTcpParams,
    ModbusTimeoutError,
)
from modbus_connection.mock import MockModbusConnection, MockModbusUnit
import pytest
from pytest_homeassistant.common import MockConfigEntry, get_schema_suggested_value
from pytest_homeassistant.plugins import _real_getaddrinfo as real_getaddrinfo

from custom_components.comfoconnect_modbus.config_flow import (
    STEP_RECONFIGURE_SERIAL,
    STEP_RECONFIGURE_TCP,
)
from custom_components.comfoconnect_modbus.const import (
    CONF_BAUDRATE,
    CONF_PARITY,
    CONF_UNIT_ID,
    DEFAULT_HOST,
    DEFAULT_NAME,
    DOMAIN,
    TYPE_SERIAL,
    TYPE_TCP,
)
from custom_components.comfoconnect_modbus.lan_discovery import (
    async_get_gateway_uuid as real_async_get_gateway_uuid,
)
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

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


def _refused() -> ModbusConnectionError:
    """Return the error of a connection the gateway refuses."""
    error = ModbusConnectionError("could not connect to 192.168.1.100:502")
    error.__cause__ = ConnectionRefusedError(111, "Connection refused")
    return error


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
    ("connection_type", "user_input", "expected_params", "expected_data", "unique_id"),
    [
        pytest.param(
            TYPE_TCP,
            {**MOCK_TCP_INPUT, CONF_PORT: 1502},
            ModbusTcpParams(host="192.168.1.100", port=1502),
            {**MOCK_ENTRY_DATA, CONF_PORT: 1502},
            MOCK_UUID,
            id="tcp",
        ),
        # RTU has no network to ask for the UUID, so the link settings
        # identify the gateway
        pytest.param(
            TYPE_SERIAL,
            MOCK_SERIAL_INPUT,
            ModbusSerialParams(
                device="/dev/ttyUSB0", baudrate=19200, parity="E", stopbits=1
            ),
            MOCK_SERIAL_ENTRY_DATA,
            None,
            id="serial_even",
        ),
        pytest.param(
            TYPE_SERIAL,
            {**MOCK_SERIAL_INPUT, CONF_BAUDRATE: "115200", CONF_PARITY: "none"},
            ModbusSerialParams(
                device="/dev/ttyUSB0", baudrate=115200, parity="N", stopbits=2
            ),
            {**MOCK_SERIAL_ENTRY_DATA, CONF_BAUDRATE: 115200, CONF_PARITY: "none"},
            None,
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
    unique_id: str | None,
) -> None:
    """Test that both connection types create an entry."""
    flow_id = await _start_flow(hass, connection_type)

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await hass.config_entries.flow.async_configure(flow_id, user_input)

    mock_temporary_unit.assert_called_once_with(hass, expected_params, 1)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == DEFAULT_NAME
    assert result["data"] == expected_data
    assert result["result"].unique_id == unique_id
    assert len(mock_setup_entry.mock_calls) == 1


async def test_tcp_step_suggests_the_default_hostname(hass: HomeAssistant) -> None:
    """Test that the TCP form suggests the gateway's default hostname."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": TYPE_TCP}
    )

    assert (
        get_schema_suggested_value(result["data_schema"].schema, CONF_HOST)
        == DEFAULT_HOST
    )


async def test_user_step_asks_the_entered_host_for_its_uuid(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, mock_gateway_uuid: AsyncMock
) -> None:
    """Test that the TCP step asks the host as stored for its UUID."""
    flow_id = await _start_flow(hass, TYPE_TCP)

    with _patch_temporary_unit(_gateway()):
        await hass.config_entries.flow.async_configure(
            flow_id, {**MOCK_TCP_INPUT, CONF_HOST: " Gateway.LOCAL "}
        )

    mock_gateway_uuid.assert_called_once_with("gateway.local")


@pytest.mark.parametrize("host", ["192.168..1", f"{'a' * 64}.local"])
async def test_user_step_malformed_host(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    mock_gateway_uuid: AsyncMock,
    host: str,
) -> None:
    """Test that a host the resolver can't encode shows the probe's form error."""
    mock_gateway_uuid.side_effect = real_async_get_gateway_uuid
    flow_id = await _start_flow(hass, TYPE_TCP)

    # Home Assistant's test resolver refuses hostnames, so use the real one.
    # It raises UnicodeError for an empty or a too long label.
    with (
        patch("socket.getaddrinfo", real_getaddrinfo),
        patch(
            "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
            return_value=_RaisingTemporaryUnit(ModbusConnectionError("bad host")),
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {**MOCK_TCP_INPUT, CONF_HOST: host}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_serial_step_does_not_ask_for_a_uuid(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, mock_gateway_uuid: AsyncMock
) -> None:
    """Test that the serial step sends nothing over the network."""
    flow_id = await _start_flow(hass, TYPE_SERIAL)

    with _patch_temporary_unit(_gateway()):
        await hass.config_entries.flow.async_configure(flow_id, MOCK_SERIAL_INPUT)

    mock_gateway_uuid.assert_not_called()


async def test_user_step_without_uuid(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, mock_gateway_uuid: AsyncMock
) -> None:
    """Test that a gateway that doesn't tell its UUID gets added without one."""
    flow_id = await _start_flow(hass, TYPE_TCP)

    with patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        return_value=_RaisingTemporaryUnit(ModbusTimeoutError("timed out")),
    ):
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    assert result["errors"] == {"base": "cannot_connect"}

    # The second try reaches another host, which does not answer the LAN C
    # discovery. The UUID of the first host must not stick to the flow.
    mock_gateway_uuid.return_value = None
    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {**MOCK_TCP_INPUT, CONF_HOST: "192.168.1.101"}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id is None


async def test_user_step_known_uuid(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that a gateway known by its UUID aborts under another host."""
    MockConfigEntry(
        domain=DOMAIN,
        data={**MOCK_ENTRY_DATA, CONF_HOST: "comfoconnectpro.local"},
        unique_id=MOCK_UUID,
    ).add_to_hass(hass)
    flow_id = await _start_flow(hass, TYPE_TCP)

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    mock_temporary_unit.assert_not_called()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("error", "base"),
    [
        (ModbusTimeoutError("timed out"), "cannot_connect"),
        (HomeAssistantError("in use"), "cannot_connect"),
        # The hint to turn on Modbus TCP is for discovered gateways only. A
        # host typed by hand may simply be the wrong one.
        (_refused(), "cannot_connect"),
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


@pytest.mark.parametrize(
    ("data", "unique_id"),
    [
        pytest.param(MOCK_ENTRY_DATA, None, id="same_link"),
        pytest.param(
            {**MOCK_ENTRY_DATA, CONF_HOST: "comfoconnectpro.local"},
            MOCK_UUID,
            id="same_uuid",
        ),
    ],
)
async def test_user_step_gateway_added_during_the_probe(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    data: dict[str, Any],
    unique_id: str | None,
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
        MockConfigEntry(domain=DOMAIN, data=data, unique_id=unique_id).add_to_hass(hass)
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
    ("data", "unique_id", "step_id", "user_input", "expected_data", "expected_id"),
    [
        pytest.param(
            MOCK_ENTRY_DATA,
            MOCK_UUID,
            STEP_RECONFIGURE_TCP,
            {**MOCK_TCP_INPUT, CONF_HOST: " Gateway.LOCAL "},
            {**MOCK_ENTRY_DATA, CONF_HOST: "gateway.local"},
            MOCK_UUID,
            id="new_host",
        ),
        pytest.param(
            MOCK_ENTRY_DATA,
            MOCK_UUID,
            STEP_RECONFIGURE_TCP,
            {**MOCK_TCP_INPUT, CONF_UNIT_ID: 2},
            {**MOCK_ENTRY_DATA, CONF_UNIT_ID: 2},
            MOCK_UUID,
            # The entry's own link and UUID must not count as a duplicate
            id="same_gateway_other_unit_id",
        ),
        pytest.param(
            MOCK_ENTRY_DATA,
            MOCK_UUID,
            STEP_RECONFIGURE_SERIAL,
            MOCK_SERIAL_INPUT,
            MOCK_SERIAL_ENTRY_DATA,
            # RS-485 can't confirm the gateway, so the entry drops the UUID
            None,
            id="tcp_to_serial",
        ),
        pytest.param(
            MOCK_SERIAL_ENTRY_DATA,
            None,
            STEP_RECONFIGURE_TCP,
            MOCK_TCP_INPUT,
            MOCK_ENTRY_DATA,
            MOCK_UUID,
            id="serial_to_tcp",
        ),
    ],
)
async def test_reconfigure(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    data: dict[str, Any],
    unique_id: str | None,
    step_id: str,
    user_input: dict[str, Any],
    expected_data: dict[str, Any],
    expected_id: str | None,
) -> None:
    """Test that reconfiguring replaces the link settings and reloads the entry."""
    entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id=unique_id)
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
    assert entry.unique_id == expected_id
    assert len(mock_setup_entry.mock_calls) == 1


async def test_reconfigure_onto_another_gateway(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, mock_gateway_uuid: AsyncMock
) -> None:
    """Test that a host with another UUID aborts without a probe."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA, unique_id=MOCK_UUID)
    entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, entry, STEP_RECONFIGURE_TCP)
    mock_gateway_uuid.return_value = OTHER_UUID

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**MOCK_TCP_INPUT, CONF_HOST: "192.168.1.101"}
        )

    mock_temporary_unit.assert_not_called()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_gateway"
    assert dict(entry.data) == MOCK_ENTRY_DATA
    assert entry.unique_id == MOCK_UUID


async def test_reconfigure_onto_another_entrys_uuid(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that an entry without UUID can't move onto a gateway set up elsewhere."""
    MockConfigEntry(
        domain=DOMAIN,
        data={**MOCK_ENTRY_DATA, CONF_HOST: "comfoconnectpro.local"},
        unique_id=MOCK_UUID,
    ).add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_SERIAL_ENTRY_DATA)
    entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, entry, STEP_RECONFIGURE_TCP)

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], MOCK_TCP_INPUT
        )

    mock_temporary_unit.assert_not_called()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert dict(entry.data) == MOCK_SERIAL_ENTRY_DATA
    assert entry.unique_id is None


async def test_reconfigure_onto_a_host_without_uuid(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, mock_gateway_uuid: AsyncMock
) -> None:
    """Test that a host that doesn't tell its UUID keeps the entry's UUID."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA, unique_id=MOCK_UUID)
    entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, entry, STEP_RECONFIGURE_TCP)
    mock_gateway_uuid.return_value = None

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**MOCK_TCP_INPUT, CONF_HOST: "192.168.1.101"}
        )

    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_HOST] == "192.168.1.101"
    assert entry.unique_id == MOCK_UUID


async def test_reconfigure_onto_an_ignored_gateway(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that an ignored discovery of the gateway gives way to the entry."""
    ignored = MockConfigEntry(
        domain=DOMAIN,
        source=config_entries.SOURCE_IGNORE,
        data={},
        unique_id=MOCK_UUID,
    )
    ignored.add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_SERIAL_ENTRY_DATA)
    entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, entry, STEP_RECONFIGURE_TCP)

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], MOCK_TCP_INPUT
        )
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == MOCK_UUID
    # Two entries must not share a unique ID
    assert hass.config_entries.async_get_entry(ignored.entry_id) is None


async def test_reconfigure_uuid_claimed_before_the_commit(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that reconfigure aborts when another flow takes the UUID at the end."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_SERIAL_ENTRY_DATA)
    entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, entry, STEP_RECONFIGURE_TCP)

    async def _claim_meanwhile(hass: HomeAssistant, unique_id: str) -> None:
        MockConfigEntry(
            domain=DOMAIN,
            data={**MOCK_ENTRY_DATA, CONF_HOST: "comfoconnectpro.local"},
            unique_id=unique_id,
        ).add_to_hass(hass)

    with (
        _patch_temporary_unit(_gateway()),
        patch(
            "custom_components.comfoconnect_modbus.config_flow.async_remove_ignored_entry",
            side_effect=_claim_meanwhile,
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], MOCK_TCP_INPUT
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert dict(entry.data) == MOCK_SERIAL_ENTRY_DATA
    assert entry.unique_id is None


async def test_gateway_moved_to_rs485_can_be_added_over_tcp(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that a gateway moved to RS-485 no longer blocks a TCP entry."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA, unique_id=MOCK_UUID)
    entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, entry, STEP_RECONFIGURE_SERIAL)
    with _patch_temporary_unit(_gateway()):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], MOCK_SERIAL_INPUT
        )
    await hass.async_block_till_done()
    flow_id = await _start_flow(hass, TYPE_TCP)

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == MOCK_UUID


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


DHCP_DISCOVERY = DhcpServiceInfo(
    ip="192.168.1.100", hostname="comfoconnectpro", macaddress="b0fb15000001"
)


async def _discover(hass: HomeAssistant) -> ConfigFlowResult:
    """Start a flow for the gateway in `DHCP_DISCOVERY`."""
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=DHCP_DISCOVERY
    )


async def test_dhcp_discovery(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, mock_gateway_uuid: AsyncMock
) -> None:
    """Test that a discovered gateway gets added after the user confirms."""
    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await _discover(hass)

    mock_gateway_uuid.assert_called_once_with("192.168.1.100")
    mock_temporary_unit.assert_called_once_with(
        hass, ModbusTcpParams(host="192.168.1.100", port=502), 1
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert result["errors"] == {}
    assert result["description_placeholders"] == {"host": "192.168.1.100"}
    # The discovered card shows the host in its title
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["title_placeholders"] == {"host": "192.168.1.100"}

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == DEFAULT_NAME
    assert result["data"] == MOCK_ENTRY_DATA
    assert result["result"].unique_id == MOCK_UUID
    assert len(mock_setup_entry.mock_calls) == 1


@pytest.mark.parametrize(
    ("host", "expected_host"),
    [
        pytest.param("192.168.1.50", "192.168.1.100", id="ip_address"),
        # A hostname still leads to the gateway, so it stays
        pytest.param("comfoconnectpro.local", "comfoconnectpro.local", id="hostname"),
    ],
)
async def test_dhcp_discovery_of_a_known_gateway(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, host: str, expected_host: str
) -> None:
    """Test that a known gateway at a new address updates an IP address host."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**MOCK_ENTRY_DATA, CONF_HOST: host, CONF_PORT: 1502},
        unique_id=MOCK_UUID,
    )
    entry.add_to_hass(hass)

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await _discover(hass)

    mock_temporary_unit.assert_not_called()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    # The port and unit ID stay as the user set them
    assert dict(entry.data) == {
        **MOCK_ENTRY_DATA,
        CONF_HOST: expected_host,
        CONF_PORT: 1502,
    }


async def test_dhcp_discovery_of_an_ignored_gateway(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that a gateway the user ignored stays ignored."""
    ignored = MockConfigEntry(
        domain=DOMAIN,
        source=config_entries.SOURCE_IGNORE,
        data={},
        unique_id=MOCK_UUID,
    )
    ignored.add_to_hass(hass)

    result = await _discover(hass)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    # An ignored entry has no host to update
    assert dict(ignored.data) == {}


async def test_dhcp_discovery_of_a_link_without_uuid(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that an entry without UUID on the discovered address aborts."""
    MockConfigEntry(domain=DOMAIN, data=MOCK_ENTRY_DATA).add_to_hass(hass)

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await _discover(hass)

    mock_temporary_unit.assert_not_called()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_dhcp_discovery_without_uuid(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, mock_gateway_uuid: AsyncMock
) -> None:
    """Test that a host that doesn't tell its UUID aborts without a probe."""
    mock_gateway_uuid.return_value = None

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await _discover(hass)

    mock_temporary_unit.assert_not_called()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


@pytest.mark.parametrize(
    ("error", "base"),
    [
        # The gateway refuses the connection while Modbus TCP is off
        pytest.param(_refused(), "modbus_tcp_disabled", id="refused"),
        pytest.param(
            ModbusConnectionError("unreachable"), "cannot_connect", id="unreachable"
        ),
        pytest.param(RuntimeError("boom"), "unknown", id="unexpected"),
    ],
)
async def test_dhcp_discovery_probe_error(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, error: Exception, base: str
) -> None:
    """Test that a failed probe shows the card with the error until it works."""
    with patch(
        "custom_components.comfoconnect_modbus.config_flow.async_get_temporary_unit",
        return_value=_RaisingTemporaryUnit(error),
    ):
        result = await _discover(hass)

    # Home Assistant shows no card for an aborted discovery, so the flow keeps
    # the form open to show the error
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": base}

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_dhcp_discovery_without_ventilation_unit(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that a gateway without ventilation unit shows the card with the error."""
    connection = _gateway()
    seed(
        connection.for_unit(1), input_registers={**INPUT, 0x0001: 50}
    )  # Connection state

    with _patch_temporary_unit(connection):
        result = await _discover(hass)
        submitted = await hass.config_entries.flow.async_configure(
            result["flow_id"], {}
        )

    for form in (result, submitted):
        assert form["type"] is FlowResultType.FORM
        assert form["errors"] == {"base": "no_ventilation_unit"}
        assert form["description_placeholders"] == {
            "host": "192.168.1.100",
            "state": "50",
        }
    assert not mock_setup_entry.mock_calls


@pytest.mark.parametrize(
    ("known", "reason"),
    [
        pytest.param(False, "gateway_changed", id="new_gateway"),
        pytest.param(True, "already_configured", id="known_gateway"),
    ],
)
async def test_dhcp_discovery_address_taken_by_another_gateway(
    hass: HomeAssistant,
    mock_setup_entry: AsyncMock,
    mock_gateway_uuid: AsyncMock,
    known: bool,
    reason: str,
) -> None:
    """Test that confirming aborts when another gateway answers at the address."""
    with _patch_temporary_unit(_gateway()):
        result = await _discover(hass)
    if known:
        MockConfigEntry(
            domain=DOMAIN,
            data={**MOCK_ENTRY_DATA, CONF_HOST: "comfoconnectpro.local"},
            unique_id=OTHER_UUID,
        ).add_to_hass(hass)
    # DHCP gave the address to another gateway while the card was open
    mock_gateway_uuid.return_value = OTHER_UUID

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    assert not mock_setup_entry.mock_calls


async def test_dhcp_discovery_uuid_lost_before_the_confirmation(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, mock_gateway_uuid: AsyncMock
) -> None:
    """Test that confirming shows an error until the gateway tells its UUID again."""
    with _patch_temporary_unit(_gateway()):
        result = await _discover(hass)
    mock_gateway_uuid.return_value = None

    with _patch_temporary_unit(_gateway()) as mock_temporary_unit:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    # Without the UUID the flow can't tell whether the gateway is still the same
    mock_temporary_unit.assert_not_called()
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}

    mock_gateway_uuid.return_value = MOCK_UUID
    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == MOCK_UUID


async def test_dhcp_discovery_twice(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that a second discovery of the same gateway aborts."""
    with _patch_temporary_unit(_gateway()):
        first = await _discover(hass)
        second = await _discover(hass)

    assert first["type"] is FlowResultType.FORM
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "already_in_progress"


async def test_user_step_while_the_gateway_is_discovered(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that adding a discovered gateway by hand ends its discovery."""
    with _patch_temporary_unit(_gateway()):
        await _discover(hass)
        flow_id = await _start_flow(hass, TYPE_TCP)
        result = await hass.config_entries.flow.async_configure(flow_id, MOCK_TCP_INPUT)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == MOCK_UUID
    # Home Assistant ends the discovery flow with the same UUID
    assert not hass.config_entries.flow.async_progress_by_handler(
        DOMAIN, match_context={"source": config_entries.SOURCE_DHCP}
    )


async def test_dhcp_discovery_added_before_the_confirmation(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    """Test that confirming aborts when the gateway got added meanwhile."""
    with _patch_temporary_unit(_gateway()):
        result = await _discover(hass)
    MockConfigEntry(
        domain=DOMAIN,
        data={**MOCK_ENTRY_DATA, CONF_HOST: "comfoconnectpro.local"},
        unique_id=MOCK_UUID,
    ).add_to_hass(hass)

    with _patch_temporary_unit(_gateway()):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert not mock_setup_entry.mock_calls
