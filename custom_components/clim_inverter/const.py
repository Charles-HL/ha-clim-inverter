"""Constants for the Clim Inverter integration."""

from typing import Final

DOMAIN: Final = "clim_inverter"

CONF_CLIMATE: Final = "climate_entity_id"
CONF_SENSOR: Final = "temperature_sensor_entity_id"

CONF_QUIET: Final = "quiet"
CONF_BOOST: Final = "boost"
CONF_STRONG_FAN: Final = "strong_fan"
CONF_SWING: Final = "swing"
CONF_MAX_OFFSET: Final = "max_offset"
CONF_INITIAL_CORRECTION: Final = "initial_correction"
CONF_MIN_INTERVAL: Final = "min_interval"
CONF_MIN_TEMP: Final = "min_temp"
CONF_MAX_TEMP: Final = "max_temp"

SWING_UNCHANGED: Final = "unchanged"

DEFAULT_OPTIONS: Final = {
    CONF_QUIET: True,
    CONF_BOOST: False,
    CONF_STRONG_FAN: True,
    CONF_SWING: SWING_UNCHANGED,
    CONF_MAX_OFFSET: 4.0,
    CONF_INITIAL_CORRECTION: 1.0,
    CONF_MIN_INTERVAL: 7,
    CONF_MIN_TEMP: 18.0,
    CONF_MAX_TEMP: 27.0,
}

# Seconds to wait after a user action, so that quick + and - presses are grouped.
REQUEST_DELAY: Final = 2
# Seconds between two commands to the same unit: an infrared frame can last 0.5 s.
COMMAND_SPACING: Final = 2
# Seconds between two attempts when a command is refused, and number of attempts.
RETRY_DELAY: Final = 5
MAX_ATTEMPTS: Final = 3
# Seconds the last room temperature stays usable once the sensor is unavailable.
SENSOR_LOST_AFTER: Final = 30 * 60
# Seconds without any report after which a sensor is considered frozen.
SENSOR_STALE_AFTER: Final = 2 * 60 * 60
