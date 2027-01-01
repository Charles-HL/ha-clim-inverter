"""Translate the wanted settings for a unit and send them."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import logging
from typing import Any

from homeassistant.components.climate import (
    ATTR_FAN_MODE,
    ATTR_FAN_MODES,
    ATTR_HVAC_MODE,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    ATTR_PRESET_MODE,
    ATTR_PRESET_MODES,
    ATTR_SWING_MODE,
    ATTR_SWING_MODES,
    ATTR_TARGET_TEMP_STEP,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_SET_SWING_MODE,
    SERVICE_SET_TEMPERATURE,
    HVACMode,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import COMMAND_SPACING, SWING_UNCHANGED
from .regulation import Fan, Output, clamp

_LOGGER = logging.getLogger(__name__)

DAIKIN_INFRARED = "daikin_infrared"

# Setpoint ranges of Daikin remotes. The entity only shows the range of its current
# mode, which is the wrong one when the mode is about to change.
DAIKIN_RANGES = {HVACMode.HEAT: (10.0, 30.0), HVACMode.COOL: (18.0, 32.0)}

# Names used by integrations for each intent, best match first.
FAN_NAMES: dict[Fan, tuple[str, ...]] = {
    Fan.AUTO: ("auto", "medium", "mid", "3"),
    Fan.QUIET: ("silence", "silent", "quiet", "sleep", "night", "1", "low", "min"),
    Fan.LOW: ("1", "low", "min", "level_1", "quiet", "silence"),
    Fan.GENTLE: ("2", "medium_low", "mediumlow", "level_2", "low", "1"),
    Fan.MEDIUM: ("3", "medium", "mid", "middle", "level_3", "auto"),
    Fan.HIGH: ("4", "medium_high", "mediumhigh", "level_4", "high"),
    Fan.MAX: ("5", "max", "level_5", "high", "4"),
}
SWING_NAMES: dict[str, tuple[str, ...]] = {
    "on": ("on", "vertical", "both", "swing"),
    "off": ("off", "stop", "fixed"),
}


def _match(names: tuple[str, ...], supported: list[str] | None) -> str | None:
    """Return the first supported value that has one of the names."""
    by_name = {
        str(value).lower().replace(" ", "_").replace("-", "_"): value
        for value in supported or []
    }
    return next((by_name[name] for name in names if name in by_name), None)


class Sender:
    """Send settings to a climate entity, in as few commands as possible."""

    def __init__(self, hass: HomeAssistant, entity_id: str, swing: str) -> None:
        """Initialize the sender."""
        self._hass = hass
        self._entity_id = entity_id
        self._swing = swing
        self._last_command: float | None = None

    @property
    def _is_daikin_infrared(self) -> bool:
        entry = er.async_get(self._hass).async_get(self._entity_id)
        return entry is not None and entry.platform == DAIKIN_INFRARED

    def settings(self, state: State, mode: HVACMode, output: Output) -> dict[str, Any]:
        """Return the service values for an output, limited to what the unit supports."""
        attributes = state.attributes
        unit = self._hass.config.units.temperature_unit
        if self._is_daikin_infrared:
            low, high = (
                TemperatureConverter.convert(value, UnitOfTemperature.CELSIUS, unit)
                for value in DAIKIN_RANGES[mode]
            )
        else:
            low = attributes.get(ATTR_MIN_TEMP, float("-inf"))
            high = attributes.get(ATTR_MAX_TEMP, float("inf"))
        step = attributes.get(ATTR_TARGET_TEMP_STEP) or 1.0
        temperature = TemperatureConverter.convert(
            output.temperature, UnitOfTemperature.CELSIUS, unit
        )
        settings: dict[str, Any] = {
            ATTR_HVAC_MODE: mode.value,
            ATTR_TEMPERATURE: clamp(
                round(round(temperature / step) * step, 2), low, high
            ),
        }
        if fan := _match(FAN_NAMES[output.fan], attributes.get(ATTR_FAN_MODES)):
            settings[ATTR_FAN_MODE] = fan
        presets = attributes.get(ATTR_PRESET_MODES)
        if preset := _match((output.preset.value, "none"), presets):
            settings[ATTR_PRESET_MODE] = preset
        if self._swing != SWING_UNCHANGED and (
            swing := _match(SWING_NAMES[self._swing], attributes.get(ATTR_SWING_MODES))
        ):
            settings[ATTR_SWING_MODE] = swing
        return settings

    async def async_send(self, settings: dict[str, Any]) -> None:
        """Send the settings. Raise HomeAssistantError if the unit refuses them."""
        if self._is_daikin_infrared and await self._async_send_daikin(settings):
            return
        await self._async_send_services(settings)

    async def _async_wait(self) -> None:
        """Leave time for the previous command to end."""
        now = self._hass.loop.time()
        if self._last_command is not None:
            await asyncio.sleep(max(0, self._last_command + COMMAND_SPACING - now))

    async def _async_send_daikin(self, settings: dict[str, Any]) -> bool:
        """Send everything in a single infrared frame.

        The core integration sends a whole frame, and the unit beeps, for each service
        call. This uses its internals to change everything at once. Return False if
        they have changed, so that the standard services are used instead.
        """
        try:
            entity = self._hass.data[CLIMATE_DOMAIN].get_entity(self._entity_id)
            ac_state = build_daikin_state(entity, settings)
            send = entity._async_send  # noqa: SLF001
        except (ImportError, AttributeError, KeyError, TypeError) as err:
            _LOGGER.warning(
                "Single-frame sending is not available for %s (%r), "
                "using one command per setting",
                self._entity_id,
                err,
            )
            return False
        await self._async_wait()
        try:
            await send(ac_state)
        finally:
            self._last_command = self._hass.loop.time()
        return True

    async def _async_send_services(self, settings: dict[str, Any]) -> None:
        """Send the settings with the standard services, skipping those in place."""
        if ATTR_TEMPERATURE in settings:
            await self._async_call(
                SERVICE_SET_TEMPERATURE,
                {key: settings[key] for key in (ATTR_HVAC_MODE, ATTR_TEMPERATURE)},
            )
            # Many integrations ignore the mode given with the temperature.
            state = self._hass.states.get(self._entity_id)
            if state is not None and state.state != settings[ATTR_HVAC_MODE]:
                await self._async_call(
                    SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: settings[ATTR_HVAC_MODE]}
                )
        else:
            await self._async_call(
                SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: settings[ATTR_HVAC_MODE]}
            )
        for attribute, service in (
            (ATTR_FAN_MODE, SERVICE_SET_FAN_MODE),
            (ATTR_PRESET_MODE, SERVICE_SET_PRESET_MODE),
            (ATTR_SWING_MODE, SERVICE_SET_SWING_MODE),
        ):
            state = self._hass.states.get(self._entity_id)
            if attribute in settings and (
                state is None or state.attributes.get(attribute) != settings[attribute]
            ):
                await self._async_call(service, {attribute: settings[attribute]})

    async def _async_call(self, service: str, data: dict[str, Any]) -> None:
        await self._async_wait()
        try:
            await self._hass.services.async_call(
                CLIMATE_DOMAIN,
                service,
                {ATTR_ENTITY_ID: self._entity_id, **data},
                blocking=True,
            )
        except (HomeAssistantError, TimeoutError) as err:
            raise HomeAssistantError(f"{service} failed: {err}") from err
        finally:
            self._last_command = self._hass.loop.time()


def build_daikin_state(entity: Any, settings: dict[str, Any]) -> Any:
    """Return the full state of a daikin_infrared entity with the settings applied."""
    from homeassistant.components.daikin_infrared import (  # noqa: PLC0415
        climate as daikin,
    )

    mode = HVACMode(settings[ATTR_HVAC_MODE])
    state = entity._ac_state  # noqa: SLF001
    if mode is HVACMode.OFF:
        return replace(state, power=False)
    state = replace(
        entity._in_mode(state, daikin._HA_MODE_TO_LIB[mode]),  # noqa: SLF001
        power=True,
    )
    temperature = TemperatureConverter.convert(
        settings[ATTR_TEMPERATURE],
        entity.hass.config.units.temperature_unit,
        UnitOfTemperature.CELSIUS,
    )
    low, high = daikin.TEMPERATURE_RANGES[state.mode]
    state = replace(state, temperature=clamp(round(temperature * 2) / 2, low, high))
    if fan := settings.get(ATTR_FAN_MODE):
        state = replace(state, fan=daikin._HA_FAN_TO_LIB[fan])  # noqa: SLF001
    if preset := settings.get(ATTR_PRESET_MODE):
        boost = preset == "boost"
        state = replace(
            state,
            powerful=boost,
            econo=preset == "eco",
            quiet=state.quiet and not boost,
        )
    if swing := settings.get(ATTR_SWING_MODE):
        state = replace(state, swing_v=swing == "on")
    return state
