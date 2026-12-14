# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Heat pump — pure logic, no Home Assistant imports (heat_pump_ha.py is the Home Assistant side).

Readings of any heat pump come down to one set of units; from them: what the pump is doing, its COP,
a daily book (energy, heat, cost, starts, defrosts, outdoor temperature), alarms, and — when the owner
switches it on — a plan of work.

The plan never starts or stops the compressor. It moves two set-points, the hot water and the heating
water, a few degrees up when electricity is cheap (PV surplus, cheap tariff zone, the warm part of the
day) and down when it is dear. The pump's own controller keeps doing everything else: minimum run times,
defrosting, frost protection.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from typing import Any

from . import meter_tariffs as mt
from .heating_model import AlarmSpec

# role → (name in the settings, group)
ROLES: dict[str, tuple[str, str]] = {
    "outdoor": ("Temperatura zewnętrzna", "Temperatury"),
    "dhw": ("Ciepła woda (CWU)", "Temperatury"),
    "dhw_target": ("Zadana ciepłej wody", "Temperatury"),
    "buffer_top": ("Bufor — góra", "Temperatury"),
    "buffer_bottom": ("Bufor — dół", "Temperatury"),
    "supply": ("Zasilanie ogrzewania", "Temperatury"),
    "return": ("Powrót ogrzewania", "Temperatury"),
    "heating_target": ("Zadana ogrzewania (bufor lub zasilanie)", "Temperatury"),
    "source_in": ("Dolne źródło — wejście", "Temperatury"),
    "source_out": ("Dolne źródło — wyjście", "Temperatury"),
    "room": ("Temperatura w domu", "Temperatury"),
    "power_el": ("Moc elektryczna", "Energia"),
    "power_heat": ("Moc grzewcza", "Energia"),
    "cop": ("COP", "Energia"),
    "energy_el": ("Licznik prądu z pompy", "Energia"),
    "energy_heat": ("Licznik ciepła z pompy", "Energia"),
    "meter_energy": ("Podlicznik prądu przed pompą — energia", "Energia"),
    "meter_power": ("Podlicznik prądu przed pompą — moc", "Energia"),
    "flow": ("Przepływ", "Praca"),
    "compressor": ("Sprężarka", "Praca"),
    "run_time": ("Czas pracy sprężarki od włączenia", "Praca"),
    "idle_time": ("Czas postoju sprężarki od wyłączenia", "Praca"),
    "defrost": ("Odszranianie", "Praca"),
    "fan": ("Wentylator", "Praca"),
    "circ_pump": ("Pompa obiegowa", "Praca"),
    "valve": ("Zawór: woda / ogrzewanie", "Praca"),
    "heater_dhw": ("Grzałka wody", "Praca"),
    "heater_buffer": ("Grzałka ogrzewania", "Praca"),
    "disinfection": ("Dezynfekcja wody", "Praca"),
    "blocked": ("Blokada pracy", "Praca"),
    "sg_contact": ("Styk SG Ready", "Praca"),
    "model": ("Model pompy", "Praca"),
    "set_power": ("Praca pompy", "Sterowanie"),
    "set_dhw_on": ("Grzanie wody", "Sterowanie"),
    "set_heating_on": ("Ogrzewanie domu", "Sterowanie"),
    "set_dhw_priority": ("Priorytet ciepłej wody", "Sterowanie"),
    "set_dhw_temp": ("Nastawa ciepłej wody", "Sterowanie"),
    "set_dhw_hyst": ("Histereza ciepłej wody", "Sterowanie"),
    "set_heating_temp": ("Nastawa ogrzewania", "Sterowanie"),
    "set_heating_shift": ("Przesunięcie krzywej grzewczej", "Sterowanie"),
    "set_heating_mode": ("Sposób ustalania temperatury ogrzewania", "Sterowanie"),
    "set_heating_off_above": ("Wyłącz ogrzewanie powyżej (na zewnątrz)", "Sterowanie"),
}

# ── readings ──────────────────────────────────────────────────────────────────

_FLAGS = ("compressor", "defrost", "heater_dhw", "heater_buffer", "disinfection", "blocked", "sg_contact",
          "set_power", "set_dhw_on", "set_heating_on", "set_dhw_priority")
_TEXTS = ("model", "set_heating_mode")
_MINUTES = ("run_time", "idle_time")
_UNKNOWN = ("", "unknown", "unavailable", "none", "nan")
_OFF_WORDS = ("off", "false", "no", "nie", "normal", "idle", "standby", "inactive", "none", "stop", "stopped")
RUNNING_W = 150.0   # without a compressor sensor: a pump that takes more than this is working


def _num(value: Any) -> float | None:
    try:
        f = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def reading(role: str, state: Any, unit: str = "") -> Any:
    """A state of Home Assistant as the value of a role: W, kWh, °C, l/h, True/False, "dhw"/"heating"."""
    text = str(state if state is not None else "").strip()
    if text.lower() in _UNKNOWN:
        return None
    unit = (unit or "").strip().lower()
    number = _num(text)
    if role in _FLAGS:
        return number > 0 if number is not None else text.lower() not in _OFF_WORDS
    if role in _TEXTS:
        return text
    if role == "valve":
        low = text.lower().replace(".", "")
        if any(w in low for w in ("cwu", "c.w.u", "dhw", "water", "tank", "wod")):
            return "dhw"
        if any(w in low for w in ("bufor", "buffer", "heat", "room", "co", "ogrz", "floor")):
            return "heating"
        return None
    if number is None:
        return None
    if role in _MINUTES:
        return number / 60 if unit == "s" else number
    if unit == "kw":
        return number * 1000
    if unit in ("mw", "mwh"):
        return number * (1e6 if unit == "mw" else 1000)
    if unit == "wh":
        return number / 1000
    if unit == "°f":
        return (number - 32) / 1.8
    if unit in ("l/min",):
        return number * 60
    if unit in ("m³/h", "m3/h"):
        return number * 1000
    return number


def running(r: dict[str, Any]) -> bool | None:
    """Is the compressor working? None when nothing says."""
    if r.get("compressor") is not None:
        return bool(r["compressor"])
    if r.get("power_el") is not None:
        return r["power_el"] > RUNNING_W
    return None


def heater_on(r: dict[str, Any]) -> bool:
    return bool(r.get("heater_dhw")) or bool(r.get("heater_buffer"))


class CompressorCheck:
    """The word "works" checked against the counters of the pump: minutes of this run and of this pause.

    A pump read through a cloud can miss a whole pause: "on" and the last power stay for an hour and a half while the
    compressor stands (seen in a real house, 4 kWh too much in one night). The counters come in all the same and only
    one of them moves at a time. When both have moved since the last reading, the one that began again is the present one.
    """

    def __init__(self, saved: Any = None) -> None:
        saved = saved if isinstance(saved, dict) else {}
        last = saved.get("last")
        self._last: dict[str, Any] = {k: v for k, v in last.items() if isinstance(v, (int, float))} if isinstance(last, dict) else {}
        self._standing = saved.get("standing") is True

    def dump(self) -> dict[str, Any]:
        return {"last": self._last, "standing": self._standing}

    def read(self, r: dict[str, Any]) -> dict[str, Any]:
        """The readings; in a pause the pump has not reported — with the compressor off and without its power."""
        if any(r.get(k) is None for k in _MINUTES):
            return r                                                # one counter could hold the pump still for ever
        self._judge({k: r[k] for k in (*_MINUTES, "compressor", "power_el") if r.get(k) is not None})
        if not self._standing or not running(r):
            return r
        gone = ("power_heat",) if heater_on(r) else ("power_heat", "power_el")
        return {**r, "compressor": False, **{k: 0.0 for k in gone if r.get(k) is not None}}

    def _judge(self, now: dict[str, Any]) -> None:
        last, self._last = self._last, now
        moved = {k for k, v in now.items() if k in last and last[k] != v}
        started = "compressor" in moved and now["compressor"]
        if moved.issuperset(_MINUTES):
            self._standing = now["idle_time"] < last["idle_time"] and now["run_time"] > last["run_time"]
        elif "idle_time" in moved:
            self._standing = not started
        elif "run_time" in moved or started or ("power_el" in moved and now["power_el"] > RUNNING_W):
            self._standing = False


VALVE_WINDOW = timedelta(minutes=20)   # some pumps report through a cloud, a step every 10–20 min


class ValveCheck:
    """The valve on "hot water" checked against the temperatures.

    A valve sensor can stay on "hot water" long after the pump has gone back to the house (seen with a pump read
    through a cloud). The temperatures tell: water does not get warmer from a colder supply, and when the buffer
    warms up while the water does not, it is the buffer that is heated. "Heating" is taken as it is — water can be
    warmed by something else at the same time. A sensor once caught lying is not believed at the next start until it moves.
    """

    def __init__(self) -> None:
        self._raw: str | None = None
        self._doubt = False
        self._restart()

    def _restart(self) -> None:
        self._verdict: str | None = None
        self._clear()

    def _clear(self) -> None:
        self._samples: list[tuple[datetime, float | None, float | None]] = []   # time, water, buffer
        self._cold: datetime | None = None                                      # supply colder than the water since

    def read(self, now: datetime, r: dict[str, Any]) -> str | None:
        """"dhw", "heating" or None (not known) in place of the valve's own word."""
        raw = r.get("valve")
        if raw is None:
            return None
        if raw != self._raw:
            self._raw, self._doubt = raw, False
            self._restart()
        if raw != "dhw" or r.get("disinfection"):
            return raw
        if running(r) is False:
            self._restart()
            return raw
        if r.get("defrost"):
            self._clear()
        else:
            self._judge(now, r)
        if r.get("set_dhw_on") is False:
            self._verdict = "heating"
        return self._verdict or (None if self._doubt else raw)

    def _judge(self, now: datetime, r: dict[str, Any]) -> None:
        water, supply = r.get("dhw"), r.get("supply")
        buffers = [r[k] for k in ("buffer_top", "buffer_bottom") if r.get(k) is not None]
        self._samples = [s for s in self._samples if now - s[0] <= VALVE_WINDOW]
        self._samples.append((now, water, sum(buffers) / len(buffers) if buffers else None))
        cold = water is not None and supply is not None and supply < water - 1
        self._cold = (self._cold or now) if cold else None
        warmer, buffer_warmer = self._rise(1), self._rise(2)
        if warmer >= 1:
            self._verdict = "dhw"
        elif warmer < 0.5 and (buffer_warmer >= 1 or (self._cold and now - self._cold >= VALVE_WINDOW)):
            self._verdict, self._doubt = "heating", True

    def _rise(self, column: int) -> float:
        values = [s[column] for s in self._samples if s[column] is not None]
        return values[-1] - min(values) if values else 0.0


_SEEN = ("compressor", "power_el", "dhw", "buffer_top", "supply", "outdoor")


def state_of(r: dict[str, Any], faults: list[str]) -> dict[str, str]:
    """What the pump is doing now, in words."""
    def st(key: str, label: str, detail: str = "") -> dict[str, str]:
        return {"key": key, "label": label, "detail": detail}

    if all(r.get(k) is None for k in _SEEN) and r.get("set_power") is None and not faults and not r.get("blocked"):
        return st("nodata", "Brak danych", "Pompa nie podaje odczytów")
    if faults:
        return st("fault", "Usterka", ", ".join(faults))
    if r.get("blocked"):
        return st("blocked", "Praca zablokowana", "Sterownik pompy blokuje pracę")
    if r.get("set_power") is False:
        return st("off", "Wyłączona", "Praca pompy jest wyłączona")
    if r.get("defrost"):
        return st("defrost", "Odszrania się", "Pompa na chwilę odwraca obieg, żeby stopić szron")
    on = running(r)
    if on:
        if r.get("disinfection"):
            return st("disinfection", "Dezynfekcja wody", "Podgrzewanie wody przeciw bakteriom Legionella")
        if r.get("valve") == "dhw":
            return st("dhw", "Grzeje wodę", "Ciepła woda użytkowa")
        if r.get("valve") == "heating":
            return st("heating", "Grzeje dom", "Ogrzewanie")
        return st("running", "Pracuje", "Sprężarka włączona")
    if heater_on(r):
        return st("heater", "Grzeje grzałka", "Grzałka elektryczna, bez sprężarki")
    return st("idle", "Czeka", "Temperatury są w zadanym zakresie")


def cop_now(r: dict[str, Any]) -> float | None:
    """COP of this moment; None when the pump does not heat (standing still, defrosting, starting)."""
    if not running(r) or r.get("defrost"):
        return None
    if r.get("cop"):
        return round(float(r["cop"]), 2)
    el, heat = r.get("power_el"), r.get("power_heat")
    if not el or not heat or el < RUNNING_W:
        return None
    return round(heat / el, 2)


# ── settings ──────────────────────────────────────────────────────────────────

LIMITS = {"dhw": (30.0, 60.0), "heat": (20.0, 55.0)}
MAX_SHIFT = 5.0

CONTROL_RANGES: dict[str, tuple[float, float, float]] = {   # default, from, to
    "dhw_comfort": (3, 0, 10), "dhw_eco": (-4, -10, 0), "dhw_boost": (55, 40, 60), "dhw_min": (38, 30, 50),
    "dhw_pv": (55, 40, 60),                 # with a surplus of the sun
    "heat_cheap": (2, 0, MAX_SHIFT), "heat_dear": (-2, -MAX_SHIFT, 0), "heat_pv": (3, 0, MAX_SHIFT),
    # the surplus itself, or — when nothing measures the grid — the whole PV power: more than the house can use
    "pv_w": (2500, 500, 20000), "pv_alone": (5000, 1000, 50000), "pv_hold": (15, 5, 60),
    "day_from": (11, 0, 23), "day_to": (15, 1, 24),
    "legionella_day": (6, 0, 6), "legionella_hour": (13, 0, 23), "legionella_temp": (60, 55, 60),
    "frost": (-7, -20, 5), "hold_h": (6, 1, 48),
}


def settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Saved settings with defaults, types and ranges put right."""
    raw = raw if isinstance(raw, dict) else {}
    ctl = raw.get("control") if isinstance(raw.get("control"), dict) else {}
    control: dict[str, Any] = {
        "allow": ctl.get("allow") is True,                     # the panel may change anything at the pump
        "mode": "auto" if ctl.get("mode") == "auto" else "off",
        "legionella": ctl.get("legionella") is True,
    }
    # saved before 1.124.5, when one value served both
    ctl = {"dhw_pv": ctl.get("dhw_boost"), "pv_alone": max(_num(ctl.get("pv_w")) or 0, 5000), **ctl}
    for key, (default, low, high) in CONTROL_RANGES.items():
        value = _num(ctl.get(key))
        control[key] = min(max(default if value is None else value, low), high)
    entities = raw.get("entities") if isinstance(raw.get("entities"), dict) else {}
    faults = raw.get("faults") if isinstance(raw.get("faults"), list) else []
    factor = _num(raw.get("energy_factor"))
    return {
        "enabled": raw.get("enabled") is not False,
        "name": str(raw.get("name") or "").strip()[:60],
        "notify": raw.get("notify") is not False,
        "entities": {str(k): str(v or "") for k, v in entities.items()},
        "faults": [str(f) for f in faults if isinstance(f, str) and "." in f],
        "energy_factor": factor if factor and 0.5 <= factor <= 2 else 1.0,
        "control": control,
    }


# ── the daily book ────────────────────────────────────────────────────────────

KEEP_DAYS = 400
MAX_GAP_MIN = 10.0      # a longer break between readings: power and running times are unknown
MAX_KW = 20.0           # more than this between two readings of a counter is not energy
HDD_BASE = 18.0
HDD_LIMIT = 15.0        # a warmer day needs no heating
MIN_CALIBRATION_KWH = 10.0
_SUMS = ("el", "heat", "cost", "pv", "run_min", "dhw_min", "heat_min", "heater_min", "starts", "defrosts", "out_sum", "out_n")


def empty_day() -> dict[str, Any]:
    return {**{k: 0.0 for k in _SUMS}, "out_min": None, "out_max": None, "h": [0.0] * 24}


def cop_of(d: dict[str, Any]) -> float | None:
    """COP of a period; None without enough energy to divide by."""
    el, heat = d.get("el") or 0.0, d.get("heat") or 0.0
    return round(heat / el, 2) if el >= 0.3 and heat > 0 else None


class DayLog:
    """Energy, heat, cost and work of the pump day by day, kept from the readings as they come."""

    def __init__(self, saved: dict[str, Any] | None = None) -> None:
        saved = saved if isinstance(saved, dict) else {}
        self.days: dict[str, dict[str, Any]] = {
            k: {**empty_day(), **v} for k, v in (saved.get("days") or {}).items() if isinstance(v, dict)}
        self.total_el = float(saved.get("total_el") or 0.0)         # with the correction factor
        self.total_heat = float(saved.get("total_heat") or 0.0)
        self.total_raw = float(saved.get("total_raw") or 0.0)       # as the pump counts
        self.readings: list[dict[str, Any]] = [x for x in saved.get("readings") or [] if isinstance(x, dict)]
        self.factor = 1.0
        self.source = str(saved.get("source") or "")
        self.starts: list[datetime] = []
        last = saved.get("last") or {}
        self._last_t: datetime | None = _parse(last.get("t"))
        self._last_r: dict[str, Any] = {}
        self._counters: dict[str, float] = {k: float(v) for k, v in (last.get("counters") or {}).items() if _num(v) is not None}

    def dump(self) -> dict[str, Any]:
        def r3(v: Any) -> Any:
            return [round(x, 3) for x in v] if isinstance(v, list) else round(v, 3) if isinstance(v, float) else v
        return {
            "days": {k: {a: r3(b) for a, b in v.items()} for k, v in self.days.items()},
            "total_el": round(self.total_el, 4), "total_heat": round(self.total_heat, 4), "total_raw": round(self.total_raw, 4),
            "readings": self.readings, "source": self.source,
            "last": {"t": self._last_t.isoformat() if self._last_t else None, "counters": self._counters},
        }

    def _open(self, day: date) -> dict[str, Any]:
        key = day.isoformat()
        if key not in self.days:
            self.days[key] = empty_day()
            for old in sorted(self.days)[:-KEEP_DAYS]:
                del self.days[old]
        return self.days[key]

    def day(self, day: date) -> dict[str, Any]:
        d = self.days.get(day.isoformat()) or empty_day()
        return {**d, "out_avg": d["out_sum"] / d["out_n"] if d["out_n"] else None, "cop": cop_of(d)}

    # energy of one interval, put into the hours it belongs to
    def _spread(self, start: datetime, end: datetime, kwh: float, price: float | None) -> None:
        total = (end - start).total_seconds()
        t = start
        while t < end:
            stop = min(end, t.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
            part = kwh * (stop - t).total_seconds() / total
            d = self._open(t.date())
            d["el"] += part
            d["h"][t.hour] += part
            d["cost"] += part * (price or 0.0)
            t = stop

    def _counter(self, key: str, value: float, hours: float) -> float:
        """Growth of a counter since the last reading; 0 after a reset, a jump or a first reading."""
        before = self._counters.get(key)
        self._counters[key] = value
        if before is None or value < before or value - before > MAX_KW * hours + 1.0:
            return 0.0
        return value - before

    def tick(self, now: datetime, r: dict[str, Any], *, price: float | None, pv_w: float | None) -> None:
        """One reading of the pump. `now` is local time without a zone."""
        last_t, last = self._last_t, self._last_r
        self._last_t, self._last_r = now, r
        hours = (now - last_t).total_seconds() / 3600 if last_t and now > last_t else 0.0
        close = 0 < hours * 60 <= MAX_GAP_MIN
        d = self._open(now.date())

        # electricity: a meter in front of the pump, the pump's counter, or its power — the best one there is
        source = next((s for s, k in (("meter", "meter_energy"), ("meter_power", "meter_power"), ("counter", "energy_el"),
                                      ("power", "power_el")) if r.get(k) is not None), "")
        raw = 0.0
        if source in ("meter", "counter"):
            raw = self._counter(source, r["meter_energy" if source == "meter" else "energy_el"], hours)
        elif source and close:
            watts = last.get("meter_power" if source == "meter_power" else "power_el")
            raw = max(0.0, watts or 0.0) / 1000 * hours
        if source:
            self.source = source
        if raw > 0 and last_t:
            el = raw if source.startswith("meter") else raw * self.factor
            self.total_raw += raw
            self.total_el += el
            self._spread(last_t, now, el, price)
            if pv_w and close:
                d["pv"] += min(el, max(0.0, pv_w) / 1000 * hours)

        # heat
        heat = 0.0
        if r.get("energy_heat") is not None:
            heat = self._counter("heat", r["energy_heat"], hours)
        elif close and last.get("power_heat") is not None:
            heat = max(0.0, last["power_heat"]) / 1000 * hours
        d["heat"] += heat
        self.total_heat += heat

        # work
        on, was = running(r), running(last)
        if on and was is False:
            d["starts"] += 1
            self.starts = [t for t in self.starts if now - t < timedelta(hours=3)] + [now]
        if r.get("defrost") and last.get("defrost") is False:
            d["defrosts"] += 1
        if close:
            minutes = hours * 60
            if was:
                d["run_min"] += minutes
                if last.get("valve") in ("dhw", "heating"):
                    d["dhw_min" if last["valve"] == "dhw" else "heat_min"] += minutes
            if heater_on(last):
                d["heater_min"] += minutes
        out = r.get("outdoor")
        if out is not None:
            weight = hours * 60 if close else 1.0
            d["out_sum"] += out * weight
            d["out_n"] += weight
            d["out_min"] = out if d["out_min"] is None else min(d["out_min"], out)
            d["out_max"] = out if d["out_max"] is None else max(d["out_max"], out)

    def starts_3h(self, now: datetime) -> int:
        return sum(1 for t in self.starts if now - t < timedelta(hours=3))

    # ── a sub-meter without a cable to Home Assistant: the owner types in what it shows ──

    def add_reading(self, now: datetime, kwh: float) -> None:
        if self.readings and kwh < float(self.readings[-1]["kwh"]):
            raise ValueError("stan licznika jest niższy niż poprzedni")
        self.readings = [*self.readings, {"t": now.isoformat(timespec="minutes"), "kwh": round(float(kwh), 2),
                                          "own": round(self.total_raw, 3)}][-60:]

    def drop_reading(self) -> None:
        self.readings = self.readings[:-1]

    def calibration(self) -> dict[str, Any] | None:
        """What the sub-meter counted between the first and the last reading, next to what the pump counted."""
        if len(self.readings) < 2:
            return None
        a, b = self.readings[0], self.readings[-1]
        meter, own = b["kwh"] - a["kwh"], b["own"] - a["own"]
        start, end = _parse(a["t"]), _parse(b["t"])
        days = (end - start).total_seconds() / 86400 if start and end else 0.0
        good = own >= MIN_CALIBRATION_KWH and 0.5 <= meter / own <= 2
        return {"meter": round(meter, 2), "own": round(own, 2), "days": round(days, 1),
                "per_day": round(meter / days, 2) if days >= 0.5 else None,
                "factor": round(meter / own, 3) if good else None}

    # ── periods ──

    def _period(self, start: date, end: date) -> dict[str, Any]:
        """Sum of the recorded days start…end (both included)."""
        picked = [(k, v) for k, v in self.days.items() if start.isoformat() <= k <= end.isoformat()]
        out: dict[str, Any] = {k: sum(v[k] for _, v in picked) for k in _SUMS}
        hdd = 0.0
        for _, v in picked:
            avg = v["out_sum"] / v["out_n"] if v["out_n"] else None
            if avg is not None and avg < HDD_LIMIT:
                hdd += HDD_BASE - avg
        out = {k: round(v, 2) for k, v in out.items()}
        out.update(days=len(picked), cop=cop_of(out), hdd=round(hdd, 1),
                   per_hdd=round(out["el"] / hdd, 3) if hdd > 1 and out["el"] else None,
                   out_avg=round(out["out_sum"] / out["out_n"], 1) if out["out_n"] else None)
        del out["out_sum"], out["out_n"]
        return out

    def periods(self, now: datetime) -> dict[str, dict[str, Any]]:
        """Energy and cost of the pump in the periods the cost panel shows."""
        today = now.date()
        yesterday, first = today - timedelta(days=1), today.replace(day=1)
        prev_end = first - timedelta(days=1)
        spans = {
            "today": (today, today), "yesterday": (yesterday, yesterday),
            "last7": (today - timedelta(days=7), yesterday), "last30": (today - timedelta(days=30), yesterday),
            "month": (first, today), "prev_month": (prev_end.replace(day=1), prev_end),
        }
        out = {}
        for key, span in spans.items():
            p = self._period(*span)
            out[key] = {"el": round(p["el"], 3), "cost": round(p["cost"], 2), "days": p["days"]}
        return out

    def summary(self, now: datetime) -> dict[str, Any]:
        today = now.date()
        yesterday = today - timedelta(days=1)
        first = today.replace(day=1)
        prev_end = first - timedelta(days=1)
        month = self._period(first, today)
        forecast = None
        recent = self._period(today - timedelta(days=14), yesterday)
        if recent["days"] >= 3:
            full = self._period(first, yesterday) if yesterday >= first else {"el": 0.0, "cost": 0.0}
            left = calendar.monthrange(today.year, today.month)[1] - today.day + 1
            forecast = {k: round(full[k] + recent[k] / recent["days"] * left, 2) for k in ("el", "cost")}
        days = []
        for n in range(30, -1, -1):
            day = today - timedelta(days=n)
            if day.isoformat() in self.days:
                p = self._period(day, day)
                days.append({"date": day.isoformat(), **{k: p[k] for k in ("el", "heat", "cost", "pv", "cop", "starts", "run_min",
                                                                          "dhw_min", "heater_min", "defrosts", "out_avg")}})
        return {
            "today": {**self._period(today, today), "h": [round(x, 3) for x in (self.days.get(today.isoformat()) or empty_day())["h"]]},
            "yesterday": self._period(yesterday, yesterday),
            "last7": self._period(today - timedelta(days=7), yesterday),
            "last30": self._period(today - timedelta(days=30), yesterday),
            "month": month,
            "prev_month": self._period(prev_end.replace(day=1), prev_end),
            "year": self._period(today - timedelta(days=365), today),
            "month_forecast": forecast,
            "days": days,
        }


def _parse(text: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None


# ── the pump in the AI prompts ─────────────────────────────────────────────────

def prompt_lines(brief: dict[str, Any] | None) -> list[str]:
    """What the AI advisor and the Autopilot have to know about the pump; readings that are missing are left out."""
    if not brief or not brief.get("state"):
        return []
    state = brief["state"]
    now = [f"stan: {state['label']}" + (f" ({state['detail']})" if state.get("detail") else "")]
    for key, text in (("power_w", "pobór {:.0f} W"), ("cop", "COP {:.1f}"), ("dhw_c", "woda {:.1f} °C"),
                      ("buffer_c", "bufor {:.1f} °C"), ("outdoor_c", "na zewnątrz {:.1f} °C")):
        if brief.get(key) is not None:
            now.append(text.format(brief[key]))
    today = [f"prąd {brief['el_today']:.1f} kWh", f"koszt {brief['cost_today']:.2f} zł", f"włączenia sprężarki {brief['starts_today']}"]
    if brief.get("cop_today") is not None:
        today.insert(2, f"COP {brief['cop_today']:.1f}")
    who = (
        "temperatury ustawia tryb automatyczny pompy w Smarting HOME (tania strefa i słońce) — nie wydawaj jej poleceń"
        if brief.get("mode") == "auto" else
        "temperatury zmieniają tylko domownicy — możesz doradzić zmianę nastawy, ale nie możesz jej wykonać"
    )
    out = ["## Pompa ciepła", f"- Teraz: {', '.join(now)}", f"- Dzisiaj: {', '.join(today)}", f"- Sterowanie: {who}"]
    alarms = [a["title"] for a in brief.get("alarms") or []]
    if alarms:
        out.append(f"- Uwagi: {'; '.join(alarms)}")
    out.append("- Pompa jest częścią zużycia domu; nie wyłączaj jej dla oszczędności, bo dom wystygnie")
    return out


# ── plan of work ──────────────────────────────────────────────────────────────

class PvBoost:
    """Is there enough sun for the pump to store heat? Both switching on and off need the state to last."""

    def __init__(self, start_w: float, hold_min: float) -> None:
        self.start_w, self.hold = start_w, timedelta(minutes=hold_min)
        self.on = False
        self._since: datetime | None = None

    def update(self, now: datetime, surplus_w: float | None) -> bool:
        if surplus_w is None:
            self.on, self._since = False, None
            return False
        if (surplus_w >= self.start_w) == self.on:
            self._since = None
            return self.on
        self._since = self._since or now
        if now - self._since >= self.hold:
            self.on, self._since = not self.on, None
        return self.on


def _clamp(role: str, value: float | None) -> float | None:
    if value is None:
        return None
    low, high = LIMITS[role]
    return min(max(value, low), high)


def plan(now: datetime, cfg: dict[str, Any], base: dict[str, float | None], r: dict[str, Any], *,
         zone: str, pv_boost: bool, dhw_now: bool = False) -> dict[str, Any]:
    """Set-points for this moment. `base` — what the household has set; `zone` — cheap / normal / dear, or
    flat when every hour costs the same. None = leave that set-point alone."""
    c = cfg["control"]
    dhw, heat = base.get("dhw"), base.get("heat")
    if pv_boost:
        key, reason = "pv", "Słońce daje nadwyżkę — pompa magazynuje ciepło"
        d_dhw, d_heat, dhw_abs = 0.0, c["heat_pv"], c["dhw_pv"]
    elif zone == "cheap":
        key, reason = "cheap", "Tania strefa taryfy — grzejemy na zapas"
        d_dhw, d_heat, dhw_abs = c["dhw_comfort"], c["heat_cheap"], None
    elif zone == "dear":
        key, reason = "dear", "Droga strefa taryfy — grzanie może poczekać"
        d_dhw, d_heat, dhw_abs = c["dhw_eco"], c["heat_dear"], None
    elif zone == "flat" and not c["dhw_comfort"] and not c["dhw_eco"]:
        key, reason = "normal", "Temperatury ustawione przez domowników"
        d_dhw, d_heat, dhw_abs = 0.0, 0.0, None
    elif zone == "flat" and c["day_from"] <= now.hour < c["day_to"]:
        key, reason = "day", "Najcieplejsza część dnia — pompa grzeje wodę najtaniej"
        d_dhw, d_heat, dhw_abs = c["dhw_comfort"], 0.0, None
    elif zone == "flat":
        key, reason = "wait", "Woda grzeje się głównie w dzień — teraz niższa temperatura"
        d_dhw, d_heat, dhw_abs = c["dhw_eco"], 0.0, None
    else:
        key, reason = "normal", "Temperatury ustawione przez domowników"
        d_dhw, d_heat, dhw_abs = 0.0, 0.0, None

    frost = r.get("outdoor") is not None and r["outdoor"] <= c["frost"]
    if frost and d_heat < 0:
        d_heat, reason = 0.0, reason + "; mróz, więc ogrzewanie bez obniżki"
    if d_dhw < 0 and r.get("dhw") is not None and r["dhw"] < c["dhw_min"]:
        d_dhw, reason = 0.0, reason + "; woda jest chłodna, więc bez obniżki"
    if c["legionella"] and now.weekday() == int(c["legionella_day"]) and 0 <= now.hour - int(c["legionella_hour"]) < 3:
        key, dhw_abs, reason = "legionella", c["legionella_temp"], "Cotygodniowa dezynfekcja wody"
    if dhw_now:
        key, dhw_abs, reason = "dhw_now", max(c["dhw_boost"], dhw_abs or 0.0), "Podgrzewanie wody na żądanie"

    if dhw is not None:
        dhw = _clamp("dhw", max(dhw, dhw_abs) if dhw_abs is not None else dhw + d_dhw)
    if heat is not None:
        heat = _clamp("heat", heat + min(max(d_heat, -MAX_SHIFT), MAX_SHIFT))
    return {"key": key, "reason": reason, "dhw": dhw, "heat": heat, "d_heat": min(max(d_heat, -MAX_SHIFT), MAX_SHIFT)}


# ── controls of the pump ──────────────────────────────────────────────────────

_SET_POINT = {"climate": ("temperature", "min_temp", "max_temp", "target_temp_step"),
              "water_heater": ("temperature", "min_temp", "max_temp", "target_temp_step")}


def control_of(entity_id: str, state: Any, attrs: dict[str, Any]) -> dict[str, Any] | None:
    """One shape for number, climate, water_heater, switch and select entities; None for anything else."""
    domain = str(entity_id or "").split(".", 1)[0]
    text = str(state if state is not None else "")
    known = text.lower() not in _UNKNOWN
    out: dict[str, Any] = {"entity_id": entity_id, "domain": domain, "value": None}
    if domain in ("number", "input_number", *_SET_POINT):
        names = _SET_POINT.get(domain, (None, "min", "max", "step"))
        value = attrs.get(names[0]) if names[0] else text
        out.update(kind="number", value=_num(value) if known else None, min=_num(attrs.get(names[1])),
                   max=_num(attrs.get(names[2])), step=_num(attrs.get(names[3])) or 1.0)
        return out
    if domain in ("switch", "input_boolean"):
        return {**out, "kind": "switch", "value": text == "on" if known else None}
    if domain in ("select", "input_select"):
        return {**out, "kind": "select", "value": text if known else None,
                "options": [str(o) for o in attrs.get("options") or []]}
    return None


def call_for(ctl: dict[str, Any], value: Any) -> tuple[str, str, dict[str, Any]]:
    """The Home Assistant service that sets a control: (domain, service, data). ValueError for a wrong value."""
    if ctl.get("value") is None:
        raise ValueError("pompa nie podaje tej nastawy — spróbuj za chwilę")
    target = {"entity_id": ctl["entity_id"]}
    domain = ctl["domain"]
    if ctl["kind"] == "switch":
        if not isinstance(value, bool):
            raise ValueError("oczekiwano włącz albo wyłącz")
        return domain, "turn_on" if value else "turn_off", target
    if ctl["kind"] == "select":
        if value not in ctl["options"]:
            raise ValueError(f"pompa nie ma opcji „{value}”")
        return domain, "select_option", {**target, "option": value}
    number = _num(value)
    if number is None:
        raise ValueError("oczekiwano liczby")
    low, high = ctl.get("min"), ctl.get("max")
    if (low is not None and number < low) or (high is not None and number > high):
        raise ValueError(f"wartość poza zakresem pompy ({low:g}–{high:g})" if low is not None and high is not None
                         else "wartość poza zakresem pompy")
    if domain in _SET_POINT:
        return domain, "set_temperature", {**target, "temperature": number}
    return domain, "set_value", {**target, "value": number}


_BY_CURVE = ("krzyw", "curve", "weather", "pogod", "auto", "compens")


def heat_channel(controls: dict[str, dict[str, Any]]) -> tuple[str | None, str]:
    """Which set-point moves the heating water: (role, "") or (None, why not)."""
    if controls.get("set_heating_shift"):
        return "set_heating_shift", ""
    if not controls.get("set_heating_temp"):
        return None, "Pompa nie udostępnia nastawy ogrzewania"
    mode = controls.get("set_heating_mode")
    if mode and any(w in str(mode.get("value") or "").lower() for w in _BY_CURVE):
        return None, ("Pompa liczy temperaturę ogrzewania sama, z krzywej grzewczej, więc stała nastawa teraz nie działa. "
                      "Automat steruje tylko ciepłą wodą")
    return "set_heating_temp", ""


# ── price of electricity ──────────────────────────────────────────────────────

FLAT_SPREAD = 0.08      # zones closer than this are one price


def tariff_now(meter: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Gross price of a kWh in this hour by the tariff of the cost panel, and how it compares with the other zones."""
    t = mt.resolve(str(meter.get("tariff") or "G11"), meter.get("prices"))
    prices = {z: sum(mt.variable_price(t, z)) * mt.VAT for z in t["zones"]}
    zone = mt.zone_at(t["id"], now)
    price, low, high = prices.get(zone, 0.0), min(prices.values()), max(prices.values())
    if high <= 0 or (high - low) / high < FLAT_SPREAD:
        kind = "flat"
    else:
        kind = "cheap" if price == low else "dear" if price == high else "normal"
    return {"tariff": t["id"], "price": round(price, 4), "zone": kind, "zone_id": zone,
            "label": mt.ZONE_LABELS.get(zone, zone), "low": round(low, 4), "high": round(high, 4)}


# ── writing to the pump ───────────────────────────────────────────────────────

WRITE_PAUSE = timedelta(minutes=15)     # between two automatic changes of one set-point
WRITE_GRACE = timedelta(minutes=5)      # a cloud needs a moment to show the new value
WRITE_TRIES = 12                        # a set-point given back to the pump is sent again for about 3 hours


class Writer:
    """Which set-points are worth sending, and whether somebody changed one by hand.

    Home Assistant shows a new value at once, then the cloud of the pump gives the old one back for a few minutes, and
    now and then the command is lost. So the values from before the write (`old`) are no sign of a manual change until
    the new one has settled: is still there WRITE_GRACE after it was sent.
    """

    def __init__(self, saved: dict[str, Any] | None = None) -> None:
        self._last: dict[str, dict[str, Any]] = {}
        self._hurry: set[str] = set()
        for role, item in (saved if isinstance(saved, dict) else {}).items():
            when = _parse(item.get("t")) if isinstance(item, dict) else None
            if when and _num(item.get("value")) is not None:
                old = item["old"] if isinstance(item.get("old"), list) else [item.get("before")]     # before 1.124.5
                old = [v for v in map(_num, old) if v is not None]
                self._last[role] = {"t": when, "value": float(item["value"]), "old": old,
                                    "settled": item.get("settled", not old) is True, "tries": int(_num(item.get("tries")) or 1)}

    def dump(self) -> dict[str, Any]:
        return {role: {**e, "t": e["t"].isoformat()} for role, e in self._last.items()}

    def step(self, now: datetime, role: str, target: float | None, ent: dict[str, Any]) -> float | None:
        """The value to send now, or None. `ent` — value, min, max and step of the entity."""
        if target is None or ent.get("value") is None:
            return None
        step = ent.get("step") or 1.0
        low, high = ent.get("min"), ent.get("max")
        value = round(round(target / step) * step, 2)
        if low is not None:
            value = max(value, low)
        if high is not None:
            value = min(value, high)
        if abs(value - ent["value"]) < step / 2 or self.paused(now, role):
            return None
        return value

    def paused(self, now: datetime, role: str) -> bool:
        return role in self._last and role not in self._hurry and now - self._last[role]["t"] < WRITE_PAUSE

    def hurry(self, role: str) -> None:
        """A command of the household: the next change does not wait for the end of the pause."""
        self._hurry.add(role)

    def stands(self, now: datetime, role: str, value: float) -> None:
        """The set-point found at the pump or chosen there: any other value will be somebody's choice."""
        self._last[role] = {"t": now - WRITE_PAUSE, "value": value, "old": [], "settled": True, "tries": 0}
        self._hurry.discard(role)

    def sent(self, now: datetime, role: str, value: float, before: float | None = None) -> None:
        last = self._last.get(role)
        again = last is not None and abs(last["value"] - value) < 0.25
        old = {before, *([] if last is None else [last["value"], *last["old"]])}
        self._last[role] = {"t": now, "value": value, "old": [v for v in old if v is not None and abs(v - value) >= 0.25],
                            "settled": False, "tries": last["tries"] + 1 if again else 1}
        self._hurry.discard(role)

    def by_hand(self, now: datetime, role: str, value: float | None) -> bool:
        """The set-point is neither what was sent nor what it had been before: somebody changed it."""
        last = self._last.get(role)
        if last is None or value is None:
            return False
        same, late = abs(value - last["value"]) < 0.25, now - last["t"] >= WRITE_GRACE
        if same and late:
            last.update(old=[], settled=True)
        return not same and late and all(abs(value - v) >= 0.25 for v in last["old"])

    def settled(self, role: str) -> bool:
        return role not in self._last or self._last[role]["settled"]

    def value(self, role: str) -> float | None:
        return self._last[role]["value"] if role in self._last else None

    def tries(self, role: str) -> int:
        return self._last[role]["tries"] if role in self._last else 0

    def forget(self, role: str) -> None:
        self._last.pop(role, None)
        self._hurry.discard(role)


# ── alarms ────────────────────────────────────────────────────────────────────

NODATA_MIN = 30
HEATER_MIN = 60
CYCLES_3H = 9
DHW_COLD_MIN = 120


def alarms(*, r: dict[str, Any], faults: list[str], day: dict[str, Any], cfg: dict[str, Any],
           starts_3h: int, dhw_cold_min: float, nodata_min: float) -> list[AlarmSpec]:
    """What the household should know about, the most urgent first."""
    if state_of(r, faults)["key"] == "nodata":
        if nodata_min < NODATA_MIN:
            return []
        return [AlarmSpec("heat_pump_nodata", "warning", "Pompa ciepła: brak danych",
                          f"Pompa nie podaje odczytów od {round(nodata_min)} min.",
                          "Sprawdź internet i moduł sieciowy pompy.")]
    out: list[AlarmSpec] = []
    if faults:
        out.append(AlarmSpec("heat_pump_fault", "critical", "Pompa ciepła: usterka",
                             "Sterownik zgłasza: " + ", ".join(faults) + ".",
                             "Sprawdź komunikat na sterowniku; jeśli nie znika, wezwij serwis."))
    if r.get("blocked"):
        out.append(AlarmSpec("heat_pump_blocked", "warning", "Pompa ciepła: praca zablokowana",
                             "Sterownik pompy zablokował pracę.", "Sprawdź komunikat na sterowniku pompy."))
    if r.get("set_power") is False:
        return out
    minutes = day.get("heater_min") or 0
    if minutes >= HEATER_MIN:
        out.append(AlarmSpec("heat_pump_heater", "warning", "Pompa ciepła: grzeje grzałka",
                             f"Grzałka elektryczna pracowała dziś {round(minutes)} min. Zużywa około trzy razy więcej prądu niż sprężarka.",
                             "Przy silnym mrozie to normalne. W innym przypadku sprawdź ustawienia grzałki."))
    if starts_3h >= CYCLES_3H:
        out.append(AlarmSpec("heat_pump_cycling", "warning", "Pompa ciepła: częste włączanie",
                             f"Sprężarka włączyła się {starts_3h} razy w ciągu 3 godzin.",
                             "Krótkie cykle zużywają sprężarkę. Pomaga większa histereza albo niższa temperatura ogrzewania."))
    if r.get("set_dhw_on") is not False and dhw_cold_min >= DHW_COLD_MIN and r.get("dhw") is not None:
        out.append(AlarmSpec("heat_pump_dhw_cold", "warning", "Pompa ciepła: chłodna woda",
                             f"Woda użytkowa ma {r['dhw']:.0f} °C i od ponad {round(dhw_cold_min / 60)} h się nie grzeje.",
                             "Sprawdź, czy pompa pracuje i czy ogrzewanie wody jest włączone."))
    return out
