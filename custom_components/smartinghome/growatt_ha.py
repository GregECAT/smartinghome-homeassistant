# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Growatt through Home Assistant's growatt_server integration (Growatt cloud) — read only.

Its sensors are named after the serial number of the inverter, so they are found by unique_id
("<serial>-<key>"). Grid and battery power come as two sensors, one per direction: flows() joins
them in the panel's convention (grid + export / − import, battery + discharge / − charge).

An inverter without a grid meter (Growatt smart meter / CT) sends zeros as import and export and
its own production as the load. That is no measurement: those sensors stay out of the sensor map
until one of the counters of the exchange has moved.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .grid_sign import state_watts

GROWATT_PLATFORM = "growatt_server"

# sensor_map key → growatt_server keys, the first that the inverter has wins. The families: tlx
# (MIN / TL-X / TL-XH), mix and sph (hybrids; sph shares the mix_ names), inverter (older string
# inverters), storage (SPF).
_PV: dict[str, tuple[str, ...]] = {
    "pv_power": ("tlx_internal_wattage", "mix_wattage_pv_all", "inverter_internal_wattage", "storage_solar_production"),
    "pv1_power": ("tlx_wattage_input_1", "mix_wattage_pv_1", "inverter_wattage_input_1"),
    "pv1_voltage": ("tlx_voltage_input_1", "mix_pv1_voltage", "inverter_voltage_input_1"),
    "pv1_current": ("tlx_amperage_input_1", "inverter_amperage_input_1"),
    "pv2_power": ("tlx_wattage_input_2", "mix_wattage_pv_2", "inverter_wattage_input_2"),
    "pv2_voltage": ("tlx_voltage_input_2", "mix_pv2_voltage", "inverter_voltage_input_2"),
    "pv2_current": ("tlx_amperage_input_2", "inverter_amperage_input_2"),
    "pv3_power": ("tlx_wattage_input_3", "inverter_wattage_input_3"),
    "pv4_power": ("tlx_wattage_input_4",),
    # Without a battery: what the inverter has given to the house (AC)
    "pv_today": ("tlx_energy_today", "mix_solar_generation_today", "inverter_energy_today",
                 "storage_solar_output_today"),
    "total_production": ("tlx_energy_total", "mix_solar_generation_lifetime", "inverter_energy_total",
                         "storage_solar_output_lifetime"),
    "inverter_power": ("tlx_current_wattage", "inverter_current_wattage"),
    "inverter_temp": ("tlx_temperature_1", "sph_temperature_1", "inverter_temperature"),
    # tlx_reactive_voltage is measured between two phases (about 400 V) — not a phase voltage
    "voltage_l1": ("mix_grid_voltage", "inverter_reactive_voltage", "storage_grid_voltage"),
    "grid_frequency": ("tlx_frequency", "sph_grid_frequency", "inverter_frequency", "storage_ac_output_frequency"),
}
_BATTERY: dict[str, tuple[str, ...]] = {
    "battery_soc": ("tlx_statement_of_charge", "mix_statement_of_charge", "storage_battery_percentage"),
    "battery_voltage": ("mix_battery_voltage", "storage_battery_voltage"),
    "battery_charge_today": ("tlx_all_batteries_charge_today", "mix_battery_charge_today", "storage_charge_today"),
    "battery_discharge_today": ("tlx_all_batteries_discharge_today", "mix_battery_discharge_today",
                                "storage_storage_production_today"),
    "total_battery_charge": ("tlx_all_batteries_charge_total", "mix_battery_charge_lifetime",
                             "storage_charge_storage_lifetime"),
    "total_battery_discharge": ("tlx_all_batteries_discharge_total", "mix_battery_discharge_lifetime",
                                "storage_storage_production_lifetime"),
}
# With a battery the AC output is not the production: part of it waits in the battery
_PV_WITH_BATTERY: dict[str, tuple[str, ...]] = {
    "pv_today": ("tlx_solar_generation_today",),
    "total_production": ("tlx_solar_generation_total",),
}
_GRID: dict[str, tuple[str, ...]] = {
    "load_power": ("tlx_pac_to_local_load", "mix_load_consumption", "storage_load_consumption"),
    "grid_import_today": ("tlx_import_from_grid_today", "mix_import_from_grid_today", "storage_import_from_grid_today"),
    "grid_export_today": ("tlx_export_to_grid_today", "mix_export_to_grid_today"),
    "total_energy_import": ("tlx_import_from_grid_total", "storage_import_from_grid_total"),
    "total_energy_export": ("tlx_export_to_grid_total", "mix_export_to_grid_lifetime"),
    "total_load_consumption": ("mix_load_consumption_total", "mix_load_consumption_lifetime"),
}
_PLANT: dict[str, str] = {
    "pv_power": "total_output_power", "pv_today": "total_energy_today", "total_production": "total_energy_output",
}
# Counters of the exchange with the grid: a meter that works has moved at least one of them
_EXCHANGE = ("tlx_import_from_grid_total", "tlx_export_to_grid_total", "mix_export_to_grid_lifetime",
             "mix_import_from_grid_today", "storage_import_from_grid_total")
# (gives, takes) in W or kW: the first pair that the inverter has
_GRID_FLOW = ((("tlx_pac_to_grid_total",), ("tlx_pac_to_user_total",)),
              (("mix_export_to_grid",), ("mix_import_from_grid",)))
_BATTERY_FLOW = ((("tlx_battery_1_discharge_w", "tlx_battery_2_discharge_w"),
                  ("tlx_battery_1_charge_w", "tlx_battery_2_charge_w")),
                 (("mix_battery_discharge_kw", "mix_battery_discharge_w"), ("mix_battery_charge",)))

Device = dict[str, str]  # growatt_server key → entity_id


def _devices(hass: HomeAssistant) -> tuple[list[Device], Device]:
    """(the inverters, the sensors of the whole plant)."""
    by_serial: dict[str, Device] = {}
    plant: Device = {}
    for entry in er.async_get(hass).entities.values():
        if entry.platform != GROWATT_PLATFORM or entry.disabled_by or not entry.entity_id.startswith("sensor."):
            continue
        serial, _, key = str(entry.unique_id or "").rpartition("-")
        if key.startswith("total_"):
            plant[key] = entry.entity_id
        elif serial:
            by_serial.setdefault(serial, {})[key] = entry.entity_id
    return [d for d in by_serial.values() if any(k in d for k in _PV["pv_power"])], plant


def _counts(hass: HomeAssistant, entity_id: str | None) -> bool:
    state = hass.states.get(entity_id) if entity_id else None
    try:
        return state is not None and float(state.state) > 0
    except ValueError:
        return False


def _metered(hass: HomeAssistant, inverters: list[Device]) -> Device | None:
    """The inverter that the grid meter is connected to."""
    return next((d for d in inverters if any(_counts(hass, d.get(k)) for k in _EXCHANGE)), None)


def has_grid_meter(hass: HomeAssistant) -> bool:
    return _metered(hass, _devices(hass)[0]) is not None


def sensors(hass: HomeAssistant, battery: bool) -> dict[str, str]:
    """sensor_map key → entity_id ({} — the integration is not here)."""
    inverters, plant = _devices(hass)
    if not inverters:
        return {}
    if len(inverters) > 1:  # the strings of several inverters have no place in one map
        found = {key: plant[name] for key, name in _PLANT.items() if name in plant}
    else:
        tables = {**_PV, **(_BATTERY if battery else {})}
        if battery:
            tables |= {key: names + _PV[key] for key, names in _PV_WITH_BATTERY.items()}
        found = _pick(tables, inverters[0])
    metered = _metered(hass, inverters)
    return {**found, **(_pick(_GRID, metered) if metered else {})}


def _pick(tables: dict[str, tuple[str, ...]], device: Device) -> dict[str, str]:
    out = {}
    for key, names in tables.items():
        entity_id = next((device[name] for name in names if name in device), None)
        if entity_id:
            out[key] = entity_id
    return out


def flows(hass: HomeAssistant, battery: bool) -> dict[str, float | None]:
    """{"grid_power": W, "battery_power": W} from the pairs of one-way sensors; None — not measured."""
    inverters, _plant = _devices(hass)
    metered = _metered(hass, inverters)
    out: dict[str, float | None] = {"grid_power": _flow(hass, metered, _GRID_FLOW) if metered else None}
    if battery and len(inverters) == 1:
        out["battery_power"] = _flow(hass, inverters[0], _BATTERY_FLOW)
    return out


def _flow(hass: HomeAssistant, device: Device, pairs: tuple) -> float | None:
    for names_out, names_in in pairs:
        sides = [[device[n] for n in names if n in device] for names in (names_out, names_in)]
        if not all(sides):
            continue
        if names_out[0].startswith("mix_"):
            sides = [side[:1] for side in sides]  # the same power in kW and in W, not two batteries
        values = [[state_watts(hass.states.get(e)) for e in side] for side in sides]
        if any(v is None for side in values for v in side):
            return None
        return sum(values[0]) - sum(values[1])
    return None
