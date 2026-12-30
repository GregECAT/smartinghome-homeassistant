"""An installation that nobody measures at the grid connection (2026-12-13, a neighbour's Growatt).

Until v1.122.0 the missing grid reading counted as 0 W, so the house "used" exactly what the
roof produced: 100 % autarky, no import, a daily bill of 0 zł — in a house that buys 40 kWh a
day. What is not measured is now unknown; the PV production itself is still counted.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import json
import time
import types
from datetime import date, datetime

import pytest
from ha_stub_import import load
from test_no_battery import _EM, _States, _tick_data

co, sc, const, el, eng, adv, gw, _io = load(
    "smartinghome_nometer", "coordinator", "strategy_controller", "const", "energy_ledger",
    "autopilot_engine", "ai_advisor", "growatt_ha", "settings_io")

GROWATT = {const.CONF_INVERTER_BRAND: const.INVERTER_BRAND_GROWATT, const.CONF_HAS_BATTERY: False}
_DAY = date(2026, 12, 14)
OF_THE_HOUSE = (
    "grid_import_power", "grid_export_power", "hems_pv_surplus_power", "grid_import_daily", "grid_export_daily",
    "goodwe_net_grid_today", "goodwe_autarky_today", "goodwe_self_consumption_today",
    "goodwe_home_consumption_from_pv_today", "load_day_kwh", "load_night_kwh", "load_pv_to_home_kwh",
    "energy_import_cost_today", "energy_export_revenue_today", "energy_savings_today", "energy_net_balance_today",
)


@pytest.fixture(autouse=True)
def _no_registry(monkeypatch):
    monkeypatch.setattr(gw, "er", types.SimpleNamespace(
        async_get=lambda hass: types.SimpleNamespace(entities={}, async_get=lambda _e: None)))
    monkeypatch.setattr(co, "er", types.SimpleNamespace(
        async_get=lambda hass: types.SimpleNamespace(entities={}, async_get=lambda _e: None)), raising=False)


def _coordinator(states, sensor_map, entry=GROWATT):
    c = co.SmartingHomeCoordinator.__new__(co.SmartingHomeCoordinator)
    c.hass = types.SimpleNamespace(states=_States(states))
    c.entry = types.SimpleNamespace(data=entry)
    c._sensor_map = {**dict.fromkeys(const.SENSOR_MAP_KEYS, ""), **sensor_map}
    c._has_battery = const.has_battery(entry)
    c._is_dynamic = lambda: False
    return c


# ── is there a meter? ──


@pytest.mark.parametrize("mapped, expected", [
    ({}, False),
    ({"pv_power": "sensor.pv"}, False),
    ({"pv_power": "sensor.pv", "voltage_l1": "sensor.v"}, False),
    ({"grid_power": "sensor.grid"}, True),
    ({"load_power": "sensor.load"}, True),
    ({"voltage_l1": "sensor.v", "current_l1": "sensor.i"}, True),
    ({"grid_power": "sensor.that_never_existed"}, False),
])
def test_a_grid_meter_is_a_mapped_sensor_that_exists(mapped, expected):
    states = dict.fromkeys(("sensor.pv", "sensor.grid", "sensor.load", "sensor.v", "sensor.i"), "1")
    assert co.has_grid_meter(_coordinator(states, mapped).hass, mapped) is expected


def test_a_meter_that_is_silent_for_a_while_is_still_a_meter():
    hass = _coordinator({"sensor.grid": "unavailable"}, {}).hass
    assert co.has_grid_meter(hass, {"grid_power": "sensor.grid"}) is True


# ── the balance of the house ──


def test_unknown_grid_means_unknown_load():
    raw = _coordinator({"sensor.pv": 3000}, {"pv_power": "sensor.pv"})._read_source_sensors()
    assert float(raw[const.SENSOR_PV_POWER]) == 3000
    assert raw[const.SENSOR_LOAD_TOTAL] is None


def test_currents_of_zero_are_a_measurement():
    """Sofar: nothing flows through the connection — the house uses just what the roof gives."""
    states = {"sensor.pv": 900, "sensor.v": 235, "sensor.i": 0.0}
    c = _coordinator(states, {"pv_power": "sensor.pv", "voltage_l1": "sensor.v", "current_l1": "sensor.i"})
    raw = c._read_source_sensors()
    assert float(raw[const.SENSOR_GRID_POWER_TOTAL]) == 0
    assert float(raw[const.SENSOR_LOAD_TOTAL]) == 900


def test_silent_currents_are_not_zero():
    states = {"sensor.pv": 900, "sensor.v": 235, "sensor.i": "unavailable"}
    c = _coordinator(states, {"pv_power": "sensor.pv", "voltage_l1": "sensor.v", "current_l1": "sensor.i"})
    raw = c._read_source_sensors()
    assert raw[const.SENSOR_GRID_POWER_TOTAL] is None and raw[const.SENSOR_LOAD_TOTAL] is None


# ── what the coordinator publishes ──


def _published(metered):
    data = dict.fromkeys(OF_THE_HOUSE, 0.0)
    data.update(grid_metered=metered, hems_score=0, hems_score_details={"score": 0, "label": "Słabo"},
                energy_today={"pv_kwh": 12.4}, pv_forecast_today_total=14.0)
    co.SmartingHomeCoordinator._hide_unmeasured(data)
    return data


def test_without_a_meter_nothing_about_the_house_is_published():
    data = _published(False)
    assert {k: data[k] for k in OF_THE_HOUSE} == dict.fromkeys(OF_THE_HOUSE)
    assert data["hems_score"] is None and data["hems_score_details"]["score"] is None
    assert data["energy_today"]["pv_kwh"] == 12.4 and data["pv_forecast_today_total"] == 14.0


def test_with_a_meter_zeros_stay_zeros():
    data = _published(True)
    assert {k: data[k] for k in OF_THE_HOUSE} == dict.fromkeys(OF_THE_HOUSE, 0.0)
    assert data["hems_score"] == 0


# ── the energy of the day ──


def _counted(**counted):
    ledger = el.EnergyLedger(None, "test")
    ledger.reconcile(_DAY, counted, buy_price=1.0, sell_price=0.5, is_peak=False, elapsed_min=600, battery=False)
    return ledger.day(_DAY)


def test_pv_counted_alone_is_not_said_to_have_gone_to_the_grid():
    day = _counted(pv=12.4)
    assert day["pv"] == 12.4
    assert not day.get("pv_grid") and not day.get("pv_home") and not day.get("flow_export")


def test_a_day_with_production_only_has_no_shares():
    kpi = el.EnergyLedger.summarise(_counted(pv=12.4))
    assert kpi["pv_kwh"] == 12.4
    assert kpi["autarky_pct"] is None and kpi["self_consumption_pct"] is None
    for key in ("load_kwh", "import_kwh", "export_kwh", "import_cost_pln", "savings_pln", "pv_to_grid_kwh"):
        assert kpi[key] is None, key


def _cycle(monkeypatch, **counted):
    """One pass of the coordinator over a day that already has `counted` in the ledger."""
    async def nothing(*_a, **_k):
        return None

    now = datetime(2026, 12, 14, 10, 0)
    monkeypatch.setattr(co, "dt_util", types.SimpleNamespace(now=lambda: now))
    c = _coordinator({}, {})
    c.ledger = el.EnergyLedger(None, "test")
    c.ledger.reconcile(_DAY, counted, buy_price=1.0, sell_price=0.5, is_peak=False, elapsed_min=600, battery=False)
    c.ledger.async_load = c.ledger.async_save = nothing
    c._ledger_backfilled, c._reconcile_ts, c.pv_calibration = True, time.monotonic(), None
    c._battery_capacity_kwh = lambda: 0.0
    c._note_morning_forecast = c._note_plan_full_time = lambda *_a: None
    c.license_manager = types.SimpleNamespace(has_feature=lambda _f: False)
    data = {}
    asyncio.run(c._async_update_ledger({}, data))
    return data


def test_production_without_a_meter_does_not_stop_the_figures_of_the_day(monkeypatch):
    """A neighbour's Growatt, 14.12.2026 09:45: from 0.05 kWh on "bilans dnia" was gone and the log filled up."""
    data = _cycle(monkeypatch, pv=0.5)
    assert data["energy_today"]["pv_kwh"] == 0.5
    assert "energy_net_balance_today" in data and data["energy_net_balance_today"] is None
    assert data["load_pv_to_home_kwh"] is None                   # the figures after the balance are there too


def test_the_balance_of_a_day_with_a_meter(monkeypatch):
    data = _cycle(monkeypatch, pv=12.4, **{"import": 20.0, "export": 4.4})
    assert data["energy_net_balance_today"] == pytest.approx(4.4 * 0.5 - 20.0)


def test_the_same_day_with_a_meter():
    """The house got from the roof what was not sold (12.4 until v1.127.2 — more than was left of it)."""
    kpi = el.EnergyLedger.summarise(_counted(pv=12.4, **{"import": 20.0, "export": 4.4}))
    assert (kpi["load_kwh"], kpi["export_kwh"], kpi["pv_to_home_kwh"]) == (28.0, 4.4, 8.0)


def test_a_day_that_has_just_begun_is_a_day_of_zeros():
    assert el.EnergyLedger.summarise({})["load_kwh"] == 0


def test_daily_report_speaks_only_of_what_was_measured(monkeypatch):
    monkeypatch.setattr(co, "dt_util", types.SimpleNamespace(now=lambda: datetime(2026, 12, 14, 21)))
    c = _coordinator({}, {})
    c.alerts = types.SimpleNamespace(active=[])
    kpi = el.EnergyLedger.summarise(_counted(pv=12.4))
    title, text = c._build_daily_report({"energy_today": kpi, "hems_score_details": {"score": None}}, None)
    assert "HEMS" not in title
    assert "PV 12,4 kWh" in text
    assert "0,0 kWh" not in text and "0,00 zł" not in text
    assert "licznika sieci" in text


# ── Autopilot and AI ──


@pytest.fixture
def controller(monkeypatch):
    async def _settings(_hass):
        return {"boiler_surplus": {"enabled": False, "entity": "switch.boiler"}}

    async def _write(*_a, **_k):
        return None

    monkeypatch.setattr(_io, "read_async", _settings)
    monkeypatch.setattr(_io, "write_async", _write)
    monkeypatch.setattr(sc, "dt_util", types.SimpleNamespace(now=lambda: datetime(2026, 12, 14, 12)))
    em = _EM()
    c = sc.StrategyController(types.SimpleNamespace(
        states=_States(), bus=types.SimpleNamespace(async_fire=lambda *a, **k: None)), em)
    c._enabled, c._active_strategy = True, sc.AutopilotStrategy.MAX_SELF_CONSUMPTION
    c._inverter_agent = types.SimpleNamespace(capabilities_discovered=True)
    c._grid_cfg_ts = time.time()
    c.set_has_battery(False)
    c._update_action_statuses()
    return c, em


@pytest.mark.parametrize("method", ["execute_tick", "execute_safety_only"])
def test_an_unknown_load_does_not_make_the_whole_production_a_surplus(controller, method):
    """5 kW from the roof may all be used by the house: nothing is switched on for it."""
    c, em = controller
    result = asyncio.run(getattr(c, method)(_tick_data(pv=5000, load=None, grid=None)))
    assert "check_pv_surplus" not in [call[0] for call in em.calls]
    assert result["pv"] == 5000 and result["surplus"] is None and result.get("load") is None


def test_ai_is_not_told_that_the_house_uses_nothing():
    data = _tick_data(pv=5000, load=None, grid=None)
    ai = sc._build_ai_data({**data, "hems_pv_surplus_power": None}, {})
    assert ai["load"] is None and ai["grid_power"] is None and ai["pv_surplus"] is None
    a = adv.AIAdvisor.__new__(adv.AIAdvisor)
    a._energy_provider, a._tariff_plan = "tauron", "G11"
    text = a._build_context({**ai, "has_battery": False})
    assert "bez licznika sieci" in text
    assert "None" not in text.split("## Weather")[0] and "ZERO (brak przepływu)" not in text


def test_strategy_prompt_without_a_meter_says_so():
    data = {"pv_power": 3000, "load": None, "grid_power": None, "pv_surplus": None, "has_battery": False}
    strategy = sc.AutopilotStrategy.MAX_SELF_CONSUMPTION
    prompt = eng.build_autopilot_ai_prompt(strategy, data, eng.AutopilotEngine().estimate_strategy(strategy, data))
    assert "NO GRID METER" in prompt
    assert "None" not in json.dumps([line for line in prompt.splitlines() if "oad" in line or "rid" in line])
