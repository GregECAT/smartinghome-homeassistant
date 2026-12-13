"""Growatt: the sensors are found by what they measure (2026-12-13, a neighbour's 8 kW TLX).

Until v1.122.0 the sensor map of this brand named sensor.growatt_* entities, which Home
Assistant's growatt_server never creates (its names start with the serial number): a customer
saw an empty panel until somebody typed the names in. An inverter without a grid meter sends
zeros as import / export and its own production as the "load" — taken for a measurement, a
house that draws 2 kW from the grid used "0 W" at night and exactly its PV by day.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import types

import pytest
from growatt_house import MIX, PLANT, SPH, STRING, TLX_WITH_BATTERY, TLX_WITH_METER, TLX_WITHOUT_METER, House
from ha_stub_import import load

PKG = "smartinghome_growatt"
gw, co, const, ws = load(PKG, "growatt_ha", "coordinator", "const", "weather_sources")
GROWATT = {const.CONF_INVERTER_BRAND: const.INVERTER_BRAND_GROWATT, const.CONF_HAS_BATTERY: False}
HYBRID = {**GROWATT, const.CONF_HAS_BATTERY: True}
OF_THE_GRID = ("grid_power", "load_power", "grid_import_today", "grid_export_today",
               "total_energy_import", "total_energy_export", "total_load_consumption")


@pytest.fixture(autouse=True)
def _home_assistant(monkeypatch):
    for module in (gw, ws):
        monkeypatch.setattr(module, "er", types.SimpleNamespace(async_get=lambda hass: hass.registry))


def _map(hass, entry=GROWATT, saved=None):
    return co.build_sensor_map(hass, {**entry, const.CONF_SENSOR_MAP: saved} if saved is not None else entry)


def _mapped(hass, resolved, *keys):
    """sensor map key → key of the Growatt sensor it points at."""
    ids = {e.entity_id: e.unique_id.rpartition("-")[2] for e in hass.registry.entities.values()}
    return {k: ids.get(resolved[k], resolved[k]) for k in keys}


def _readings(hass, entry=GROWATT):
    c = co.SmartingHomeCoordinator.__new__(co.SmartingHomeCoordinator)
    c.hass, c.entry = hass, types.SimpleNamespace(data=entry)
    c._sensor_map, c._has_battery = _map(hass, entry), const.has_battery(entry)
    return c._read_source_sensors()


# ── finding the sensors ──


def test_string_inverter_is_found_without_typing_anything():
    hass = House({"SN1": TLX_WITHOUT_METER, "1234": PLANT})
    assert _mapped(hass, _map(hass), "pv_power", "pv1_power", "pv1_voltage", "pv1_current", "pv2_power", "pv2_voltage",
                   "pv2_current", "pv_today", "total_production", "inverter_power") == {
        "pv_power": "tlx_internal_wattage",
        "pv1_power": "tlx_wattage_input_1", "pv1_voltage": "tlx_voltage_input_1", "pv1_current": "tlx_amperage_input_1",
        "pv2_power": "tlx_wattage_input_2", "pv2_voltage": "tlx_voltage_input_2", "pv2_current": "tlx_amperage_input_2",
        "pv_today": "tlx_energy_today", "total_production": "tlx_energy_total", "inverter_power": "tlx_current_wattage",
    }


def test_no_entity_that_does_not_exist_is_left_in_the_map():
    hass = House({"SN1": TLX_WITHOUT_METER})
    resolved = _map(hass)
    assert {k: e for k, e in resolved.items() if e and hass.states.get(e) is None} == {}


def test_what_the_user_has_chosen_stays():
    hass = House({"SN1": TLX_WITH_METER}, states={"sensor.shelly_dom": ("2100", {"unit_of_measurement": "W"})})
    resolved = _map(hass, saved={"grid_power": "sensor.shelly_dom", "pv_power": hass.entity("tlx_current_wattage")})
    assert resolved["grid_power"] == "sensor.shelly_dom"
    assert _mapped(hass, resolved, "pv_power") == {"pv_power": "tlx_current_wattage"}


def test_names_saved_by_an_older_version_are_replaced():
    """The options used to save the made-up names of the brand's defaults."""
    hass = House({"SN1": TLX_WITH_METER})
    resolved = _map(hass, saved=dict(const.DEFAULT_SENSOR_MAP_GROWATT))
    assert _mapped(hass, resolved, "pv_power", "grid_import_today") == {
        "pv_power": "tlx_internal_wattage", "grid_import_today": "tlx_import_from_grid_today"}


def test_sensors_with_the_old_names_are_used_when_they_exist():
    """E.g. Grott over MQTT, where the user has named them this way."""
    hass = House({}, states={"sensor.growatt_pv_power": "900"})
    assert _map(hass)["pv_power"] == "sensor.growatt_pv_power"


def test_a_disabled_sensor_is_not_used():
    hass = House({"SN1": TLX_WITHOUT_METER}, disabled=("tlx_current_wattage",))
    assert not _map(hass)["inverter_power"]


def test_older_string_inverter():
    hass = House({"SN1": STRING})
    assert _mapped(hass, _map(hass), "pv_power", "pv_today", "total_production", "voltage_l1", "inverter_temp") == {
        "pv_power": "inverter_internal_wattage", "pv_today": "inverter_energy_today",
        "total_production": "inverter_energy_total", "voltage_l1": "inverter_reactive_voltage",
        "inverter_temp": "inverter_temperature"}


def test_two_inverters_are_read_as_one_plant():
    hass = House({"SN1": TLX_WITHOUT_METER, "SN2": TLX_WITHOUT_METER, "1234": PLANT})
    resolved = _map(hass)
    assert _mapped(hass, resolved, "pv_power", "pv_today", "total_production") == {
        "pv_power": "total_output_power", "pv_today": "total_energy_today", "total_production": "total_energy_output"}
    assert not resolved["pv1_power"]


# ── the grid: only what a meter has measured ──


def test_without_a_meter_the_zeros_are_not_a_measurement():
    hass = House({"SN1": TLX_WITHOUT_METER})
    assert {k: _map(hass)[k] for k in OF_THE_GRID} == dict.fromkeys(OF_THE_GRID, "")
    assert gw.has_grid_meter(hass) is False


def test_without_a_meter_the_house_load_is_unknown():
    raw = _readings(House({"SN1": TLX_WITHOUT_METER}))
    assert float(raw[const.SENSOR_PV_POWER]) == 2000
    assert raw[const.SENSOR_GRID_POWER_TOTAL] is None
    assert raw[const.SENSOR_LOAD_TOTAL] is None


def test_with_a_meter_the_exchange_is_export_minus_import():
    hass = House({"SN1": TLX_WITH_METER})
    raw = _readings(hass)
    assert float(raw[const.SENSOR_GRID_POWER_TOTAL]) == 1250     # + export
    assert float(raw[const.SENSOR_LOAD_TOTAL]) == 700
    hass.set("tlx_pac_to_grid_total", 0)
    hass.set("tlx_pac_to_user_total", 3100)
    assert float(_readings(hass)[const.SENSOR_GRID_POWER_TOTAL]) == -3100   # − import
    assert _mapped(hass, _map(hass), "load_power", "total_energy_import", "total_energy_export") == {
        "load_power": "tlx_pac_to_local_load", "total_energy_import": "tlx_import_from_grid_total",
        "total_energy_export": "tlx_export_to_grid_total"}


def test_a_meter_fitted_later_is_noticed():
    hass = House({"SN1": TLX_WITHOUT_METER})
    assert not _map(hass)["total_energy_import"]
    hass.set("tlx_import_from_grid_total", 0.4)
    assert _mapped(hass, _map(hass), "total_energy_import") == {"total_energy_import": "tlx_import_from_grid_total"}


def test_silent_meter_sensors_do_not_count_as_zero():
    hass = House({"SN1": TLX_WITH_METER})
    hass.set("tlx_pac_to_grid_total", "unavailable")
    assert _readings(hass)[const.SENSOR_GRID_POWER_TOTAL] is None


# ── hybrid inverters ──


def test_hybrid_battery_power_is_discharge_minus_charge():
    hass = House({"SN1": TLX_WITH_BATTERY})
    raw = _readings(hass, HYBRID)
    assert float(raw[const.SENSOR_BATTERY_POWER]) == -800        # − charging
    assert float(raw[const.SENSOR_BATTERY_SOC]) == 64
    assert _mapped(hass, _map(hass, HYBRID), "pv_today", "battery_charge_today", "battery_discharge_today") == {
        "pv_today": "tlx_solar_generation_today", "battery_charge_today": "tlx_all_batteries_charge_today",
        "battery_discharge_today": "tlx_all_batteries_discharge_today"}


def test_an_inverter_without_a_battery_gets_no_battery_sensors():
    """It still sends a state of charge of 0 % and a charge counter that nobody can explain."""
    resolved = _map(House({"SN1": TLX_WITHOUT_METER}))
    assert {k: e for k, e in resolved.items() if "battery" in k and e} == {}


def test_kilowatts_are_read_as_watts():
    raw = _readings(House({"SN1": MIX}), HYBRID)
    assert float(raw[const.SENSOR_PV_POWER]) == 2500
    assert float(raw[const.SENSOR_PV1_POWER]) == 1400
    assert float(raw[const.SENSOR_LOAD_TOTAL]) == 1200
    assert float(raw[const.SENSOR_GRID_POWER_TOTAL]) == 400
    assert float(raw[const.SENSOR_BATTERY_POWER]) == -900


def test_sph_balances_the_house_from_the_grid_and_the_battery():
    raw = _readings(House({"SN1": SPH}), HYBRID)
    assert float(raw[const.SENSOR_GRID_POWER_TOTAL]) == -250
    assert float(raw[const.SENSOR_BATTERY_POWER]) == 650
    assert float(raw[const.SENSOR_LOAD_TOTAL]) == 1000           # 100 PV + 650 + 250


# ── other brands are left alone ──


def test_growatt_sensors_do_not_get_into_another_brands_map():
    hass = House({"SN1": TLX_WITH_METER})
    other = co.build_sensor_map(hass, {const.CONF_INVERTER_BRAND: const.INVERTER_BRAND_SOFAR})
    assert other["pv_power"] == const.DEFAULT_SENSOR_MAP_SOFAR["pv_power"]
