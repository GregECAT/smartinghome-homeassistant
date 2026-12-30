# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""A grid meter that reports how much power flows, but not which way (no Home Assistant imports).

Many Tuya meters send the power of a phase without a sign (frame of 8 bytes: voltage, current, power).
What they do know is the energy: one counter for the import, one for the export, in steps of 0.01 kWh.
A step comes 1–11 minutes after the one before, so a counter that has been silent for a few minutes
says nothing yet. The direction comes from there:

- between two reports the counters tell how much energy went which way, and the phases how much power
  there was all that time. Of all the ways the phases could have flowed (each one sells or buys) the one
  that gives that energy is taken, and it holds until the next report;
- a phase can only sell what the inverter gives it, so a bigger power on it is bought. A three-phase
  inverter gives each phase a third, a single-phase one everything to one phase. A cloud inverter tells
  its production minutes late, so the ways that do not look at it are compared as well. Which of these
  agrees best with the counters is remembered, report after report;
- with nothing produced the house can only buy — known at once, also right after a restart. In daylight
  the direction is unknown (None, never a guess) until the counters have reported twice.

A meter that has ever shown a minus knows the direction itself (Tuya frame v02): its sign is used.
"""

from __future__ import annotations

from collections import deque
from itertools import combinations
from typing import Any, NamedTuple

PHASES = ("l1", "l2", "l3")
UNSIGNED = "unsigned"  # settings "meter".power_sign

WINDOW_S = 360.0  # a counter nobody could read for longer starts again
LATE_S = 900.0  # both counters silent for longer: not late, nothing is counted
_SAME_REPORT_S = 60.0  # two steps closer than this belong to one report
_IDLE_W = 50.0  # below this the inverter gives nothing worth selling
_MARGIN, _MARGIN_W = 1.3, 100.0  # phases are never fed equally, and PV and meter are read at other moments
_BALANCED_WH = 15.0  # a step of either counter and a bit: what "nothing is counted" may hide
_FORGET_WAY, _FORGET_KIND = 0.3, 0.95  # how much of the comparisons before is kept at each report
_BLIND_WH = 3.0  # handicap of a way that does not look at the production: only when that is really wrong
_QUIET_WH = 2.0  # … and of each phase that sells (buys) though the export (import) counter did not move


class Counter:
    """One energy counter (kWh): the value it started with and the steps it has reported since."""

    def __init__(self) -> None:
        self._values: deque[tuple[float, float]] = deque(maxlen=12)
        self._seen: float | None = None

    def feed(self, ts: float, kwh: float | None, seen: float | None = None) -> None:
        """ts — when the value appeared; seen — when it was looked at (a counter nobody could read for
        long, e.g. the cloud was away, starts again: its step says nothing about the power now)."""
        if kwh is None:
            return
        if seen is not None:
            if self._seen is not None and seen - self._seen > WINDOW_S:
                self._values.clear()
            self._seen = seen
        if self._values and kwh < self._values[-1][1]:  # a meter that was replaced
            self._values.clear()
        if not self._values or kwh > self._values[-1][1]:
            self._values.append((ts, kwh))

    @property
    def started(self) -> float | None:
        """Since when it is watched, None — it has never been read."""
        return self._values[0][0] if self._values else None

    @property
    def steps(self) -> list[float]:
        """When it moved. The first value is not a step: nobody knows since when it has been there."""
        return [ts for ts, _ in list(self._values)[1:]]

    def quiet(self, now: float) -> bool:
        """It has not moved for half an hour."""
        return not self.steps or now - self.steps[-1] > 2 * LATE_S

    def between(self, start: float, end: float) -> float:
        """Energy counted from one report to another, Wh."""
        first = self._values[0][1]
        at = [max((kwh for ts, kwh in self._values if ts <= t), default=first) for t in (start, end)]
        return (at[1] - at[0]) * 1000


class _Way(NamedTuple):
    """One way the power could flow."""

    selling: tuple[str, ...]  # the phases that sell whenever the inverter gives them enough
    fed: str = ""  # the only phase of a single-phase inverter, "" — it feeds every phase
    blind: bool = False  # does not look at the production

    @property
    def kind(self) -> tuple[str, bool]:
        return self.fed, self.blind


class UnsignedMeter:
    """Direction of the power, report by report."""

    def __init__(self) -> None:
        self.imported, self.exported = Counter(), Counter()
        self.signed = False
        self._log: deque[tuple[float, dict[str, float], float | None]] = deque()  # what the phases showed
        self._judged: float | None = None  # the report before the one compared last
        self._ways: dict[_Way, float] = {}  # way → how far from the counters it is, Wh
        self._kinds: dict[tuple[str, bool], float] = {}
        self._before: tuple[dict[_Way, float], dict[tuple[str, bool], float]] = ({}, {})

    def read(self, now: float, powers: dict[str, float | None], supply_w: float | None) -> dict[str, Any]:
        """{"grid_w", "phases", "direction"} — + export / − import, None where it is not known.

        powers — what the meter shows per phase (or {"total": W}); supply_w — what the house could
        sell now: the production and the battery's discharge, None — unknown.
        """
        self.signed = self.signed or any(w is not None and w < 0 for w in powers.values())
        if self.signed:
            return _result({p: None if w is None else -w for p, w in powers.items()})
        if None not in powers.values():  # a sum without one of the phases says nothing about the energy
            self._log.append((now, dict(powers), supply_w))
        while self._log and now - self._log[0][0] > 2 * LATE_S:
            self._log.popleft()
        self._compare(tuple(powers))
        if supply_w is not None and supply_w < _IDLE_W:
            return _result(_flow(powers, supply_w, _Way(())))
        way = self._balanced(now, tuple(powers)) or self._best()
        return _result(dict.fromkeys(powers) if way is None else _flow(powers, supply_w, way))

    def _reports(self) -> list[float]:
        """When the meter reported: the steps of both counters, those of one report taken together."""
        reports: list[float] = []
        for ts in sorted({*self.imported.steps, *self.exported.steps}):
            if reports and ts - reports[-1] < _SAME_REPORT_S:
                reports[-1] = ts
            else:
                reports.append(ts)
        return reports

    def _compare(self, phases: tuple[str, ...]) -> None:
        """Each way against what was counted between the last two reports."""
        if self.imported.started is None or self.exported.started is None:
            self._forget()
            return
        reports, started = self._reports(), max(self.imported.started, self.exported.started)
        if len(reports) == 1 and reports[0] - started >= WINDOW_S:
            reports.insert(0, started)  # watched for long enough: it was growing since then
        if len(reports) < 2:
            if not reports:
                self._forget()
            return
        start, end = reports[-2:]
        if self._judged != start:  # a new report; a late step of the same one is compared once more
            self._judged, self._before = start, (dict(self._ways), dict(self._kinds))
        ways, kinds = self._before
        bought, sold = self.imported.between(start, end), self.exported.between(start, end)
        off = self._off(phases, start, end, sold - bought)
        if not off:
            return
        for way in off:
            quiet = (0 if sold else len(way.selling)) + (0 if bought else len(phases) - len(way.selling))
            off[way] += _QUIET_WH * quiet + (_BLIND_WH if way.blind else 0.0)
        self._ways = {way: ways.get(way, 0.0) * _FORGET_WAY + wh for way, wh in off.items()}
        self._kinds = {
            kind: kinds.get(kind, 0.0) * _FORGET_KIND + min(wh for way, wh in off.items() if way.kind == kind)
            for kind in {way.kind for way in off}}

    def _forget(self) -> None:
        self._judged, self._ways = None, {}  # the kind of inverter stays the same

    def _off(self, phases: tuple[str, ...], start: float, end: float, counted_wh: float) -> dict[_Way, float]:
        """How far each way is from the energy that was counted, Wh; {} — no power was read to compare with."""
        log = [entry for entry in self._log if start <= entry[0] <= end] or list(self._log)[-1:]
        if not log:
            return {}
        return {way: abs(sum(sum(_flow(powers, supply, way).values()) for _, powers, supply in log)
                         / len(log) * (end - start) / 3600 - counted_wh) for way in _all_ways(phases)}

    def _balanced(self, now: float, phases: tuple[str, ...]) -> _Way | None:
        """Nothing is counted either way: the phases that sell give the others what they need."""
        if self.imported.started is None or self.exported.started is None:
            return None
        since = max([self.imported.started, self.exported.started, *self._reports()[-1:]])
        if now - since < LATE_S:
            return None
        off = self._off(phases, now - LATE_S, now, 0.0)
        way = min(off, key=lambda w: off[w], default=None)
        return way if way and off[way] <= _BALANCED_WH else None  # else the counters are late after all

    def _best(self) -> _Way | None:
        if not self._ways:
            return None
        kind = min(self._kinds, key=lambda k: self._kinds[k])
        return min((way for way in self._ways if way.kind == kind), key=lambda w: self._ways[w])


def _all_ways(phases: tuple[str, ...]) -> list[_Way]:
    return [_Way(selling, fed, blind) for blind in (False, True) for selling, fed in (
        *((s, "") for n in range(len(phases) + 1) for s in combinations(phases, n)),
        *((s, p) for p in phases for s in ((), (p,))))]


def _flow(powers: dict[str, Any], supply_w: float | None, way: _Way) -> dict[str, Any]:
    """The phases with a sign, + export / − import."""
    limit = float("inf")
    if supply_w is not None and supply_w < _IDLE_W:
        limit = -1.0
    elif supply_w is not None and not way.blind:
        limit = (supply_w * 1.1 if way.fed else supply_w / len(powers) * _MARGIN) + _MARGIN_W
    return {p: None if w is None else w if p in way.selling and w <= limit else -w for p, w in powers.items()}


def _result(phases: dict[str, float | None]) -> dict[str, Any]:
    total = None if not phases or any(w is None for w in phases.values()) else round(sum(phases.values()))
    return {"grid_w": total, "direction": None if total is None else "export" if total > 0 else "import",
            "phases": {p: None if w is None else round(w) for p, w in phases.items() if p in PHASES}}


# ── settings "meter" ──


def counters(cfg: dict[str, Any] | None) -> tuple[str, str]:
    """(import, export) counter entities; an external statistic (eLicznik) has no state to watch."""
    cfg = cfg or {}

    def pick(own: str, energy: str) -> str:
        return next((str(e) for e in (cfg.get(own), cfg.get(energy)) if str(e or "").startswith("sensor.")), "")

    return pick("import_counter", "energy_stat"), pick("export_counter", "export_stat")


def power_entities(cfg: dict[str, Any] | None) -> dict[str, str]:
    """{"l1": entity, …} or {"total": entity} of a meter without a sign, {} — not such a meter."""
    cfg = cfg or {}
    if cfg.get("power_sign") != UNSIGNED:
        return {}
    phases = {p: str(cfg[f"power_{p}"]) for p in PHASES if cfg.get(f"power_{p}")}
    return phases or ({"total": str(cfg["power_entity"])} if cfg.get("power_entity") else {})
