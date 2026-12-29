"""PV installation without a battery (2026-12-13, a neighbour's Growatt string inverter).

Until v1.120.3 the missing SOC was read as 0 %: the panel said "EMERGENCY: SOC < 20% —
Force charging battery NOW", the Autopilot waited for the inverter for ever, the energy
ledger counted nothing and the night (a string inverter switches off) raised an alarm.
A battery that is only unavailable for a while must still stop the Autopilot.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import json
import time
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from ha_stub_import import load

co, sc, const, ae, el, eng, adv, cf, bs, em_mod, lg, _io, _heating, gw = load(
    "smartinghome_nobat", "coordinator", "strategy_controller", "const", "alert_engine",
    "energy_ledger", "autopilot_engine", "ai_advisor", "config_flow", "boiler_surplus", "energy_manager",
    "load_guard", "settings_io", "heating_ha", "growatt_ha",
)

GROWATT = {const.CONF_INVERTER_BRAND: const.INVERTER_BRAND_GROWATT}
WITHOUT = {**GROWATT, const.CONF_HAS_BATTERY: False}


class _States(dict):
    """entity_id → state, or (state, attributes)."""

    def get(self, entity_id, default=None):
        value = super().get(entity_id)
        if value is None:
            return None
        state, attributes = value if isinstance(value, tuple) else (value, {})
        return types.SimpleNamespace(state=str(state), attributes=attributes)


_DAY = ("above_horizon", {"elevation": 16.2})
_DUSK = ("above_horizon", {"elevation": 3.1})
_NIGHT = ("below_horizon", {"elevation": -20.0})


# ── which installations have a battery ──


@pytest.mark.parametrize("entry, expected", [
    ({}, True),                       # entries from before the question existed
    (GROWATT, True),
    (WITHOUT, False),
    ({const.CONF_INVERTER_BRAND: const.INVERTER_BRAND_NONE}, False),  # meter only
])
def test_has_battery(entry, expected):
    assert const.has_battery(entry) is expected


def test_wizard_asks_about_the_battery():
    flow = cf.SmartingHomeConfigFlow()
    flow.async_show_form = lambda **kw: kw
    form = asyncio.run(flow.async_step_inverter())
    fields = {m.key: m for m in form["data_schema"].schema}
    assert fields[const.CONF_HAS_BATTERY].default is True
    asyncio.run(flow.async_step_inverter({const.CONF_HAS_BATTERY: False}))
    assert flow._data[const.CONF_HAS_BATTERY] is False


def test_options_change_the_battery_answer():
    entry = types.SimpleNamespace(data={**WITHOUT, const.CONF_SENSOR_MAP: {}})
    flow = cf.SmartingHomeOptionsFlow(entry)
    saved = {}
    flow.hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(
        async_update_entry=lambda _entry, data: saved.update(data)))
    flow.async_show_form = lambda **kw: kw
    flow.async_create_entry = lambda **kw: kw
    form = asyncio.run(flow.async_step_inverter_brand())
    fields = {m.key: m for m in form["data_schema"].schema}
    assert fields[const.CONF_HAS_BATTERY].default is False
    asyncio.run(flow.async_step_inverter_brand(
        {const.CONF_INVERTER_BRAND: "growatt", const.CONF_HAS_BATTERY: True}))
    assert saved[const.CONF_HAS_BATTERY] is True


@pytest.mark.parametrize("name", ["strings.json", "translations/pl.json", "translations/en.json"])
def test_battery_question_has_a_label(name):
    path = Path(__file__).resolve().parents[1] / "custom_components" / "smartinghome" / name
    texts = json.loads(path.read_text(encoding="utf-8"))
    for step in (texts["config"]["step"]["inverter"], texts["options"]["step"]["inverter_brand"]):
        assert step["data"][const.CONF_HAS_BATTERY]


# ── coordinator ──


@pytest.fixture(autouse=True)
def _no_growatt_cloud(monkeypatch):
    """The coordinator looks for the sensors of the Growatt cloud; this house has none."""
    registry = types.SimpleNamespace(entities={}, async_get=lambda _e: None)
    monkeypatch.setattr(gw, "er", types.SimpleNamespace(async_get=lambda _hass: registry))


def _coordinator(entry, states=None):
    c = co.SmartingHomeCoordinator.__new__(co.SmartingHomeCoordinator)
    c.hass = types.SimpleNamespace(states=_States(states or {}))
    c.entry = types.SimpleNamespace(data=entry)
    c._sensor_map = co.build_sensor_map(None, entry)
    c._has_battery = const.has_battery(entry)
    c._is_dynamic = lambda: False
    return c


_PV_DAY = {"sensor.growatt_pv_power": 3000, "sensor.growatt_grid_power": 2400}


def test_readings_without_battery_have_zero_power_and_no_soc():
    raw = _coordinator(WITHOUT, _PV_DAY)._read_source_sensors()
    assert float(raw[const.SENSOR_BATTERY_POWER]) == 0
    assert raw[const.SENSOR_BATTERY_SOC] is None
    assert float(raw[const.SENSOR_LOAD_TOTAL]) == 600  # balance: 3000 + 0 − 2400


def test_inverter_reporting_an_empty_battery_input_is_ignored():
    """A hybrid inverter without a battery still publishes SOC 0 %."""
    states = {**_PV_DAY, "sensor.growatt_battery_soc": 0, "sensor.growatt_battery_power": -3}
    raw = _coordinator(WITHOUT, states)._read_source_sensors()
    assert raw[const.SENSOR_BATTERY_SOC] is None
    assert float(raw[const.SENSOR_BATTERY_POWER]) == 0


def test_unavailable_battery_stays_unknown_with_a_battery():
    raw = _coordinator(GROWATT, _PV_DAY)._read_source_sensors()
    assert raw[const.SENSOR_BATTERY_POWER] is None and raw[const.SENSOR_BATTERY_SOC] is None


@pytest.mark.parametrize("sun", [_DUSK, _NIGHT, "below_horizon"])
def test_string_inverter_asleep_gives_zero_pv(sun):
    """It switches off in the dark: the house still runs, from the grid, and is paid for."""
    states = {"sun.sun": sun, "sensor.growatt_pv_power": "unavailable", "sensor.growatt_grid_power": -700}
    raw = _coordinator(WITHOUT, states)._read_source_sensors()
    assert float(raw[const.SENSOR_PV_POWER]) == 0
    assert float(raw[const.SENSOR_LOAD_TOTAL]) == 700


@pytest.mark.parametrize("entry, sun", [(WITHOUT, _DAY), (GROWATT, _NIGHT), (WITHOUT, None)])
def test_inverter_silent_when_it_should_work_stays_unknown(entry, sun):
    states = {"sun.sun": sun, "sensor.growatt_pv_power": "unavailable"}
    assert _coordinator(entry, states)._read_source_sensors()[const.SENSOR_PV_POWER] is None


def test_derived_battery_values_are_empty_without_a_battery():
    c = _coordinator(WITHOUT)
    data: dict = {}
    c._compute_battery(data, {}, 0.0, 500.0)
    assert set(data) == {
        "goodwe_battery_energy_available", "goodwe_battery_runtime", "battery_soh",
        "battery_charge_limit_a", "battery_discharge_limit_a", "battery_health_score"}
    assert set(data.values()) == {None}


def test_derived_battery_values_with_a_battery():
    data: dict = {}
    raw = {const.SENSOR_BATTERY_SOH: "95", const.SENSOR_BATTERY_CHARGE_LIMIT: "25"}
    _coordinator(GROWATT)._compute_battery(data, raw, 55.0, 500.0)
    assert data["goodwe_battery_energy_available"] == 5.1
    assert data["goodwe_battery_runtime"] == 10.2
    assert (data["battery_soh"], data["battery_health_score"], data["battery_charge_limit_a"]) == (95, "good", 25)


def _noon(zone, **raw):
    return {const.SENSOR_RCE_PRICE: "300", **raw}, {"g13_current_zone": zone}


@pytest.mark.parametrize("zone", list(const.G13Zone))
@pytest.mark.parametrize("rce", ["-20", "300", "700"])
def test_recommendation_without_battery_never_mentions_one(zone, rce):
    c = _coordinator(WITHOUT)
    for pv in ("0", "3000"):
        raw, data = _noon(zone, **{const.SENSOR_RCE_PRICE: rce, const.SENSOR_PV_POWER: pv})
        text = c._compute_recommendation(raw, data, 0.0, datetime(2026, 12, 14, 17))
        assert text and not any(w in text.lower() for w in ("battery", "soc", "charg", "emergency"))


def test_low_battery_is_still_an_emergency():
    raw, data = _noon(const.G13Zone.OFF_PEAK)
    text = _coordinator(GROWATT)._compute_recommendation(raw, data, 10.0, datetime(2026, 12, 14, 12))
    assert "EMERGENCY" in text


def test_system_status_shows_soc_only_with_a_battery():
    raw = {const.SENSOR_PV_POWER: "3000", const.SENSOR_GRID_POWER_TOTAL: "2400"}
    assert _coordinator(WITHOUT)._compute_system_status(raw, 0.0) == "PV: 3000W | Exporting: 2400W"
    assert _coordinator(GROWATT)._compute_system_status(raw, 55.0).endswith("SOC: 55%")
    assert _coordinator(WITHOUT)._compute_system_status({}, 0.0) == "System idle"


def test_next_arbitrage_action_without_battery():
    text = _coordinator(WITHOUT)._compute_next_arb_action(const.G13Zone.OFF_PEAK, 0.0, datetime(2026, 12, 14, 12))
    assert text == "Instalacja bez magazynu energii — bez arbitrażu"


def test_daily_report_calls_the_peak_share_by_its_source(monkeypatch):
    """Without a battery the house in an expensive hour is off the grid thanks to PV."""
    monkeypatch.setattr(co, "dt_util", types.SimpleNamespace(now=lambda: datetime(2026, 12, 14, 21)))
    for entry, words in ((WITHOUT, "szczyt bez sieci 40%"), (GROWATT, "szczyt z baterii 40%")):
        c = _coordinator(entry)
        c.alerts = types.SimpleNamespace(active=[])
        _title, text = c._build_daily_report({"energy_today": {"peak_battery_pct": 40.0}}, None)
        assert words in text


# ── energy ledger ──


_UTC = timezone.utc
_TODAY = date(2026, 12, 14)


def _ledger():
    return el.EnergyLedger(None, "test")


def test_ledger_entities_leave_the_battery_out():
    assert not {"bat", "soc"} & set(_coordinator(WITHOUT)._ledger_entities())
    assert {"bat", "soc"} <= set(_coordinator(GROWATT)._ledger_entities())


def _backfill(monkeypatch, entity_ids, states, sun_up=True):
    """Rebuild one day from recorder states given as {entity_id: [(minute, value), …]}."""
    start = datetime(2026, 12, 14, tzinfo=_UTC)
    rows = {
        eid: [types.SimpleNamespace(state=str(v), last_updated=start + timedelta(minutes=m)) for m, v in points]
        for eid, points in states.items()
    }

    class _Recorder:
        async def async_add_executor_job(self, *_args):
            return rows

    recorder = types.ModuleType("homeassistant.components.recorder")
    recorder.get_instance = lambda _hass: _Recorder()
    recorder.history = types.SimpleNamespace(get_significant_states=None)
    for name in ("homeassistant", "homeassistant.components"):
        monkeypatch.setitem(__import__("sys").modules, name, types.ModuleType(name))
    monkeypatch.setitem(__import__("sys").modules, "homeassistant.components.recorder", recorder)
    monkeypatch.setattr(el, "dt_util", types.SimpleNamespace(
        start_of_local_day=lambda _d: start, now=lambda: start + timedelta(hours=2), as_local=lambda t: t))
    monkeypatch.setattr(el, "_sun_checker", lambda _hass: lambda _t: sun_up)
    ledger = _ledger()
    ok = asyncio.run(ledger.async_backfill_day(_TODAY, entity_ids, lambda *_a: (1.0, 0.5, False), 10.0))
    return ok, ledger.day(_TODAY)


_PV = [(m, 3000) for m in range(0, 120, 5)]
_GRID = [(m, 2400) for m in range(0, 120, 5)]


def test_history_is_counted_without_a_battery(monkeypatch):
    ok, day = _backfill(monkeypatch, {"pv": "pv", "grid": "grid"}, {"pv": _PV, "grid": _GRID})
    assert ok
    assert day["pv"] == pytest.approx(6.0, abs=0.2) and day["load"] == pytest.approx(1.2, abs=0.1)


def test_history_with_an_unmapped_battery_stays_a_gap(monkeypatch):
    ids = {"pv": "pv", "grid": "grid", "bat": "bat"}
    _ok, day = _backfill(monkeypatch, ids, {"pv": _PV, "grid": _GRID})
    assert day.get("load", 0.0) == 0


def test_history_of_a_night_with_the_inverter_asleep_counts_the_grid(monkeypatch):
    states = {"pv": [(m, "unavailable" if m % 10 else 0) for m in range(0, 120, 5)],
              "grid": [(m, -600) for m in range(0, 120, 5)]}
    _ok, day = _backfill(monkeypatch, {"pv": "pv", "grid": "grid"}, states, sun_up=False)
    assert day["load"] == pytest.approx(1.2, abs=0.1)


def test_gap_filled_from_counters_gives_nothing_to_a_battery():
    """The counters of a battery-less inverter: no load counter, or one that disagrees."""
    for counted in ({"pv": 5.0, "import": 1.0, "export": 4.0},
                    {"pv": 5.0, "import": 1.0, "export": 4.0, "load": 3.5}):
        ledger = _ledger()
        ledger.reconcile(_TODAY, counted, buy_price=1.0, sell_price=0.5, is_peak=False,
                         elapsed_min=600, battery=False)
        day = ledger.day(_TODAY)
        assert day["load"] == 2.0  # 5 + 1 − 4
        assert day.get("charge", 0) == day.get("discharge", 0) == day.get("bat_home", 0) == 0
        assert (day["pv_home"], day["grid_home"]) == (2.0, 0.0) or day["pv_home"] + day["grid_home"] == 2.0


def test_battery_counters_are_not_read_without_a_battery():
    states = {"sensor.total_battery_charge": 10, "sensor.total_battery_discharge": 9}
    assert not {"charge", "discharge"} & set(_coordinator(WITHOUT, states)._lifetime_counters())
    assert _coordinator(GROWATT, states)._lifetime_counters()["charge"]


# ── Autopilot ──


class _EM:
    """EnergyManager double: records every command."""

    in_startup_grace = False
    intent = "general"
    export_cap_w = None
    boiler_owned_elsewhere = False
    _voltage_cascade_active = False

    def __init__(self):
        self.calls: list[tuple] = []

    def ems_state(self):
        return "auto"

    def current_export_limit(self):
        return 10000

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        async def _call(*args, **kwargs):
            self.calls.append((name, *args))

        return _call


@pytest.fixture
def controller(monkeypatch):
    async def _settings(_hass):
        return {"voltage_guard": {"enabled": True},
                "boiler_surplus": {"enabled": False, "entity": "switch.boiler"},
                "peak_load_control": {"devices": []}}

    async def _write(*_a, **_k):
        return None

    monkeypatch.setattr(_io, "read_async", _settings)
    monkeypatch.setattr(_io, "write_async", _write)
    monkeypatch.setattr(sc, "dt_util", types.SimpleNamespace(now=lambda: datetime(2026, 12, 14, 12)))

    def make(battery: bool, strategy=sc.AutopilotStrategy.MAX_SELF_CONSUMPTION):
        hass = types.SimpleNamespace(
            states=_States(), bus=types.SimpleNamespace(async_fire=lambda *a, **k: None))
        em = _EM()
        c = sc.StrategyController(hass, em)
        c._enabled, c._active_strategy = True, strategy
        c._inverter_agent = types.SimpleNamespace(capabilities_discovered=True)
        c._grid_cfg_ts = time.time()
        c.set_has_battery(battery)
        c._update_action_statuses()
        return c, em

    return make


def _tick_data(pv=3000, load=500, grid=2500, soc=None, battery="0"):
    return {const.SENSOR_PV_POWER: pv, const.SENSOR_LOAD_TOTAL: load, const.SENSOR_GRID_POWER_TOTAL: grid,
            const.SENSOR_BATTERY_SOC: soc, const.SENSOR_BATTERY_POWER: battery,
            const.SENSOR_GRID_VOLTAGE_L1: 235, const.SENSOR_RCE_PRICE: 300}


def _offline(result):
    return any("Brak danych z falownika" in a for a in result["actions"])


@pytest.mark.parametrize("method", ["execute_tick", "execute_safety_only"])
def test_autopilot_works_without_a_battery(controller, method):
    c, em = controller(battery=False)
    result = asyncio.run(getattr(c, method)(_tick_data()))
    assert not _offline(result)
    assert result["soc"] is None and result["pv"] == 3000
    assert ("check_pv_surplus", 2500, 100.0) in em.calls  # loads still run on the surplus


@pytest.mark.parametrize("method", ["execute_tick", "execute_safety_only"])
def test_autopilot_still_stops_when_a_battery_is_unavailable(controller, method):
    c, em = controller(battery=True)
    assert _offline(asyncio.run(getattr(c, method)(_tick_data(battery=None))))
    assert em.calls == []


def test_autopilot_without_battery_waits_when_pv_and_grid_are_unknown(controller):
    c, em = controller(battery=False)
    assert _offline(asyncio.run(c.execute_tick(_tick_data(pv=None, grid=None))))
    assert em.calls == []


_BATTERY_COMMANDS = {
    "charge_pv_only", "charge_from_grid", "battery_to_home", "set_general_mode", "force_charge",
    "force_discharge", "_enable_charging", "_disable_charging", "_set_dod",
}


@pytest.mark.parametrize("strategy", list(sc.AutopilotStrategy))
@pytest.mark.parametrize("method", ["execute_tick", "execute_safety_only"])
def test_no_strategy_commands_a_battery_that_is_not_there(controller, monkeypatch, strategy, method):
    for hour in (3, 8, 12, 18):  # every G13 zone, with and without sun
        monkeypatch.setattr(sc, "datetime", _clock(hour))
        hot = {"inverter_thermal_status": "critical", "battery_health_score": "critical"}
        for data in (_tick_data(), _tick_data(pv=0, load=3000, grid=-3000), {**_tick_data(), **hot}):
            c, em = controller(battery=False, strategy=strategy)
            asyncio.run(getattr(c, method)(data))
            assert not _BATTERY_COMMANDS & {call[0] for call in em.calls}, (hour, data)


def _clock(hour):
    class _Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 14, hour, 30)  # a Monday

    return _Now


@pytest.mark.parametrize("battery", [True, False])
def test_legacy_voltage_cascade_charges_only_an_existing_battery(battery):
    em = em_mod.EnergyManager.__new__(em_mod.EnergyManager)
    em.has_battery = battery
    em.loads = {"boiler": "switch.boiler", "ac": "switch.ac"}
    em._voltage_cascade_active = False
    calls = []
    for name in ("_enable_charging", "_switch_on"):
        setattr(em, name, _recorder(name, calls))
    result = asyncio.run(em.check_voltage_protection(255, 240, 240, 100))
    assert ("_enable_charging" in calls) is battery
    assert "_switch_on" in calls
    assert ("battery_charging_restored" in result["actions"]) is battery


def _recorder(name, calls):
    async def _call(*_args):
        calls.append(name)

    return _call


def test_battery_actions_are_idle_without_a_battery(controller):
    c, _ = controller(battery=False, strategy=sc.AutopilotStrategy.AI_FULL_AUTONOMY)
    asyncio.run(c.execute_tick(_tick_data()))
    status = {a.id: a.status.value for a in c._all_actions}
    assert status["surplus_boiler"] == "active"
    for action in ("sell_07", "charge_13", "evening_peak", "soc_emergency", "smart_soc_protection",
                   "night_arbitrage", "high_price_sell", "weak_forecast_dod"):
        assert status[action] == "idle", action


def test_peak_load_guard_sheds_on_grid_import_alone(controller, monkeypatch):
    c, _ = controller(battery=False)
    c._load_guard = guard = lg.LoadGuard()
    heater = {"entity": "switch.heater", "name": "Grzejnik", "mode": "shed"}
    c.hass.states["switch.heater"] = "on"

    async def _settings(_hass):
        return {"peak_load_control": {"devices": [heater]}}

    async def _call(*_args, **_kwargs):
        return None

    monkeypatch.setattr(_io, "read_async", _settings)
    c.hass.services = types.SimpleNamespace(async_call=_call)
    monkeypatch.setattr(sc, "arb_buy_price", lambda now, *_a: ("peak" if now.hour == 12 else "low", 1.5 if now.hour == 12 else 0.6))
    data = {"battery_discharge_limit_a": None, const.SENSOR_BATTERY_POWER: "0"}
    asyncio.run(c._execute_w5_peak_load_guard(data, 100.0, -3000))
    for key in guard._cond_since:
        guard._cond_since[key] -= lg.HOLD_S
    msgs = asyncio.run(c._execute_w5_peak_load_guard(data, 100.0, -3000))
    assert len(msgs) == 1 and "3000 W z sieci" in msgs[0] and "bateri" not in msgs[0]


# ── alerts ──


@pytest.mark.parametrize("battery", [True, False])
def test_offline_alarm_mentions_the_battery_only_when_there_is_one(battery):
    engine = ae.AlertEngine.__new__(ae.AlertEngine)
    engine._started = time.monotonic() - 3600
    alert = engine._check_inverter_offline({}, {"has_battery": battery}, time.monotonic())
    assert ("bateri" in alert.message) is battery


# ── boiler on the PV surplus ──


def test_boiler_runs_on_export_alone_without_a_battery():
    boiler = bs.BoilerSurplus()
    boiler.configure({"entity": "switch.boiler"})
    inp = bs.BoilerInput(hour=12, soc=None, export_w=3500, import_w=0, battery_w=0, max_voltage=240, state="off")
    boiler.decide(inp, now=1000)
    service, reason = boiler.decide(inp, now=1000 + bs.ON_HOLD_S)
    assert service == "turn_on" and "bateria" not in reason and "3500 W" in reason
    inp.state, inp.export_w, inp.import_w = "on", 0, 900  # a cloud: now from the grid
    boiler.decide(inp, now=5000)
    assert boiler.decide(inp, now=5000 + bs.OFF_HOLD_S)[0] == "turn_off"


# ── AI and the 24 h estimate ──


def test_estimate_without_battery_is_the_plain_balance():
    data = {"pv_power": 3000, "load": 500, "forecast_today": 15, "has_battery": False, "battery_soc": None}
    plans = [eng.AutopilotEngine().estimate_strategy(s, data) for s in sc.AutopilotStrategy]
    for plan in plans:
        assert all(h["battery"] == 0 for h in plan["hourly_plan"])
        assert plan["total_export_kwh"] > 0 and plan["total_import_kwh"] > 0
    assert len({p["net_savings"] for p in plans}) == 1  # no strategy can do better than another


def test_estimate_prompt_without_battery_says_so():
    data = {"pv_power": 3000, "load": 500, "has_battery": False, "battery_soc": None}
    strategy = sc.AutopilotStrategy.MAX_SELF_CONSUMPTION
    plan = eng.AutopilotEngine().estimate_strategy(strategy, data)
    prompt = eng.build_autopilot_ai_prompt(strategy, data, plan)
    assert "NO BATTERY" in prompt
    assert "Battery Capacity" not in prompt and "Battery SOC: None" not in prompt


def test_advisor_context_without_battery_says_so():
    a = adv.AIAdvisor.__new__(adv.AIAdvisor)
    a._energy_provider = "tauron"
    a._tariff_plan = "G11"
    text = a._build_context({"pv_power": 3000, "has_battery": False, "battery_soc": None})
    assert "bez magazynu energii" in text
    assert "None%" not in text
