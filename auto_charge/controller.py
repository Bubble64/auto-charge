"""Decides when to start and stop charging, based on solar surplus.

This module has no I/O. It takes one reading at a time and returns an action,
so it can be tested without FusionSolar or Volkswagen.

Sign convention: ``grid_power_w`` is the power at the grid connection point as
reported by the Huawei power meter. Positive means power is being fed into the
grid (surplus), negative means power is being drawn from the grid.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Optional

LOG = logging.getLogger(__name__)


class Action(Enum):
    NONE = "none"
    START = "start"
    STOP = "stop"


@dataclass
class ControllerSettings:
    # Start once this much power has been flowing into the grid for start_delay.
    # A car can't charge below about 1.4 kW (6 A on one phase), so starting with
    # less surplus would just pull the rest from the grid.
    start_surplus_w: float = 1400.0
    start_delay: timedelta = timedelta(minutes=5)
    # Stop once the house draws more than this from the grid for stop_delay.
    stop_import_w: float = 500.0
    stop_delay: timedelta = timedelta(minutes=10)
    # Wait at least this long after a command before sending another one,
    # because the car takes a while to report its new state.
    command_cooldown: timedelta = timedelta(minutes=5)
    # Don't start when the battery is at or above this level (percent).
    max_soc: Optional[float] = None
    # Only stop charging sessions this app started itself, so a session you
    # start by hand (e.g. at night) is left alone.
    only_stop_own_sessions: bool = True


@dataclass
class Reading:
    time: datetime
    grid_power_w: Optional[float]  # None if the solar reading failed
    plugged_in: bool
    charging: bool
    soc: Optional[float] = None


@dataclass
class Decision:
    action: Action
    reason: str


@dataclass
class SurplusController:
    settings: ControllerSettings = field(default_factory=ControllerSettings)
    _surplus_since: Optional[datetime] = None
    _import_since: Optional[datetime] = None
    _last_command_at: Optional[datetime] = None
    _we_started: bool = False

    def step(self, r: Reading) -> Decision:
        s = self.settings

        if r.grid_power_w is None:
            # No solar data: keep the timers from carrying over a gap.
            self._surplus_since = None
            self._import_since = None
            return Decision(Action.NONE, "no solar reading")

        if not r.plugged_in:
            self._reset()
            return Decision(Action.NONE, "car not plugged in")

        if self._last_command_at and r.time - self._last_command_at < s.command_cooldown:
            return Decision(Action.NONE, "waiting for the car to react to the last command")

        if r.charging:
            return self._while_charging(r)
        return self._while_idle(r)

    def needs_car_state(self, grid_power_w: Optional[float]) -> bool:
        """Whether this reading could lead to an action, so the car must be asked.

        Skipping the car when there is clearly nothing to do (e.g. at night)
        keeps the number of Volkswagen requests low.
        """
        if self._we_started or not self.settings.only_stop_own_sessions:
            return True
        return grid_power_w is not None and grid_power_w >= self.settings.start_surplus_w

    def idle_without_car(self) -> Decision:
        """Record a reading where the car wasn't asked because nothing can happen."""
        self._surplus_since = None
        self._import_since = None
        return Decision(Action.NONE, "no surplus")

    # -- internal -------------------------------------------------------------

    def _while_idle(self, r: Reading) -> Decision:
        s = self.settings
        self._import_since = None
        # Charging ended (car full, unplugged and replugged, stopped by hand...)
        self._we_started = False

        if s.max_soc is not None and r.soc is not None and r.soc >= s.max_soc:
            self._surplus_since = None
            return Decision(Action.NONE, f"battery at {r.soc:.0f}%, limit is {s.max_soc:.0f}%")

        if r.grid_power_w < s.start_surplus_w:
            self._surplus_since = None
            return Decision(Action.NONE, f"surplus {r.grid_power_w:.0f} W is below {s.start_surplus_w:.0f} W")

        if self._surplus_since is None:
            self._surplus_since = r.time
        held = r.time - self._surplus_since
        if held < s.start_delay:
            return Decision(Action.NONE, f"surplus {r.grid_power_w:.0f} W, held {_fmt(held)} of {_fmt(s.start_delay)}")

        self._surplus_since = None
        self._last_command_at = r.time
        self._we_started = True
        return Decision(Action.START, f"surplus {r.grid_power_w:.0f} W held for {_fmt(held)}")

    def _while_charging(self, r: Reading) -> Decision:
        s = self.settings
        self._surplus_since = None

        if s.only_stop_own_sessions and not self._we_started:
            self._import_since = None
            return Decision(Action.NONE, "charging was started outside this app, leaving it alone")

        importing = -r.grid_power_w
        if importing <= s.stop_import_w:
            self._import_since = None
            return Decision(Action.NONE, f"charging on solar (grid {r.grid_power_w:+.0f} W)")

        if self._import_since is None:
            self._import_since = r.time
        held = r.time - self._import_since
        if held < s.stop_delay:
            return Decision(Action.NONE, f"drawing {importing:.0f} W from grid, held {_fmt(held)} of {_fmt(s.stop_delay)}")

        self._import_since = None
        self._last_command_at = r.time
        self._we_started = False
        return Decision(Action.STOP, f"drew {importing:.0f} W from grid for {_fmt(held)}")

    def _reset(self) -> None:
        self._surplus_since = None
        self._import_since = None
        self._we_started = False


def _fmt(d: timedelta) -> str:
    minutes, seconds = divmod(int(d.total_seconds()), 60)
    return f"{minutes}m{seconds:02d}s"
