"""Tests against the core daikin_infrared integration, without a real emitter."""

from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.components.climate import HVACMode
from homeassistant.components.daikin_infrared import climate as daikin
from homeassistant.exceptions import HomeAssistantError
import pytest

from custom_components.clim_inverter.regulation import Fan, Mode, Output, Preset
from custom_components.clim_inverter.sender import Sender


class FakeDaikin(daikin.DaikinAcClimate):
    """A Daikin entity that records its frames."""

    def __init__(self, hass) -> None:
        super().__init__(SimpleNamespace(entry_id="unit"), "infrared.emitter")
        self.hass = hass
        self.entity_id = "climate.daikin"
        self.frames = []
        self.broken = False

    async def _send_command(self, command) -> None:
        if self.broken:
            raise HomeAssistantError("no emitter")
        self.frames.append(command.state)

    def async_write_ha_state(self) -> None:
        pass


@pytest.fixture
def make_unit(hass):
    """Create Daikin units and cancel their timers at the end."""
    units = []

    def make():
        units.append(FakeDaikin(hass))
        return units[-1]

    with patch.object(Sender, "_is_daikin_infrared", True):
        yield make
    for unit in units:
        unit._async_cancel_boost()


def prepare(hass, unit, swing="on") -> Sender:
    hass.data["climate"] = SimpleNamespace(get_entity=lambda _entity_id: unit)
    hass.states.async_set(
        unit.entity_id,
        "off",
        {
            "fan_modes": unit.fan_modes,
            "preset_modes": unit.preset_modes,
            "swing_modes": unit.swing_modes,
            "target_temp_step": 1.0,
        },
    )
    return Sender(hass, unit.entity_id, swing)


@pytest.mark.parametrize("preset", Preset)
@pytest.mark.parametrize("fan", Fan)
@pytest.mark.parametrize("target", [16, 18, 20.5, 24, 31])
@pytest.mark.parametrize("mode", Mode)
async def test_single_frame_matches_core(hass, make_unit, mode, target, fan, preset):
    """One frame gives the same result as the four calls of the core services."""
    unit, reference = make_unit(), make_unit()
    sender = prepare(hass, unit)
    hvac_mode = HVACMode(mode.value)
    settings = sender.settings(
        hass.states.get(unit.entity_id),
        hvac_mode,
        Output(temperature=target, fan=fan, preset=preset),
    )
    await sender.async_send(settings)
    await reference.async_set_temperature(
        temperature=settings["temperature"], hvac_mode=hvac_mode
    )
    await reference.async_set_fan_mode(settings["fan_mode"])
    await reference.async_set_preset_mode(settings["preset_mode"])
    await reference.async_set_swing_mode("on")
    assert unit.frames == [reference.frames[-1]]

    await sender.async_send({"hvac_mode": "off"})
    await reference.async_turn_off()
    assert unit.frames[1:] == [reference.frames[-1]]


async def test_emitter_failure_is_raised(hass, make_unit):
    unit = make_unit()
    unit.broken = True
    with pytest.raises(HomeAssistantError):
        await prepare(hass, unit).async_send({"hvac_mode": "off"})


async def test_falls_back_to_services(hass, make_unit):
    """If the internals of the core integration change, services are used."""
    sender = prepare(hass, make_unit())
    with (
        patch(
            "custom_components.clim_inverter.sender.build_daikin_state",
            side_effect=AttributeError("renamed"),
        ),
        patch.object(sender, "_async_send_services") as services,
    ):
        await sender.async_send({"hvac_mode": "off"})
    services.assert_awaited_once_with({"hvac_mode": "off"})
