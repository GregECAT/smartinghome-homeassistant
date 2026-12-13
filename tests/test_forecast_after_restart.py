"""The PV forecast right after a restart of Home Assistant (2026-12-13).

It is corrected with what the panels really gave on the last days. After a restart the first
forecast was made before those days were read, so for half an hour it was not corrected at all:
2.64 kWh became 3.74 kWh, and the battery plan counted on sun that would not come.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import sys
import types
from datetime import datetime, timedelta

import pytest
from test_no_grid_meter import co, el

NOW = datetime(2026, 12, 13, 18, 55)
STRINGS = {"pv1": {"substrings": [{"panel_count": 10, "panel_power": 500, "tilt": 35, "direction": "S"}]}}
SUNNY_HOURS = range(9, 15)


class _OpenMeteo:
    """The same weather every day, from 14 days back to 3 days ahead."""

    calls = 0

    def get(self, url, params=None, timeout=None):
        type(self).calls += 1
        first = datetime(NOW.year, NOW.month, NOW.day) - timedelta(days=14)
        hours = [first + timedelta(hours=h) for h in range(17 * 24)]
        payload = {"hourly": {
            "time": [h.isoformat(timespec="minutes") for h in hours],
            "global_tilted_irradiance": [400.0 if h.hour in SUNNY_HOURS else 0.0 for h in hours],
            "temperature_2m": [0.0] * len(hours),
            "shortwave_radiation": [200.0 if h.hour in SUNNY_HOURS else 0.0 for h in hours],
        }}

        class _Response:
            status = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def raise_for_status(self):
                pass

            async def json(self):
                return payload

        return _Response()


@pytest.fixture(autouse=True)
def _home_assistant(monkeypatch):
    clock = types.SimpleNamespace(now=lambda: NOW)
    monkeypatch.setattr(co, "dt_util", clock)
    _OpenMeteo.calls = 0
    for name, names in {
        "homeassistant": {}, "homeassistant.helpers": {}, "homeassistant.util": {"dt": clock},
        "homeassistant.helpers.aiohttp_client": {"async_get_clientsession": lambda hass: _OpenMeteo()},
    }.items():
        module = types.ModuleType(name)
        module.__path__ = []
        module.__dict__.update(names)
        monkeypatch.setitem(sys.modules, name, module)


class _Store:
    """What the ledger left on the disk before the restart."""

    def __init__(self, days):
        self.days = days

    async def async_load(self):
        return {"schema": el.SCHEMA, "days": self.days} if self.days else None


def _restarted(real_kwh):
    """A coordinator after a restart; `real_kwh` a day were measured on the last 10 days."""
    async def no_load_model(_temps):
        pass

    c = co.SmartingHomeCoordinator.__new__(co.SmartingHomeCoordinator)
    c._forecast_settings = {"pv_string_config": STRINGS}
    c.pv_forecaster = co.PVForecaster(None, 50.0, 19.0)
    c.load_forecaster = types.SimpleNamespace(async_refresh=no_load_model, status=dict)
    c.ledger = el.EnergyLedger(None, "test")
    c.ledger._store = _Store({} if real_kwh is None else {
        (NOW.date() - timedelta(days=back)).isoformat():
            {"pv": real_kwh, "mppt1": real_kwh, "covered_min": 1440.0, "gap_pv": 0.0}
        for back in range(1, 11)
    })
    return c


def _forecast(c):
    data = {}
    asyncio.run(c._async_update_forecasts(data))
    return data


def test_the_first_forecast_after_a_restart_knows_what_the_panels_really_give():
    plain = _forecast(_restarted(None))["pv_forecast_today_total"]
    first = _forecast(_restarted(plain * 0.7))
    assert first["pv_forecast_today_total"] == pytest.approx(plain * 0.7, abs=0.02)
    assert first["pv_forecast_tomorrow_total"] == pytest.approx(plain * 0.7, abs=0.02), "the battery plan uses it"


def test_it_does_not_change_half_an_hour_later():
    c = _restarted(5.0)
    first = _forecast(c)
    asyncio.run(c.ledger.async_load())
    c.pv_forecaster._fetched = 0.0
    later = _forecast(c)
    assert _OpenMeteo.calls == 2, "the second one is a new forecast"
    assert first["pv_forecast_today_total"] == later["pv_forecast_today_total"]


def test_a_new_house_has_the_plain_forecast():
    """Nothing measured yet: 5 kWp, 6 h of 400 W/m², 0.86 for the losses."""
    assert _forecast(_restarted(None))["pv_forecast_today_total"] == pytest.approx(6 * 0.4 * 5 * 0.86, abs=0.01)
