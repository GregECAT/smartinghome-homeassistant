"""One day of the load layers (W4, W4b, W5) on the real controller, with Home Assistant faked.

Shared by test_managed_loads.py; kept free of anything newer than v1.121.0, so the same file
runs on that release — that is where the expected commands in the test were recorded.
"""
from __future__ import annotations

import asyncio
import time
import types
from datetime import datetime, timedelta

BOILER, AC, SOCKET = "switch.bojler_3800", "switch.klimatyzacja_socket_1", "switch.drugie_gniazdko"


class States:
    def __init__(self, states):
        self.states = dict(states)

    def get(self, entity_id):
        if entity_id not in self.states:
            return None
        return types.SimpleNamespace(entity_id=entity_id, state=self.states[entity_id], attributes={})

    def async_all(self, domain=None):
        return [self.get(e) for e in self.states if domain is None or e.startswith(f"{domain}.")]


class Hass:
    """Executes turn_on / turn_off on the entities that exist; records every command to a load."""

    def __init__(self, states, clock):
        self.states = States(states)
        self.commands: list[tuple[str, str, str]] = []
        self.data: dict = {}
        self.bus = types.SimpleNamespace(async_fire=lambda *a, **k: None)
        self.services = types.SimpleNamespace(async_call=self._call, has_service=lambda *a: False)
        self._clock = clock

    async def _call(self, domain, service, data=None, blocking=False, **_kw):
        entity = (data or {}).get("entity_id")
        if service not in ("turn_on", "turn_off") or not isinstance(entity, str):
            return
        self.commands.append((self._clock.now.strftime("%H:%M"), f"{domain}.{service}", entity))
        if entity in self.states.states:
            self.states.states[entity] = service.removeprefix("turn_")

    async def async_add_executor_job(self, func, *args):
        return func(*args)

    def async_create_task(self, coro):
        coro.close()


class Clock:
    now = datetime(2026, 12, 14, 11)  # a Monday, G13 winter: peaks 7–13 and 16–21


def _data(const, **kw):
    v = {"pv": 0, "load": 500, "grid": -500, "soc": 100, "battery": 0, "volts": 238, **kw}
    return {
        const.SENSOR_PV_POWER: v["pv"], const.SENSOR_LOAD_TOTAL: v["load"],
        const.SENSOR_GRID_POWER_TOTAL: v["grid"], const.SENSOR_BATTERY_SOC: v["soc"],
        const.SENSOR_BATTERY_POWER: v["battery"], const.SENSOR_GRID_VOLTAGE_L1: v["volts"],
        const.SENSOR_GRID_VOLTAGE_L2: 236, const.SENSOR_GRID_VOLTAGE_L3: 236,
        const.SENSOR_RCE_PRICE: 300, "tariff_type": "g13", "energy_provider": "tauron",
    }


# (from, to, readings, what the household does at the start)
DAY = [
    ("11:00", "11:20", {"pv": 7000, "load": 800, "grid": 6200}, {}),                    # sun, battery full
    ("11:20", "11:40", {"pv": 400, "load": 4800, "grid": -4400}, {}),                   # clouds
    ("12:00", "12:30", {"pv": 4000, "load": 800, "grid": 3200, "volts": 253.5}, {}),    # high voltage
    ("12:30", "13:00", {"pv": 100, "load": 4800, "grid": -4700}, {}),
    ("16:30", "17:00", {"pv": 0, "load": 6500, "grid": -2800, "battery": 3700, "soc": 80},
     {BOILER: "on", AC: "on", SOCKET: "on"}),                                          # evening peak
    ("21:00", "21:10", {"pv": 0, "load": 900, "grid": -900, "soc": 40}, {}),            # cheap again
]


def runs(commands: list[tuple[str, str, str]]) -> list[tuple[str, str, str, int]]:
    """Repeats of one command to one load in a row → (first time, service, load, how many)."""
    out: list[list] = []
    open_run: dict[str, list] = {}
    for at, service, entity in commands:
        run = open_run.get(entity)
        if run and run[1] == service:
            run[3] += 1
        else:
            open_run[entity] = [at, service, entity, 1]
            out.append(open_run[entity])
    return [tuple(r) for r in out]


def run_day(mods, monkeypatch, settings: dict, entities: dict) -> tuple[list, list, object]:
    """→ (commands to loads, decision log of the load layers, controller)."""
    sc, em_mod, io, const = mods
    clock = Clock()
    base = datetime(2026, 12, 14, 11)

    class _Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(*clock.now.timetuple()[:6])

    store = settings

    async def _read(_hass):
        return dict(store)

    async def _write(_hass, updates):
        store.update(updates)

    monkeypatch.setattr(io, "read_async", _read)
    monkeypatch.setattr(io, "write_async", _write)
    monkeypatch.setattr(io, "read_sync", lambda _hass: dict(store))
    monkeypatch.setattr(io, "write_sync", lambda _hass, updates: store.update(updates))
    monkeypatch.setattr(sc, "datetime", _Now)
    monkeypatch.setattr(sc, "dt_util", types.SimpleNamespace(now=lambda: clock.now))
    monkeypatch.setattr(time, "time", lambda: 1_790_000_000 + (clock.now - base).total_seconds())

    hass = Hass(entities, clock)
    em = em_mod.EnergyManager(hass, "dev1")
    em._started -= 600  # past the start-up grace

    async def _no_inverter(*_a, **_k):
        return None

    for name in ("charge_pv_only", "charge_from_grid", "battery_to_home", "set_general_mode", "set_export_cap",
                 "_enable_charging", "_disable_charging", "_set_dod", "battery_hold", "_set_export_limit"):
        setattr(em, name, _no_inverter)
    em.current_export_limit = lambda: 10000
    em._goodwe_entity_ids = lambda _domain: []
    c = sc.StrategyController(hass, em)
    c._enabled, c._active_strategy = True, sc.AutopilotStrategy.MAX_SELF_CONSUMPTION
    c._grid_cfg_ts = time.time() + 1e6
    c._record_voltage_event = _no_inverter
    c._max_log_entries = 10_000

    async def _day():
        for start, end, readings, household in DAY:
            h, m = map(int, start.split(":"))
            clock.now = base.replace(hour=h, minute=m)
            for entity, state in household.items():
                if entity in hass.states.states:
                    hass.states.states[entity] = state
            h, m = map(int, end.split(":"))
            while clock.now < base.replace(hour=h, minute=m):
                await c.execute_tick(_data(const, **readings))
                clock.now += timedelta(seconds=30)

    asyncio.run(_day())
    log = [f"{e['time'][:5]} {e['message']}" for e in c._decision_log if e["message"].startswith(("W4", "W5"))]
    return hass.commands, log, c
