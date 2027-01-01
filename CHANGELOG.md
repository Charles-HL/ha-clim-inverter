# Changelog

## 1.2.0

- The fan speed is always chosen from the room temperature: the automatic speed is replaced by a medium one.
- When the room sensor is lost, the unit gets the exact set point and an automatic fan, and regulates with its own sensor. The lost temperature is no longer displayed.

## 1.1.1

- Fixed: with the quiet option off, the gentle fan could keep a room stuck below its set point. It is now used only once the set point is reached, and dropped when the room drifts away.

## 1.1.0

- New option, on by default: a strong fan speed when the room is at least 1.5 °C away from the set point, instead of the automatic one.

## 1.0.0

First version.

- Room thermostat that modulates an air conditioner: temperature, fan speed, eco, boost and swing.
- Works with any `climate` entity that can heat or cool.
- Sends a single infrared frame per change to units of the core Daikin Infrared integration.
- Setup, options and reconfiguration from the user interface, in English and French.
