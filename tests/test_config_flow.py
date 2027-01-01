"""Tests of the config, reconfigure and options flows, and of the diagnostics."""

from homeassistant.data_entry_flow import FlowResultType

from custom_components.clim_inverter.const import (
    CONF_CLIMATE,
    CONF_MAX_TEMP,
    CONF_MIN_TEMP,
    CONF_QUIET,
    CONF_SENSOR,
    DEFAULT_OPTIONS,
    DOMAIN,
)
from custom_components.clim_inverter.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import SENSOR, THERMOSTAT, UNIT

SOURCE = {"name": "Living room", CONF_CLIMATE: UNIT, CONF_SENSOR: SENSOR}


async def start(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})


async def test_add_a_room(hass, unit):
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    flow = hass.config_entries.flow
    result = await flow.async_configure(result["flow_id"], SOURCE)
    assert result["step_id"] == "tuning"
    result = await flow.async_configure(
        result["flow_id"], {**DEFAULT_OPTIONS, CONF_MIN_TEMP: 27, CONF_MAX_TEMP: 18}
    )
    assert result["errors"] == {CONF_MAX_TEMP: "invalid_range"}
    result = await flow.async_configure(result["flow_id"], DEFAULT_OPTIONS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Living room"
    assert result["data"] == {CONF_CLIMATE: UNIT, CONF_SENSOR: SENSOR}
    await hass.async_block_till_done()
    assert hass.states.get(THERMOSTAT).state == "off"
    assert unit.take() == []


async def test_refuses_duplicates_and_itself(hass, unit, entry):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flow = hass.config_entries.flow
    result = await flow.async_configure((await start(hass))["flow_id"], SOURCE)
    assert result["reason"] == "already_configured"
    result = await flow.async_configure(
        (await start(hass))["flow_id"], {**SOURCE, CONF_CLIMATE: THERMOSTAT}
    )
    assert result["errors"] == {CONF_CLIMATE: "own_thermostat"}


async def test_reconfigure(hass, unit, entry):
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CLIMATE: UNIT, CONF_SENSOR: "sensor.other"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_SENSOR] == "sensor.other"
    await hass.async_block_till_done()


async def test_options_and_diagnostics(hass, unit, entry):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(
        result["flow_id"], {**DEFAULT_OPTIONS, CONF_QUIET: False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_QUIET] is False
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert set(diagnostics["states"]) == {THERMOSTAT, UNIT, SENSOR}
