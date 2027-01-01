# Clim Inverter

A room thermostat for Home Assistant that **modulates** an inverter air conditioner instead of switching it on and off.

Most software thermostats are made for electric heaters: they heat until the set point, stop, wait for the room to cool down, and start again. An inverter air conditioner works best when it runs gently and continuously. Clim Inverter reads your own room sensor and keeps adjusting what it asks the unit for.

- **Any brand**: drives any `climate` entity that can heat or cool.
- **Your sensor**: the room is measured where you live, not at the unit near the ceiling.
- **Fan, eco and boost** are used along with the temperature, when the unit supports them.
- **Learns each room**: the offset needed to settle on the set point is learned over time.
- **Few commands**: adjustments are spaced and grouped, which matters for units that beep.
- **Never turns your unit on by itself.**

Requires Home Assistant 2026.12 or later.

## How it works

```
room sensor + set point  →  Clim Inverter  →  your climate entity  →  air conditioner
```

| Room | What the unit is asked for |
|---|---|
| Far from the set point (1 °C or more) | Temperature pushed beyond the set point. High fan speed from 1.5 °C, highest from 2.5 °C, medium below. Boost for 20 minutes at most, if enabled and 2.5 °C or more away. |
| Close to the set point | Temperature adjusted degree by degree, quiet fan and eco. In a living room, a gentle fan without eco, once the set point is reached. |
| Past the set point | Temperature on the other side of the set point, so that the unit idles without being turned off. |
| Struggling to hold the set point | Eco is lifted first, then the quiet fan. In a living room, the fan goes back to medium. |

Your own changes are sent after 2 seconds, so that several presses make one command. Automatic adjustments are at least 7 minutes apart by default.

## Installation

**With HACS**: in HACS, open the menu, choose *Custom repositories*, add `https://github.com/Charles-HL/ha-clim-inverter` as an *Integration*, then download *Clim Inverter*.

**Manually**: copy `custom_components/clim_inverter` into the `custom_components` folder of your configuration.

Then restart Home Assistant.

## Setup

Go to *Settings > Devices & services > Add integration* and choose **Clim Inverter**. Add it once per room:

1. Choose a name, the air conditioner (for example `climate.living_room_ac`) and the room temperature sensor.
2. Adjust the regulation, or keep the defaults.

From then on, use only the new thermostat. You may want to hide the original entity.

### Options

They can be changed at any time with *Configure*, without a restart.

| Option | Default | Use |
|---|---|---|
| Quiet near the set point | On | Quiet fan and eco. Turn it off for a living room. |
| Strong fan to catch up | On | Faster, but louder when the room is far from the set point. |
| Use boost to catch up | Off | Faster start when the room is far from the set point. |
| Vertical swing | Unchanged | Force it on or off with each command. |
| Largest offset | 4 °C | How far beyond the set point heating can go. Cooling is limited to 2 °C. |
| Starting correction | 1 °C | Heating offset used before the room is learned. |
| Time between adjustments | 7 min | Increase it if the unit beeps too often. |
| Lowest and highest set point | 18–27 °C | Range offered by the thermostat. |

| | Bedroom | Living room |
|---|---|---|
| Quiet near the set point | On | Off |
| Use boost to catch up | Off | On |
| Largest offset | 4 °C | 5 °C |
| Starting correction | 1 °C | 2 °C |

To change the air conditioner or the sensor, use *Reconfigure*.

### Attributes

While the thermostat is on, it shows `stage` (`catch_up`, `hold` or `idle`), `requested_temperature`, `requested_fan_mode`, `requested_preset_mode` and `learned_correction`.

## Good to know

- **Heating and cooling are your choice.** The thermostat does not switch between them.
- **Physical remote**: if Home Assistant sees that the unit was turned off or changed mode, the thermostat follows. Many infrared units cannot report this, and Home Assistant then does not know about it.
- **Sensor problems**: the last temperature is kept for 30 minutes if the sensor is unavailable. After that, or if it has not reported for 2 hours, the unit gets your exact set point and an automatic fan, and regulates with its own sensor until yours is back. This is the only case where the automatic fan is used, unless the unit has no medium speed.
- **Commands refused**: three attempts are made, then a message appears in *Settings > Repairs*. The thermostat keeps trying.
- **After a restart**, the mode, the set point and what was learned are restored. Nothing is sent unless something has to change.
- **Removing a room** leaves the air conditioner as it is.

### Infrared units

Infrared works one way: a command can be missed without anyone knowing. Choosing *off* again sends it again.

With the core *Daikin Infrared* integration, all the settings are sent in a single frame, so the unit beeps once. This relies on internal parts of that integration. If they change, Clim Inverter falls back to one command per setting and writes a warning in the log.

## Troubleshooting

| Problem | What to check |
|---|---|
| The room stays below the set point | Let it run for a few hours to learn. Then increase *Largest offset*. |
| The room goes above the set point at first | Lower *Starting correction*. |
| Too many beeps | Increase *Time between adjustments*. |
| The fan speed never changes | The names used by the unit may be unknown. Open an issue with the diagnostics. |

To report a problem, download the diagnostics from the integration page and attach them to an issue. They contain the names of your entities.

To see every decision in the log:

```yaml
logger:
  logs:
    custom_components.clim_inverter: debug
```

## License

[MIT](LICENSE)
