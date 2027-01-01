"""Tests of the thermostat with a fake air conditioner."""

from datetime import timedelta
from unittest.mock import patch

from homeassistant.components.climate import ClimateEntityFeature, HVACMode
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import issue_registry as ir
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
import pytest
from pytest_homeassistant.common import (
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.clim_inverter.const import (
    CONF_MAX_OFFSET,
    CONF_QUIET,
    CONF_SWING,
    DOMAIN,
)

from .conftest import SENSOR, THERMOSTAT, UNIT, set_room


async def setup(hass, entry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def advance(hass, freezer, seconds: float) -> None:
    """Advance the time, minute by minute so that every tick runs."""
    while seconds > 0:
        step = min(60, seconds)
        freezer.tick(timedelta(seconds=step))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        seconds -= step


async def call(hass, service: str, **data) -> None:
    await hass.services.async_call(
        "climate", service, {"entity_id": THERMOSTAT, **data}, blocking=True
    )


async def heat(hass, freezer, temperature: float = 21) -> None:
    await call(hass, "set_temperature", temperature=temperature, hvac_mode="heat")
    await advance(hass, freezer, 3)


async def test_never_turns_on_by_itself(hass: HomeAssistant, unit, entry, freezer):
    await setup(hass, entry)
    assert hass.states.get(THERMOSTAT).state == "off"
    for room in (19, 5, 35, "unavailable", 15):
        set_room(hass, room)
        await advance(hass, freezer, 1800)
    await call(hass, "set_temperature", temperature=25)
    await advance(hass, freezer, 1800)
    assert unit.take() == []
    assert hass.states.get(THERMOSTAT).state == "off"


async def test_heating_request(hass, unit, entry, freezer):
    await setup(hass, entry)
    await heat(hass, freezer)
    assert unit.take() == [("temperature", 25), ("fan", "High")]
    state = hass.states.get(THERMOSTAT)
    assert state.state == "heat"
    assert state.attributes["hvac_action"] == "heating"
    assert state.attributes["current_temperature"] == 19
    assert state.attributes["stage"] == "catch_up"
    assert state.attributes["hvac_modes"] == ["off", "heat", "cool"]


async def test_quick_presses_are_grouped(hass, unit, entry, freezer):
    await setup(hass, entry)
    for temperature in (20, 20.5, 21, 21.5, 22):
        await call(hass, "set_temperature", temperature=temperature, hvac_mode="heat")
        await advance(hass, freezer, 0.5)
    await advance(hass, freezer, 3)
    assert unit.take() == [("temperature", 26), ("fan", "High")]


async def test_adjustments_are_spaced_and_stable(hass, unit, entry, freezer):
    await setup(hass, entry)
    await heat(hass, freezer)
    unit.take()
    set_room(hass, 21.0)
    await advance(hass, freezer, 300)
    assert unit.take() == []
    await advance(hass, freezer, 180)
    assert unit.take() == [("temperature", 22), ("fan", "Quiet"), ("preset", "eco")]
    await advance(hass, freezer, 1800)
    assert unit.take() == []


async def test_room_past_the_set_point(hass, unit, entry, freezer):
    await setup(hass, entry)
    await heat(hass, freezer)
    set_room(hass, 22.2)
    await advance(hass, freezer, 480)
    state = hass.states.get(THERMOSTAT)
    assert state.attributes["hvac_action"] == "idle"
    assert state.state == "heat"
    assert unit.state == "heat"
    assert unit.native_target_temperature < 21


async def test_turn_off(hass, unit, entry, freezer):
    await setup(hass, entry)
    await heat(hass, freezer)
    unit.take()
    await call(hass, "turn_off")
    await advance(hass, freezer, 3)
    assert unit.take() == [("mode", "off")]
    await advance(hass, freezer, 3600)
    assert unit.take() == []
    # Asking again sends it again, as an infrared command can be missed.
    await call(hass, "turn_off")
    await advance(hass, freezer, 3)
    assert unit.take() == [("mode", "off")]


async def test_turn_on_uses_last_mode(hass, unit, entry, freezer):
    await setup(hass, entry)
    await call(hass, "set_hvac_mode", hvac_mode="cool")
    await call(hass, "turn_off")
    await call(hass, "turn_on")
    await advance(hass, freezer, 3)
    assert hass.states.get(THERMOSTAT).state == "cool"
    assert unit.state == "cool"


async def test_turn_off_during_a_command(hass, unit, entry, freezer):
    """A request made while a command is being sent is not lost."""
    await setup(hass, entry)
    original = unit.async_set_temperature

    async def slow(**kwargs):
        await original(**kwargs)
        await call(hass, "turn_off")

    with patch.object(unit, "async_set_temperature", slow):
        await heat(hass, freezer)
    await advance(hass, freezer, 3)
    assert unit.state == "off"


@pytest.mark.parametrize(
    ("mode", "expected"),
    [(HVACMode.OFF, "off"), (HVACMode.DRY, "off"), (HVACMode.COOL, "cool")],
)
async def test_follows_the_remote(hass, unit, entry, freezer, mode, expected):
    await setup(hass, entry)
    await heat(hass, freezer)
    await advance(hass, freezer, 60)
    unit.take()
    unit.remote(mode)
    await hass.async_block_till_done()
    assert hass.states.get(THERMOSTAT).state == expected
    await advance(hass, freezer, 3600)
    assert unit.state == mode


async def test_unit_turned_on_elsewhere_is_left_alone(hass, unit, entry, freezer):
    await setup(hass, entry)
    unit.remote(HVACMode.HEAT)
    await advance(hass, freezer, 3600)
    assert unit.take() == []
    assert unit.state == "heat"


async def test_failure_is_retried_then_reported(hass, unit, entry, freezer):
    await setup(hass, entry)
    unit.failures = 2
    await heat(hass, freezer)
    assert unit.state == "heat"
    assert not ir.async_get(hass).issues

    unit.failures = 3
    await call(hass, "turn_off")
    await advance(hass, freezer, 3)
    assert unit.state == "heat"
    assert ir.async_get(hass).async_get_issue(
        DOMAIN, f"command_failed_{entry.entry_id}"
    )
    # The unit must still be turned off as soon as it can be reached.
    await advance(hass, freezer, 480)
    assert unit.state == "off"
    assert not ir.async_get(hass).issues


async def test_lost_sensor(hass, unit, entry, freezer):
    await setup(hass, entry)
    await heat(hass, freezer)
    set_room(hass, "unavailable")
    await advance(hass, freezer, 1200)
    assert unit.native_target_temperature == 25
    await advance(hass, freezer, 1200)
    assert unit.native_target_temperature == 21
    assert unit.fan_mode.lower() == "auto"
    thermostat = hass.states.get(THERMOSTAT)
    assert thermostat.attributes["stage"] == "fallback"
    assert thermostat.attributes["current_temperature"] is None
    set_room(hass, 19)
    await advance(hass, freezer, 600)
    assert unit.native_target_temperature == 25
    assert unit.fan_mode.lower() != "auto"


async def test_sensor_late_after_a_restart(hass, unit, entry, freezer):
    await setup(hass, entry)
    await heat(hass, freezer)
    unit.take()
    set_room(hass, "unavailable")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await advance(hass, freezer, 1200)
    assert unit.take() == []
    await advance(hass, freezer, 1200)
    assert unit.native_target_temperature == 21


async def test_frozen_sensor(hass, unit, entry, freezer):
    await setup(hass, entry)
    await heat(hass, freezer)
    await advance(hass, freezer, 7000)
    assert unit.native_target_temperature == 25
    await advance(hass, freezer, 900)
    assert unit.native_target_temperature == 21


async def test_no_sensor_at_all(hass, unit, entry, freezer):
    hass.states.async_remove(SENSOR)
    await setup(hass, entry)
    await advance(hass, freezer, 1900)
    await heat(hass, freezer)
    assert unit.native_target_temperature == 21


async def test_reload_keeps_everything_and_sends_nothing(hass, unit, entry, freezer):
    await setup(hass, entry)
    await heat(hass, freezer, 22.5)
    await advance(hass, freezer, 600)
    unit.take()
    before = hass.states.get(THERMOSTAT)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await advance(hass, freezer, 120)
    after = hass.states.get(THERMOSTAT)
    assert after.state == before.state == "heat"
    assert after.attributes == before.attributes
    assert unit.take() == []


@pytest.mark.parametrize("unit_mode", [HVACMode.HEAT, HVACMode.OFF])
async def test_restart(hass, unit, entry, freezer, unit_mode):
    """After a restart, a unit found off is not turned on again."""
    unit.remote(unit_mode)
    mock_restore_cache_with_extra_data(
        hass,
        [(State(THERMOSTAT, "heat"), {"target_temperature": 22, "last_mode": "heat"})],
    )
    await setup(hass, entry)
    await advance(hass, freezer, 120)
    assert hass.states.get(THERMOSTAT).state == unit_mode
    assert unit.state == unit_mode
    assert hass.states.get(THERMOSTAT).attributes["temperature"] == 22


async def test_restore_ignores_invalid_data(hass, unit, entry):
    mock_restore_cache_with_extra_data(
        hass,
        [(State(THERMOSTAT, "nonsense"), {"regulator": {"corrections": 3}})],
    )
    await setup(hass, entry)
    assert hass.states.get(THERMOSTAT).state == "off"


async def test_unit_unavailable(hass, unit, entry, freezer):
    """A request waits for the unit, which then receives it."""
    await setup(hass, entry)
    unit._attr_available = False
    unit.async_write_ha_state()
    await heat(hass, freezer)
    assert unit.take() == []
    unit._attr_available = True
    unit.async_write_ha_state()
    await advance(hass, freezer, 60)
    assert unit.state == "heat"


async def test_cooling_only_unit(hass, unit, entry, freezer):
    unit._attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL]
    unit._attr_fan_modes = None
    unit._attr_preset_modes = None
    unit._attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE
    unit.async_write_ha_state()
    set_room(hass, 28)
    await setup(hass, entry)
    assert hass.states.get(THERMOSTAT).attributes["hvac_modes"] == ["off", "cool"]
    await call(hass, "turn_on")
    await advance(hass, freezer, 3)
    assert unit.take() == [("temperature", 19)]


async def test_options_are_used(hass, unit, entry, freezer):
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_MAX_OFFSET: 2,
            CONF_QUIET: False,
            CONF_SWING: "on",
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await heat(hass, freezer)
    assert unit.take() == [
        ("temperature", 23),
        ("fan", "High"),
        ("swing", "vertical"),
    ]
    set_room(hass, 21)
    await advance(hass, freezer, 480)
    assert unit.fan_mode == "Low"
    assert unit.preset_mode == "none"


async def test_fahrenheit(hass, unit, entry, freezer):
    hass.config.units = US_CUSTOMARY_SYSTEM
    unit.async_write_ha_state()
    set_room(hass, 66.2, "°F")
    await setup(hass, entry)
    await call(hass, "set_temperature", temperature=70, hvac_mode="heat")
    await advance(hass, freezer, 3)
    state = hass.states.get(THERMOSTAT)
    assert state.attributes["current_temperature"] == 66
    assert unit.state == "heat"
    assert 24 <= unit.native_target_temperature <= 25.5


async def test_unload_leaves_the_unit_alone(hass, unit, entry, freezer):
    await setup(hass, entry)
    await heat(hass, freezer)
    unit.take()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await advance(hass, freezer, 600)
    assert unit.take() == []
    assert hass.states.get(UNIT).state == "heat"
