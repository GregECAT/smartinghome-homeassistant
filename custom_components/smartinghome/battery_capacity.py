# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Capacity of the battery (kWh) — one place, no Home Assistant imports (unit-testable).

Order: the number typed in the panel (settings "battery_capacity_kwh"), then the entity
mapped as "battery_capacity_kwh", then 10.2 kWh. The coordinator works it out every cycle
and publishes it as data["battery_capacity_kwh"]; everybody else reads it with capacity_in().
The panel follows the same order (panel.js: _batteryCapacity).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .const import BATTERY_CAPACITY_MAX_KWH, BATTERY_CAPACITY_MIN_KWH, DEFAULT_BATTERY_CAPACITY

CAPACITY_KEY = "battery_capacity_kwh"  # the same in the settings, the sensor map and the data
DEFAULT_KWH = DEFAULT_BATTERY_CAPACITY / 1000

# Ah says nothing about energy without the voltage of the battery
_KWH_PER_UNIT = {"kWh": 1.0, "Wh": 0.001}


def _plausible(value: Any, factor: float = 1.0) -> float | None:
    """The value in kWh, None when no house battery has that size (0, Wh typed as kWh, text)."""
    try:
        kwh = float(value) * factor
    except (TypeError, ValueError):
        return None
    return kwh if BATTERY_CAPACITY_MIN_KWH <= kwh <= BATTERY_CAPACITY_MAX_KWH else None


def state_capacity_kwh(state: Any) -> float | None:
    """Capacity given by an entity in kWh or Wh, None for any other unit or no reading."""
    factor = _KWH_PER_UNIT.get(state.attributes.get("unit_of_measurement")) if state is not None else None
    return _plausible(state.state, factor) if factor else None


def battery_capacity_kwh(settings: Mapping[str, Any] | None, state: Any = None) -> float:
    """Capacity of this house's battery: the setting, else the mapped entity, else the default."""
    return _plausible((settings or {}).get(CAPACITY_KEY)) or state_capacity_kwh(state) or DEFAULT_KWH


def capacity_in(data: Mapping[str, Any]) -> float:
    """Capacity published by the coordinator (a house without a battery publishes none)."""
    return data.get(CAPACITY_KEY) or DEFAULT_KWH
