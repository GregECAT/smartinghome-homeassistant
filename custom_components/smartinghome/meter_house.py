# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Energia i koszty: the house behind the meter — the roof, the heat pump and the right counter.

Pure functions over hourly series (local naive hour start, kWh); Home Assistant is read in meter_ws.py.
"""
from __future__ import annotations

import statistics as pystats
from datetime import datetime, timedelta
from typing import Any

from . import meter_tariffs as mt

Hours = list[tuple[datetime, float]]

# The tariff of the integration → the closest one of the cost panel
_TARIFFS = {"g11": "G11", "g12": "G12", "g12w": "G12", "g12n": "G12", "g13": "G13", "dynamic": "G11"}
NIGHTS_NEEDED = 3


def site_defaults(entry: dict[str, Any] | None) -> dict[str, str]:
    """What the panel assumes until somebody saves its settings: a home on the tariff of the integration."""
    tariff = _TARIFFS.get(str((entry or {}).get("tariff") or "").lower())
    return {"site_kind": "home", "tariff": tariff} if tariff else {}


def pick_source(candidates: list[dict[str, str]], used: set[str], metered: bool) -> dict[str, str] | None:
    """The meter taken without asking: the first counter that moves.

    When none does, a new external one (eLicznik before its first data) is waited for; a counter of an inverter
    without a grid meter shows zero for ever and is not a meter at all.
    """
    for item in candidates:
        if item["id"] in used:
            return item
    external = next((x for x in candidates if ":" in x["id"]), None)
    return external or (candidates[0] if candidates and metered else None)


def house_balance(imp: Hours, exp: Hours, pv: Hours, tariff: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """Production, self-consumption and the use of the house in this and the previous month.

    Only hours the meter has already sent are counted (eLicznik is a day late). Without the energy sent to the grid,
    or without the production, the use of the house is unknown → None. Not for installations with a battery.
    """
    if not exp or not pv or not imp:
        return None
    out_by, pv_by = dict(exp), dict(pv)
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    previous = (month - timedelta(days=1)).replace(day=1)

    def block(begin: datetime, end: datetime) -> dict[str, Any] | None:
        hours = [(t, k, out_by.get(t, 0.0), pv_by[t]) for t, k in imp if begin <= t < end and t in pv_by]
        if not hours:
            return None
        bought, sent, made = (sum(h[i] for h in hours) for i in (1, 2, 3))
        own = max(0.0, made - sent)
        house = bought + own
        saved = mt.cost_hours(tariff, [(t, max(0.0, p - e)) for t, _, e, p in hours])
        return {
            "hours": len(hours), "production_kwh": round(made, 2), "export_kwh": round(sent, 2),
            "import_kwh": round(bought, 2), "self_kwh": round(own, 2), "house_kwh": round(house, 2),
            "autarky_pct": round(own / house * 100, 1) if house > 0 else None,
            "self_pct": round(own / made * 100, 1) if made > 0 else None,
            "saved": saved["variable"],
        }

    current, before = block(month, now + timedelta(days=1)), block(previous, month)
    return {"current_month": current, "previous_month": before} if current or before else None


def house_days(imp: Hours, exp: Hours, pv: Hours) -> dict[str, float]:
    """kWh used by the house on every whole day; {} when the roof makes it unknown (one half of it is missing)."""
    if bool(exp) != bool(pv):
        return {}
    out_by, pv_by = dict(exp), dict(pv)
    days: dict[str, list[float]] = {}
    for t, k in imp:
        if pv and t not in pv_by:
            continue
        days.setdefault(t.date().isoformat(), []).append(k + pv_by.get(t, 0.0) - out_by.get(t, 0.0))
    return {day: round(max(0.0, sum(v)), 3) for day, v in days.items() if len(v) >= 23}


def pump_share(pump: dict[str, float], house: dict[str, float]) -> dict[str, Any] | None:
    """How much of the house is the heat pump, on days both have whole (the pump's first day is not)."""
    first = min(pump, default="")
    days = [d for d in pump if d != first and house.get(d, 0.0) > 0]
    if not days:
        return None
    own, all_ = sum(pump[d] for d in days), sum(house[d] for d in days)
    return {"days": len(days), "pump_kwh": round(own, 2), "house_kwh": round(all_, 2), "pct": round(min(100.0, own / all_ * 100), 1)}


def night_without_pump(night: Hours, pump: dict[datetime, float]) -> int | None:
    """Median W of the night hours with the heat pump taken out; None until it is known for a few nights."""
    rest = [max(0.0, k - pump[t]) for t, k in night if t in pump]
    if len({t.date() for t, _ in night if t in pump}) < NIGHTS_NEEDED:
        return None
    return round(pystats.median(rest) * 1000)


def pump_hours(days: dict[str, Any]) -> dict[datetime, float]:
    """Hourly kWh of the pump from its day log; its first day is left out."""
    out: dict[datetime, float] = {}
    for day in sorted(days)[1:]:
        begin = datetime.fromisoformat(day)
        for hour, kwh in enumerate((days[day] or {}).get("h") or []):
            out[begin.replace(hour=hour)] = float(kwh or 0.0)
    return out
