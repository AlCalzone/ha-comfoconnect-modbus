"""Config flow for Zehnder ComfoConnect PRO gateways."""

from collections.abc import Iterable, Mapping
import ipaddress
import logging
import os
from typing import Any, override

from comfoconnect_pro_modbus import (
    ComfoConnectPro,
    ConnectionState,
    NoVentilationUnitError,
)
from modbus_connection import ModbusError, ModbusSerialParams, ModbusTcpParams
import probatio

from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_IGNORE,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_DEVICE, CONF_HOST, CONF_PORT, CONF_TYPE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    SerialPortSelector,
    TextSelector,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from . import lan_discovery
from .const import (
    BAUDRATES,
    CONF_BAUDRATE,
    CONF_PARITY,
    CONF_UNIT_ID,
    DEFAULT_BAUDRATE,
    DEFAULT_HOST,
    DEFAULT_NAME,
    DEFAULT_PARITY,
    DEFAULT_PORT,
    DEFAULT_UNIT_ID,
    DOMAIN,
    PARITIES,
    TYPE_SERIAL,
    TYPE_TCP,
)

_LOGGER = logging.getLogger(__name__)

STEP_RECONFIGURE_SERIAL = "reconfigure_serial"
STEP_RECONFIGURE_TCP = "reconfigure_tcp"

UNIT_ID_SELECTOR = probatio.All(
    NumberSelector(NumberSelectorConfig(mode=NumberSelectorMode.BOX, min=1, max=247)),
    probatio.Coerce(int),
)

STEP_TCP_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): TextSelector(),
        probatio.Required(CONF_PORT, default=DEFAULT_PORT): probatio.All(
            NumberSelector(
                NumberSelectorConfig(mode=NumberSelectorMode.BOX, min=1, max=65535)
            ),
            probatio.Coerce(int),
        ),
        probatio.Required(CONF_UNIT_ID, default=DEFAULT_UNIT_ID): UNIT_ID_SELECTOR,
    }
)

STEP_SERIAL_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_DEVICE): SerialPortSelector(),
        probatio.Required(CONF_BAUDRATE, default=str(DEFAULT_BAUDRATE)): probatio.All(
            SelectSelector(
                SelectSelectorConfig(
                    options=[str(baudrate) for baudrate in BAUDRATES],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            probatio.Coerce(int),
        ),
        probatio.Required(CONF_PARITY, default=DEFAULT_PARITY): SelectSelector(
            SelectSelectorConfig(
                options=list(PARITIES),
                mode=SelectSelectorMode.DROPDOWN,
                translation_key=CONF_PARITY,
            )
        ),
        probatio.Required(CONF_UNIT_ID, default=DEFAULT_UNIT_ID): UNIT_ID_SELECTOR,
    }
)


def create_modbus_params(
    data: Mapping[str, Any],
) -> ModbusSerialParams | ModbusTcpParams:
    """Build the Modbus link parameters from config entry data."""
    if data[CONF_TYPE] == TYPE_SERIAL:
        parity = PARITIES[data[CONF_PARITY]]
        return ModbusSerialParams(
            device=data[CONF_DEVICE],
            baudrate=data[CONF_BAUDRATE],
            parity=parity,
            # The gateway takes 2 stop bits without parity and 1 with it
            stopbits=2 if parity == "N" else 1,
        )
    return ModbusTcpParams(host=data[CONF_HOST], port=data[CONF_PORT])


def _link_data(connection_type: str, user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Build the entry data from the form input, with the host in lowercase."""
    data = {CONF_TYPE: connection_type, **user_input}
    if CONF_HOST in data:
        # Lowercase the host, but keep an IPv6 scope ID such as %Eth0 as typed
        host, percent, scope = data[CONF_HOST].strip().partition("%")
        data[CONF_HOST] = host.lower() + percent + scope
    return data


def _link_identity(data: Mapping[str, Any], ports: Mapping[str, str]) -> dict[str, Any]:
    """Return the entry data that identifies a gateway, for duplicate checks.

    ``ports`` maps each serial path to the port it resolves to. A TCP gateway
    may answer on any unit ID, so the unit ID counts only for RTU.
    """
    if data[CONF_TYPE] == TYPE_SERIAL:
        return {
            CONF_TYPE: TYPE_SERIAL,
            CONF_DEVICE: ports[data[CONF_DEVICE]],
            CONF_UNIT_ID: data[CONF_UNIT_ID],
        }
    return {key: data[key] for key in (CONF_TYPE, CONF_HOST, CONF_PORT)}


async def _async_probe(hass: HomeAssistant, data: Mapping[str, Any]) -> None:
    """Connect to the gateway and check it reaches a ventilation unit, or raise."""
    params = create_modbus_params(data)
    async with async_get_temporary_unit(hass, params, data[CONF_UNIT_ID]) as unit:
        await ComfoConnectPro.async_detect(unit)


class ComfoConnectProConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a ComfoConnect PRO config flow."""

    VERSION = 1

    _discovered_data: dict[str, Any]

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user pick how the gateway is reached."""
        return self.async_show_menu(
            step_id="user", menu_options=[TYPE_TCP, TYPE_SERIAL]
        )

    async def async_step_tcp(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a gateway reached over the network."""
        return await self._async_step_link(TYPE_TCP, STEP_TCP_DATA_SCHEMA, user_input)

    async def async_step_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a gateway reached over RS-485."""
        return await self._async_step_link(
            TYPE_SERIAL, STEP_SERIAL_DATA_SCHEMA, user_input
        )

    async def _async_step_link(
        self,
        connection_type: str,
        schema: probatio.Schema,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """Ask for the link settings, then probe the gateway with them."""
        errors: dict[str, str] = {}
        description_placeholders: dict[str, str] = {}
        if user_input is not None:
            data = _link_data(connection_type, user_input)
            await self._async_set_gateway_uuid(data)
            await self._async_abort_if_configured(data)
            errors, description_placeholders = await self._async_check_port(data)
            if not errors:
                errors, description_placeholders = await self._async_validate(data)
            if not errors:
                # Check again because another flow may have added the gateway during the probe
                await self._async_abort_if_configured(data)
                return self.async_create_entry(title=DEFAULT_NAME, data=data)

        suggested = _suggested(user_input)
        if user_input is None and connection_type == TYPE_TCP:
            # The gateway answers to this mDNS name out of the box
            suggested = {CONF_HOST: DEFAULT_HOST}
        return self.async_show_form(
            step_id=connection_type,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    @override
    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle a gateway found through DHCP."""
        ip_address = discovery_info.ip
        uuid = await lan_discovery.async_get_gateway_uuid(ip_address)
        if uuid is None:
            return self.async_abort(reason="cannot_connect")
        entry = await self.async_set_unique_id(uuid)
        updates = None
        # Keep a hostname, because it still leads to the gateway
        if entry is not None and _is_ip_address(entry.data.get(CONF_HOST)):
            updates = {CONF_HOST: ip_address}
        self._abort_if_unique_id_configured(updates=updates)
        self._discovered_data = {
            CONF_TYPE: TYPE_TCP,
            CONF_HOST: ip_address,
            CONF_PORT: DEFAULT_PORT,
            CONF_UNIT_ID: DEFAULT_UNIT_ID,
        }
        await self._async_abort_if_configured(self._discovered_data)
        self.context["title_placeholders"] = {"host": ip_address}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Probe the discovered gateway and ask the user to set it up."""
        host = self._discovered_data[CONF_HOST]
        description_placeholders: dict[str, str]
        uuid = self.unique_id
        if user_input is not None:
            # DHCP may have given the address to another gateway since discovery
            uuid = await lan_discovery.async_get_gateway_uuid(host)
            if uuid is not None and uuid != self.unique_id:
                if self.hass.config_entries.async_entry_for_domain_unique_id(
                    DOMAIN, uuid
                ):
                    return self.async_abort(reason="already_configured")
                return self.async_abort(reason="gateway_changed")
        if uuid is None:
            errors, description_placeholders = {"base": "cannot_connect"}, {}
        else:
            errors, description_placeholders = await self._async_validate(
                self._discovered_data
            )
        if user_input is not None and not errors:
            await self._async_abort_if_configured(self._discovered_data)
            return self.async_create_entry(
                title=DEFAULT_NAME, data=self._discovered_data
            )
        return self.async_show_form(
            step_id="discovery_confirm",
            errors=errors,
            description_placeholders={
                "host": self._discovered_data[CONF_HOST],
                **description_placeholders,
            },
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user pick how the gateway is reached now."""
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=[STEP_RECONFIGURE_TCP, STEP_RECONFIGURE_SERIAL],
        )

    async def async_step_reconfigure_tcp(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a gateway that is now reached over the network."""
        return await self._async_step_reconfigure_link(
            STEP_RECONFIGURE_TCP, TYPE_TCP, STEP_TCP_DATA_SCHEMA, user_input
        )

    async def async_step_reconfigure_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a gateway that is now reached over RS-485."""
        return await self._async_step_reconfigure_link(
            STEP_RECONFIGURE_SERIAL, TYPE_SERIAL, STEP_SERIAL_DATA_SCHEMA, user_input
        )

    async def _async_step_reconfigure_link(
        self,
        step_id: str,
        connection_type: str,
        schema: probatio.Schema,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """Ask for the new link settings, then probe the gateway with them."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        description_placeholders: dict[str, str] = {}
        if user_input is not None:
            data = _link_data(connection_type, user_input)
            await self._async_set_gateway_uuid(data)
            if self.unique_id is not None and entry.unique_id is not None:
                self._abort_if_unique_id_mismatch(reason="wrong_gateway")
            await self._async_abort_if_configured(data)
            errors, description_placeholders = await self._async_check_port(data)
            if not errors:
                released = await self._async_release_link(entry, data)
                try:
                    errors, description_placeholders = await self._async_validate(data)
                    if not errors:
                        await self._async_abort_if_configured(data)
                        unique_id = None
                        if connection_type == TYPE_TCP:
                            # Keep the entry's UUID when the new host can't tell
                            unique_id = self.unique_id or entry.unique_id
                        if unique_id is not None:
                            await async_remove_ignored_entry(self.hass, unique_id)
                            # Another flow may have claimed the UUID during the awaits
                            if any(
                                other.unique_id == unique_id
                                for other in self._other_entries()
                            ):
                                raise AbortFlow("already_configured")
                        return self.async_update_reload_and_abort(
                            entry, unique_id=unique_id, data=data
                        )
                finally:
                    # Set the entry back up on its old settings. Skip it when the
                    # update already reloads it, or something else set it up.
                    if released and entry.state is ConfigEntryState.NOT_LOADED:
                        await self.hass.config_entries.async_setup(entry.entry_id)
        elif entry.data[CONF_TYPE] == connection_type:
            user_input = dict(entry.data)

        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                schema, _suggested(user_input)
            ),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    async def _async_release_link(
        self, entry: ConfigEntry, data: Mapping[str, Any]
    ) -> bool:
        """Unload the entry if it holds the same port with other link settings.

        Return whether the entry was unloaded.
        """
        # The shared connection refuses other link settings for an endpoint
        # while the entry holds it. A serial port must not be opened twice.
        # An entry waiting to retry its setup is unloaded too, so the retry
        # can't take the port during the probe.
        if (
            entry.state not in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY)
            or create_modbus_params(data) == create_modbus_params(entry.data)
            or not await self._async_same_port(entry.data, data)
        ):
            return False
        return await self.hass.config_entries.async_unload(entry.entry_id)

    def _other_entries(self) -> list[ConfigEntry]:
        """Return the entries besides the one this flow reconfigures."""
        entries = self._async_current_entries(include_ignore=False)
        if self.source != SOURCE_RECONFIGURE:
            return entries
        entry_id = self._get_reconfigure_entry().entry_id
        return [entry for entry in entries if entry.entry_id != entry_id]

    async def _async_ports(self, datas: Iterable[Mapping[str, Any]]) -> dict[str, str]:
        """Map the serial path of each entry data to the port it resolves to."""
        paths = {data[CONF_DEVICE] for data in datas if data[CONF_TYPE] == TYPE_SERIAL}
        # Resolve links such as /dev/serial/by-id to the device they name
        return await self.hass.async_add_executor_job(_real_paths, paths)

    async def _async_abort_if_configured(self, data: Mapping[str, Any]) -> None:
        """Abort if another entry has the flow's UUID or reaches the same link."""
        others = self._other_entries()
        if self.source != SOURCE_RECONFIGURE:
            self._abort_if_unique_id_configured()
        elif self.unique_id is not None and any(
            entry.unique_id == self.unique_id for entry in others
        ):
            raise AbortFlow("already_configured")
        ports = await self._async_ports([data, *(entry.data for entry in others)])
        identity = _link_identity(data, ports)
        if any(_link_identity(entry.data, ports) == identity for entry in others):
            raise AbortFlow("already_configured")

    async def _async_same_port(
        self, current: Mapping[str, Any], new: Mapping[str, Any]
    ) -> bool:
        """Return whether both entry data open the same serial port."""
        # A TCP endpoint has no line settings to differ in, so only a serial
        # port can be held with other settings
        if current[CONF_TYPE] != TYPE_SERIAL or new[CONF_TYPE] != TYPE_SERIAL:
            return False
        ports = await self._async_ports([current, new])
        return ports[current[CONF_DEVICE]] == ports[new[CONF_DEVICE]]

    async def _async_check_port(
        self, data: Mapping[str, Any]
    ) -> tuple[dict[str, str], dict[str, str]]:
        """Return an error if another loaded entry holds the port differently."""
        # Core pools connections by the literal path, so it can't refuse a
        # second path to the same port by itself
        for entry in self._other_entries():
            if (
                entry.state is ConfigEntryState.LOADED
                and await self._async_same_port(entry.data, data)
                and _line_settings(entry.data) != _line_settings(data)
            ):
                return {"base": "link_in_use"}, {"endpoint": data[CONF_DEVICE]}
        return {}, {}

    async def _async_set_gateway_uuid(self, data: Mapping[str, Any]) -> None:
        """Make the UUID of a TCP gateway the flow's unique ID, or clear it."""
        uuid = None
        if data[CONF_TYPE] == TYPE_TCP:
            # A gateway that doesn't answer may still speak Modbus TCP, for
            # example behind a firewall that passes only port 502. The link
            # settings then identify it.
            uuid = await lan_discovery.async_get_gateway_uuid(data[CONF_HOST])
        await self.async_set_unique_id(uuid, raise_on_progress=False)

    async def _async_validate(
        self, data: dict[str, Any]
    ) -> tuple[dict[str, str], dict[str, str]]:
        """Probe the gateway and return the errors and placeholders to show."""
        try:
            await _async_probe(self.hass, data)
        except NoVentilationUnitError as err:
            # With state OK, the gateway reported the unit, then lost its path to it
            if err.code is None or err.state is ConnectionState.OK:
                return {"base": "no_path_to_unit"}, {}
            return {"base": "no_ventilation_unit"}, {"state": str(err.code)}
        except (ModbusError, HomeAssistantError) as err:
            _LOGGER.debug("Could not reach the gateway: %r", err)
            if self.source == SOURCE_DHCP and _is_refused(err):
                return {"base": "modbus_tcp_disabled"}, {}
            if (
                isinstance(err, HomeAssistantError)
                and err.translation_domain == "modbus"
                and err.translation_key == "device_in_use"
            ):
                # Another config entry holds the endpoint with other link settings
                if data[CONF_TYPE] == TYPE_SERIAL:
                    return {"base": "link_in_use"}, {"endpoint": data[CONF_DEVICE]}
                return {"base": "tcp_link_in_use"}, {"endpoint": _tcp_endpoint(data)}
            return {"base": "cannot_connect"}, {}
        except Exception:
            _LOGGER.exception("Unexpected error while probing the gateway")
            return {"base": "unknown"}, {}
        return {}, {}


async def async_remove_ignored_entry(hass: HomeAssistant, unique_id: str) -> None:
    """Remove the ignored entry with ``unique_id``, if there is one."""
    entry = hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, unique_id)
    if entry is not None and entry.source == SOURCE_IGNORE:
        await hass.config_entries.async_remove(entry.entry_id)


def _is_ip_address(host: str | None) -> bool:
    """Return whether ``host`` is an IP address."""
    if host is None:
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _is_refused(err: BaseException) -> bool:
    """Return whether ``err`` or one of its causes is a refused connection."""
    cause: BaseException | None = err
    while cause is not None:
        if isinstance(cause, ConnectionRefusedError):
            return True
        cause = cause.__cause__
    return False


def _real_paths(paths: Iterable[str]) -> dict[str, str]:
    """Map each path to itself with its links resolved."""
    return {path: os.path.realpath(path) for path in paths}


def _line_settings(data: Mapping[str, Any]) -> tuple[int, str]:
    """Return the baud rate and parity of serial entry data."""
    return data[CONF_BAUDRATE], data[CONF_PARITY]


def _tcp_endpoint(data: Mapping[str, Any]) -> str:
    """Return the host and port as the user entered them, with IPv6 in brackets."""
    host = data[CONF_HOST]
    if ":" in host:
        host = f"[{host}]"
    return f"{host}:{data[CONF_PORT]}"


def _suggested(user_input: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return the form input as suggested values, with the baud rate as a string."""
    if user_input is None:
        return None
    suggested = dict(user_input)
    if CONF_BAUDRATE in suggested:
        suggested[CONF_BAUDRATE] = str(suggested[CONF_BAUDRATE])
    return suggested
