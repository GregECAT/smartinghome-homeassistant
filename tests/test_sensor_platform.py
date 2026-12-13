"""The sensor platform: which sensors an installation gets and what the panel is told about it."""
from __future__ import annotations

import asyncio
import types

import pytest
from ha_stub_import import load

sensor, const, heating_ha, heat_pump_ha = load("smartinghome_sensors", "sensor", "const", "heating_ha", "heat_pump_ha")


def _entry(brand, battery):
    return types.SimpleNamespace(entry_id="e1", data={
        const.CONF_INVERTER_BRAND: brand, const.CONF_HAS_BATTERY: battery})


@pytest.mark.parametrize("brand, battery, wanted", [
    (const.INVERTER_BRAND_GROWATT, True, True),
    (const.INVERTER_BRAND_GROWATT, False, False),
    (const.INVERTER_BRAND_GOODWE, True, False),   # one battery sensor already: no second one beside it
])
def test_the_computed_battery_power_is_only_for_growatt(monkeypatch, brand, battery, wanted):
    monkeypatch.setattr(sensor, "HEMS_SENSOR_DESCRIPTIONS", [
        types.SimpleNamespace(key="synthetic_grid_power"), types.SimpleNamespace(key="synthetic_battery_power")])
    monkeypatch.setattr(sensor, "SmartingHomeSensor", lambda coordinator, description, entry: description.key)
    monkeypatch.setattr(sensor, "SmartingHomeSensorMapSensor", lambda entry: "map")
    monkeypatch.setattr(heating_ha, "register_platform", lambda *a: None)
    monkeypatch.setattr(heat_pump_ha, "register_platform", lambda *a: None)
    entry, added = _entry(brand, battery), []
    hass = types.SimpleNamespace(data={const.DOMAIN: {"e1": {"coordinator": None}}})
    asyncio.run(sensor.async_setup_entry(hass, entry, added.extend))
    assert added == ["synthetic_grid_power", *(["synthetic_battery_power"] if wanted else []), "map"]


@pytest.mark.parametrize("grid_power, metered", [("sensor.grid", True), ("", False)])
def test_the_panel_learns_whether_the_grid_is_measured(monkeypatch, grid_power, metered):
    monkeypatch.setattr(sensor, "build_sensor_map", lambda hass, data: {"pv_power": "sensor.pv", "grid_power": grid_power})
    monkeypatch.setattr(sensor, "forecast_entity", lambda hass: "weather.home")
    monkeypatch.setattr(sensor, "accuweather_sensors", lambda hass: {})
    s = sensor.SmartingHomeSensorMapSensor.__new__(sensor.SmartingHomeSensorMapSensor)
    s.hass, s._entry = types.SimpleNamespace(states=types.SimpleNamespace(get=lambda _e: None)), _entry(const.INVERTER_BRAND_GOODWE, False)
    monkeypatch.setattr(type(s), "_resolve_entity_ids", lambda self: {})
    assert s._build_attributes()["grid_meter"] is metered
