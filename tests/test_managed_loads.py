"""Loads switched by the Autopilot come from the installation's settings (2026-12-13).

Until v1.121.0 the code named three switches from its author's house, so every customer's
Autopilot sent commands to somebody else's boiler, air conditioning and socket. That house
relied on those defaults and updates itself at night: the day below was recorded on v1.121.0
and must come out the same after the update, with nobody touching the settings.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import json
import re
import types
from datetime import datetime
from pathlib import Path

import managed_loads_day
import pytest
from ha_stub_import import load
from managed_loads_day import AC, BOILER, SOCKET, Clock, Hass, run_day, runs

PKG = "smartinghome_loads"
ml = load(PKG, "managed_loads")[0]
sc, em_mod, io, const, ia, eng, ws, _heating = MODS = load(
    PKG, "strategy_controller", "energy_manager", "settings_io", "const", "inverter_agent",
    "autopilot_engine", "ws_api", "heating_ha",
)
COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "smartinghome"

OFF = {BOILER: "off", AC: "off", SOCKET: "off"}
USED = {"inverter_brand": "goodwe"}  # written on every start: an installation that already ran
AUTHOR = {  # what the author's installation has saved — nothing about the AC, the socket and W5
    **USED,
    "boiler_surplus": {"enabled": True, "entity": BOILER, "window": [10, 16], "min_soc": 98, "min_export_w": 2000},
    "boiler_surplus_owned": False,
}
LEGACY = {**USED, "voltage_guard": {"enabled": False}, "boiler_surplus": {"enabled": False}}


def _upgrade(settings: dict, *present: str) -> dict:
    """The settings after the update has started in a house that has these entities."""
    settings = dict(settings)
    settings.update(ml.migrate(settings, lambda entity: entity in present))
    return settings


def _day(monkeypatch, settings, entities):
    commands, log, controller = run_day(MODS[:4], monkeypatch, settings, entities)
    return runs(commands), log, controller


# ── the author's installation: the same day before and after the update ──

DAY_COMMANDS = [
    ("11:00", "switch.turn_on", AC, 20),
    ("11:00", "switch.turn_on", SOCKET, 20),
    ("11:03", "homeassistant.turn_on", BOILER, 1),
    ("11:22", "switch.turn_off", AC, 1),
    ("11:22", "switch.turn_off", SOCKET, 2),
    ("11:22", "homeassistant.turn_off", BOILER, 1),
    ("12:00", "switch.turn_on", AC, 30),
    ("12:03", "homeassistant.turn_on", BOILER, 1),
    ("12:32", "switch.turn_off", AC, 1),
    ("12:32", "homeassistant.turn_off", BOILER, 1),
    ("16:31", "homeassistant.turn_off", SOCKET, 1),
    ("21:00", "homeassistant.turn_on", SOCKET, 1),
]
VOLTAGE_LOG = [
    "12:07 W4: ⚡ 253.5 V (śr. 10 min) przy eksporcie 3200 W — ograniczam oddawanie do 2200 W, "
    "żeby falownik się nie wyłączył",
    "12:40 W4: ⚡ napięcie spadło do 238.0 V (śr. 10 min) — podnoszę limit oddawania do 1500 W",
    "12:50 W4: ⚡ napięcie spadło do 238.0 V (śr. 10 min) — limit oddawania przywrócony",
]
DAY_LOG = [
    "11:00 W4: ☀️ Nadwyżka 6200W — T3: AC+gniazdko",
    "11:03 W4b: 🔥 Bojler włączony — bateria 100%, do sieci 6200 W — grzeję wodę z nadwyżki PV",
    "11:15 W4: ☀️ Nadwyżka 6200W — T3: AC+gniazdko",
    "11:22 W4: Nadwyżka PV się skończyła (4400 W z sieci) — wyłączanie odbiorników",
    "11:22 W4b: ⏹️ Bojler wyłączony — dom bierze 4400 W z sieci",
    "12:00 W4: ☀️ Nadwyżka 3200W — T2: AC",
    "12:03 W4b: 🔥 Bojler włączony — bateria 100%, do sieci 3200 W — grzeję wodę z nadwyżki PV",
    VOLTAGE_LOG[0],
    "12:15 W4: ☀️ Nadwyżka 3200W — T2: AC",
    "12:32 W4: Nadwyżka PV się skończyła (4700 W z sieci) — wyłączanie odbiorników",
    "12:32 W4b: ⏹️ Bojler wyłączony — dom bierze 4700 W z sieci",
    *VOLTAGE_LOG[1:],
    "16:31 W5: ⏸️ Grzejnik wyłączony — szczyt — dom 2800 W z sieci ponad moc baterii, "
    "wyłączam Grzejnik do końca szczytu",
    "21:00 W5: ▶️ Grzejnik włączony — koniec szczytu",
]
LEGACY_COMMANDS = [
    ("11:00", "switch.turn_on", AC, 20),
    ("11:00", "switch.turn_on", SOCKET, 20),
    ("11:01", "switch.turn_on", BOILER, 19),
    ("11:22", "switch.turn_off", BOILER, 1),
    ("11:22", "switch.turn_off", AC, 1),
    ("11:22", "switch.turn_off", SOCKET, 2),
    ("12:00", "switch.turn_on", BOILER, 60),
    ("12:00", "switch.turn_on", AC, 60),
    ("12:30", "switch.turn_off", BOILER, 2),
    ("12:30", "switch.turn_off", AC, 2),
    ("16:31", "homeassistant.turn_off", SOCKET, 1),
    ("21:00", "homeassistant.turn_on", SOCKET, 1),
]


@pytest.mark.parametrize("settings", [AUTHOR, USED], ids=["saved boiler", "nothing saved"])
def test_the_day_is_the_same_after_the_update(monkeypatch, settings):
    commands, log, _ = _day(monkeypatch, _upgrade(settings, *OFF), OFF)
    assert commands == DAY_COMMANDS
    assert log == DAY_LOG


def test_loads_switched_by_the_cascades_are_the_same_after_the_update(monkeypatch):
    """Voltage guard and W4b switched off in the panel: the W4 cascades own the boiler too."""
    commands, _, _ = _day(monkeypatch, _upgrade(LEGACY, *OFF), OFF)
    # v1.121.0 learned a minute after the start that the boiler is the cascades' — now at once
    at_once = {("11:00", "switch.turn_on", BOILER, 20): ("11:01", "switch.turn_on", BOILER, 19)}
    assert sorted(at_once.get(c, c) for c in commands) == sorted(LEGACY_COMMANDS)


def test_restart_while_the_boiler_plug_is_offline_keeps_the_day(monkeypatch):
    """The cloud plug was unavailable when the update was prepared; it answers again later."""
    settings = _upgrade(AUTHOR, *OFF)
    commands, _, _ = _day(monkeypatch, settings, {**OFF, BOILER: "unavailable"})
    assert [c for c in commands if c[2] != BOILER] == [c for c in DAY_COMMANDS if c[2] != BOILER]
    assert _day(monkeypatch, settings, OFF)[0] == DAY_COMMANDS


# ── a new installation ──


@pytest.mark.parametrize("entities", [{}, OFF], ids=["no such entities", "same names by chance"])
def test_new_installation_switches_nothing(monkeypatch, entities):
    settings = _upgrade({}, *entities)
    assert settings == {"managed_loads": {}}
    commands, log, c = _day(monkeypatch, {**settings, **USED}, entities)
    assert commands == []
    assert log == VOLTAGE_LOG  # no "loads switched on" when there are none
    idle = {a.id for a in c._all_actions if a.status.value == "idle"}
    assert idle >= {"voltage_boiler", "voltage_klima", "surplus_boiler", "surplus_klima", "surplus_gniazdko"}


def test_updated_installation_without_those_entities_stops_calling_them(monkeypatch):
    commands, log, _ = _day(monkeypatch, _upgrade(USED), {})
    assert commands == [] and log == VOLTAGE_LOG


def test_legacy_voltage_cascade_without_loads_says_nothing(monkeypatch):
    commands, log, c = _day(monkeypatch, _upgrade(LEGACY), {})
    assert commands == [] and log == []
    assert not c._voltage_cascade_active and not c._em._voltage_cascade_active


def test_the_customers_own_loads_are_switched(monkeypatch):
    settings = {
        **USED, "managed_loads": {"ac": "input_boolean.klima", "socket2": ""},
        "boiler_surplus": {"entity": "switch.grzalka"},
    }
    commands, log, _ = _day(monkeypatch, settings, {"input_boolean.klima": "off", "switch.grzalka": "off", **OFF})
    assert {(service, entity) for _, service, entity, _ in commands} == {
        ("input_boolean.turn_on", "input_boolean.klima"), ("input_boolean.turn_off", "input_boolean.klima"),
        ("homeassistant.turn_on", "switch.grzalka"), ("homeassistant.turn_off", "switch.grzalka"),
    }
    assert "11:00 W4: ☀️ Nadwyżka 6200W — T3: AC" in log


def test_boiler_alone_leaves_the_cascade_quiet(monkeypatch):
    """W4b switches the boiler; the cascade has nothing of its own to report."""
    commands, log, _ = _day(monkeypatch, {**AUTHOR, "managed_loads": {}}, OFF)
    assert {entity for _, _, entity, _ in commands} == {BOILER}
    assert not [m for m in log if "Nadwyżka" in m]


# ── migration rules ──

GUARD = {"entity": SOCKET, "name": "Grzejnik", "power_w": 2000, "mode": "shed"}
GUARD_AC = {"entity": AC, "name": "Klimatyzator", "power_w": 1200, "mode": "off"}
MINE = {"entity": "switch.pompa", "name": "Pompa", "power_w": 800, "mode": "shed"}


def test_migration_saves_what_the_code_assumed():
    assert ml.migrate(USED, OFF.__contains__) == {
        "managed_loads": {"ac": AC, "socket2": SOCKET},
        "boiler_surplus": {"entity": BOILER},
        "peak_load_control": {"devices": [GUARD, GUARD_AC]},
    }


def test_migration_keeps_every_saved_answer():
    saved = {
        **USED,
        "boiler_surplus": {"enabled": False, "window": [9, 15]},
        "peak_load_control": {"enabled": False, "devices": [MINE]},
    }
    assert ml.migrate(saved, OFF.__contains__) == {
        "managed_loads": {"ac": AC, "socket2": SOCKET},
        "boiler_surplus": {"enabled": False, "window": [9, 15], "entity": BOILER},
    }


def test_migration_removes_foreign_entities_the_panel_has_saved():
    """Saving the W5 card stored the defaults it was filled with."""
    saved = {
        **USED,
        "boiler_surplus": {"enabled": True, "entity": BOILER, "min_soc": 95},
        "peak_load_control": {"enabled": True, "devices": [GUARD, MINE, GUARD_AC]},
    }
    assert ml.migrate(saved, lambda _e: False) == {
        "managed_loads": {},
        "boiler_surplus": {"enabled": True, "min_soc": 95},
        "peak_load_control": {"enabled": True, "devices": [MINE]},
    }


@pytest.mark.parametrize("present, expected", [
    ((SOCKET,), {"managed_loads": {"socket2": SOCKET}, "peak_load_control": {"devices": [GUARD]}}),
    ((AC,), {"managed_loads": {"ac": AC}, "peak_load_control": {"devices": [GUARD_AC]}}),
    ((BOILER,), {"managed_loads": {}, "boiler_surplus": {"entity": BOILER}}),
    ((), {"managed_loads": {}}),
])
def test_migration_takes_only_entities_of_this_house(present, expected):
    assert ml.migrate(USED, present.__contains__) == expected


def test_migration_runs_once():
    """A load removed in the panel does not come back with the next start."""
    saved = {**USED, "managed_loads": {}, "boiler_surplus": {"entity": ""}, "peak_load_control": {"devices": []}}
    assert ml.migrate(saved, OFF.__contains__) == {}
    assert ml.migrate(_upgrade(USED, *OFF), OFF.__contains__) == {}


def _start(monkeypatch, settings, *, registry=(), states=None):
    """Run the migration as async_setup_entry does → what it has saved."""
    written = {}

    async def _read(_hass):
        return dict(settings)

    async def _write(_hass, updates):
        written.update(updates)

    monkeypatch.setattr(io, "read_async", _read)
    monkeypatch.setattr(io, "write_async", _write)
    monkeypatch.setattr(ml, "er", types.SimpleNamespace(
        async_get=lambda _h: types.SimpleNamespace(async_get=lambda e: object() if e in registry else None)))
    asyncio.run(ml.async_migrate(Hass(states or {}, Clock())))
    return written


ALL = {"ac": AC, "socket2": SOCKET}


def test_entities_are_found_before_their_integration_has_started(monkeypatch):
    """At start-up there are no states yet (and the boiler's plug is offline for days)."""
    written = _start(monkeypatch, AUTHOR, registry=tuple(OFF))
    assert written["managed_loads"] == ALL
    assert written["peak_load_control"]["devices"] == [GUARD, GUARD_AC]


def test_entities_outside_the_registry_are_found_by_state_or_by_the_last_scan(monkeypatch):
    assert _start(monkeypatch, USED, states=OFF)["managed_loads"] == ALL
    scanned = {**USED, "inverter_capabilities": {"switches": {AC: {}, SOCKET: {}}}}
    assert _start(monkeypatch, scanned)["managed_loads"] == ALL


def test_nothing_is_written_twice(monkeypatch):
    assert _start(monkeypatch, {**USED, "managed_loads": {}}, registry=tuple(OFF)) == {}


@pytest.mark.parametrize("before, after", [
    (None, {"managed_loads": {}}),                  # the first start ever
    ('{"inverter_brand": "goodwe", "boiler', None),  # damaged: not a new installation
])
def test_unreadable_settings_are_not_a_new_installation(monkeypatch, tmp_path, before, after):
    """Marking the migration as done now would lose the loads for good — the next start tries again."""
    async def _executor(func, *args):
        return func(*args)

    file = tmp_path / ".storage" / io.SETTINGS_FILE
    file.parent.mkdir()
    if before is not None:
        file.write_text(before, encoding="utf-8")
    hass = types.SimpleNamespace(
        config=types.SimpleNamespace(path=lambda *parts: str(tmp_path.joinpath(*parts))),
        async_add_executor_job=_executor, states=types.SimpleNamespace(get=lambda _e: None))
    monkeypatch.setattr(ml, "er", types.SimpleNamespace(
        async_get=lambda _h: types.SimpleNamespace(async_get=lambda e: object() if e in OFF else None)))
    asyncio.run(ml.async_migrate(hass))
    assert file.read_text(encoding="utf-8") == before if after is None else json.loads(file.read_text()) == after


def test_setup_migrates_before_the_controller_reads_its_loads():
    source = (COMPONENT / "__init__.py").read_text(encoding="utf-8")
    migrate, create = source.index("async_migrate(hass)"), source.index("strategy_ctrl = StrategyController(")
    assert migrate < create < source.index("await strategy_ctrl.refresh_loads(force=True)")


# ── changing the loads in the panel ──


def _running(monkeypatch, settings, entities):
    """The controller in the middle of a sunny noon, everything it manages switched on."""
    monkeypatch.setattr(managed_loads_day, "DAY", managed_loads_day.DAY[:1])
    _, _, c = run_day(MODS[:4], monkeypatch, settings, entities)
    c.hass.commands.clear()
    return c


def test_replaced_loads_are_switched_off(monkeypatch):
    settings = _upgrade(AUTHOR, *OFF)
    c = _running(monkeypatch, settings, OFF)
    assert c._boiler.owned
    settings["managed_loads"] = {"ac": "switch.nowa", "socket2": SOCKET}
    settings["boiler_surplus"] = {"entity": "switch.nowy_bojler"}
    asyncio.run(c.refresh_loads(force=True))
    assert [command[1:] for command in c.hass.commands] == [
        ("homeassistant.turn_off", BOILER), ("switch.turn_off", AC)]
    assert not c._boiler.owned and settings["boiler_surplus_owned"] is False
    assert c._em.loads == {"boiler": "switch.nowy_bojler", "ac": "switch.nowa", "socket2": SOCKET}


def test_unchanged_loads_are_left_alone(monkeypatch):
    c = _running(monkeypatch, _upgrade(AUTHOR, *OFF), OFF)
    asyncio.run(c.refresh_loads(force=True))
    assert c.hass.commands == [] and c._boiler.owned


def test_unreadable_settings_keep_the_loads(monkeypatch):
    settings = _upgrade(AUTHOR, *OFF)
    c = _running(monkeypatch, settings, OFF)
    loads = dict(c._em.loads)
    settings.clear()
    asyncio.run(c.refresh_loads(force=True))
    assert c._em.loads == loads and c._boiler.entity == BOILER and c.hass.commands == []


@pytest.mark.parametrize("key", ["managed_loads", "boiler_surplus"])
def test_saving_in_the_panel_works_at_once_and_only_for_an_administrator(key):
    assert key in ws.ADMIN_SETTINGS
    seen = []

    async def _refresh(force=False):
        seen.append(force)

    controller = types.SimpleNamespace(refresh_loads=_refresh)
    hass = types.SimpleNamespace(data={const.DOMAIN: {"entry": {"strategy_controller": controller}, "_x": 1}})
    asyncio.run(ws.apply_to_controllers(hass, {key: {}}))
    assert seen == [True]
    asyncio.run(ws.apply_to_controllers(hass, {"view": 1}))
    assert seen == [True]


# ── actions, automations and AI ──


def _controller(loads):
    hass = Hass({e: "off" for e in loads.values()}, Clock())
    em = em_mod.EnergyManager(hass, "dev1")
    em.loads = loads
    return sc.StrategyController(hass, em), hass


def test_action_for_a_load_that_is_not_chosen_is_reported_as_skipped():
    c, hass = _controller({"ac": "switch.klima"})
    result = asyncio.run(c.trigger_action("surplus_klima"))  # boiler + AC
    assert [cmd[1:] for cmd in hass.commands] == [("switch.turn_on", "switch.klima")]
    assert result["success"] and result["results"][0].startswith("⏭️") and result["results"][1].startswith("✅")
    c, hass = _controller({})
    result = asyncio.run(c.trigger_action("surplus_gniazdko"))
    assert not result["success"] and "nie wybrano" in result["error"].lower()
    assert hass.commands == [] and c._action_map["surplus_gniazdko"].status.value != "active"


def test_automations_of_the_chosen_loads_conflict():
    c, _ = _controller({"ac": "switch.klima", "boiler": "switch.bojler"})

    def conflict(entity):
        return c._config_has_conflict({"action": [{"service": "switch.turn_on", "entity_id": entity}]})

    assert conflict("switch.klima") and conflict("{{ is_state('switch.bojler', 'on') }}")
    assert not conflict("switch.klima_salon") and not conflict("switch.lampa")
    assert not _controller({})[0]._config_has_conflict({"entity_id": [BOILER, AC, SOCKET]})


def test_ai_commands_reach_only_the_chosen_loads():
    c, hass = _controller({"ac": "switch.klima"})
    agent = ia.InverterAgent(hass, c._em)
    assert agent.get_device_status()["switches"] == {"ac": "off"}
    assert asyncio.run(agent._exec_switch("on", "klimatyzacja")).executed
    assert asyncio.run(agent._exec_switch("on", "bojler")).skipped
    assert [cmd[1:] for cmd in hass.commands] == [("switch.turn_on", "switch.klima")]
    assert c._resolve_entity("AC ") == "switch.klima" and c._resolve_entity("gniazdko") is None


def _prompts(loads):
    data = {"pv_power": 3000, "load": 500, "battery_soc": 80, "managed_loads": loads}
    strategy = sc.AutopilotStrategy.MAX_SELF_CONSUMPTION
    plan = eng.AutopilotEngine().estimate_strategy(strategy, data)
    return [
        eng.build_autopilot_ai_prompt(strategy, data, plan),
        eng.build_ai_controller_prompt(data),
        eng.build_ai_strategist_prompt(data, plan),
    ]


_LOAD_WORDS = re.compile(r"boiler|bojler|socket|gniazd|klima|air condition|\bAC\b|switch_o|3\.8", re.I)


def test_ai_is_told_only_about_the_chosen_loads(monkeypatch):
    for hour in range(24):                                        # the advice depends on the zone of the tariff
        class At(datetime):
            @classmethod
            def now(cls, tz=None, hour=hour):
                return cls(2026, 12, 14, hour, 10)
        monkeypatch.setattr(eng, "datetime", At)
        for prompt in _prompts({}):
            assert not _LOAD_WORDS.findall(prompt), hour
    analysis, controller, strategist = _prompts({"boiler": "switch.grzalka", "ac": "switch.klima"})
    assert "switch.grzalka" in controller and "'boiler'|'ac'\"" in controller.replace(")", "\"")
    for prompt in (analysis, controller, strategist):
        assert "boiler" in prompt and "socket2" not in prompt and "3.8" not in prompt


def test_ai_data_carries_the_chosen_loads():
    c, _ = _controller({"ac": "switch.klima"})
    assert sc._build_ai_data({}, c._em.loads)["managed_loads"] == {"ac": "switch.klima"}


# ── nothing of the author's house in the product ──

_AUTHORS = re.compile(r"bojler_3800|klimatyzacja_socket_1|drugie_gniazdko|pompa_zalania")


def test_the_authors_entities_are_only_in_the_migration():
    files = [p for p in COMPONENT.rglob("*") if p.suffix in {".py", ".js", ".json", ".yaml", ".html"}]
    found = {p.name for p in files if _AUTHORS.search(p.read_text(encoding="utf-8"))}
    assert found == {"managed_loads.py"}


def test_documentation_names_nobody_from_the_household():
    root = COMPONENT.parents[1]
    for path in [*root.glob("*.md"), *(root / "docs").rglob("*.md"), *COMPONENT.rglob("*.yaml")]:
        text = path.read_text(encoding="utf-8")
        assert not re.findall(r"mobile_app_\w*(?:henryk|grzegorz)\w*", text, re.I), path.name
        assert not _AUTHORS.findall(text), path.name
