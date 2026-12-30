"""The valve's position while the actuator moves, and after a stop half-way (bobrek 30.12.2026).

The move is booked at its start, so the panel showed the destination at once, and a move stopped half-way kept it:
stopped after 104 s of a 142 s close, the panel said 0 % while the actuator stood at about 18 %.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import pytest

_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "smartinghome"
_pkg = types.ModuleType("smartinghome_pure")
_pkg.__path__ = [str(_DIR)]
sys.modules.setdefault("smartinghome_pure", _pkg)
hm = importlib.import_module("smartinghome_pure.heating_model")
hc = importlib.import_module("smartinghome_pure.heating_control")

T0 = 1000.0


def _ctrl(position=0.0, known=True):
    ctrl = hc.HeatingController(hm.normalize({"enabled": True, "mode": "manual", "valve_run_s": 127}))
    ctrl.valve.known, ctrl.valve.position = known, position
    return ctrl


def test_the_position_follows_the_move():
    v = _ctrl(0.0).valve
    v.apply(hc.ValveCommand("open", 63.5, "test", "manual"), T0)
    assert v.position == pytest.approx(50.0)                 # what the regulation counts with: the destination
    assert v.moving(T0 + 1) == "open"
    assert v.position_at(T0) == pytest.approx(0.0)
    assert v.position_at(T0 + 31.75) == pytest.approx(25.0)
    assert v.position_at(T0 + 63.5) == pytest.approx(50.0)
    assert v.position_at(T0 + 600) == pytest.approx(50.0)
    assert v.moving(T0 + 64) == ""


def test_the_overrun_stays_at_the_end():
    ctrl = _ctrl(100.0)
    ctrl.valve.apply(ctrl.manual_valve_to(0, T0), T0)         # 127 s + 15 s of overrun
    assert ctrl.valve.position_at(T0 + 63.5) == pytest.approx(50.0)
    assert ctrl.valve.position_at(T0 + 135) == 0.0


def test_a_calibration_is_followed_too():
    v = _ctrl(43.0).valve
    v.apply(v.home(), T0)
    assert v.position_at(T0 + 25.4) == pytest.approx(23.0)
    assert v.position_at(T0 + 60) == 0.0


def test_stopped_half_way_the_position_is_where_it_stands():
    ctrl = _ctrl(100.0)
    v = ctrl.valve
    v.apply(ctrl.manual_valve_to(0, T0), T0)
    v.interrupt(T0 + 104)
    assert v.position == pytest.approx(100 - 104 / 127 * 100, abs=0.1)       # 18 %, not 0 %
    assert v.known and v.busy_until == 0.0 and not v.at_end("close")
    assert v.moves[-1]["s"] == 104.0 and v.moves[-1]["pos"] == 18
    assert v.run_last_hour(T0 + 110) == pytest.approx(104.0)
    v.apply(hc.ValveCommand("open", 40.5, "test", "manual"), T0 + 120)
    v.interrupt(T0 + 120 + 32)
    assert v.position == pytest.approx(18.1 + 32 / 127 * 100, abs=0.1)       # 43 %: 55 s to the end switch


def test_a_stop_while_it_stands_changes_nothing():
    ctrl = _ctrl(0.0)
    v = ctrl.valve
    v.apply(ctrl.manual_valve_to(40, T0), T0)
    before = v.dump()
    v.interrupt(T0 + 300)
    assert v.dump() == before and v.busy_until == 0.0
    fresh = _ctrl(30.0).valve                                   # no move yet
    fresh.interrupt(T0)
    assert fresh.position == 30.0


def test_a_broken_off_calibration_does_not_count_as_one():
    v = _ctrl(50.0, known=False).valve
    v.apply(v.home(), T0)
    assert v.known
    v.interrupt(T0 + 80)                                       # it may have started from fully open
    assert not v.known
    v = _ctrl(50.0, known=False).valve
    v.apply(v.home(), T0)
    v.interrupt(T0 + 130)                                      # a whole stroke is behind it: closed for sure
    assert v.known and v.position == 0.0


def test_stopped_in_the_overrun_it_is_at_the_end():
    ctrl = _ctrl(20.0)
    v = ctrl.valve
    v.apply(ctrl.manual_valve_to(0, T0), T0)
    v.interrupt(T0 + 0.2 * 127 + 8)
    assert v.position == 0.0 and v.known
    assert v.over_close_s == pytest.approx(8.0, abs=0.1) and not v.at_end("close")


def test_a_move_the_shelly_broke_off_stays_unknown():
    ctrl = _ctrl(80.0)
    v = ctrl.valve
    v.apply(ctrl.manual_valve_to(0, T0), T0)
    v.known = False                                            # HeatingManager._chain: the next part was refused
    v.interrupt(T0 + 70)                                       # e.g. a heat dump takes over
    assert not v.known
