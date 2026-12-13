"""One outdoor temperature everywhere: the house's own thermometer first, the forecast only without one.

A heat pump (and a weather station) measures the air at the house. The "Dom" panel, the Autopilot tab and the AI
prompts showed the forecast of a town several kilometres away, and "N/A" whenever it was exactly 0 °C.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess

import pytest
from ha_stub_import import load
from test_panel_weather import _house, _node

ws, eng, sc = load("smartinghome_outdoor", "weather_sources", "autopilot_engine", "strategy_controller")
SITE = pathlib.Path(ws.__file__).parent / "frontend" / "site.js"


# ── the value ──
@pytest.mark.parametrize(("data", "expected"), [
    ({"ecowitt_temp": 0.0, "heat_pump": {"outdoor_c": 5.0}}, 0.0),          # 0 °C is a reading
    ({"ecowitt_temp": None, "heat_pump": {"outdoor_c": -0.5}}, -0.5),
    ({"heat_pump": {"outdoor_c": None}}, None), ({"heat_pump": None}, None), ({}, None)])
def test_own_thermometer_first(data, expected):
    assert ws.outdoor_temp(data) == expected


def test_the_autopilot_prompt_uses_it_also_at_zero():
    text = eng._render_weather_detailed({"ecowitt_temp": 0.0, "weather_temp": 4.0, "weather_condition": "cloudy"})
    assert "cloudy, 0.0°C" in text
    assert "cloudy, 4.0°C" in eng._render_weather_detailed({"weather_temp": 4.0, "weather_condition": "cloudy"})
    assert "N/A°C" in eng._render_weather_detailed({})


def test_every_ai_caller_asks_for_it():
    folder = pathlib.Path(ws.__file__).parent
    for name in ("services.py", "cron_scheduler.py", "strategy_controller.py"):
        assert "outdoor_temp(" in (folder / name).read_text(), name


# ── the Autopilot tab ──
def test_the_autopilot_tab_shows_it():
    show = "p._updateAutopilotContext(); return els['ap-ctx-temp'].textContent;"
    house = _house({}, mapped=False, settings="{ecowitt_enabled: false}")
    assert _node(house + show) == "7.6°C"
    assert _node(house + "p._hp = {outdoor_c: 0};" + show) == "0.0°C"


# ── the "Dom" panel ──
_HARNESS = """
const vm = require('vm'), fs = require('fs');
let Panel;
const ctx = vm.createContext({
  HTMLElement: class { attachShadow() { return this.shadowRoot = { querySelector: () => null, querySelectorAll: () => [], addEventListener() {} }; } },
  console, setTimeout, clearTimeout, setInterval, clearInterval, Event: class {}, CustomEvent: class {},
  customElements: { get: () => undefined, define: (_n, c) => { Panel = c; } },
  window: { addEventListener() {} }, document: { addEventListener() {} }, navigator: {}, location: {},
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const p = new Panel();
p._hass = { states: input.states, entities: input.entities || {}, devices: input.devices || {}, areas: {}, panels: {}, config: {} };
p._hp = input.hp || null;
console.log(JSON.stringify(p._weatherHtml()));
"""
SENSOR = "sensor.tech_temperatura_zewnetrzna"
FORECAST = {"weather.dom": {"state": "cloudy", "attributes": {"temperature": 1.9, "humidity": 90, "friendly_name": "Dom"}}}


def _dom(states=FORECAST, hp=None, outdoor=None):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    states = dict(states)
    data = {"states": states, "hp": hp}
    if outdoor is not None:
        states["sensor.x_sensor_map"] = {"state": "configured", "attributes": {"local_temp": SENSOR}}
        states[SENSOR] = {"state": outdoor, "attributes": {"friendly_name": "Temperatura zewnętrzna Current Temperature"}}
        data |= {"entities": {SENSOR: {"device_id": "d1"}}, "devices": {"d1": {"name": "Pompa ciepła Kołton"}}}
    run = subprocess.run([node, "-e", _HARNESS, str(SITE)], input=json.dumps(data), capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-1500:]
    return json.loads(run.stdout)


def test_dom_shows_the_mapped_sensor_and_names_it():
    html = _dom(outdoor="-0.5")
    assert ">-0,5<small>" in html and "Pompa ciepła Kołton" in html
    assert f'data-more="{SENSOR}"' in html and "90%" in html            # the rest stays the forecast's
    assert "Prognoza" in html and "2°C" in html


def test_dom_falls_back_to_the_pump_and_then_to_the_forecast():
    pump = {"name": "Pompa", "url": "/smartinghome-pompa-ciepla", "outdoor_c": 0}
    assert ">0,0<small>" in _dom(hp=pump)
    assert ">0,0<small>" in _dom(hp=pump, outdoor="unavailable")
    plain = _dom(hp={**pump, "outdoor_c": None})
    assert ">2<small>" in plain and "Prognoza" not in plain
    assert _dom() == _dom(outdoor="unknown")


def test_dom_shows_the_sensor_also_without_any_forecast():
    assert ">-0,5<small>" in _dom(states={}, outdoor="-0.5")
    assert "Skróty" in _dom(states={})
