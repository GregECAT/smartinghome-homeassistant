"""What the AI reads about the last days of the house (2026-12-13).

Until v1.123.0 the prompt took the recorder's running total ("sum") of four entities of the
author's GoodWe for a day's energy: 1 087 kWh from the roof in a day, 0 kWh used by the house
(sensor.load is a power in W and has no sum), import and export swapped — and nothing at all in
other homes. With a house that "uses nothing" the AI was told to leave half of the battery empty
for tomorrow's sun. The history now comes from the energy ledger: the numbers of the Energia panel.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import re
import sys
import types
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from ha_stub_import import load
from test_no_battery import _EM, _States, _tick_data

sc, el, eng = load("smartinghome_history", "strategy_controller", "energy_ledger", "autopilot_engine")

_INIT = Path(__file__).resolve().parents[1] / "custom_components" / "smartinghome" / "__init__.py"
NOW = datetime(2026, 12, 14, 17, 30)
TODAY = NOW.date()


def _ledger(*days, hours=24.0):
    """Days of a house, yesterday first: (pv, import, export) kWh; import None — no grid meter."""
    ledger = el.EnergyLedger(None, "test")
    for back, (pv, imp, exp) in enumerate(days, start=1):
        _count(ledger, TODAY - timedelta(days=back), pv, imp, exp, hours)
    return ledger


def _count(ledger, day, pv, imp, exp, hours=24.0):
    counted = {"pv": pv} if imp is None else {"pv": pv, "import": imp, "export": exp}
    ledger.reconcile(day, counted, buy_price=1.0, sell_price=0.5, is_peak=False,
                     elapsed_min=hours * 60, battery=False)


# load: 27, 31, 26 kWh — 28 on average
HOUSE = ((2.0, 26.0, 1.0), (1.0, 30.0, 0.0), (5.0, 24.0, 3.0))


@pytest.fixture
def goodwe_statistics(monkeypatch):
    """The recorder of a GoodWe home: daily counters with their running totals."""
    def rows(total):
        return [{"start": (NOW - timedelta(days=back)).timestamp(), "sum": total - back} for back in range(4)]

    stats = types.ModuleType("homeassistant.components.recorder.statistics")
    stats.statistics_during_period = lambda *_a: {
        "sensor.load": [{**r, "sum": None} for r in rows(0)],
        "sensor.today_s_pv_generation": rows(1087.0),
        "sensor.grid_export_daily": rows(2219.0),
        "sensor.grid_import_daily": rows(2805.0),
    }
    recorder = types.ModuleType("homeassistant.components.recorder")
    recorder.get_instance = lambda hass: hass
    recorder.statistics = stats
    for name in ("homeassistant", "homeassistant.components"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, recorder.__name__, recorder)
    monkeypatch.setitem(sys.modules, stats.__name__, stats)


@pytest.fixture
def prompt_of(monkeypatch, goodwe_statistics):
    """The prompt the Autopilot sends to the AI with this ledger."""
    monkeypatch.setattr(sc, "dt_util", types.SimpleNamespace(now=lambda: NOW))

    def build(ledger, method="strategist", forecast=12.0):
        async def _job(func, *args):
            return func(*args)

        sent = []

        async def _ask(prompt, **_kw):
            sent.append(prompt)

        c = sc.StrategyController(types.SimpleNamespace(
            states=_States(), async_add_executor_job=_job,
            bus=types.SimpleNamespace(async_fire=lambda *a, **k: None)), _EM())
        c._em.loads = {}
        c._ai = types.SimpleNamespace(ask_controller=_ask)
        c._inverter_agent = types.SimpleNamespace(format_status_for_prompt=lambda: "")
        c.set_energy_ledger(ledger)
        data = {**_tick_data(pv=0, load=900, grid=-900, soc=40), "pv_forecast_tomorrow_total": forecast}
        if method == "strategist":
            asyncio.run(c._run_ai_strategist(data))
        else:
            asyncio.run(c._fallback_quick_ai(data, [], 1e12))
        assert len(sent) == 1, "no prompt was sent"
        return sent[0]

    return build


def _table(prompt):
    """{first column: [load, pv, import, export]} of the history table."""
    section = prompt.split("═══ HISTORIA ZUŻYCIA (3 DNI) ═══")[1].split("═══")[0]
    rows = [[cell.strip() for cell in line.split("|")] for line in section.strip().splitlines()]
    return {row[0]: row[1:] for row in rows[1:]}


# ── the numbers ──


@pytest.mark.parametrize("method", ["strategist", "quick"])
def test_the_ai_reads_the_energy_of_each_day(prompt_of, method):
    assert _table(prompt_of(_ledger(*HOUSE), method)) == {
        "2026-12-13": ["27.0 kWh", "2.0 kWh", "26.0 kWh", "1.0 kWh"],
        "2026-12-12": ["31.0 kWh", "1.0 kWh", "30.0 kWh", "0.0 kWh"],
        "2026-12-11": ["26.0 kWh", "5.0 kWh", "24.0 kWh", "3.0 kWh"],
        "Średnia:": ["28.0 kWh", "2.7 kWh", "26.7 kWh", "1.3 kWh"],
    }


def test_the_day_that_still_runs_does_not_lower_the_average(prompt_of):
    ledger = _ledger(*HOUSE)
    _count(ledger, TODAY, 0.5, 4.0, 0.0, hours=6)
    table = _table(prompt_of(ledger))
    assert TODAY.isoformat() not in table
    assert table["Średnia:"][0] == "28.0 kWh"


def test_the_numbers_are_those_of_the_panel():
    ledger = _ledger(*HOUSE)
    for day in ledger.finished_days(TODAY, 3):
        panel = ledger.summarise(ledger.day(date.fromisoformat(day["date"])))
        assert {k: day[k] for k in panel} == panel


def test_days_nobody_recorded_are_left_out():
    ledger = _ledger(*HOUSE)
    del ledger._days["2026-12-12"]
    assert [d["date"] for d in ledger.finished_days(TODAY, 3)] == ["2026-12-13", "2026-12-11"]


# ── the place left in the battery ──


def _night(prompt):
    return prompt.split("═══ NOCNE ŁADOWANIE")[1].split("═══ ")[0]


def test_a_house_that_uses_all_the_sun_gets_a_charged_battery(prompt_of):
    """28 kWh a day, 16.8 in the sunny hours: 12 kWh from the roof leave nothing for the battery."""
    night = _night(prompt_of(_ledger(*HOUSE), forecast=12.0))
    assert "Średnie zużycie dzienne: 28.0 kWh" in night
    assert "Optymalny SOC na rano: 80%" in night


def test_hours_without_data_do_not_make_the_house_smaller():
    """Installed in the evening: 4 kWh is the use of 5 hours, not of a day."""
    ledger = _ledger(*HOUSE[:2])
    _count(ledger, TODAY - timedelta(days=3), 0.0, 4.0, 0.0, hours=5)
    data = {"energy_history_3d": ledger.finished_days(TODAY, 3), "forecast_tomorrow": 12.0}
    assert "Średnie zużycie dzienne: 29.0 kWh" in eng._render_night_charging_logic(data, 10.0)
    table = eng._render_energy_history(data)
    assert "29.0 kWh" in table.splitlines()[-1]
    assert "5 h" in next(line for line in table.splitlines() if "2026-12-11" in line)


def test_before_the_first_finished_day_the_use_is_an_assumption(prompt_of):
    prompt = prompt_of(_ledger())
    assert "Brak danych historycznych" in prompt
    assert re.search(r"Średnie zużycie dzienne: 15\.0 kWh \(założenie", _night(prompt))


# ── a house without a grid meter ──


def test_without_a_grid_meter_the_use_is_not_measured_instead_of_zero(prompt_of):
    # The last kWh of a winter day is counted at half past two: these are whole days all the same
    prompt = prompt_of(_ledger((12.0, None, None), (9.0, None, None), (0.6, None, None), hours=14.5))
    table = _table(prompt)
    unknown = "nie mierzone"
    assert table["2026-12-13"] == [unknown, "12.0 kWh", unknown, unknown]
    assert table["Średnia:"] == [unknown, "7.2 kWh", unknown, unknown]
    night = _night(prompt)
    assert "Średnie zużycie dzienne: nie mierzone" in night
    assert "15.0 kWh" not in night and "Szacowana nadwyżka PV jutro: ~" not in night


def test_a_dark_day_without_a_grid_meter_is_not_a_house_that_uses_nothing():
    ledger = el.EnergyLedger(None, "test")
    ledger._record(TODAY - timedelta(days=1)).add("pv", 0.03)
    day = ledger.finished_days(TODAY, 3)[0]
    assert day["pv_kwh"] == 0.03
    assert day["load_kwh"] is None and day["import_kwh"] is None and day["export_kwh"] is None


# ── wiring ──


def test_the_controller_gets_the_ledger_of_the_installation():
    assert "strategy_ctrl.set_energy_ledger(coordinator.ledger)" in _INIT.read_text(encoding="utf-8")


def test_without_a_ledger_there_is_no_history(prompt_of):
    assert "Brak danych historycznych" in prompt_of(None)
