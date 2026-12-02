"""Read a ComfoConnect PRO's UUID through the LAN C discovery protocol."""

import asyncio
import logging
import socket
from typing import override

_LOGGER = logging.getLogger(__name__)

DISCOVERY_PORT = 56747
# `DISCOVERY_TIMEOUT` is how long to wait for the answer, in seconds.
# The gateway answers after a random delay of 10 to 150 ms.
DISCOVERY_TIMEOUT = 2
# `SEARCH_GATEWAY_REQUEST` is a DiscoveryOperation protobuf message with an
# empty searchGatewayRequest (field 1)
SEARCH_GATEWAY_REQUEST = b"\x0a\x00"
GATEWAY_TYPE_PRO = 2
UUID_LENGTH = 16

# Protobuf field numbers of the DiscoveryOperation and SearchGatewayResponse
# messages in aiocomfoconnect's zehnder.proto
FIELD_SEARCH_GATEWAY_RESPONSE = 2
FIELD_UUID = 2
FIELD_TYPE = 4

WIRE_TYPE_VARINT = 0
WIRE_TYPE_LENGTH_DELIMITED = 2


class DiscoveryProtocol(asyncio.DatagramProtocol):
    """Send one discovery request and keep the first answer."""

    def __init__(self, address: tuple[str, int]) -> None:
        """Initialize with the gateway's address."""
        self.address = address
        self.answer: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

    @override
    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        """Send the request once the socket is open."""
        assert isinstance(transport, asyncio.DatagramTransport)
        transport.sendto(SEARCH_GATEWAY_REQUEST, self.address)

    @override
    def datagram_received(self, data: bytes, addr: tuple[str | int, int]) -> None:
        """Keep the first answer."""
        if not self.answer.done():
            self.answer.set_result(data)

    @override
    def error_received(self, exc: Exception) -> None:
        """Fail the request on a socket error, such as an unreachable host."""
        if not self.answer.done():
            self.answer.set_exception(exc)


async def async_get_gateway_uuid(host: str) -> str | None:
    """Ask ``host`` for its UUID, as a hex string.

    Return None when it gives no answer or is no ComfoConnect PRO.
    """
    loop = asyncio.get_running_loop()
    transport: asyncio.BaseTransport | None = None
    try:
        # The discovery answer holds an IPv4 address, so the protocol is IPv4 only
        infos = await loop.getaddrinfo(
            host, DISCOVERY_PORT, family=socket.AF_INET, type=socket.SOCK_DGRAM
        )
        address = (str(infos[0][4][0]), DISCOVERY_PORT)
        transport, protocol = await loop.create_datagram_endpoint(
            lambda: DiscoveryProtocol(address),
            family=socket.AF_INET,
        )
        async with asyncio.timeout(DISCOVERY_TIMEOUT):
            answer = await protocol.answer
    except (OSError, TimeoutError) as err:
        _LOGGER.debug("%s did not answer the LAN C discovery: %r", host, err)
        return None
    finally:
        if transport is not None:
            transport.close()
    try:
        uuid = parse_search_gateway_response(answer)
    except ValueError as err:
        _LOGGER.debug("%s sent an invalid LAN C discovery answer: %s", host, err)
        return None
    if uuid is None:
        _LOGGER.debug("%s is no ComfoConnect PRO", host)
    return uuid


def parse_search_gateway_response(data: bytes) -> str | None:
    """Return the UUID from a discovery answer of a ComfoConnect PRO, or None.

    Raise ValueError when ``data`` is no valid answer.
    """
    response = _bytes(_fields(data), FIELD_SEARCH_GATEWAY_RESPONSE)
    if response is None:
        raise ValueError("no searchGatewayResponse")
    fields = _fields(response)
    uuid = _bytes(fields, FIELD_UUID)
    if uuid is None or len(uuid) != UUID_LENGTH:
        raise ValueError("no 16-byte UUID")
    # A LAN C leaves out the type, because 0 is the default
    if fields.get(FIELD_TYPE, 0) != GATEWAY_TYPE_PRO:
        return None
    return uuid.hex()


def _fields(data: bytes) -> dict[int, int | bytes]:
    """Decode the varint and length-delimited fields of a protobuf message.

    Raise ValueError for other wire types and for truncated data.
    """
    fields: dict[int, int | bytes] = {}
    pos = 0
    while pos < len(data):
        key, pos = _varint(data, pos)
        wire_type = key & 0x07
        value: int | bytes
        if wire_type == WIRE_TYPE_VARINT:
            value, pos = _varint(data, pos)
        elif wire_type == WIRE_TYPE_LENGTH_DELIMITED:
            length, pos = _varint(data, pos)
            if pos + length > len(data):
                raise ValueError("truncated field")
            value = data[pos : pos + length]
            pos += length
        else:
            raise ValueError(f"unexpected wire type {wire_type}")
        fields[key >> 3] = value
    return fields


def _bytes(fields: dict[int, int | bytes], number: int) -> bytes | None:
    """Return the length-delimited field ``number``, or None."""
    value = fields.get(number)
    return value if isinstance(value, bytes) else None


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    """Decode the varint at ``pos`` and return it with the position after it."""
    value = 0
    shift = 0
    while pos < len(data):
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise ValueError("truncated varint")
