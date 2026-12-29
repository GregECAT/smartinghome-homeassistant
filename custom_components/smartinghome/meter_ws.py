# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""WebSocket API of the "Energia i koszty" panel.

Reads hourly statistics of a utility meter (TAURON eLicznik via Tauron
AMIplus, or any cumulative kWh sensor with long-term statistics), splits
them into tariff zones and prices them with meter_tariffs.

An independent meter (Shelly EM / 3EM / Pro 3EM, Eastron SDM over Modbus, any
HA meter — meter_device) adds export and balance, phases, tg φ. Read only:
nothing here writes to the meter or to an inverter.
"""
from __future__ import annotations

import statistics as pystats
from calendar import monthrange
from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from . import meter_device as md
from . import meter_house as mh
from . import meter_tariffs as mt
from .const import DOMAIN, has_battery
from .unsigned_meter import UNSIGNED

SETTINGS_KEY = "meter"
DEFAULT_METER_SETTINGS: dict[str, Any] = {
    **md.METER_DEFAULTS,
    "site_kind": "business",
    "tariff": "C13",
    "contract_kw": None,
    "prices": {},
    "energy_stat": "",
    "power_entity": "",
    "pf_entity": "",
    "baseload_alert_w": 150,
    # PV production counter; "" — the solar sources of Home Assistant's Energy dashboard
    "pv_stat": "",
    # Energy price: "tariff" (zone prices below) or "pstryk" (hourly Pstryk price —
    # distribution, fees and zones still from the tariff unless the price includes them)
    "energy_price": "tariff",
    "pstryk_includes_distribution": True,  # live prices 1.07–2.29 zł gross (pstryk.py)
    # Pstryk's own monthly fee (netto zł) — replaces the seller's "handlowa" in the
    # tariff-vs-Pstryk comparison; None/0 when the contract has none
    "pstryk_monthly_fee": None,
    # Read the Pstryk meter over the Pstryk API (pstryk_meter.py) — only on the HA of
    # the site whose meter Pstryk installed
    "pstryk_meter": False,
}
MAX_HOURLY_KWH = 500.0  # guards counter resets / gaps


@callback
def async_register(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_meter_tariffs)
    websocket_api.async_register_command(hass, ws_meter_sources)
    websocket_api.async_register_command(hass, ws_meter_summary)
    websocket_api.async_register_command(hass, ws_meter_detect)
    websocket_api.async_register_command(hass, ws_pstryk_meter)
    from .pstryk_ha import async_register as _register_pstryk
    _register_pstryk(hass)


def meter_settings(settings: dict[str, Any], assumed: dict[str, Any] | None = None) -> dict[str, Any]:
    """Settings "meter" over the defaults; assumed — a better start for this site, used only until something is saved."""
    stored = settings.get(SETTINGS_KEY)
    out = {**DEFAULT_METER_SETTINGS, **(stored if isinstance(stored, dict) else assumed or {})}
    for key in md.LIST_ROLES:
        value = out.get(key)
        out[key] = [str(v) for v in value if v] if isinstance(value, list) else []
    return out


@websocket_api.websocket_command({vol.Required("type"): "smartinghome/meter/tariffs"})
@callback
def ws_meter_tariffs(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    connection.send_result(msg["id"], {
        "tariffs": mt.catalog(),
        "zone_labels": mt.ZONE_LABELS,
        "fixed_labels": mt.FIXED_LABELS,
        "vat": mt.VAT,
        "per_kwh_fees": mt.PER_KWH_FEES_NETTO,
    })


_NOT_CONSUMPTION = ("export", "generation", "production", "feed_in", "feedin", "return",
                    "_pv", "pv_", "solar", "battery", "discharge", "charge")
_CONSUMPTION_HINTS = ("consumption", "import", "pobor", "pobór", "zuzycie", "zużycie")


def _is_consumption_candidate(sid: str, name: str) -> bool:
    if sid.startswith("sensor.smarting_home"):
        return False  # our own counters come from the inverter sensor map
    text = f"{sid} {name}".lower()
    return not any(word in text for word in _NOT_CONSUMPTION)


_AGGREGATES = ("daily", "monthly", "yearly", "annual", "12_months", "configurable",
               "today", "this_month", "this_year")


def _auto_pick(item: dict[str, str]) -> bool:
    """Safe enough to pick without asking: a utility meter or an import counter.

    Period aggregates (e.g. Tauron AMIplus "daily energy consumption") are
    excluded: eLicznik fills them once a day, so a whole day would land in a
    single hour and the zone split would be wrong. Its hourly external
    statistics (tauron_amiplus:…_consumption) are the right source.
    """
    text = f"{item['id']} {item['name']}".lower().replace(" ", "_")
    if any(word in text for word in _AGGREGATES):
        return False
    return any(hint in text for hint in _CONSUMPTION_HINTS)


async def _statistic_ids(hass: HomeAssistant) -> list[dict[str, Any]]:
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import list_statistic_ids

    return await get_instance(hass).async_add_executor_job(list_statistic_ids, hass)


def _unit(row: dict[str, Any]) -> str:
    return row.get("statistics_unit_of_measurement") or row.get("unit_of_measurement") or ""


def _sum_statistics(rows: list[dict[str, Any]], units: tuple[str, ...]) -> list[dict[str, str]]:
    """Cumulative statistics (has_sum) in the given units: id, name, unit."""
    return [
        {"id": r["statistic_id"], "name": r.get("name") or r["statistic_id"], "unit": _unit(r)}
        for r in rows if r.get("has_sum") and _unit(r) in units
    ]


_ENERGY_UNITS = ("kWh", "Wh", "MWh")
_REACTIVE_ENERGY_UNITS = ("kvarh", "varh", "kVArh", "VArh")


def _consumption_candidates(all_energy: list[dict[str, str]]) -> list[dict[str, str]]:
    """Cumulative kWh consumption statistics usable as a meter, utility meters first."""
    out = [item for item in all_energy if _is_consumption_candidate(item["id"], item["name"])]

    def rank(item: dict[str, str]) -> tuple[int, str]:
        # Hourly-balanced consumption is what the invoice bills (net-billing
        # prosumers: raw meter import is much higher). Without PV both are equal.
        sid = item["id"]
        if ":" in sid and sid.endswith("_balanced_consumption"):
            return (0, sid)
        if ":" in sid and sid.endswith("_consumption"):
            return (1, sid)
        if _auto_pick(item):
            return (2, sid)
        return (3, sid)

    return sorted(out, key=rank)


def _sources_payload(rows: list[dict[str, Any]]) -> dict[str, Any]:
    energy_all = _sum_statistics(rows, _ENERGY_UNITS)
    return {
        "energy": _consumption_candidates(energy_all),
        "energy_all": sorted(energy_all, key=lambda x: x["id"]),
        "reactive_stats": sorted(_sum_statistics(rows, _REACTIVE_ENERGY_UNITS), key=lambda x: x["id"]),
    }


@websocket_api.websocket_command({vol.Required("type"): "smartinghome/meter/sources"})
@websocket_api.async_response
async def ws_meter_sources(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    connection.send_result(msg["id"], _sources_payload(await _statistic_ids(hass)))


# Integrations whose entities the "Wykryj licznik" button looks at
DETECT_PLATFORMS = ("shelly", "modbus", "tuya")


@websocket_api.websocket_command({vol.Required("type"): "smartinghome/meter/detect"})
@callback
def ws_meter_detect(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """Meter proposals from the entity registry — shown for approval, never applied here."""
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    ents, devs = er.async_get(hass), dr.async_get(hass)
    rows = []
    for e in ents.entities.values():
        if e.domain != "sensor" or e.platform not in DETECT_PLATFORMS:
            continue
        dev = devs.async_get(e.device_id) if e.device_id else None
        st = hass.states.get(e.entity_id)
        attrs = st.attributes if st else {}
        rows.append({
            "entity_id": e.entity_id,
            "platform": e.platform,
            "device_id": e.device_id or "",
            "device_name": (dev.name_by_user or dev.name) if dev else "",
            "unique_id": e.unique_id or "",
            "original_name": e.original_name or e.name or attrs.get("friendly_name") or "",
            "translation_key": e.translation_key or "",
            "unit": e.unit_of_measurement or attrs.get("unit_of_measurement") or "",
            "device_class": e.device_class or e.original_device_class or attrs.get("device_class") or "",
            "state_class": (e.capabilities or {}).get("state_class") or attrs.get("state_class") or "",
            "disabled": e.disabled_by is not None,
        })
    connection.send_result(msg["id"], {
        "proposals": md.propose_mapping(rows),
        "scanned": len(rows),
        "platforms": list(DETECT_PLATFORMS),
    })


def _hours_from_rows(rows: list[dict[str, Any]], unit: str) -> list[tuple[datetime, float]]:
    from homeassistant.util import dt as dt_util

    scale = {"Wh": 0.001, "MWh": 1000.0}.get(unit, 1.0)
    out = []
    for row in rows:
        change, start = row.get("change"), row.get("start")
        if change is None or start is None:
            continue
        kwh = float(change) * scale
        if not 0 <= kwh < MAX_HOURLY_KWH:
            continue
        ts = dt_util.utc_from_timestamp(start) if isinstance(start, (int, float)) else start
        out.append((dt_util.as_local(ts).replace(tzinfo=None), kwh))
    return out


def summarize(
    hours: list[tuple[datetime, float]], cfg: dict[str, Any], now: datetime,
    energy_price: dict[datetime, float] | None = None,
    pump_hours: dict[datetime, float] | None = None,
) -> dict[str, Any]:
    """Everything the panel shows, from (local naive hour start, kWh) pairs.

    energy_price — hourly netto energy prices {local naive hour: zł/kWh} when the
    meter settings price energy from Pstryk (cfg energy_price == "pstryk").
    pump_hours — hourly kWh of a heat pump (None — there is none): its winter nights are not a
    constant load and must not be multiplied by a year.
    """
    tariff = mt.resolve(cfg.get("tariff", "C13"), cfg.get("prices"))
    dynamic = cfg.get("energy_price") == "pstryk"
    incl_dist = dynamic and cfg.get("pstryk_includes_distribution", True) is not False
    if dynamic:
        energy_price = energy_price or {}
        # The energy price comes from Pstryk; only distribution needs the invoice
        # (C11 has no default distribution) — unless Pstryk's price includes it
        o = cfg.get("prices") or {}
        tariff["needs_input"] = bool(mt.METER_TARIFFS.get(tariff["id"], {}).get("needs_input")) and not incl_dist \
            and not any((mt._num(v) or 0) > 0 for v in (o.get("dist") or {}).values())

    def cost(rows: list[tuple[datetime, float]]) -> dict[str, Any]:
        return mt.cost_hours(tariff, rows, energy_price if dynamic else None, incl_dist)
    contract_kw = mt._num(cfg.get("contract_kw"))
    fixed = mt.monthly_fixed(tariff, contract_kw)
    fixed_total = round(sum(fixed.values()), 2)

    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prev_start = (month_start - timedelta(days=1)).replace(day=1)
    days_in_month = monthrange(now.year, now.month)[1]

    cur = [(t, k) for t, k in hours if t >= month_start]
    prev = [(t, k) for t, k in hours if prev_start <= t < month_start]
    data_until = max((t for t, _ in hours), default=None)

    def month_block(rows: list[tuple[datetime, float]], full_days: int, fixed: float) -> dict[str, Any]:
        c = cost(rows)
        days = len({t.date() for t, _ in rows})
        return {**c, "days_with_data": days, "days": full_days,
                "fixed": round(fixed, 2), "total": round(c["variable"] + fixed, 2)}

    # Month to date carries the fixed fees of the days elapsed, not the whole month
    current = month_block(cur, days_in_month, fixed_total * now.day / days_in_month)
    current["fixed_month"] = fixed_total
    # Forecast: average hour so far (keeps the zone mix) × hours in month.
    # Counted in hours — eLicznik data ends mid-day, a partial day is not a day.
    # Needs 3 days of data; one night alone would say nothing about the month.
    if len(cur) >= 72:
        f = days_in_month * 24 / len(cur)
        current["forecast_kwh"] = round(current["kwh"] * f, 1)
        current["forecast_variable"] = round(current["variable"] * f, 2)
        current["forecast_total"] = round(current["variable"] * f + fixed_total, 2)
    prev_days = monthrange(prev_start.year, prev_start.month)[1]
    prev_with_data = len({t.date() for t, _ in prev})
    # A month the meter covers only partly (new eLicznik account) carries the fixed
    # fees of the days with data — a full month of fees on one day of kWh misleads
    prev_complete = prev_with_data >= prev_days - 1
    previous = month_block(prev, prev_days,
                           fixed_total if prev_complete else fixed_total * prev_with_data / prev_days)
    previous["complete"] = prev_complete
    previous["fixed_month"] = fixed_total

    # Daily series (last 31 days with zone split)
    by_day: dict[str, list[tuple[datetime, float]]] = {}
    for t, k in hours:
        if t >= now - timedelta(days=31):
            by_day.setdefault(t.date().isoformat(), []).append((t, k))
    daily = []
    for day in sorted(by_day):
        c = cost(by_day[day])
        d = datetime.fromisoformat(day).date()
        # hours < 23: the day eLicznik has not finished yet (23/25 h on DST days)
        daily.append({"date": day, "free": mt.is_free_day(d), "kwh": c["kwh"],
                      "hours": len(by_day[day]),
                      "variable": c["variable"],
                      "zones": {z: v["kwh"] for z, v in c["zones"].items()}})

    # Baseload: median of night hours 1–4 over the last 14 days with data
    recent = [(t, k) for t, k in hours if data_until and t >= data_until - timedelta(days=14)]
    night_rows = [(t, k) for t, k in recent if 1 <= t.hour < 5]
    night = [k for _, k in night_rows]
    baseload_w = round(pystats.median(night) * 1000) if night else None
    with_pump = None
    if pump_hours is not None and baseload_w is not None:
        rest = mh.night_without_pump(night_rows, pump_hours)
        with_pump = "included" if rest is None else "excluded"
        baseload_w = baseload_w if rest is None else rest
    free_avg = [k for t, k in recent if mt.is_free_day(t.date())]
    work_hours = [k for t, k in recent if not mt.is_free_day(t.date()) and 8 <= t.hour < 16]

    # Average profile per hour of day (last 28 days): working vs free days
    prof_rows = [(t, k) for t, k in hours if data_until and t >= data_until - timedelta(days=28)]
    profile: dict[str, list[float | None]] = {}
    for label, pick in (("work", False), ("free", True)):
        buckets: list[list[float]] = [[] for _ in range(24)]
        for t, k in prof_rows:
            if mt.is_free_day(t.date()) == pick:
                buckets[t.hour].append(k)
        profile[label] = [round(sum(b) / len(b), 3) if b else None for b in buckets]

    def peak_of(rows: list[tuple[datetime, float]]) -> dict[str, Any] | None:
        if not rows:
            return None
        t, k = max(rows, key=lambda r: r[1])
        return {"kw": round(k, 2), "at": t.isoformat(timespec="minutes")}

    # Zone of each hour on a working day this month (chart background)
    workday = next(
        (month_start + timedelta(days=i) for i in range(days_in_month)
         if not mt.is_free_day((month_start + timedelta(days=i)).date())),
        month_start,
    )
    zone_by_hour = [mt.zone_at(tariff["id"], workday.replace(hour=h)) for h in range(24)]

    baseload_year_kwh = round(baseload_w * 8.76, 0) if baseload_w is not None and with_pump != "included" else None
    off_price = sum(mt.variable_price(tariff, "off_peak" if "off_peak" in tariff["zones"] else "flat"))
    if dynamic and energy_price:
        recent_prices = [p for t, p in energy_price.items() if data_until and t >= data_until - timedelta(days=14)]
        if recent_prices:
            off_price = sum(recent_prices) / len(recent_prices) + (
                0.0 if incl_dist else sum(mt.variable_price(tariff, "off_peak" if "off_peak" in tariff["zones"] else "flat")[1:]))
    return {
        "energy_price": {
            "source": "pstryk" if dynamic else "tariff",
            "includes_distribution": incl_dist,
            "hours": len(energy_price or {}) if dynamic else 0,
        },
        "tariff": tariff,
        "contract_kw": contract_kw,
        "fixed_breakdown": fixed,
        "fixed_total": fixed_total,
        "current_month": current,
        "previous_month": previous,
        "daily": daily,
        "profile": profile,
        "zone_by_hour": zone_by_hour,
        "baseload": {
            "w": baseload_w,
            "heat_pump": with_pump,
            "year_kwh": baseload_year_kwh,
            "year_cost": round(baseload_year_kwh * off_price, 0) if baseload_year_kwh else None,
            "free_day_avg_w": round(sum(free_avg) / len(free_avg) * 1000) if free_avg else None,
            "work_hours_avg_w": round(sum(work_hours) / len(work_hours) * 1000) if work_hours else None,
        },
        "peak": {"current_month": peak_of(cur), "previous_month": peak_of(prev)},
        "data_until": data_until.isoformat(timespec="minutes") if data_until else None,
        # Hours with any consumption — a meter that has only reported zeros so
        # far (new eLicznik account) counts as "no data yet"
        "hours_count": sum(1 for _, k in hours if k > 0),
    }


def get_pump(hass: HomeAssistant) -> Any:
    """The heat pump's manager (heat_pump_ha.py) — read here directly, that module imports this one."""
    return hass.data.get(DOMAIN, {}).get("_heat_pump")


def _site(hass: HomeAssistant) -> tuple[dict[str, Any], bool, bool]:
    """(config entry data, the grid connection is measured, there is a battery) of this installation."""
    entries = hass.config_entries.async_entries(DOMAIN)
    entry = dict(entries[0].data) if entries else {}
    metered = True
    for data in hass.data.get(DOMAIN, {}).values():
        coord = data.get("coordinator") if isinstance(data, dict) else None
        values = getattr(coord, "data", None)
        if isinstance(values, dict) and values.get("grid_metered") is False:
            metered = False
    return entry, metered, has_battery(entry)


async def _dashboard(hass: HomeAssistant) -> tuple[list[str], list[str], bool]:
    """(PV production, energy sent to the grid, there is a battery) from Home Assistant's Energy dashboard."""
    try:
        from homeassistant.components.energy.data import async_get_manager

        sources = ((await async_get_manager(hass)).data or {}).get("energy_sources") or []
    except Exception:  # noqa: BLE001 — the dashboard may not be set up
        return [], [], False
    solar = [x["stat_energy_from"] for x in sources if x.get("type") == "solar" and x.get("stat_energy_from")]
    export = [x["stat_energy_to"] for x in sources if x.get("type") == "grid" and x.get("stat_energy_to")]
    return solar, export, any(x.get("type") == "battery" for x in sources)


@websocket_api.websocket_command({vol.Required("type"): "smartinghome/meter/summary"})
@websocket_api.async_response
async def ws_meter_summary(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import statistics_during_period
    from homeassistant.util import dt as dt_util

    from .settings_io import read_async

    settings = await read_async(hass)
    entry, metered, battery = _site(hass)
    cfg = meter_settings(settings, mh.site_defaults(entry))
    assumed = not isinstance(settings.get(SETTINGS_KEY), dict)
    meta = await _statistic_ids(hass)
    payload = _sources_payload(meta)
    sources = payload["energy"]
    lists = {"sources": sources, "energy_all": payload["energy_all"], "reactive_stats": payload["reactive_stats"]}
    known = {x["id"]: x for x in payload["energy_all"]}
    units = {r["statistic_id"]: _unit(r) for r in meta}
    label = cfg.get("meter_device") or "Licznik"

    now = dt_util.now()
    start = (now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)).replace(day=1)
    start = min(start, now - timedelta(days=31))
    instance = get_instance(hass)

    async def changes(ids: set[str]) -> dict[str, list[dict[str, Any]]]:
        return await instance.async_add_executor_job(
            statistics_during_period, hass, dt_util.as_utc(start), None, ids, "hour", None, {"change"},
        )

    import_ids = cfg["import_stats"] or ([cfg["energy_stat"]] if cfg.get("energy_stat") else [])
    stat = _stat_source(import_ids, known, label)
    if stat is None and not import_ids:
        # Automatic: only an unambiguous consumption meter that moves, never a guess
        auto_ids = [s for s in sources if _auto_pick(s)]
        moving = await changes({s["id"] for s in auto_ids}) if auto_ids else {}
        auto = mh.pick_source(auto_ids, {i for i, rows in moving.items() if any((r.get("change") or 0) > 0 for r in rows)}, metered)
        stat = {**auto, "ids": [auto["id"]]} if auto else None
    if stat is None:
        connection.send_result(msg["id"], {"settings": cfg, "source": None, "assumed": assumed, **lists})
        return
    pv_ids, dashboard_export, dashboard_battery = await _dashboard(hass)
    export_ids = cfg["export_stats"] or ([cfg["export_stat"]] if cfg.get("export_stat") else dashboard_export if assumed else [])
    export_src = _stat_source(export_ids, known, label)
    react_id = cfg.get("reactive_energy_stat") or ""
    react_unit = next((x["unit"] for x in payload["reactive_stats"] if x["id"] == react_id), None)

    if cfg.get("pv_stat"):
        pv_ids = [cfg["pv_stat"]]
    pv_src = None if battery or dashboard_battery else _stat_source(pv_ids, known, "Fotowoltaika")
    change_ids = set(stat["ids"]) | set(pv_src["ids"] if pv_src else []) | set(export_src["ids"] if export_src else [])
    if react_unit:
        change_ids.add(react_id)
    stats = await changes(change_ids)

    def series(ids: list[str]) -> list[tuple[datetime, float]]:
        return md.sum_hours([_hours_from_rows(stats.get(i, []), known.get(i, {}).get("unit", "kWh")) for i in ids])

    imp = series(stat["ids"])
    exp = series(export_src["ids"]) if export_src else []
    pv = series(pv_src["ids"]) if pv_src else []
    pump = get_pump(hass)
    pump_days = pump.book.days if pump is not None and pump.enabled else None
    balanced = bool(exp) and cfg.get("balance_hourly", True) is not False
    cost_hours = md.balance_hours(imp, exp)[0] if balanced else imp
    now_naive = now.replace(tzinfo=None)
    from .pstryk_ha import resolve_entities

    energy_price = None
    pstryk_buy = resolve_entities(hass).get("buy")
    if cfg.get("energy_price") == "pstryk" or pstryk_buy:
        energy_price = await _pstryk_netto_prices(hass, dt_util.as_utc(start), dt_util.utcnow() + timedelta(days=2))
    dynamic = cfg.get("energy_price") == "pstryk"
    result = summarize(cost_hours, cfg, now_naive, energy_price if dynamic else None,
                       mh.pump_hours(pump_days) if pump_days is not None else None)
    if dynamic:
        result["energy_price"]["entity"] = pstryk_buy
    if pstryk_buy:
        # Informational comparison, whatever the cost basis (eLicznik lags a day, so the
        # compared hours trail; today / tomorrow prices come straight from the sensor)
        today = now_naive.replace(hour=0, minute=0, second=0, microsecond=0)
        upcoming = {t: p for t, p in (energy_price or {}).items() if t >= today}
        # Hours eLicznik has not sent yet come from the Pstryk meter (when it is read)
        cmp_hours = cost_hours
        pm = _pstryk_meter(hass)
        if pm is not None and cfg.get("pstryk_meter") and pm.hours:
            last = max((t for t, _ in cost_hours), default=None)
            extra = [(t, k) for t, k in pm.local_hours() if last is None or t > last]
            if extra:
                cmp_hours = [*cost_hours, *extra]
        result["pstryk_compare"] = compare_pstryk(cmp_hours, cfg, now_naive, energy_price, upcoming)
        if result["pstryk_compare"] is not None and cmp_hours is not cost_hours:
            result["pstryk_compare"]["meter_hours"] = len(cmp_hours) - len(cost_hours)
        cmp = result["pstryk_compare"]
        if cmp is not None and not cmp.get("needs_input") and pm is not None and cfg.get("pstryk_meter"):
            be = pm.breakeven(cfg)
            if be:
                # The monthly fees differ too (seller's trade fee vs the Pstryk fee): spread
                # over this month's kWh they move the threshold
                month_kwh = (cmp.get("month") or {}).get("kwh") or result["current_month"].get("forecast_kwh")
                fee_diff = (cmp.get("seller_fee") or 0.0) - (cmp.get("monthly_fee") or 0.0)
                be["fixed_adj"] = round(fee_diff / month_kwh, 4) if month_kwh else 0.0
                be["threshold_total"] = round(be["threshold"] + be["fixed_adj"], 4)
                cmp["breakeven"] = be
        if result["pstryk_compare"] is not None:
            result["pstryk_compare"]["entity"] = pstryk_buy
    result["cost_basis"] = "balanced" if balanced else "import"
    result["balance"] = mh.house_balance(imp, exp, pv, result["tariff"], now_naive)
    result["heat_pump"] = None
    if pump_days is not None and (brief := pump.brief()):
        days = {d: float(x.get("el") or 0.0) for d, x in pump_days.items()}
        # With a battery the house is not import + roof − export: the share stays unknown
        known_house = {} if battery or dashboard_battery else mh.house_days(imp, exp, pv)
        result["heat_pump"] = {**brief, "share": mh.pump_share(days, known_house)}
    if exp:
        by_day: dict[str, float] = {}
        for t, k in exp:
            key = t.date().isoformat()
            by_day[key] = by_day.get(key, 0.0) + k
        for row in result["daily"]:
            row["export_kwh"] = round(by_day.get(row["date"], 0.0), 3)

    # tg φ: kvarh counter, else hourly means of P and Q
    react_kvarh: list[tuple[datetime, float]] = []
    if react_unit:
        react_kvarh = _scaled_hours(stats.get(react_id, []), react_unit, "reactive_energy", "change")
    p_mean: list[tuple[datetime, float]] = []
    q_mean: list[tuple[datetime, float]] = []
    p_id, q_id = cfg.get("power_entity") or "", cfg.get("reactive_power_entity") or ""
    if not react_kvarh and p_id and q_id:
        means = await instance.async_add_executor_job(
            statistics_during_period, hass, dt_util.as_utc(start), None,
            {p_id, q_id}, "hour", None, {"mean"},
        )
        p_mean = _scaled_hours(means.get(p_id, []), units.get(p_id), "power", "mean")
        q_mean = _scaled_hours(means.get(q_id, []), units.get(q_id), "reactive_power", "mean")
    react_rows, react_src = _reactive_hours(cfg, imp, react_kvarh, p_mean, q_mean)
    result.update(meter_extras(imp, exp, react_rows, now_naive))
    if "reactive" in result:
        result["reactive"]["source"] = react_src

    # Phases: today's min / max (5-minute statistics); live values come from HA states
    phase_roles = [r for r in ("power_entity", *(f"{k}_{p}" for k in ("power", "voltage", "current")
                                                  for p in md.PHASES)) if cfg.get(r)]
    if phase_roles:
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        short = await instance.async_add_executor_job(
            statistics_during_period, hass, dt_util.as_utc(midnight), None,
            {cfg[r] for r in phase_roles}, "5minute", None, {"min", "max"},
        )
        rows = {}
        for role in phase_roles:
            eid = cfg[role]
            kind = "power" if role.startswith("power") else ""
            rows[role] = [(md.to_base(md.num(r.get("min")), units.get(eid), kind),
                           md.to_base(md.num(r.get("max")), units.get(eid), kind))
                          for r in short.get(eid, [])]
        result["phases_today"] = md.day_extremes(rows)

    pm = _pstryk_meter(hass)
    if pm is not None and (cfg.get("pstryk_meter") or pm.hours):
        result["pstryk_meter"] = pm.status()

    connection.send_result(msg["id"], {
        **result, "settings": cfg, "source": stat, "export_source": export_src, "pv_source": pv_src, "assumed": assumed, **lists,
    })


def _pstryk_meter(hass: HomeAssistant):
    from .pstryk_meter import get_meter

    return get_meter(hass)


@websocket_api.websocket_command({
    vol.Required("type"): "smartinghome/pstryk/meter",
    vol.Optional("refresh", default=False): bool,
})
@websocket_api.async_response
async def ws_pstryk_meter(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """Pstryk meter status (live power, last reading, Pstryk's cost); refresh = poll now."""
    pm = _pstryk_meter(hass)
    if pm is None:
        connection.send_result(msg["id"], {"enabled": False, "running": False})
        return
    if msg.get("refresh"):
        await pm.async_refresh()
    connection.send_result(msg["id"], {**pm.status(), "running": True})


def compare_pstryk(
    hours: list[tuple[datetime, float]], cfg: dict[str, Any], now: datetime,
    prices: dict[datetime, float] | None,
    upcoming: dict[datetime, float] | None = None,
) -> dict[str, Any] | None:
    """Your tariff (zone prices from the invoice) vs Pstryk hourly prices — informational.

    Computed whatever the meter's energy_price setting is, on the SAME hours: those
    with both a meter reading and a stored Pstryk price (netto, {local naive hour: zł}).
    Distribution fixed fees are the same in both; the seller's "handlowa" is replaced by
    the Pstryk monthly fee (settings pstryk_monthly_fee). upcoming — Pstryk netto prices
    for today / tomorrow (local naive hours) for the hour-by-hour price comparison.
    """
    if not prices and not upcoming:
        return None
    prices = prices or {}
    tariff = mt.resolve(cfg.get("tariff", "C13"), cfg.get("prices"))
    if tariff.get("needs_input"):
        return {"needs_input": True}
    incl = cfg.get("pstryk_includes_distribution", True) is not False
    fixed = mt.monthly_fixed(tariff, mt._num(cfg.get("contract_kw")))
    fee = mt._num(cfg.get("pstryk_monthly_fee")) or 0.0
    fixed_tariff = round(sum(fixed.values()), 2)
    fixed_pstryk = round(fixed_tariff - fixed.get("handlowa", 0.0) + fee, 2)

    def pair(rows: list[tuple[datetime, float]]) -> dict[str, Any]:
        a = mt.cost_hours(tariff, rows)
        b = mt.cost_hours(tariff, rows, prices, incl)
        return {"hours": len(rows), "kwh": a["kwh"], "tariff": a["variable"], "pstryk": b["variable"],
                "diff": round(b["variable"] - a["variable"], 2)}

    rows = [(t, k) for t, k in hours if t in prices]
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    out: dict[str, Any] = {
        "includes_distribution": incl,
        "monthly_fee": fee,
        "fixed_tariff": fixed_tariff,
        "fixed_pstryk": fixed_pstryk,
        "seller_fee": round(fixed.get("handlowa", 0.0), 2),
        "price_hours": len(prices),
        "prices_from": min(prices).isoformat(timespec="minutes") if prices else None,
        "all": pair(rows),
        "current_month": pair([r for r in rows if r[0] >= month_start]),
        "first": rows[0][0].isoformat(timespec="minutes") if rows else None,
        "last": rows[-1][0].isoformat(timespec="minutes") if rows else None,
    }
    by_day: dict[str, list[tuple[datetime, float]]] = {}
    for t, k in rows:
        if t >= now - timedelta(days=31):
            by_day.setdefault(t.date().isoformat(), []).append((t, k))
    out["daily"] = [{"date": d, **pair(by_day[d])} for d in sorted(by_day)]

    # Month estimate: this month's kWh (forecast, else last month's) × the variable
    # cost per kWh of the compared hours + each side's fixed fees. Needs a day of hours.
    cur = [(t, k) for t, k in hours if t >= month_start]
    days_in_month = monthrange(now.year, now.month)[1]
    if len(cur) >= 72:
        month_kwh = sum(k for _, k in cur) * days_in_month * 24 / len(cur)
    else:
        prev_start = (month_start - timedelta(days=1)).replace(day=1)
        month_kwh = sum(k for t, k in hours if prev_start <= t < month_start) or None
    a = out["all"]
    if month_kwh and a["hours"] >= 24 and a["kwh"] > 0:
        t_var = a["tariff"] / a["kwh"] * month_kwh
        p_var = a["pstryk"] / a["kwh"] * month_kwh
        out["month"] = {
            "kwh": round(month_kwh, 1),
            "tariff_variable": round(t_var, 2), "pstryk_variable": round(p_var, 2),
            "tariff_total": round(t_var + fixed_tariff, 2), "pstryk_total": round(p_var + fixed_pstryk, 2),
            "diff": round(p_var + fixed_pstryk - t_var - fixed_tariff, 2),
        }

    # Hour-by-hour all-in netto price (energy + variable distribution + per-kWh fees)
    if upcoming:
        series = []
        for t in sorted(upcoming):
            if t.date() < now.date():
                continue
            zone = mt.zone_at(tariff["id"], t)
            e, d = mt.variable_price(tariff, zone)
            p = upcoming[t] + (0.0 if incl else d)
            series.append({"t": t.isoformat(timespec="minutes"), "zone": zone,
                           "tariff": round(e + d, 4), "pstryk": round(p, 4)})
        out["hourly"] = series
    return out


async def _pstryk_netto_prices(hass: HomeAssistant, start: datetime, end: datetime) -> dict[datetime, float]:
    """Pstryk buy prices as {local naive hour: netto zł/kWh} (history Store + recorder)."""
    from homeassistant.util import dt as dt_util

    from . import pstryk as pk
    from .pstryk_ha import async_start_history, get_history

    hist = get_history(hass)
    if hist is None:
        await async_start_history(hass)
        hist = get_history(hass)
    gross = await hist.async_buy_history(start, end) if hist else {}
    return pk.local_naive(gross, dt_util.now().tzinfo, 1 / mt.VAT)


def meter_extras(
    imp: list[tuple[datetime, float]],
    exp: list[tuple[datetime, float]],
    reactive: list[tuple[datetime, float, float]],
    now: datetime,
) -> dict[str, Any]:
    """Export / balance and tg φ per month (current, previous) from hourly series."""
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prev_start = (month_start - timedelta(days=1)).replace(day=1)
    out: dict[str, Any] = {}
    if exp:
        out["exchange"] = {
            "current_month": md.exchange_month(imp, exp, month_start, now + timedelta(days=1)),
            "previous_month": md.exchange_month(imp, exp, prev_start, month_start),
        }
    if reactive:
        out["reactive"] = {
            "current_month": md.tan_phi_period([r for r in reactive if r[0] >= month_start]),
            "previous_month": md.tan_phi_period([r for r in reactive if prev_start <= r[0] < month_start]),
            "limit": md.TAN_PHI_LIMIT,
        }
    return out


def _reactive_hours(
    cfg: dict[str, Any],
    imp: list[tuple[datetime, float]],
    react_kvarh: list[tuple[datetime, float]],
    p_mean: list[tuple[datetime, float]],
    q_mean: list[tuple[datetime, float]],
) -> tuple[list[tuple[datetime, float, float]], str | None]:
    """(hour, P kWh, Q kvarh): from the kvarh counter + import, else from mean P and Q.

    The kvarh counter only grows, so it cannot tell capacitive from inductive energy;
    signed mean reactive power can (Q < 0 = capacitive, as the meter reports it).
    """
    if react_kvarh and imp:
        q = dict(react_kvarh)
        return [(t, k, q[t]) for t, k in imp if t in q], "energy"
    if p_mean and q_mean and cfg.get("power_sign") != UNSIGNED:
        q = dict(q_mean)
        rows = []
        for t, p_w in p_mean:
            if t not in q:
                continue
            drawn = -md.grid_power_canonical(p_w, cfg.get("power_sign"))  # + import
            rows.append((t, drawn / 1000, q[t] / 1000))
        return rows, "power"
    return [], None


def _stat_source(ids: list[str], known: dict[str, dict[str, str]], label: str) -> dict[str, Any] | None:
    stats = [known[i] for i in ids if i in known]
    if not stats:
        return None
    if len(stats) == 1:
        return {**stats[0], "ids": [stats[0]["id"]]}
    return {"id": " + ".join(x["id"] for x in stats), "name": f"{label} (suma {len(stats)} liczników)",
            "unit": stats[0]["unit"], "ids": [x["id"] for x in stats]}


def _scaled_hours(rows: list[dict[str, Any]], unit: str | None, kind: str, field: str
                  ) -> list[tuple[datetime, float]]:
    """(local naive hour start, value in the base unit) from statistic rows."""
    from homeassistant.util import dt as dt_util

    out = []
    for row in rows:
        value, start = md.num(row.get(field)), row.get("start")
        if value is None or start is None:
            continue
        value = md.to_base(value, unit, kind)
        if field == "change" and not 0 <= value < MAX_HOURLY_KWH:
            continue  # counter reset / gap
        ts = dt_util.utc_from_timestamp(start) if isinstance(start, (int, float)) else start
        out.append((dt_util.as_local(ts).replace(tzinfo=None), value))
    return out
