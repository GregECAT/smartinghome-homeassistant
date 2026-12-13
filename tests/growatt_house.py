"""Growatt inverters as Home Assistant's growatt_server registers them, for test_growatt.py.

The keys are those of homeassistant/components/growatt_server/sensor/*.py (2026.12). The readings
of the string inverter are the ones a TLX without a grid meter sent on 2026-12-13: the import and
export counters have stood at zero for years and the "load" is the inverter's own production.
"""
from __future__ import annotations

import types

_W, _KW, _KWH = "W", "kW", "kWh"

TLX_WITHOUT_METER = {
    "tlx_energy_today": (3.0, _KWH), "tlx_energy_total": (17804.2, _KWH),
    "tlx_wattage_input_1": (1200.0, _W), "tlx_voltage_input_1": (410.0, "V"), "tlx_amperage_input_1": (2.9, "A"),
    "tlx_wattage_input_2": (800.0, _W), "tlx_voltage_input_2": (395.0, "V"), "tlx_amperage_input_2": (2.0, "A"),
    "tlx_wattage_input_3": (0.0, _W), "tlx_wattage_input_4": (0.0, _W),
    "tlx_solar_generation_today": ("unknown", _KWH), "tlx_solar_generation_total": (18190.0, _KWH),
    "tlx_internal_wattage": (2000.0, _W), "tlx_current_wattage": (1950.0, _W),
    "tlx_battery_1_discharge_w": (0.0, _W), "tlx_battery_2_discharge_w": (0.0, _W),
    "tlx_battery_1_charge_w": (0.0, _W), "tlx_battery_2_charge_w": (0.0, _W),
    "tlx_all_batteries_charge_total": (9.8, _KWH), "tlx_all_batteries_discharge_total": (12.4, _KWH),
    "tlx_export_to_grid_today": (0.0, _KWH), "tlx_export_to_grid_total": (0.0, _KWH),
    "tlx_load_consumption_today": (2.9, _KWH), "mix_load_consumption_total": (18192.6, _KWH),
    "tlx_statement_of_charge": (0, "%"), "tlx_pac_to_local_load": (1950.0, _W),
    "tlx_pac_to_user_total": (0.0, _W), "tlx_pac_to_grid_total": (0.0, _W),
    "tlx_import_from_grid_today": (0.0, _KWH), "tlx_import_from_grid_total": (0.0, _KWH),
}
TLX_WITH_METER = {
    **TLX_WITHOUT_METER,
    "tlx_export_to_grid_today": (1.1, _KWH), "tlx_export_to_grid_total": (9100.0, _KWH),
    "tlx_import_from_grid_today": (4.2, _KWH), "tlx_import_from_grid_total": (5200.0, _KWH),
    "tlx_pac_to_local_load": (700.0, _W), "tlx_pac_to_grid_total": (1250.0, _W),
}
TLX_WITH_BATTERY = {
    **TLX_WITH_METER, "tlx_statement_of_charge": (64, "%"), "tlx_solar_generation_today": (3.4, _KWH),
    "tlx_battery_1_charge_w": (500.0, _W), "tlx_battery_2_charge_w": (300.0, _W),
    "tlx_all_batteries_charge_today": (2.0, _KWH), "tlx_all_batteries_discharge_today": (1.0, _KWH),
}
MIX = {
    "mix_statement_of_charge": (55, "%"), "mix_battery_voltage": (52.1, "V"),
    "mix_battery_discharge_w": (0.0, _W), "mix_battery_charge": (0.9, _KW), "mix_battery_discharge_kw": (0.0, _KW),
    "mix_battery_charge_today": (2.0, _KWH), "mix_battery_discharge_today": (3.0, _KWH),
    "mix_battery_charge_lifetime": (800.0, _KWH), "mix_battery_discharge_lifetime": (700.0, _KWH),
    "mix_solar_generation_today": (6.0, _KWH), "mix_solar_generation_lifetime": (9000.0, _KWH),
    "mix_pv1_voltage": (350.0, "V"), "mix_pv2_voltage": (340.0, "V"), "mix_grid_voltage": (236.0, "V"),
    "mix_wattage_pv_1": (1.4, _KW), "mix_wattage_pv_2": (1.1, _KW), "mix_wattage_pv_all": (2.5, _KW),
    "mix_load_consumption": (1.2, _KW), "mix_export_to_grid": (0.4, _KW), "mix_import_from_grid": (0.0, _KW),
    "mix_export_to_grid_today": (1.0, _KWH), "mix_export_to_grid_lifetime": (2100.0, _KWH),
    "mix_import_from_grid_today": (0.5, _KWH),
}
SPH = {
    "mix_statement_of_charge": (70, "%"), "mix_battery_charge": (0.0, _W), "mix_battery_discharge_w": (650.0, _W),
    "mix_wattage_pv_all": (100.0, _W), "mix_export_to_grid": (0.0, _W), "mix_import_from_grid": (250.0, _W),
    "mix_export_to_grid_lifetime": (300.0, _KWH), "sph_grid_frequency": (50.01, "Hz"), "sph_temperature_1": (38.0, "°C"),
}
STRING = {
    "inverter_energy_today": (5.0, _KWH), "inverter_energy_total": (30100.0, _KWH),
    "inverter_wattage_input_1": (900.0, _W), "inverter_voltage_input_1": (500.0, "V"),
    "inverter_internal_wattage": (1700.0, _W), "inverter_current_wattage": (1650.0, _W),
    "inverter_reactive_voltage": (238.0, "V"), "inverter_frequency": (50.0, "Hz"), "inverter_temperature": (41.0, "°C"),
}
PLANT = {"total_output_power": (3600, _W), "total_energy_today": (8.0, _KWH), "total_energy_output": (47900.0, _KWH)}


class House:
    """hass with the entity registry and the states of the given devices {serial: readings}."""

    def __init__(self, devices, states=None, platform="growatt_server", disabled=()):
        self.values, entries = dict(states or {}), {}
        for serial, readings in devices.items():
            for key, (value, unit) in readings.items():
                # names follow the language of the installation — nothing may depend on them
                entity_id = f"sensor.{serial.lower()}_{abs(hash(key)) % 10**8}"
                entries[entity_id] = types.SimpleNamespace(
                    entity_id=entity_id, unique_id=f"{serial}-{key}", platform=platform, device_id=serial,
                    disabled_by="integration" if key in disabled else None, config_entry_id="plant")
                if key not in disabled:
                    self.values[entity_id] = (value, {"unit_of_measurement": unit})
        self.registry = types.SimpleNamespace(entities=entries, async_get=entries.get)
        self.states = types.SimpleNamespace(get=self._state, async_entity_ids=lambda _domain=None: [])

    def _state(self, entity_id):
        value = self.values.get(entity_id)
        if value is None:
            return None
        state, attributes = value if isinstance(value, tuple) else (value, {})
        return types.SimpleNamespace(state=str(state), attributes=attributes)

    def entity(self, key, serial="SN1"):
        return next((e.entity_id for e in self.registry.entities.values() if e.unique_id == f"{serial}-{key}"), None)

    def set(self, key, value, serial="SN1"):
        entity_id = self.entity(key, serial)
        self.values[entity_id] = (value, self.values[entity_id][1])
