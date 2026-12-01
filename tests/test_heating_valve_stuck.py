"""The valve is closed by the module's estimate, yet the supply stays far above its target with the CH pump on.

bobrek 1.12.2026 18:05: the estimate said "closed" (saturated), the pump ran and the supply had 71.8 °C at a
target of 58.2 °C — the actuator had no power since 25.11 and the valve stood open. Closed, the valve lets no
buffer water through: the supply would cool down to the radiators' return.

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

ID = "heating_valve_stuck_open"


def _cfg(**kw):
    return hm.normalize({"enabled": True, "mode": "auto", "valve_type": "cover", "valve_cover": "cover.v",
                         "pump_switch": "switch.p", **kw})


def _ctrl(position=0.0, **kw):
    ctrl = hc.HeatingController(_cfg(**kw))
    ctrl.valve.known, ctrl.valve.position = True, position
    ctrl.valve.over_close_s = 15.0 if position <= 0 else 0.0
    return ctrl


def _inp(now, **kw):
    base = dict(now=now, local_hour=12.0, t_supply=50.0, t_top=80.0, t_boiler=60.0, t_room=21.0, t_out=0.0,
                pump_on=True, pump_configured=True, valve_configured=True)
    base.update(kw)
    return hc.ControlInput(**base)


def run(ctrl, seconds, supply=None, start=1000.0, every=10.0, **kw):
    """Ticks every 10 s; supply: a number or a function of the elapsed time. → the last output."""
    out, t = None, start
    while t <= start + seconds:
        s = supply(t - start) if callable(supply) else supply
        if s is None:
            s = ctrl.last.supply_target + 14.0 if ctrl.last and ctrl.last.supply_target else 70.0
        out = ctrl.step(_inp(t, t_supply=s, **kw))
        t += every
    return out


def ids(out):
    return [a.id for a in out.alarms]


def _target():
    ctrl = _ctrl()
    out = ctrl.step(_inp(10.0))
    assert out.supply_target is not None
    return out.supply_target


def test_closed_valve_and_a_hot_supply_raise_the_alarm_after_20_min():
    target = _target()
    ctrl = _ctrl()
    out = run(ctrl, 15 * 60, supply=target + 14.0)
    assert ID not in ids(out)
    out = run(ctrl, 6 * 60, supply=target + 14.0, start=1000.0 + 15 * 60 + 10)
    alarms = [a for a in out.alarms if a.id == ID]
    assert alarms and alarms[0].level == "warning"
    a = alarms[0]
    assert "zamknięty" in a.message and f"{target + 14.0:.1f}" in a.message
    assert "kalibrac" in a.action.lower()


def test_a_cooling_supply_is_no_alarm():
    """The target just dropped (setback, warm house): closed, the supply cools ~0.5 K/min — not stuck."""
    target = _target()
    out = run(_ctrl(), 30 * 60, supply=lambda dt: target + 20.0 - dt / 120.0)
    assert ID not in ids(out)


def test_a_valve_not_at_its_closed_end_is_no_alarm():
    target = _target()
    out = run(_ctrl(position=40.0), 30 * 60, supply=target + 14.0)
    assert ID not in ids(out)


def test_no_alarm_with_the_pump_standing():
    target = _target()
    out = run(_ctrl(), 30 * 60, supply=target + 14.0, pump_on=False)
    assert ID not in ids(out)


def test_no_alarm_below_10_k_over_the_target():
    target = _target()
    out = run(_ctrl(), 30 * 60, supply=target + 9.0)
    assert ID not in ids(out)


def test_no_alarm_during_a_heat_dump():
    target = _target()
    out = run(_ctrl(), 30 * 60, supply=target + 14.0, t_boiler=95.0, t_top=95.0, overheat=True)
    assert out.dump and ID not in ids(out)


def test_no_alarm_in_manual_or_summer_mode():
    target = _target()
    assert ID not in ids(run(_ctrl(mode="manual"), 30 * 60, supply=target + 14.0))
    assert ID not in ids(run(_ctrl(mode="summer"), 30 * 60, supply=target + 14.0))


def test_no_alarm_with_the_valve_locked():
    target = _target()
    ctrl = _ctrl(lockout={"pump": False, "dhw_pump": False, "valve": True})
    out = run(ctrl, 30 * 60, supply=target + 14.0)
    assert ID not in ids(out)


def test_hysteresis_then_clears():
    target = _target()
    ctrl = _ctrl()
    run(ctrl, 21 * 60, supply=target + 14.0)
    out = run(ctrl, 60, supply=target + 8.0, start=1000.0 + 21 * 60 + 10)
    assert ID in ids(out)                       # within 3 K of the threshold: still on
    out = run(ctrl, 60, supply=target + 6.0, start=1000.0 + 22 * 60 + 20)
    assert ID not in ids(out)


def test_with_a_return_probe_the_supply_above_the_return_is_the_sign():
    """Closed, the valve sends the radiators' own return back to them: supply = return. 10 K more = buffer water."""
    target = _target()
    out = run(_ctrl(), 21 * 60, supply=target + 2.0, t_return=target - 8.0)
    alarms = [a for a in out.alarms if a.id == ID]
    assert alarms
    assert f"{target - 8.0:.1f}" in alarms[0].message and "powrot" in alarms[0].message.replace("ó", "o")


def test_with_a_return_probe_a_warm_but_closed_circuit_is_no_alarm():
    """Supply far above its target, but equal to the return: nothing comes in from the buffer — closed indeed."""
    target = _target()
    out = run(_ctrl(), 30 * 60, supply=target + 14.0, t_return=target + 13.0)
    assert ID not in ids(out)


def test_with_a_return_probe_the_hysteresis_is_3_k():
    target = _target()
    ctrl = _ctrl()
    run(ctrl, 21 * 60, supply=target + 2.0, t_return=target - 8.0)
    out = run(ctrl, 60, supply=target + 2.0, t_return=target - 2.0, start=1000.0 + 21 * 60 + 10)
    assert ID in ids(out)                       # 4 K over the return: still on
    out = run(ctrl, 60, supply=target + 2.0, t_return=target, start=1000.0 + 22 * 60 + 20)
    assert ID not in ids(out)                   # 2 K: off


def test_a_gap_in_the_ticks_starts_the_clock_again():
    target = _target()
    ctrl = _ctrl()
    run(ctrl, 15 * 60, supply=target + 14.0)
    out = run(ctrl, 6 * 60, supply=target + 14.0, start=1000.0 + 15 * 60 + 600)   # 10 min without ticks
    assert ID not in ids(out)
