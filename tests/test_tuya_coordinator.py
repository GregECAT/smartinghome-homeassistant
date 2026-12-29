"""The house balance from a meter without a sign (2026-12-29, a neighbour's Tuya breaker and a Growatt 8 kW).

Nothing is mapped as the grid power: the coordinator reads the phases and the counters of the meter
and feeds the same canonical values (+ export / − import) as any other meter.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import types
from datetime import datetime, timezone

import pytest
import tuya_house as th
from test_no_grid_meter import _coordinator, _no_registry, co, const  # noqa: F401 — the fixture is autouse

NONE = {const.CONF_INVERTER_BRAND: "none", const.CONF_HAS_BATTERY: False}
START = 1_798_545_600.0  # 2026-12-29 12:00 UTC


class _House:
    """Clock + states; the counters are reported every 5 minutes, like the real device."""

    def __init__(self, monkeypatch, meter=None, sensor_map=None, extra=None, entry=NONE):
        self.now = START
        monkeypatch.setattr(co.time, "time", lambda: self.now)
        self.values = {}
        self.c = _coordinator({}, {"pv_power": "sensor.pv", **(sensor_map or {})}, entry)
        self.c._forecast_settings = {"meter": th.METER if meter is None else meter}
        self.c.hass.states = types.SimpleNamespace(get=self.values.get)
        for entity_id, value in (extra or {}).items():
            self.set(entity_id, value)

    def set(self, entity_id, value, unit=None):
        old = self.values.get(entity_id)
        if old is not None and old.state == str(value):
            return
        self.values[entity_id] = types.SimpleNamespace(
            state=str(value), attributes={"unit_of_measurement": unit} if unit else {},
            last_changed=datetime.fromtimestamp(self.now, timezone.utc))

    def show(self, phases_kw, pv, imported=100.0, exported=50.0):
        for c, kw in zip("abc", phases_kw):
            self.set(f"sensor.licznik_phase_{c}_power", kw, "kW")
        self.set("sensor.pv", pv, "W")
        self.set("sensor.licznik_total_energy", imported, "kWh")
        self.set("sensor.licznik_total_production", exported, "kWh")

    def read(self):
        self.c._connect_meter()
        self.raw = self.c._read_source_sensors()
        return self.raw.get(const.SENSOR_GRID_POWER_TOTAL)

    def day(self, phases_kw, pv, buying_w=0.0, selling_w=0.0, minutes=20):
        """The same picture for a while: only the counters move."""
        imported, exported = 100.0, 50.0
        for minute in range(minutes * 2 + 1):
            if minute % 10 == 0:
                imported, exported = imported + buying_w / 12000, exported + selling_w / 12000
            self.show(phases_kw, pv, round(imported, 2), round(exported, 2))
            grid = self.read()
            self.now += 30
        return grid


def test_a_sunny_day_sells(monkeypatch):
    h = _House(monkeypatch)
    assert float(h.day((0.8, 0.9, 1.0), pv=3600, selling_w=2700)) == 2700
    assert float(h.raw[const.SENSOR_LOAD_TOTAL]) == 900
    assert [float(h.raw[k]) for k in (const.SENSOR_GRID_POWER_L1, const.SENSOR_GRID_POWER_L2,
                                      const.SENSOR_GRID_POWER_L3)] == [800, 900, 1000]
    assert h.c._meter_live == {"grid_w": 2700, "direction": "export", "phases": {"l1": 800, "l2": 900, "l3": 1000}}


def test_a_cloudy_day_buys(monkeypatch):
    h = _House(monkeypatch)
    assert float(h.day((0.8, 0.9, 1.0), pv=600, buying_w=2700)) == -2700
    assert float(h.raw[const.SENSOR_LOAD_TOTAL]) == 3300


def test_at_night_the_import_is_known_at_once(monkeypatch):
    h = _House(monkeypatch)
    h.show((0.2, 0.3, 0.4), pv=0)
    assert float(h.read()) == -900
    assert float(h.raw[const.SENSOR_LOAD_TOTAL]) == 900


def test_a_house_without_a_roof_buys_at_once(monkeypatch):
    """No inverter, nothing mapped: there is nothing to wait for, unless the export counter moves."""
    h = _House(monkeypatch, sensor_map={"pv_power": ""})
    h.show((0.2, 0.3, 0.4), pv=0)
    assert float(h.read()) == -900
    assert float(h.day((0.2, 0.3, 0.4), pv=0, selling_w=900)) == 900  # a balcony plant nobody told us about


def test_after_a_restart_in_the_sun_nothing_is_invented(monkeypatch):
    h = _House(monkeypatch)
    h.show((0.8, 0.9, 1.0), pv=3600)
    assert h.read() is None and h.raw[const.SENSOR_LOAD_TOTAL] is None
    assert h.c._meter_live["direction"] is None


def test_the_currents_do_not_bring_the_wrong_sign_back(monkeypatch):
    """Voltage × current of the same meter has no sign either."""
    h = _House(monkeypatch, sensor_map={
        "voltage_l1": "sensor.licznik_napiecie_fazy_a", "current_l1": "sensor.licznik_phase_a_current"},
        extra={"sensor.licznik_napiecie_fazy_a": 235, "sensor.licznik_phase_a_current": 4})
    h.show((0.8, 0.9, 1.0), pv=3600)
    assert h.read() is None


def test_unknown_is_not_published_as_zero(monkeypatch):
    h = _House(monkeypatch)
    h.show((0.8, 0.9, 1.0), pv=3600)
    h.read()
    data = {"grid_import_power": 0.0, "grid_export_power": 0.0}
    h.c._publish_meter(data)
    assert data["grid_import_power"] is None and data["grid_export_power"] is None
    assert data["meter_live"]["direction"] is None
    h.day((0.8, 0.9, 1.0), pv=3600, selling_w=2700)
    data = {"grid_import_power": 0.0, "grid_export_power": 2700.0}
    h.c._publish_meter(data)
    assert data["grid_export_power"] == 2700.0 and data["meter_live"]["grid_w"] == 2700


def test_after_a_long_silence_the_old_direction_is_forgotten(monkeypatch):
    """The Tuya cloud was away for two hours: the step of the counter says nothing about now."""
    h = _House(monkeypatch)
    h.day((0.8, 0.9, 1.0), pv=600, buying_w=2700)
    for entity_id in list(h.values):
        if "licznik" in entity_id:
            h.set(entity_id, "unavailable")
    for _ in range(240):
        assert h.read() is None
        h.now += 30
    h.show((0.8, 0.9, 1.0), pv=3600, imported=120.0, exported=50.0)
    assert h.read() is None


def test_a_short_blink_keeps_it(monkeypatch):
    h = _House(monkeypatch)
    h.day((0.8, 0.9, 1.0), pv=3600, selling_w=2700)
    before = {e: s.state for e, s in h.values.items()}
    for entity_id in before:
        if "licznik" in entity_id:
            h.set(entity_id, "unavailable")
    assert h.read() is None
    h.now += 30
    for entity_id, value in before.items():
        h.set(entity_id, value, "kW" if "phase" in entity_id else "kWh")
    h.set("sensor.pv", 3600, "W")
    assert float(h.read()) == 2700


# ── the meter among other sources ──


def test_a_mapped_grid_power_stays_the_source(monkeypatch):
    """The household's own template (or the inverter's meter) already knows the direction."""
    h = _House(monkeypatch, sensor_map={"grid_power": "sensor.template"}, extra={"sensor.template": -1234})
    h.show((0.8, 0.9, 1.0), pv=0)
    assert float(h.read()) == -1234
    assert h.c._meter_live["grid_w"] == -2700  # still shown in "Energia i koszty"
    assert h.c._sensor_map["total_energy_import"] == ""


def test_an_unknown_direction_does_not_hide_another_source(monkeypatch):
    h = _House(monkeypatch, sensor_map={"grid_power": "sensor.template"}, extra={"sensor.template": -1234})
    h.show((0.8, 0.9, 1.0), pv=3600)
    h.read()
    data = {"grid_import_power": 1234.0, "grid_export_power": 0.0}
    h.c._publish_meter(data)
    assert data["grid_import_power"] == 1234.0 and data["meter_live"]["direction"] is None


def test_a_brand_default_that_does_not_exist_is_no_source(monkeypatch):
    h = _House(monkeypatch, sensor_map={"grid_power": "sensor.meter_active_power_total"})
    h.show((0.2, 0.3, 0.4), pv=0)
    assert float(h.read()) == -900


def test_the_unsigned_power_itself_mapped_as_the_grid_is_corrected(monkeypatch):
    meter = {**th.METER, "power_entity": "sensor.licznik_total"}
    h = _House(monkeypatch, meter=meter, sensor_map={"grid_power": "sensor.licznik_total"},
               extra={"sensor.licznik_total": 900})
    h.show((0.2, 0.3, 0.4), pv=0)
    assert float(h.read()) == -900
    assert h.c._sensor_map["grid_power"] == ""  # the panel falls back to the computed one


def test_a_meter_with_a_sign_changes_nothing(monkeypatch):
    h = _House(monkeypatch, meter={**th.METER, "power_sign": "import_positive"})
    h.show((0.8, 0.9, 1.0), pv=0)
    assert h.read() is None and h.c._meter_live is None and h.c._sensor_map["total_energy_import"] == ""


def test_the_counters_count_the_day(monkeypatch):
    h = _House(monkeypatch)
    h.show((0.2, 0.3, 0.4), pv=0)
    h.read()
    assert h.c._sensor_map["total_energy_import"] == "sensor.licznik_total_energy"
    assert h.c._sensor_map["total_energy_export"] == "sensor.licznik_total_production"
    assert h.c._lifetime_counters()["import"] == "sensor.licznik_total_energy"


def test_mapped_counters_stay(monkeypatch):
    h = _House(monkeypatch, sensor_map={"total_energy_import": "sensor.own"}, extra={"sensor.own": 5})
    h.show((0.2, 0.3, 0.4), pv=0)
    h.read()
    assert h.c._sensor_map["total_energy_import"] == "sensor.own"


def test_the_house_is_metered(monkeypatch):
    h = _House(monkeypatch)
    h.show((0.2, 0.3, 0.4), pv=0)
    h.read()
    assert h.c._grid_metered() is True
    h.c._forecast_settings = {}
    h.c._sensor_map["total_energy_import"] = ""
    h.c._connect_meter()
    assert h.c._grid_metered() is False


def test_the_battery_can_sell_too(monkeypatch):
    """Evening discharge: no sun, 3 kW from the battery (+ discharge)."""
    entry = {const.CONF_INVERTER_BRAND: const.INVERTER_BRAND_GOODWE, const.CONF_HAS_BATTERY: True}
    h = _House(monkeypatch, sensor_map={"battery_power": "sensor.batt"}, extra={"sensor.batt": 3000}, entry=entry)
    assert float(h.day((0.8, 0.8, 0.8), pv=0, selling_w=2400)) == 2400


# ── the cycle and the panel ──


def test_the_cycle_connects_the_meter_before_the_baseline_of_the_day(monkeypatch):
    """Otherwise the import of the day has no counter to start from."""
    order = []

    async def _refresh(self):
        order.append("settings")

    async def _baseline(self):
        order.append("baseline")
        raise RuntimeError("enough")

    async def _check():
        return None

    monkeypatch.setattr(co, "build_sensor_map", lambda hass, data: dict.fromkeys(const.SENSOR_MAP_KEYS, ""))
    monkeypatch.setattr(co.SmartingHomeCoordinator, "_async_refresh_settings", _refresh)
    monkeypatch.setattr(co.SmartingHomeCoordinator, "_connect_meter", lambda self: order.append("meter"))
    monkeypatch.setattr(co.SmartingHomeCoordinator, "_async_update_grid_totals_baseline", _baseline)
    monkeypatch.setattr(co, "UpdateFailed", RuntimeError)
    c = _coordinator({}, {}, NONE)
    c.license_manager = types.SimpleNamespace(periodic_check=_check)
    c._strategy_controller = None
    with pytest.raises(RuntimeError):
        asyncio.run(c._async_update_data())
    assert order == ["settings", "meter", "baseline"]
