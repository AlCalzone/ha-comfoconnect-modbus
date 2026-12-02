# Zehnder ComfoConnect PRO for Home Assistant

Connect a Zehnder ComfoAir Q or Flex ventilation unit to Home Assistant through the ComfoConnect PRO gateway, over Modbus TCP or Modbus RTU. The integration's domain is `comfoconnect_modbus`.

This release has the fan, the sensors and binary sensors, the temperature profile selects, two numbers, the ComfoCool switch and the Reset errors button.

## Requirements

- Home Assistant 2026.11 or later.
- A ComfoConnect PRO gateway (product number 30006323) on ComfoNet with a ComfoAir Q or ComfoAir Flex. The older ComfoConnect LAN C is covered by Home Assistant's own [Zehnder ComfoAir Q](https://www.home-assistant.io/integrations/comfoconnect/) integration.
- On the gateway's web interface (for example `http://comfoconnectpro.local`), on the **Protocols and services** page: **Modbus TCP** or **Modbus RTU** selected. Note the unit ID, `1` by default.

## Installation

The integration is not in the Marketplace catalog yet. Add this repository as a custom repository:

1. Open the menu in the top right corner of the Marketplace (or of HACS) and choose **Custom repositories**.
2. Add `https://github.com/AlCalzone/ha-comfoconnect-modbus` with the type **Integration**.
3. Find **Zehnder ComfoConnect PRO**, download it, and restart Home Assistant.
4. Go to **Settings** > **Devices & services**, select **Add integration**, and choose **Zehnder ComfoConnect PRO**.
5. Choose **Network (Modbus TCP)** and enter the gateway's IP address, or **Serial port (Modbus RTU)** and pick the RS-485 port, baud rate and parity set on the gateway.

The integration checks that the gateway reaches a supported ventilation unit before it creates the entry.

### Discovery

Home Assistant finds a ComfoConnect PRO on the network by itself and offers it under **Settings** > **Devices & services** > **Discovered**. The gateway is found through its hostname `comfoconnectpro` and its network module's MAC prefix. The integration connects to a discovered gateway on port 502 with unit ID 1. If the gateway refuses the connection, the card asks you to select **Modbus TCP** on the gateway's **Protocols and services** page. Then submit the card again. If you changed the unit ID on the gateway, set it with **Reconfigure** afterwards.

The integration asks a gateway on the network for its UUID over UDP port 56747, the port of the ComfoConnect LAN C discovery. The UUID lets it recognize a gateway it already knows, also under another IP address or hostname. When a known gateway gets a new IP address, discovery updates an entry set up with an IP address. An entry set up with a hostname keeps it. A firewall between Home Assistant and the gateway must let UDP port 56747 through. Otherwise no gateway shows up under **Discovered**. Setup by hand still works, but the integration then can't recognize the same gateway under another address. The UUID can only be read over the network, so an entry that you switch to RS-485 loses it. A gateway that is also on the network then shows up under **Discovered** again. Ignore it there.

To change the host, the port, the serial settings or the unit ID later, open the integration's entry and choose **Reconfigure**. You can also switch between Modbus TCP and Modbus RTU there. The integration checks the new settings the same way before it saves them, and keeps the old ones if the check fails. It also refuses a host that answers with the UUID of another gateway. Two gateways on one RS-485 bus must use the same baud rate and parity, so change the line settings of the gateway that is alone on its port, or remove the other entry first.

## What you get

- **The fan**, named after the device, with three speeds (33 %, 66 % and 100 %) and three presets:
  - **Auto** hands the speed to the unit's auto mode.
  - **Away** runs the unit's away function. It has no speed of its own.
  - **Boost** runs the fans at the high speed for the **Boost duration**. Then the unit returns to the mode from before.

  Choosing a speed turns auto mode, away and boost off. The unit can't be turned off over Modbus, so the fan refuses a speed of 0 %. The fan shows off and 0 % while the unit is in standby. Standby can only be ended at the unit, so turning the fan on without a speed or preset is refused then. The fan shows a change at once and reads the unit again a few seconds later, once the unit has applied it.
- **Airflow**, and the temperature and humidity of the extract, exhaust, outdoor and supply air.
- **Room temperature** and **Room humidity**, added once the unit reports them.
- **Filter days remaining**, **Comfort temperature** and **Boost time remaining**.
- **Active error 1** to **5** with the alarm names. Only the first one is enabled by default.
- **Filter** (binary sensor): on when the filters must be replaced.
- **Standby** (binary sensor): on while the unit is in standby.
- **Error** (binary sensor, diagnostic): on while at least one alarm is active.
- **ComfoHood** (binary sensor): on while the ComfoHood cooker hood runs. The gateway can't tell whether a ComfoHood is fitted, so the sensor is added the first time the hood runs. After that it stays.
- **Temperature profile** (select): normal, cold or warm. It applies in the adaptive and fixed profile modes.
- **Temperature profile mode** (select): adaptive, fixed or external setpoint.
- **External setpoint** (number): the comfort temperature in the external setpoint mode, from 0 to 40 °C. It is unavailable in the other modes.
- **Boost duration** (number): how long a boost started from Home Assistant lasts, from 60 to 65534 seconds. The default is 30 minutes. The gateway reads back only the time left on a running boost, so Home Assistant keeps the duration and writes it before each boost. If you disable the entity, boosts keep the last duration until the integration loads again, for example after a restart. Then they use 30 minutes. A boost started from Zehnder's app uses the app's duration.
- **ComfoCool** (switch): whether a ComfoCool unit may cool. It is disabled by default, because the gateway can't tell whether a ComfoCool is fitted. Without one, the switch reads on. The switch is unavailable while the unit reports that the ComfoCool is no longer detected.
- **Reset errors** (button): clears the unit's alarms.
- One device per CO₂ zone, with that zone's CO₂ sensor, added once the zone reports a level.

The integration polls the gateway every 30 seconds.

## Reporting problems

Open an [issue](https://github.com/AlCalzone/ha-comfoconnect-modbus/issues) and attach the diagnostics: on the integration's page, open the menu of the entry and choose **Download diagnostics**. They hold the values from the last poll and a new raw read of every register block the integration polls. The host and the serial port are redacted.

To see what the integration does, turn on debug logging:

```yaml
logger:
  logs:
    custom_components.comfoconnect_modbus: debug
    comfoconnect_pro_modbus: debug
```

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache License 2.0
