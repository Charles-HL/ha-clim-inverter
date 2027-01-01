"""The room thermostat."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import math
from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_HVAC_MODES,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_TEMPERATURE,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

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
    MAX_ATTEMPTS,
    REQUEST_DELAY,
    RETRY_DELAY,
    SENSOR_LOST_AFTER,
    SENSOR_STALE_AFTER,
)
from .regulation import Mode, Regulator, Stage, Tuning
from .sender import Sender

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

REGULATED_MODES = (HVACMode.HEAT, HVACMode.COOL)
DEFAULT_TARGET = 21.0
TICK = timedelta(minutes=1)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the thermostat of a room."""
    async_add_entities([ClimInverterThermostat(entry)])


@dataclass
class _StoredData(ExtraStoredData):
    """What the thermostat needs after a restart, besides its state."""

    data: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        """Return the stored data."""
        return self.data


class ClimInverterThermostat(ClimateEntity, RestoreEntity):
    """Thermostat that modulates an air conditioner instead of cycling it.

    The unit is only turned on by a user request made on this thermostat. If the unit
    is turned off by other means that Home Assistant can see, the thermostat follows.
    """

    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "thermostat"
    _attr_should_poll = False
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.5
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, entry: ConfigEntry) -> None:
        """Initialize the thermostat."""
        options = {**DEFAULT_OPTIONS, **entry.options}
        self._climate_id: str = entry.data[CONF_CLIMATE]
        self._sensor_id: str = entry.data[CONF_SENSOR]
        self._title = entry.title
        self._swing: str = options[CONF_SWING]
        self._min_interval = options[CONF_MIN_INTERVAL] * 60
        self._regulator = Regulator(
            Tuning(
                max_offset=options[CONF_MAX_OFFSET],
                initial_correction=options[CONF_INITIAL_CORRECTION],
                quiet=options[CONF_QUIET],
                boost=options[CONF_BOOST],
                strong_fan=options[CONF_STRONG_FAN],
            )
        )
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )
        self._attr_min_temp = options[CONF_MIN_TEMP]
        self._attr_max_temp = options[CONF_MAX_TEMP]
        self._attr_hvac_mode = HVACMode.OFF
        self._attr_native_target_temperature = min(
            max(DEFAULT_TARGET, self._attr_min_temp), self._attr_max_temp
        )
        self._last_mode: HVACMode | None = None

        # A request is pending until the unit has accepted it.
        self._pending = False
        self._request_count = 0
        # Whether the unit has been seen in our mode since the last request. Before
        # that, a different mode is a late update and not someone else's action.
        self._confirmed = False
        self._last_sent: dict[str, Any] | None = None
        self._last_attempt: float | None = None
        self._room: float | None = None
        self._room_lost_at: float | None = None
        self._lock = asyncio.Lock()
        self._cancel_request: CALLBACK_TYPE | None = None

    # Setup

    async def async_added_to_hass(self) -> None:
        """Restore the thermostat, then follow the room and the unit."""
        await super().async_added_to_hass()
        self._sender = Sender(self.hass, self._climate_id, self._swing)
        if (state := await self.async_get_last_state()) is not None:
            extra = await self.async_get_last_extra_data()
            self._restore(state, extra.as_dict() if extra else {})
        self._read_room()
        self.async_on_remove(self._cancel_pending_request)
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._sensor_id, self._async_sensor_changed
            )
        )
        self.async_on_remove(async_at_started(self.hass, self._async_start))

    @callback
    def _async_start(self, _hass: HomeAssistant) -> None:
        """Start regulating once the other integrations are loaded."""
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._climate_id, self._async_unit_changed
            )
        )
        self.async_on_remove(
            async_track_time_interval(self.hass, self._async_tick, TICK)
        )

    def _restore(self, state: State, extra: dict[str, Any]) -> None:
        """Restore what was known before a restart. Nothing is sent."""
        if state.state in REGULATED_MODES:
            self._attr_hvac_mode = HVACMode(state.state)
            self._confirmed = True
        target = extra.get("target_temperature")
        if isinstance(target, (int, float)):
            self._attr_native_target_temperature = min(
                max(float(target), self.min_temp), self.max_temp
            )
        if extra.get("last_mode") in REGULATED_MODES:
            self._last_mode = HVACMode(extra["last_mode"])
        if isinstance(extra.get("last_sent"), dict):
            self._last_sent = extra["last_sent"]
        # A request that the unit never accepted must not be lost.
        self._pending = extra.get("pending") is True
        self._regulator.restore(extra.get("regulator") or {})

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        """Return what must survive a restart."""
        return _StoredData(
            {
                "target_temperature": self.native_target_temperature,
                "last_mode": self._last_mode,
                "last_sent": self._last_sent,
                "pending": self._pending,
                "regulator": self._regulator.as_dict(),
            }
        )

    # State

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Return off and the regulated modes that the unit supports."""
        modes = None
        if (state := self._unit_state()) is not None:
            modes = state.attributes.get(ATTR_HVAC_MODES)
        elif (
            entry := er.async_get(self.hass).async_get(self._climate_id)
        ) is not None and entry.capabilities:
            modes = entry.capabilities.get(ATTR_HVAC_MODES)
        if modes is None:
            modes = REGULATED_MODES
        return [HVACMode.OFF, *(mode for mode in REGULATED_MODES if mode in modes)]

    @property
    def native_current_temperature(self) -> float | None:
        """Return the room temperature, unless the sensor has been lost for long."""
        if (
            self._room_lost_at is not None
            and dt_util.utcnow().timestamp() - self._room_lost_at >= SENSOR_LOST_AFTER
        ):
            return None
        return self._room

    @property
    def hvac_action(self) -> HVACAction:
        """Return what the unit is doing for the room."""
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        if self._regulator.stage is Stage.IDLE:
            return HVACAction.IDLE
        if self.hvac_mode == HVACMode.HEAT:
            return HVACAction.HEATING
        return HVACAction.COOLING

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return how the unit is currently driven."""
        if self.hvac_mode == HVACMode.OFF:
            return {}
        sent = self._last_sent or {}
        return {
            "stage": self._regulator.stage.value,
            "requested_temperature": sent.get(ATTR_TEMPERATURE),
            "requested_fan_mode": sent.get("fan_mode"),
            "requested_preset_mode": sent.get("preset_mode"),
            "learned_correction": round(
                self._regulator.corrections.get(self.hvac_mode, 0), 2
            ),
        }

    # User requests

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Change the mode."""
        self._request(hvac_mode, self.native_target_temperature)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Change the set point, and the mode when one is given."""
        mode = kwargs.get(ATTR_HVAC_MODE, self.hvac_mode)
        self._valid_mode_or_raise("hvac", mode, self.hvac_modes)
        self._request(
            HVACMode(mode), kwargs.get(ATTR_TEMPERATURE, self.native_target_temperature)
        )

    async def async_turn_on(self) -> None:
        """Turn on in the last mode used."""
        if self.hvac_mode != HVACMode.OFF:
            return
        modes = self.hvac_modes[1:]
        mode = self._last_mode if self._last_mode in modes else modes[0]
        self._request(mode, self.native_target_temperature)

    async def async_turn_off(self) -> None:
        """Turn off."""
        self._request(HVACMode.OFF, self.native_target_temperature)

    @callback
    def _request(self, mode: HVACMode, target: float | None) -> None:
        """Record a user request and send it shortly, grouped with the next ones."""
        mode_changed = mode != self.hvac_mode
        target_changed = target != self.native_target_temperature
        self._attr_hvac_mode = mode
        self._attr_native_target_temperature = target
        if mode != HVACMode.OFF:
            self._last_mode = mode
        if mode_changed or target_changed:
            self._regulator.new_request()
        if mode_changed:
            self._confirmed = False
        # Sending "off" again is deliberate: infrared commands can be missed.
        if (
            mode == HVACMode.OFF
            and (mode_changed or not target_changed)
            or mode != HVACMode.OFF
        ):
            self._pending = True
        self.async_write_ha_state()
        if self._pending:
            self._request_count += 1
            self._cancel_pending_request()
            self._cancel_request = async_call_later(
                self.hass, REQUEST_DELAY, self._async_send_request
            )

    @callback
    def _cancel_pending_request(self) -> None:
        if self._cancel_request is not None:
            self._cancel_request()
            self._cancel_request = None

    async def _async_send_request(self, _now: datetime) -> None:
        self._cancel_request = None
        await self._async_regulate(requested=True)

    # Room temperature

    @callback
    def _async_sensor_changed(self, _event: Event[EventStateChangedData]) -> None:
        self._read_room()
        self.async_write_ha_state()

    @callback
    def _read_room(self) -> None:
        """Read the room sensor, keeping its last value while it is unavailable."""
        state = self.hass.states.get(self._sensor_id)
        try:
            value = float(state.state) if state is not None else math.nan
        except ValueError:
            value = math.nan
        if state is None or not math.isfinite(value):
            if self._room_lost_at is None:
                self._room_lost_at = dt_util.utcnow().timestamp()
            return
        self._room_lost_at = None
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        if unit in TemperatureConverter.VALID_UNITS:
            value = TemperatureConverter.convert(value, unit, UnitOfTemperature.CELSIUS)
        self._room = value

    def _trusted_room(self, now: float) -> float | None:
        """Return the room temperature, or None if the sensor cannot be trusted."""
        if self._room_lost_at is not None:
            return self._room if now - self._room_lost_at < SENSOR_LOST_AFTER else None
        state = self.hass.states.get(self._sensor_id)
        if state is None or now - state.last_reported.timestamp() > SENSOR_STALE_AFTER:
            return None
        return self._room

    # Regulation

    def _unit_state(self) -> State | None:
        """Return the state of the unit if it is available."""
        state = self.hass.states.get(self._climate_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        return state

    @callback
    def _async_unit_changed(self, _event: Event[EventStateChangedData]) -> None:
        """Notice a unit operated by something else."""
        if (state := self._unit_state()) is not None and not self._lock.locked():
            self._follow_unit(state)
        self.async_write_ha_state()

    @callback
    def _follow_unit(self, state: State) -> None:
        """Follow the unit when its mode was changed by something else.

        Otherwise a unit turned off with its own remote would be turned on again.
        """
        if self.hvac_mode == HVACMode.OFF or self._pending:
            return
        if state.state == self.hvac_mode:
            self._confirmed = True
        elif self._confirmed:
            mode = (
                HVACMode(state.state)
                if state.state in self.hvac_modes
                else HVACMode.OFF
            )
            _LOGGER.debug("%s was changed to %s", self._climate_id, state.state)
            self._attr_hvac_mode = mode
            self._last_sent = None
            self._regulator.new_request()
            if mode != HVACMode.OFF:
                self._last_mode = mode

    async def _async_tick(self, _now: datetime) -> None:
        if self._cancel_request is None and not self._lock.locked():
            await self._async_regulate(requested=False)

    async def _async_regulate(self, *, requested: bool) -> None:
        """Compute the settings of the unit and send them if needed."""
        async with self._lock:
            if (state := self._unit_state()) is None:
                return
            self._follow_unit(state)
            now = dt_util.utcnow().timestamp()
            mode = self.hvac_mode
            if mode == HVACMode.OFF:
                if not self._pending:
                    self.async_write_ha_state()
                    return
                settings: dict[str, Any] = {ATTR_HVAC_MODE: HVACMode.OFF.value}
            else:
                room = self._trusted_room(now)
                if (
                    room is None
                    and not self._pending
                    and self._room_lost_at is not None
                    and now - self._room_lost_at < SENSOR_LOST_AFTER
                ):
                    # Just restarted: give the sensor time to come back.
                    self.async_write_ha_state()
                    return
                output = self._regulator.compute(
                    now,
                    Mode(mode.value),
                    self.native_target_temperature,
                    room,
                )
                settings = self._sender.settings(state, mode, output)
                if (
                    not self._pending
                    and self._confirmed
                    and settings == self._last_sent
                ):
                    self.async_write_ha_state()
                    return
            if (
                requested
                or self._last_attempt is None
                or now - self._last_attempt >= self._min_interval
            ):
                _LOGGER.debug("%s: sending %s", self.entity_id, settings)
                await self._async_send(settings)
            self.async_write_ha_state()

    async def _async_send(self, settings: dict[str, Any]) -> None:
        """Send settings, retrying a few times, and report a unit out of reach."""
        issue_id = f"command_failed_{self.unique_id}"
        mode = self.hvac_mode
        request = self._request_count
        for attempt in range(MAX_ATTEMPTS):
            if attempt:
                await asyncio.sleep(RETRY_DELAY)
                if request != self._request_count:
                    return  # A newer request will be sent instead.
            self._last_attempt = dt_util.utcnow().timestamp()
            try:
                await self._sender.async_send(settings)
            except HomeAssistantError as err:
                _LOGGER.warning("%s refused a command: %s", self._climate_id, err)
                continue
            self._last_sent = settings
            if request == self._request_count:
                self._pending = False
            if (state := self._unit_state()) is not None and state.state == mode:
                self._confirmed = True
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="command_failed",
            translation_placeholders={
                "name": self._title,
                "entity_id": self._climate_id,
            },
        )
