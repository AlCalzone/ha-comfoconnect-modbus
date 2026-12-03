"""Constants for the Zehnder ComfoConnect PRO integration."""

from typing import Literal

DOMAIN = "comfoconnect_modbus"
MANUFACTURER = "Zehnder"
MODEL = "ComfoConnect PRO"

DEFAULT_NAME = "ComfoAir"
DEFAULT_BAUDRATE = 19200
DEFAULT_HOST = "comfoconnectpro.local"
DEFAULT_PARITY = "even"
DEFAULT_PORT = 502
DEFAULT_UNIT_ID = 1
SCAN_INTERVAL = 30
# `WRITE_SETTLE_TIME` is how long to wait for the unit to show a write, in seconds.
# Coils follow in under 0.5 s and the preset register in about 2 s.
WRITE_SETTLE_TIME = 3
# `BOOST_DURATION` is the default boost length, in seconds
BOOST_DURATION = 1800
# `BOOST_DURATION_MIN` and `BOOST_DURATION_MAX` bound the boost length, in seconds.
# The gateway reads 65535 as 24 hours, so the maximum stays below it.
BOOST_DURATION_MIN = 60
BOOST_DURATION_MAX = 65534

# `BAUDRATES` lists the baud rates that the gateway's Protocols and services page offers
BAUDRATES = (
    9600,
    14400,
    19200,
    28800,
    38400,
    57600,
    115200,
    128000,
    230400,
    256000,
    460800,
    921600,
)
PARITIES: dict[str, Literal["E", "O", "N"]] = {"even": "E", "odd": "O", "none": "N"}

CONF_BAUDRATE = "baudrate"
CONF_PARITY = "parity"
CONF_UNIT_ID = "unit_id"

TYPE_SERIAL = "serial"
TYPE_TCP = "tcp"
