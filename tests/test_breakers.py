"""The main breaker of a house is a switch in Home Assistant (2026-12-29, a neighbour's Tuya breaker).

One tap on its tile, or one command of the Autopilot, cuts off the whole house — with the router and Home
Assistant itself, so nobody can switch it back on from the panel. Smarting HOME never offers it and never
sends it a command, also when it was chosen as a load before.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import re
import shutil
import subprocess
import types
from datetime import datetime

import pytest
import tuya_house as th
from ha_stub_import import load
from managed_loads_day import Clock, Hass

br, sc, em_mod, io, const, agent, ws, hh, hph = load(
    "smartinghome_breakers", "breakers", "strategy_controller", "energy_manager", "settings_io", "const",
    "inverter_agent", "ws_api", "heating_ha", "heat_pump_ha")

MAIN, LOCK, PLUG, OTHER = "switch.licznik_switch", "switch.licznik_child_lock", "switch.gniazdko", "switch.kociol_switch"
ENTRIES = [*th.breaker(), *th.plug(), *th.breaker(prefix="kociol", device_id="dev-boiler")]


@pytest.fixture(autouse=True)
def _registry(monkeypatch):
    monkeypatch.setattr(br, "er", th.registry(ENTRIES))


def _hass(meter=th.METER, sensor_map=None, states=None):
    hass = Hass(states or {MAIN: "on", LOCK: "off", PLUG: "on", OTHER: "on"}, Clock())
    hass.data = {const.DOMAIN: {"e1": {"coordinator": types.SimpleNamespace(
        meter_settings=meter, _sensor_map=sensor_map or {})}}}
    return hass


# ── which switch is a breaker ──


def test_the_switch_of_the_grid_meter_is_the_main_breaker():
    hass = _hass()
    assert br.kind(hass, MAIN) == "main"
    assert br.kind(hass, OTHER) == "other"      # measures three phases, but not the connection of the house
    assert br.kind(hass, PLUG) is None and br.kind(hass, "switch.nieznany") is None
    assert br.find(hass) == {"main": [LOCK, MAIN], "other": ["switch.kociol_child_lock", OTHER]}


@pytest.mark.parametrize("meter, sensor_map", [
    ({"energy_stat": "sensor.licznik_total_energy"}, {}),
    ({"power_entity": "sensor.szablon", "voltage_l1": "sensor.licznik_napiecie_fazy_a"}, {}),  # as at the neighbour's
    ({}, {"grid_power": "sensor.licznik_phase_a_power"}),
    ({}, {"total_energy_import": "sensor.licznik_total_energy"}),
])
def test_one_reading_of_the_meter_is_enough(meter, sensor_map):
    assert br.kind(_hass(meter, sensor_map), MAIN) == "main"


def test_a_plug_lending_its_voltage_stays_a_plug():
    """An inverter without a voltage reading: the voltage of the grid comes from any plug."""
    hass = _hass({}, {"voltage_l1": "sensor.gniazdko_voltage"})
    assert br.kind(hass, PLUG) is None and br.kind(hass, MAIN) == "other"


@pytest.mark.parametrize("name, expected", [
    ("Wyłącznik główny", "main"), ("WYŁĄCZNIK GŁÓWNY DOMU – nie ruszać", "main"), ("Główny wyłącznik prądu", "main"),
    ("Wylacznik glowny", "main"), ("Main breaker", "main"),
    ("Wyłącznik główny oświetlenia ogrodu", None), ("Główny salon", None), ("Bojler", None),
])
def test_a_switch_called_main_breaker_is_one(monkeypatch, name, expected):
    entry = th.plug()[0]
    entry.platform, entry.name = "shelly", name
    monkeypatch.setattr(br, "er", th.registry([entry]))
    assert br.kind(_hass({}), PLUG) == expected


def test_a_shelly_meter_with_a_relay_is_not_a_breaker(monkeypatch):
    """The relay of a Shelly EM drives a contactor (a boiler) — a normal load."""
    entries = th.breaker()
    for e in entries:
        e.platform = "shelly"
    monkeypatch.setattr(br, "er", th.registry(entries))
    assert br.kind(_hass(), MAIN) is None


def test_a_breaker_of_a_local_tuya_integration(monkeypatch):
    """Their keys differ; the phases are only in the names, at the start or with spaces."""
    entries = th.breaker()[:1]
    entries += [types.SimpleNamespace(**{**vars(entries[0]), "entity_id": f"sensor.{name}", "original_name": label, "unique_id": name})
                for name, label in (("phase_a_voltage", None), ("napiecie_2", "Voltage phase B"))]
    for e in entries:
        e.platform = "localtuya"
    switch = types.SimpleNamespace(**{**vars(entries[0]), "entity_id": MAIN, "original_name": None, "unique_id": "sw"})
    monkeypatch.setattr(br, "er", th.registry([*entries[1:], switch]))
    assert br.kind(_hass({}), MAIN) == "other"
    assert br.kind(_hass({"voltage_l1": "sensor.phase_a_voltage"}), MAIN) == "main"


def test_the_log_says_it_once(caplog):
    """The Autopilot looks at its loads every few minutes."""
    br._told.clear()
    for _ in range(3):
        assert br.is_main(_hass(), MAIN)
    assert len(caplog.records) == 1 and MAIN in caplog.text


def test_no_coordinator_yet():
    hass = _hass()
    hass.data = {}
    assert br.kind(hass, MAIN) == "other"
    assert br.kind(hass, MAIN, th.METER) == "main"


# ── commands ──


def test_the_autopilot_never_switches_it():
    hass = _hass()
    em = em_mod.EnergyManager(hass, "dev1")
    em.loads = {"boiler": MAIN, "ac": PLUG}
    asyncio.run(em._cascade_on("boiler", "ac"))
    asyncio.run(em._cascade_off("boiler", "ac"))
    assert {c[2] for c in hass.commands} == {PLUG} and len(hass.commands) == 2


def _controller(monkeypatch, settings, hass=None):
    async def _read(_hass):
        return dict(settings)

    async def _write(_hass, updates):
        settings.update(updates)

    monkeypatch.setattr(io, "read_async", _read)
    monkeypatch.setattr(io, "write_async", _write)
    hass = hass or _hass()
    return sc.StrategyController(hass, em_mod.EnergyManager(hass, "dev1")), hass


def test_a_breaker_saved_as_a_load_is_dropped_and_not_switched_off(monkeypatch):
    """Dropping a load switches it off — here that would be the blackout itself."""
    settings = {"meter": th.METER, "boiler_surplus": {"enabled": True, "entity": MAIN}, "boiler_surplus_owned": True,
                "managed_loads": {"ac": MAIN, "socket2": PLUG}}
    c, hass = _controller(monkeypatch, settings)
    c._boiler.configure({"enabled": True, "entity": MAIN})   # used by the version before
    c._em.loads = {"boiler": MAIN, "ac": MAIN}
    c._surplus_cascade_active = True
    asyncio.run(c.refresh_loads(force=True))
    assert hass.commands == []
    assert c._em.loads == {"socket2": PLUG} and not c._boiler.enabled


def test_the_peak_guard_leaves_it_alone(monkeypatch):
    settings = {"meter": th.METER, "peak_load_shed": [MAIN], "peak_load_control": {"enabled": True, "devices": [
        {"entity": MAIN, "name": "Dom", "power_w": 3000, "mode": "shed"},
        {"entity": PLUG, "name": "Grzejnik", "power_w": 2000, "mode": "shed"}]}}
    c, _hass_ = _controller(monkeypatch, settings)
    monkeypatch.setattr(sc, "dt_util", types.SimpleNamespace(now=lambda: datetime(2026, 12, 14, 12)))
    asyncio.run(c._execute_w5_peak_load_guard({"tariff_type": "g13"}, 50.0, 0.0))
    assert [d["entity"] for d in c._load_guard.devices] == [PLUG]
    assert MAIN not in c._load_guard.shed


def test_the_heating_module_refuses_it():
    hass = _hass()
    m = hh.HeatingManager.__new__(hh.HeatingManager)
    m.hass = hass
    with pytest.raises(ValueError, match="wyłącznik główny"):
        asyncio.run(m._turn("off", MAIN))
    asyncio.run(m._turn("off", [MAIN, PLUG]))                 # stopping the valve: the rest still stops
    asyncio.run(m._turn("on", PLUG))
    assert [c[1] for c in hass.commands if c[2] == PLUG] == ["homeassistant.turn_on"]
    assert MAIN not in json.dumps(hass.commands)


def test_the_heating_module_has_no_other_way_to_switch():
    source = pathlib.Path(hh.__file__).read_text(encoding="utf-8")
    assert len(re.findall(r'"homeassistant",\s*f?"turn_', source)) == 1


def test_the_heat_pump_module_refuses_it():
    hass = _hass()
    m = hph.HeatPumpManager.__new__(hph.HeatPumpManager)
    m.hass = hass
    with pytest.raises(ValueError, match="wyłącznik główny"):
        asyncio.run(m._call("switch", "turn_off", {"entity_id": MAIN}))
    asyncio.run(m._call("switch", "turn_off", {"entity_id": PLUG}))
    assert [c[2] for c in hass.commands] == [PLUG]


def test_the_ai_does_not_see_breakers(monkeypatch):
    a = agent.InverterAgent.__new__(agent.InverterAgent)
    a.hass, a._inverter_brand = _hass(), "goodwe"

    async def _persist():
        return None

    a._persist_capabilities = _persist
    asyncio.run(a.discover_capabilities())
    assert list(a._capabilities["switches"]) == [PLUG]


# ── settings ──


class _Connection:
    def __init__(self):
        self.sent = []

    def send_error(self, _id, code, text):
        self.sent.append((code, text))


@pytest.mark.parametrize("settings, saved", [
    ({"boiler_surplus": {"enabled": True, "entity": MAIN}}, False),
    ({"managed_loads": {"ac": MAIN}}, False),
    ({"peak_load_control": {"devices": [{"entity": MAIN, "mode": "shed"}]}}, False),
    ({"heating": {"entities": {"pump_switch": MAIN}}}, False),
    ({"managed_loads": {"ac": PLUG}}, True),
    ({"managed_loads": {"ac": OTHER}}, True),                 # e.g. a three-phase boiler: the user's decision
    ({"inverter_capabilities": {"switches": {MAIN: {}}}}, True),
])
def test_it_cannot_be_saved_as_a_load(monkeypatch, settings, saved):
    connection = _Connection()
    assert br.reject(_hass(), connection, 7, settings) is not saved
    assert [code for code, _text in connection.sent] == ([] if saved else ["main_breaker"])


def test_a_meter_saved_together_with_the_load_counts():
    assert br.refused_in(_hass({}), {"meter": th.METER, "managed_loads": {"ac": MAIN}}) == [MAIN]


@pytest.mark.parametrize("module", [ws, hh, hph])
def test_every_save_asks_first(module):
    assert "breakers.reject(hass, connection, msg[" in pathlib.Path(module.__file__).read_text(encoding="utf-8")


def test_the_answer_says_why():
    text = br.why([MAIN])
    assert MAIN in text and "wyłącznik główny" in text and "cały dom" in text


# ── panels (the real files in node) ──


def _states(*breakers):
    names = {MAIN: "Wyłącznik", OTHER: "Kocioł", PLUG: "Gniazdko"}
    states = {e: {"entity_id": e, "state": "on", "attributes": {"friendly_name": n}} for e, n in names.items()}
    states["sensor.home_sensor_map"] = {"entity_id": "sensor.home_sensor_map", "state": "defaults", "attributes": {
        "entity_ids": {}, **({"breakers": {"main": [MAIN], "other": [OTHER]}} if breakers else {})}}
    return json.dumps(states)


def test_the_load_picker_of_the_main_panel_has_no_main_breaker():
    from test_panel_no_battery import _node as panel

    script = "const p = make({}); p._hass = { states: %s }; p._esc = String; return p._loadOptions(%s);"
    html = panel(script % (_states(True), json.dumps("")))
    assert MAIN not in html and PLUG in html
    assert re.search(r"Kocioł[^<]*wyłącznik w rozdzielnicy", html)
    # chosen by an older version: stays visible, so that it can be changed
    assert MAIN in panel(script % (_states(True), json.dumps(MAIN)))
    assert MAIN in panel(script % (_states(), json.dumps("")))


def _panel_file(name):
    return pathlib.Path(br.__file__).parent / "frontend" / name


_HARNESS = """
const vm = require('vm'), fs = require('fs');
let Panel;
const ctx = vm.createContext({
  HTMLElement: class { attachShadow() { return this.shadowRoot = { querySelector: () => null, querySelectorAll: () => [], addEventListener() {} }; } },
  console, setTimeout, clearTimeout, setInterval, clearInterval, requestAnimationFrame: () => 0, CustomEvent: class { constructor(n, o) { this.type = n; Object.assign(this, o); } },
  customElements: { get: () => undefined, define: (_n, c) => { Panel = c; } },
  window: { addEventListener() {} }, document: { addEventListener() {} }, navigator: {}, localStorage: { getItem: () => null, setItem() {} },
});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const p = Object.create(Panel.prototype);
"""


def _js(name, script):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    run = subprocess.run([node, "-e", _HARNESS + f"console.log(JSON.stringify((() => {{ {script} }})()))", str(_panel_file(name))],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-1500:]
    return json.loads(run.stdout)


def test_the_heating_and_heat_pump_pickers_have_no_main_breaker():
    html = _js("heating.js", f"p._hass = {{ states: {_states(True)} }}; return p._entitySelect('x', 'switch', '', '');")
    assert MAIN not in html and PLUG in html and "wyłącznik w rozdzielnicy" in html
    options = _js("heat_pump.js", f"""p._hass = {{ states: {_states(True)} }};
      p._data = {{ roles: {{ set_dhw: {{ domains: ['switch'] }} }}, names: {{}} }}; return p._options('set_dhw', '');""")
    assert MAIN not in dict(options) and PLUG in dict(options)


def test_one_tap_on_the_home_panel_never_cuts_the_power():
    script = f"""
      const calls = [];
      p._hass = {{ states: {_states(True)}, entities: {{}}, devices: {{}}, areas: {{}},
                  callService: (d, s, x) => calls.push(x.entity_id) }};
      p._cfg = (_k, d) => d; p._primary = () => true; p._cameras = () => [];
      p.dispatchEvent = (e) => calls.push('more:' + e.detail.entityId); p._view = 'overview';
      const html = p._roomsHtml();
      for (const id of [{json.dumps(MAIN)}, {json.dumps(OTHER)}, {json.dumps(PLUG)}])
        p._onClick({{ target: {{ closest: () => ({{ dataset: {{ toggle: id }} }}) }} }});  // an old tile still on the screen
      return {{ html, calls }};"""
    out = _js("site.js", script)
    assert MAIN not in out["html"]
    assert f'data-more="{OTHER}"' in out["html"] and f'data-toggle="{PLUG}"' in out["html"]
    assert out["calls"] == [f"more:{MAIN}", f"more:{OTHER}", PLUG]


def test_the_home_panel_shows_the_power_with_its_direction():
    """The chip "Pobór" of a meter without a sign: what the coordinator made of it, not the bare number."""
    live = {"grid_w": 1500, "direction": "export", "phases": {}}
    script = """
      p._hass = { states: { 'sensor.home_sensor_map': { attributes: { entity_ids: { synthetic_grid_power: 'sensor.g' } } },
                            'sensor.g': { state: '1500', attributes: %s },
                            'sensor.t': { state: '1500', attributes: { unit_of_measurement: 'W' } } } };
      p._meter = %s; p._fmt = (st) => st.state + ' W'; return p._powerChip();"""
    out = _js("site.js", script % (json.dumps({"details": live}), json.dumps({"power_sign": "unsigned", "power_l1": "sensor.x"})))
    assert "Oddawanie" in out and re.search(r"1[,.]5\d* kW", out)
    unknown = _js("site.js", script % (json.dumps({"details": {**live, "grid_w": None}}), json.dumps({"power_sign": "unsigned", "power_l1": "x"})))
    assert unknown == ""
    # a meter with a sign: "+" is what the settings say it is
    for sign, word in (("import_positive", "Pobór"), ("export_positive", "Oddawanie"), (None, "Pobór")):
        chip = _js("site.js", script % ("{}", json.dumps({"power_entity": "sensor.t", "power_sign": sign})))
        assert word in chip and re.search(r"1[,.]5\d* kW", chip)
