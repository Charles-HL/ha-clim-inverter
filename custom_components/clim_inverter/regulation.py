"""Compute what to ask an inverter air conditioner from the room temperature.

This module has no Home Assistant dependency. It never decides to turn a unit on:
it is only called while the thermostat is heating or cooling. All temperatures are
in degrees Celsius.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

# Degrees added to the setpoint for each degree of error.
HEAT_GAIN = 2.0
COOL_GAIN = 1.0
# How fast the correction is learned, in degrees per hour and per degree of error.
LEARNING_RATE = 1.5
# Cooling is pushed less than heating: a large offset quickly feels cold.
MAX_COOL_OFFSET = 2.0
# Lowest offset, which makes the unit idle when the room is past the set point.
MIN_OFFSET = -2.0
# Change needed before the requested temperature moves, to avoid useless commands.
OFFSET_HYSTERESIS = 0.7
# Error from which boost mode is used, and how long units keep it.
BOOST_ERROR = 2.5
BOOST_DURATION = 20 * 60
# Errors from which the two highest fan speeds are used, and how far the
# error must drop below them before the speed is lowered.
MAX_FAN_ERROR = 2.5
HIGH_FAN_ERROR = 1.5
FAN_HYSTERESIS = 0.3
# Without quiet, the gentle fan is used once the error is this small, and dropped
# again when the room drifts this far: a slow fan caps what the unit can deliver.
GENTLE_FAN_ERROR = 0.15
GENTLE_FAN_LOST_ERROR = 0.4
# At or below this set point, cooling always uses strong fan speeds to catch up.
STRONG_COOLING_SET_POINT = 20.0


class Mode(StrEnum):
    """Regulated modes."""

    HEAT = "heat"
    COOL = "cool"


class Stage(StrEnum):
    """Where the room stands compared with the set point."""

    CATCH_UP = "catch_up"
    HOLD = "hold"
    IDLE = "idle"
    FALLBACK = "fallback"


class Fan(StrEnum):
    """Fan intents, translated later to what the unit supports."""

    AUTO = "auto"
    QUIET = "quiet"
    LOW = "low"
    GENTLE = "gentle"
    MEDIUM = "medium"
    HIGH = "high"
    MAX = "max"


class Preset(StrEnum):
    """Power presets."""

    NONE = "none"
    ECO = "eco"
    BOOST = "boost"


@dataclass(frozen=True, kw_only=True)
class Tuning:
    """User settings of a room."""

    max_offset: float = 4.0
    initial_correction: float = 1.0
    quiet: bool = True
    boost: bool = False
    strong_fan: bool = True


@dataclass(frozen=True, kw_only=True)
class Output:
    """Settings wanted for the unit."""

    temperature: float
    fan: Fan
    preset: Preset


def clamp(value: float, low: float, high: float) -> float:
    """Return the value limited to a range."""
    return max(low, min(high, value))


@dataclass
class Regulator:
    """Regulation of one room, with what it remembers between two computations."""

    tuning: Tuning
    corrections: dict[str, float] = field(default_factory=dict)
    stage: Stage = Stage.HOLD
    offset: int | None = None
    eco: bool = True
    fan_forced: bool = False
    _catch_up_fan: Fan = Fan.AUTO
    _boost_started: float | None = None
    _last_run: float | None = None

    def new_request(self) -> None:
        """Forget what depended on the previous mode or set point."""
        self.offset = None
        self._catch_up_fan = Fan.AUTO
        self._boost_started = None
        self._last_run = None

    def as_dict(self) -> dict[str, Any]:
        """Return what must survive a restart."""
        return {
            "corrections": dict(self.corrections),
            "stage": self.stage.value,
            "offset": self.offset,
            "eco": self.eco,
            "fan_forced": self.fan_forced,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Restore the output of as_dict, ignoring anything invalid."""
        try:
            corrections = {
                Mode(mode).value: clamp(float(value), *self._correction_range(mode))
                for mode, value in data["corrections"].items()
            }
            stage = Stage(data["stage"])
            offset = None if data["offset"] is None else int(data["offset"])
            eco, fan_forced = bool(data["eco"]), bool(data["fan_forced"])
        except AttributeError, KeyError, TypeError, ValueError:
            return
        self.corrections = corrections
        self.stage = stage
        self.offset = offset
        self.eco = eco
        self.fan_forced = fan_forced

    def compute(
        self, now: float, mode: Mode, set_point: float, room: float | None
    ) -> Output:
        """Return the settings wanted now.

        `now` is a time in seconds. `room` is None when the sensor cannot be
        trusted: the unit then gets the plain set point and an automatic fan, and
        regulates with its own sensor.
        """
        if room is None:
            self.new_request()
            self.stage = Stage.FALLBACK
            return Output(temperature=set_point, fan=Fan.AUTO, preset=Preset.NONE)
        heating = mode is Mode.HEAT
        sign = 1 if heating else -1
        # Positive when the room still has to be heated or cooled.
        error = (set_point - room) * sign

        self._update_stage(error)
        correction = self._learn(now, mode, error)

        max_offset = self.tuning.max_offset
        if not heating:
            max_offset = min(MAX_COOL_OFFSET, max_offset)
        gain = HEAT_GAIN if heating else COOL_GAIN
        wanted = clamp(gain * error + correction, MIN_OFFSET, max_offset)
        if self.offset is None or abs(wanted - self.offset) > OFFSET_HYSTERESIS:
            self.offset = round(wanted)

        fan, eco = self._fan_and_eco(mode, set_point, error, correction)
        preset = Preset.ECO if eco else Preset.NONE
        if self._boosting(now, error):
            preset = Preset.BOOST
        return Output(
            temperature=set_point + sign * self.offset, fan=fan, preset=preset
        )

    def _update_stage(self, error: float) -> None:
        """Update the stage, with different thresholds to enter and to leave it."""
        if error >= 1.0 or (self.stage is Stage.CATCH_UP and error > 0.6):
            self.stage = Stage.CATCH_UP
        elif error <= -0.6 or (self.stage is Stage.IDLE and error < -0.2):
            self.stage = Stage.IDLE
        else:
            self.stage = Stage.HOLD

    @staticmethod
    def _correction_range(mode: str) -> tuple[float, float]:
        return (-2.0, 3.0) if mode == Mode.HEAT else (-1.0, 2.0)

    def _learn(self, now: float, mode: Mode, error: float) -> float:
        """Slowly learn the offset this room needs to settle on its set point."""
        default = self.tuning.initial_correction if mode is Mode.HEAT else 0.0
        correction = self.corrections.get(mode.value, default)
        if self._last_run is not None and 0.15 <= abs(error) < 1.0:
            hours = clamp(now - self._last_run, 0, 300) / 3600
            correction += LEARNING_RATE * error * hours
        correction = clamp(correction, *self._correction_range(mode))
        self._last_run = now
        self.corrections[mode.value] = correction
        return correction

    def _boosting(self, now: float, error: float) -> bool:
        """Return whether boost is wanted: once per request, for a limited time."""
        if not self.tuning.boost:
            return False
        if self._boost_started is None and error >= BOOST_ERROR:
            self._boost_started = now
        return (
            self._boost_started is not None
            and now - self._boost_started < BOOST_DURATION
            and self.stage is Stage.CATCH_UP
        )

    def _select_catch_up_fan(self, mode: Mode, set_point: float, error: float) -> Fan:
        """Return the fan intent while the room is far from the set point.

        The automatic speed is never used here: units pick it from the air they
        measure themselves, often warmer than the room, and can slow down too early.
        """
        cold_target = mode is Mode.COOL and set_point <= STRONG_COOLING_SET_POINT
        if not self.tuning.strong_fan and not cold_target:
            return Fan.MEDIUM
        previous = self._catch_up_fan
        if error >= MAX_FAN_ERROR - (FAN_HYSTERESIS if previous is Fan.MAX else 0):
            return Fan.MAX
        was_strong = previous in (Fan.MAX, Fan.HIGH)
        if error >= HIGH_FAN_ERROR - (FAN_HYSTERESIS if was_strong else 0):
            return Fan.HIGH
        return Fan.MEDIUM

    def _fan_and_eco(
        self, mode: Mode, set_point: float, error: float, correction: float
    ) -> tuple[Fan, bool]:
        """Return the fan intent and whether eco is wanted."""
        if self.stage is Stage.CATCH_UP:
            self._catch_up_fan = self._select_catch_up_fan(mode, set_point, error)
            if not self.tuning.quiet:
                self.fan_forced = True
            return self._catch_up_fan, False
        self._catch_up_fan = Fan.AUTO

        if not self.tuning.quiet:
            struggling = correction >= 2.7 and error > 0.3
            if error > GENTLE_FAN_LOST_ERROR or struggling:
                self.fan_forced = True
            elif error <= GENTLE_FAN_ERROR:
                self.fan_forced = False
            if self.fan_forced:
                return Fan.MEDIUM, False
            return (Fan.GENTLE if self.stage is Stage.HOLD else Fan.LOW), False

        # Eco limits the power of the unit: lift it when the room struggles to hold
        # its set point, then give up on silence as a last resort.
        if error > 0.5 or correction > 2:
            self.eco = False
        elif error < 0.2 and correction < 1.5:
            self.eco = True
        if correction >= 2.7 and error > 0.3:
            self.fan_forced = True
        elif correction < 2 or error < -0.3:
            self.fan_forced = False
        return (Fan.MEDIUM if self.fan_forced else Fan.QUIET), self.eco
