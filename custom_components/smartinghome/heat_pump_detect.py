# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Finding a heat pump among Home Assistant's entities — pure logic, no Home Assistant imports.

A heat pump comes to Home Assistant through many integrations (TECH eModul, Panasonic, Daikin,
Viessmann, NIBE, Modbus templates…) and each names its readings its own way, in Polish or English.
What they share is the meaning of the names, so every role of the panel ("hot-water temperature",
"electric power", "hot-water set-point"…) has a list of words that describe it and the kind of entity
it can be. The result is a proposal: the owner sees it in the settings and can change every row.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

TEMP = ("°c", "°f", "k")
POWER = ("w", "kw")
ENERGY = ("wh", "kwh", "mwh")
FLOW = ("l/h", "l/min", "m³/h", "m3/h")
SPEED = ("hz", "%", "rpm", "obr/min")
MINUTES = ("min", "s")
ANY = None          # any unit
NONE = ("",)        # only without a unit

_TARGET = r"zadan|target|set ?point|nastaw|docelow"
_DHW = r"c ?w ?u\b|cwu|dhw|hot water|domestic|\btank\b|zasobnik|warmwasser"
_BUFFER = r"bufor|buffer"
_NOT_NOW = r"minimal|minimum|maks|\bmax|total|calkowit|\blacz|suma|today|dzis|average|sredni"


@dataclass(frozen=True)
class Rule:
    """Which entity can play a role: domains, units, words (best first) and words that rule it out."""

    domains: tuple[str, ...]
    words: tuple[str, ...]
    units: tuple[str, ...] | None = ANY
    never: str = ""


_SENSOR = ("sensor",)
_FLAG = ("binary_sensor", "sensor")
_NUMBER = ("number", "input_number")
_SWITCH = ("switch", "input_boolean")

READINGS: dict[str, Rule] = {
    "outdoor": Rule(_SENSOR, (r"zewnetrzn|outdoor|outside|aussen", r"ambient"), TEMP,
                    _TARGET + r"|sredni|average|mean|wylacz|limit"),
    "dhw": Rule(_SENSOR, (_DHW,), TEMP, _TARGET + "|hister|hyst|" + _BUFFER),
    "dhw_target": Rule(_SENSOR, (rf"(?:{_DHW}).*(?:{_TARGET})|(?:{_TARGET}).*(?:{_DHW})",), TEMP, _BUFFER),
    "buffer_top": Rule(_SENSOR, (r"bufor\w* gor|buffer.*(?:top|upper)", _BUFFER), TEMP, _TARGET + r"|doln|bottom|lower"),
    "buffer_bottom": Rule(_SENSOR, (r"bufor\w* dol|buffer.*(?:bottom|lower)",), TEMP, _TARGET),
    "supply": Rule(_SENSOR, (r"zasilan|supply|outlet|leaving|\blwt\b|vorlauf", r"flow temp"), TEMP,
                   _TARGET + r"|doln\w* zrod|brine|source|dhw|cwu|discharge|gazu"),
    "return": Rule(_SENSOR, (r"powrot|return|inlet|entering|rucklauf",), TEMP,
                   _TARGET + r"|doln\w* zrod|brine|source|dhw|cwu|suction|gazu"),
    "source_in": Rule(_SENSOR, (r"(?:doln\w* zrod|brine|source).*(?:wejsc|zasil|\bin\b|inlet)",
                                r"(?:wejsc|zasil|inlet).*(?:doln\w* zrod|brine|source)"), TEMP, _TARGET),
    "source_out": Rule(_SENSOR, (r"(?:doln\w* zrod|brine|source).*(?:wyjsc|powrot|\bout\b|outlet)",
                                 r"(?:wyjsc|powrot|outlet).*(?:doln\w* zrod|brine|source)"), TEMP, _TARGET),
    "room": Rule(_SENSOR, (r"pokoj|\broom|wewnetrzn|indoor|inside",), TEMP, _TARGET),
    "heating_target": Rule(_SENSOR, (
        rf"(?:{_TARGET}).*(?:{_BUFFER}|zasilan|supply|flow|heating|ogrzew)|(?:{_BUFFER}|zasilan|supply|flow|heating|ogrzew).*(?:{_TARGET})",),
        TEMP, rf"chlodz|cool|{_DHW}"),
    "flow": Rule(_SENSOR, (r"przeplyw|flow",), FLOW),
    "power_el": Rule(_SENSOR, (r"moc elektr|moc pob|pobor mocy|power consum|consumed power|electric\w* power",
                               r"input power|compressor power|consumption"), POWER, r"moc grzew|produc|output"),
    "power_heat": Rule(_SENSOR, (r"moc grzew|moc ciepl|power produc|heat\w* (?:power|output|capacity)|thermal",), POWER,
                       r"consum|pobor|elektr|\binput\b"),
    "energy_el": Rule(_SENSOR, (r"energi\w* elektr|energy consum|consumed energy|electric\w* energy",
                                r"energi\w* pob|zuzyci|consumption"), ENERGY, r"produc|grzewcz|wytworz|thermal"),
    "energy_heat": Rule(_SENSOR, (r"ciepl\w* wytworz|energi\w* (?:ciepl|grzew|wytworz)|energy produc|produced energy",
                                  r"heat\w* energy|thermal"), ENERGY, r"consum|elektr|pobran"),
    "cop": Rule(_SENSOR, (r"\bcop\b",), NONE),
    "compressor": Rule(_FLAG, (r"sprezark|compressor|verdichter",), (*NONE, *SPEED),
                       r"czas|time|temp|blok|count|minimal|hours|start|current|model|power"),
    # minutes of the present run and pause — not the hours since the pump was installed
    "run_time": Rule(_SENSOR, (r"czas pracy spr|compressor.*(?:run ?time|running time|on time)",), MINUTES, _NOT_NOW),
    "idle_time": Rule(_SENSOR, (r"czas postoju|compressor.*(?:idle time|standstill|off time)",), MINUTES, _NOT_NOW),
    "defrost": Rule(_FLAG, (r"odszran|defrost|abtau", r"rozmraz|zawor odwrac|reversing valve"), NONE, r"\btac|tray"),
    "fan": Rule(_SENSOR, (r"wentylator|\bfan\b",), SPEED, r"blok|wybieg"),
    "circ_pump": Rule(_FLAG, (r"pomp\w* (?:gorn|obieg|ladow)|circulat\w* pump|water pump|pump (?:speed|duty)",), (*NONE, *SPEED)),
    "valve": Rule(_FLAG, (r"zawor\w*.*(?:cwu|bufor)|(?:3|three|trzy)\W?(?:way|drog)",), NONE, r"\bevi\b|odwrac"),
    "heater_dhw": Rule(_FLAG, (r"grzalk\w* (?:cwu|c w u|zasob)|(?:dhw|tank|water).*heater|booster heater",), (*NONE, "%"),
                       r"karter|crank"),
    "heater_buffer": Rule(_FLAG, (r"grzalk\w* (?:bufor|co\b|ogrzew)|(?:backup|back up|auxiliary|room) heater",
                                  r"electric heater|grzalk"), (*NONE, "%"), rf"karter|crank|tac|{_DHW}"),
    "disinfection": Rule(_FLAG, (r"dezynfek|legionel|disinfect|steriliz",), NONE),
    "blocked": Rule(("binary_sensor",), (r"blokada pracy|operation block|lockout",)),
    "sg_contact": Rule(("binary_sensor",), (r"styk sg|sg\W?ready",)),
    "model": Rule(_SENSOR, (r"\bmodel",), NONE),
}

CONTROLS: dict[str, Rule] = {
    "set_power": Rule(_SWITCH, (r"^praca\b|^power\b|^on off\b|^operation\b|^(?:heat pump|pompa ciepla)\b",), ANY,
                      r"harmonogram|schedule|quiet|cich"),
    "set_dhw_on": Rule(_SWITCH, (r"^(?:cwu|c w u|dhw|hot water|domestic hot water)\b",), ANY,
                       r"prioryt|harmonogram|schedule|force|boost|pump"),
    "set_heating_on": Rule(_SWITCH, (r"^(?:ogrzewanie|heating|space heating)\b",), ANY, r"harmonogram|schedule|limit"),
    "set_dhw_priority": Rule(_SWITCH, (rf"prioryt.*(?:{_DHW})|(?:{_DHW}).*priority",)),
    "set_dhw_temp": Rule((*_NUMBER, "water_heater", "climate"),
                         (rf"(?:{_DHW}).*(?:{_TARGET})|(?:{_TARGET}).*(?:{_DHW})", _DHW), ANY, r"hister|hyst|chlodz|cool|limit"),
    "set_dhw_hyst": Rule(_NUMBER, (rf"hister.*(?:{_DHW})|(?:{_DHW}).*(?:hister|hyst)",)),
    "set_heating_temp": Rule((*_NUMBER, "climate"), (
        rf"(?:ogrzew|heating|{_BUFFER}|zasilan|supply|flow).*(?:{_TARGET})|(?:{_TARGET}).*(?:ogrzew|heating|{_BUFFER}|zasilan|supply|flow)",
        r"\bzone|stref|obieg|circuit|heating|ogrzew"), ANY, rf"hister|hyst|chlodz|cool|wylacz|limit|shift|przesun|{_DHW}"),
    "set_heating_shift": Rule(_NUMBER, (r"przesun\w*|rownoleg|curve.*(?:shift|offset|parallel)|(?:shift|offset).*curve",), ANY,
                              r"chlodz|cool"),
    "set_heating_mode": Rule(("select", "input_select"), (r"(?:ogrzew|heating).*(?:tryb|mode)|(?:tryb|mode).*(?:ogrzew|heating)",),
                             ANY, r"chlodz|cool"),
    "set_heating_off_above": Rule(_NUMBER, (r"wylaczen\w* ogrzew|ogrzew.*wylaczen|heating (?:off|limit)|summer (?:limit|temp)",), ANY,
                                  r"chlodz|cool"),
}
RULES: dict[str, Rule] = {**READINGS, **CONTROLS}

# Entities of the pump that mean trouble when they are on
_FAULT = re.compile(r"brak przeplywu|no flow|blokada presostat|pressure switch|\balarm|\bblad|\berror|\bfault|awari")
_PUMP = re.compile(r"pomp\w* ciepl|heat ?pump|warmepumpe")
_METER = re.compile(r"pomp\w* ciepl|heat ?pump|warmepumpe|podlicznik")
_PL = str.maketrans("ąćęłńóśźżäöüß", "acelnoszzaous")

WATER_ROLES = ("dhw", "buffer_top", "supply", "return", "set_dhw_temp")
PUMP_ROLES = ("compressor", "defrost", "cop", "power_heat")


def plain(text: Any) -> str:
    """Lower case without Polish letters and punctuation: "C.W.U." → "c w u"."""
    return re.sub(r"[^a-z0-9%]+", " ", str(text or "").lower().translate(_PL)).strip()


def _domain(row: dict[str, Any]) -> str:
    return str(row["entity_id"]).split(".", 1)[0]


def _usable(row: dict[str, Any]) -> bool:
    if row.get("disabled") or row.get("platform") == "smartinghome":
        return False
    # TECH eModul adds to every tile a "running" flag of the tile itself — it says nothing about the pump
    return not (row.get("platform") == "tech" and str(row.get("unique_id") or "").endswith("_tile_status"))


def _fit(row: dict[str, Any], rule: Rule) -> tuple[int, int, int] | None:
    """How well an entity fits a role (smaller = better), None when it does not."""
    domain = _domain(row)
    if domain not in rule.domains:
        return None
    unit = str(row.get("unit") or "").lower()
    if rule.units is not ANY and domain == "sensor" and unit not in rule.units:
        return None
    texts = [plain(row.get("name")), plain(row.get("translation_key")), plain(str(row["entity_id"]).split(".", 1)[-1])]
    if rule.never and any(re.search(rule.never, t) for t in texts[:2] if t):
        return None
    for source, text in enumerate(texts):
        if not text or (source == 2 and rule.never and re.search(rule.never, text)):
            continue
        for rank, words in enumerate(rule.words):
            if re.search(words, text):
                return rule.domains.index(domain) if domain not in ("sensor", "binary_sensor") else 0, rank * 3 + source, len(text)
    return None


def _assign(rows: list[dict[str, Any]]) -> dict[str, str]:
    """Each role gets the entity that fits it best; a reading plays one role, an entity is never used twice."""
    used: set[str] = set()
    out: dict[str, str] = {}
    for role, rule in RULES.items():
        fits = [(fit, r["entity_id"]) for r in rows if r["entity_id"] not in used and (fit := _fit(r, rule)) is not None]
        out[role] = min(fits)[1] if fits else ""
        if fits:
            used.add(out[role])
    return out


def _groups(rows: list[dict[str, Any]]) -> Iterable[tuple[str, list[dict[str, Any]]]]:
    """Entities of one installation: a config entry with everything else that hangs on its devices
    (e.g. an energy helper made by the owner)."""
    entries: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if r.get("config_entry_id"):
            entries.setdefault(r["config_entry_id"], []).append(r)
    for entry in sorted(entries):
        devices = {r.get("device_id") for r in entries[entry] if r.get("device_id")}
        ids = {r["entity_id"] for r in entries[entry]}
        yield entry, [r for r in rows if r["entity_id"] in ids or (r.get("device_id") and r.get("device_id") in devices)]


def detect(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The heat pump of this house: {platform, entities: role → entity_id, faults, candidates} or None.

    A heat pump heats water and has a compressor. Either alone is not enough: an air conditioner has a
    compressor (and is often called a heat pump), a boiler room with a solid-fuel boiler has the water.
    """
    rows = sorted((r for r in rows if _usable(r)), key=lambda r: r["entity_id"])
    best: tuple[int, str, dict[str, str], list[dict[str, Any]]] | None = None
    for entry, group in _groups(rows):
        found = _assign(group)
        water = any(found[r] for r in WATER_ROLES)
        pump = any(found[r] for r in PUMP_ROLES) or any(_PUMP.search(plain(r.get("device_text"))) for r in group)
        score = sum(1 for e in found.values() if e)
        if water and pump and score >= 4 and (best is None or score > best[0]):
            best = (score, entry, found, group)
    if best is None:
        return None
    _score, entry, found, group = best
    taken, inside = set(found.values()), {r["entity_id"] for r in group}
    faults = [r["entity_id"] for r in group if _domain(r) == "binary_sensor" and r["entity_id"] not in taken
              and (_FAULT.search(plain(r.get("name"))) or r.get("device_class") == "problem")]
    others = [r for r in rows if r["entity_id"] not in inside and _domain(r) == "sensor"
              and _METER.search(plain(f"{r.get('name')} {r['entity_id'].split('.', 1)[-1]}"))]
    platform = next(r["platform"] for r in group if r.get("config_entry_id") == entry)
    return {
        "platform": platform,
        "device_id": next((r["device_id"] for r in group if r.get("config_entry_id") == entry and r.get("device_id")), ""),
        # a meter in front of the pump measures more than the pump says (heaters, circulation pumps) —
        # it changes the costs, so it is proposed and the owner confirms it
        "entities": {**found, "meter_energy": "", "meter_power": ""},
        "faults": faults,
        "candidates": {
            "meter_energy": [r["entity_id"] for r in others if str(r.get("unit") or "").lower() in ENERGY],
            "meter_power": [r["entity_id"] for r in others if str(r.get("unit") or "").lower() in POWER],
        },
    }
