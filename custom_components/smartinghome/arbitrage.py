# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Battery arbitrage planner for the "Max Zysk" strategy.

Plans the next ~30 hours hour by hour with dynamic programming over the
battery's stored energy. Each hour the battery may charge (from PV surplus
first, then grid), hold, cover the house or export. The plan minimises
  grid import × tariff price − export × RCE sell price + wear/margin × discharge
so it charges in cheap tariff hours and spends the energy where it is worth
most: avoiding expensive tariff hours at home or selling at the best RCE hours.

Pure Python (no Home Assistant imports) so it can be unit-tested.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from .pl_holidays import tariff_weekday
from .const import RCE_PROSUMER_COEFFICIENT, TariffType, WINTER_MONTHS
from .tariff_prompt import (
    _get_current_g12_zone,
    _get_current_g12n_zone,
    _get_current_g13_zone,
)
from .const import PGE_G11_PRICE, TAURON_G11_PRICE, EnergyProvider

# Actions the executor maps to inverter modes
ACT_CHARGE_GRID = "charge_grid"   # EMS charge_battery (PV + grid)
ACT_PV_CHARGE = "pv_charge"       # general mode — PV surplus charges the battery
ACT_PV_EXPORT = "pv_export"       # general mode, charging blocked — PV surplus goes to the grid now, the battery charges later (cheaper RCE)
ACT_HOLD = "hold"                 # battery standby — house on grid, energy kept
ACT_HOME = "home"                 # general mode — battery covers the house
ACT_DISCHARGE = "discharge"       # EMS discharge_battery at a set power (home + export)

ACTION_LABELS = {
    ACT_CHARGE_GRID: "⚡ Ładuj z sieci",
    ACT_PV_CHARGE: "☀️ Ładuj z PV",
    ACT_PV_EXPORT: "☀️➡️ Oddawaj PV (bateria później)",
    ACT_HOLD: "⏸️ Trzymaj",
    ACT_HOME: "🏠 Zasilaj dom",
    ACT_DISCHARGE: "💰 Sprzedaż",
}


@dataclass
class ArbitrageParams:
    """User-tunable parameters (panel → settings "arbitrage_params")."""

    reserve_soc: float = 15.0     # % arbitrage never discharges below (outside peaks)
    peak_floor_soc: float = 5.0   # % in tariff peaks the house runs on the battery down to this
    peak_import_penalty: float = 5.0  # zł/kWh — grid import in a peak is "forbidden"
    peak_load_margin: float = 1.25  # plan peaks for 25 % more load than the profile (sell only a sure surplus)
    peak_sell_buffer_kwh: float = 1.0  # selling in a peak keeps the rest of the peak's house load + this
    # Last hours of a peak: the margin and the buffer fade to 0 at the peak's end, so the
    # battery sells everything the house won't need before cheap energy is back
    peak_endgame_h: float = 1.5
    pv_confidence: float = 0.7    # share of the PV forecast the plan relies on
    pv_confidence_near: float = 0.95  # the next hours, with the station measuring the sun now
    # Daylight: the grid charges the battery only to fill it before that day's tariff peak,
    # and only what the sun won't deliver by then (owner's rule, 2026-10-03); 0 = off
    daylight_pv_first: float = 1.0
    charge_margin: float = 0.9    # plan with 90 % of max charge power (executed at 100 %)
    max_soc: float = 100.0        # % upper limit for grid charging
    min_profit: float = 0.10      # zł/kWh required on top of costs for a cycle
    wear_cost: float = 0.25       # zł per kWh discharged (battery degradation)
    charge_kw: float = 3.7        # max battery charge power
    discharge_kw: float = 3.7     # max battery discharge power
    eff_charge: float = 0.95
    eff_discharge: float = 0.95
    capacity_kwh: float = 10.2
    horizon_h: int = 30
    slot_minutes: int = 30        # plan resolution (RCE is published per 15 min)
    step_kwh: float = 0.2

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ArbitrageParams":
        params = cls()
        for key, val in (data or {}).items():
            if hasattr(params, key):
                try:
                    setattr(params, key, type(getattr(params, key))(val))
                except (TypeError, ValueError):
                    pass
        params.reserve_soc = min(max(params.reserve_soc, 5.0), 90.0)
        params.max_soc = min(max(params.max_soc, params.reserve_soc + 5), 100.0)
        # DOD 95 % → the inverter never goes below 5 %
        params.peak_floor_soc = min(max(params.peak_floor_soc, 5.0), params.reserve_soc)
        params.pv_confidence = min(max(params.pv_confidence, 0.0), 1.0)
        params.pv_confidence_near = min(max(params.pv_confidence_near, 0.0), 1.0)
        params.peak_sell_buffer_kwh = min(max(params.peak_sell_buffer_kwh, 0.0), params.capacity_kwh / 2)
        return params


@dataclass
class HourInput:
    start: datetime
    duration: float      # hours (first slot is the rest of the current hour)
    buy: float           # zł/kWh tariff price (gross)
    sell: float          # zł/kWh prosumer RCE sell price
    load_kwh: float
    pv_kwh: float
    zone: str = ""
    no_import: bool = False   # tariff peak: house must run on the battery
    daylight: bool = False    # sunrise–sunset: grid charging only for the coming peak's shortfall


@dataclass
class HourPlan:
    start: str
    zone: str
    buy: float
    sell: float
    action: str
    soc_start: float
    soc_end: float
    battery_kwh: float    # + charge / − discharge (stored energy change)
    grid_import: float
    grid_export: float
    cost: float
    power_w: int = 0
    no_import: bool = False   # tariff peak: the house must not draw from the grid
    export_w: int = 0         # planned battery export on top of the house (W)
    no_grid_charge: bool = False  # the battery may take PV only (peak, or daylight with no shortfall)


@dataclass
class ArbitragePlan:
    hours: list[HourPlan] = field(default_factory=list)
    total_cost: float = 0.0
    baseline_cost: float = 0.0   # same horizon with the battery idle
    note: str = ""
    charge_start: str = ""       # first planned grid charge (local time)
    battery_until: str = ""      # next peak: battery runs out at (or "" = lasts)
    next_peak: str = ""          # next peak block start–end

    @property
    def first(self) -> HourPlan | None:
        return self.hours[0] if self.hours else None

    def as_dict(self, limit: int = 30) -> dict[str, Any]:
        return {
            "hours": [asdict(h) for h in self.hours[:limit]],
            "total_cost": round(self.total_cost, 2),
            "baseline_cost": round(self.baseline_cost, 2),
            "savings": round(self.baseline_cost - self.total_cost, 2),
            "note": self.note,
            "charge_start": self.charge_start,
            "battery_until": self.battery_until,
            "next_peak": self.next_peak,
        }


# ─────────────────────────────────────────────────────────────────────────────
#  Inputs
# ─────────────────────────────────────────────────────────────────────────────

def buy_price(dt: datetime, tariff: str, provider: str) -> tuple[str, float]:
    """(zone, gross price zł/kWh) of the user's tariff at this hour."""
    tariff = str(tariff or TariffType.G13).lower()
    if tariff == TariffType.G13:
        zone, price = _get_current_g13_zone(dt.hour, dt.month, tariff_weekday(dt.date()))
        return str(zone), float(price)
    if tariff in (TariffType.G12, TariffType.G12W):
        zone, price = _get_current_g12_zone(dt.hour, dt.month, tariff_weekday(dt.date()), provider)
        return str(zone), float(price)
    if tariff == TariffType.G12N:
        zone, price = _get_current_g12n_zone(dt.hour, tariff_weekday(dt.date()))
        return str(zone), float(price)
    flat = PGE_G11_PRICE if provider == EnergyProvider.PGE else TAURON_G11_PRICE
    return "flat", float(flat)


# Dynamic tariff zones: a slot priced from the published day-ahead series; a slot past
# the published prices, estimated at the same clock hour of the latest known day; a slot
# priced at the current price (no series to estimate from)
ZONE_DYNAMIC = "dynamic"
ZONE_DYNAMIC_EST = "dynamic_est"
ZONE_DYNAMIC_NOW = "dynamic_now"
_DYNAMIC_ZONES = (ZONE_DYNAMIC, ZONE_DYNAMIC_EST, ZONE_DYNAMIC_NOW)


def _float_or_none(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def dynamic_prices(
    wholesale_now: Any,
    allin_now: Any,
    attrs: dict[str, Any] | None,
    unit: str | None = None,
) -> tuple[dict[datetime, float], float | None]:
    """Gross purchase prices of the dynamic tariff from the ENTSO-E sensors.

    Returns ({UTC hour start: zł/kWh}, current all-in price zł/kWh or None).

    wholesale_now — state of the current wholesale price sensor (day-ahead price
    incl. VAT); allin_now — state of the "all-in now" sensor (the price the
    integration uses as `dynamic_buy_price`); attrs — attributes of the wholesale
    sensor: `prices_today` / `prices_tomorrow`, hourly {"start": ISO, "value": …}.
    The ENTSO-E integration composes all-in = wholesale + (margin + excise +
    distribution) × (1 + VAT) — one per-kWh adder for every hour — so each hour of
    the series gets the adder seen now (all-in now − wholesale now). Nothing is
    filled in for hours the series doesn't cover.
    """
    unit = str(unit or "")
    if unit and not unit.upper().startswith("PLN"):
        return {}, None  # the planner works in zł
    scale = 0.001 if unit.lower().endswith("/mwh") else 1.0
    allin = _float_or_none(allin_now)
    if allin is None:
        return {}, None
    current = allin * scale
    wholesale = _float_or_none(wholesale_now)
    if wholesale is None:
        return {}, current
    adder = (allin - wholesale) * scale
    if adder < -0.005:
        return {}, current  # inconsistent sensors — the series can't be composed
    adder = max(adder, 0.0)
    series: dict[datetime, float] = {}
    for key in ("prices_today", "prices_tomorrow"):
        for entry in (attrs or {}).get(key) or []:
            try:
                start = datetime.fromisoformat(str(entry.get("start")))
            except (AttributeError, TypeError, ValueError):
                continue
            value = _float_or_none(entry.get("value"))
            if value is None or start.tzinfo is None:
                continue
            hour = start.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
            series[hour] = value * scale + adder
    return series, current


def dynamic_note(inputs: list["HourInput"], source: str = "") -> str:
    """Plan note for the dynamic tariff: where the purchase price is not the market's.

    source — "" for the ENTSO-E series (notes only about gaps), else the name of the
    price source the note starts with (e.g. "Pstryk" → "ceny Pstryk; …").
    """
    dyn = [h for h in inputs if h.zone in _DYNAMIC_ZONES]
    if not dyn:
        return f"brak cen dynamicznych ({source or 'ENTSO-E'}) — zakup wyceniony stałą ceną jak G11"
    if any(h.zone == ZONE_DYNAMIC_NOW for h in dyn):
        return ("brak prognozy cen dynamicznych — zakup wyceniony ceną bieżącą"
                + (f" ({source})" if source else ""))
    est = [h for h in dyn if h.zone == ZONE_DYNAMIC_EST]
    head = f"ceny {source}" if source else ""
    if not est:
        return head
    tail = (
        f"ceny od {est[0].start.strftime('%d.%m %H:%M')} szacowane wg tych samych godzin dziś — "
        "po publikacji (~13:00) plan się przeliczy"
    )
    return f"{head}; {tail}" if head else tail


def rce_hourly(prices: list[dict[str, Any]] | None) -> dict[tuple[date, int], float]:
    """RCE PSE v2 'prices' attribute (15-min) → {(date, hour): PLN/MWh}."""
    buckets: dict[tuple[date, int], list[float]] = {}
    for entry in prices or []:
        try:
            day = date.fromisoformat(str(entry.get("business_date") or str(entry.get("dtime", ""))[:10]))
            hour = int(str(entry.get("period", ""))[:2])
            value = float(entry.get("rce_pln"))
        except (TypeError, ValueError):
            continue
        buckets.setdefault((day, hour), []).append(value)
    return {k: sum(v) / len(v) for k, v in buckets.items()}


def rce_slots(
    prices: list[dict[str, Any]] | None, slot_minutes: int = 30
) -> dict[tuple[date, int, int], float]:
    """RCE PSE v2 'prices' (15-min) → {(date, hour, slot index in hour): PLN/MWh}."""
    buckets: dict[tuple[date, int, int], list[float]] = {}
    for entry in prices or []:
        try:
            day = date.fromisoformat(str(entry.get("business_date") or str(entry.get("dtime", ""))[:10]))
            period = str(entry.get("period", ""))
            hour, minute = int(period[:2]), int(period[3:5])
            value = float(entry.get("rce_pln"))
        except (TypeError, ValueError):
            continue
        buckets.setdefault((day, hour, minute // slot_minutes), []).append(value)
    return {k: sum(v) / len(v) for k, v in buckets.items()}


def pv_distribution(
    day_total_kwh: float, sunrise_h: float, sunset_h: float, hours: list[int]
) -> dict[int, float]:
    """Spread a daily PV total over daylight hours with a sine profile."""
    if day_total_kwh <= 0 or sunset_h <= sunrise_h:
        return {h: 0.0 for h in hours}
    weights: dict[int, float] = {}
    span = sunset_h - sunrise_h
    for h in range(24):
        mid = h + 0.5
        x = (mid - sunrise_h) / span
        weights[h] = math.sin(math.pi * x) if 0 < x < 1 else 0.0
    total_w = sum(weights[h] for h in hours) or 1.0
    return {h: day_total_kwh * weights[h] / total_w for h in hours}


def build_inputs(
    now: datetime,
    *,
    tariff: str,
    provider: str,
    rce: dict[tuple[date, int], float],
    load_profile_kw: list[float],
    pv_today_remaining_kwh: float,
    pv_tomorrow_kwh: float,
    sunrise_h: float,
    sunset_h: float,
    horizon_h: int,
    slot_minutes: int = 60,
    rce_slot: dict[tuple[date, int, int], float] | None = None,
    pv_hourly_kwh: dict[tuple[date, int], float] | None = None,
    load_kw_at: Callable[[datetime], float | None] | None = None,
    dynamic_buy: dict[datetime, float] | None = None,
    dynamic_now: float | None = None,
    dynamic_sell: dict[datetime, float] | None = None,
) -> list[HourInput]:
    """Plan slots (slot_minutes long, aligned to the clock) from now to now + horizon.

    `now` may be timezone-aware (recommended): slots are stepped in UTC and
    converted back to local wall-clock time, so DST changes (last Sunday of
    March/October) neither drop nor duplicate tariff slots.

    pv_hourly_kwh — hourly PV forecast {(date, hour): kWh} (already scaled by
    the confidence); hours it doesn't cover fall back to the sine spread of the
    daily totals. load_kw_at — expected house load (kW) for a slot start; None
    falls back to load_profile_kw.

    Dynamic tariff: dynamic_buy — gross purchase price per UTC hour start (see
    dynamic_prices()); a slot the series doesn't cover is estimated at the same local
    clock hour of the latest known day (zone ZONE_DYNAMIC_EST; an hour that day lacks —
    23-hour DST day — takes the nearest hour it has); with no series at all the current
    price (dynamic_now) prices it (ZONE_DYNAMIC_NOW). Without any price the tariff's
    flat price is used.
    Dynamic prices have no tariff peaks: the price of each slot drives the plan.

    dynamic_sell — gross export price per UTC hour start (a seller's prosumer price,
    e.g. Pstryk) replacing RCE × the prosumer coefficient in the hours it covers;
    negative prices count as 0 (exported energy is never charged). Hours it doesn't
    cover keep the RCE valuation.
    """

    slot_minutes = slot_minutes if slot_minutes in (15, 30, 60) else 60
    tz = now.tzinfo
    today = now.date()
    today_hours = list(range(now.hour, 24))
    pv_today = pv_distribution(
        pv_today_remaining_kwh, max(sunrise_h, now.hour + now.minute / 60), sunset_h, today_hours
    )
    pv_later = pv_distribution(pv_tomorrow_kwh, sunrise_h, sunset_h, list(range(24)))
    known_by_hour: dict[int, float] = {}
    for (_, h), v in sorted(rce.items()):
        known_by_hour[h] = v  # latest known day wins as fallback
    rce_slot = rce_slot or {}
    # Dynamic tariff (needs an aware `now`: the series is keyed by UTC hour). The
    # current hour's price — from the series, else the live all-in sensor — prices
    # the slots past the published prices; without it the tariff's flat price is used.
    dynamic_buy = dynamic_buy or {}
    dynamic_fallback = None
    same_hour: dict[int, float] = {}   # local clock hour → price on the latest known day
    if str(tariff or "").lower() == TariffType.DYNAMIC and tz is not None:
        hour_now = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
        dynamic_fallback = dynamic_buy.get(hour_now, dynamic_now)
        for key in sorted(dynamic_buy):
            same_hour[key.astimezone(tz).hour] = dynamic_buy[key]  # later day (and DST repeat) wins
    dynamic = dynamic_fallback is not None or bool(same_hour)

    def dynamic_estimate(hour: int) -> float:
        if hour in same_hour:
            return same_hour[hour]
        return same_hour[min(same_hour, key=lambda h: (min(abs(h - hour), 24 - abs(h - hour)), h))]

    def local(t_utc: datetime) -> datetime:
        return t_utc.astimezone(tz).replace(tzinfo=None) if tz else t_utc

    # first boundary after now on the slot grid (:00/:30 …)
    minute_floor = (now.minute // slot_minutes) * slot_minutes
    boundary = now.replace(minute=minute_floor, second=0, microsecond=0) + timedelta(minutes=slot_minutes)
    start_utc = now.astimezone(timezone.utc) if tz else now
    first_end_utc = boundary.astimezone(timezone.utc) if tz else boundary
    end_utc = start_utc + timedelta(hours=horizon_h)
    step = timedelta(minutes=slot_minutes)

    out: list[HourInput] = []
    t = start_utc
    slot_end = first_end_utc
    while t < end_utc:
        # Every pass moves t forward: the first slot ends on the grid boundary
        # (strictly after now), the next ones are one step long. A stub shorter
        # than ~1 min is skipped without being appended, so the slot end must
        # not depend on `out` — that looped forever in the last 72 s before
        # :00/:30 and froze the event loop.
        duration = (slot_end - t).total_seconds() / 3600
        if duration <= 0.02:
            t, slot_end = slot_end, slot_end + step
            continue
        lt = local(t)
        if dynamic:
            price = dynamic_buy.get(t.replace(minute=0, second=0, microsecond=0))
            if price is not None:
                zone, buy = ZONE_DYNAMIC, price
            elif same_hour:
                zone, buy = ZONE_DYNAMIC_EST, dynamic_estimate(lt.hour)
            else:
                zone, buy = ZONE_DYNAMIC_NOW, dynamic_fallback
        else:
            zone, buy = buy_price(lt, tariff, provider)
        rce_mwh = rce_slot.get(
            (lt.date(), lt.hour, lt.minute // slot_minutes) if slot_minutes < 60 else (None, None, None),
            rce.get((lt.date(), lt.hour), known_by_hour.get(lt.hour, 400.0)),
        )
        sell = max(rce_mwh, 0.0) / 1000 * RCE_PROSUMER_COEFFICIENT
        if dynamic_sell:
            seller = dynamic_sell.get(t.replace(minute=0, second=0, microsecond=0)) if tz else None
            if seller is not None:
                sell = max(seller, 0.0)
        if pv_hourly_kwh is not None and (lt.date(), lt.hour) in pv_hourly_kwh:
            hourly_pv = pv_hourly_kwh[(lt.date(), lt.hour)]
        else:
            hourly_pv = pv_today.get(lt.hour, 0.0) if lt.date() == today else pv_later.get(lt.hour, 0.0)
        pv = hourly_pv * duration
        load_kw = load_kw_at(lt) if load_kw_at else None
        if load_kw is None:
            load_kw = load_profile_kw[lt.hour % 24]
        load = max(load_kw, 0.0) * duration
        out.append(HourInput(lt, duration, buy, sell, load, pv, zone))
        t, slot_end = slot_end, slot_end + step

    if dynamic:
        return out  # no tariff peaks — every slot carries its own market price
    # Tariff peaks: any slot pricier than the cheapest tariff slot of that day
    cheapest: dict[date, float] = {}
    for h in out:
        d = h.start.date()
        cheapest[d] = min(cheapest.get(d, h.buy), h.buy)
    for h in out:
        h.no_import = h.buy > cheapest[h.start.date()] + 0.01
    return out


# ─────────────────────────────────────────────────────────────────────────────
#  Optimisation
# ─────────────────────────────────────────────────────────────────────────────

def _flows(delta: float, d: float, p: ArbitrageParams) -> tuple[float, float, float]:
    """(import kWh, export kWh, discharged kWh) for a stored-energy change."""
    surplus = max(-d, 0.0)
    deficit = max(d, 0.0)
    if delta >= 0:
        bat_in = delta / p.eff_charge
        from_pv = min(surplus, bat_in)
        from_grid = bat_in - from_pv
        return deficit + from_grid, surplus - from_pv, 0.0
    out = -delta * p.eff_discharge
    to_home = min(out, deficit)
    return deficit - to_home, surplus + out - to_home, -delta


def optimize(soc_pct: float, inputs: list[HourInput], p: ArbitrageParams) -> ArbitragePlan:
    """Dynamic programming over stored energy (step_kwh grid)."""
    plan = ArbitragePlan()
    if not inputs:
        plan.note = "Brak danych wejściowych"
        return plan
    cap = p.capacity_kwh
    step = p.step_kwh
    e0 = min(max(soc_pct, 0.0), 100.0) / 100 * cap
    e_res = p.reserve_soc / 100 * cap
    e_peak = min(p.peak_floor_soc, p.reserve_soc) / 100 * cap
    e_max = p.max_soc / 100 * cap
    lo = min(e0, e_peak)
    levels = [lo + i * step for i in range(int((e_max - lo) / step) + 1)]
    if levels[-1] < e_max - 1e-6:
        levels.append(e_max)
    # Start state: nearest level to current energy
    start = min(range(len(levels)), key=lambda i: abs(levels[i] - e0))
    n = len(inputs)
    cycle_cost = p.wear_cost + p.min_profit
    # Energy left at the end is worth at least avoiding a cheap import later
    terminal_value = max(0.0, min(h.buy for h in inputs[-12:]) * p.eff_discharge - cycle_cost)

    # Peak slots after the current one: plan for a higher load than the profile,
    # so the battery is sold in a peak only when the surplus is sure
    # Peak hours left after each slot (until the block of no-import slots ends)
    n_in = len(inputs)
    rest_after = [0.0] * n_in
    for t in range(n_in - 2, -1, -1):
        rest_after[t] = (inputs[t + 1].duration + rest_after[t + 1]) if inputs[t + 1].no_import else 0.0
    endgame = max(p.peak_endgame_h, 1e-6)

    def fade(t: int) -> float:
        """1 far from the peak's end → 0 at its end (slot t's start)."""
        return min(1.0, (rest_after[t] + inputs[t].duration) / endgame)

    deficits = [
        h.load_kwh * (1 + (p.peak_load_margin - 1) * fade(t) if h.no_import and t > 0 else 1.0) - h.pv_kwh
        for t, h in enumerate(inputs)
    ]
    # Greedy peak slots: no pricier slot follows before cheap energy is back,
    # so the battery covers the whole house now (no rationing at a fixed power —
    # at one price the order of imports doesn't matter, but unused energy does)
    greedy = [False] * n
    for t, h in enumerate(inputs):
        if not h.no_import:
            continue
        pricier_later = False
        for later in inputs[t + 1:]:
            if not later.no_import:
                break
            if later.buy > h.buy + 0.01:
                pricier_later = True
                break
        greedy[t] = not pricier_later

    # Energy the battery must still hold after slot t for the rest of its peak
    # block (house deficit until the peak ends). Selling in a peak never leaves
    # less than that plus a buffer — 2026-10-01 it sold at 18–19 (RCE 1.14) and
    # the empty battery bought at 20:00 for the same 1.40 zł, distribution unpaid.
    need_after = [0.0] * n
    running = 0.0
    for t in range(n - 1, -1, -1):
        if inputs[t].no_import:
            need_after[t] = running
            running += max(deficits[t], 0.0) / p.eff_discharge
        else:
            running = 0.0

    # Days with one buy price all day (G13 weekends and holidays): the reserve kept for a
    # later tariff peak protects nothing — the battery may go down to its floor (owner's
    # rule, 2026-10-03: on a sunny Saturday morning empty it, selling at the morning RCE,
    # and let the PV refill it)
    peak_days = {h.start.date() for h in inputs if h.no_import}
    flat_day = [h.start.date() not in peak_days for h in inputs]

    # Daylight: the grid may charge the battery only to have it full when that day's
    # peak starts, and only the part the sun won't deliver before it. stored_until[t] =
    # the PV surplus the battery can still take after slot t until the peak starts.
    # No peak later that day (weekend, after the evening peak) → never from the grid.
    pv_first = p.daylight_pv_first > 0
    peak_ahead = [False] * n
    stored_until = [0.0] * n
    nxt_peak = False
    acc = 0.0
    for t in range(n - 1, -1, -1):
        h = inputs[t]
        if t + 1 < n and inputs[t + 1].start.date() != h.start.date():
            nxt_peak, acc = False, 0.0
        if h.no_import:
            nxt_peak, acc = True, 0.0
            continue
        peak_ahead[t] = nxt_peak
        stored_until[t] = acc
        acc += min(max(-deficits[t], 0.0) * p.eff_charge, p.charge_kw * h.duration * p.eff_charge)

    def grid_cap(t: int) -> float | None:
        """Highest level a grid-assisted charge may reach in slot t (None = no limit)."""
        h = inputs[t]
        if h.no_import:
            return -INF
        if not (pv_first and h.daylight):
            return None
        if not peak_ahead[t]:
            return -INF
        return e_max - stored_until[t]

    INF = float("inf")
    # Hourly net-billing: the meter nets import and export within each clock hour, so
    # charging from the grid and selling from the battery in the same hour only cycles
    # the battery (the export is netted at the buy price, not paid at RCE — 2026-10-17
    # plan: grid charge 19:00–19:30, sell 19:30–20:00). Mode entering a slot: 0 nothing
    # yet this hour, 1 the grid charged the battery, 2 the battery sold to the grid.
    hour_key = [(h.start.date(), h.start.hour) for h in inputs]
    new_hour = [t == 0 or hour_key[t] != hour_key[t - 1] for t in range(n)]
    MODES = (0, 1, 2)
    value = [[[INF] * 3 for _ in levels] for _ in range(n + 1)]
    choice = [[[(-1, 0)] * 3 for _ in levels] for _ in range(n)]
    for i, e in enumerate(levels):
        for m in MODES:
            value[n][i][m] = -terminal_value * max(e - e_res, 0.0)

    for t in range(n - 1, -1, -1):
        h = inputs[t]
        d = deficits[t]
        floor = e_peak if h.no_import or flat_day[t] else e_res
        cap_grid = grid_cap(t)
        penalty = p.peak_import_penalty if h.no_import else 0.0
        # time buffer: plan slower than the inverter really charges
        max_up = p.charge_kw * p.charge_margin * h.duration * p.eff_charge
        max_dn = p.discharge_kw * h.duration
        next_new_hour = t + 1 >= n or new_hour[t + 1]
        # Only the levels the inverter can reach in this slot — with all of them the time
        # grows with the square of the capacity (200 kWh: a minute on a Raspberry Pi)
        reach_dn, reach_up = int(max_dn / step) + 1, int(max_up / step) + 1
        for i, e in enumerate(levels):
            reachable = range(max(0, i - reach_dn), min(len(levels), i + reach_up + 1))
            for m in (MODES if not new_hour[t] else (0,)):
                best = INF
                best_c = (i, 0)
                for j in reachable:
                    e2 = levels[j]
                    delta = e2 - e
                    if delta > max_up + 1e-9 or -delta > max_dn + 1e-9:
                        continue
                    if delta < 0 and e2 < floor - 1e-9:
                        continue  # never discharge below the reserve (5 % in peaks)
                    if (
                        cap_grid is not None and delta > 1e-9
                        and delta / p.eff_charge - max(-d, 0.0) > 1e-6 and e2 > cap_grid + 1e-6
                    ):
                        continue  # peak, or more than the sun's shortfall before the peak: PV only
                    if (
                        h.no_import and delta < 0
                        and -delta * p.eff_discharge - max(d, 0.0) > 1e-6
                        and e2 < e_peak + need_after[t] + p.peak_sell_buffer_kwh * min(1.0, rest_after[t] / endgame) - 1e-9
                    ):
                        continue  # selling now would leave too little for the rest of the peak
                    grid_charge = delta > 1e-9 and delta / p.eff_charge - max(-d, 0.0) > 1e-6
                    battery_sell = delta < -1e-9 and -delta * p.eff_discharge - max(d, 0.0) > 1e-6
                    if (grid_charge and m == 2) or (battery_sell and m == 1):
                        continue  # same clock hour: the meter would net it away
                    imp, exp, dis = _flows(delta, d, p)
                    if (
                        cap_grid is not None and cap_grid > -INF and exp > 1e-6
                        and e2 + stored_until[t] < e_max - step / 2 and delta + step <= max_up + 1e-9
                    ):
                        continue  # before the peak the sun fills the battery first — no PV export
                        # while it would then come up short (and the grid would top it up)
                    m2 = 1 if grid_charge else 2 if battery_sell else m
                    m_next = 0 if next_new_hour else m2
                    cost = imp * (h.buy + penalty) - exp * h.sell + dis * cycle_cost + value[t + 1][j][m_next]
                    if delta > 0:
                        # tie-break: same price → charge as late as possible (battery not
                        # sitting full for hours)
                        cost += 1e-4 * (n - t) * delta
                    if cost < best - 1e-9:
                        best, best_c = cost, (j, m_next)
                value[t][i][m] = best
                choice[t][i][m] = best_c
            if new_hour[t]:
                for m in (1, 2):
                    value[t][i][m] = value[t][i][0]
                    choice[t][i][m] = choice[t][i][0]

    # Baseline: battery idle whole horizon
    plan.baseline_cost = sum(max(h.load_kwh - h.pv_kwh, 0) * h.buy - max(h.pv_kwh - h.load_kwh, 0) * h.sell for h in inputs)

    pv_only_slot = [grid_cap(t) == -INF for t in range(n)]
    i = start
    mode = 0
    total = 0.0
    for t, h in enumerate(inputs):
        j, mode_next = choice[t][i][mode]
        e, e2 = levels[i], levels[j]
        delta = e2 - e
        d = deficits[t]
        imp, exp, _dis = _flows(delta, d, p)
        cost = imp * h.buy - exp * h.sell
        total += cost
        action, power = classify(
            delta, d, h.duration, p, sell=h.sell, greedy=greedy[t], room=e2 < e_max - step / 2,
            no_import=pv_only_slot[t],
        )
        plan.hours.append(HourPlan(
            start=h.start.strftime("%Y-%m-%d %H:%M"),
            zone=h.zone,
            buy=round(h.buy, 3),
            sell=round(h.sell, 3),
            action=action,
            soc_start=round(e / cap * 100, 1),
            soc_end=round(e2 / cap * 100, 1),
            battery_kwh=round(delta, 2),
            grid_import=round(imp, 2),
            grid_export=round(exp, 2),
            cost=round(cost, 2),
            power_w=power,
            no_import=h.no_import,
            no_grid_charge=pv_only_slot[t],
            export_w=int(round(exp / h.duration * 1000)) if action == ACT_DISCHARGE else 0,
        ))
        i = j
        mode = mode_next
    plan.total_cost = total
    _summarise(plan, inputs, p)
    return plan


def mark_daylight(inputs: list[HourInput], sunrise_h: float, sunset_h: float) -> None:
    """Flag the slots between sunrise and sunset (the PV-first rule applies to them)."""
    for h in inputs:
        hour = h.start.hour + h.start.minute / 60
        h.daylight = sunrise_h <= hour + h.duration and hour < sunset_h


def _summarise(plan: ArbitragePlan, inputs: list[HourInput], p: ArbitrageParams) -> None:
    """Charge start, next peak and whether the battery lasts through it."""
    for h in plan.hours:
        if h.action == ACT_CHARGE_GRID:
            plan.charge_start = h.start[11:16] if h.start[:10] == plan.hours[0].start[:10] else h.start[5:16]
            break
    # next peak block
    idx = [i for i, h in enumerate(inputs) if h.no_import]
    if not idx:
        return
    first = idx[0]
    last = first
    while last + 1 < len(inputs) and inputs[last + 1].no_import:
        last += 1
    end_t = inputs[last].start + timedelta(hours=inputs[last].duration)
    plan.next_peak = f"{inputs[first].start.strftime('%H:%M')}–{end_t.strftime('%H:%M')}"
    floor_pct = min(p.peak_floor_soc, p.reserve_soc) + 1
    for i in range(first, last + 1):
        # battery empty (at its peak floor) — not a short spike above its max power
        if plan.hours[i].grid_import > 0.05 and plan.hours[i].soc_end <= floor_pct:
            plan.battery_until = plan.hours[i].start[11:16]
            break


def classify(
    delta: float, d: float, duration: float, p: ArbitrageParams, sell: float | None = None,
    greedy: bool = False, room: bool = False, no_import: bool = False,
) -> tuple[str, int]:
    """Map a planned stored-energy change to an inverter action (+ power W).

    Forced discharge (EMS discharge at a fixed power) only when exporting pays:
    with real PV above the forecast a fixed discharge power goes straight to
    the grid, so at a sell price below wear + minimum profit the battery just
    follows the house (general mode) instead.

    greedy — a tariff peak with no pricier slot ahead: the battery covers the
    whole house (general mode) unless the plan also exports from it; a fixed
    discharge power below the house load would buy the rest at the peak price.

    room — the battery is not full after this slot. A PV surplus the plan does
    NOT store (it charges later, at a cheaper RCE) is exported with charging
    blocked; general mode would let the GoodWe charge from PV anyway.
    """
    eps = 0.05 * duration
    if greedy and delta <= eps and d > eps:
        out = max(-delta, 0.0) * p.eff_discharge
        # sell only a real surplus (≥ 0.2 kW on average) — less stays in general mode
        if out - d > max(eps, 0.2 * duration) and (sell is None or sell >= p.wear_cost + p.min_profit):
            return ACT_DISCHARGE, max(int(round(out / duration * 1000 / 100) * 100), 300)
        return ACT_HOME, 0
    if delta > eps and no_import:
        return ACT_PV_CHARGE, 0  # tariff peak: the battery may only take PV, never the grid
    if delta > eps:
        bat_in = delta / p.eff_charge
        from_grid = bat_in - min(max(-d, 0.0), bat_in)
        power = int(round(bat_in / duration * 1000 / 100) * 100)
        # ignore tiny grid top-ups (PV surplus will do) — avoids flapping modes
        return (ACT_CHARGE_GRID, max(power, 300)) if from_grid > 0.3 * duration else (ACT_PV_CHARGE, 0)
    if delta < -eps:
        out = -delta * p.eff_discharge
        power = int(round(out / duration * 1000 / 100) * 100)
        deficit = max(d, 0.0)
        export_pays = sell is None or sell >= p.wear_cost + p.min_profit
        if out - deficit > eps and export_pays:
            return ACT_DISCHARGE, max(power, 300)        # exporting
        if not export_pays:
            return ACT_HOME, 0                           # export worthless → only cover the house
        if out >= 0.8 * deficit:
            return ACT_HOME, 0                           # battery follows the house
        return ACT_DISCHARGE, max(power, 300)            # partial: fixed battery power
    if d > eps:
        return ACT_HOLD, 0
    if room and d < -eps:
        return ACT_PV_EXPORT, 0
    return ACT_PV_CHARGE, 0


def season_hint(month: int) -> str:
    return "zima" if month in WINTER_MONTHS else "lato"
