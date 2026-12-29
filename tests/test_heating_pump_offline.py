"""The CH pump's Shelly gone from the network during a fire (bobrek 29.12.2026): the mixing valve had been closed
because the house was warm, four minutes later the Shelly with the pump and all the boiler room probes lost its
Wi-Fi for 1 h 42 min. The guard script on that Shelly can still start the pump, but it reaches the valve only over
Wi-Fi — so Home Assistant, which still reaches the valve's own Shelly, opens it."""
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

T0 = 10_000.0


def _cfg(**kw):
    return hm.normalize({"enabled": True, "mode": "auto", "valve_type": "cover", "valve_cover": "cover.v",
                         "dump_top_c": 93, **kw})


def _seen(now, **kw):
    """The boiler room as Home Assistant sees it: a fire, a warm house, the pump standing."""
    base = dict(now=now, local_hour=13.0, t_supply=40.0, t_top=84.9, t_boiler=82.2, t_room=26.0, t_out=7.0,
                pump_on=False, pump_configured=True, valve_configured=True, firing=True)
    base.update(kw)
    return hc.ControlInput(**base)


def _gone(now, **kw):
    """The same with the pump's Shelly off the network: no relay, no probes; the open fire is all that is known."""
    return _seen(now, **{"t_supply": None, "t_top": None, "t_boiler": None, "pump_on": None, "probe_fault": True, **kw})


def _closed(cfg):
    ctrl = hc.HeatingController(cfg)
    ctrl.valve.known, ctrl.valve.position, ctrl.valve.over_close_s = True, 0.0, hc.OVERRUN_S
    return ctrl


def _run(ctrl, t0, seconds, make=_gone, **kw):
    """10 s ticks like the manager's; the valve takes every command. → (commands with their time, log lines)"""
    cmds, log = [], []
    for i in range(int(seconds // 10) + 1):
        now = t0 + i * 10.0
        out = ctrl.step(make(now, **kw))
        log += out.log
        if out.valve:
            ctrl.valve.apply(out.valve, now)
            cmds.append((now - t0, out.valve))
    return cmds, log


@pytest.mark.parametrize("mode", ["auto", "manual", "summer"])
def test_closed_valve_opens_fully_and_once_when_the_pump_shelly_is_gone_during_a_fire(mode):
    ctrl = _closed(_cfg(mode=mode))
    cmds, log = _run(ctrl, T0, 6100)                     # 1 h 42 min
    assert len(cmds) == 1
    after, cmd = cmds[0]
    assert (cmd.direction, cmd.kind) == ("open", "safety")
    assert cmd.seconds == ctrl.valve.run_s + hc.OVERRUN_S and ctrl.valve.position == 100.0
    assert after == hc.PUMP_GONE_OPEN_S
    assert sum("otwieram zawór" in line for line in log) == 1


def test_a_short_wifi_dropout_leaves_the_valve_alone():
    ctrl = _closed(_cfg())
    assert _run(ctrl, T0, 92)[0] == []
    _run(ctrl, T0 + 100, 60, _seen)                      # back for a minute: the clock starts again
    assert _run(ctrl, T0 + 170, hc.PUMP_GONE_OPEN_S - 10)[0] == []


@pytest.mark.parametrize("firing", [False, None])
def test_no_known_fire_no_opening(firing):
    """Summer, the Shelly unplugged: an open valve would only let the buffer's heat rise into the house."""
    assert not [c for _, c in _run(_closed(_cfg()), T0, 3600, firing=firing)[0] if c.direction == "open"]


def test_a_readable_buffer_is_judged_by_the_heat_dump_rule():
    ctrl = _closed(_cfg())
    assert _run(ctrl, T0, 1200, t_top=70.0)[0] == []
    cmds, _ = _run(ctrl, T0 + 1300, 0, t_top=93.0)
    assert cmds[0][1].reason.startswith("zrzut ciepła")


def test_a_pump_that_still_answers_is_only_switched_on():
    ctrl = _closed(_cfg())
    out = ctrl.step(_gone(T0, pump_on=False))
    assert out.pump == ("on", "brak odczytu sondy kotła/bufora")
    assert not [c for _, c in _run(ctrl, T0, 1200, pump_on=True)[0] if c.direction == "open"]


def test_never_for_floor_heating_nor_with_the_heat_dump_off_nor_in_mode_off():
    for cfg in (_cfg(emitters="floor"), _cfg(safety_dump=False), _cfg(mode="off")):
        ctrl = _closed(cfg)
        cmds, log = _run(ctrl, T0, 1200)
        assert cmds == [] and not any("otwieram zawór" in line for line in log)


def test_an_unknown_position_is_not_homed_closed_but_driven_the_full_way():
    ctrl = hc.HeatingController(_cfg())
    ctrl.valve.known = False
    ctrl._pump_gone_since = T0 - hc.PUMP_GONE_OPEN_S
    cmds, _ = _run(ctrl, T0, 600)
    assert [(c.direction, c.seconds) for _, c in cmds] == [("open", ctrl.valve.run_s + hc.OVERRUN_S)]


def test_the_open_valve_beats_the_hand_position():
    """The household pressed RĘKA in the panel while the Shelly was gone (14:39)."""
    ctrl = _closed(_cfg())
    _run(ctrl, T0, 600)
    ctrl.configure(_cfg(force_on={"pump": True, "dhw_pump": False}))
    assert _run(ctrl, T0 + 610, 300)[0] == [] and ctrl.valve.position == 100.0


def test_back_on_the_network_the_module_takes_the_valve_over_again():
    ctrl = _closed(_cfg())
    _run(ctrl, T0, 1200)
    cmds, log = _run(ctrl, T0 + 1210, 300, _seen)        # a warm house, the pump standing
    assert cmds[0][1].direction == "close" and ctrl.valve.position == 0.0
    assert sum("koniec awaryjnego otwarcia" in line for line in log) == 1


def test_an_actuator_that_did_not_take_the_command_is_tried_again():
    ctrl = _closed(_cfg())
    ctrl._pump_gone_since = T0 - hc.PUMP_GONE_OPEN_S
    out = ctrl.step(_gone(T0))
    assert out.valve.direction == "open"
    ctrl.valve.failed(T0, safety=True)
    assert ctrl.step(_gone(T0 + 10)).valve is None
    assert ctrl.step(_gone(T0 + hc.RETRY_SAFETY_S)).valve.direction == "open"


def test_a_locked_valve_stays_and_the_alarm_says_what_is_blocked():
    ctrl = _closed(_cfg(lockout={"pump": False, "dhw_pump": False, "valve": True}))
    ctrl._pump_gone_since = T0 - hc.PUMP_GONE_OPEN_S
    out = ctrl.step(_gone(T0))
    assert out.valve is None
    alarm = next(a for a in out.alarms if a.id == "heating_lock_blocks_safety")
    assert "zawór" in alarm.message
    assert not any("otwieram zawór" in line for line in out.log)


def test_the_probe_alarm_does_not_promise_a_pump_nobody_can_switch():
    entities = {"boiler_out": "sensor.b", "buffer_top": "sensor.t", "pump_switch": "switch.p"}

    def action(pump_state):
        model = hm.HeatingModel(_cfg(entities=entities))
        for i in range(60):
            model.update({"boiler_out": "80", "buffer_top": "75", "pump_switch": "on"}, T0 + i * 10)
        for i in range(60, 90):
            model.update({"boiler_out": "unavailable", "buffer_top": "unavailable", "pump_switch": pump_state}, T0 + i * 10)
            model.evaluate_alarms(T0 + i * 10)
        return next(a for a in model.active_alarms() if a.id == "heating_probe_fault").action

    assert "pompa CO pracuje awaryjnie" in action("on")
    offline = action("unavailable")
    assert "pompa CO pracuje awaryjnie" not in offline
    assert "nie włączy pompy" in offline and "zawór" in offline
