"""Config flow of the Clim Inverter integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN, SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_NAME, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er, selector
import probatio as vol

from .const import (
    CONF_BOOST,
    CONF_CLIMATE,
    CONF_INITIAL_CORRECTION,
    CONF_MAX_OFFSET,
    CONF_MAX_TEMP,
    CONF_MIN_INTERVAL,
    CONF_MIN_TEMP,
    CONF_QUIET,
    CONF_SENSOR,
    CONF_STRONG_FAN,
    CONF_SWING,
    DEFAULT_OPTIONS,
    DOMAIN,
    SWING_UNCHANGED,
)


def _number(low: float, high: float, step: float, unit: str) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=low,
            max=high,
            step=step,
            unit_of_measurement=unit,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


SOURCES = {
    vol.Required(CONF_CLIMATE): selector.EntitySelector(
        selector.EntitySelectorConfig(domain=CLIMATE_DOMAIN)
    ),
    vol.Required(CONF_SENSOR): selector.EntitySelector(
        selector.EntitySelectorConfig(
            domain=SENSOR_DOMAIN, device_class=SensorDeviceClass.TEMPERATURE
        )
    ),
}
USER_SCHEMA = vol.Schema({vol.Required(CONF_NAME): selector.TextSelector(), **SOURCES})
RECONFIGURE_SCHEMA = vol.Schema(SOURCES)

CELSIUS = UnitOfTemperature.CELSIUS
OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_QUIET): selector.BooleanSelector(),
        vol.Required(CONF_STRONG_FAN): selector.BooleanSelector(),
        vol.Required(CONF_BOOST): selector.BooleanSelector(),
        vol.Required(CONF_SWING): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[SWING_UNCHANGED, "on", "off"], translation_key=CONF_SWING
            )
        ),
        vol.Required(CONF_MAX_OFFSET): _number(1, 6, 0.5, CELSIUS),
        vol.Required(CONF_INITIAL_CORRECTION): _number(-2, 3, 0.5, CELSIUS),
        vol.Required(CONF_MIN_INTERVAL): _number(3, 60, 1, "min"),
        vol.Required(CONF_MIN_TEMP): _number(10, 30, 0.5, CELSIUS),
        vol.Required(CONF_MAX_TEMP): _number(10, 32, 0.5, CELSIUS),
    }
)


def _source_errors(hass: HomeAssistant, user_input: dict[str, Any]) -> dict[str, str]:
    """Refuse to drive one of our own thermostats."""
    entry = er.async_get(hass).async_get(user_input[CONF_CLIMATE])
    if entry is not None and entry.platform == DOMAIN:
        return {CONF_CLIMATE: "own_thermostat"}
    return {}


def _option_errors(user_input: dict[str, Any]) -> dict[str, str]:
    if user_input[CONF_MIN_TEMP] >= user_input[CONF_MAX_TEMP]:
        return {CONF_MAX_TEMP: "invalid_range"}
    return {}


class ClimInverterConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a room."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._source: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the air conditioner and the room sensor."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._async_abort_entries_match({CONF_CLIMATE: user_input[CONF_CLIMATE]})
            if not (errors := _source_errors(self.hass, user_input)):
                self._source = user_input
                return await self.async_step_tuning()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, user_input or {}
            ),
            errors=errors,
        )

    async def async_step_tuning(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how the room is regulated."""
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := _option_errors(user_input)):
            source = dict(self._source)
            return self.async_create_entry(
                title=source.pop(CONF_NAME), data=source, options=user_input
            )
        return self.async_show_form(
            step_id="tuning",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, user_input or DEFAULT_OPTIONS
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the air conditioner or the room sensor."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_CLIMATE] != entry.data[CONF_CLIMATE]:
                self._async_abort_entries_match(
                    {CONF_CLIMATE: user_input[CONF_CLIMATE]}
                )
            if not (errors := _source_errors(self.hass, user_input)):
                return self.async_update_reload_and_abort(entry, data=user_input)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                RECONFIGURE_SCHEMA, user_input or entry.data
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ClimInverterOptionsFlow:
        """Return the options flow."""
        return ClimInverterOptionsFlow()


class ClimInverterOptionsFlow(OptionsFlowWithReload):
    """Change how a room is regulated."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the regulation settings."""
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := _option_errors(user_input)):
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA,
                user_input or {**DEFAULT_OPTIONS, **self.config_entry.options},
            ),
            errors=errors,
        )
