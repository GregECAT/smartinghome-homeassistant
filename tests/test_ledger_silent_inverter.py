"""The account of the day while the inverter says nothing but the grid meter works.

2026-12-30, a neighbour's house without a battery: the inverter's cloud account was locked, the meter
counted 11.17 kWh bought and 0.87 kWh sold — and the account of the day stood still at 9.41 and 0,
because one missing reading (the production) stopped everything.

What the meter alone proves: bought energy went to the house, sold energy came from the roof. The rest
of the production, and with it of the house's use, waits for the inverter.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import time
import types
from datetime import datetime, timedelta

import pytest
from test_no_battery import _States
from test_no_grid_meter import GROWATT, _coordinator, _no_registry, co, const, el  # noqa: F401

_NOON = datetime(2026, 12, 14, 12, 0)
_MAP = {"total_energy_import": "sensor.imp", "total_energy_export": "sensor.exp", "total_production": "sensor.pv_total",
        "pv_power": "sensor.pv", "pv_today": "sensor.pv_day"}


def _house(monkeypatch, *, entry=GROWATT, midnight=None):
    """A coordinator that does nothing but the account of the day; .step(minutes, …) is one reading."""
    async def nothing(*_a, **_k):
        return None

    clock = types.SimpleNamespace(now=_NOON)
    monkeypatch.setattr(co, "dt_util", types.SimpleNamespace(
        now=lambda: clock.now, start_of_local_day=lambda d: d.replace(hour=0, minute=0)))
    c = _coordinator({}, dict(_MAP), entry)
    c.ledger = el.EnergyLedger(None, "test")
    c.ledger.async_load = c.ledger.async_save = nothing
    c._ledger_backfilled, c._reconcile_ts, c.pv_calibration = True, time.monotonic(), None
    c._reconcile_base_day, c._reconcile_base = _NOON.date().isoformat(), midnight or {}
    c._battery_capacity_kwh = lambda: 0.0
    c._note_morning_forecast = c._note_plan_full_time = lambda *_a: None
    c._tariff_price = lambda _now: (1.0, False)
    c.license_manager = types.SimpleNamespace(has_feature=lambda _f: False)
    states = {}

    def step(minutes, *, pv, grid, imp, exp, pv_total=None, pv_day=None, reconcile=False):
        clock.now += timedelta(minutes=minutes)
        states.update({"sensor.imp": imp, "sensor.exp": exp, "sun.sun": "above_horizon",
                       "sensor.pv": "unavailable" if pv is None else pv,
                       "sensor.pv_day": "unavailable" if pv_day is None else pv_day,
                       "sensor.pv_total": "unavailable" if pv_total is None else pv_total})
        c.hass = types.SimpleNamespace(states=_States(states))
        if reconcile:
            c._reconcile_ts = -1e9
        data = {"rce_sell_price": 0.5}
        raw = {const.SENSOR_PV_POWER: pv, const.SENSOR_BATTERY_POWER: "0", const.SENSOR_GRID_POWER_TOTAL: grid}
        asyncio.run(c._async_update_ledger(raw, data))
        return data

    c.step = step
    return c


def _silent_hour(c):
    """30 minutes of buying 2 kW, then 30 minutes of selling 1 kW; the inverter silent all the time."""
    c.step(0, pv=None, grid=-2000, imp=100.0, exp=5.0)
    for i in range(1, 31):
        c.step(1, pv=None, grid=-2000, imp=100.0 + i / 30, exp=5.0)
    data = c.step(0.01, pv=None, grid=1000, imp=101.0, exp=5.0)
    for i in range(1, 31):
        data = c.step(1, pv=None, grid=1000, imp=101.0, exp=5.0 + i / 60)
    return data


def test_the_meter_is_counted_without_the_inverter(monkeypatch):
    data = _silent_hour(_house(monkeypatch))
    kpi = data["energy_today"]
    assert (kpi["import_kwh"], kpi["export_kwh"]) == (1.0, 0.5)
    assert (data["energy_import_cost_today"], data["energy_export_revenue_today"]) == (1.0, 0.25)


def test_the_least_the_house_and_the_roof_must_have_done(monkeypatch):
    kpi = _silent_hour(_house(monkeypatch))["energy_today"]
    assert kpi["load_kwh"] == pytest.approx(1.0, abs=0.02)       # all that was bought
    assert kpi["pv_kwh"] == pytest.approx(0.5, abs=0.02)         # all that was sold
    assert kpi["pv_to_home_kwh"] == pytest.approx(0, abs=0.02)


def test_these_hours_are_not_said_to_be_known(monkeypatch):
    data = _silent_hour(_house(monkeypatch))
    kpi = data["energy_today"]
    assert kpi["pv_unknown_h"] == 1.0 and kpi["coverage_h"] == 0
    # 0 % would say that the roof gives nothing to the house
    assert kpi["autarky_pct"] is None and kpi["self_consumption_pct"] is None
    assert data["goodwe_autarky_today"] is None and data["goodwe_self_consumption_today"] is None
    assert data["pv_forecast_accuracy_today"] == 0.0


def test_the_inverter_comes_back_and_the_day_is_whole(monkeypatch):
    c = _house(monkeypatch, midnight={"import": 100.0, "export": 5.0, "pv": 700.0})
    _silent_hour(c)
    data = c.step(1, pv=1500, grid=1000, imp=101.0, exp=5.5, pv_total=702.0, reconcile=True)
    kpi = data["energy_today"]
    assert (kpi["pv_kwh"], kpi["import_kwh"], kpi["export_kwh"]) == (
        pytest.approx(2.0, abs=0.03), pytest.approx(1.0, abs=0.01), pytest.approx(0.5, abs=0.01))
    assert kpi["load_kwh"] == pytest.approx(2.5, abs=0.03)       # 2.0 + 1.0 − 0.5
    assert kpi["pv_to_home_kwh"] == pytest.approx(1.5, abs=0.03)
    assert kpi["pv_unknown_h"] == 0 and kpi["autarky_pct"] == pytest.approx(60, abs=1)
    assert data["goodwe_autarky_today"] == kpi["autarky_pct"]


def test_an_inverter_silent_at_midnight_tells_the_day_with_its_own_count(monkeypatch):
    """Its lifetime counter had no value at midnight to count from."""
    c = _house(monkeypatch, midnight={"import": 100.0, "export": 5.0})
    _silent_hour(c)
    kpi = c.step(1, pv=1500, grid=1000, imp=101.0, exp=5.5, pv_total=702.0, pv_day=2.0, reconcile=True)["energy_today"]
    assert (kpi["pv_kwh"], kpi["load_kwh"]) == (pytest.approx(2.0, abs=0.03), pytest.approx(2.5, abs=0.03))
    assert kpi["pv_unknown_h"] == 0 and kpi["autarky_pct"] == pytest.approx(60, abs=1)


def test_the_count_of_yesterday_is_not_taken_for_today(monkeypatch):
    """Before sunrise many inverters still show the production of the day before."""
    c = _house(monkeypatch, midnight={"import": 100.0, "export": 5.0})
    c.step(0, pv=0, grid=-2000, imp=100.0, exp=5.0, pv_total=702.0, pv_day=9.0)
    kpi = c.step(1, pv=0, grid=-2000, imp=100.03, exp=5.0, pv_total=702.0, pv_day=9.0, reconcile=True)["energy_today"]
    assert (kpi["pv_kwh"], kpi["load_kwh"]) == (0, 0.03)


def test_hours_missed_before_are_filled_from_the_meter_alone(monkeypatch):
    """That morning: the account stood at 9.41 / 0 kWh while the counters already said 11.17 / 0.87."""
    c = _house(monkeypatch, midnight={"import": 88.83, "export": 4.13, "pv": 700.0})
    kpi = c.step(1, pv=None, grid=1000, imp=100.0, exp=5.0, reconcile=True)["energy_today"]
    assert (kpi["import_kwh"], kpi["export_kwh"]) == (11.17, 0.87)
    assert (kpi["load_kwh"], kpi["pv_kwh"], kpi["pv_to_home_kwh"]) == (11.17, 0.87, 0)
    assert kpi["pv_unknown_h"] == pytest.approx(12, abs=0.1) and kpi["autarky_pct"] is None


def test_a_moment_of_silence_does_not_hide_the_shares_of_a_day(monkeypatch):
    c = _house(monkeypatch)
    c.step(0, pv=3000, grid=1000, imp=100.0, exp=5.0)
    for i in range(1, 61):
        data = c.step(1, pv=None if i == 30 else 3000, grid=1000, imp=100.0, exp=5.0 + i / 60)
    assert data["energy_today"]["self_consumption_pct"] == pytest.approx(66, abs=2)


def test_a_house_with_a_battery_waits_for_its_inverter(monkeypatch):
    """What it buys may go to the battery, and what it sells may come from it."""
    c = _house(monkeypatch, entry={**GROWATT, const.CONF_HAS_BATTERY: True})
    assert _silent_hour(c)["energy_today"]["import_kwh"] == 0


def test_a_meter_that_says_nothing_either_is_a_gap(monkeypatch):
    c = _house(monkeypatch)
    for i in range(3):
        data = c.step(1, pv=None, grid=None, imp=100.0 + i, exp=5.0)
    assert data["energy_today"]["import_kwh"] == 0


def test_a_house_without_an_inverter_has_nothing_to_wait_for(monkeypatch):
    c = _house(monkeypatch, entry={const.CONF_INVERTER_BRAND: const.INVERTER_BRAND_NONE, const.CONF_HAS_BATTERY: False})
    c.step(0, pv=None, grid=-2000, imp=100.0, exp=5.0)
    for i in range(1, 31):
        data = c.step(1, pv=None, grid=-2000, imp=100.0 + i / 30, exp=5.0)
    kpi = data["energy_today"]
    assert kpi["load_kwh"] == pytest.approx(1.0) and kpi["coverage_h"] == 0.5 and kpi["pv_unknown_h"] == 0


def test_a_gap_sold_and_bought_in_turns_is_not_netted():
    """With both counters of the grid it is known what the roof gave to the house: all it did not sell."""
    ledger = el.EnergyLedger(None, "test")
    ledger.reconcile(_NOON.date(), {"pv": 5.0, "import": 3.0, "export": 4.0},
                     buy_price=1.0, sell_price=0.5, is_peak=False, elapsed_min=600, battery=False)
    day = ledger.day(_NOON.date())
    assert (day["load"], day["pv_home"], day["grid_home"], day["pv_grid"]) == (4.0, 1.0, 3.0, 4.0)


def test_a_silent_day_does_not_hide_the_shares_of_a_month():
    ledger = el.EnergyLedger(None, "test")
    for day in range(1, 31):
        rec = ledger._record(_NOON.date().replace(day=day))
        rec.values.update({"pv": 10.0, "pv_home": 5.0, "load": 20.0, "covered_min": 1440.0})
    rec.values.update({"covered_min": 960.0, "pv_unknown_min": 480.0})
    kpi = el.EnergyLedger.summarise(ledger.period(_NOON.date().replace(day=1), _NOON.date().replace(day=30)))
    assert kpi["autarky_pct"] == 25 and kpi["pv_unknown_h"] == 8
    assert el.EnergyLedger.summarise(ledger.day(_NOON.date().replace(day=30)))["autarky_pct"] is None
