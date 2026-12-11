# Zehnder ComfoConnect PRO for Home Assistant

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=AlCalzone&repository=ha-comfoconnect-modbus&category=integration)
[![Open your Home Assistant instance and start setting up the integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=comfoconnect_modbus)

Connect a Zehnder ComfoAir Q or ComfoAir Flex ventilation unit to Home Assistant through the ComfoConnect PRO gateway. The integration talks to the gateway over Modbus TCP on your network. It can also use Modbus RTU on the gateway's RS-485 terminals. Its domain is `comfoconnect_modbus`.

It reads the airflow, the temperature and humidity of each air stream, the CO₂ level of each zone, the filter life and the unit's alarms. It sets the fan speed, auto mode, away, boost and the temperature profile.

## Use cases

- Boost the ventilation while you shower or cook. An automation picks the fan's **Boost** preset when a bathroom humidity sensor rises.
- Lower the ventilation while nobody is home. Pick **Away** when the last person leaves.
- Follow the CO₂ level per room. A CO₂ zone becomes a device with a CO₂ sensor once it reports a CO₂ level.
- Know when to change the filters. **Filter days remaining** counts down. The **Filter** binary sensor turns on when the filters are due.
- Get told about alarms. **Active error 1** names the alarm the unit reports.

## Supported devices

- The Zehnder ComfoConnect PRO gateway (product number 30006323), connected over ComfoNet to a ComfoAir Q or a ComfoAir Flex.
- Optional parts on the same unit: a room sensor, CO₂ sensors, a ComfoCool and a ComfoHood.

These are not supported:

- The older ComfoConnect LAN C gateway. Use Home Assistant's own [Zehnder ComfoAir Q](https://www.home-assistant.io/integrations/comfoconnect/) integration for it.
- ComfoAir Classic units (ComfoAir 160 to 550, SL and Standard models). The gateway connects to them. It serves Modbus only for the ComfoAir Q and Flex.

## Prerequisites

- Home Assistant 2026.11 or later.
- On the gateway's web interface, for example `http://comfoconnectpro.local`, open the **Protocols and services** page. Select **Modbus TCP** or **Modbus RTU** and note the unit ID. The default is `1`.
- For Modbus TCP, note the gateway's IP address from its **Network** page.
- For Modbus RTU, note the baud rate and parity. Wire the gateway's terminals A and B to your RS-485 adapter.

## Installation

1. Click the first badge at the top of this page. It opens the integration in your Marketplace. You can also search the Marketplace (or HACS) for **Zehnder ComfoConnect PRO**.
2. Download it and restart Home Assistant.

If the integration doesn't show up in the search, add this repository as a custom repository:

1. Open the menu in the top right corner of the Marketplace (or of HACS) and choose **Custom repositories**.
2. Add `https://github.com/AlCalzone/ha-comfoconnect-modbus` with the type **Integration**.
3. Find **Zehnder ComfoConnect PRO**, download it, and restart Home Assistant.

## Configuration

1. Go to **Settings** > **Devices & services**, select **Add integration**, and choose **Zehnder ComfoConnect PRO**. The second badge at the top of this page does the same.
2. Choose **Network (Modbus TCP)** or **Serial port (Modbus RTU)**.
3. Fill in the settings below and select **Submit**.

The settings:

- **Host** (Modbus TCP): the hostname or IP address of the gateway. The form suggests the gateway's default hostname `comfoconnectpro.local`. If Home Assistant can't resolve it, enter the IP address from the gateway's **Network** page.
- **Port** (Modbus TCP): the Modbus TCP port. The gateway uses `502`.
- **Serial port** (Modbus RTU): the serial port wired to the gateway's RS-485 terminals. Ports shared over the network by a serial proxy, such as an ESPHome device, are listed too.
- **Baud rate** (Modbus RTU): the baud rate set on the gateway. The default is 19200.
- **Parity** (Modbus RTU): the parity set on the gateway. The default is even. Without parity, the gateway uses 2 stop bits. The integration does the same.
- **Modbus unit ID**: the unit ID set on the gateway. The default is `1`.

The integration checks that the gateway reaches a supported ventilation unit before it creates the entry.

Two gateways on the same RS-485 bus share one connection to the serial port. A Modbus hub set up in YAML with the [Modbus](https://www.home-assistant.io/integrations/modbus/) integration opens its own connection. Don't point it at a serial port this integration uses.

### Discovery

Home Assistant finds a ComfoConnect PRO on the network by itself and offers it under **Settings** > **Devices & services** > **Discovered**. The gateway is found through its hostname `comfoconnectpro` and its network module's MAC prefix. The integration connects to a discovered gateway on port 502 with unit ID 1. If the gateway refuses the connection, the card asks you to select **Modbus TCP** on the gateway's **Protocols and services** page. Then submit the card again. If you changed the unit ID on the gateway, ignore the card and add the gateway by hand with that unit ID.

The integration asks a gateway on the network for its UUID over UDP port 56747, the port of the ComfoConnect LAN C discovery. The UUID lets it recognize a gateway it already knows, also under another IP address or hostname. When a known gateway gets a new IP address, discovery updates an entry set up with an IP address. An entry set up with a hostname keeps it.

A firewall between Home Assistant and the gateway must let UDP port 56747 through. Otherwise no gateway shows up under **Discovered**. Setup by hand still works. The integration then can't recognize the same gateway under another address.

A gateway reached over RS-485 can't be discovered. The UUID can only be read over the network, so an entry that you switch to RS-485 loses it. A gateway that is also on the network then shows up under **Discovered** again. Ignore it there.

### Reconfiguration

To change the host, the port, the serial settings or the unit ID later, use **Reconfigure**. You can also switch between Modbus TCP and Modbus RTU there.

1. Go to **Settings** > **Devices & services** and select **Zehnder ComfoConnect PRO**.
2. Open the menu of the entry and choose **Reconfigure**.
3. Choose **Network (Modbus TCP)** or **Serial port (Modbus RTU)**.
4. Change the settings and select **Submit**.

The integration checks the new settings the same way as during setup. It keeps the old ones if the check fails. It also refuses a host that answers with the UUID of another gateway.

Two gateways on one RS-485 bus must use the same baud rate and parity. To change the line settings of both:

1. Disable the second entry.
2. Set the new baud rate and parity on the first gateway's **Protocols and services** page.
3. Reconfigure the first entry to the new settings.
4. Set the same baud rate and parity on the second gateway's **Protocols and services** page.
5. Enable the second entry and reconfigure it to the same settings.

## Entities

The entities belong to one device, named after the entry. Each CO₂ zone gets its own device under it.

A CO₂ zone device stays when its sensor is gone. To delete it, open the device and choose **Delete** in its menu. This works while the zone reports no CO₂ level, and while the entry isn't loaded. If the zone reports again later, its device comes back. That includes the next setup of the entry.

### Fan

The fan is named after the device. Its three speeds are the unit's levels: low (33 %), medium (66 %) and high (100 %). It also has three presets, described under [Fan presets](#fan-presets).

- Choosing a speed turns auto mode, away and boost off. The speed stays until you choose **Auto** again.
- The unit can't be turned off over Modbus. The fan refuses to turn off. It also refuses a speed of 0 %.
- The fan shows off and 0 % while the unit is in standby. Standby can only be ended at the unit, so turning the fan on without a speed or preset is refused then.
- The fan shows a change at once. It reads the unit again 3 seconds later, once the unit has applied the change.

### Sensors

- **Airflow**, in m³/h.
- **Extract air temperature**, **Exhaust air temperature**, **Outdoor air temperature** and **Supply air temperature**. Extract air comes from the rooms into the unit. Exhaust air leaves the house. Supply air goes into the rooms.
- **Extract air humidity**, **Exhaust air humidity**, **Outdoor air humidity** and **Supply air humidity**.
- **Room temperature** and **Room humidity**, added once a room sensor reports.
- **Carbon dioxide** on the devices **CO₂ zone 1** to **CO₂ zone 8**, added once a zone reports a level. A zone groups up to 8 CO₂ sensors on the unit.
- **Filter days remaining**.
- **Comfort temperature**: the temperature the unit aims for, from the temperature profile and its mode.
- **Boost time remaining**: the time left on a running boost, or 0.
- **Active error 1** to **Active error 5** (diagnostic): the alarms the unit reports, by name. Only the first one is enabled by default.

### Binary sensors

- **Filter**: on when the filters must be replaced.
- **Standby**: on while the unit is in standby.
- **Error** (diagnostic): on while at least one alarm is active.
- **ComfoHood**: on while the ComfoHood cooker hood runs. The gateway can't tell whether a ComfoHood is fitted, so the sensor is added the first time the hood runs. After that it stays.

### Selects

- **Temperature profile**: normal, cold or warm. It applies in the adaptive and fixed profile modes.
- **Temperature profile mode**: adaptive, fixed or external setpoint.

### Numbers

- **External setpoint**: the comfort temperature in the external setpoint mode, from 0 to 40 °C. It is unavailable in the other modes.
- **Boost duration**: how long a boost started from Home Assistant lasts, from 60 to 65534 seconds. The default is 1800 seconds (30 minutes). The gateway reads back only the time left on a running boost, so Home Assistant keeps the duration and writes it before each boost. If you disable the entity, boosts keep the last duration until the integration loads again, for example after a restart. Then they use 30 minutes. A boost started from Zehnder's app uses the app's duration.

### Switch

- **ComfoCool**: whether a ComfoCool unit may cool. It is disabled by default, because the gateway can't tell whether a ComfoCool is fitted. Enable it if you have one. Without a ComfoCool, the switch reads on. The switch is unavailable while the unit reports that the ComfoCool is no longer detected.

### Button

- **Reset errors**: clears the unit's alarms.

## Fan presets

- **Auto** hands the speed to the unit's auto mode.
- **Away** runs the unit's away function. The fan shows no speed meanwhile.
- **Boost** runs the fans at high speed for the **Boost duration**. Zehnder's app calls it the party timer. Starting a boost ends away. Choosing **Boost** again during a running boost starts it over with the full **Boost duration**. The preset list in the dashboard can't do that, because it sends nothing for the preset it already shows. An action or automation can.

Away and boost run on top of auto mode or the chosen speed. When they end, the unit returns to it.

## Examples

Boost the ventilation after a shower:

```yaml
automation:
  - alias: "Boost ventilation after a shower"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.bathroom_humidity
        above: 75
    actions:
      - action: fan.set_preset_mode
        target:
          entity_id: fan.comfoair
        data:
          preset_mode: boost
```

Switch to away while nobody is home:

```yaml
automation:
  - alias: "Ventilation away mode"
    triggers:
      - trigger: state
        entity_id: zone.home
        to: "0"
    actions:
      - action: fan.set_preset_mode
        target:
          entity_id: fan.comfoair
        data:
          preset_mode: away
```

## Data updates

The integration polls the gateway every 30 seconds. After a change from Home Assistant, it polls again 3 seconds later.

It reads the data in three groups: the status with the alarms (`status`), the measurements (`sensors`), and the settings (`controls`). The settings include the comfort temperature and the boost time remaining. If one group fails to read, only the entities from that group become unavailable. The fan and the **ComfoCool** switch need both the settings and the status.

All entities become unavailable when every group fails, when the link to the gateway drops, or when the gateway loses its ventilation unit. They come back with the next poll that succeeds. **Boost duration** stays available, because Home Assistant keeps its value.

## Known limitations

- The ventilation unit can't be turned off or put into standby over Modbus.
- The gateway can't tell whether a ComfoCool or a ComfoHood is fitted. The **ComfoCool** switch reads on without one.
- The ComfoCool and ComfoHood support follows the gateway's register map. It is not tested on real hardware.
- The integration tells gateways apart by their UUID. It can read the UUID only over UDP port 56747. Without the UUID, a Modbus TCP gateway is known by host and port. A Modbus RTU gateway is always known by serial port and unit ID. The same gateway added once by IP address and once by hostname then shows up twice.
- Two gateways behind one Modbus TCP-to-RTU converter, on different unit IDs, can't both be added. The integration knows a gateway without a UUID by host and port only.
- Discovery finds only gateways on the network.
- The manual does not say what a CO₂ zone without a sensor reports. The integration takes 0 to mean no sensor.
- The manual gives no range for the external setpoint. The integration allows 0 to 40 °C.
- A CO₂ zone device stays after its sensor is gone, until you delete it. The unit gives no sign that a zone is gone. A zone also reads 0 while its sensor drops out for a moment.

## Troubleshooting

### The gateway has no path to the ventilation unit

The gateway answers. It refuses every read with the Modbus exception "gateway path unavailable" (code 10). Zehnder's app still reaches the unit. All LEDs on the gateway are green. Adding the gateway fails with "The gateway answered, but it has no path to a ventilation unit". An existing entry turns all its entities unavailable. The log then says "The ComfoConnect PRO has no path to the ventilation unit". The diagnostics show exception code 10 under `raw_errors`.

To fix it, power-cycle the ventilation unit: switch it off at the mains and on again. Then reload the integration. Saving the gateway's settings restarts the gateway. That did not help in testing. Waiting 5 minutes did not help either.

### The gateway does not reach a ventilation unit

The gateway answered. It reports a connection state other than OK:

- **30**: the unit on ComfoNet is not a ComfoAir Q or Flex.
- **40**: the unit's firmware is not compatible with the gateway. Update the unit's firmware.
- **50**: the gateway finds no unit. Check the ComfoNet cable.

### Failed to connect

- Check that Modbus TCP or Modbus RTU is selected on the gateway's **Protocols and services** page. It must match what you chose in Home Assistant.
- Check the unit ID.
- For Modbus RTU, check the baud rate, the parity, and the A and B wiring.

### Another entry uses the serial port with other link settings

Two gateways on one serial port must use the same baud rate and parity. Use the same line settings. To change them on both gateways, follow the steps under [Reconfiguration](#reconfiguration).

### The gateway does not show up under Discovered

Check that UDP port 56747 is open between Home Assistant and the gateway. You can always set up the gateway by hand.

### Reporting problems

Open an [issue](https://github.com/AlCalzone/ha-comfoconnect-modbus/issues) and attach the diagnostics: on the integration's page, open the menu of the entry and choose **Download diagnostics**. They hold the values from the last poll and a new raw read of every register block the integration polls. The host and the serial port are redacted.

To see what the integration does, turn on debug logging:

```yaml
logger:
  logs:
    custom_components.comfoconnect_modbus: debug
    comfoconnect_pro_modbus: debug
```

## Removal

1. Go to **Settings** > **Devices & services** and select **Zehnder ComfoConnect PRO**.
2. Open the menu of the entry and choose **Delete**.
3. To remove the files too, open the integration in the Marketplace and remove it. Then restart Home Assistant.
4. On the gateway's **Protocols and services** page, set the protocol back to **None** if nothing else uses Modbus.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache License 2.0
