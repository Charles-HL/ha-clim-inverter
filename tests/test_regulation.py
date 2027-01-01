"""Tests of the regulation, including closed-loop simulations of a room."""

import random

import pytest

from custom_components.clim_inverter.regulation import (
    Fan,
    Mode,
    Output,
    Preset,
    Regulator,
    Stage,
    Tuning,
)


def regulator(**tuning) -> Regulator:
    return Regulator(Tuning(**tuning))


@pytest.mark.parametrize(
    ("mode", "set_point", "room", "temperature", "fan", "preset"),
    [
        (Mode.HEAT, 21, 18, 25, Fan.MAX, Preset.NONE),
        (Mode.HEAT, 21, 18.8, 25, Fan.HIGH, Preset.NONE),
        (Mode.HEAT, 21, 19.8, 24, Fan.MEDIUM, Preset.NONE),
        (Mode.HEAT, 21, 21, 22, Fan.QUIET, Preset.ECO),
        (Mode.HEAT, 21, 22.5, 19, Fan.QUIET, Preset.ECO),
        (Mode.HEAT, 21, None, 21, Fan.AUTO, Preset.NONE),
        (Mode.COOL, 25, 27.5, 23, Fan.MAX, Preset.NONE),
        (Mode.COOL, 24, 22, 26, Fan.QUIET, Preset.ECO),
        (Mode.COOL, 18, 25, 16, Fan.MAX, Preset.NONE),
        (Mode.COOL, 20, 21.6, 18, Fan.HIGH, Preset.NONE),
        (Mode.COOL, 20, 21.2, 19, Fan.MEDIUM, Preset.NONE),
    ],
)
def test_output(mode, set_point, room, temperature, fan, preset):
    output = regulator().compute(0, mode, set_point, room)
    assert (output.temperature, output.fan, output.preset) == (temperature, fan, preset)


def test_boost_is_limited_and_used_once_per_request():
    room = regulator(boost=True)
    presets = [
        room.compute(now, Mode.HEAT, 22, 19).preset for now in (0, 1199, 1201, 9000)
    ]
    assert presets == [Preset.BOOST, Preset.BOOST, Preset.NONE, Preset.NONE]
    room.new_request()
    assert room.compute(9001, Mode.HEAT, 22, 19).preset is Preset.BOOST


def test_gentle_fan_waits_for_the_set_point():
    room = regulator(quiet=False, max_offset=5, initial_correction=2)
    rooms = (20.5, 21.4, 21.6, 21.8, 21.9, 21.7, 21.5, 21.7, 22)
    fans = [room.compute(i * 60, Mode.HEAT, 22, r).fan for i, r in enumerate(rooms)]
    assert fans == [Fan.HIGH] + [Fan.MEDIUM] * 3 + [Fan.GENTLE] * 2 + [
        Fan.MEDIUM
    ] * 2 + [Fan.GENTLE]


def test_gentle_fan_is_dropped_after_a_restart_below_the_set_point():
    room = regulator(quiet=False, max_offset=5, initial_correction=2)
    room.restore(
        {
            "corrections": {"heat": 3.0},
            "stage": "hold",
            "offset": 4,
            "eco": True,
            "fan_forced": False,
        }
    )
    output = room.compute(0, Mode.HEAT, 22, 21.2)
    assert (output.temperature, output.fan) == (26, Fan.MEDIUM)


@pytest.mark.parametrize("quiet", [True, False])
@pytest.mark.parametrize("mode", Mode)
def test_automatic_fan_is_only_a_fallback(mode, quiet):
    room = regulator(quiet=quiet)
    for step in range(200):
        measured = 15 + (step * 7 % 120) / 10
        assert room.compute(step * 60, mode, 21, measured).fan is not Fan.AUTO
    learned = dict(room.corrections)
    for step in range(200, 400):
        output = room.compute(step * 60, mode, 21, None)
        assert output == Output(temperature=21, fan=Fan.AUTO, preset=Preset.NONE)
    assert room.stage is Stage.FALLBACK
    assert room.corrections == learned
    assert room.compute(400 * 60, mode, 21, 21).fan is not Fan.AUTO


def test_strong_fan_can_be_disabled():
    assert regulator(strong_fan=False).compute(0, Mode.HEAT, 21, 16).fan is Fan.MEDIUM


def test_strong_fan_does_not_flap():
    room = regulator()
    rooms = (18.5, 18.6, 18.5, 18.7, 18.9, 18.7, 19.5, 19.6, 19.5, 19.9)
    fans = [room.compute(i * 60, Mode.HEAT, 21, r).fan for i, r in enumerate(rooms)]
    assert fans == [Fan.MAX] * 4 + [Fan.HIGH] * 5 + [Fan.MEDIUM]


def test_correction_is_bounded():
    room = regulator()
    for minute in range(5000):
        room.compute(minute * 60, Mode.HEAT, 21, 20.5)
    assert room.corrections["heat"] == 3


def test_noise_does_not_change_the_output():
    room = regulator()
    outputs = {
        room.compute(minute * 60, Mode.HEAT, 21, 21 + (0.1 if minute % 2 else -0.1))
        for minute in range(500)
    }
    assert len(outputs) == 1


def test_restore():
    room = regulator()
    room.compute(0, Mode.HEAT, 21, 19)
    copy = regulator()
    copy.restore(room.as_dict())
    assert copy.as_dict() == room.as_dict()
    assert copy.stage is Stage.CATCH_UP
    copy.restore({"corrections": {"heat": "bad"}})
    assert copy.as_dict() == room.as_dict()


# A simplified room: losses to the outside, and an inverter that follows the
# difference between the temperature it was asked for and the air it measures.
ROOMS = {
    "average": {"tau": 9, "power": 4.5, "bias": 1.5},
    "insulated": {"tau": 14, "power": 7, "bias": 2},
    "cold": {"tau": 6, "power": 3.5, "bias": 2.5},
}
PROFILES = {
    "living": (
        18.8,
        22,
        {"max_offset": 5, "initial_correction": 2, "quiet": False, "boost": True},
    ),
    "bedroom": (18.5, 21, {}),
}


def simulate(start, target, tuning, tau, power, bias, outside=7, hours=9):
    """Return the room temperature each minute and the number of commands."""
    noise = random.Random(1)  # noqa: S311
    room = regulator(**tuning)
    temperature, heat = start, 0.0
    history, sent, last, commands = [start] * 4, None, -1e9, 0
    for minute in range(hours * 60):
        measured = round(history[-4] + noise.gauss(0, 0.03), 1)
        wanted = room.compute(minute * 60, Mode.HEAT, target, measured)
        if wanted != sent and minute * 60 - last >= 420:
            sent, last, commands = wanted, minute * 60, commands + 1
        limit = power * (0.6 if sent.preset is Preset.ECO else 1)
        limit *= 0.75 if sent.fan in (Fan.QUIET, Fan.LOW, Fan.GENTLE) else 1
        limit *= 0.9 if sent.fan is Fan.MEDIUM else 1
        losses = (temperature - outside) / tau
        asked = (sent.temperature - temperature - bias) * power / 2 + losses / 2
        heat += (min(max(asked, 0), limit) - heat) * 0.15
        temperature += (heat - losses) / 60
        history.append(temperature)
    return history[4:], commands


@pytest.mark.parametrize("room", ROOMS)
@pytest.mark.parametrize("profile", PROFILES)
def test_simulated_room_settles(profile, room):
    start, target, tuning = PROFILES[profile]
    temperatures, commands = simulate(start, target, tuning, **ROOMS[room])
    settled = temperatures[240:]
    assert any(value >= target - 0.3 for value in temperatures[:180])
    assert sum(abs(value - target) for value in settled) / len(settled) <= 0.25
    assert max(settled) <= target + 0.5
    assert commands <= 20
