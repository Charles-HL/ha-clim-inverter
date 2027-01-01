"""Diagnostics of the Clim Inverter integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONF_CLIMATE, CONF_SENSOR


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return the settings of a room and the states it depends on."""
    own = [
        item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    ]
    sources = [entry.data[CONF_CLIMATE], entry.data[CONF_SENSOR]]
    return {
        "data": dict(entry.data),
        "options": dict(entry.options),
        "states": {
            entity_id: state.as_dict()
            if (state := hass.states.get(entity_id))
            else None
            for entity_id in own + sources
        },
    }
