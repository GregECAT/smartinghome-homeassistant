"""Energia i koszty in a house with PV, without a meter of its own, and with a heat pump (2026-12-13).

Seen in a neighbour's house (Growatt without a grid meter, Tauron's eLicznik, a heat pump): the panel started as a
company on C13, could take the inverter's import counter that always says zero, said nothing about what the roof
gives, and turned the winter work of the heat pump into "1845 W working all the time, 15 743 zł a year".
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from test_meter_summary import _stub, mw

mh = __import__("importlib").import_module("smartinghome_pure.meter_house")
NOW = datetime(2026, 12, 13, 18, 0)
START = datetime(2026, 12, 1)
HOME = {"tariff": "G11", "site_kind": "home"}


def _hours(value, days=12, start=START):
    return [(start + timedelta(hours=i), value(start + timedelta(hours=i)) if callable(value) else value) for i in range(days * 24)]


# ── what the panel assumes before anybody saves its settings ─────────────────
@pytest.mark.parametrize("entry, expected", [
    ({"inverter_brand": "growatt", "tariff": "g11"}, {"site_kind": "home", "tariff": "G11"}),
    ({"inverter_brand": "goodwe", "tariff": "g13"}, {"site_kind": "home", "tariff": "G13"}),
    ({"tariff": "g12w"}, {"site_kind": "home", "tariff": "G12"}),
    ({"inverter_brand": "none", "tariff": "g11"}, {"site_kind": "home", "tariff": "G11"}),
    ({"tariff": "dynamic"}, {"site_kind": "home", "tariff": "G11"}),
    ({}, {}), (None, {}),
])
def test_the_tariff_of_the_installation_is_the_starting_point(entry, expected):
    assert mh.site_defaults(entry) == expected


def test_saved_settings_win_over_the_starting_point():
    got = mw.meter_settings({"meter": {"tariff": "C11"}}, {"site_kind": "home", "tariff": "G11"})
    assert got["tariff"] == "C11" and got["site_kind"] == "business"      # saved before: nothing changes on its own
    got = mw.meter_settings({}, {"site_kind": "home", "tariff": "G11"})
    assert got["tariff"] == "G11" and got["site_kind"] == "home"
    assert mw.meter_settings({})["tariff"] == "C13"


# ── which counter ────────────────────────────────────────────────────────────
ZERO = {"id": "sensor.mfk_import_from_grid", "name": "Import from grid", "unit": "kWh"}
TAURON = {"id": "tauron_amiplus:energy_consumption", "name": "eLicznik Energy Consumption", "unit": "kWh"}
SHELLY = {"id": "sensor.shelly_total_consumption", "name": "Shelly", "unit": "kWh"}


def test_a_counter_that_never_moves_is_not_the_meter():
    assert mh.pick_source([ZERO, TAURON], {TAURON["id"]}, metered=False) == TAURON
    assert mh.pick_source([ZERO, SHELLY], {SHELLY["id"]}, metered=True) == SHELLY


def test_a_new_external_meter_is_waited_for_but_not_a_counter_of_an_unmetered_inverter():
    assert mh.pick_source([ZERO, TAURON], set(), metered=False) == TAURON
    assert mh.pick_source([ZERO], set(), metered=False) is None
    assert mh.pick_source([SHELLY], set(), metered=True) == SHELLY      # as before
    assert mh.pick_source([], set(), metered=True) is None


# ── the roof and the house ───────────────────────────────────────────────────
def _sun(t):
    return 3.0 if 10 <= t.hour < 14 else 0.0


def _export(t):
    return 2.0 if 10 <= t.hour < 14 else 0.0


def _import(t):
    return 0.0 if 10 <= t.hour < 14 else 1.0


def test_the_house_uses_what_it_buys_and_what_stays_from_the_roof():
    b = mh.house_balance(_hours(_import), _hours(_export), _hours(_sun), mw.mt.resolve("G11", {}), NOW)["current_month"]
    days = 12
    assert b["production_kwh"] == 12 * days and b["export_kwh"] == 8 * days and b["self_kwh"] == 4 * days
    assert b["house_kwh"] == (20 + 4) * days
    assert b["autarky_pct"] == round(4 / 24 * 100, 1) and b["self_pct"] == round(4 / 12 * 100, 1)
    e, d = mw.mt.variable_price(mw.mt.resolve("G11", {}), "flat")
    assert b["saved"] == pytest.approx(4 * days * (e + d), abs=0.01)


def test_only_hours_the_meter_has_sent_are_counted():
    """eLicznik comes a day late: the roof of the missing day must not look like self-consumption."""
    b = mh.house_balance(_hours(_import, 11), _hours(_export, 11), _hours(_sun, 12), mw.mt.resolve("G11", {}), NOW)
    assert b["current_month"]["production_kwh"] == 12 * 11 and b["current_month"]["hours"] == 11 * 24
    assert b["previous_month"] is None


def test_without_the_export_the_house_is_unknown():
    assert mh.house_balance(_hours(_import), [], _hours(_sun), mw.mt.resolve("G11", {}), NOW) is None
    assert mh.house_balance(_hours(_import), _hours(_export), [], mw.mt.resolve("G11", {}), NOW) is None
    night = mh.house_balance(_hours(1.0), _hours(0.0), _hours(0.0), mw.mt.resolve("G11", {}), NOW)["current_month"]
    assert night["self_pct"] is None and night["autarky_pct"] == 0.0      # a roof under snow


# ── the heat pump ────────────────────────────────────────────────────────────
def test_the_share_of_the_pump_is_counted_on_days_both_have():
    house = mh.house_days(_hours(_import), _hours(_export), _hours(_sun))
    assert house["2026-12-05"] == 24.0 and len(house) == 12
    share = mh.pump_share({"2026-12-04": 1.0, "2026-12-05": 12.0, "2026-12-06": 6.0, "2026-12-13": 9.0}, house)
    assert share == {"days": 2, "pump_kwh": 18.0, "house_kwh": 48.0, "pct": 37.5}      # its first day is never whole
    assert mh.pump_share({"2026-12-04": 1.0}, house) is None
    assert mh.pump_share({"2026-12-04": 1.0, "2026-12-05": 30.0}, house)["pct"] == 100.0


def test_house_days_without_a_roof_is_the_import_and_with_unknown_export_nothing():
    assert mh.house_days(_hours(1.0, 1), [], [])["2026-12-01"] == 24.0
    assert mh.house_days(_hours(1.0, 1), _hours(1.0, 1), []) == {}
    assert mh.house_days(_hours(1.0, 1), [], _hours(1.0, 1)) == {}
    assert mh.house_days(_hours(1.0, 1)[:20], [], []) == {}                # a day still incomplete


def test_the_night_with_a_heat_pump_is_not_multiplied_by_a_year():
    s = mw.summarize(_hours(1.8), HOME, NOW, pump_hours={})
    assert s["baseload"]["w"] == 1800 and s["baseload"]["heat_pump"] == "included"
    assert s["baseload"]["year_kwh"] is None and s["baseload"]["year_cost"] is None


def test_the_pump_is_taken_out_of_the_night_once_its_hours_are_known():
    pump = dict(_hours(1.5, 4, START + timedelta(days=8)))
    s = mw.summarize(_hours(1.8), HOME, NOW, pump_hours=pump)
    assert s["baseload"]["w"] == 300 and s["baseload"]["heat_pump"] == "excluded"
    assert s["baseload"]["year_kwh"] == round(300 * 8.76)
    over = mw.summarize(_hours(1.0), HOME, NOW, pump_hours=pump)
    assert over["baseload"]["w"] == 0                                      # never below zero


def test_without_a_pump_the_night_is_counted_as_before():
    s = mw.summarize(_hours(0.4), HOME, NOW)
    assert s["baseload"]["w"] == 400 and s["baseload"]["year_cost"] > 0 and s["baseload"]["heat_pump"] is None


# ── the whole answer of the panel ────────────────────────────────────────────
PV = {"id": "sensor.mfk_lifetime_energy_output", "name": "Lifetime energy output", "unit": "kWh"}
OUT = {"id": "tauron_amiplus:energy_generation", "name": "eLicznik Energy Generation", "unit": "kWh"}


class _Conn:
    def send_result(self, _id, result):
        self.result = json.loads(json.dumps(result))


def _ask(monkeypatch, settings, series, *, data=None, entry=None, energy=None, pump=None):
    """ws_meter_summary with a fake recorder: {statistic: function(local hour) → kWh}."""
    tz = timezone(timedelta(hours=1))
    now = NOW.replace(tzinfo=tz)
    rows = [{"statistic_id": i, "name": n, "has_sum": True, "statistics_unit_of_measurement": "kWh"}
            for i, n in ((x["id"], x["name"]) for x in (ZERO, TAURON, OUT, PV)) if i in series]

    def during(_hass, start, _end, ids, period, _units, _types):
        begin = max(start.astimezone(tz).replace(tzinfo=None), START)
        return {i: [{"start": (begin + timedelta(hours=h)).replace(tzinfo=tz).timestamp(), "change": series[i](begin + timedelta(hours=h))}
                    for h in range(int((NOW - begin).total_seconds() // 3600))] for i in ids if i in series}

    for name in ("homeassistant.components.recorder", "homeassistant.components.recorder.statistics", "homeassistant.util",
                 "homeassistant.util.dt", "homeassistant.components.energy", "homeassistant.components.energy.data"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))

    async def job(fn, *a):
        return fn(*a)
    _stub("homeassistant.components.recorder", get_instance=lambda _h: SimpleNamespace(async_add_executor_job=job))
    _stub("homeassistant.components.recorder.statistics", list_statistic_ids=lambda _h: rows, statistics_during_period=during)
    dt = sys.modules["homeassistant.util.dt"]
    _stub("homeassistant.util.dt", now=lambda: now, utcnow=lambda: now.astimezone(timezone.utc),
          as_utc=lambda d: d.astimezone(timezone.utc), as_local=lambda d: d.astimezone(tz),
          utc_from_timestamp=lambda ts: datetime.fromtimestamp(ts, timezone.utc))
    _stub("homeassistant.util", dt=dt)

    async def manager(_hass):
        return SimpleNamespace(data=energy)
    _stub("homeassistant.components.energy.data", async_get_manager=manager)
    io = __import__("importlib").import_module("smartinghome_pure.settings_io")
    ps = __import__("importlib").import_module("smartinghome_pure.pstryk_ha")

    async def read(_hass):
        return settings
    monkeypatch.setattr(io, "read_async", read)
    monkeypatch.setattr(ps, "resolve_entities", lambda _h: {})
    hass = SimpleNamespace(data={"smartinghome": {"e1": {"coordinator": SimpleNamespace(data=data or {})}, "_heat_pump": pump}},
                           config_entries=SimpleNamespace(async_entries=lambda _d: [SimpleNamespace(data=entry or {})]))
    conn = _Conn()
    asyncio.run(mw.ws_meter_summary(hass, conn, {"id": 1}))
    return conn.result


SERIES = {ZERO["id"]: lambda t: 0.0, TAURON["id"]: _import, OUT["id"]: _export, PV["id"]: _sun}
ENERGY = {"energy_sources": [{"type": "solar", "stat_energy_from": PV["id"]}]}
GROWATT = {"inverter_brand": "growatt", "tariff": "g11", "has_battery": False}
METER = {"meter": {"tariff": "G11", "site_kind": "home", "energy_stat": TAURON["id"], "export_stat": OUT["id"]}}


def _pump():
    days = {f"2026-12-{d:02d}": {"el": 12.0, "h": [0.5] * 24} for d in range(5, 13)}
    return SimpleNamespace(enabled=True, book=SimpleNamespace(days=days), brief=lambda: {"name": "Pompa ciepła", "periods": {}})


def test_the_panel_shows_the_roof_from_the_energy_dashboard(monkeypatch):
    r = _ask(monkeypatch, METER, SERIES, data={"grid_metered": False}, entry=GROWATT, energy=ENERGY)
    b = r["balance"]["current_month"]
    assert b["production_kwh"] == 12 * 12 + 12 and b["house_kwh"] > b["self_kwh"] > 0 and r["pv_source"]["id"] == PV["id"]
    assert r["heat_pump"] is None and r["assumed"] is False


def test_a_chosen_production_counter_wins_and_an_installation_with_a_battery_has_no_balance(monkeypatch):
    chosen = {"meter": {**METER["meter"], "pv_stat": PV["id"]}}
    assert _ask(monkeypatch, chosen, SERIES, entry=GROWATT, energy=None)["balance"]
    battery = {"energy_sources": [*ENERGY["energy_sources"], {"type": "battery", "stat_energy_from": "a", "stat_energy_to": "b"}]}
    assert _ask(monkeypatch, METER, SERIES, entry=GROWATT, energy=battery)["balance"] is None
    assert _ask(monkeypatch, METER, SERIES, entry={"inverter_brand": "goodwe"}, energy=ENERGY)["balance"] is None
    assert _ask(monkeypatch, METER, SERIES, entry=GROWATT, energy=None)["balance"] is None


def test_nothing_saved_the_panel_starts_as_this_house(monkeypatch):
    r = _ask(monkeypatch, {}, SERIES, data={"grid_metered": False}, entry=GROWATT, energy=ENERGY)
    assert r["source"]["id"] == TAURON["id"] and r["assumed"] is True
    assert r["settings"]["site_kind"] == "home" and r["tariff"]["id"] == "G11"


def test_nothing_saved_the_export_comes_from_the_energy_dashboard(monkeypatch):
    grid = {"energy_sources": [*ENERGY["energy_sources"], {"type": "grid", "stat_energy_from": TAURON["id"], "stat_energy_to": OUT["id"]}]}
    r = _ask(monkeypatch, {}, SERIES, data={"grid_metered": False}, entry=GROWATT, energy=grid)
    assert r["export_source"]["id"] == OUT["id"] and r["balance"]["current_month"]
    saved = {"meter": {"site_kind": "home", "tariff": "G11", "energy_stat": TAURON["id"]}}       # "— brak —" chosen
    assert _ask(monkeypatch, saved, SERIES, entry=GROWATT, energy=grid)["export_source"] is None


def test_an_unmetered_inverter_alone_is_no_meter(monkeypatch):
    r = _ask(monkeypatch, {}, {ZERO["id"]: SERIES[ZERO["id"]]}, data={"grid_metered": False}, entry=GROWATT)
    assert r["source"] is None and r["settings"]["site_kind"] == "home"


def test_the_panel_shows_the_heat_pump_and_its_share(monkeypatch):
    r = _ask(monkeypatch, METER, SERIES, entry=GROWATT, energy=ENERGY, pump=_pump())
    assert r["heat_pump"]["share"] == {"days": 7, "pump_kwh": 84.0, "house_kwh": 168.0, "pct": 50.0}
    assert r["heat_pump"]["name"] == "Pompa ciepła" and r["baseload"]["heat_pump"] == "excluded" and r["baseload"]["w"] == 500
