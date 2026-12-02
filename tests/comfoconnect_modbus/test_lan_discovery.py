"""Tests for the LAN C discovery of the Zehnder ComfoConnect PRO integration."""

import asyncio
from collections.abc import AsyncGenerator
import logging
from typing import override
from unittest.mock import patch

import pytest

from custom_components.comfoconnect_modbus import lan_discovery

from . import MOCK_UUID

UUID = bytes.fromhex(MOCK_UUID)
IP_ADDRESS = b"192.168.1.100"
# Field 1 is the IP address, field 2 the UUID, field 3 the version
LANC_RESPONSE = (
    b"\x0a" + bytes([len(IP_ADDRESS)]) + IP_ADDRESS + b"\x12\x10" + UUID + b"\x18\x01"
)
# Field 4 is the gateway type, 2 for a PRO
PRO_RESPONSE = LANC_RESPONSE + b"\x20\x02"


def _answer(response: bytes) -> bytes:
    """Wrap a SearchGatewayResponse into a DiscoveryOperation as field 2."""
    return b"\x12" + bytes([len(response)]) + response


@pytest.fixture(autouse=True)
def mock_gateway_uuid() -> None:
    """Use the real LAN C discovery in this module."""


class _Gateway(asyncio.DatagramProtocol):
    """Answer each discovery request with the given datagrams."""

    def __init__(self) -> None:
        """Initialize without answers."""
        self.answers: list[bytes] = []
        self.requests: list[bytes] = []
        self.transport: asyncio.DatagramTransport | None = None

    @override
    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        """Keep the transport to answer on."""
        assert isinstance(transport, asyncio.DatagramTransport)
        self.transport = transport

    @override
    def datagram_received(self, data: bytes, addr: tuple[str | int, int]) -> None:
        """Answer the request."""
        assert self.transport is not None
        self.requests.append(data)
        for answer in self.answers:
            self.transport.sendto(answer, addr)


@pytest.fixture
async def gateway(socket_enabled: None) -> AsyncGenerator[_Gateway]:
    """Run a gateway on localhost that answers on the discovery port."""
    transport, protocol = await asyncio.get_running_loop().create_datagram_endpoint(
        _Gateway, local_addr=("127.0.0.1", 0)
    )
    port = transport.get_extra_info("sockname")[1]
    with (
        patch.object(lan_discovery, "DISCOVERY_PORT", port),
        patch.object(lan_discovery, "DISCOVERY_TIMEOUT", 0.2),
    ):
        yield protocol
    transport.close()


async def test_pro_answers_with_its_uuid(gateway: _Gateway) -> None:
    """Test that a PRO's answer gives its UUID as a hex string."""
    gateway.answers = [_answer(PRO_RESPONSE)]

    assert await lan_discovery.async_get_gateway_uuid("127.0.0.1") == MOCK_UUID
    # A DiscoveryOperation with an empty searchGatewayRequest
    assert gateway.requests == [b"\x0a\x00"]


async def test_first_answer_counts() -> None:
    """Test that the request keeps its first answer or error."""
    # The socket usually closes before a second datagram gets read, so call the
    # protocol directly
    protocol = lan_discovery.DiscoveryProtocol(("127.0.0.1", 0))
    protocol.datagram_received(b"first", ("127.0.0.1", 0))
    protocol.datagram_received(b"second", ("127.0.0.1", 0))
    protocol.error_received(OSError("unreachable"))

    assert protocol.answer.result() == b"first"


async def test_lanc_is_no_pro(
    gateway: _Gateway, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a LAN C, which leaves out the gateway type, gives no UUID."""
    gateway.answers = [_answer(LANC_RESPONSE)]

    with caplog.at_level(logging.DEBUG):
        assert await lan_discovery.async_get_gateway_uuid("127.0.0.1") is None

    assert "127.0.0.1 is no ComfoConnect PRO" in caplog.text


async def test_invalid_answer(
    gateway: _Gateway, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that an answer that is no DiscoveryOperation gives no UUID."""
    gateway.answers = [b"\xff"]

    with caplog.at_level(logging.DEBUG):
        assert await lan_discovery.async_get_gateway_uuid("127.0.0.1") is None

    assert (
        "127.0.0.1 sent an invalid LAN C discovery answer: truncated varint"
        in caplog.text
    )


async def test_no_answer(gateway: _Gateway, caplog: pytest.LogCaptureFixture) -> None:
    """Test that a host that doesn't answer gives no UUID."""
    with caplog.at_level(logging.DEBUG):
        assert await lan_discovery.async_get_gateway_uuid("127.0.0.1") is None

    assert gateway.requests == [b"\x0a\x00"]
    assert "did not answer the LAN C discovery: TimeoutError" in caplog.text


@pytest.mark.usefixtures("socket_enabled")
async def test_send_error(caplog: pytest.LogCaptureFixture) -> None:
    """Test that a request the socket refuses to send gives no UUID."""
    # Linux refuses to send to port 0
    with (
        patch.object(lan_discovery, "DISCOVERY_PORT", 0),
        caplog.at_level(logging.DEBUG),
    ):
        assert await lan_discovery.async_get_gateway_uuid("127.0.0.1") is None

    assert "127.0.0.1 did not answer the LAN C discovery: OSError" in caplog.text


@pytest.mark.parametrize(
    ("data", "error"),
    [
        pytest.param(b"", "no searchGatewayResponse", id="empty"),
        # The request itself, with field 1
        pytest.param(b"\x0a\x00", "no searchGatewayResponse", id="request"),
        # Field 2 as a varint
        pytest.param(b"\x10\x01", "no searchGatewayResponse", id="varint_response"),
        pytest.param(b"\x12\x80", "truncated varint", id="truncated_varint"),
        pytest.param(b"\x12\x05\x0a", "truncated field", id="truncated_field"),
        # Field 2 as a 32-bit value, wire type 5
        pytest.param(b"\x15\x00\x00\x00\x00", "unexpected wire type 5", id="fixed32"),
        pytest.param(
            _answer(b"\x12\x04" + UUID[:4] + b"\x20\x02"),
            "no 16-byte UUID",
            id="short_uuid",
        ),
        pytest.param(_answer(b"\x20\x02"), "no 16-byte UUID", id="no_uuid"),
    ],
)
def test_invalid_answers(data: bytes, error: str) -> None:
    """Test that a malformed answer raises ValueError with the reason."""
    with pytest.raises(ValueError, match=error):
        lan_discovery.parse_search_gateway_response(data)


def test_parse_a_pro_answer() -> None:
    """Test that the UUID of a PRO's answer comes back as a hex string."""
    assert lan_discovery.parse_search_gateway_response(_answer(PRO_RESPONSE)) == (
        MOCK_UUID
    )
