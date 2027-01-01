"""Shared fixtures: a fake air conditioner that records what it receives."""

from typing import Any
from unittest.mock import patch

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.clim_inverter.const import (
    CONF_CLIMATE,
    CONF_SENSOR,
    DEFAULT_OPTIONS,
    DOMAIN,
)

UNIT = "climate.unit"
SENSOR = "sensor.room"
THERMOSTAT = "climate.living_room"


class FakeUnit(ClimateEntity):
    """An air conditioner from some other brand."""

    _attr_should_poll = False
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1.0
    _attr_min_temp = 16
    _attr_max_temp = 30
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.SWING_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self) -> None:
        self.entity_id = UNIT
        self.calls: list[tuple[str, Any]] = []
        self.failures = 0
        self._attr_hvac_modes = [
            HVACMode.OFF,
            HVACMode.HEAT,
            HVACMode.COOL,
            HVACMode.DRY,
        ]
        self._attr_fan_modes = ["Auto", "Quiet", "Low", "Medium", "High"]
        self._attr_preset_modes = ["none", "eco", "boost"]
        self._attr_swing_modes = ["off", "vertical"]
        self._attr_hvac_mode = HVACMode.OFF
        self._attr_native_target_temperature = 24
        self._attr_fan_mode = "Auto"
        self._attr_preset_mode = "none"
        self._attr_swing_mode = "off"

    def _record(self, name: str, value: Any) -> None:
        if self.failures:
            self.failures -= 1
            raise HomeAssistantError("out of reach")
        self.calls.append((name, value))

    def take(self) -> list[tuple[str, Any]]:
        """Return the calls received since last time."""
        calls, self.calls = self.calls, []
        return calls

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        self._record("mode", hvac_mode.value)
        self._attr_hvac_mode = hvac_mode
        self.async_write_ha_state()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        self._record("temperature", kwargs["temperature"])
        self._attr_native_target_temperature = kwargs["temperature"]
        if mode := kwargs.get("hvac_mode"):
            self._attr_hvac_mode = HVACMode(mode)
        self.async_write_ha_state()

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        self._record("fan", fan_mode)
        self._attr_fan_mode = fan_mode
        self.async_write_ha_state()

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        self._record("preset", preset_mode)
        self._attr_preset_mode = preset_mode
        self.async_write_ha_state()

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        self._record("swing", swing_mode)
        self._attr_swing_mode = swing_mode
        self.async_write_ha_state()

    def remote(self, mode: HVACMode) -> None:
        """Act as the physical remote."""
        self._attr_hvac_mode = mode
        self.async_write_ha_state()


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations: None) -> None:
    """Load the integration in every test."""


@pytest.fixture(autouse=True)
def _no_wait():
    """Do not really wait between two commands."""
    with (
        patch("custom_components.clim_inverter.sender.COMMAND_SPACING", 0),
        patch("custom_components.clim_inverter.climate.RETRY_DELAY", 0),
    ):
        yield


@pytest.fixture
async def unit(hass: HomeAssistant) -> FakeUnit:
    """Add the fake air conditioner and a sensor."""
    assert await async_setup_component(hass, "climate", {})
    fake = FakeUnit()
    await hass.data["climate"].async_add_entities([fake])
    set_room(hass, 19.0)
    return fake


@pytest.fixture
def entry() -> MockConfigEntry:
    """Return the config entry of a room."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Living room",
        data={CONF_CLIMATE: UNIT, CONF_SENSOR: SENSOR},
        options=dict(DEFAULT_OPTIONS),
    )


def set_room(hass: HomeAssistant, value: float | str, unit: str = "°C") -> None:
    """Change the room temperature."""
    hass.states.async_set(
        SENSOR,
        str(value),
        {"unit_of_measurement": unit, "device_class": "temperature"},
    )
