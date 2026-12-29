"""A Tuya breaker with a meter as Home Assistant's own Tuya integration registers it (2026.12).

Keys and names are those of homeassistant/components/tuya/{sensor,switch}.py; the readings are what the
device of 2026-12-29 sent (category dlq, product "Breaker"): kW, always positive.
"""
from __future__ import annotations

import types

DEV = "bf0123456789abcdefgh"
_PHASES = {"a": "l1", "b": "l2", "c": "l3"}


def _entry(entity_id, key, name, unit="", device_class="", state_class="", **kw):
    return types.SimpleNamespace(**{
        "entity_id": entity_id, "domain": entity_id.split(".")[0], "platform": "tuya", "device_id": "dev-breaker",
        "unique_id": f"tuya.{DEV}{key}", "original_name": name, "name": None, "translation_key": None,
        "unit_of_measurement": unit, "device_class": None, "original_device_class": device_class,
        "capabilities": {"state_class": state_class} if state_class else None,
        "disabled_by": None, "hidden_by": None, "entity_category": None, **kw})


def breaker(phases="abc", counters=True, switch=True, v2=False, prefix="licznik", device_id="dev-breaker"):
    """Registry entries of the device; v2 — the newer frame, with reactive power and power factor."""
    out = []
    for c in phases:
        out += [
            _entry(f"sensor.{prefix}_phase_{c}_current", f"phase_{c}electriccurrent", f"Phase {c.upper()} current",
                   "A", "current", "measurement"),
            _entry(f"sensor.{prefix}_phase_{c}_power", f"phase_{c}power", f"Phase {c.upper()} power",
                   "kW", "power", "measurement"),
            # Polish names have no "phase_a" in them: the unique_id has to do
            _entry(f"sensor.{prefix}_napiecie_fazy_{c}", f"phase_{c}voltage", f"Napięcie fazy {c.upper()}",
                   "V", "voltage", "measurement"),
        ]
        if v2:
            out += [
                _entry(f"sensor.{prefix}_phase_{c}_reactive", f"phase_{c}reactivepower", "Reactive", "kvar",
                       "reactive_power", "measurement"),
                _entry(f"sensor.{prefix}_phase_{c}_pf", f"phase_{c}powerfactor", "PF", "", "power_factor", "measurement"),
            ]
    if counters:
        out += [
            _entry(f"sensor.{prefix}_total_energy", "total_forward_energy", "Total energy", "kWh", "energy",
                   "total_increasing"),
            _entry(f"sensor.{prefix}_total_production", "reverse_energy_total", "Total production", "kWh", "energy",
                   "total_increasing"),
        ]
    out.append(_entry(f"sensor.{prefix}_leakage", "leakage_current", "Leakage current", "mA", "current", "measurement"))
    if switch:
        out += [
            _entry(f"switch.{prefix}_switch", "switch", "Switch"),
            _entry(f"switch.{prefix}_child_lock", "child_lock", "Child lock", entity_category="config"),
        ]
    for e in out:
        e.device_id = device_id
        e.unique_id = e.unique_id.replace(DEV, DEV + device_id)
    return out


def plug(prefix="gniazdko", device_id="dev-plug"):
    """An ordinary Tuya plug with a power reading — neither a grid meter nor a breaker."""
    out = [
        _entry(f"switch.{prefix}", "switch_1", "Socket 1"),
        _entry(f"sensor.{prefix}_power", "cur_power", "Power", "W", "power", "measurement"),
        _entry(f"sensor.{prefix}_voltage", "cur_voltage", "Voltage", "V", "voltage", "measurement"),
        _entry(f"sensor.{prefix}_energy", "add_ele", "Total energy", "kWh", "energy", "total_increasing"),
    ]
    for e in out:
        e.device_id = device_id
    return out


def rows(entries, device_name="Licznik"):
    """What smartinghome/meter/detect hands to propose_mapping()."""
    return [{
        "entity_id": e.entity_id, "platform": e.platform, "device_id": e.device_id, "device_name": device_name,
        "unique_id": e.unique_id, "original_name": e.original_name, "translation_key": "",
        "unit": e.unit_of_measurement, "device_class": e.original_device_class,
        "state_class": (e.capabilities or {}).get("state_class", ""), "disabled": e.disabled_by is not None,
    } for e in entries if e.domain == "sensor"]


# settings "meter" after "Wykryj licznik" → "Użyj zaznaczonych"
METER = {
    "power_sign": "unsigned", "import_counter": "sensor.licznik_total_energy",
    "export_counter": "sensor.licznik_total_production", "energy_stat": "tauron_importer:zuzycie",
    "export_stat": "tauron_importer:oddanie",
    **{f"power_{p}": f"sensor.licznik_phase_{c}_power" for c, p in _PHASES.items()},
    **{f"current_{p}": f"sensor.licznik_phase_{c}_current" for c, p in _PHASES.items()},
    **{f"voltage_{p}": f"sensor.licznik_napiecie_fazy_{c}" for c, p in _PHASES.items()},
}


def registry(entries):
    """Stand-in for homeassistant.helpers.entity_registry with these entities."""
    by_id = {e.entity_id: e for e in entries}
    reg = types.SimpleNamespace(entities=by_id, async_get=by_id.get)
    return types.SimpleNamespace(
        async_get=lambda _hass: reg,
        async_entries_for_device=lambda _reg, device_id, include_disabled_entities=False: [
            e for e in entries if e.device_id == device_id and (include_disabled_entities or e.disabled_by is None)])
