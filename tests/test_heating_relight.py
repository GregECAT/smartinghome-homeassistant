# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
"""A lighting that did not catch, and the fire lit again after it: one fire from the first attempt, with the wood
weighed into the attempt (bobrek 11.12.2026: lit 16:07, 22 kg weighed at 16:14, out by 16:29, lit again 16:38 —
booked as two fires, the real one "without wood", the attempt at 0.2 kWh/kg in the learnt heat per kg).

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
ha = importlib.import_module("smartinghome_pure.heating_advisor")

CFG = {"enabled": True, "entities": {"boiler_out": "sensor.b", "buffer_top": "sensor.t",
                                     "buffer_bottom": "sensor.d", "flue_gas": "sensor.flue"}}


def _run(model, t0, t1, fn, step=10):
    t = t0
    while t < t1:
        water, flue = fn(t)
        model.update({"boiler_out": f"{water:.2f}", "buffer_top": "60", "buffer_bottom": "45",
                      "flue_gas": f"{flue:.1f}"}, now=t)
        model.evaluate_alarms(t)
        t += step
    return t


def _attempt_then_relight(t):
    """11.12 on bobrek: the flue up to 130 °C for two minutes, then cold; lit again at minute 45 — it catches."""
    m = t / 60.0
    if m < 10:
        return 64.0, 50.0
    if m < 12:
        return 64.0, 50.0 + (m - 10) * 40.0
    if m < 14:
        return 64.0, 130.0 - (m - 12) * 35.0
    if m < 45:
        return 64.0, 60.0
    return min(64.0 + max(m - 55, 0.0) * 0.4, 88.0), min(60.0 + (m - 45) * 20.0, 300.0)


def test_attempt_that_did_not_catch_and_the_relight_are_one_fire_with_its_wood():
    m = hm.HeatingModel(CFG)
    _run(m, 0, 17 * 60, _attempt_then_relight)
    first = m.session["start"]
    assert first is not None and 10 * 60 <= first <= 12 * 60
    assert m.log_load(22.0, 17 * 60, "current")[0] == "current"
    _run(m, 17 * 60, 40 * 60, _attempt_then_relight)
    assert m.session is None and m.sessions[-1].get("failed_light")     # out after the 15-minute cold flue
    assert any("nie chwyciło" in n for n in m.notes)
    _run(m, 40 * 60, 180 * 60, _attempt_then_relight)
    s = m.session
    assert s is not None and not m.sessions                             # one fire, still burning
    assert s["start"] == first and s["wood_kg"] == 22.0 and hm.fully_weighed(s)
    assert len(s["relit"]) == 1 and s["relit"][0] > 45 * 60
    assert s["flue_max_c"] >= 299 and s["max_c"] >= 87
    assert any("Ponowne rozpalenie" in n for n in m.notes)


def test_attempt_without_a_relight_stays_and_teaches_nothing():
    m = hm.HeatingModel(CFG)
    _run(m, 0, 40 * 60, _attempt_then_relight)
    failed = m.sessions[-1]
    assert hm.failed_light(failed) and failed.get("failed_light")
    good = [{"start": i * 86400.0, "end": i * 86400.0 + 8 * 3600, "duration_h": 8.0, "wood_kg": 30.0,
             "loads": [{"ts": i * 86400.0, "kg": 30.0, "to": "next"}], "heat_kwh": heat}
            for i, heat in enumerate((90.0, 102.0))]
    failed.update({"wood_kg": 22.0, "loads": [{"ts": failed["start"] + 300, "kg": 22.0, "to": "current"}],
                   "heat_kwh": 5.1})
    assert hm.fully_weighed(failed)
    assert ha.learned_kwh_per_kg(good + [failed]) == ha.learned_kwh_per_kg(good) == pytest.approx(3.2)


def _failed(start=1000.0, end=2300.0, **kw):
    f = {"start": start, "end": end, "duration_h": round((end - start) / 3600.0, 2), "start_c": 64.2, "max_c": 64.4,
         "stored_start_kwh": 23.0, "stored_max_kwh": 23.0, "stored_end_kwh": 22.9, "house_kwh": 5.22,
         "overheat": False, "flue_max_c": 127.0, "flue_burn_s": 100.0, "flue_sum": 12100.0, "flue_avg_c": 121.0,
         "flue_hot_c": 300.0, "loads": [{"ts": 1400.0, "kg": 22.0, "to": "current"}], "wood_kg": 22.0}
    f.update(kw)
    return f


def _light(m, now, energy=None):
    m.state = "ignition"
    m._track_session(64.0, now)
    if energy is not None:
        m.session["stored_start_kwh"] = energy


@pytest.mark.parametrize(("gap", "joined"), [(600.0, True), (hm.RELIGHT_GAP_S - 60.0, True),
                                             (hm.RELIGHT_GAP_S + 60.0, False)])
def test_only_a_relight_within_the_gap_takes_the_attempt_over(gap, joined):
    m = hm.HeatingModel(CFG)
    m.sessions = [_failed()]
    _light(m, 2300.0 + gap)
    assert (m.session["start"] == 1000.0) is joined
    assert len(m.sessions) == (0 if joined else 1)


@pytest.mark.parametrize("change", [{"flue_burn_s": hm.FAILED_LIGHT_BURN_S + 1.0},   # it burned a while
                                    {"max_c": 70.0},                                 # the water rose 5.8 K
                                    {"end": 1000.0 + 1.5 * 3600, "duration_h": 1.5},  # longer than an attempt
                                    {"flue_max_c": None}])                           # no flue: can't tell
def test_a_real_short_fire_is_not_an_attempt(change):
    f = _failed(**change)
    assert not hm.failed_light(f)
    m = hm.HeatingModel(CFG)
    m.sessions = [f]
    _light(m, float(f["end"]) + 600.0)
    assert m.session["start"] == float(f["end"]) + 600.0 and len(m.sessions) == 1


def test_a_fire_saved_before_the_fix_is_joined_on_restore_and_the_balance_adds_up():
    good = {"start": -40000.0, "end": -20000.0, "duration_h": 5.6, "wood_kg": 21.0, "heat_kwh": 51.8,
            "loads": [{"ts": -41000.0, "kg": 21.0, "to": "next"}], "flue_burn_s": 15000.0, "flue_max_c": 330.0}
    f = _failed()
    s = {"start": 2900.0, "end": None, "start_c": 64.0, "max_c": 88.0, "stored_start_kwh": 22.5,
         "stored_max_kwh": 47.0, "overheat": False, "house_kwh": 30.0, "flue_max_c": 349.0,
         "flue_burn_s": 5000.0, "flue_sum": 1_200_000.0, "flue_avg_c": 240.0, "flue_peak_c": 330.0,
         "loads": [{"ts": 12000.0, "kg": 16.0, "to": "current"}], "wood_kg": 16.0}
    m = hm.HeatingModel(CFG)
    m.restore({"state": "burning", "state_since": 2900.0, "session": dict(s), "sessions": [good, dict(f)]})
    j = m.session
    assert m.sessions == [good]
    assert j["start"] == 1000.0 and j["start_c"] == 64.2 and j["stored_start_kwh"] == 23.0
    assert j["wood_kg"] == 38.0 and [x["kg"] for x in j["loads"]] == [22.0, 16.0] and hm.fully_weighed(j)
    assert j["flue_burn_s"] == 5100.0 and j["flue_avg_c"] == round((12100.0 + 1_200_000.0) / 5100.0)
    assert j["flue_max_c"] == 349.0 and j["flue_peak_c"] == 330.0 and j["flue_hot_c"] == 300.0
    # the house's draw: both parts plus what the tanks gave it between them (22.9 → 22.5)
    assert j["house_kwh"] == pytest.approx(5.22 + 30.0 + 0.4)
    energy = 40.0
    parts = hm.session_heat(f, f["stored_end_kwh"]) + hm.session_heat(s, energy)
    assert hm.session_heat(j, energy) == pytest.approx(parts, abs=0.1)
    assert any("Ponowne rozpalenie" in n for n in m.notes)
    m2 = hm.HeatingModel(CFG)
    m2.restore(m.dump())                                             # joined once, stays joined
    assert m2.session["start"] == 1000.0 and m2.sessions == [good] and m2.session["wood_kg"] == 38.0


def test_two_attempts_then_a_fire_are_one_fire_from_the_first():
    m = hm.HeatingModel(CFG)
    m.sessions = [_failed()]
    _light(m, 2900.0)                       # second attempt — joined, and it fails too
    m.state = "idle"
    m._track_session(64.3, 4000.0)
    assert m.session is None and m.sessions[-1]["start"] == 1000.0 and hm.failed_light(m.sessions[-1])
    _light(m, 4600.0)                       # the third one catches
    s = m.session
    assert s["start"] == 1000.0 and not m.sessions and s["wood_kg"] == 22.0
    assert s["relit"] == [2900.0, 4600.0]
