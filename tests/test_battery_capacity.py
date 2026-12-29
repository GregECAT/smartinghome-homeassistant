"""The capacity of the battery of this house (2026-12-13).

Every house was planned and shown with 10.2 kWh, the battery of the author: the planner and the
panel read a setting nothing could write, the entity mapped in the wizard was read by nobody and
the rest had the number built in. Now one value — the setting, else the mapped entity, else
10.2 kWh — reaches the planner, the energy ledger, the AI and the panel.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import re
import time
import types
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from ha_stub_import import load
from test_no_battery import _clock, _EM, _States, _tick_data

bc, co, sc, const, el, eng, adv, em_mod, cron, arb, ws, _io, *_imported_by_the_planner = load(
    "smartinghome_capacity", "battery_capacity", "coordinator", "strategy_controller", "const", "energy_ledger",
    "autopilot_engine", "ai_advisor", "energy_manager", "cron_scheduler", "arbitrage", "ws_api", "settings_io",
    "pstryk_ha", "deposit_service", "pv_calibration",
)

SOURCES = Path(co.__file__).parent
NOW = datetime(2026, 12, 14, 12, 10)
ENTITY = "sensor.storage_size"

# (settings, reading of the mapped entity as (value, unit), kWh) — the panel is tested with the same list
CASES = [
    ({}, None, 10.2),
    ({"battery_capacity_kwh": 14.2}, None, 14.2),
    ({"battery_capacity_kwh": "7.68"}, None, 7.68),
    ({"battery_capacity_kwh": 14.2}, ("16", "kWh"), 14.2),
    ({"battery_capacity_kwh": None}, ("16", "kWh"), 16.0),   # the field was cleared
    ({}, ("15360", "Wh"), 15.36),
    ({}, ("200", "Ah"), 10.2),                               # no energy without the voltage
    ({}, ("20", None), 10.2),
    ({}, ("unavailable", "kWh"), 10.2),
    ({}, ("nan", "kWh"), 10.2),
    ({}, ("0", "kWh"), 10.2),
    ({"battery_capacity_kwh": 10240}, None, 10.2),           # Wh typed into the field
    ({"battery_capacity_kwh": 10240}, ("16", "kWh"), 16.0),
    ({"battery_capacity_kwh": 0}, None, 10.2),
    ({"battery_capacity_kwh": -5}, None, 10.2),
    ({"battery_capacity_kwh": "dużo"}, None, 10.2),
]


def _state(reading):
    value, unit = reading
    return value, ({} if unit is None else {"unit_of_measurement": unit})


@pytest.mark.parametrize("settings, reading, expected", CASES)
def test_the_setting_then_the_mapped_entity_then_the_default(settings, reading, expected):
    state = None if reading is None else _States({ENTITY: _state(reading)}).get(ENTITY)
    assert bc.battery_capacity_kwh(settings, state) == pytest.approx(expected)


def test_settings_that_were_not_read_yet_are_the_default():
    assert bc.battery_capacity_kwh(None) == 10.2


@pytest.mark.parametrize("data, expected", [
    ({"battery_capacity_kwh": 20.0}, 20.0),
    ({"battery_capacity_kwh": None}, 10.2),   # a house without a battery
    ({}, 10.2),
])
def test_the_readers_take_it_from_the_data_of_the_cycle(data, expected):
    assert bc.capacity_in(data) == expected


# ── coordinator ──


def _coordinator(settings=None, reading=None, battery=True):
    entry = {const.CONF_INVERTER_BRAND: const.INVERTER_BRAND_GROWATT, const.CONF_HAS_BATTERY: battery,
             const.CONF_SENSOR_MAP: {"battery_capacity_kwh": ENTITY} if reading else {}}
    c = co.SmartingHomeCoordinator.__new__(co.SmartingHomeCoordinator)
    c.hass = types.SimpleNamespace(states=_States({ENTITY: _state(reading)} if reading else {}))
    c.entry = types.SimpleNamespace(data=entry)
    c._sensor_map = co.build_sensor_map(None, entry)
    c._has_battery = const.has_battery(entry)
    c._is_dynamic = lambda: False
    c._forecast_settings = settings or {}
    c._strategy_controller = None
    return c


def _derived(c, soc=55.0):
    data: dict = {}
    c._compute_battery(data, {}, soc, 500.0)
    return data


@pytest.mark.parametrize("house, kwh, runtime", [
    ({}, 5.1, 10.2),
    ({"settings": {"battery_capacity_kwh": 20}}, 10.0, 20.0),
    ({"reading": ("5120", "Wh")}, 2.56, 5.1),
])
def test_the_energy_in_the_battery_is_that_of_this_battery(house, kwh, runtime):
    data = _derived(_coordinator(**house))
    assert (data["goodwe_battery_energy_available"], data["goodwe_battery_runtime"]) == (kwh, runtime)


@pytest.mark.parametrize("house, full, now, kwh", [
    ({}, 8.87, 4.16, 5.1),
    ({"settings": {"battery_capacity_kwh": 20}}, 17.4, 8.0, 10.0),
    ({"settings": {"battery_capacity_kwh": 20}, "battery": False}, 0.0, 0.0, 0.0),
])
def test_the_arbitrage_potential_is_that_of_this_battery(house, full, now, kwh):
    data = _coordinator(**house)._compute_rce(
        {const.SENSOR_RCE_PRICE: "300", const.SENSOR_BATTERY_SOC: "55"}, {"g13_current_zone": const.G13Zone.OFF_PEAK})
    assert data["g13_battery_arbitrage_potential"] == full
    assert data["arbitrage_available_kwh"] == kwh
    assert data["arbitrage_potential_now"] == pytest.approx(now, abs=0.11)


def test_the_cycle_carries_the_capacity_for_the_rest_of_the_integration():
    assert _derived(_coordinator({"battery_capacity_kwh": 20}))["battery_capacity_kwh"] == 20
    assert _derived(_coordinator())["battery_capacity_kwh"] == 10.2
    assert "battery_capacity_kwh" not in _derived(_coordinator({"battery_capacity_kwh": 20}, battery=False))


def test_a_mapped_entity_silent_for_a_while_keeps_its_last_value():
    """An inverter that restarts does not change the size of the battery."""
    c = _coordinator(reading=("16", "kWh"))
    assert c._battery_capacity_kwh() == 16
    c.hass.states[ENTITY] = ("unavailable", {"unit_of_measurement": "kWh"})
    assert c._battery_capacity_kwh() == 16
    del c.hass.states[ENTITY]
    assert c._battery_capacity_kwh() == 16


def test_another_mapping_does_not_keep_the_value_of_the_old_one():
    c = _coordinator(reading=("16", "kWh"))
    assert c._battery_capacity_kwh() == 16
    c.update_sensor_map("battery_capacity_kwh", "sensor.other")
    assert c._battery_capacity_kwh() == 10.2
    c.update_sensor_map("battery_capacity_kwh", "")
    assert c._battery_capacity_kwh() == 10.2


def test_the_settings_are_read_before_the_first_numbers_are_computed():
    """Otherwise the first cycle after a start, or after a save, has the old battery."""
    source = (SOURCES / "coordinator.py").read_text(encoding="utf-8").split("async def _async_update_data")[1]
    assert source.index("await self._async_refresh_settings()") < source.index("self._compute_derived(raw)")


def test_the_settings_are_kept_for_five_minutes_unless_something_was_saved(monkeypatch):
    reads = []

    async def _read(_hass):
        reads.append(1)
        return {"battery_capacity_kwh": 10 + len(reads)}

    monkeypatch.setattr(co, "settings_read_async", _read)
    c = _coordinator()
    c._forecast_settings_ts = 0.0
    for _ in range(3):
        asyncio.run(c._async_refresh_settings())
    assert len(reads) == 1 and c._battery_capacity_kwh() == 11
    c.forget_settings()
    asyncio.run(c._async_refresh_settings())
    assert len(reads) == 2 and c._battery_capacity_kwh() == 12


# ── energy ledger ──


def _day_of(c):
    """A day on which the battery took 5 kWh, gave 1 kWh back and gained 20 % of SOC."""
    ledger = c.ledger = el.EnergyLedger(None, "test")
    start = datetime(2026, 12, 14, 8)
    for minute in range(301):
        charging = minute < 240
        ledger.update(el.Sample(
            ts=start + timedelta(minutes=minute), pv_w=2000, bat_w=-1250 if charging else 1000, grid_w=0,
            soc=40 + min(minute, 240) / 12, buy_price=1.0, sell_price=0.3, is_peak=False, sun_up=True,
        ), c._battery_capacity_kwh())
    return ledger.summarise(ledger.day(start.date()))


@pytest.mark.parametrize("settings, efficiency", [({}, 60.8), ({"battery_capacity_kwh": 18}, 92.0)])
def test_the_ledger_counts_the_stored_energy_with_the_capacity_of_this_battery(settings, efficiency):
    """(1 kWh out + 20 % of the battery) ÷ 5 kWh in: 20 % of 10.2 kWh is not 20 % of 18 kWh."""
    assert _day_of(_coordinator(settings))["battery_efficiency_pct"] == pytest.approx(efficiency, abs=0.5)


# ── planner (💰 Max Zysk) ──


@pytest.fixture
def plan_of(monkeypatch):
    """The plan the Autopilot makes for a house with this data (and these saved settings)."""
    monkeypatch.setattr(sc, "dt_util", types.SimpleNamespace(now=lambda: NOW))

    def make(data=None, settings=None, soc=60.0):
        async def _read(_hass):
            return settings or {}

        async def _write(*_a, **_k):
            return None

        async def _job(func, *args):
            return func(*args)

        async def _no_history(_now):
            return [None] * 24

        monkeypatch.setattr(_io, "read_async", _read)
        monkeypatch.setattr(_io, "write_async", _write)
        c = sc.StrategyController(types.SimpleNamespace(
            states=_States(), data={}, async_add_executor_job=_job, async_create_task=lambda coro: coro.close(),
            bus=types.SimpleNamespace(async_fire=lambda *a, **k: None)), _EM())
        c._recorder_load_profile = _no_history
        asyncio.run(c._compute_arbitrage_plan(soc, {**_tick_data(pv=0, load=1000, grid=-1000, soc=soc), **(data or {})}, NOW, ()))
        return c

    return make


def _size_of_the_battery(plan):
    """kWh of 100 %, from the hours in which the plan moves energy."""
    moved = [(h.battery_kwh, h.soc_end - h.soc_start) for h in plan.hours if abs(h.battery_kwh) > 0.5]
    assert moved, "the plan does not use the battery"
    return sum(abs(kwh) for kwh, _ in moved) / sum(abs(soc) for _, soc in moved) * 100


@pytest.mark.parametrize("data, kwh", [({}, 10.2), ({"battery_capacity_kwh": 20.0}, 20.0), ({"battery_capacity_kwh": 5.12}, 5.12)])
def test_the_plan_is_made_for_the_battery_of_this_house(plan_of, data, kwh):
    c = plan_of(data)
    assert c._arb_status["params"]["capacity_kwh"] == kwh
    assert _size_of_the_battery(c._arb_plan) == pytest.approx(kwh, rel=0.03)


def test_the_buffer_of_the_peak_sale_fits_a_small_battery(plan_of):
    """The buffer was limited to half of 10.2 kWh, more than a whole small battery."""
    settings = {"arbitrage_params": {"peak_sell_buffer_kwh": 5}}
    assert plan_of({"battery_capacity_kwh": 5.0}, settings)._arb_params.peak_sell_buffer_kwh == 2.5
    assert plan_of({}, settings)._arb_params.peak_sell_buffer_kwh == 5


def _thirty_hours():
    start = datetime(2026, 12, 14)
    return [arb.HourInput(
        start=start + timedelta(minutes=30 * k), duration=0.5, buy=1.4 if 16 <= k / 2 % 24 < 21 else 0.63,
        sell=0.4, load_kwh=0.5, pv_kwh=0.4 * (9 <= k / 2 % 24 < 15)) for k in range(60)]


def test_a_big_battery_does_not_stop_home_assistant():
    """Twenty times the battery took a hundred times longer: a minute on a Raspberry Pi."""
    def seconds(kwh):
        best = 1e9
        for _ in range(2):
            t0 = time.perf_counter()
            arb.optimize(50, _thirty_hours(), arb.ArbitrageParams(capacity_kwh=kwh))
            best = min(best, time.perf_counter() - t0)
        return best

    assert seconds(200) < 45 * seconds(10)


def test_grid_charging_before_the_peak_asks_for_the_energy_of_this_battery(plan_of):
    c = plan_of()
    forecast = {"pv_forecast_remaining_today_total": 8.0}
    assert c._should_grid_charge_before_peak(50, 500, 900, forecast) is False, "8 kWh of sun fill 10.2 kWh"
    assert c._should_grid_charge_before_peak(50, 500, 900, {**forecast, "battery_capacity_kwh": 30.0}) is True


# ── a saved capacity works at once ──


def test_saving_the_capacity_makes_a_new_plan():
    done = []
    house = {
        "coordinator": types.SimpleNamespace(forget_settings=lambda: done.append("settings")),
        "strategy_controller": types.SimpleNamespace(invalidate_arbitrage_plan=lambda: done.append("plan")),
    }
    hass = types.SimpleNamespace(data={const.DOMAIN: {"entry": house, "other": True}})
    asyncio.run(ws.apply_to_controllers(hass, {"pv_labels": {}}))
    assert done == []
    asyncio.run(ws.apply_to_controllers(hass, {"battery_capacity_kwh": 20}))
    assert sorted(done) == ["plan", "settings"]


def test_a_saved_meter_is_used_from_the_next_cycle():
    done = []
    house = {"coordinator": types.SimpleNamespace(forget_settings=lambda: done.append("settings"))}
    hass = types.SimpleNamespace(data={const.DOMAIN: {"entry": house}})
    asyncio.run(ws.apply_to_controllers(hass, {"meter": {"power_sign": "unsigned"}}))
    assert done == ["settings"]


def test_only_an_administrator_changes_what_the_autopilot_plans_with():
    assert "battery_capacity_kwh" in ws.ADMIN_SETTINGS


# ── AI ──


@pytest.mark.parametrize("data, text", [({}, "10.2 kWh"), ({"battery_capacity_kwh": 20.0}, "20.0 kWh")])
def test_the_ai_is_told_the_capacity_of_this_battery(data, text):
    ai_data = {**sc._build_ai_data({**_tick_data(soc=50), **data}, {}), "daily_balance": {}}
    strategy = sc.AutopilotStrategy.MAX_SELF_CONSUMPTION
    plan = eng.AutopilotEngine(bc.capacity_in(data)).estimate_strategy(strategy, ai_data)
    assert f"Battery Capacity: {text}" in eng.build_autopilot_ai_prompt(strategy, ai_data, plan)
    assert f"Battery Capacity: {text}" in eng.build_ai_controller_prompt(ai_data, "", {}, strategy.value, [])
    assert f"Battery: {text}" in eng.build_ai_strategist_prompt(ai_data, plan, "", {}, strategy.value, [])


def test_the_estimate_fills_the_battery_of_this_house(monkeypatch):
    """The same sun fills a small battery to the top and a big one only partly."""
    monkeypatch.setattr(eng, "datetime", _clock(8))
    data = {"pv_power": 500, "load": 300, "forecast_today": 25, "battery_soc": 20}
    strategy = sc.AutopilotStrategy.MAX_SELF_CONSUMPTION
    plans = {kwh: eng.AutopilotEngine(kwh).estimate_strategy(strategy, data) for kwh in (5.0, 10.2, 40.0)}
    top = {kwh: max(h["soc_end"] for h in plan["hourly_plan"]) for kwh, plan in plans.items()}
    assert top[5.0] >= top[10.2] > top[40.0]
    assert eng.AutopilotEngine().estimate_strategy(strategy, data)["net_savings"] == plans[10.2]["net_savings"]


def test_the_strategist_estimates_with_the_capacity_of_this_battery(plan_of, monkeypatch):
    sizes = []
    real = eng.AutopilotEngine

    class _Engine(real):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            sizes.append(self._capacity_kwh)

    async def _ask(*_a, **_k):
        return None

    monkeypatch.setattr(eng, "AutopilotEngine", _Engine)
    c = plan_of()
    c._em.loads = {}
    c._ai = types.SimpleNamespace(ask_controller=_ask)
    c._inverter_agent = types.SimpleNamespace(format_status_for_prompt=lambda: "")
    for data in ({}, {"battery_capacity_kwh": 20.0}):
        asyncio.run(c._run_ai_strategist({**_tick_data(soc=50), **data}))
    assert sizes == [10.2, 20.0]


@pytest.mark.parametrize("data, text", [({}, "- Capacity: 10.2 kWh"), ({"battery_capacity_kwh": 20.0}, "- Capacity: 20.0 kWh")])
def test_the_advisor_knows_the_capacity_of_this_battery(data, text):
    a = adv.AIAdvisor.__new__(adv.AIAdvisor)
    a._energy_provider, a._tariff_plan = "tauron", "G11"
    s = cron.AICronScheduler.__new__(cron.AICronScheduler)
    s.hass = types.SimpleNamespace(states=_States())
    assert text in a._build_context({**s._map_data({**_tick_data(soc=50), **data}), "pv_power": 3000}).splitlines()


@pytest.mark.parametrize("capacity, profit", [({}, 8.87), ({"capacity_kwh": 20.0}, 17.4)])
def test_the_profit_of_the_night_is_that_of_this_battery(capacity, profit):
    em = em_mod.EnergyManager.__new__(em_mod.EnergyManager)
    em._current_mode = None

    async def _enable():
        return None

    em._enable_charging = _enable
    result = asyncio.run(em.check_night_arbitrage(soc=20, hour=23, forecast_tomorrow=0.5, **capacity))
    assert result["potential_profit"] == profit


# ── one place ──


def test_nobody_else_has_the_capacity_built_in():
    """A new use of the constant would again show 10.2 kWh in every house."""
    users = {p.name for p in SOURCES.glob("*.py")
             if re.search(r"DEFAULT_BATTERY_CAPACITY|sensor\.battery_capacity|battery_capacity_wh", p.read_text(encoding="utf-8"))}
    assert users == {"const.py", "battery_capacity.py"}


def test_every_question_to_the_ai_carries_the_capacity():
    """services.py builds the data of the AI by hand in several places."""
    source = (SOURCES / "services.py").read_text(encoding="utf-8")
    assert source.count('"battery_capacity_kwh": capacity_in(data)') == source.count("ai_data = {") > 0
