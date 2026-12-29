# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Breakers that Home Assistant shows as ordinary switches.

A Tuya breaker with a meter in the distribution board comes with a "switch" entity. On the grid meter it
is the main breaker: switched off, it takes the whole house with it — the router and Home Assistant too —
and nobody can switch it back on from the panel. So

- the main breaker is never offered as a load, shown as a tile, given to the AI or sent a command
  (either way: switching a tripped breaker back on from afar is no better);
- any other breaker of the board is not switched with one tap and not shown to the AI, but may be chosen
  as a load on purpose (e.g. a three-phase boiler).

Relays of other makers (a Shelly EM driving a contactor) are normal loads, unless their name says
"wyłącznik główny".
"""

from __future__ import annotations

import logging
import re
from typing import Any

from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .meter_device import PHASES, _norm, phase_of

_LOGGER = logging.getLogger(__name__)

# Integrations of Tuya devices: Home Assistant's own and the local ones
_TUYA = frozenset({"tuya", "tuya_local", "localtuya", "xtend_tuya"})
_TUYA_PHASE = re.compile(r"phase_[abc](?:[a-z]*)$")
_NAMED_MAIN = re.compile(
    r"^\W*(?:wy[łl][ąa]cznik g[łl][óo]wny|g[łl][óo]wny wy[łl][ąa]cznik|main breaker)"
    r"(?: (?:domu|budynku|mieszkania|pr[ąa]du|zasilania|instalacji))?\s*(?:$|[^\w\s])", re.IGNORECASE)

# What only the meter at the grid connection gives…
_GRID_ROLES = ("power_entity", *(f"power_{p}" for p in PHASES), "energy_stat", "export_stat",
               "import_counter", "export_counter", "import_stats", "export_stats")
_GRID_KEYS = ("grid_power", "load_power", *(f"power_{p}" for p in PHASES), "total_energy_import", "total_energy_export")
# …and what may be borrowed from any plug
_LINE_KEYS = tuple(f"{kind}_{p}" for kind in ("voltage", "current") for p in PHASES)

_told: set[str] = set()  # refusals already in the log
_LOAD_SETTINGS = ("boiler_surplus", "managed_loads", "peak_load_control", "heating", "heat_pump")


def kind(hass: Any, entity_id: str, meter: dict[str, Any] | None = None) -> str | None:
    """"main", "other" (a breaker of the board) or None; meter — settings "meter" when they are at hand."""
    if not str(entity_id).startswith("switch."):
        return None
    registry = er.async_get(hass)
    entry = registry.async_get(entity_id)
    if entry is None:
        return None
    names = (entry.name, entry.original_name)
    if any(isinstance(n, str) and _NAMED_MAIN.search(n) for n in names):
        return "main"
    if entry.platform not in _TUYA or not entry.device_id:
        return None
    breaker = _measures_phases(registry, entry.device_id)
    grid, line = _measured_by(hass, meter)

    def on_device(ids: set[str]) -> bool:
        return any(e is not None and e.device_id == entry.device_id for e in map(registry.async_get, ids))

    if on_device(grid) or (breaker and on_device(line)):
        return "main"
    return "other" if breaker else None


def find(hass: Any) -> dict[str, list[str]]:
    """{"main": [entity, …], "other": […]} — for the panels."""
    out: dict[str, list[str]] = {"main": [], "other": []}
    for entity_id in sorted(er.async_get(hass).entities):
        found = kind(hass, entity_id)
        if found:
            out[found].append(entity_id)
    return out


def _measures_phases(registry: Any, device_id: str) -> bool:
    phases = set()
    for e in er.async_entries_for_device(registry, device_id, include_disabled_entities=True):
        if not e.entity_id.startswith("sensor."):
            continue
        if e.platform == "tuya" and _TUYA_PHASE.search(str(e.unique_id)):
            return True  # keys of the categories dlq (breaker) and zndb (meter)
        phases.add(phase_of(_norm(e.entity_id, e.original_name)))
    return len(phases - {None}) > 1


def _measured_by(hass: Any, meter: dict[str, Any] | None) -> tuple[set[str], set[str]]:
    """Entities the grid connection is measured with: (power and energy, voltage and current)."""
    grid: set[str] = set()
    line: set[str] = set()

    def take(source: Any, keys: tuple[str, ...], into: set[str]) -> None:
        for key in keys if isinstance(source, dict) else ():
            value = source.get(key)
            into.update(str(v) for v in (value if isinstance(value, (list, tuple)) else [value]) if v)

    meters, maps = [meter], []
    for data in (getattr(hass, "data", None) or {}).get(DOMAIN, {}).values():
        coordinator = data.get("coordinator") if isinstance(data, dict) else None
        meters.append(getattr(coordinator, "meter_settings", None))
        maps.append(getattr(coordinator, "_sensor_map", None))
    for cfg in meters:
        take(cfg, _GRID_ROLES, grid)
        take(cfg, _LINE_KEYS, line)
    for sensor_map in maps:
        take(sensor_map, _GRID_KEYS, grid)
        take(sensor_map, _LINE_KEYS, line)
    return grid, line


# ── the gate ──


def why(entity_ids: list[str]) -> str:
    return (f"{', '.join(entity_ids)} to wyłącznik główny z licznikiem — jego wyłączenie odcina cały dom, razem "
            "z internetem i Home Assistantem, więc Smarting HOME nim nie steruje. Wybierz inny przełącznik.")


def is_main(hass: Any, entity_id: str, meter: dict[str, Any] | None = None) -> bool:
    """The last check before a command; the first refusal is logged."""
    if kind(hass, entity_id, meter) != "main":
        return False
    if entity_id not in _told:
        _told.add(entity_id)
        _LOGGER.warning("Not switching %s: it is the main breaker of the house", entity_id)
    return True


def allowed(hass: Any, entity_ids: str | list[str]) -> list[str]:
    """The entities that may be switched; ValueError when none is left."""
    ids = [entity_ids] if isinstance(entity_ids, str) else list(entity_ids)
    left = [e for e in ids if not is_main(hass, e)]
    if ids and not left:
        raise ValueError(why(ids))
    return left


def without_main(hass: Any, settings: dict[str, Any]) -> dict[str, Any]:
    """Settings of the Autopilot's loads without a main breaker somebody has chosen."""
    meter = settings.get("meter")

    def main(entity: Any) -> bool:
        return bool(entity) and is_main(hass, str(entity), meter)

    out = dict(settings)
    boiler = settings.get("boiler_surplus") or {}
    if main(boiler.get("entity")):
        out["boiler_surplus"] = {**boiler, "entity": ""}
    loads = settings.get("managed_loads") or {}
    if any(main(e) for e in loads.values()):
        out["managed_loads"] = {role: e for role, e in loads.items() if not main(e)}
    guard = settings.get("peak_load_control") or {}
    if any(main(d.get("entity")) for d in guard.get("devices") or []):
        out["peak_load_control"] = {**guard, "devices": [d for d in guard["devices"] if not main(d.get("entity"))]}
    out["peak_load_shed"] = [e for e in settings.get("peak_load_shed") or [] if not main(e)]
    return out


def refused_in(hass: Any, settings: dict[str, Any]) -> list[str]:
    """Main breakers named in the settings of something that switches."""
    found: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, (list, tuple)):
            for v in value:
                walk(v)
        elif isinstance(value, str) and value.startswith("switch.") and value not in found:
            if kind(hass, value, settings.get("meter")) == "main":
                found.add(value)

    for key in _LOAD_SETTINGS:
        walk(settings.get(key))
    return sorted(found)


def reject(hass: Any, connection: Any, msg_id: int, settings: dict[str, Any]) -> bool:
    """Answer a WebSocket save that would make a load of the main breaker with an error."""
    found = refused_in(hass, settings)
    if found:
        connection.send_error(msg_id, "main_breaker", why(found))
    return bool(found)
