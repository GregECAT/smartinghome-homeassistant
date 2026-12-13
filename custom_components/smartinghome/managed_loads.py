# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Which of the user's switches the Autopilot may use.

Three roles, all chosen in the panel; a role without an entity is simply not used:

  boiler   settings "boiler_surplus".entity     W4b (boiler_surplus.py), or the W4 cascades
  ac       settings "managed_loads".ac          W4 cascades: from 3 kW of PV surplus
  socket2  settings "managed_loads".socket2     W4 cascades: from 4 kW of PV surplus

The devices of the peak load guard (W5) are a separate list: "peak_load_control".devices.

Until v1.121.0 these were constants from the author's house — each customer's Autopilot sent
commands to switches the customer did not have. migrate() writes those defaults into the
settings of the installations that really have the entities, once; nowhere else in the code
is an entity of a particular house allowed.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

_LOGGER = logging.getLogger(__name__)

SETTINGS_KEY = "managed_loads"

# role → its name in the decision log
LABELS = {"boiler": "bojler", "ac": "AC", "socket2": "gniazdko"}
_ALIASES = {"bojler": "boiler", "klimatyzacja": "ac", "gniazdko": "socket2"}

# Autopilot actions (autopilot_actions.py) that make no sense without their load
_ACTION_LOAD = {
    "voltage_boiler": "boiler", "surplus_boiler": "boiler",
    "voltage_klima": "ac", "surplus_klima": "ac",
    "surplus_gniazdko": "socket2",
}


def resolve(settings: dict[str, Any]) -> dict[str, str]:
    """Settings → {role: entity_id}, only the roles that have an entity."""
    saved = settings.get(SETTINGS_KEY) or {}
    chosen = {
        "boiler": (settings.get("boiler_surplus") or {}).get("entity"),
        "ac": saved.get("ac"),
        "socket2": saved.get("socket2"),
    }
    return {role: str(entity) for role, entity in chosen.items() if entity}


def find(loads: dict[str, str], name: str) -> str | None:
    """Entity of a load named by the AI ("boiler", "bojler", "ac", "klimatyzacja", …)."""
    key = str(name).lower().strip()
    return loads.get(_ALIASES.get(key, key))


def action_available(action_id: str, loads: dict[str, str]) -> bool:
    """False for an action whose load the user has not chosen."""
    if action_id == "surplus_emergency_off":
        return bool(loads)
    role = _ACTION_LOAD.get(action_id)
    return role is None or role in loads


# ── One-time migration from v1.121.0 and older ──

_OLD_BOILER = "switch.bojler_3800"
_OLD_LOADS = {"ac": "switch.klimatyzacja_socket_1", "socket2": "switch.drugie_gniazdko"}
_OLD_GUARD = (
    {"entity": _OLD_LOADS["socket2"], "name": "Grzejnik", "power_w": 2000, "mode": "shed"},
    {"entity": _OLD_LOADS["ac"], "name": "Klimatyzator", "power_w": 1200, "mode": "off"},
)
# One of these is in the settings of every installation that has run before
_USED_BEFORE = ("inverter_brand", "inverter_capabilities", "autopilot_enabled")


def migrate(settings: dict[str, Any], exists: Callable[[str], bool]) -> dict[str, Any]:
    """Settings to save so that an updated installation keeps the loads it has been using.

    Runs once: the "managed_loads" key, even empty, marks it as done — a load the user removes
    later does not come back. A new installation gets only that mark, also when one of its
    switches happens to have the same name.
    """
    if SETTINGS_KEY in settings:
        return {}
    if not any(key in settings for key in _USED_BEFORE):
        return {SETTINGS_KEY: {}}
    updates: dict[str, Any] = {SETTINGS_KEY: {role: e for role, e in _OLD_LOADS.items() if exists(e)}}

    boiler = settings.get("boiler_surplus") or {}
    if exists(_OLD_BOILER):
        if boiler.get("entity") is None:
            updates["boiler_surplus"] = {**boiler, "entity": _OLD_BOILER}
    elif boiler.get("entity") == _OLD_BOILER:
        updates["boiler_surplus"] = {k: v for k, v in boiler.items() if k != "entity"}

    guard = settings.get("peak_load_control") or {}
    devices = guard.get("devices")
    if devices is None:
        kept = [dict(d) for d in _OLD_GUARD if exists(d["entity"])]
    else:
        # saving the W5 card stored the defaults it was filled with
        foreign = {e for e in _OLD_LOADS.values() if not exists(e)}
        kept = [d for d in devices if d.get("entity") not in foreign]
    if kept != (devices or []):
        updates["peak_load_control"] = {**guard, "devices": kept}
    return updates


async def async_migrate(hass: HomeAssistant) -> None:
    """Run migrate() before the Autopilot reads its loads (async_setup_entry)."""
    from .settings_io import get_path, read_async, write_async

    settings = await read_async(hass)
    if not settings and await hass.async_add_executor_job(lambda: get_path(hass).exists()):
        return  # an unreadable file is not a new installation: try again on the next start
    registry = er.async_get(hass)
    scanned = (settings.get("inverter_capabilities") or {}).get("switches") or {}

    def exists(entity_id: str) -> bool:
        # At start-up most integrations have no states yet, and a cloud plug can be offline
        # for days: the registry knows the entity anyway. Entities without a unique_id are
        # not in it — the Autopilot's last scan of the switches is.
        return (registry.async_get(entity_id) is not None or hass.states.get(entity_id) is not None
                or entity_id in scanned)

    updates = migrate(settings, exists)
    if not updates:
        return
    await write_async(hass, updates)
    loads = resolve({**settings, **updates})
    if loads:
        _LOGGER.info("Loads used so far are now saved in the settings: %s", loads)
