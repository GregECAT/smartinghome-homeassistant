# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""A grid meter that reports how much power flows, but not which way (no Home Assistant imports).

Many Tuya meters send the power of a phase without a sign (frame of 8 bytes: voltage, current, power).
What they do know is the energy: one counter for the import, one for the export, reported every
~5 minutes in steps of 0.01 kWh. The direction comes from there:

- the two counters together say how much power flowed lately, and which way;
- a phase can only sell what the inverter gives it, so a bigger power on it is bought. A three-phase
  inverter gives each phase a third, a single-phase one everything to one phase;
- of all the splits that are possible that way the one nearest to the counters is taken. Which kind of
  inverter (and which phase) agrees with them best is remembered, reading after reading;
- with nothing produced the house can only buy — known at once, also right after a restart. In daylight
  the direction is unknown (None, never a guess) until the counters have reported twice, ~10 minutes.

A meter that has ever shown a minus knows the direction itself (Tuya frame v02): its sign is used.
"""

from __future__ import annotations

from collections import deque
from itertools import combinations
from typing import Any

PHASES = ("l1", "l2", "l3")
UNSIGNED = "unsigned"  # settings "meter".power_sign

WINDOW_S = 360.0  # the counters of a flowing power are reported more often than this
_SAME_REPORT_S = 60.0  # two steps closer than this belong to one report
_IDLE_W = 50.0  # below this the inverter gives nothing worth selling
_MARGIN, _MARGIN_W = 1.3, 100.0  # phases are never fed equally, and PV and meter are read at other moments
_FORGET = 0.995  # how long the comparison with the counters is remembered (per reading)


class Counter:
    """One energy counter (kWh) and the average power between its last two reports."""

    def __init__(self) -> None:
        self._reports: deque[tuple[float, float]] = deque(maxlen=8)
        self._started: tuple[float, float] | None = None
        self._rate: float | None = None
        self._seen: float | None = None

    def feed(self, ts: float, kwh: float | None, seen: float | None = None) -> None:
        """ts — when the value appeared; seen — when it was looked at (a counter nobody could read for
        long, e.g. the cloud was away, starts again: its step says nothing about the power now)."""
        if kwh is None:
            return
        if seen is not None:
            if self._seen is not None and seen - self._seen > WINDOW_S:
                self._reports.clear()
                self._started = None
            self._seen = seen
        last = self._reports[-1] if self._reports else self._started
        if last is None or kwh < last[1]:  # the first reading, or a meter that was replaced
            self._reports.clear()
            self._started, self._rate = (ts, kwh), None
            return
        if kwh == last[1]:
            return
        before = next((r for r in reversed(self._reports) if ts - r[0] >= _SAME_REPORT_S), None)
        if before is None and self._started is not None and ts - self._started[0] >= WINDOW_S:
            before = self._started
        # A step after a pause was not growing all that time: it is one report like any other
        self._rate = None if before is None else (kwh - before[1]) * 3.6e6 / min(ts - before[0], WINDOW_S)
        self._reports.append((ts, kwh))

    def rate_w(self, now: float) -> float | None:
        """Average power, 0 — the counter stands still, None — not known yet."""
        last = self._reports[-1] if self._reports else self._started
        if last is None:
            return None
        return 0.0 if now - last[0] >= WINDOW_S else self._rate


class UnsignedMeter:
    """Direction of the power, reading by reading."""

    def __init__(self) -> None:
        self.imported, self.exported = Counter(), Counter()
        self.signed = False
        self._off: dict[str, float] = {}  # kind of inverter → how far from the counters it has been

    def read(self, now: float, powers: dict[str, float | None], supply_w: float | None) -> dict[str, Any]:
        """{"grid_w", "phases", "direction"} — + export / − import, None where it is not known.

        powers — what the meter shows per phase (or {"total": W}); supply_w — what the house could
        sell now: the production and the battery's discharge, None — unknown.
        """
        self.signed = self.signed or any(w is not None and w < 0 for w in powers.values())
        if self.signed:
            return _result({p: None if w is None else -w for p, w in powers.items()})
        if supply_w is not None and supply_w < _IDLE_W:
            return _result(_split(powers, ()))
        bought, sold = self.imported.rate_w(now), self.exported.rate_w(now)
        if bought is None or sold is None:
            return _result(dict.fromkeys(powers))
        return _result(_split(powers, self._selling(powers, supply_w, sold - bought)))

    def _selling(self, powers: dict[str, float | None], supply_w: float | None, flow_w: float) -> tuple[str, ...]:
        """The phases that sell."""
        known = {p: w for p, w in powers.items() if w is not None}
        whole = float("inf") if supply_w is None else supply_w

        def nearest(splits: list[tuple[str, ...]]) -> tuple[float, tuple[str, ...]]:
            return min((abs(sum(_split(known, s).values()) - flow_w), s) for s in splits)

        fed = [p for p, w in known.items() if w <= whole / len(powers) * _MARGIN + _MARGIN_W]
        kinds = {"every phase": nearest([s for n in range(len(fed) + 1) for s in combinations(fed, n)])}
        for phase, w in known.items():
            kinds[phase] = nearest([(), (phase,)] if w <= whole * 1.1 + _MARGIN_W else [()])
        for kind, found in kinds.items():
            self._off[kind] = self._off.get(kind, 0.0) * _FORGET + found[0]
        return kinds[min(kinds, key=lambda kind: self._off[kind])][1]


def _split(powers: dict[str, float | None], selling: tuple[str, ...]) -> dict[str, float | None]:
    return {p: None if w is None else w if p in selling else -w for p, w in powers.items()}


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
