# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Autopilot Engine for Smarting HOME.

AI-powered strategy evaluation and hourly energy plan estimation.
Supports 6 strategies: Max Self-Consumption, Max Profit, Battery Protection,
Zero Export, Weather Adaptive, AI Full Autonomy.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from .const import (
    AutopilotStrategy,
    AUTOPILOT_STRATEGY_LABELS,
    AUTOPILOT_STRATEGY_DESCRIPTIONS,
    G13Zone,
    G13_PRICES,
    G13_WINTER_SCHEDULE,
    G13_SUMMER_SCHEDULE,
    WINTER_MONTHS,
    DEFAULT_BATTERY_CAPACITY,
    DEFAULT_ENERGY_PROVIDER,
    TariffType,
    RCE_PROSUMER_COEFFICIENT,
)
from .heat_pump import prompt_lines as heat_pump_lines
from .pl_holidays import tariff_weekday
from .weather_sources import outdoor_temp
from .tariff_prompt import (
    build_tariff_prompt_context,
    render_tariff_schedule_section,
    render_tariff_pricing_section,
    render_tariff_key_rules,
    render_next_zones,
)

_LOGGER = logging.getLogger(__name__)

# Typical household load profile (W) per hour — Polish average
_TYPICAL_LOAD_PROFILE = [
    300, 250, 200, 200, 200, 250,   # 00-05: night
    400, 600, 800, 700, 600, 500,   # 06-11: morning
    500, 450, 400, 500, 600, 800,   # 12-17: midday
    1000, 1200, 1000, 800, 600, 400, # 18-23: evening peak
]

# PV generation profile factors (fraction of peak capacity per hour)
# Spring/autumn solar curve for Poland ~50°N
_PV_PROFILE_FACTORS = [
    0, 0, 0, 0, 0, 0.02,            # 00-05
    0.08, 0.18, 0.35, 0.55, 0.72, 0.85,  # 06-11
    0.90, 0.88, 0.78, 0.62, 0.42, 0.22,  # 12-17
    0.08, 0.01, 0, 0, 0, 0,         # 18-23
]


def _get_g13_zone(hour: int, month: int, weekday: int) -> G13Zone:
    """Determine G13 tariff zone for given hour/month/weekday."""
    if weekday >= 5:  # weekend = off-peak
        return G13Zone.OFF_PEAK

    schedule = G13_WINTER_SCHEDULE if month in WINTER_MONTHS else G13_SUMMER_SCHEDULE
    for (start, end), zone in schedule.items():
        if start < end:
            if start <= hour < end:
                return zone
        else:  # wraps midnight
            if hour >= start or hour < end:
                return zone
    return G13Zone.OFF_PEAK


def _get_g13_price(zone: G13Zone) -> float:
    """Get G13 price for a zone."""
    return G13_PRICES.get(zone, 0.63)


class HourlyAction:
    """Represents a single hour's energy action plan."""

    __slots__ = (
        "hour", "action", "reason", "estimated_pv", "estimated_load",
        "battery_delta", "grid_delta", "soc_start", "soc_end",
        "cost", "revenue", "savings",
    )

    def __init__(self, hour: int):
        self.hour = hour
        self.action = "hold"  # charge|discharge|sell|hold|load_on|load_off
        self.reason = ""
        self.estimated_pv = 0.0
        self.estimated_load = 0.0
        self.battery_delta = 0.0  # positive = charge, negative = discharge
        self.grid_delta = 0.0     # positive = import, negative = export
        self.soc_start = 0.0
        self.soc_end = 0.0
        self.cost = 0.0
        self.revenue = 0.0
        self.savings = 0.0

    def to_dict(self) -> dict:
        return {
            "hour": self.hour,
            "action": self.action,
            "reason": self.reason,
            "pv": round(self.estimated_pv),
            "load": round(self.estimated_load),
            "battery": round(self.battery_delta),
            "grid": round(self.grid_delta),
            "soc_start": round(self.soc_start, 1),
            "soc_end": round(self.soc_end, 1),
            "cost": round(self.cost, 2),
            "revenue": round(self.revenue, 2),
            "savings": round(self.savings, 2),
        }


class AutopilotEngine:
    """AI-powered autopilot for energy management.

    Estimates hourly plans for each strategy and computes financial outcomes.
    """

    def __init__(
        self,
        battery_capacity_wh: float = DEFAULT_BATTERY_CAPACITY,
        pv_peak_w: float = 0.0,
    ) -> None:
        self._battery_cap = battery_capacity_wh
        self._pv_peak = pv_peak_w

    def estimate_strategy(
        self,
        strategy: AutopilotStrategy,
        current_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Estimate a 24h plan for a given strategy.

        Returns:
            {
                "strategy": str,
                "label": str,
                "description": str,
                "hourly_plan": [HourlyAction.to_dict(), ...],
                "total_savings": float,
                "total_cost": float,
                "total_revenue": float,
                "total_import_kwh": float,
                "total_export_kwh": float,
                "total_self_consumption_kwh": float,
                "vs_no_management": float,  # savings vs no strategy
            }
        """
        now = datetime.now()
        month = now.month
        current_hour = now.hour

        # Extract current data
        has_battery = current_data.get("has_battery", True)
        soc = float(current_data.get("battery_soc") or 50) if has_battery else 0.0
        pv_forecast = float(current_data.get("forecast_today") or 0)
        rce_price = float(current_data.get("rce_price") or 250)  # PLN/MWh
        load_now = float(current_data.get("load") or 500)
        pv_now = float(current_data.get("pv_power") or 0)

        # Estimate PV peak from forecast or current
        pv_peak = self._pv_peak or max(pv_now * 1.5, 3000)
        if pv_forecast > 0:
            # Scale PV profile to match forecast
            total_factor = sum(_PV_PROFILE_FACTORS)
            pv_peak = (pv_forecast * 1000) / total_factor if total_factor > 0 else 3000

        bat_cap_kwh = self._battery_cap / 1000
        max_charge_rate = bat_cap_kwh * 0.5  # 0.5C max charge (kW)
        max_discharge_rate = bat_cap_kwh * 0.5

        # Build hourly plan — start from current hour for remaining day
        plan: list[HourlyAction] = []
        running_soc = soc
        total_cost = 0.0
        total_revenue = 0.0
        total_savings = 0.0
        total_import = 0.0
        total_export = 0.0
        total_self_consumption = 0.0

        # Also compute "no management" baseline (simple: PV→load, rest→grid)
        baseline_cost = 0.0

        # Generate ordered hour list: current_hour → 23, then 0 → current_hour-1 (next day)
        hours = list(range(current_hour, 24)) + list(range(0, current_hour))

        for h in hours:
            ha = HourlyAction(h)
            ha.soc_start = running_soc

            # Current hour → use actual readings; future hours → profile estimates
            if h == current_hour:
                ha.estimated_pv = pv_now
                ha.estimated_load = load_now
            else:
                ha.estimated_pv = pv_peak * _PV_PROFILE_FACTORS[h]
                # Scale load profile by current load ratio
                load_scale = load_now / 500 if load_now > 0 else 1.0
                ha.estimated_load = _TYPICAL_LOAD_PROFILE[h] * load_scale

            pv_w = ha.estimated_pv
            load_w = ha.estimated_load
            surplus = pv_w - load_w  # positive = excess PV

            g13_zone = _get_g13_zone(h, month, tariff_weekday(now.date()))
            g13_price = _get_g13_price(g13_zone)
            rce_sell = (rce_price / 1000) * RCE_PROSUMER_COEFFICIENT

            # Baseline: no battery management, excess PV → grid
            if surplus > 0:
                baseline_cost -= (surplus / 1000) * rce_sell  # export revenue
            else:
                baseline_cost += (abs(surplus) / 1000) * g13_price  # import cost

            # Apply strategy logic
            if not has_battery:
                self._apply_no_battery(ha, surplus, g13_price, rce_sell)
            elif strategy == AutopilotStrategy.MAX_SELF_CONSUMPTION:
                ha = self._apply_max_self_consumption(
                    ha, surplus, running_soc, bat_cap_kwh,
                    max_charge_rate, max_discharge_rate, g13_price, rce_sell,
                )
            elif strategy == AutopilotStrategy.MAX_PROFIT:
                ha = self._apply_max_profit(
                    ha, surplus, running_soc, bat_cap_kwh,
                    max_charge_rate, max_discharge_rate, g13_zone, g13_price,
                    rce_price, rce_sell, h,
                )
            elif strategy == AutopilotStrategy.BATTERY_PROTECTION:
                ha = self._apply_battery_protection(
                    ha, surplus, running_soc, bat_cap_kwh,
                    max_charge_rate, max_discharge_rate, g13_price, rce_sell, h,
                )
            elif strategy == AutopilotStrategy.ZERO_EXPORT:
                ha = self._apply_zero_export(
                    ha, surplus, running_soc, bat_cap_kwh,
                    max_charge_rate, max_discharge_rate, g13_price,
                )
            elif strategy in (
                AutopilotStrategy.WEATHER_ADAPTIVE,
                AutopilotStrategy.AI_FULL_AUTONOMY,
            ):
                # These strategies defer to AI — use balanced fallback for estimation
                ha = self._apply_max_self_consumption(
                    ha, surplus, running_soc, bat_cap_kwh,
                    max_charge_rate, max_discharge_rate, g13_price, rce_sell,
                )
                ha.reason = "AI decyduje w czasie rzeczywistym"

            running_soc = max(5, min(100, ha.soc_end)) if has_battery else 0.0
            total_cost += ha.cost
            total_revenue += ha.revenue
            total_savings += ha.savings
            if ha.grid_delta > 0:
                total_import += ha.grid_delta / 1000
            else:
                total_export += abs(ha.grid_delta) / 1000
            # Self-consumption = min(PV, load) when PV > 0
            total_self_consumption += min(pv_w, load_w) / 1000

            plan.append(ha)

        net_savings = total_revenue + total_savings - total_cost
        vs_baseline = net_savings - (-baseline_cost)  # positive = autopilot is better

        return {
            "strategy": strategy.value,
            "label": AUTOPILOT_STRATEGY_LABELS.get(strategy, strategy.value),
            "description": AUTOPILOT_STRATEGY_DESCRIPTIONS.get(strategy, ""),
            "hourly_plan": [a.to_dict() for a in plan],
            "total_savings": round(total_savings, 2),
            "total_cost": round(total_cost, 2),
            "total_revenue": round(total_revenue, 2),
            "net_savings": round(net_savings, 2),
            "total_import_kwh": round(total_import, 1),
            "total_export_kwh": round(total_export, 1),
            "total_self_consumption_kwh": round(total_self_consumption, 1),
            "vs_no_management": round(vs_baseline, 2),
            "timestamp": datetime.now().strftime("%H:%M"),
        }

    def evaluate_all_strategies(
        self, current_data: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Run estimation for all 6 strategies."""
        results = []
        for strategy in AutopilotStrategy:
            try:
                result = self.estimate_strategy(strategy, current_data)
                results.append(result)
            except Exception as err:
                _LOGGER.error("Strategy estimation failed for %s: %s", strategy, err)
                results.append({
                    "strategy": strategy.value,
                    "label": AUTOPILOT_STRATEGY_LABELS.get(strategy, strategy.value),
                    "error": str(err),
                })
        # Sort by net_savings descending
        results.sort(key=lambda r: r.get("net_savings", -9999), reverse=True)
        return results

    # =========================================================================
    # Strategy implementations
    # =========================================================================

    @staticmethod
    def _apply_no_battery(
        ha: HourlyAction, surplus: float, g13_price: float, rce_sell: float,
    ) -> None:
        """PV only: the house takes what it needs, the rest goes to the grid."""
        ha.grid_delta = -surplus
        ha.savings = min(ha.estimated_pv, ha.estimated_load) / 1000 * g13_price
        if surplus > 0:
            ha.revenue = surplus / 1000 * rce_sell
            ha.reason = "Nadwyżka PV → sieć"
        else:
            ha.cost = -surplus / 1000 * g13_price
            ha.reason = "Niedobór → pobór z sieci"

    def _apply_max_self_consumption(
        self, ha: HourlyAction, surplus: float, soc: float,
        bat_cap: float, max_charge: float, max_discharge: float,
        g13_price: float, rce_sell: float,
    ) -> HourlyAction:
        """Max self-consumption: use PV for load, store excess, discharge at night."""
        if surplus > 0:
            # Excess PV → charge battery
            charge_kw = min(surplus / 1000, max_charge, (100 - soc) / 100 * bat_cap)
            ha.battery_delta = charge_kw * 1000
            remaining_surplus = surplus - ha.battery_delta
            if remaining_surplus > 0:
                ha.grid_delta = -remaining_surplus  # export
                ha.revenue = (remaining_surplus / 1000) * rce_sell
            ha.action = "charge" if charge_kw > 0.1 else "hold"
            ha.reason = "PV nadwyżka → ładuj baterię"
            ha.savings = (min(surplus, ha.estimated_load) / 1000) * g13_price
        else:
            # Deficit → discharge battery
            deficit = abs(surplus)
            discharge_kw = min(deficit / 1000, max_discharge, (soc - 5) / 100 * bat_cap)
            ha.battery_delta = -discharge_kw * 1000
            remaining_deficit = deficit - discharge_kw * 1000
            if remaining_deficit > 0:
                ha.grid_delta = remaining_deficit  # import
                ha.cost = (remaining_deficit / 1000) * g13_price
            ha.action = "discharge" if discharge_kw > 0.1 else "hold"
            ha.reason = "Deficyt → rozładuj baterię"
            if ha.estimated_pv > 0:
                ha.savings = (ha.estimated_pv / 1000) * g13_price

        ha.soc_end = soc + (ha.battery_delta / 1000) / bat_cap * 100
        return ha

    def _apply_max_profit(
        self, ha: HourlyAction, surplus: float, soc: float,
        bat_cap: float, max_charge: float, max_discharge: float,
        g13_zone: G13Zone, g13_price: float, rce_mwh: float, rce_sell: float,
        hour: int,
    ) -> HourlyAction:
        """Max profit: 3-fazowa — sell morning, charge midday PV, sell peak."""

        # FAZA 1: MORNING_PEAK (7-13) — SPRZEDAWAJ!
        if g13_zone == G13Zone.MORNING_PEAK:
            if soc > 15:
                # Sprzedawaj z baterii + PV nadwyżkę
                discharge_kw = min(max_discharge, (soc - 15) / 100 * bat_cap)
                ha.battery_delta = -discharge_kw * 1000
                available = ha.estimated_pv + discharge_kw * 1000
                self_use = min(available, ha.estimated_load)
                export = available - self_use
                ha.grid_delta = -export if export > 0 else (ha.estimated_load - available)
                ha.revenue = (export / 1000) * rce_sell if export > 0 else 0
                ha.savings = (self_use / 1000) * g13_price
                if ha.grid_delta > 0:
                    ha.cost = (ha.grid_delta / 1000) * g13_price
                ha.action = "sell"
                ha.reason = f"FAZA1: Poranna sprzedaż ({g13_price:.2f} zł) — NIE ładuj baterii!"
            else:
                # SOC too low — self-consumption
                return self._apply_max_self_consumption(
                    ha, surplus, soc, bat_cap, max_charge, max_discharge,
                    g13_price, rce_sell,
                )

        # FAZA 2: OFF_PEAK po 12 — ŁADUJ Z PV
        elif g13_zone == G13Zone.OFF_PEAK and hour >= 12:
            if surplus > 0 and soc < 95:
                # PV nadwyżka → ładuj baterię
                charge_kw = min(surplus / 1000, max_charge, (95 - soc) / 100 * bat_cap)
                ha.battery_delta = charge_kw * 1000
                remaining = surplus - ha.battery_delta
                if remaining > 0:
                    ha.grid_delta = -remaining  # eksport nadwyżki
                    ha.revenue = (remaining / 1000) * rce_sell
                ha.action = "charge"
                ha.reason = "FAZA2: PV ładuje baterię (po 12:00, czas na ładowanie!)"
                ha.savings = (min(surplus, ha.estimated_load) / 1000) * g13_price
            else:
                # Brak nadwyżki lub bateria pełna — self-consumption
                return self._apply_max_self_consumption(
                    ha, surplus, soc, bat_cap, max_charge, max_discharge,
                    g13_price, rce_sell,
                )

        # FAZA 3: AFTERNOON_PEAK — SELL PEAK + DOM
        elif g13_zone == G13Zone.AFTERNOON_PEAK and soc > 15:
            # Sprzedaj ~40% SOC w szczycie, reszta na dom
            sell_amount = min(40, soc - 15)  # max 40% SOC do sprzedaży
            discharge_kw = min(max_discharge, sell_amount / 100 * bat_cap)
            ha.battery_delta = -discharge_kw * 1000
            available = ha.estimated_pv + discharge_kw * 1000
            self_use = min(available, ha.estimated_load)
            export = available - self_use
            ha.grid_delta = -export if export > 0 else (ha.estimated_load - available)
            ha.revenue = (export / 1000) * rce_sell if export > 0 else 0
            ha.savings = (self_use / 1000) * g13_price
            if ha.grid_delta > 0:
                ha.cost = (ha.grid_delta / 1000) * g13_price
            ha.action = "sell"
            ha.reason = f"FAZA3: Peak sell ({g13_price:.2f} zł) + zasilanie domu z baterii"

        # OFF_PEAK nocny/przed 12 — self-consumption
        else:
            return self._apply_max_self_consumption(
                ha, surplus, soc, bat_cap, max_charge, max_discharge,
                g13_price, rce_sell,
            )

        ha.soc_end = soc + (ha.battery_delta / 1000) / bat_cap * 100
        return ha

    def _apply_battery_protection(
        self, ha: HourlyAction, surplus: float, soc: float,
        bat_cap: float, max_charge: float, max_discharge: float,
        g13_price: float, rce_sell: float, hour: int,
    ) -> HourlyAction:
        """Battery protection: SOC 30-80%, gentle cycling."""
        min_soc = 30
        max_soc = 80
        gentle_rate = max_charge * 0.5  # half rate for longevity

        if surplus > 0:
            if soc < max_soc:
                charge_kw = min(surplus / 1000, gentle_rate, (max_soc - soc) / 100 * bat_cap)
                ha.battery_delta = charge_kw * 1000
                remaining = surplus - ha.battery_delta
                if remaining > 0:
                    ha.grid_delta = -remaining
                    ha.revenue = (remaining / 1000) * rce_sell
                ha.action = "charge"
                ha.reason = "Łagodne ładowanie (ochrona baterii)"
            else:
                ha.grid_delta = -surplus
                ha.revenue = (surplus / 1000) * rce_sell
                ha.action = "hold"
                ha.reason = "SOC max (80%) — eksport nadwyżki"
            ha.savings = (min(surplus, ha.estimated_load) / 1000) * g13_price
        else:
            deficit = abs(surplus)
            if soc > min_soc:
                discharge_kw = min(deficit / 1000, gentle_rate, (soc - min_soc) / 100 * bat_cap)
                ha.battery_delta = -discharge_kw * 1000
                remaining = deficit - discharge_kw * 1000
                if remaining > 0:
                    ha.grid_delta = remaining
                    ha.cost = (remaining / 1000) * g13_price
                ha.action = "discharge"
                ha.reason = "Łagodne rozładowanie (ochrona baterii)"
            else:
                ha.grid_delta = deficit
                ha.cost = (deficit / 1000) * g13_price
                ha.action = "hold"
                ha.reason = "SOC min (30%) — import z sieci"
            if ha.estimated_pv > 0:
                ha.savings = (ha.estimated_pv / 1000) * g13_price

        ha.soc_end = soc + (ha.battery_delta / 1000) / bat_cap * 100
        return ha

    def _apply_zero_export(
        self, ha: HourlyAction, surplus: float, soc: float,
        bat_cap: float, max_charge: float, max_discharge: float,
        g13_price: float,
    ) -> HourlyAction:
        """Zero export: never export to grid, store everything."""
        if surplus > 0:
            # All PV → battery or curtail
            charge_kw = min(surplus / 1000, max_charge, (100 - soc) / 100 * bat_cap)
            ha.battery_delta = charge_kw * 1000
            # Zero export — curtail remainder
            ha.grid_delta = 0
            ha.action = "charge"
            ha.reason = "Zero eksport → ładuj baterię"
            ha.savings = (min(ha.estimated_pv, ha.estimated_load) / 1000) * g13_price
        else:
            deficit = abs(surplus)
            discharge_kw = min(deficit / 1000, max_discharge, (soc - 5) / 100 * bat_cap)
            ha.battery_delta = -discharge_kw * 1000
            remaining = deficit - discharge_kw * 1000
            if remaining > 0:
                ha.grid_delta = remaining
                ha.cost = (remaining / 1000) * g13_price
            ha.action = "discharge" if discharge_kw > 0.1 else "hold"
            ha.reason = "Zero eksport → rozładuj baterię"
            if ha.estimated_pv > 0:
                ha.savings = (ha.estimated_pv / 1000) * g13_price

        ha.soc_end = soc + (ha.battery_delta / 1000) / bat_cap * 100
        return ha


def _render_ecowitt(data: dict[str, Any]) -> str:
    """Render Ecowitt local station data for AI prompt (if available)."""
    ecowitt = data.get("ecowitt")
    if not ecowitt:
        return ""

    lines = ["\nLocal Weather Station (Ecowitt):"]
    field_labels = {
        "solar_radiation": ("Solar Radiation", "W/m²"),
        "solar_lux": ("Solar Lux", "lx"),
        "uv_index": ("UV Index", ""),
        "temperature": ("Temperature", "°C"),
        "humidity": ("Humidity", "%"),
        "wind_speed": ("Wind Speed", "km/h"),
        "wind_gust": ("Wind Gust", "km/h"),
        "wind_direction": ("Wind Direction", "°"),
        "rain_rate": ("Rain Rate", "mm/h"),
        "daily_rain": ("Daily Rain", "mm"),
        "pressure": ("Pressure", "hPa"),
        "feels_like": ("Feels Like", "°C"),
    }
    for key, (label, unit) in field_labels.items():
        val = ecowitt.get(key)
        if val is not None:
            lines.append(f"- {label}: {val} {unit}".rstrip())

    return chr(10).join(lines) + chr(10)


def _render_forecast(data: dict[str, Any]) -> str:
    """Render multi-day weather forecast for AI prompt (if available)."""
    forecast = data.get("weather_forecast")
    if not forecast:
        return ""

    lines = ["Multi-day forecast:"]
    for day in forecast:
        date = day.get("date", "?")[:10]
        cond = day.get("condition", "?")
        hi = day.get("temp_high", "?")
        lo = day.get("temp_low", "?")
        precip = day.get("precipitation", 0)
        prob = day.get("precipitation_probability", "?")
        clouds = day.get("cloud_coverage", "?")
        lines.append(
            f"  {date}: {cond}, {lo}–{hi}°C, "
            f"clouds {clouds}%, precip {precip}mm ({prob}%)"
        )

    return chr(10).join(lines) + chr(10)


FULL_DAY_H = 20.0  # hours with data from which a day counts in the averages
ASSUMED_LOAD_KWH = 15.0  # a day, before the ledger has a full one
_HISTORY_COLUMNS = ("load_kwh", "pv_kwh", "import_kwh", "export_kwh")


def _partial_day(day: dict[str, Any]) -> bool:
    """Hours of the house are missing. Without a grid meter only the PV counter is read — it misses nothing."""
    return day.get("load_kwh") is not None and day.get("coverage_h", 24.0) < FULL_DAY_H


def _history_average(history: list[dict[str, Any]], key: str) -> float | None:
    """kWh a day over the days with (nearly) all hours; None — not measured or no such day."""
    values = [d[key] for d in history if d.get(key) is not None and not _partial_day(d)]
    return sum(values) / len(values) if values else None


def _render_energy_history(data: dict[str, Any]) -> str:
    """Render 3-day energy consumption history table for AI prompt."""
    history = data.get("energy_history_3d")
    if not history:
        return "  Brak danych historycznych (nie ma jeszcze zakończonej doby)"

    def row(label: str, values: list[float | None], note: str = "") -> str:
        cells = ("nie mierzone" if v is None else f"{v:6.1f} kWh" for v in values)
        return f"  {label} | " + " | ".join(cells) + note

    lines = ["  Data       | Zużycie dom | Produkcja PV | Import sieć  | Eksport"]
    for day in history:
        note = f"  (niepełna doba: dane z {day['coverage_h']:.0f} h)" if _partial_day(day) else ""
        lines.append(row(day.get("date", "?"), [day.get(k) for k in _HISTORY_COLUMNS], note))
    averages = [_history_average(history, k) for k in _HISTORY_COLUMNS]
    if any(v is not None for v in averages):
        lines.append(row("Średnia:   ", averages))
    return chr(10).join(lines)


def _grid_state(watts: Any) -> str:
    """Grid power in words; + import / − export, None — no grid meter."""
    if watts is None:
        return f"NIE MIERZONE — {NO_METER_PROMPT}"
    watts = float(watts)
    if watts > 50:
        return f"IMPORT {watts:.0f}W (pobór z sieci)"
    if watts < -50:
        return f"EKSPORT {-watts:.0f}W (sprzedaż do sieci)"
    return "ZERO (brak przepływu)"


def _house_readings(data: dict[str, Any]) -> dict[str, str]:
    """Load / grid / surplus for a prompt: "1200 W", or that nobody measures it."""
    return {
        key: "not measured" if data.get(key, 0) is None else f"{data.get(key, 0)} W"
        for key in ("load", "grid_power", "pv_surplus")
    }


def _heat_pump_section(data: dict[str, Any]) -> str:
    """The heat pump in a prompt; nothing in a house without one."""
    lines = heat_pump_lines(data.get("heat_pump"))
    return "\n".join(lines) + "\n\n" if lines else ""


def _render_weather_detailed(data: dict[str, Any]) -> str:
    """Render detailed weather section for AI prompt (local station + forecast)."""
    lines = []

    # Local station data (Ecowitt)
    local_temp = outdoor_temp(data)
    if local_temp is None:
        local_temp = data.get("weather_temp")
    local_humidity = data.get("local_humidity") or data.get("weather_humidity")
    local_wind = data.get("local_wind_speed") or data.get("weather_wind_speed")
    local_rain = data.get("local_rain_rate")
    local_radiation = data.get("local_solar_radiation")
    local_uv = data.get("local_uv_index") or data.get("weather_uv_index")
    local_pressure = data.get("local_pressure") or data.get("weather_pressure")
    local_clouds = data.get("weather_clouds") or data.get("local_cloud_cover")
    condition = data.get("weather_condition", "N/A")

    lines.append(f"  TERAZ: {condition}, {'N/A' if local_temp is None else local_temp}°C, wilgotność {local_humidity or 'N/A'}%")
    lines.append(f"  Wiatr: {local_wind or 'N/A'} km/h | Ciśnienie: {local_pressure or 'N/A'} hPa")
    lines.append(f"  Chmury: {local_clouds or 'N/A'}% | UV: {local_uv or 'N/A'} | Promieniowanie: {local_radiation or 'N/A'} W/m²")
    if local_rain and float(local_rain or 0) > 0:
        lines.append(f"  Deszcz: {local_rain} mm/h")

    # Multi-day forecast (if available)
    forecast = data.get("weather_forecast")
    if forecast:
        lines.append("")
        lines.append("  PROGNOZA:")
        for day in forecast[:2]:  # today + tomorrow
            date = day.get("date", "?")[:10]
            cond = day.get("condition", "?")
            hi = day.get("temp_high", "?")
            lo = day.get("temp_low", "?")
            clouds_f = day.get("cloud_coverage", "?")
            prob = day.get("precipitation_probability", "?")
            precip = day.get("precipitation", 0)
            lines.append(
                f"  {date}: {cond}, {lo}–{hi}°C, chmury {clouds_f}%, opad {precip}mm ({prob}%)"
            )

    return chr(10).join(lines)


def _render_night_charging_logic(data: dict[str, Any], bat_cap_kwh: float) -> str:
    """Calculate and render night charging optimization (PV space vs battery).

    Key insight: if tomorrow is sunny and PV will exceed battery capacity,
    DON'T charge to 100% — leave room for free PV energy.
    """
    forecast_tomorrow = float(data.get("forecast_tomorrow", 0))
    soc = float(data.get("battery_soc", 0))
    usable_kwh = bat_cap_kwh * 0.9  # 90% usable (DOD 95% - min 5%)

    # Average daily consumption from history
    history = data.get("energy_history_3d") or []
    avg_load = _history_average(history, "load_kwh")
    if avg_load is None and history and all(d.get("load_kwh") is None for d in history):
        # No grid meter: what the house leaves of the sun is unknown — no place is reserved for it
        pv_surplus_tomorrow = 0.0
        load_lines = ["  Średnie zużycie dzienne: nie mierzone — nadwyżki PV jutro nie da się policzyć"]
    else:
        assumed = " (założenie — brak pełnej doby w historii)" if avg_load is None else ""
        avg_load = ASSUMED_LOAD_KWH if avg_load is None else avg_load
        # Solar hours: assume ~10h of production (07:00-17:00)
        # Load during solar hours is roughly 60% of daily
        load_during_solar = avg_load * 0.6
        pv_surplus_tomorrow = max(0.0, forecast_tomorrow - load_during_solar)
        load_lines = [
            f"  Średnie zużycie dzienne: {avg_load:.1f} kWh{assumed}",
            f"  Zużycie w godzinach słonecznych: ~{load_during_solar:.1f} kWh",
            f"  Szacowana nadwyżka PV jutro: ~{pv_surplus_tomorrow:.1f} kWh",
        ]

    # How much battery space to leave for PV surplus
    if forecast_tomorrow >= 8.0 and pv_surplus_tomorrow > 2.0:
        # Good sun — leave space for PV
        space_pct = min(50.0, (pv_surplus_tomorrow / usable_kwh) * 100)
        optimal_soc = max(50, int(100 - space_pct))
        recommendation = f"DOBRA POGODA → ładuj do {optimal_soc}% (zostaw ~{space_pct:.0f}% na darmowe PV)"
    elif forecast_tomorrow >= 5.0:
        optimal_soc = 80
        recommendation = f"UMIARKOWANA POGODA → ładuj do {optimal_soc}% (kompromis: bezpieczeństwo + miejsce na PV)"
    else:
        optimal_soc = 100
        recommendation = "ZŁA POGODA → ładuj do 100% (brak PV do ładowania)"

    lines = [
        f"  Pojemność baterii: {bat_cap_kwh:.1f} kWh (usable: {usable_kwh:.1f} kWh)",
        f"  Aktualny SOC: {soc:.0f}%",
        f"  Prognoza PV jutro: {forecast_tomorrow:.1f} kWh",
        *load_lines,
        "",
        "  ⚠️ UWAGA: Nadwyżka PV powyżej pojemności baterii = DARMOWY eksport do sieci!",
        "  Darmowe PV > nocny prąd za 0.63 PLN/kWh — zostaw miejsce w baterii!",
        "",
        f"  🎯 REKOMENDACJA: {recommendation}",
        f"  Optymalny SOC na rano: {optimal_soc}%",
    ]
    return chr(10).join(lines)


# Goes into AI prompts of installations without a battery
NO_METER_PROMPT = (
    "NO GRID METER: house load, PV surplus and grid power are NOT measured here — "
    "never state, assume or estimate them"
)
NO_BATTERY_PROMPT = (
    "- NO BATTERY: PV only. Ignore every rule about a battery, SOC or arbitrage, and never "
    "recommend charging or discharging. What helps here: running loads on the PV surplus."
)


def build_autopilot_ai_prompt(
    strategy: AutopilotStrategy,
    current_data: dict[str, Any],
    estimation: dict[str, Any],
) -> str:
    """Build a specialized prompt for AI autopilot analysis."""
    now = datetime.now()
    day_names = ['Poniedziałek', 'Wtorek', 'Środa', 'Czwartek', 'Piątek', 'Sobota', 'Niedziela']
    month = now.month
    weekday = now.weekday()

    # Dynamic tariff context from user's config
    tariff_type = current_data.get('tariff_type', TariffType.G13)
    provider = current_data.get('energy_provider', DEFAULT_ENERGY_PROVIDER)
    tariff_ctx = build_tariff_prompt_context(
        tariff_type, provider, now, hourly_prices=current_data.get('pstryk_buy_hourly'))

    # Build hourly plan summary
    battery = current_data.get("has_battery", True)
    plan_lines = []
    for h in estimation.get("hourly_plan", []):
        zone = _get_g13_zone(h['hour'], month, tariff_weekday(now.date()))
        plan_lines.append(
            f"  {h['hour']:02d}:00 — {h['action'].upper():10s} | "
            f"PV:{h['pv']:5.0f}W | Load:{h['load']:5.0f}W | "
            + (f"Bat:{h['battery']:+6.0f}W | " if battery else "")
            + f"Grid:{h['grid']:+6.0f}W | "
            + (f"SOC:{h['soc_start']:.0f}→{h['soc_end']:.0f}% | " if battery else "")
            + f"zone:{zone.value}"
        )

    # RCE sell price calculation
    rce_mwh = float(current_data.get('rce_price') or 250)
    rce_sell = float(current_data.get('rce_sell') or (rce_mwh / 1000) * RCE_PROSUMER_COEFFICIENT)

    # Battery capacity
    bat_cap = current_data.get('battery_capacity') or DEFAULT_BATTERY_CAPACITY
    bat_cap_kwh = float(bat_cap or DEFAULT_BATTERY_CAPACITY) / 1000 if battery else 0.0

    # Render dynamic tariff sections
    tariff_schedule = render_tariff_schedule_section(tariff_ctx)
    tariff_pricing = render_tariff_pricing_section(tariff_ctx, rce_mwh, rce_sell, bat_cap_kwh)
    tariff_rules = render_tariff_key_rules(tariff_ctx, rce_sell, bat_cap_kwh)

    system_lines = [
        f"- Battery Capacity: {bat_cap_kwh:.1f} kWh",
        f"- Max Charge Rate: {bat_cap_kwh * 0.5:.1f} kW (0.5C)",
        f"- Max Discharge Rate: {bat_cap_kwh * 0.5:.1f} kW (0.5C)",
        "- Inverter: GoodWe (hybrid, 3-phase)",
    ] if battery else [NO_BATTERY_PROMPT]
    house = _house_readings(current_data)
    if current_data.get("grid_power", 0) is None:
        system_lines.append(NO_METER_PROMPT)
    soc_line = f"- Battery SOC: {current_data.get('battery_soc', 0)}%\n" if battery else ""
    health_line = (
        f"- Battery SOH: {current_data.get('battery_soh', 'N/A')}% "
        f"(stan: {current_data.get('battery_health', 'N/A')})\n"
    ) if battery else ""
    battery_heading = "## 🔋 Bateria\n" if battery else ""

    prompt = f"""You are an expert energy management AI for a home {"solar+battery" if battery else "solar"} system in Poland.
User's tariff: {tariff_type.upper()} ({provider.upper()}) — season: {tariff_ctx.season}

🚨 CRITICAL FACT — DO NOT CONTRADICT THIS:
{tariff_ctx.next_expensive_zone_text}
The tariff schedule below is the ONLY source of truth. Your training data about G13 tariff hours is WRONG for this season.

TASK: Analyze the 24-hour energy plan for strategy "{AUTOPILOT_STRATEGY_LABELS.get(strategy, strategy.value)}" and provide a CONCISE analysis.

CRITICAL: Keep your response under 3000 words. Be direct and actionable, avoid lengthy explanations.

Provide EXACTLY 3 sections:
1. ## 📊 Analiza strategii — what's wrong with the current plan (max 5 bullet points)
2. ## 🎯 Zoptymalizowany plan — key corrections per time block (morning/afternoon/evening/night), NOT hourly JSON
3. ## 💰 Oszczędności — estimated savings table (current vs optimized) and top 3 HEMS automation recommendations

═══ SYSTEM CONFIGURATION ═══
{chr(10).join(system_lines)}
- Managed Loads: {_loads_summary(current_data)}

{_heat_pump_section(current_data)}═══ CURRENT STATE ({now.strftime('%Y-%m-%d')} {day_names[weekday]} {now.strftime('%H:%M')}) ═══
- PV Power: {current_data.get('pv_power', 0)} W
- Load: {house['load']}
{soc_line}- Grid Power: {house['grid_power']} (positive=import, negative=export)
- PV Surplus: {house['pv_surplus']}
- Grid Voltage: L1={current_data.get('voltage_l1', 'N/A')}V

{tariff_schedule}

{tariff_pricing}

═══ RCE PRICE FORECAST (next hours) ═══
- Next period (+1h): {current_data.get('rce_next_period', 'N/A')} PLN/kWh (sell price)
- +2 hours: {current_data.get('rce_2h', 'N/A')} PLN/kWh (sell price)
- +3 hours: {current_data.get('rce_3h', 'N/A')} PLN/kWh (sell price)
- Today's RCE avg: {current_data.get('rce_avg_today', 'N/A')} PLN/kWh
- Today's RCE min: {current_data.get('rce_min_today', 'N/A')} PLN/kWh
- Today's RCE max: {current_data.get('rce_max_today', 'N/A')} PLN/kWh
- Today's RCE median: {current_data.get('rce_median_today', 'N/A')} PLN/kWh
- RCE Trend: {current_data.get('rce_trend', 'N/A')}
- Energy Compass (PDGSZ): {current_data.get('rce_compass', 'N/A')}

═══ RCE TOMORROW & ARBITRAGE ═══
- Tomorrow RCE price: {current_data.get('rce_tomorrow_price', 'N/A')} PLN/MWh
- Tomorrow RCE avg: {current_data.get('rce_avg_tomorrow', 'N/A')} PLN/kWh
- Tomorrow vs Today: {current_data.get('rce_tomorrow_vs_today_pct', 'N/A')}%
- Cheap window avg: {current_data.get('rce_cheap_window_avg', 'N/A')} PLN/kWh
- Expensive window avg: {current_data.get('rce_expensive_window_avg', 'N/A')} PLN/kWh
- Window arbitrage margin: {current_data.get('rce_window_arbitrage_margin', 'N/A')} PLN/kWh

═══ WEATHER & FORECAST ═══
Current conditions:
- Weather: {current_data.get('weather_condition', 'N/A')}, {current_data.get('weather_temp', 'N/A')}°C
- Clouds: {current_data.get('weather_clouds', 'N/A')}%, Humidity: {current_data.get('weather_humidity', 'N/A')}%
- Wind: {current_data.get('weather_wind_speed', 'N/A')} km/h, Pressure: {current_data.get('weather_pressure', 'N/A')} hPa
PV Forecast:
- Today total: {current_data.get('forecast_today', 0)} kWh
- Remaining today: {current_data.get('forecast_remaining', 0)} kWh
- Tomorrow: {current_data.get('forecast_tomorrow', 0)} kWh
{_render_ecowitt(current_data)}{_render_forecast(current_data)}

═══ SYSTEM HEALTH ═══
{health_line}- Inverter thermal: {current_data.get('inverter_thermal', 'N/A')} (radiator: {current_data.get('inverter_temp_radiator', 'N/A')}°C)
- Grid power factor: {current_data.get('grid_power_factor', 'N/A')} (jakość: {current_data.get('grid_quality', 'N/A')})
- EMS mode: {current_data.get('ems_mode', 'N/A')}
- Diagnostic errors: {'⚠️ TAK (kod ' + str(current_data.get('diag_status_code', 0)) + ')' if current_data.get('has_errors') else '✅ Brak błędów'}

═══ CURRENT ESTIMATION (MATHEMATICAL MODEL) ═══
{chr(10).join(plan_lines)}

TOTALS:
- Import: {estimation.get('total_import_kwh', 0)} kWh (cost: {estimation.get('total_cost', 0):.2f} PLN)
- Export: {estimation.get('total_export_kwh', 0)} kWh (revenue: {estimation.get('total_revenue', 0):.2f} PLN)
- Self-consumption: {estimation.get('total_self_consumption_kwh', 0)} kWh
- Net savings: {estimation.get('net_savings', 0):.2f} PLN
- vs No Management: {estimation.get('vs_no_management', 0):.2f} PLN

═══ ACTIVE HEMS AUTOMATION LAYERS ═══
- W0: Grid Import Guard — STOP battery grid-charging in expensive tariff zones.
  Exception: RCE < 100 PLN/MWh (arbitrage). PV charging always allowed.
- W1: Tariff Schedule — automatic mode switching based on zone transitions.
- W2: RCE Dynamic — cheapest/most expensive windows, thresholds 150/300/500 PLN/MWh.
- W3: SOC Safety — tariff-aware: expensive hours PV-only, cheap hours normal. Emergency SOC <5%.
- W4: Voltage Cascade (252/253/254V) + PV Surplus Cascade (2/3/4kW → managed loads).
- W5: Smart Pre-Peak — weather forecast-driven pre-charging before peaks.

{tariff_rules}

═══ GOTOWE FAKTY TARYFOWE (UŻYJ DOSŁOWNIE W TEKŚCIE) ═══
{tariff_ctx.precomputed_advisory_facts}

KEY CONSTRAINTS:
1. When RCE sell price is very low ({rce_sell:.4f} PLN/kWh), exporting is worthless. Focus on self-consumption.
2. MANDATORY: When mentioning tariff zone times, you MUST copy-paste from the GOTOWE FAKTY section above.
   DO NOT write your own zone times. DO NOT use your training data for G13 zone hours.
   If the GOTOWE FAKTY say afternoon peak starts at 19:00, you MUST write 19:00, not 15:00 or 16:00.

RESPOND IN POLISH. Format as structured markdown with:
## 📊 Analiza bieżącej sytuacji
{battery_heading}## ⚡ Sieć i zużycie
## 🩺 Zdrowie systemu
## 🎯 Rekomendacje na najbliższe 4 godziny

Use tables for comparisons. Be concise but comprehensive. Focus on actionable insights."""

    return prompt


# ═══════════════════════════════════════════════════════════════
# AI CONTROLLER PROMPT — structured JSON toolcalling
# ═══════════════════════════════════════════════════════════════

# Available tools the AI can call — these map to EnergyManager methods
AI_CONTROLLER_TOOLS = {
    "charge_pv_only": "🌞 Ładuj baterię TYLKO z PV (tryb General). PV → dom → nadwyżka → bateria. "
                      "NIE pobiera z sieci! Użyj W DZIEŃ gdy PV > 0. Bezpieczne zawsze.",
    "charge_from_grid": "⚡ Ładuj baterię z sieci + PV (eco_charge). ⚠️ UWAGA: CIĄGNIE z sieci! "
                        "Użyj TYLKO: nocą (PV=0), ujemna cena RCE, lub SOC krytycznie niski + brak PV.",
    "force_charge": "[DEPRECATED → użyj charge_pv_only (dzień) lub charge_from_grid (noc)]",
    "force_discharge": "⚠️ Force battery discharge TO GRID (SPRZEDAŻ!) via eco_discharge. Użyj TYLKO gdy chcesz SPRZEDAWAĆ energię do sieci!",
    "set_general": "Przełącz na tryb General — bateria zasila dom (AUTOKONSUMPCJA). Użyj gdy chcesz rozładować baterię przez zasilanie domu, BEZ sprzedaży do sieci.",
    "stop_force_charge": "STOP forced charging — restore general mode",
    "stop_force_discharge": "STOP forced discharge — restore general mode",
    "emergency_stop": "EMERGENCY STOP all force operations — reset everything to general mode immediately",
    "set_dod": "Set depth of discharge = % of battery capacity AVAILABLE for use (params: dod: int 0-95). DOD=95 → battery discharges to ~5% SOC (MAXIMUM discharge). DOD=5 → battery BLOCKED (only 5% usable!). For discharge/sell: ALWAYS set dod=95. For protection: dod=70.",
    "set_export_limit": "Set grid export limit in watts (params: limit: int). 0 = no export",
    # {loads}: filled in by _tools_text(); left out when the user has chosen no loads
    "switch_on": "Turn on managed load (params: entity: {loads})",
    "switch_off": "Turn off managed load (params: entity: {loads})",
    "no_action": "Do nothing this tick (params: reason: string). Use when current state is optimal",
}

# Per-strategy behavioral instructions for AI prompt injection
STRATEGY_AI_INSTRUCTIONS: dict[str, str] = {
    "max_self_consumption": (
        "STRATEGIA: 🟢 Max Autokonsumpcja\n"
        "  Priorytet: zużyj CAŁE PV w domu + baterii. MIN import z sieci, MIN eksport.\n"
        "  NIE sprzedawaj do sieci (chyba że SOC=100% i nadwyżka PV).\n"
        "  NIE ładuj z sieci (chyba że emergency SOC < 5%).\n"
        "  SOC limits: min=10%, max=100%."
    ),
    "max_profit": (
        "STRATEGIA: 💰 Max Zysk (Sell Morning → Charge Midday → Sell Peak)\n"
        "  FILOZOFIA: Rano sprzedawaj, po południu ładuj, wieczorem sprzedaj peak.\n"
        "  \n"
        "  FAZA 1: MORNING_PEAK (7:00-13:00) — SPRZEDAWAJ!\n"
        "    PV + bateria → eksport do sieci. NIE ładuj baterii!\n"
        "    Bateria służy TYLKO jako backup gdy PV < load (dosiła dom, NIE sieć).\n"
        "    Sprzedawaj WSZYSTKO co się da — rano energia ma wartość 0.91 PLN/kWh.\n"
        "    Jeśli ładujesz baterię rano, MARNUJESZ potencjał sprzedażowy!\n"
        "  \n"
        "  FAZA 2: OFF_PEAK po 12:00 (13:00-16/19:00) — ŁADUJ Z PV!\n"
        "    Dopiero TERAZ ładuj baterię z PV (NIGDY z sieci!).\n"
        "    PV jest najsilniejsze (12-16h), bateria naładuje się do 100%.\n"
        "    NIE ładuj baterii PRZED 12:00 — to marnowanie potencjału sprzedażowego!\n"
        "  \n"
        "  FAZA 3: AFTERNOON_PEAK (16/19-21/22:00) — PEAK SELL!\n"
        "    Znajdź godzinę z NAJWYŻSZYM RCE w szczycie.\n"
        "    W tej godzinie: force_discharge → sprzedaj ~40% SOC do sieci.\n"
        "    Reszta szczytu: set_general → bateria zasiła dom (zero grid import).\n"
        "    Ostatnie 30 min → ZAWSZE set_general (rezerwa bezpieczeństwa).\n"
        "  \n"
        "  ZASADY:\n"
        "  - NIGDY nie ładuj z sieci gdy SOC > 5% (zasada zero-grid)\n"
        "  - Rano: każdy wat sprzedany = zysk. Nie marnuj na ładowanie baterii.\n"
        "  - Po 12: PV za darmo ładuje baterię. To najlepszy moment.\n"
        "  - Peak: net-billing → odkładaj na zimę!\n"
        "  SOC limits: min=5% (peak) / 15% (off-peak), max=100%."
    ),
    "battery_protection": (
        "STRATEGIA: 🔋 Ochrona Baterii\n"
        "  Priorytet: minimalne obciążenie baterii, łagodne cykle.\n"
        "  SOC ZAWSZE w zakresie 30-80%. NIGDY poniżej 30%, NIGDY powyżej 80%.\n"
        "  set_dod(70). Unikaj force_charge/force_discharge.\n"
        "  Preferuj PV → dom. Bateria tylko jako bufor.\n"
        "  ⚠️ W6/W7 active: thermal throttling + SOH protection enforced automatically.\n"
        "  If battery_health=critical → DOD auto-limited to 70%.\n"
        "  SOC limits: min=30%, max=80%."
    ),
    "zero_export": (
        "STRATEGIA: ⚡ Zero Export\n"
        "  Priorytet: ZERO eksportu do sieci. Cała energia w domu + bateria.\n"
        "  set_export_limit(0) — nie pozwól na żaden eksport.\n"
        "  PV → dom → bateria → obciążenia zarządzane.\n"
        "  NIE używaj force_discharge. NIE sprzedawaj.\n"
        "  SOC limits: min=10%, max=100%."
    ),
    "weather_adaptive": (
        "STRATEGIA: 🌧️ Pogodowy Adaptacyjny\n"
        "  Priorytet: dynamiczna adaptacja do pogody godzina po godzinie.\n"
        "  Zła pogoda (PV forecast < 5kWh) + tania strefa → force_charge z sieci.\n"
        "  Dobra pogoda + dużo PV → PV pokryje zapotrzebowanie, NIE ładuj z sieci w dzień!\n"
        "  Przed szczytem: grid charge TYLKO max 2h przed drogą strefą,\n"
        "  i TYLKO jeśli prognoza PV nie pokrywa potrzeb baterii.\n"
        "  Po szczycie: stop_force, wróć do general.\n"
        "  SOC limits: min=15%, max=95%."
    ),
    "ai_full_autonomy": (
        "STRATEGIA: 🧠 AI Pełna Autonomia\n"
        "  Masz pełną swobodę decyzji. Mieszaj techniki per godzina.\n"
        "  \n"
        "  💰 ZALECANA FILOZOFIA 3-FAZOWA (Sell Morning → Charge Midday → Sell Peak):\n"
        "  FAZA 1 MORNING_PEAK (7-13): SPRZEDAWAJ z baterii + PV do sieci!\n"
        "    NIE ładuj baterii rano — każdy wat sprzedany = zysk po 0.91 PLN/kWh.\n"
        "    Bateria TYLKO jako backup gdy PV < load (dosiła dom, nie sieć).\n"
        "  FAZA 2 OFF_PEAK po 12 (13-16/19): ŁADUJ z PV!\n"
        "    PV najsilniejsze o południu → darmowe ładowanie baterii do 100%.\n"
        "    NIGDY nie ładuj z sieci! NIE ładuj baterii PRZED 12:00!\n"
        "  FAZA 3 AFTERNOON_PEAK (16/19-21/22): PEAK SELL + DOM!\n"
        "    Znajdź godzinę z najwyższym RCE → force_discharge ~40% SOC.\n"
        "    Reszta: set_general → bateria zasiła dom. Ostatnie 30 min → set_general.\n"
        "  \n"
        "  🚫 ZASADA ZERO-GRID: NIGDY nie pobieraj z sieci gdy SOC > 5%!\n"
        "  Możesz: arbitraż cenowy, sprzedaż, autokonsumpcja.\n"
        "  PAMIĘTAJ o stop_force po zakończeniu wymuszania!\n"
        "  NIGDY nie zostawiaj falownika w trybie wymuszonym na dłużej niż 6h.\n"
        "  SOC limits: min=5% (peak) / 15% (off-peak), max=100%."
    ),
}


# What the AI is told about a load the user has chosen (role → description)
_LOAD_DESCRIPTIONS = {"boiler": "Water heater", "ac": "Air conditioning", "socket2": "Smart socket"}


def _loads(current_data: dict[str, Any]) -> dict[str, str]:
    """The user's loads (managed_loads.py), role → entity; empty when none were chosen."""
    return current_data.get("managed_loads") or {}


def _loads_summary(current_data: dict[str, Any]) -> str:
    return ", ".join(_loads(current_data)) or "none — do not suggest switching any"


def _tools_text(current_data: dict[str, Any]) -> str:
    """The tools the AI may call; switch_on / switch_off only with the loads that exist."""
    names = "|".join(f"'{role}'" for role in _loads(current_data))
    return "\n".join(
        f'  - "{name}": {desc.replace("{loads}", names)}' for name, desc in AI_CONTROLLER_TOOLS.items()
        if names or "{loads}" not in desc
    )


def build_action_catalog_text(
    action_states: dict[str, Any] | None = None,
    loads: dict[str, str] | None = None,
) -> str:
    """Build a concise action catalog for AI prompts.

    One-liner per action: status + id + description.
    Keeps total size small to avoid prompt truncation.
    Actions of loads the user has not chosen are left out.
    """
    from .autopilot_actions import (
        build_all_actions,
        CATEGORY_LABELS,
        CATEGORY_ORDER,
    )

    from .managed_loads import action_available

    actions = [a for a in build_all_actions() if action_available(a.id, loads or {})]
    states = action_states or {}

    lines: list[str] = []
    lines.append("═ ACTIONS (use {\"action\":\"id\"} to trigger) ═")

    for cat in CATEGORY_ORDER:
        cat_actions = [a for a in actions if a.category == cat]
        if not cat_actions:
            continue

        label = CATEGORY_LABELS.get(cat, str(cat))
        lines.append(f"[{label}]")

        for a in cat_actions:
            st = states.get(a.id, "idle")
            icon = {"active": "●", "waiting": "◐", "idle": "○", "disabled": "✗"}.get(st, "○")
            alw = "!" if a.always_active else ""
            lines.append(f" {icon}{alw} {a.id}")

    # Active summary
    if states:
        active = [aid for aid, s in states.items() if s in ("active", "waiting")]
        if active:
            lines.append(f"ACTIVE: {','.join(active)}")

    return "\n".join(lines)


def _format_decision_history(
    decision_history: list[dict[str, Any]] | None = None,
) -> str:
    """Format recent decision log entries for AI prompt context.

    Returns a compact section showing the last actions taken so the AI
    can avoid duplicate commands and learn from its own decisions.
    """
    if not decision_history:
        return ""

    # Take last 10 entries
    recent = decision_history[-10:]
    lines = ["═══ RECENT ACTIONS (your past decisions) ═══"]
    for entry in recent:
        t = entry.get("time", "??:??")
        action = entry.get("action", "?")
        msg = entry.get("message", "")
        # Truncate long messages
        if len(msg) > 80:
            msg = msg[:77] + "..."
        lines.append(f"  {t} [{action}] {msg}")

    lines.append("DO NOT repeat actions that are already in progress. Check before acting.")
    return "\n".join(lines)


def _format_financial_context(current_data: dict[str, Any]) -> str:
    """Format daily financial balance and RCE yesterday range for AI prompt.

    Shows the AI its realized P&L: how much energy was imported/exported,
    what it cost, and yesterday's RCE range for forward planning.
    """
    balance = current_data.get("daily_balance")
    rce_yday = current_data.get("rce_yesterday")

    parts: list[str] = []

    if balance and any(v > 0 for v in balance.values()):
        imp_kwh = balance.get("import_kwh", 0)
        imp_cost = balance.get("import_cost", 0)
        exp_kwh = balance.get("export_kwh", 0)
        exp_rev = balance.get("export_revenue", 0)
        net = exp_rev - imp_cost
        parts.append("═══ TODAY'S FINANCIAL BALANCE ═══")
        parts.append(f"  Import: {imp_kwh:.1f} kWh = -{imp_cost:.2f} PLN")
        parts.append(f"  Export: {exp_kwh:.1f} kWh = +{exp_rev:.2f} PLN")
        parts.append(f"  NET P&L: {'+' if net >= 0 else ''}{net:.2f} PLN")
        parts.append(f"  Daily energy: PV={current_data.get('pv_today_kwh', 0):.1f}kWh, "
                     f"Import={current_data.get('grid_import_today_kwh', 0):.1f}kWh, "
                     f"Export={current_data.get('grid_export_today_kwh', 0):.1f}kWh")
        parts.append("Minimize import cost, maximize export revenue. Negative NET = losing money.")

    if rce_yday and rce_yday.get("avg", 0) > 0:
        parts.append("═══ RCE YESTERDAY (reference for today's planning) ═══")
        parts.append(f"  Min: {rce_yday['min']:.2f} PLN/MWh → {rce_yday['min']/1000:.4f} PLN/kWh")
        parts.append(f"  Avg: {rce_yday['avg']:.2f} PLN/MWh → {rce_yday['avg']/1000:.4f} PLN/kWh")
        parts.append(f"  Max: {rce_yday['max']:.2f} PLN/MWh → {rce_yday['max']/1000:.4f} PLN/kWh")
        parts.append("Use yesterday's range as reference: buy when RCE < yesterday avg, sell when RCE > yesterday avg.")

    return "\n".join(parts)

def build_ai_controller_prompt(
    current_data: dict[str, Any],
    device_status_text: str = "",
    action_states: dict[str, Any] | None = None,
    active_strategy: str = "ai_full_autonomy",
    decision_history: list[dict[str, Any]] | None = None,
) -> str:
    """Build a concise prompt for AI to return structured JSON commands.

    Unlike the advisory prompt (build_autopilot_ai_prompt), this one:
    - Does NOT request analysis text or markdown
    - Requires ONLY valid JSON response
    - Lists available tools the AI can call
    - Includes ACTION CATALOG with all 35 autopilot actions
    - Focuses on immediate action (this tick), not 24h plans
    - Includes DEVICE STATUS from InverterAgent (state awareness)
    """
    now = datetime.now()
    day_names = ['Poniedziałek', 'Wtorek', 'Środa', 'Czwartek', 'Piątek', 'Sobota', 'Niedziela']
    weekday = now.weekday()

    # Dynamic tariff context from user's config
    tariff_type = current_data.get('tariff_type', TariffType.G13)
    provider = current_data.get('energy_provider', DEFAULT_ENERGY_PROVIDER)
    tariff_ctx = build_tariff_prompt_context(
        tariff_type, provider, now, hourly_prices=current_data.get('pstryk_buy_hourly'))

    # Upcoming zones
    next_zones_text = render_next_zones(
        tariff_type, provider, now, hours_ahead=3, hourly_prices=current_data.get('pstryk_buy_hourly'))

    # RCE data
    rce_mwh = float(current_data.get('rce_price') or 250)
    rce_sell = float(current_data.get('rce_sell') or (rce_mwh / 1000) * RCE_PROSUMER_COEFFICIENT)

    # Battery
    bat_cap = current_data.get('battery_capacity') or DEFAULT_BATTERY_CAPACITY
    bat_cap_kwh = float(bat_cap) / 1000

    house = _house_readings(current_data)
    # Transform sensor values to explicit human-readable format
    # Battery: positive=charging, negative=discharging (GoodWe convention)
    # grid_power: already inverted upstream → positive=import, negative=export
    raw_bat = float(current_data.get('battery_power', 0))
    grid_state = _grid_state(current_data.get('grid_power', 0))
    # battery_power: +discharge / -charge (GoodWe, verified live)
    bat_state = f"ROZŁADOWYWANIE {abs(raw_bat):.0f}W (z baterii do domu/sieci)" if raw_bat > 50 else f"ŁADOWANIE {abs(raw_bat):.0f}W (do baterii z sieci/PV)" if raw_bat < -50 else "BEZCZYNNA (idle)"

    # Tools description
    tools_desc = _tools_text(current_data)

    # Action catalog
    action_catalog = build_action_catalog_text(action_states, _loads(current_data))

    # Device status section (from InverterAgent)
    device_section = ""
    if device_status_text:
        device_section = f"\n{device_status_text}\n"

    # Loads the user has chosen
    loads = _loads(current_data)
    entities_text = "\n".join(
        f'  - "{role}": {_LOAD_DESCRIPTIONS[role]} ({entity})' for role, entity in loads.items()
    ) or "  none — there is nothing to switch in this installation"
    surplus_rule = (
        "PV surplus > 2kW + SOC > 80% → switch_on boiler" if "boiler" in loads
        else "PV surplus: there is no water heater to switch on in this installation"
    )

    # Tariff key rules
    tariff_rules = render_tariff_key_rules(tariff_ctx, rce_sell, bat_cap_kwh)

    prompt = f"""Jesteś autonomicznym kontrolerem energii dla domowego systemu solar+bateria w Polsce.
Taryfa użytkownika: {tariff_type.upper()} ({provider.upper()}) — sezon: {tariff_ctx.season}
Odpowiadaj ZAWSZE po polsku. Wszystkie opisy, reasoning, analysis — po polsku.

TWOJE ZADANIE: Zdecyduj jaką akcję podjąć TERAZ na podstawie bieżącego stanu systemu.
Masz BIBLIOTEKĘ 35 nazwanych akcji (patrz KATALOG AKCJI poniżej). PREFERUJ aktywowanie akcji po ID.
Odpowiedz WYŁĄCZNIE poprawnym JSON.

═══ AVAILABLE TOOLS (low-level) ═══
{tools_desc}

{action_catalog}
═══ MANAGED ENTITIES ═══
{entities_text}

{_heat_pump_section(current_data)}═══ CURRENT STATE ({now.strftime('%Y-%m-%d')} {day_names[weekday]} {now.strftime('%H:%M')}) ═══
  PV Power: {current_data.get('pv_power', 0)} W
  Load (zużycie domu): {house['load']}
  Battery SOC: {current_data.get('battery_soc', 0)}%
  Battery: {bat_state}
  Grid (sieć): {grid_state}
  PV Surplus: {house['pv_surplus']}
  Battery Capacity: {bat_cap_kwh:.1f} kWh
{device_section}
═══ TARIFF & PRICING ═══
  Current zone: {tariff_ctx.current_zone} ({tariff_ctx.current_price:.2f} PLN/kWh)
  Upcoming zones:
    {next_zones_text}
  Tariff prices: {tariff_ctx.prices_summary}
  RCE: {rce_mwh:.1f} PLN/MWh (sell: {rce_sell:.4f} PLN/kWh)
  RCE next period: {current_data.get('rce_next_period', 'N/A')} PLN/kWh
  RCE +2h: {current_data.get('rce_2h', 'N/A')} PLN/kWh
  RCE +3h: {current_data.get('rce_3h', 'N/A')} PLN/kWh
  RCE compass (PDGSZ): {current_data.get('rce_compass', 'N/A')}
  RCE tomorrow avg: {current_data.get('rce_avg_tomorrow', 'N/A')} PLN/kWh
  Arbitrage margin: {current_data.get('rce_window_arbitrage_margin', 'N/A')} PLN/kWh

{tariff_ctx.warning_text}

═══ WEATHER & FORECAST ═══
{_render_weather_detailed(current_data)}
  PV forecast remaining today: {current_data.get('forecast_remaining', 0)} kWh
  PV forecast tomorrow: {current_data.get('forecast_tomorrow', 0)} kWh

═══ SYSTEM HEALTH & DIAGNOSTICS ═══
  Battery SOH: {current_data.get('battery_soh', 'N/A')}% (health: {current_data.get('battery_health', 'N/A')})
  Battery charge limit: {current_data.get('battery_charge_limit_a', 'N/A')} A | discharge limit: {current_data.get('battery_discharge_limit_a', 'N/A')} A
  Inverter thermal: {current_data.get('inverter_thermal', 'N/A')} (radiator: {current_data.get('inverter_temp_radiator', 'N/A')}°C)
  Grid power factor: {current_data.get('grid_power_factor', 'N/A')} (quality: {current_data.get('grid_quality', 'N/A')})
  Backup load: {current_data.get('backup_load_w', 'N/A')} W | UPS: {current_data.get('ups_load_pct', 'N/A')}%
  EMS mode: {current_data.get('ems_mode', 'N/A')}
  Diagnostic errors: {'⚠️ YES (code ' + str(current_data.get('diag_status_code', 0)) + ')' if current_data.get('has_errors') else '✅ No errors'}

  ⚠️ THERMAL RULES: If inverter_thermal = "hot" or "critical" → REDUCE load! Use set_general instead of force_discharge.
  ⚠️ BATTERY HEALTH: If battery_health = "warning" or "critical" → use gentle cycling (set_dod 70), avoid force operations.

═══ HISTORIA ZUŻYCIA (3 DNI) ═══
{_render_energy_history(current_data)}

═══ NOCNE ŁADOWANIE — OPTYMALIZACJA ═══
{_render_night_charging_logic(current_data, bat_cap_kwh)}

═══ ACTIVE STRATEGY ═══
{STRATEGY_AI_INSTRUCTIONS.get(active_strategy, STRATEGY_AI_INSTRUCTIONS['ai_full_autonomy'])}

{_format_decision_history(decision_history)}
{_format_financial_context(current_data)}
{tariff_rules}

═══ KEY RULES ═══
1. ARBITRAGE: charge at cheapest ({tariff_ctx.cheapest_price:.2f}) → discharge at most expensive ({tariff_ctx.most_expensive_price:.2f}) = {tariff_ctx.arbitrage_margin:.2f} margin.
2. 🚫 DAYTIME GRID CHARGE PROHIBITION: During daytime hours with active PV production (sunrise–sunset),
   do NOT charge battery from grid! Let PV charge the battery naturally.
   Grid charge before peak is allowed ONLY when ≤ 2 hours before expensive zone,
   AND ONLY if PV forecast remaining is insufficient to charge battery (< energy needed * 1.3).
   Charging from grid at 13:00 when peak starts at 19:00 is WASTEFUL — PV has 6h to charge!
   Exception: RCE < 100 PLN/MWh (essentially free energy).
3. During expensive zone → set_general (bateria zasila dom) LUB force_discharge (sprzedaż do sieci gdy RCE > cheapest)
4. Night: ładuj baterię ale SPRAWDŹ sekcję NOCNE ŁADOWANIE — nie ładuj do 100% jeśli jutro dobra pogoda!
5. {surplus_rule}
6. AUTO-STOP CHARGE: when SOC >= 95% → call stop_force_charge
7. AUTO-STOP DISCHARGE: when SOC <= 5% during expensive zone, or SOC <= 20% during other zones → call stop_force_discharge
8. EMERGENCY: SOC < 5% → call emergency_stop, then force_charge
9. ZONE TRADING:
   - Tania strefa NOCNA + zła pogoda (PV forecast < 5kWh) → force_charge z sieci
   - Tania strefa DZIENNA (PV > 0) → NIE ładuj z sieci, pozwól PV ładować baterię
   - Droga strefa + SOC > 5% → set_general (zasil dom z baterii)
   - Droga strefa + RCE sell > cheapest + SOC > 30% → force_discharge
   - W najdroższej strefie: bateria może się rozładować do 5%!
   - Poza szczytem: zostaw min 20% SOC
10. SELL PROFITABILITY: sprzedawaj TYLKO gdy RCE sell ({rce_sell:.4f}) > cheapest buy ({tariff_ctx.cheapest_price:.2f} PLN/kWh)
11. ALWAYS call stop_force after force operations end. NEVER leave inverter in forced state.
12. CHECK DEVICE STATUS — if already active, use "no_action"!
13. ⚠️ Use ONLY the tariff schedule from TARIFF & PRICING section. DO NOT use training data for zone times!
14. 💰 PEAK SELL: W najdroższym szczycie popołudniowym (AFTERNOON_PEAK) aktywnie SPRZEDAWAJ energię do sieci!
   - force_discharge dopóki SOC > sell_target (SOC_start - peak_sell_percent)
   - Gdy SOC osiągnie sell_target → set_general (rezerwa na zasilanie domu)
   - TYLKO gdy RCE sell > cheapest buy ({tariff_ctx.cheapest_price:.2f} PLN/kWh)
   - Ostatnie 30 min szczytu → ZAWSZE set_general (rezerwa bezpieczeństwa)
   - To jest JEDYNA okazja do zarabiania na energii w net-billingu!
15. ⚠️ DOD (Depth of Discharge) = % pojemności baterii DOZWOLONE do rozładowania:
   - DOD=95 → bateria rozładowuje się do ~5% SOC (MAKSIMUM dostępnej energii)
   - DOD=5 → bateria ZABLOKOWANA (tylko 5% pojemności dostępne!)
   - Przed force_discharge: ZAWSZE set_dod(95)!  Inaczej bateria się NIE rozładuje!
   - NIE mylić DOD z minimalnym SOC! set_dod(5) ≠ "rozładuj do 5%", set_dod(5) = "ZABLOKUJ baterię"!

═══ FORMAT ODPOWIEDZI ═══
TYLKO poprawny JSON. Bez tekstu, bez markdown, bez wyjaśnień poza JSON.
ZABRONIONE klucze: "analysis", "explanation", "plan". Używaj TYLKO: "reasoning", "commands", "next_check_minutes".
"reasoning" = 1-2 ZDANIA po polsku. Opisz DLACZEGO podejmujesz tę decyzję i co chcesz osiągnąć.
{{
  "reasoning": "Rozpoczynam rozładowanie baterii — drogi szczyt ({tariff_ctx.most_expensive_price:.2f} PLN/kWh), SOC 54% wystarczy na zasil domu. Unikam importu z sieci.",
  "commands": [{{"action": "evening_peak"}}],
  "next_check_minutes": 5
}}
Używaj "action" z ID katalogu. Maks 2 komendy. Jeśli nic nie trzeba: {{"tool":"no_action","params":{{"reason":"ok"}}}}"""

    return prompt


# ═══════════════════════════════════════════════════════════════
# AI STRATEGIST PROMPT — 24h strategic plan with time_blocks
# ═══════════════════════════════════════════════════════════════


def build_ai_strategist_prompt(
    current_data: dict[str, Any],
    estimation: dict[str, Any],
    device_status_text: str = "",
    action_states: dict[str, Any] | None = None,
    active_strategy: str = "ai_full_autonomy",
    decision_history: list[dict[str, Any]] | None = None,
) -> str:
    """Build prompt for AI Strategist — deep 24h strategic plan.

    Unlike build_ai_controller_prompt (quick JSON for immediate action),
    this prompt requests a FULL 24H PLAN with time_blocks, each containing
    specific commands per tariff zone.

    The Strategist runs on cron (every 15-60 min) and produces a plan
    that the Executor follows tick by tick without needing AI API calls.
    """
    now = datetime.now()
    day_names = ['Poniedziałek', 'Wtorek', 'Środa', 'Czwartek', 'Piątek', 'Sobota', 'Niedziela']
    month = now.month
    weekday = now.weekday()

    # Dynamic tariff context from user's config
    tariff_type = current_data.get('tariff_type', TariffType.G13)
    provider = current_data.get('energy_provider', DEFAULT_ENERGY_PROVIDER)
    tariff_ctx = build_tariff_prompt_context(
        tariff_type, provider, now, hourly_prices=current_data.get('pstryk_buy_hourly'))

    # RCE data
    rce_mwh = float(current_data.get('rce_price') or 250)
    rce_sell = float(current_data.get('rce_sell') or (rce_mwh / 1000) * RCE_PROSUMER_COEFFICIENT)

    # Battery
    bat_cap = current_data.get('battery_capacity') or DEFAULT_BATTERY_CAPACITY
    bat_cap_kwh = float(bat_cap) / 1000

    # Peak sell setting from action_states
    peak_sell_percent = int(
        (action_states or {}).get('__peak_sell_soc_percent', '50')
    )

    house = _house_readings(current_data)
    # Transform raw sensor values to explicit human-readable format
    raw_bat = float(current_data.get('battery_power', 0))
    grid_state = _grid_state(current_data.get('grid_power', 0))
    # battery_power: +discharge / -charge (GoodWe, verified live)
    bat_state = f"ROZŁADOWYWANIE {abs(raw_bat):.0f}W (z baterii do domu/sieci)" if raw_bat > 50 else f"ŁADOWANIE {abs(raw_bat):.0f}W (do baterii z sieci/PV)" if raw_bat < -50 else "BEZCZYNNA (idle)"

    # Hourly plan from mathematical model
    plan_lines = []
    for h in estimation.get("hourly_plan", []):
        zone = _get_g13_zone(h['hour'], month, tariff_weekday(now.date()))
        plan_lines.append(
            f"  {h['hour']:02d}:00 | PV:{h['pv']:5.0f}W | Load:{h['load']:5.0f}W | "
            f"Bat:{h['battery']:+6.0f}W | Grid:{h['grid']:+6.0f}W | "
            f"SOC:{h['soc_start']:.0f}→{h['soc_end']:.0f}% | {zone.value}"
        )

    # Action catalog
    action_catalog = build_action_catalog_text(action_states, _loads(current_data))

    # Device status section
    device_section = ""
    if device_status_text:
        device_section = f"\n{device_status_text}\n"

    # Tools description
    tools_desc = _tools_text(current_data)

    # Dynamic tariff sections
    tariff_schedule = render_tariff_schedule_section(tariff_ctx)
    tariff_pricing = render_tariff_pricing_section(tariff_ctx, rce_mwh, rce_sell, bat_cap_kwh)
    tariff_rules = render_tariff_key_rules(tariff_ctx, rce_sell, bat_cap_kwh)

    prompt = f"""Jesteś ekspertem od strategii energetycznej AI dla domowego systemu solar+bateria w Polsce.
Taryfa użytkownika: {tariff_type.upper()} ({provider.upper()}) — sezon: {tariff_ctx.season}
Odpowiadaj ZAWSZE po polsku. Wszystkie opisy, reasoning, analysis — po polsku.

TWOJE ZADANIE: Stwórz STRATEGICZNY PLAN 24H określający jakie AKCJE aktywować w każdym bloku czasowym.
Masz BIBLIOTEKĘ 35 nazwanych akcji (patrz KATALOG AKCJI poniżej). PREFERUJ odwoływanie się do akcji po ID.
This plan will be executed automatically by the InverterAgent. Respond ONLY with valid JSON.

═══ SYSTEM ═══
  Battery: {bat_cap_kwh:.1f} kWh, Max charge/discharge: {bat_cap_kwh * 0.5:.1f} kW
  Inverter: hybrid 3-phase
  Managed Loads: {_loads_summary(current_data)}
{device_section}
═══ AVAILABLE TOOLS (low-level) ═══
{tools_desc}

{action_catalog}

{_heat_pump_section(current_data)}═══ CURRENT STATE ({now.strftime('%Y-%m-%d')} {day_names[weekday]} {now.strftime('%H:%M')}) ═══
  PV: {current_data.get('pv_power', 0)} W | Load (zużycie domu): {house['load']}
  Battery SOC: {current_data.get('battery_soc', 0)}% | {bat_state}
  Siec: {grid_state} | PV Surplus: {house['pv_surplus']}

{tariff_schedule}

{tariff_pricing}

═══ RCE PRICES ═══
  Current: {rce_mwh:.1f} PLN/MWh (sell: {rce_sell:.4f} PLN/kWh)
  +1h: {current_data.get('rce_next_period', 'N/A')} | +2h: {current_data.get('rce_2h', 'N/A')} | +3h: {current_data.get('rce_3h', 'N/A')} PLN/kWh
  Today avg: {current_data.get('rce_avg_today', 'N/A')} | min: {current_data.get('rce_min_today', 'N/A')} | max: {current_data.get('rce_max_today', 'N/A')} PLN/kWh
  Compass: {current_data.get('rce_compass', 'N/A')} | Tomorrow: {current_data.get('rce_avg_tomorrow', 'N/A')} ({current_data.get('rce_tomorrow_vs_today_pct', 'N/A')}% vs today)
  Arbitrage: cheap {current_data.get('rce_cheap_window_avg', 'N/A')} → expensive {current_data.get('rce_expensive_window_avg', 'N/A')} (margin: {current_data.get('rce_window_arbitrage_margin', 'N/A')}) PLN/kWh

═══ WEATHER ═══
  {current_data.get('weather_condition', 'N/A')}, {current_data.get('weather_temp', 'N/A')}°C, clouds {current_data.get('weather_clouds', 'N/A')}%
  PV remaining today: {current_data.get('forecast_remaining', 0)} kWh | Tomorrow: {current_data.get('forecast_tomorrow', 0)} kWh

═══ HISTORIA ZUŻYCIA (3 DNI) ═══
{_render_energy_history(current_data)}

═══ POGODA SZCZEGÓŁOWO ═══
{_render_weather_detailed(current_data)}

═══ PROGNOZA PRODUKCJI PV ═══
  Forecast.Solar — dziś (pozostało): {current_data.get('forecast_remaining', 0)} kWh
  Forecast.Solar — jutro: {current_data.get('forecast_tomorrow', 0)} kWh
  Forecast.Solar — dziś (total): {current_data.get('forecast_today', 0)} kWh

═══ NOCNE ŁADOWANIE — OPTYMALIZACJA MIEJSCA NA PV ═══
{_render_night_charging_logic(current_data, bat_cap_kwh)}

═══ MATHEMATICAL MODEL (current estimation) ═══
{chr(10).join(plan_lines) if plan_lines else '  No hourly plan available'}

TOTALS: Import {estimation.get('total_import_kwh', 0)} kWh ({estimation.get('total_cost', 0):.2f} PLN) | \
Export {estimation.get('total_export_kwh', 0)} kWh ({estimation.get('total_revenue', 0):.2f} PLN) | \
Net savings: {estimation.get('net_savings', 0):.2f} PLN

═══ ACTIVE STRATEGY ═══
{STRATEGY_AI_INSTRUCTIONS.get(active_strategy, STRATEGY_AI_INSTRUCTIONS['ai_full_autonomy'])}

{_format_decision_history(decision_history)}
{_format_financial_context(current_data)}
{tariff_rules}

═══ STRATEGIC RULES ═══
1. 💰 FILOZOFIA 3-FAZOWA (Sell Morning → Charge Midday → Sell Peak):
   FAZA 1 MORNING_PEAK (7-13): SPRZEDAWAJ z baterii + PV do sieci!
     Każdy wat sprzedany rano = zysk po 0.91 PLN/kWh. NIE ładuj baterii!
     Bateria dosiła dom TYLKO gdy PV < load (set_general).
   FAZA 2 OFF_PEAK po 12 (13-16/19): ŁADUJ baterię z PV!
     PV najsilniejsze o południu → darmowe ładowanie do 100%.
     NIE ładuj baterii PRZED 12:00 — marnujesz potencjał sprzedażowy!
   FAZA 3 AFTERNOON_PEAK (16/19-21/22): PEAK SELL!
     Znajdź godzinę z najwyższym RCE → force_discharge ~40% SOC.
     Reszta: set_general. Ostatnie 30 min → ZAWSZE set_general.
2. ARBITRAGE: charge at cheapest ({tariff_ctx.cheapest_price:.2f}) → discharge at most expensive ({tariff_ctx.most_expensive_price:.2f}) = {tariff_ctx.arbitrage_margin:.2f} PLN/kWh
3. 🚫 ZERO GRID IMPORT: NIGDY nie pobieraj energii z sieci gdy SOC > 5%!
   Bateria MUSI zasilać dom. Wyjątek: ręczne wymuszenie ładowania.
4. 🚫 NIE ŁADUJ BATERII RANO (7-12): Cała energia poranna idzie na sprzedaż!
   Ładowanie baterii rano = STRATA. PV i tak naładuje ją po 12:00.
5. Night charge at cheapest rate is allowed ONLY when SOC < 5% (critical).
6. During expensive zones: ZERO grid import. Battery + PV must cover all load.
7. Managed loads (if any) should run ONLY during cheap zones or PV surplus > 2kW.
8. AUTO-STOP CHARGE: plan stop_force_charge when SOC reaches 95%.
9. AUTO-STOP DISCHARGE: plan stop when SOC reaches 5% during expensive zone, or 15% otherwise.
10. ZONE TRADING:
    - Morning peak (0.91): force_discharge → SPRZEDAWAJ z baterii + PV!
    - Off-peak po 12 (PV > 0): force_charge → PV ładuje baterię
    - Afternoon peak (1.50) + najdroższe RCE: force_discharge → sprzedaj ~40% SOC
    - Afternoon peak + reszta: set_general → bateria zasiła dom
    - W najdroższej strefie: bateria rozładowuje się do 5%!
    - Poza szczytem: zostaw min 15% SOC
11. SELL PROFITABILITY: sprzedawaj TYLKO gdy RCE sell ({rce_sell:.4f}) > cheapest ({tariff_ctx.cheapest_price:.2f})
12. NEVER discharge below 5% SOC (absolute hardware minimum).
13. CHECK DEVICE STATUS — don't repeat commands already executing.
14. ALWAYS include stop_force commands when forced state should end.
15. ⚠️ Use ONLY the tariff schedule from the section above. DO NOT use training data for zone times!
16. 💰 PEAK SELL: W najdroższym szczycie (AFTERNOON_PEAK) ZAPLANUJ aktywną sprzedaż energii:
    - force_discharge dla porcji {peak_sell_percent}% SOC baterii (eksport do sieci po RCE)
    - Pozostałą część SOC zarezerwuj na zasilanie domu (set_general)
    - TYLKO gdy RCE sell > cheapest buy ({tariff_ctx.cheapest_price:.2f} PLN/kWh)
    - Ostatnie 30 min szczytu → ZAWSZE set_general
    - To jedyna okazja na net-billing — odkładaj pieniądze na zimę!
17. ⚠️ DOD (Depth of Discharge) = % pojemności baterii DOZWOLONE do rozładowania:
    - DOD=95 → bateria rozładowuje się do ~5% SOC (MAKSIMUM dostępnej energii)
    - DOD=5 → bateria ZABLOKOWANA (tylko 5% pojemności dostępne!)
    - W bloku "discharge": ZAWSZE dodaj {{"tool": "set_dod", "params": {{"dod": 95}}}}
    - NIE mylić DOD z minimalnym SOC! set_dod(5) = BLOKADA baterii, nie rozładowanie do 5%!

═══ FORMAT ODPOWIEDZI ═══
KRYTYCZNE: Odpowiedz WYŁĄCZNIE poprawnym JSON. Bez markdown, bez tekstu przed/po.
Pisz po POLSKU. Wszystkie opisy po polsku.
time_blocks MUSZĄ być PRZED analysis.
PREFERUJ używanie "actions" (lista ID akcji z katalogu) zamiast surowych "commands".

{{
  "time_blocks": [
    {{
      "start": "HH:MM",
      "end": "HH:MM",
      "zone": "zone_name",
      "price": 0.63,
      "strategy": "aggressive_charge|charge|night_charge|discharge_self_consume|discharge|pv_optimize|no_action",
      "actions": ["action_id_1"],
      "commands": [
        {{"tool": "force_charge", "params": {{}}}}
      ],
      "reasoning": "1-2 zdania po polsku — dlaczego ten blok, co chcesz osiągnąć"
    }}
  ],
  "..."
}}

KRYTYCZNE — MAPOWANIE STRATEGII NA KOMENDY (strategy→tool):
- "pv_charge" / "pv_optimize" → {{"tool": "charge_pv_only"}} (tryb General — PV → dom → bateria, BEZ sieci!)
- "aggressive_charge" / "night_charge" → {{"tool": "charge_from_grid"}} (eco_charge mode, ładuj z sieci+PV — TYLKO NOC/RCE ujemne!)
- "charge" → w DZIEŃ: {{"tool": "charge_pv_only"}}, w NOCY: {{"tool": "charge_from_grid"}}
- "discharge_self_consume" → {{"tool": "set_general"}} (tryb General — bateria zasila DOM, BEZ sprzedaży do sieci!)
- "discharge" → {{"tool": "force_discharge"}} (eco_discharge mode — SPRZEDAŻ do sieci!)
- "no_action" → {{"tool": "no_action"}}

⚠️ KLUCZOWA ZASADA PV-FIRST:
- W DZIEŃ (PV > 0): ZAWSZE charge_pv_only! NIGDY charge_from_grid!
  charge_from_grid w dzień = import z sieci na baterię = dom żyje z sieci = STRATA!
- W NOCY (PV = 0): charge_from_grid dozwolone TYLKO jeśli arbitraż opłacalny.

⚠️ RÓŻNICA MIĘDZY charge_pv_only A charge_from_grid:
- charge_pv_only = tryb General → PV NAJPIERW zasila dom, NADWYŻKA ładuje baterię. Sieć = 0 import.
- charge_from_grid = tryb eco_charge → falownik AGRESYWNIE ładuje baterię z KAŻDEGO źródła (PV + sieć)!

⚠️ RÓŻNICA MIĘDZY set_general A force_discharge:
- set_general = tryb General → falownik NATURALNIE używa baterii do zasilania domu. NIE sprzedaje do sieci.
- force_discharge = tryb eco_discharge → falownik AGRESYWNIE rozładowuje baterię i SPRZEDAJE do sieci. Użyj TYLKO gdy RCE sell > {tariff_ctx.cheapest_price:.2f} PLN/kWh.

{{
  "time_blocks": [
    {{
      "..."
    }}
  ],
  "analysis": "2-3 zdania po polsku. Opisz swoją strategię, DLACZEGO tak planujesz, jakie oszczędności przewidujesz.",
  "savings_estimate": {{
    "optimized_cost_pln": 7.56,
    "net_savings_pln": 8.74
  }},
  "next_analysis_minutes": 30
}}

RULES FOR time_blocks:
- Start from NOW ({now.strftime('%H:%M')}) and cover next 24h
- Each block aligns with tariff zone transitions
- Max 6 blocks (group similar periods)
- Max 3 commands per block
- Order blocks chronologically
- "actions": list of action IDs from ACTION CATALOG that should be active in this block
- "commands": can use EITHER {{"action": "id"}} or {{"tool": "name", "params": {{}}}}
- Keep reasoning to 1-2 short sentences PER BLOCK in Polish
- analysis MUST be in Polish and explain your overall strategy"""

    return prompt
