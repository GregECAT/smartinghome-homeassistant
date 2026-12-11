# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
"""Weighing that missed reloads: a fire that gave far more heat than its booked wood can, and a cycle far off the
others, teach nothing about the house (bobrek 7–9.12.2026: 43–54 kg for days that took ~100, booked as fully
weighed — the house's draw came out at half for two days and the next fires at 1.6–1.75 kWh/kg).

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

H = 3600.0
PER_KG = 4.42 * 0.8          # bobrek's settings: hardwood, 80 %


def _fire(kg, heat, first_to="current", first_after_s=600.0):
    return {"start": 0.0, "end": 21 * H, "duration_h": 21.0, "wood_kg": kg, "heat_kwh": heat,
            "loads": [{"ts": first_after_s, "kg": kg, "to": first_to}]}


def test_more_heat_than_the_booked_wood_can_give_is_a_reload_not_weighed():
    # 8.12: 44.3 kg (≈157 kWh at 3.54 kWh/kg), the fire gave ~276 kWh
    assert hm.unweighed_kwh(_fire(44.3, 275.5), PER_KG) == pytest.approx(275.5 - 44.3 * PER_KG, abs=0.1)
    assert hm.unweighed_kwh(_fire(97.0, 300.0), PER_KG) is None                  # within reach of 97 kg
    assert hm.unweighed_kwh(_fire(44.3, 1.2 * 44.3 * PER_KG), PER_KG) is None    # +20 %: the setting may be off
    assert hm.unweighed_kwh(_fire(44.3, None), PER_KG) is None                   # the house's share unknown
    assert hm.unweighed_kwh(_fire(2.0, 50.0), PER_KG) is None                    # a handful of kindling
    assert hm.unweighed_kwh(_fire(44.3, 275.5, first_after_s=3 * H), PER_KG) is None   # only a reload weighed


def _burn(m, kg, heat_end, start_e=20.0, end_e=30.0):
    m.state = "ignition"
    m._track_session(40.0, 0.0)
    m.session["stored_start_kwh"] = start_e
    m.log_load(kg, 600.0, "current")
    m.session["house_kwh"] = heat_end - (end_e - start_e)
    m._stored_kwh = lambda: end_e                     # the tanks at the end
    m.state = "idle"
    m._track_session(40.0, 21 * H)
    return m.sessions[-1]


def test_such_a_fire_is_not_fully_weighed_when_it_ends():
    m = hm.HeatingModel({"enabled": True})
    s = _burn(m, 44.3, 275.5)
    assert s["missed_loads"] is True and not hm.fully_weighed(s)
    assert any("nie wszystkie dokładki zważone" in n for n in m.notes)
    assert "unweighed_kwh" not in s
    # it teaches nothing, and its cost takes the estimate (~78 kg), not the 44 kg booked
    good = [{"start": i * 86400.0, "end": i * 86400.0 + 20 * H, "duration_h": 20.0, "wood_kg": 90.0,
             "loads": [{"ts": i * 86400.0, "kg": 90.0, "to": "next"}], "heat_kwh": 90.0 * r}
            for i, r in enumerate((3.2, 3.4), start=1)]
    assert ha.learned_kwh_per_kg(good + [s]) == ha.learned_kwh_per_kg(good)
    month = hm.monthly_summary([s], per_kg=PER_KG)[0]
    assert month["wood_kg"] == pytest.approx(s["wood_est_kg"], abs=0.5) and month["weighed"] == 0
    # a cycle from it is not booked either
    b = ha.BuildingModel()
    b.open_cycle(0.0)
    b.cycle_add(23.0, 24 * H)
    assert b.close_cycle(s, {"start": 24 * H, "stored_start_kwh": 30.0}, PER_KG) is None


def test_a_fire_its_wood_explains_stays_weighed():
    m = hm.HeatingModel({"enabled": True})
    s = _burn(m, 97.0, 300.0)
    assert "missed_loads" not in s and hm.fully_weighed(s)


def _cycle(b, start, hours, dt_k, kw):
    """A weighed fire cycle in which the house took kw at dt_k (the tanks unchanged)."""
    b.open_cycle(start)
    b.cycle_add(dt_k, hours * H)
    kg = kw * hours / PER_KG
    prev = {"start": start, "stored_start_kwh": 30.0, "wood_kg": kg, "loads": [{"ts": start, "kg": kg, "to": "next"}]}
    return b.close_cycle(prev, {"start": start + hours * H, "stored_start_kwh": 30.0}, PER_KG)


def test_a_cycle_far_below_the_others_does_not_pull_the_house_down():
    b = ha.BuildingModel()
    for i, kw in enumerate((13.5, 14.0, 13.0, 15.0)):            # ~650 W/K at ~21 K
        _cycle(b, i * 24 * H, 24.0, 21.0, kw)
    ua = b.cycle_ua()
    assert ua == pytest.approx(13.75 / 21.0, rel=0.01)
    note = _cycle(b, 4 * 24 * H, 24.0, 23.0, 6.0)               # 8.12: 260 W/K
    assert "odstaje od pozostałych" in note and "nie wszystkie dokładki zważone" in note
    note = _cycle(b, 5 * 24 * H, 24.0, 23.0, 6.1)
    assert "odstaje" in note
    assert b.cycle_ua() == pytest.approx(ua, rel=0.01)           # the two low ones are left out
    assert len(b.cycles) == 6                                    # … but kept: the median can still move


def test_a_cycle_far_above_the_others_is_left_out_too():
    b = ha.BuildingModel()
    for i, kw in enumerate((13.5, 14.0, 13.0, 15.0)):
        _cycle(b, i * 24 * H, 24.0, 21.0, kw)
    note = _cycle(b, 4 * 24 * H, 24.0, 21.0, 30.0)
    assert "więcej drewna niż zwykle" in note
    assert b.cycle_ua() == pytest.approx(13.75 / 21.0, rel=0.02)


def test_when_the_house_really_changed_the_median_follows():
    b = ha.BuildingModel()
    for i in range(4):
        _cycle(b, i * 24 * H, 24.0, 21.0, 14.0)                 # ~667 W/K
    for i in range(4, 8):
        _cycle(b, i * 24 * H, 24.0, 21.0, 7.0)                  # the setting halved / the house insulated
    assert b.cycle_ua() == pytest.approx(7.0 / 21.0, rel=0.01)


def test_few_cycles_are_all_taken():
    b = ha.BuildingModel()
    _cycle(b, 0.0, 24.0, 21.0, 14.0)
    note = _cycle(b, 24 * H, 24.0, 21.0, 6.0)
    assert "odstaje" not in note
    assert b.cycle_ua() == pytest.approx((14.0 + 6.0) / 2 / 21.0, rel=0.01)
