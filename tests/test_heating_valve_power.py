"""The mixing valve's actuator draws no current: its Shelly switches the output, the motor doesn't run.

bobrek 25.11–1.12.2026: every move (calibration too) ran with 0 W and the energy counter stood still —
nothing reached the actuator, the valve stood where it was. A move towards an end the actuator already
stands on draws nothing either (its end switch), so only BOTH directions without current raise the alarm.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "smartinghome"
_pkg = types.ModuleType("smartinghome_pure")
_pkg.__path__ = [str(_DIR)]
sys.modules.setdefault("smartinghome_pure", _pkg)
hm = importlib.import_module("smartinghome_pure.heating_model")
hc = importlib.import_module("smartinghome_pure.heating_control")


def cmd(direction, seconds, kind="auto"):
    return hc.ValveCommand(direction, seconds, "test", kind)


def move(w, t, direction, seconds, watts, kind="auto"):
    """One move started at t: a reading 4 s in (as the manager samples it), the move ends."""
    w.start(t, cmd(direction, seconds, kind))
    if watts is not None:
        w.sample(t + 4.0, watts)
    w.tick(t + seconds + 2.0)


def ids(w, t):
    return [a.id for a in w.alarms(t)]


def test_a_move_with_current_is_alive():
    w = hc.ValveCurrentWatch()
    move(w, 1000.0, "close", 137.0, 2.8)
    assert ids(w, 1200.0) == []
    assert w.last_alive_w == 2.8 and w.dead == {}


def test_one_direction_without_current_is_an_end_switch_no_alarm():
    w = hc.ValveCurrentWatch()
    move(w, 1000.0, "close", 142.0, 0.0, kind="park")     # already closed: the end switch cuts the motor
    move(w, 2000.0, "close", 137.0, 0.0, kind="home")
    assert ids(w, 2200.0) == []
    assert set(w.dead) == {"close"}


def test_both_directions_without_current_raise_the_alarm():
    w = hc.ValveCurrentWatch()
    move(w, 1000.0, "close", 142.0, 0.0, kind="park")
    move(w, 2000.0, "open", 63.5, 0.0, kind="auto")
    alarms = w.alarms(2100.0)
    assert [a.id for a in alarms] == ["heating_valve_no_power"]
    a = alarms[0]
    assert a.level == "warning"
    assert "nie pobiera prądu" in a.title
    assert "64 s" in a.message and "142 s" in a.message
    assert "zablokuj" in a.action.lower()


def test_a_move_with_current_clears_the_alarm():
    w = hc.ValveCurrentWatch()
    move(w, 1000.0, "close", 142.0, 0.0)
    move(w, 2000.0, "open", 63.5, 0.0)
    assert ids(w, 2100.0) == ["heating_valve_no_power"]
    move(w, 3000.0, "open", 30.0, 2.9)
    assert ids(w, 3100.0) == []
    assert w.dead == {}


def test_short_moves_give_no_verdict():
    w = hc.ValveCurrentWatch()
    move(w, 1000.0, "close", 4.4, 0.0)
    move(w, 1100.0, "open", 5.2, 0.0)
    assert w.dead == {} and ids(w, 1200.0) == []


def test_a_short_move_with_current_still_counts_as_alive():
    w = hc.ValveCurrentWatch()
    move(w, 1000.0, "close", 142.0, 0.0)
    move(w, 2000.0, "open", 63.5, 0.0)
    move(w, 3000.0, "open", 5.0, 2.7)
    assert ids(w, 3100.0) == []


def test_no_reading_gives_no_verdict():
    w = hc.ValveCurrentWatch()
    move(w, 1000.0, "close", 142.0, None)
    move(w, 2000.0, "open", 63.5, None)
    assert w.dead == {} and ids(w, 2100.0) == []


def test_readings_outside_the_move_are_ignored():
    w = hc.ValveCurrentWatch()
    w.start(1000.0, cmd("open", 30.0))
    w.sample(1000.5, 2.8)        # before the relay switched (the previous move's reading)
    w.sample(1031.0, 0.0)        # after the move — the motor stands, 0 W is normal
    w.tick(1035.0)
    assert w.dead == {} and w.last_alive_w is None


def test_the_highest_reading_of_a_move_counts():
    w = hc.ValveCurrentWatch()
    w.start(1000.0, cmd("open", 127.0))
    w.sample(1004.0, 2.8)
    w.sample(1070.0, 0.0)        # the end switch cut it before the move's time ran out
    w.tick(1130.0)
    assert w.dead == {} and w.last_alive_w == 2.8


def test_a_new_move_closes_the_running_one():
    w = hc.ValveCurrentWatch()
    w.start(1000.0, cmd("close", 142.0))
    w.sample(1004.0, 0.0)
    w.sample(1020.0, 0.0)
    w.start(1030.0, cmd("open", 127.0, kind="safety"))   # a heat dump pre-empts the close
    assert set(w.dead) == {"close"}
    assert w.dead["close"]["s"] == 30.0


def test_a_stopped_move_is_judged_by_the_time_it_ran():
    w = hc.ValveCurrentWatch()
    w.start(1000.0, cmd("open", 60.0, kind="manual"))
    w.sample(1004.0, 0.0)
    w.stop(1005.0)                # ■ Stop after 5 s: too short for a verdict
    assert w.dead == {} and w.move is None
    w.start(2000.0, cmd("open", 60.0, kind="manual"))
    w.sample(2004.0, 0.0)
    w.stop(2020.0)
    assert w.dead["open"]["s"] == 20.0


def test_calibration_says_whether_the_actuator_ran():
    w = hc.ValveCurrentWatch()
    move(w, 1000.0, "close", 137.0, 2.9, kind="home")
    assert any("Kalibracja" in n and "2.9 W" in n for n in w.notes)
    w.notes.clear()
    move(w, 2000.0, "close", 137.0, 0.0, kind="home")
    assert any("Kalibracja" in n and "nie pobierał prądu" in n for n in w.notes)


def test_survives_a_restart():
    w = hc.ValveCurrentWatch()
    move(w, 1000.0, "close", 142.0, 0.0)
    move(w, 2000.0, "open", 63.5, 0.0)
    w2 = hc.ValveCurrentWatch()
    w2.restore(w.dump())
    assert ids(w2, 2100.0) == ["heating_valve_no_power"]
    w3 = hc.ValveCurrentWatch()
    w3.restore({"dead": "garbage"})
    assert w3.dead == {}


def test_reset_drops_the_evidence():
    w = hc.ValveCurrentWatch()
    move(w, 1000.0, "close", 142.0, 0.0)
    move(w, 2000.0, "open", 63.5, 0.0)
    w.reset()
    assert ids(w, 2100.0) == [] and w.move is None


def test_the_controller_keeps_the_watch_across_a_restart():
    cfg = hm.normalize({"enabled": True, "mode": "auto", "valve_run_s": 127})
    ctrl = hc.HeatingController(cfg)
    move(ctrl.valve_watch, 1000.0, "close", 142.0, 0.0)
    move(ctrl.valve_watch, 2000.0, "open", 63.5, 0.0)
    ctrl2 = hc.HeatingController(cfg)
    ctrl2.restore(ctrl.dump_state())
    assert ids(ctrl2.valve_watch, 2100.0) == ["heating_valve_no_power"]


def test_the_power_role_is_a_setting():
    assert hm.ROLES["valve_power"][1] == "power"
    cfg = hm.normalize({"entities": {"valve_power": " sensor.kotlownia_zawor_co_zawor_co_moc "}})
    assert cfg["entities"]["valve_power"] == "sensor.kotlownia_zawor_co_zawor_co_moc"
