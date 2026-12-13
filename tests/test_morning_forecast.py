"""The forecast a day is judged by later (2026-12-13).

The ledger kept it only together with the battery plan of "Max Zysk", so a house without a
battery, or with another strategy, had nothing to compare its production with.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import ast
import sys
import types
from datetime import date, datetime
from pathlib import Path

import pytest
from test_no_grid_meter import co, el

DAY = date(2026, 12, 14)


def _house(recorded=True):
    c = co.SmartingHomeCoordinator.__new__(co.SmartingHomeCoordinator)
    c._strategy_controller = None  # no plan of a battery
    c.ledger = el.EnergyLedger(None, "test")
    if recorded:
        c.ledger.set_value(DAY, "pv", 0.5)
    return c


def _at(c, hour, forecast):
    c._note_morning_forecast(datetime(2026, 12, 14, hour, 5), {"pv_forecast_today_total": forecast})
    return c.ledger.day(DAY).get("pv_forecast_morning")


def test_every_house_keeps_the_forecast_of_the_morning():
    c = _house()
    assert _at(c, 7, 9.0) is None, "the forecast of the night is still old"
    assert _at(c, 8, 10.0) == 10.0
    assert _at(c, 11, 4.0) == 10.0, "later ones know the weather already"


@pytest.mark.parametrize("missing", [None, 0.0, "unavailable"])
def test_a_forecast_that_is_not_there_yet_is_waited_for(missing):
    c = _house()
    assert _at(c, 8, missing) is None
    assert _at(c, 10, 6.0) == 6.0


def test_in_the_evening_there_is_no_morning_forecast():
    assert _at(_house(), 16, 10.0) is None


def test_a_forecast_alone_does_not_make_a_recorded_day():
    """The inverter is silent: the day must stay without data, not become a day of 0 kWh."""
    c = _house(recorded=False)
    assert _at(c, 9, 10.0) is None and not c.ledger.has_day(DAY)


def test_the_coordinator_notes_it_before_the_plan_of_the_battery():
    """The plan keeps the forecast it was made from."""
    update = Path(co.__file__).read_text(encoding="utf-8").split("async def _async_update_ledger")[1]
    assert update.index("self._note_morning_forecast(now, data)") < update.index("self._note_plan_full_time(now, data)")


# ── the summary of a period ──


def _days(**forecasts):
    ledger = el.EnergyLedger(None, "test")
    for name, (pv, forecast) in forecasts.items():
        day = date(2026, 12, int(name[1:]))
        ledger.set_value(day, "pv", pv)
        if forecast is not None:
            ledger.set_value(day, "pv_forecast_morning", forecast)
    return ledger


def test_the_summary_compares_finished_days_that_have_a_forecast():
    ledger = _days(d10=(4.0, 12.0), d11=(6.0, 8.0), d12=(50.0, None), d13=(1.0, 0.0), d14=(0.5, 20.0))
    summary = ledger.summary(date(2026, 12, 1), DAY, DAY)
    assert summary["pv_vs_forecast_pct"] == 50.0
    assert summary["pv_kwh"] == 61.5 and summary["days"] == 5
    assert ledger.summary(date(2026, 12, 11), date(2026, 12, 11), DAY)["pv_vs_forecast_pct"] == 75.0


def test_the_summary_without_any_forecast_says_nothing():
    ledger = _days(d12=(50.0, None), d14=(0.5, 20.0))
    assert ledger.summary(date(2026, 12, 1), DAY, DAY)["pv_vs_forecast_pct"] is None


def test_the_panel_gets_that_summary(monkeypatch):
    """The command itself, without the decorators of Home Assistant."""
    tree = ast.parse((Path(co.__file__).parent / "ws_api.py").read_text(encoding="utf-8"))
    command = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "ws_energy_ledger")
    command.decorator_list = []
    ledger = _days(d10=(4.0, 12.0), d11=(6.0, 8.0), d14=(0.5, 20.0))
    scope = {"__package__": co.__package__, "_coordinator": lambda _hass: types.SimpleNamespace(ledger=ledger)}
    clock = types.ModuleType("homeassistant.util")
    clock.dt = types.SimpleNamespace(now=lambda: datetime(2026, 12, 14, 18))
    monkeypatch.setitem(sys.modules, "homeassistant", types.ModuleType("homeassistant"))
    monkeypatch.setitem(sys.modules, "homeassistant.util", clock)
    exec(compile(ast.Module([command], []), "ws_api", "exec"), {**scope, "Any": object, "HomeAssistant": object}, scope)
    sent = []
    scope["ws_energy_ledger"](None, types.SimpleNamespace(send_result=lambda _id, result: sent.append(result)),
                              {"id": 1, "start": "2026-12-01", "end": "2026-12-14", "days": True})
    assert sent[0]["summary"]["pv_vs_forecast_pct"] == 50.0
    assert list(sent[0]["days"]) == ["2026-12-10", "2026-12-11", "2026-12-14"]
