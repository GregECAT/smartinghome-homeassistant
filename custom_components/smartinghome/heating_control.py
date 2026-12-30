# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Space heating from the buffer — weather curve, room correction, 3-point valve, CH pump,
hot-water charging pump.

Pure Python, no Home Assistant imports (heating_ha.py executes the commands).

Home Assistant is never the boiler's safety (the thermal discharge valve, the boiler's
thermostats, the Laddomat and the Shelly guard script are). What this module adds on
top can only take heat AWAY from the boiler, never hold it in:
- heat dump (radiators only): boiler overheating → mixing valve fully open + CH pump on,
- supply limiter: supply far above its maximum → the valve is closed in steps,
- a probe lost during a fire → CH pump on.

Modes: "off" (measure only — nothing is ever switched), "manual" (the user drives the
valve / pump from the panel, safety stays on), "auto", "summer" (valve closed, pump
off, a short weekly run against seizing).

Valve: a 3-point (floating) actuator, e.g. ESBE ARA661 (120 s / 90°, no position
feedback). Velocity PI: every evaluation a pulse proportional to the error (I) and to its
change (P), then a pause for the transport delay and the probe in its pocket to catch
up. The position is estimated from the pulses; a full close at the start ("homing")
makes it known, every drive into an end stop re-syncs it.

Hot-water charging pump (the coil in the tank fed from the buffer top or straight from
the boiler): differential control in "auto" and "summer" — on when the source is
dhw_on_diff_k warmer than the tank and the tank fell dhw_hyst_k below its target, off at
the target or when the difference drops under dhw_off_diff_k; off at once (no minimum
run time) when the source turns colder than the tank, so the tank never heats the
buffer back. A hot boiler tops the tank up to its target in every mode but "off" (with
dhw_dump up to dhw_max_c — only with a thermostatic mixer on the hot-water outlet).
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .heating_model import MODES, AlarmSpec

# valve
DEADBAND_K = 0.8
KI_S = 1.2            # s of drive per K of error, each evaluation
KP_S = 3.0            # s of drive per K of change of the error since the last evaluation
MIN_PULSE_S = 2.0
MAX_PULSE_S = 15.0
SETTLE_S = 60.0       # after a pulse: transport delay + the probe in its pocket
OVERRUN_S = 15.0      # drive allowed past the estimated end stop before "saturated"
END_SLACK_S = 0.5     # rounding slack when judging that the overrun is done
MAX_RUN_PER_H = 900.0
HOME_EXTRA_S = 10.0
VALVE_EVERY_S = 20.0
LOCK_REASON = "wyłącznik awaryjny w panelu"
HAND_REASON = "przełącznik RĘKA w panelu"
DUMP_REDRIVE_S = 300.0      # heat dump: drive fully open again every 5 min (the estimate may be wrong)
# the CH pump's Shelly off the network this long during a fire, the buffer's readings gone with it → the valve fully
# open. The guard script on that Shelly still starts the pump, but reaches the valve only over the network (bobrek
# 29.12.2026: closed at 13:03, the Shelly gone 13:07–14:50). 5 min: a short Wi-Fi dropout must not send the
# buffer's top to the radiators, and a fire warms 1000 l by under 2 K meanwhile.
PUMP_GONE_OPEN_S = 300.0
# "closed" by the estimate, the CH pump on, and the supply this far over its target for this long: buffer water
# still passes the valve (no power at the actuator, moved by hand, the estimate wrong) — bobrek 1.12.2026
STUCK_OPEN_K = 10.0
STUCK_OPEN_RET_K = 6.0        # with a return probe: closed, the valve sends the return back (supply = return)
STUCK_OPEN_HYST_K = 3.0       # once on, it stays until the supply is within 7 K of the target (3 K of the return)
STUCK_OPEN_HOLD_S = 1200.0
STUCK_OPEN_COOL_K = 2.0       # the supply this much below its value when the clock started: still cooling, start again
STUCK_OPEN_GAP_S = 120.0      # no evaluation this long (another mode, HA stopped): the clock starts again
RETRY_S = 120.0             # an actuator that didn't take a command: next try after this
RETRY_SAFETY_S = 30.0

# pump
# dhw_fire_min_pct: a charge already running goes on down to this many points below the threshold (the tank itself
# draws the buffer a little) — no on / off around the threshold; dhw_fire_stop_pct replaces it when set
DHW_FIRE_HYST_PCT = 5.0
# dhw_fire_cold_c: a cold tank charging without waiting goes on this far past the limit before the buffer decides
DHW_FIRE_COLD_HYST_K = 5.0
PUMP_MIN_ON_S = 300.0
PUMP_MIN_OFF_S = 300.0
VALVE_PARK_AFTER_S = 120.0   # the CH pump off this long → close the mixing valve (no gravity flow to the radiators)
FAN_DELAY_S = 120.0          # a unit heater's fan follows the CH pump this late, on and off (warm coil, no cold draught)
EXERCISE_EVERY_S = 7 * 86400
EXERCISE_S = 60.0
PUMP_RETRY_S = 60.0
DHW_EXERCISE_S = 30.0       # the weekly run of the hot-water pump: short, the coil may be colder than the tank

# room correction
ROOM_I_TAU_S = 7200.0
ROOM_I_MAX = 4.0
ROOM_CORR_MAX = 6.0
ROOM_I_UNWIND = 8.0         # the memory pushing against the house (≥ ROOM_I_WRONG_K off) fades this many times faster
ROOM_I_WRONG_K = 0.3

# heating on / off by the house: on below target + ON_K, off at target + OFF_K — or, with cfg["room_hyst_k"]
# set, a band centred on the target (a mains-powered reference sensor that reports every 0.1 K)
ROOM_ON_K = 0.5
ROOM_OFF_K = 1.0
ROOM_EPS_K = 0.001          # a reading equal to the band's edge counts as reaching it (float rounding)
# the CH pump on HAND (panel switch): the module holds the mixing valve at this opening instead of the curve;
# back on AUTO it first closes the valve, then regulates again (bobrek 24.11.2026)
HAND_VALVE_PCT = 50.0
BUFFER_FIRST_ROOM_K = 1.0   # "najpierw bufor": the house this far below its target gets heat at once

OUT_FAST_TAU_S = 900.0
OUT_DAMPED_TAU_S = 6 * 3600.0


def _clamp(v: float, lo: float, hi: float) -> float:
    return min(max(v, lo), hi)


def curve_target(cfg: dict[str, Any], t_out: float, room_target: float) -> float:
    """Weather curve: T_supply = T_room + slope·(T_room − T_out) + shift, within [min, max]."""
    t = room_target + cfg["curve_slope"] * (room_target - t_out) + cfg["curve_shift"]
    return _clamp(t, cfg["supply_min_c"], cfg["supply_max_c"])


def in_hours(start: int, end: int, local_hour: float) -> bool:
    """start ≤ hour < end, across midnight when start > end; start == end is an empty window."""
    if start == end:
        return False
    return (start <= local_hour or local_hour < end) if start > end else (start <= local_hour < end)


def in_night(cfg: dict[str, Any], local_hour: float) -> bool:
    return in_hours(cfg["night_from"], cfg["night_to"], local_hour)


def dhw_windows(cfg: dict[str, Any]) -> list[tuple[int, int]]:
    """The hot-water charging windows that are switched on (from ≠ to)."""
    pairs = [(cfg["dhw_win1_from"], cfg["dhw_win1_to"]), (cfg["dhw_win2_from"], cfg["dhw_win2_to"])]
    return [(a, b) for a, b in pairs if a != b]


def fan_follow(mode: str, pump_on: bool | None, pump_for_s: float, fan_on: bool | None,
               dump: bool = False, quiet: bool = False, off: bool = False) -> tuple[str | None, float]:
    """A unit heater's fan on the CH circuit (behind the CH pump) follows the pump — whatever switched the pump:
    the module, HAND, the Shelly's own guard script — FAN_DELAY_S late both ways: on once the pump has run that
    long (the coil is warm by then, no cold draught), off once it has stood that long (the coil still holds hot
    water). During a heat dump (the boiler too hot) it starts at once: the water is hot and every radiator,
    the heater too, has to take heat now. In the quiet hours (quiet=True: the heater is not wanted at night)
    the fan is switched off at once and stays off whatever the pump does — a heat dump aside, which is safety;
    once they end the fan follows the pump again (a pump that has run long enough → the fan starts at once).
    off=True (switched off in the panel) works like the quiet hours, only without an end: off at once and kept
    off until it is switched back on, a heat dump aside.
    pump_for_s: how long the pump has been in its present state.
    → (command, seconds left before the fan follows). No command: mode off (measurements only), the pump's state
    unknown, the fan's socket offline, the fan already right, or the delay still running."""
    if mode == "off" or fan_on is None:
        return None, 0.0
    if (quiet or off) and not (dump and pump_on):
        return ("off" if fan_on else None), 0.0
    if pump_on is None or pump_on == fan_on:
        return None, 0.0
    if dump and pump_on:
        return "on", 0.0
    left = FAN_DELAY_S - max(pump_for_s, 0.0)
    if left > 0:
        return None, left
    return ("on" if pump_on else "off"), 0.0


def lit_watch(armed: bool | None, fire: bool, prev_flue: float | None, flue: float | None,
              lit_c: float = 100.0) -> tuple[bool, bool]:
    """When to say "the boiler is lit — switch it from lighting to automatic": the flue rising through lit_c,
    once per fire. Armed while no fire is booked (a session); a reading that crosses lit_c from below while
    armed fires it and disarms until the fire has ended. armed=None: the first look (after a start of HA) —
    armed only if no fire burns now, so a restart in the middle of a fire says nothing.
    → (armed after this reading, notify now)."""
    if armed is None:
        armed = not fire
    elif not fire:
        armed = True
    crossed = flue is not None and prev_flue is not None and prev_flue < lit_c <= flue
    if armed and crossed:
        return False, True
    return armed, False


def _kg(kg: float) -> str:
    return f"{kg:.1f}".replace(".", ",")


def wood_reminder(booked_kg: float | None, before_fire: bool = False) -> str:
    """The line on weighing the wood in a lighting / reloading notification."""
    if before_fire:
        return "⚖️ Zważ drewno przed załadunkiem i wpisz je w panelu Ogrzewanie („Wpisz zważone drewno”)."
    if booked_kg:
        return (f"⚖️ Wpisane drewno: {_kg(booked_kg)} kg. Dokładane drewno też zważ i wpisz w panelu Ogrzewanie.")
    return "⚖️ Nie wpisano jeszcze drewna — zważ je i wpisz w panelu Ogrzewanie („Wpisz zważone drewno”)."


def reload_watch(waiting: bool, advice: dict[str, Any]) -> tuple[bool, bool]:
    """While a fire burns: "dołóż" once the buffer has room for a full load (advice full_now) after it had none
    during this fire — not right after lighting, when the buffer is empty anyway. → (waiting, say now)."""
    if not advice.get("firing"):
        return False, False
    if not advice.get("full_now"):
        return (True if advice.get("basis") else waiting), False
    return False, waiting


def push_recipients(base: list[str], extra: list[str], push_on: bool) -> list[str]:
    """Who gets a heating push: the Smarting HOME phones (when push is on there) and the heating's own extra
    recipients, each once."""
    out: list[str] = []
    for e in [*(base if push_on else []), *extra]:
        if e and e not in out:
            out.append(e)
    return out


def night_now(cfg: dict[str, Any], local_hour: float) -> bool:
    """The night (setback) target is in force."""
    return bool(cfg.get("night_enabled")) and in_night(cfg, local_hour)


def setback_now(cfg: dict[str, Any], local_hour: float, weekday: int | None = None) -> dict[str, Any] | None:
    """The setback period in force (nobody at home — e.g. 7–15 on workdays), the lowest one where several overlap;
    None outside them. weekday: Monday = 0 (None: every day). A period across midnight belongs to the day it
    started on (Friday 22–6 holds Saturday morning too)."""
    best: dict[str, Any] | None = None
    for i, p in enumerate(cfg.get("setbacks") or []):
        if not p.get("on") or not in_hours(p["from"], p["to"], local_hour):
            continue
        if weekday is not None:
            started = (weekday - 1) % 7 if p["from"] > p["to"] and local_hour < p["to"] else weekday
            if started not in (p.get("days") or []):
                continue
        if best is None or p["temp_c"] < best["temp_c"]:
            best = {**p, "index": i}
    return best


def target_phase(cfg: dict[str, Any], local_hour: float,
                 weekday: int | None = None) -> tuple[float, str, dict[str, Any] | None]:
    """(the house target in force, "day" / "night" / "setback", the setback period when that is it). The lowest
    target that applies wins — the night or a setback period — never above the day target."""
    day = cfg["room_target_c"]
    target, phase = day, "day"
    if night_now(cfg, local_hour) and cfg["room_night_c"] < target:
        target, phase = cfg["room_night_c"], "night"
    sb = setback_now(cfg, local_hour, weekday)
    if sb is not None and sb["temp_c"] < target:
        return sb["temp_c"], "setback", sb
    return target, phase, None


def room_target_now(cfg: dict[str, Any], local_hour: float, weekday: int | None = None) -> float:
    """The house target in force: day, the night one or a setback period (never above the day target)."""
    return target_phase(cfg, local_hour, weekday)[0]


class Ema:
    def __init__(self, tau_s: float) -> None:
        self.tau_s = tau_s
        self.value: float | None = None
        self.ts: float | None = None

    def add(self, value: float | None, now: float) -> float | None:
        if value is None:
            return self.value
        if self.value is None or self.ts is None:
            self.value, self.ts = value, now
            return value
        dt = max(now - self.ts, 0.0)
        a = 1.0 - math.exp(-dt / self.tau_s) if dt > 0 else 0.0
        self.value += a * (value - self.value)
        self.ts = now
        return self.value


# ── valve ────────────────────────────────────────────────────────────────────

@dataclass
class ValveCommand:
    direction: str      # "open" (hotter supply) / "close"
    seconds: float
    reason: str
    kind: str = "auto"  # auto / home / safety / manual / park (closed while the CH pump stands)


@dataclass
class ValveController:
    run_s: float = 120.0
    position: float = 50.0          # % open (estimated)
    known: bool = False
    busy_until: float = 0.0
    settle_until: float = 0.0
    last_eval: float = 0.0
    last_err: float | None = None
    over_open_s: float = 0.0
    over_close_s: float = 0.0
    saturated: str = ""
    retry_at: float = 0.0
    runs: deque = field(default_factory=lambda: deque(maxlen=400))
    moves: deque = field(default_factory=lambda: deque(maxlen=30))
    # before the latest move: (position, known, over_open_s, over_close_s) — position_at() and interrupt()
    start: tuple[float, bool, float, float] | None = None

    def dump(self) -> dict[str, Any]:
        return {"position": round(self.position, 1), "known": self.known,
                "over_open_s": self.over_open_s, "over_close_s": self.over_close_s,
                "moves": list(self.moves)}

    def restore(self, data: dict[str, Any] | None) -> None:
        if not isinstance(data, dict):
            return
        try:
            self.position = _clamp(float(data.get("position", 50.0)), 0.0, 100.0)
            self.known = bool(data.get("known"))
            self.over_open_s = float(data.get("over_open_s") or 0.0)
            self.over_close_s = float(data.get("over_close_s") or 0.0)
        except (TypeError, ValueError):
            self.known = False
        self.moves.extend(m for m in (data.get("moves") or []) if isinstance(m, dict))

    def run_last_hour(self, now: float) -> float:
        return sum(s for t, s in self.runs if now - t < 3600)

    def apply(self, cmd: ValveCommand, now: float) -> None:
        """Book a move into the position estimate (also for manual moves)."""
        self.start = (self.position, self.known, self.over_open_s, self.over_close_s)
        self._book(cmd.direction, cmd.seconds)
        if cmd.kind == "home":
            self.position, self.known = 0.0, True
        self.busy_until = now + cmd.seconds
        self.settle_until = now + cmd.seconds + SETTLE_S
        self.runs.append((now, cmd.seconds))
        self.moves.append({"ts": now, "dir": cmd.direction, "s": round(cmd.seconds, 1),
                           "pos": round(self.position, 0), "kind": cmd.kind, "reason": cmd.reason})

    def _book(self, direction: str, seconds: float) -> None:
        delta = seconds / self.run_s * 100.0
        if direction == "open":
            beyond = max(self.position + delta - 100.0, 0.0)
            self.position = min(self.position + delta, 100.0)
            self.over_open_s += beyond / 100.0 * self.run_s
            self.over_close_s = 0.0
        else:
            beyond = max(delta - self.position, 0.0)
            self.position = max(self.position - delta, 0.0)
            self.over_close_s += beyond / 100.0 * self.run_s
            self.over_open_s = 0.0
            if self.over_close_s >= 5.0:
                self.position, self.known = 0.0, True

    def moving(self, now: float) -> str:
        """The direction of the move in progress, "" when the actuator stands."""
        return str(self.moves[-1].get("dir") or "") if self.moves and now < self.busy_until else ""

    def position_at(self, now: float) -> float:
        """Where the valve is now. `position` is booked at the start of a move, so during one it is the destination."""
        direction = self.moving(now)
        if not direction or self.start is None:
            return self.position
        run = max(now - self.moves[-1]["ts"], 0.0) / self.run_s * 100.0
        return _clamp(self.start[0] + (run if direction == "open" else -run), 0.0, 100.0)

    def interrupt(self, now: float) -> None:
        """The actuator was stopped, or got another command, half-way: count only the part of the move that ran."""
        if self.moving(now) and self.start is not None:
            move = self.moves[-1]
            done = _clamp(now - move["ts"], 0.0, move["s"])
            booked = self.known                  # False also when the Shelly refused a part of this move
            self.position, was_known, self.over_open_s, self.over_close_s = self.start
            self._book(move["dir"], done)
            # from an unknown position only a whole stroke tells where the valve is
            self.known = booked and (was_known or done >= self.run_s)
            self.moves[-1] = {**move, "s": round(done, 1), "pos": round(self.position, 0)}
            if self.runs:
                self.runs[-1] = (self.runs[-1][0], done)
            self.settle_until = now + SETTLE_S
        self.busy_until = 0.0

    def undo(self, cmd: ValveCommand) -> None:
        """The actuator didn't take the command — take it back out of the estimate."""
        delta = cmd.seconds / self.run_s * 100.0
        self.position = _clamp(self.position + (-delta if cmd.direction == "open" else delta), 0.0, 100.0)
        self.busy_until = self.settle_until = 0.0
        if self.moves:
            self.moves.pop()
        if self.runs:
            self.runs.pop()
        if cmd.kind == "home":
            self.known = False

    def failed(self, now: float, safety: bool = False) -> None:
        """The actuator didn't take the command — don't hammer it every tick."""
        self.retry_at = now + (RETRY_SAFETY_S if safety else RETRY_S)

    def homing_left_s(self, now: float) -> float:
        """Seconds left of a calibration (homing) run in progress, 0 when none runs."""
        last = self.moves[-1] if self.moves else None
        if last is None or last.get("kind") != "home" or now >= self.busy_until:
            return 0.0
        return self.busy_until - now

    def home(self) -> ValveCommand:
        return ValveCommand("close", self.run_s + HOME_EXTRA_S,
                            "kalibracja położenia — dojazd do pełnego zamknięcia", "home")

    def at_end(self, direction: str) -> bool:
        # a full-stroke move books its overrun as 14.999… s (float), not 15 — without the slack the same
        # end got a second 15 s drive on the next tick
        if direction == "open":
            return self.position >= 100.0 and self.over_open_s >= OVERRUN_S - END_SLACK_S
        return self.position <= 0.0 and self.over_close_s >= OVERRUN_S - END_SLACK_S

    def step(self, now: float, target: float | None, actual: float | None) -> ValveCommand | None:
        if (now < self.busy_until or now < self.settle_until or now < self.retry_at
                or now - self.last_eval < VALVE_EVERY_S):
            return None
        self.last_eval = now
        if not self.known:
            return self.home()
        if target is None or actual is None:
            self.last_err = None
            return None
        err = target - actual
        if abs(err) <= DEADBAND_K:
            self.last_err, self.saturated = err, ""
            return None
        d_err = 0.0 if self.last_err is None else err - self.last_err
        self.last_err = err
        drive = KI_S * err + KP_S * d_err
        if drive * err <= 0:
            return None                       # the error is already closing fast — wait
        if abs(drive) < MIN_PULSE_S:
            drive = math.copysign(MIN_PULSE_S, err)
        drive = _clamp(drive, -MAX_PULSE_S, MAX_PULSE_S)
        direction = "open" if drive > 0 else "close"
        if self.at_end(direction):
            self.saturated = direction        # fully open and still too cold (or the opposite)
            return None
        self.saturated = ""
        if self.run_last_hour(now) + abs(drive) > MAX_RUN_PER_H:
            return None
        return ValveCommand(direction, round(abs(drive), 1),
                            f"zasilanie {actual:.1f} °C, zadane {target:.1f} °C")

    def force(self, direction: str, reason: str, now: float, step_s: float | None = None) -> ValveCommand | None:
        """Safety moves: no settle time, no hourly limit; stop once in the end stop."""
        if now < self.busy_until or now < self.retry_at or self.at_end(direction):
            return None
        if step_s is None:
            room = (100.0 - self.position) if direction == "open" else self.position
            step_s = room / 100.0 * self.run_s + OVERRUN_S
        return ValveCommand(direction, round(min(step_s, self.run_s + OVERRUN_S), 1), reason, "safety")


VALVE_ALIVE_W = 1.0          # an ESBE ARA661 draws ~2.8 W while it runs; its end switches cut it to 0
VALVE_SAMPLE_AFTER_S = 4.0   # the manager reads the actuator's power this far into each move (the relay, the report)
VALVE_WINDOW_LAG_S = 2.0     # readings count from this far into a move …
VALVE_WINDOW_TAIL_S = 1.0    # … until this long before its end (then the motor stands anyway)
VALVE_VERDICT_MIN_S = 6.0    # a move this long without current counts as one (shorter: no reading inside it)


@dataclass
class ValveCurrentWatch:
    """Does the valve's actuator draw current while the module drives it? (a power reading of its Shelly)

    A move towards an end the actuator already stands on draws nothing — its end switch cuts the motor; the
    other direction must draw. So no current in BOTH directions since the last move that drew it means that no
    power reaches the actuator (bobrek 25.11–1.12.2026: the Shelly switched every move, calibration too, at 0 W;
    the valve stood still). One move: the highest reading inside it; a move without a reading gives no verdict."""
    move: dict[str, Any] | None = None        # the move being watched: ts, end, dir, s, kind, max_w, n
    dead: dict[str, dict[str, float]] = field(default_factory=dict)   # direction → the last move without current
    last_alive_ts: float | None = None
    last_alive_w: float | None = None
    notes: list[str] = field(default_factory=list)   # log lines for the manager (the calibration's verdict)

    def start(self, now: float, cmd: ValveCommand) -> None:
        """A move was booked (it replaces whatever still runs)."""
        if self.move is not None:
            self._finish(min(now, self.move["end"]))
        self.move = {"ts": now, "end": now + cmd.seconds, "dir": cmd.direction, "s": cmd.seconds,
                     "kind": cmd.kind, "max_w": None, "n": 0}

    def sample(self, now: float, watts: float | None) -> None:
        m = self.move
        if m is None or watts is None:
            return
        if m["ts"] + VALVE_WINDOW_LAG_S <= now <= m["end"] - VALVE_WINDOW_TAIL_S:
            m["max_w"] = watts if m["max_w"] is None else max(m["max_w"], watts)
            m["n"] += 1

    def tick(self, now: float) -> None:
        if self.move is not None and now >= self.move["end"]:
            self._finish(self.move["end"])

    def stop(self, now: float) -> None:
        """The move was stopped early (■ Stop): judge it by the time it really ran."""
        if self.move is not None:
            self._finish(min(now, self.move["end"]))

    def _finish(self, end: float) -> None:
        m, self.move = self.move, None
        if m is None:
            return
        dur = max(end - m["ts"], 0.0)
        home = m["kind"] == "home"
        if m["max_w"] is not None and m["max_w"] >= VALVE_ALIVE_W:
            self.dead.clear()
            self.last_alive_ts, self.last_alive_w = m["ts"], m["max_w"]
            if home:
                self.notes.append(f"Kalibracja: siłownik pobierał do {m['max_w']:.1f} W — zawór dojechał "
                                  "do pełnego zamknięcia")
        elif m["n"] > 0 and dur >= VALVE_VERDICT_MIN_S:
            self.dead[m["dir"]] = {"ts": m["ts"], "s": round(dur, 1), "max_w": m["max_w"] or 0.0}
            if home:
                self.notes.append(f"⚠️ Kalibracja: siłownik nie pobierał prądu ({m['max_w'] or 0.0:.1f} W) — "
                                  "zawór był już zamknięty albo do siłownika nie dochodzi zasilanie")

    def alarms(self, now: float) -> list[AlarmSpec]:
        o, c = self.dead.get("open"), self.dead.get("close")
        if not (o and c):
            return []
        mx = max(o["max_w"], c["max_w"])
        return [AlarmSpec(
            "heating_valve_no_power", "warning", "Siłownik zaworu nie pobiera prądu",
            f"Zawór dostał polecenie otwierania ({o['s']:.0f} s) i zamykania ({c['s']:.0f} s), a Shelly siłownika "
            f"nie zmierzył poboru prądu (najwyżej {mx:.1f} W). Zawór stoi w miejscu: zasilanie CO nie idzie za "
            "krzywą, a przy zrzucie ciepła zawór się nie otworzy.",
            "Sprawdź przewody od Shelly do siłownika (N, otwieranie, zamykanie) i złączkę przy siłowniku. Przed "
            "pracą przy przewodach zablokuj siłownik w panelu albo wyłącz zasilanie Shelly — moduł może w każdej "
            "chwili włączyć jego wyjście.")]

    def reset(self) -> None:
        self.move, self.dead = None, {}

    def dump(self) -> dict[str, Any]:
        return {"dead": self.dead, "last_alive_ts": self.last_alive_ts, "last_alive_w": self.last_alive_w}

    def restore(self, data: dict[str, Any] | None) -> None:
        if not isinstance(data, dict):
            return
        dead = data.get("dead")
        if isinstance(dead, dict):
            for d, v in dead.items():
                if d in ("open", "close") and isinstance(v, dict):
                    try:
                        self.dead[d] = {"ts": float(v["ts"]), "s": float(v["s"]), "max_w": float(v.get("max_w") or 0.0)}
                    except (KeyError, TypeError, ValueError):
                        continue
        for key in ("last_alive_ts", "last_alive_w"):
            if isinstance(data.get(key), (int, float)):
                setattr(self, key, float(data[key]))


# ── pump ─────────────────────────────────────────────────────────────────────

@dataclass
class PumpController:
    last_change: float = 0.0
    last_on: float = 0.0
    exercise_until: float = 0.0
    last_cmd: str = ""
    last_cmd_ts: float = 0.0

    def dump(self) -> dict[str, Any]:
        return {"last_change": self.last_change, "last_on": self.last_on}

    def restore(self, data: dict[str, Any] | None) -> None:
        if isinstance(data, dict):
            self.last_change = float(data.get("last_change") or 0.0)
            self.last_on = float(data.get("last_on") or 0.0)

    def note(self, on: bool, now: float) -> None:
        self.last_change = now
        if on:
            self.last_on = now

    def decide(self, now: float, current: bool | None, want: bool | None, reason: str,
               force_on: bool = False, urgent: bool = False) -> tuple[str, str] | None:
        """urgent: switch off without waiting for the minimum run time."""
        if current is None:
            return None
        if current:
            self.last_on = now
        if force_on:
            return None if current else self._attempt("on", reason, now)
        if want is None or want == current:
            return None
        hold = PUMP_MIN_ON_S if current else PUMP_MIN_OFF_S
        if self.last_change and now - self.last_change < hold and not (urgent and current):
            return None
        return self._attempt("on" if want else "off", reason, now)

    def _attempt(self, cmd: str, reason: str, now: float) -> tuple[str, str] | None:
        """A relay that doesn't follow (offline, stuck) gets the same command once a minute, not every tick."""
        if cmd == self.last_cmd and now - self.last_cmd_ts < PUMP_RETRY_S:
            return None
        self.last_cmd, self.last_cmd_ts = cmd, now
        return cmd, reason


# ── controller ───────────────────────────────────────────────────────────────

@dataclass
class ControlInput:
    now: float
    local_hour: float
    t_supply: float | None = None
    t_return: float | None = None    # the radiators' return (optional probe)
    t_top: float | None = None
    t_bottom: float | None = None    # buffer bottom — stands in where the top has no probe (never warmer than it)
    t_boiler: float | None = None
    t_room: float | None = None
    t_out: float | None = None
    pump_on: bool | None = None
    pump_configured: bool = False
    valve_configured: bool = False
    overheat: bool = False           # model alarm "heating_overheat" active
    probe_fault: bool = False        # boiler / buffer probe without a valid reading for ≥ 60 s
    room_licensed: bool = True       # room correction is a PRO feature
    t_dhw: float | None = None
    dhw_pump_on: bool | None = None
    dhw_pump_configured: bool = False
    firing: bool | None = None       # a fire in the boiler (model state ignition … burnout, or an open session)
    weekday: int | None = None       # local day of the week, Monday = 0 (setback periods); None: every day
    fire_start: float | None = None  # when the current fire (the model's session) started
    buffer_pct: float | None = None  # the buffer's charge (heating_model.buffer_state charge_pct)


@dataclass
class DhwPlan:
    want: bool = False
    force: bool = False          # boiler too hot: take heat into the tank (ignores the minimum off time)
    urgent: bool = False         # off now, no minimum run time (the tank would heat the source)
    reason: str = ""
    source_c: float | None = None
    dump: bool = False           # above the normal target (dhw_dump)
    buffer_wait: float | None = None   # held during a fire until the buffer holds this much (dhw_fire_min_pct)


@dataclass
class ControlOutput:
    mode: str
    room_target: float
    night: bool = False              # the night (setback) target is in force
    setback: dict[str, Any] | None = None   # the daytime setback period in force (from, to, temp_c, index)
    supply_target: float | None = None
    curve_c: float | None = None
    room_corr: float = 0.0
    t_out: float | None = None
    t_out_damped: float | None = None
    heating_needed: bool = False
    dump: bool = False
    limiter: bool = False
    valve: ValveCommand | None = None
    pump: tuple[str, str] | None = None
    dhw: DhwPlan = field(default_factory=DhwPlan)
    dhw_pump: tuple[str, str] | None = None
    # why the CH pump is held on by a safety rule ("dump" / "hot" / "probe"), also in "off" where it is not acted on
    pump_forced: str = ""
    buffer_first: str = ""           # "najpierw bufor" holds the house and the hot water back: why, till when
    log: list[str] = field(default_factory=list)
    alarms: list[AlarmSpec] = field(default_factory=list)
    note: str = ""


class HeatingController:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self.valve = ValveController(run_s=cfg["valve_run_s"])
        self.valve_watch = ValveCurrentWatch()
        self.pump = PumpController()
        self.dhw_pump = PumpController()
        self.dhw_charging = False
        self.out_fast = Ema(OUT_FAST_TAU_S)
        self.out_damped = Ema(OUT_DAMPED_TAU_S)
        self.room_i = 0.0
        self._room_ts: float | None = None
        self._phase: str | None = None           # "day" / "night" / "setback:<index>" — logged when it changes
        self._target: float | None = None       # the house target the room memory was built for
        self.needed = False
        self.hot = False
        self.dumping = False
        self.limiting = False
        self.stuck_open = False                  # alarm "heating_valve_stuck_open" active
        self._stuck: tuple[float, float] | None = None    # (since, the supply then) while its conditions hold
        self._stuck_seen: float | None = None
        self._dump_drive_ts: float | None = None
        self.pump_gone = False                   # the valve held open: the CH pump's Shelly is gone during a fire
        self._pump_gone_since: float | None = None   # the pump's relay does not answer since …
        self._hand_prev = False                  # the CH pump was on HAND at the last step
        self._close_after_hand = False           # back on AUTO from HAND: close the valve before regulating
        self._bf_released_for: float | None = None   # "najpierw bufor" let go for the fire that started then
        self._bf_hold = ""                       # … holding back now (the reason), "" when not
        self._invert = cfg["valve_invert"]
        self.mode = cfg["mode"]
        self.last: ControlOutput | None = None

    def configure(self, cfg: dict[str, Any]) -> list[str]:
        log = []
        if cfg["mode"] != self.mode:
            log.append(f"Tryb: {MODES.get(cfg['mode'], cfg['mode'])}")
            self.room_i = 0.0
            self.mode = cfg["mode"]
        if cfg["valve_run_s"] != self.valve.run_s or cfg["valve_invert"] != self._invert:
            self.valve.run_s = cfg["valve_run_s"]
            self._invert = cfg["valve_invert"]
            self.valve.known = False        # actuator changed: find the end stop again
        self.cfg = cfg
        return log

    def dump_state(self) -> dict[str, Any]:
        return {"valve": self.valve.dump(), "valve_watch": self.valve_watch.dump(),
                "pump": self.pump.dump(), "dhw_pump": self.dhw_pump.dump(),
                "room_i": round(self.room_i, 3),
                "out_damped": self.out_damped.value, "out_damped_ts": self.out_damped.ts, "mode": self.mode,
                "run_s": self.valve.run_s, "invert": self._invert, "bf_released_for": self._bf_released_for}

    def restore(self, data: dict[str, Any] | None) -> None:
        if not isinstance(data, dict):
            return
        self.valve.restore(data.get("valve"))
        self.valve_watch.restore(data.get("valve_watch"))
        self.pump.restore(data.get("pump"))
        self.dhw_pump.restore(data.get("dhw_pump"))
        # the actuator the position was estimated with — a restart must not look like a new actuator
        if isinstance(data.get("run_s"), (int, float)) and data["run_s"] > 0:
            self.valve.run_s = float(data["run_s"])
        if isinstance(data.get("invert"), bool):
            self._invert = data["invert"]
        try:
            self.room_i = _clamp(float(data.get("room_i") or 0.0), -ROOM_I_MAX, ROOM_I_MAX)
        except (TypeError, ValueError):
            self.room_i = 0.0
        if data.get("out_damped") is not None:
            self.out_damped.value = float(data["out_damped"])
            self.out_damped.ts = float(data.get("out_damped_ts") or 0.0) or None
        if data.get("mode") in MODES:
            self.mode = data["mode"]
        bf = data.get("bf_released_for")
        self._bf_released_for = float(bf) if isinstance(bf, (int, float)) else None

    # ── one evaluation ──────────────────────────────────────────────────────
    def step(self, inp: ControlInput) -> ControlOutput:
        out = self._step(inp)
        self._apply_locks(inp, out)
        return out

    def _apply_locks(self, inp: ControlInput, out: ControlOutput) -> None:
        """The panel's emergency switches win over everything, safety rules included: a locked
        pump is only ever switched off, a locked valve is not moved. A safety rule that wanted
        a locked element raises an alarm instead. A pump in HAND runs whatever the mode wants."""
        locks = self.cfg.get("lockout") or {}
        acting = self.cfg["mode"] != "off"
        blocked: list[str] = []
        if locks.get("pump") and inp.pump_configured:
            if acting and out.pump_forced:
                blocked.append("pompa CO")
            out.pump = ("off", LOCK_REASON) if inp.pump_on is True else None
        if locks.get("dhw_pump") and inp.dhw_pump_configured:
            if acting and out.dhw.force and out.dhw.want:
                blocked.append("pompa CWU")
            out.dhw_pump = ("off", LOCK_REASON) if inp.dhw_pump_on is True else None
        if locks.get("valve") and inp.valve_configured:
            if acting and (self.dumping or self.limiting or self.pump_gone):
                blocked.append("zawór")
            out.valve = None
        hand = self.cfg.get("force_on") or {}
        if hand.get("pump") and inp.pump_configured and not locks.get("pump"):
            out.pump = ("on", HAND_REASON) if inp.pump_on is False else None
        if hand.get("dhw_pump") and inp.dhw_pump_configured and not locks.get("dhw_pump"):
            out.dhw_pump = ("on", HAND_REASON) if inp.dhw_pump_on is False else None
        if blocked:
            why = (self._hot_why if self.hot else
                   "brak odczytu sondy kotła lub bufora" if inp.probe_fault else "ogranicznik zasilania")
            out.alarms.append(AlarmSpec(
                "heating_lock_blocks_safety", "critical" if self.hot else "warning",
                "Wyłącznik awaryjny blokuje zabezpieczenie",
                f"Zabezpieczenie ({why}) chce włączyć: {', '.join(blocked)}, ale wyłącznik awaryjny w panelu to blokuje.",
                "Gdy instalacja ma wodę, odblokuj w panelu: Sterowanie → Wyłączniki awaryjne."))

    @property
    def _hot_why(self) -> str:
        """What made the heat dump: the buffer's top (dump_top_c) or the boiler."""
        return "bufor pełny" if self.cfg.get("dump_top_c") is not None else "kocioł gorący"

    def _step(self, inp: ControlInput) -> ControlOutput:
        cfg, now = self.cfg, inp.now
        mode = cfg["mode"]
        room_target, phase, sb = target_phase(cfg, inp.local_hour, inp.weekday)
        night = phase == "night"
        out = ControlOutput(mode=mode, room_target=room_target, night=night,
                            setback=None if sb is None else {"index": sb["index"], "from": sb["from"],
                                                             "to": sb["to"], "temp_c": sb["temp_c"]})
        key = f"setback:{sb['index']}" if sb is not None else phase
        if self._phase is not None and key != self._phase and mode == "auto":
            if night:
                out.log.append(f"🌙 Noc: zadana w domu {room_target:.1f} °C (do {cfg['night_to']}:00)")
            elif sb is not None:
                out.log.append(f"🏠 Obniżenie {sb['from']}–{sb['to']}: zadana w domu {room_target:.1f} °C "
                               f"(do {sb['to']}:00)")
            else:
                out.log.append(f"☀️ Dzień: zadana w domu {room_target:.1f} °C")
        self._phase = key
        out.t_out = self.out_fast.add(inp.t_out, now)
        out.t_out_damped = self.out_damped.add(inp.t_out, now)

        # heating needed: cold enough outside, heat in the buffer, the room not overheated
        limit = cfg["heating_limit_c"]
        damped = out.t_out_damped
        cold = damped is None or damped < (limit + 1.0 if self.needed else limit)
        buffer_ok = inp.t_top is None or inp.t_top >= room_target + 5.0
        hyst = cfg.get("room_hyst_k")
        if hyst is None:
            room_ok = inp.t_room is None or inp.t_room < room_target + (ROOM_OFF_K if self.needed else ROOM_ON_K)
        elif self.needed:               # the band around the target: stop at its top edge …
            room_ok = inp.t_room is None or inp.t_room < room_target + hyst / 2.0 - ROOM_EPS_K
        else:                           # … start AT its bottom edge (0.2 at 24: from 23.9, the sensor's 0.1 K steps)
            room_ok = inp.t_room is None or inp.t_room <= room_target - hyst / 2.0 + ROOM_EPS_K
        self.needed = cold and buffer_ok and room_ok
        out.heating_needed = self.needed and mode == "auto"
        out.buffer_first = self._buffer_first(inp, room_target, out)

        # supply target: curve + room correction, never above what the buffer can give
        t_out = out.t_out if out.t_out is not None else 0.0
        if out.t_out is None:
            out.note = "brak temperatury zewnętrznej — krzywa liczona dla 0 °C"
        out.curve_c = round(curve_target(cfg, t_out, room_target), 1)
        corr = 0.0
        flowing = inp.pump_on is True or not inp.pump_configured
        # a new target (set by hand, or day ↔ night) starts the room memory afresh: what was learnt for the
        # old one would push the wrong way (a warm night target left +4 K in a house that is already warm)
        if self._target is not None and abs(room_target - self._target) >= 0.05:
            self.room_i = 0.0
        self._target = room_target
        if (mode == "auto" and cfg["room_correction"] and inp.room_licensed and inp.t_room is not None
                and cfg["room_gain"] > 0):
            err = room_target - inp.t_room
            if self._room_ts is not None:
                dt = min(max(now - self._room_ts, 0.0), 600.0)
                step = cfg["room_gain"] * err * dt / ROOM_I_TAU_S
                wrong = self.room_i * err < 0 and abs(err) >= ROOM_I_WRONG_K   # memory against the house
                if wrong:
                    step *= ROOM_I_UNWIND
                if flowing and self.needed:
                    self.room_i = _clamp(self.room_i + step, -ROOM_I_MAX, ROOM_I_MAX)
                elif wrong:
                    # not heating now, but the memory would still push the wrong way when heating resumes:
                    # let it fade, never past zero
                    i = self.room_i + step
                    self.room_i = max(i, 0.0) if self.room_i > 0 else min(i, 0.0)
            self._room_ts = now
            corr = _clamp(cfg["room_gain"] * err + self.room_i, -ROOM_CORR_MAX, ROOM_CORR_MAX)
        else:
            self._room_ts = None
        out.room_corr = round(corr, 2)
        target = _clamp(out.curve_c + corr, cfg["supply_min_c"], cfg["supply_max_c"])
        if inp.t_top is not None:
            target = min(target, max(inp.t_top - 2.0, cfg["supply_min_c"]))
        out.supply_target = round(target, 1)

        # safety states (computed in every mode, acted on in all but "off"). "Hot" is a superset of the
        # Shelly guard's rule (heating_shelly.guard_config: boiler ≥ alarm − 2, buffer top ≥ full + 4 — or, with
        # dump_top_c, a fire and the top ≥ dump_top_c — the script, not knowing the fire, may start earlier, never
        # later; released 3 K lower), so Home Assistant never works against the script on the pump's Shelly.
        # Without a top probe the bottom stands in: it is never warmer than the top, so it can only
        # trigger later than the top would — never a false alarm.
        tb = inp.t_boiler
        tt = inp.t_top if inp.t_top is not None else inp.t_bottom
        dump_top = cfg.get("dump_top_c")
        if dump_top is not None:
            # by the buffer: a fire in the boiler and the top of the buffer this hot — the heat has nowhere to go. The
            # boiler's temperature starts no dump (a strap-on probe reads low while firing, so "boiler ≥ alarm − 2"
            # dumped at the boiler's normal working temperature — bobrek 24.11.2026); its overheat alarm still
            # notifies, and the boiler's own thermal safety valve and thermostat act without power. Without a fire a
            # hot buffer stays hot (nothing adds heat); a fire the module can't judge (no boiler reading) counts as one.
            burning = inp.firing is not False
            hot_now = burning and tt is not None and tt >= dump_top
            if self.hot and not hot_now:
                hot_now = burning and tt is not None and tt >= dump_top - 3.0
        else:
            boiler_hot = cfg["alarm_c"] - 2.0
            buffer_hot = min(cfg["buffer_full_c"] + 4.0, 95.0)
            pair = tb is not None and tt is not None and tb >= cfg["warn_c"] and tt >= cfg["buffer_full_c"]
            hot_now = (inp.overheat or pair or (tb is not None and tb >= boiler_hot)
                       or (tt is not None and tt >= buffer_hot))
            if self.hot and not hot_now:
                hot_now = ((tb is not None and tb >= boiler_hot - 3.0) or (tt is not None and tt >= buffer_hot - 3.0)
                           or (tb is not None and tt is not None and tb >= cfg["warn_c"] - 3.0
                               and tt >= cfg["buffer_full_c"] - 3.0))
        dump_now = bool(cfg["safety_dump"]) and hot_now
        if hot_now != self.hot and mode != "off":
            by_buffer = dump_top is not None
            out.log.append((("⚠️ Zrzut ciepła do domu: zawór otwarty, pompa CO włączona"
                             + (f" — kocioł pali się, góra bufora {tt:.1f} °C" if by_buffer and tt is not None else ""))
                            if dump_now else f"⚠️ {self._hot_why.capitalize()} — pompa CO wymuszona") if hot_now
                           else ("Bufor poniżej progu albo kocioł wygasł" if by_buffer else "Kocioł poniżej progów")
                           + " — koniec wymuszenia pompy" + (" i zrzutu ciepła" if self.dumping else ""))
        self.hot = hot_now
        if not dump_now:
            self._dump_drive_ts = None
        self.dumping = dump_now
        self._watch_pump_gone(inp, out, tt)
        lim_now = inp.t_supply is not None and (
            inp.t_supply > cfg["supply_max_c"] + 3.0 or (self.limiting and inp.t_supply > cfg["supply_max_c"] + 1.0))
        lim_now = lim_now and not (dump_now or self.pump_gone)
        if lim_now != self.limiting and mode != "off":
            out.log.append(f"Ogranicznik: zasilanie {inp.t_supply:.1f} °C > {cfg['supply_max_c']:.0f} °C — zamykam zawór"
                           if lim_now else "Ogranicznik zasilania zwolniony")
        self.limiting = lim_now
        out.dump, out.limiter = self.dumping, self.limiting
        if self.limiting:
            out.alarms.append(AlarmSpec(
                "heating_supply_hot", "warning", f"Zasilanie CO za gorące: {inp.t_supply:.0f} °C",
                f"Zasilanie {inp.t_supply:.1f} °C przy maksimum {cfg['supply_max_c']:.0f} °C.",
                "Automatyka przymyka zawór. Sprawdź siłownik (kierunek, sprzęgło) i tryb ręczny zaworu.",
                hold_s=60))

        out.dhw = self._dhw_plan(inp)
        if inp.pump_configured:
            out.pump_forced = ("dump" if self.dumping else "hot") if self.hot else ("probe" if inp.probe_fault else "")

        if mode == "off":
            self.last = out
            return out

        # safety actions — they may only take heat away from the boiler
        force_pump = self.hot or inp.probe_fault
        pump_reason = (f"zrzut ciepła — {self._hot_why}" if self.dumping else f"{self._hot_why} — odbiór ciepła"
                       if self.hot else "brak odczytu sondy kotła/bufora")
        if inp.valve_configured:
            if self.dumping:
                # a full run regardless of the estimate (it may be wrong), again every few minutes,
                # pre-empting a running close (homing, summer)
                due = self._dump_drive_ts is None or now - self._dump_drive_ts >= DUMP_REDRIVE_S
                if due and now >= self.valve.retry_at:
                    out.valve = ValveCommand("open", round(self.valve.run_s + OVERRUN_S, 1),
                                             f"zrzut ciepła — {self._hot_why}", "safety")
                    self._dump_drive_ts = now
            elif self.pump_gone:
                # the full way whatever the estimate says, once; again only when the actuator did not take it
                out.valve = self.valve.force("open", "Shelly pompy CO nie odpowiada, a w kotle się pali", now,
                                             self.valve.run_s + OVERRUN_S)
            elif self.limiting:
                out.valve = self.valve.force("close", "ogranicznik temperatury zasilania", now, MAX_PULSE_S)
        if inp.pump_configured and force_pump:
            out.pump = self.pump.decide(now, inp.pump_on, True, pump_reason, force_on=True)
        if inp.dhw_pump_configured and out.dhw.force:
            out.dhw_pump = self.dhw_pump.decide(now, inp.dhw_pump_on, True, out.dhw.reason, force_on=True)

        # the CH pump on HAND: the valve to HAND_VALVE_PCT and held there; leaving HAND: closed first (auto / summer)
        hand_pump = bool((cfg.get("force_on") or {}).get("pump")) and not (cfg.get("lockout") or {}).get("pump")
        if self._hand_prev and not hand_pump:
            self._close_after_hand = True
        if hand_pump:
            self._close_after_hand = False
        self._hand_prev = hand_pump
        valve_free = (inp.valve_configured and out.valve is None
                      and not (self.dumping or self.limiting or self.pump_gone))
        if valve_free and mode in ("auto", "summer") and (hand_pump or self._close_after_hand):
            if hand_pump:
                out.valve = self._valve_to(HAND_VALVE_PCT, now, f"pompa CO na RĘKA — zawór na {HAND_VALVE_PCT:.0f} %")
            else:
                out.valve = self._valve_to(0.0, now, "pompa CO z RĘKA na AUTO — zawór zamknięty, dalej reguluje moduł")
                if out.valve is None and self.valve.known and self.valve.at_end("close") and now >= self.valve.busy_until:
                    self._close_after_hand = False

        if mode == "manual":
            self._close_after_hand = False       # by hand anyway
            self.last = out
            return out

        if inp.dhw_pump_configured and not out.dhw.force:
            out.dhw_pump = self._dhw_auto(inp, out.dhw)

        if mode == "summer":
            if inp.pump_configured and not force_pump:
                if self.pump.exercise_until and now >= self.pump.exercise_until:
                    self.pump.exercise_until = 0.0
                    if inp.pump_on:
                        out.pump = ("off", "koniec przepłukania pompy")
                elif inp.pump_on is False and now - self.pump.last_on > EXERCISE_EVERY_S:
                    out.pump = self.pump._attempt("on", "przepłukanie pompy (raz w tygodniu, latem)", now)
                    if out.pump:
                        self.pump.exercise_until = now + EXERCISE_S
                elif not self.pump.exercise_until:
                    out.pump = self.pump.decide(now, inp.pump_on, False, "lato — bez grzania domu")
            if valve_free and not (hand_pump or self._close_after_hand) and out.valve is None:
                if not self.valve.known:
                    ready = now >= self.valve.busy_until and now >= self.valve.retry_at
                    out.valve = self.valve.home() if ready else None
                elif not self.valve.at_end("close"):
                    out.valve = self.valve.force("close", "lato — zawór zamknięty", now)
                    if out.valve:
                        out.valve.kind = "auto"
            self.last = out
            return out

        # auto
        if inp.pump_configured and not force_pump:
            out.pump = self.pump.decide(now, inp.pump_on, self.needed and not self._bf_hold,
                                        self._bf_hold or self._pump_reason(inp, room_target))
        if valve_free and not (hand_pump or self._close_after_hand) and out.valve is None:
            if self.needed and flowing:
                out.valve = self.valve.step(now, out.supply_target, inp.t_supply)
            elif not self.valve.known and now >= self.valve.busy_until and now >= self.valve.retry_at:
                out.valve = self.valve.home()
            elif (inp.pump_configured and inp.pump_on is False and now - self.pump.last_on >= VALVE_PARK_AFTER_S
                  and not self.valve.at_end("close")):
                # A standing pump with an open valve still lets the buffer's hot water rise into the radiators by
                # gravity (bobrek, night 21–22.11.2026: ~17 kWh without the pump, the night setback lost). Closed,
                # the valve also opens step by step when heating resumes instead of sending the buffer's top
                # straight to cold radiators.
                out.valve = self.valve.force("close", "pompa CO stoi — zawór zamknięty (bez przepływu grawitacyjnego)", now)
                if out.valve:
                    out.valve.kind = "park"        # logged once, an ordinary retry if the actuator doesn't follow
        self._stuck_open(inp, out, now, hand_pump)
        self.last = out
        return out

    def _watch_pump_gone(self, inp: ControlInput, out: ControlOutput, t_buffer: float | None) -> None:
        """The CH pump's relay and the buffer's readings gone for PUMP_GONE_OPEN_S while a fire burns: the valve is
        held open until they are back (self.pump_gone). Only with a known fire — without one an open valve would
        just let the buffer's heat rise into the house. A readable buffer is judged by the heat dump's own rule."""
        now = inp.now
        if not inp.pump_configured or inp.pump_on is not None:
            self._pump_gone_since = None
        elif self._pump_gone_since is None:
            self._pump_gone_since = now
        gone = (self._pump_gone_since is not None and now - self._pump_gone_since >= PUMP_GONE_OPEN_S
                and inp.probe_fault and t_buffer is None and inp.firing is True
                and inp.valve_configured and bool(self.cfg["safety_dump"]))
        if gone != self.pump_gone and self.cfg["mode"] != "off" and not (self.cfg.get("lockout") or {}).get("valve"):
            out.log.append("⚠️ Shelly pompy CO nie odpowiada, a w kotle się pali — otwieram zawór, żeby ciepło "
                           "z bufora mogło iść do grzejników" if gone else
                           "Shelly pompy CO znów odpowiada albo palenie się skończyło — koniec awaryjnego otwarcia zaworu")
        self.pump_gone = gone

    def _stuck_open(self, inp: ControlInput, out: ControlOutput, now: float, hand_pump: bool) -> None:
        """Auto mode: the valve closed by the estimate, the CH pump running, and the supply STUCK_OPEN_K over its
        target for STUCK_OPEN_HOLD_S — closed, the valve lets no buffer water through and the supply would cool
        to the radiators' return; it doesn't, so the valve stands open (or the estimate is wrong). A supply still
        falling is the pipes' content after a lower target: the clock starts again. With a return probe the sign
        is exact and the target is not needed: closed, the valve sends the return back, so supply = return —
        STUCK_OPEN_RET_K over the return is buffer water coming in (and a warm circuit equal to its return is
        closed indeed, however far over its target)."""
        if self._stuck_seen is not None and now - self._stuck_seen > STUCK_OPEN_GAP_S:
            self._stuck, self.stuck_open = None, False
        self._stuck_seen = now
        v, t, target, ret = self.valve, inp.t_supply, out.supply_target, inp.t_return
        hyst = STUCK_OPEN_HYST_K if self.stuck_open else 0.0
        if ret is not None:
            hot = t is not None and t >= ret + STUCK_OPEN_RET_K - hyst
        else:
            hot = t is not None and target is not None and t >= target + STUCK_OPEN_K - hyst
        holds = (inp.valve_configured and v.known and v.position <= 1.0 and now >= v.busy_until
                 and inp.pump_on is True and not (self.dumping or hand_pump or self._close_after_hand)
                 and not (self.cfg.get("lockout") or {}).get("valve") and hot)
        if not holds:
            self._stuck, self.stuck_open = None, False
            return
        if self._stuck is None or t < self._stuck[1] - STUCK_OPEN_COOL_K:
            self._stuck = (now, t)
        self.stuck_open = self.stuck_open or now - self._stuck[0] >= STUCK_OPEN_HOLD_S
        if self.stuck_open:
            mins = f"od ponad {STUCK_OPEN_HOLD_S / 60:.0f} min"
            if ret is not None:
                seen = (f"zasilanie ma {t:.1f} °C, a powrót z domu {ret:.1f} °C (o {t - ret:.0f} K więcej, {mins}). "
                        "Zamknięty zawór kieruje na zasilanie sam powrót, więc obie temperatury powinny być równe")
            else:
                seen = (f"zasilanie ma {t:.1f} °C przy zadanych {target:.1f} °C (o {t - target:.0f} K za ciepło, "
                        f"{mins}). Zamknięty zawór nie przepuszcza wody z bufora, więc zasilanie powinno spadać")
            out.alarms.append(AlarmSpec(
                "heating_valve_stuck_open", "warning", "Zasilanie za gorące przy zamkniętym zaworze",
                f"Według modułu zawór mieszający jest zamknięty, a przy pracującej pompie CO {seen}: zawór stoi "
                "otwarty albo moduł źle zna jego położenie.",
                "Sprawdź na skali zaworu, czy jest zamknięty od strony bufora. Puść kalibrację zaworu („Kalibruj "
                "zawór”) i zobacz, czy siłownik pobiera prąd i czy zasilanie spada. Jeśli siłownik nie działa, "
                "sprawdź jego zasilanie i pokrętło trybu ręcznego, a do naprawy przymknij zawór ręcznie."))

    # ── hot-water charging pump ─────────────────────────────────────────────
    def _dhw_plan(self, inp: ControlInput) -> DhwPlan:
        """What the hot-water pump should do (computed in every mode, acted on in all but "off").
        dhw_fire_only: without a fire in the boiler the tank is not charged at all — the heat stays in the buffer
        for the house (a 500 L tank lasts a day or two; bobrek 22.11.2026: the 05–06 window took ~20 kWh out of a
        cooling buffer just before lighting). The hot-boiler dump (force) is safety and is never held back."""
        charging = self.dhw_charging or inp.dhw_pump_on is True      # as the last tick left it
        plan = self._dhw_rule(inp)
        if self._bf_hold and not plan.force:
            self.dhw_charging = False
            return DhwPlan(source_c=plan.source_c, reason=self._bf_hold)
        wait = self._dhw_fire_wait(inp, charging)
        if wait is not None and plan.want and not plan.force:
            if self._dhw_fire_cold(inp, charging):
                plan.reason += " — CWU zimna, bez czekania na bufor"
                return plan
            self.dhw_charging = False
            return DhwPlan(source_c=plan.source_c, buffer_wait=wait,
                           reason=f"przy paleniu CWU czeka, aż bufor naładuje się do {wait:.0f} % "
                                  f"(teraz {inp.buffer_pct:.0f} %)")
        if self.cfg.get("dhw_fire_only") and not inp.firing and not plan.force:
            self.dhw_charging = False
            why = "stan kotła nieznany" if inp.firing is None else "w kotle się nie pali"
            return DhwPlan(urgent=True, source_c=plan.source_c,
                           reason=f"CWU ładowana tylko przy paleniu — {why}")
        return plan

    def _dhw_fire_wait(self, inp: ControlInput, charging: bool) -> float | None:
        """dhw_fire_min_pct: while a fire burns, the tank waits until the buffer holds that much — the boiler's heat
        goes into the buffer first and the tank takes it once the buffer is nearly full (bobrek 9.12.2026: the tank
        charged from a 30 % buffer during the fire). A charge that runs goes on down to dhw_fire_stop_pct, without
        it DHW_FIRE_HYST_PCT below (bobrek 17.12.2026: from 95 % the charge ended at 90 % after 5–10 min, the tank
        barely warmer). No hold without a fire, with the fire unknown or without a buffer reading. Returns the
        threshold while the tank waits, else None."""
        lim = self.cfg.get("dhw_fire_min_pct")
        if not lim or inp.firing is not True or inp.buffer_pct is None:
            return None
        need = (self.cfg.get("dhw_fire_stop_pct") or lim - DHW_FIRE_HYST_PCT) if charging else lim
        return None if inp.buffer_pct >= need else float(lim)

    def _dhw_fire_cold(self, inp: ControlInput, charging: bool) -> bool:
        """dhw_fire_cold_c: a tank colder than that charges during a fire without waiting for the buffer (bobrek
        14.12.2026: the tank at 30 °C, the fire never took the buffer past 91 %) — a charge that runs goes on
        DHW_FIRE_COLD_HYST_K past it, then the buffer decides again."""
        cold = self.cfg.get("dhw_fire_cold_c")
        if not cold or inp.t_dhw is None:
            return False
        return inp.t_dhw < cold + (DHW_FIRE_COLD_HYST_K if charging else 0.0)

    def _dhw_rule(self, inp: ControlInput) -> DhwPlan:
        cfg = self.cfg
        boiler = cfg["dhw_source"] == "boiler_out"
        src_name = "kocioł" if boiler else "bufor"
        t_src = inp.t_boiler if boiler else inp.t_top
        if not boiler and t_src is None and inp.t_bottom is not None:
            # no top probe: the bottom is the coolest water in the buffer — charging starts a little later,
            # but never with water colder than the tank
            t_src, src_name = inp.t_bottom, "bufor (dół)"
        t_dhw = inp.t_dhw
        plan = DhwPlan(source_c=t_src)
        if t_dhw is None and t_src is not None and self.hot and cfg["dhw_dump"]:
            return self._dhw_blind_dump(plan, t_src, src_name)
        if cfg["dhw_mode"] == "schedule":
            return self._dhw_by_clock(inp, plan, t_src, src_name, boiler)
        if t_src is None or t_dhw is None:
            self.dhw_charging = False
            plan.urgent = True
            plan.reason = f"brak odczytu sondy {'CWU' if t_dhw is None else 'kotła' if boiler else 'bufora'}"
            return plan
        diff = t_src - t_dhw
        target, cap = cfg["dhw_target_c"], cfg["dhw_max_c"]
        if t_dhw >= cap:
            self.dhw_charging = False
            plan.urgent = True
            plan.reason = f"CWU {t_dhw:.0f} °C — górny limit {cap:.0f} °C"
            return plan
        if diff < 0:
            self.dhw_charging = False
            plan.urgent = True
            plan.reason = f"{src_name} ({t_src:.0f} °C) chłodniejszy niż CWU ({t_dhw:.0f} °C)"
            return plan
        limit = cap if cfg["dhw_dump"] else target
        if self.hot and diff >= cfg["dhw_off_diff_k"] and t_dhw < limit:
            # taking heat away from a hot boiler — the tank is a heat sink up to its limit
            self.dhw_charging = True
            plan.want = plan.force = True
            plan.dump = t_dhw >= target
            plan.reason = (f"zrzut ciepła do CWU — {self._hot_why}" if cfg["dhw_dump"]
                           else f"{self._hot_why} — CWU dogrzewana do zadanej")
            return plan
        # a pump that already runs (after a restart, by hand) is judged as charging: no gap down to the hysteresis
        charging = self.dhw_charging or inp.dhw_pump_on is True
        if charging:
            keep = diff >= cfg["dhw_off_diff_k"] and t_dhw < target
        else:
            keep = diff >= cfg["dhw_on_diff_k"] and t_dhw <= target - cfg["dhw_hyst_k"]
        self.dhw_charging = keep
        plan.want = keep
        if keep:
            plan.reason = f"ładowanie CWU: {src_name} {t_src:.0f} °C, CWU {t_dhw:.0f} °C → {target:.0f} °C"
        elif t_dhw >= target or (not charging and t_dhw > target - cfg["dhw_hyst_k"]):
            plan.reason = (f"CWU naładowana ({t_dhw:.0f} °C)" if t_dhw >= target
                           else f"CWU {t_dhw:.0f} °C — ładowanie od {target - cfg['dhw_hyst_k']:.0f} °C")
        else:
            need = t_dhw + (cfg["dhw_off_diff_k"] if charging else cfg["dhw_on_diff_k"])
            plan.reason = f"{src_name} za chłodny ({t_src:.0f} °C, potrzeba ≥ {need:.0f} °C)"
        return plan

    def _dhw_blind_dump(self, plan: DhwPlan, t_src: float, src_name: str) -> DhwPlan:
        """A hot boiler, no tank probe, dhw_dump on: the tank takes the surplus at any hour. It cannot get hotter
        than the source and the charge ends with the boiler's hot state; dhw_max_c cannot be held without the
        probe — the thermostatic mixer on the hot-water outlet is the limit (which dhw_dump asks for anyway)."""
        self.dhw_charging = True
        plan.want = plan.force = plan.dump = True
        plan.reason = f"zrzut ciepła do CWU — {self._hot_why} ({src_name} {t_src:.0f} °C, bez sondy CWU)"
        return plan

    def _dhw_by_clock(self, inp: ControlInput, plan: DhwPlan, t_src: float | None, src_name: str,
                      boiler: bool) -> DhwPlan:
        """Charging by the clock, for a tank without a (working) probe: only inside the hour windows and
        only while the source is clearly warmer than the target — so the coil never cools the tank. With a
        tank probe it also stops at the target, at the upper limit and when the source gets cooler."""
        cfg = self.cfg
        wins = dhw_windows(cfg)
        hours = ", ".join(f"{a}–{b}" for a, b in wins) or "brak okien"
        t_dhw, target, cap = inp.t_dhw, cfg["dhw_target_c"], cfg["dhw_max_c"]
        if t_src is None:
            self.dhw_charging = False
            plan.urgent = True
            plan.reason = f"brak odczytu sondy {'kotła' if boiler else 'bufora'}"
            return plan
        if t_dhw is not None and t_dhw >= cap:
            self.dhw_charging = False
            plan.urgent = True
            plan.reason = f"CWU {t_dhw:.0f} °C — górny limit {cap:.0f} °C"
            return plan
        if t_dhw is not None and t_src < t_dhw:
            self.dhw_charging = False
            plan.urgent = True
            plan.reason = f"{src_name} ({t_src:.0f} °C) chłodniejszy niż CWU ({t_dhw:.0f} °C)"
            return plan
        limit = cap if cfg["dhw_dump"] else target
        if self.hot and t_dhw is not None and t_src - t_dhw >= cfg["dhw_off_diff_k"] and t_dhw < limit:
            # a hot boiler needs the tank as a heat sink at any hour — but only where the tank's probe can stop it
            self.dhw_charging = True
            plan.want = plan.force = True
            plan.dump = t_dhw >= target
            plan.reason = (f"zrzut ciepła do CWU — {self._hot_why}" if cfg["dhw_dump"]
                           else f"{self._hot_why} — CWU dogrzewana do zadanej")
            return plan
        if not any(in_hours(a, b, inp.local_hour) for a, b in wins):
            self.dhw_charging = False
            plan.reason = f"CWU według godzin ({hours}) — poza oknem ładowania"
            return plan
        charging = self.dhw_charging or inp.dhw_pump_on is True
        diff = cfg["dhw_off_diff_k"] if charging else cfg["dhw_on_diff_k"]
        need = (target if t_dhw is None else t_dhw) + diff
        keep = t_src >= need and (t_dhw is None or t_dhw < target)
        self.dhw_charging = keep
        plan.want = keep
        if keep:
            plan.reason = f"ładowanie CWU według godzin ({hours}): {src_name} {t_src:.0f} °C"
        elif t_dhw is not None and t_dhw >= target:
            plan.reason = f"CWU naładowana ({t_dhw:.0f} °C)"
        else:
            plan.reason = f"{src_name} za chłodny na ładowanie CWU ({t_src:.0f} °C, potrzeba ≥ {need:.0f} °C)"
        return plan

    def _dhw_auto(self, inp: ControlInput, plan: DhwPlan) -> tuple[str, str] | None:
        """"auto" / "summer": charging by the plan, plus a short weekly run against seizing."""
        p, now = self.dhw_pump, inp.now
        if inp.dhw_pump_on is None:
            return None
        if not p.last_on:
            p.last_on = now          # count the idle week from the first reading, not from 1970
        if p.exercise_until:
            if now < p.exercise_until and not plan.want:
                return None
            p.exercise_until = 0.0
            if inp.dhw_pump_on and not plan.want:
                return "off", "koniec przepłukania pompy CWU"
        if not plan.want and inp.dhw_pump_on is False and now - p.last_on > EXERCISE_EVERY_S:
            cmd = p._attempt("on", "przepłukanie pompy CWU (raz w tygodniu)", now)
            if cmd:
                p.exercise_until = now + DHW_EXERCISE_S
            return cmd
        return p.decide(now, inp.dhw_pump_on, plan.want, plan.reason, urgent=plan.urgent)

    def _buffer_first(self, inp: ControlInput, room_target: float, out: ControlOutput) -> str:
        """"Najpierw bufor" (buffer_first, mode Auto): from the lighting the house (CH pump) and the hot water wait
        until the buffer's bottom reaches buffer_first_c — the boiler loads only the buffer and gets a warm return
        sooner. Let go for the rest of the fire once the bottom is that warm, after buffer_first_max_h from the
        lighting, when the house falls BUFFER_FIRST_ROOM_K below its target, or without a buffer reading; never
        while the fire is unknown. Safety (heat dump, a probe fault, a hot-boiler charge of the tank) is not held
        back — it runs before this rule. Returns the hold reason, "" when nothing is held."""
        cfg, now = self.cfg, inp.now
        if inp.firing is not True:
            self._bf_released_for = None         # the next fire starts held again
            self._bf_hold = ""
            return ""
        start = inp.fire_start if inp.fire_start is not None else now
        if not cfg.get("buffer_first") or cfg["mode"] != "auto" or self._bf_released_for == start:
            self._bf_hold = ""
            return ""
        bottom = inp.t_bottom is not None
        t = inp.t_bottom if bottom else inp.t_top
        probe = "dół bufora" if bottom else "góra bufora"
        limit, max_h = cfg["buffer_first_c"], cfg["buffer_first_max_h"]
        why = ""
        if t is None:
            why = "brak odczytu bufora"
        elif t >= limit:
            why = f"{probe} {t:.0f} °C"
        elif now - start >= max_h * 3600.0:
            why = f"minęło {max_h:g} h od rozpalenia".replace(".", ",")
        elif inp.t_room is not None and inp.t_room <= room_target - BUFFER_FIRST_ROOM_K:
            why = f"w domu {inp.t_room:.1f} °C, zadana {room_target:.1f} °C".replace(".", ",")
        if why:
            self._bf_released_for = start
            if self._bf_hold:
                out.log.append(f"🔓 Najpierw bufor: dom i CWU dostają ciepło — {why}")
            self._bf_hold = ""
            return ""
        hold = (f"najpierw bufor — dom i CWU czekają, aż {probe} dojdzie do {limit:.0f} °C "
                f"(teraz {t:.0f} °C; najdłużej {max_h:g} h od rozpalenia)").replace(".", ",")
        if not self._bf_hold:
            out.log.append(f"🔒 Najpierw bufor: dom i CWU czekają, aż {probe} dojdzie do {limit:.0f} °C "
                           f"(teraz {t:.0f} °C)")
        self._bf_hold = hold
        return hold

    def _pump_reason(self, inp: ControlInput, room_target: float) -> str:
        if self.needed:
            return "jest zapotrzebowanie na ciepło"
        damped = self.out_damped.value
        if damped is not None and damped >= self.cfg["heating_limit_c"]:
            return f"ciepło na zewnątrz (średnio {damped:.1f} °C)"
        if inp.t_top is not None and inp.t_top < room_target + 5.0:
            return f"bufor za zimny ({inp.t_top:.0f} °C)"
        if inp.t_room is not None:
            return f"w domu ciepło ({inp.t_room:.1f} °C)"
        return "brak zapotrzebowania"

    def _valve_to(self, target: float, now: float, reason: str) -> ValveCommand | None:
        """The module drives the valve to a fixed opening (the CH pump on HAND, or closing after it)."""
        cmd = self.manual_valve_to(target, now)
        if cmd is not None and cmd.kind != "home":
            cmd.kind, cmd.reason = "auto", reason
        return cmd

    def manual_valve(self, direction: str, seconds: float, now: float) -> ValveCommand | None:
        if now < self.valve.busy_until:
            return None
        return ValveCommand(direction, round(_clamp(seconds, 1.0, self.valve.run_s + OVERRUN_S), 1),
                            "ręcznie z panelu", "manual")

    def manual_valve_to(self, target: float, now: float) -> ValveCommand | None:
        """Manual mode: drive the valve to target % open, timed from the position estimate. 0 % and 100 % get
        the overrun, so the estimate is re-anchored in the end stop; an unknown position is homed first.
        None: still moving, or already there (within 1 %)."""
        v = self.valve
        if now < v.busy_until:
            return None
        if not v.known:
            return v.home()
        target = _clamp(float(target), 0.0, 100.0)
        if target <= 0.0 or target >= 100.0:
            direction = "close" if target <= 0.0 else "open"
            if v.at_end(direction):
                return None
            room = v.position if direction == "close" else 100.0 - v.position
            seconds = room / 100.0 * v.run_s + OVERRUN_S
        else:
            delta = target - v.position
            if abs(delta) < 1.0:
                return None
            direction = "open" if delta > 0 else "close"
            seconds = abs(delta) / 100.0 * v.run_s
        return ValveCommand(direction, round(_clamp(seconds, 1.0, v.run_s + OVERRUN_S), 1),
                            f"ręcznie z panelu — na {target:.0f} %", "manual")
