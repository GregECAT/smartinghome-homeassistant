"""The heat pump in the other panels and in the AI prompts (2026-12-13).

One source for all of them — HeatPumpManager.brief(): a tile on the start page of Smarting HOME, a card in its
settings, a shortcut in the site panel and a few lines for the AI, which must know that the pump is there and
who sets its temperatures.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess

import pytest
from ha_stub_import import load
from test_heat_pump_ha import ALLOW, AUTO, House
from test_panel_no_battery import SOURCE, _node

hp, eng, adv, sc = load("smartinghome_hp_tiles", "heat_pump", "autopilot_engine", "ai_advisor", "strategy_controller")
SITE = pathlib.Path(hp.__file__).parent / "frontend" / "site.js"


def _brief(settings=ALLOW, running=True, days=2):
    h = House(settings=settings)
    if running:
        h.set("binary_sensor.tech_sprezarka", "on")
        h.set("sensor.tech_moc_elektryczna", "2.1")
        h.set("sensor.tech_moc_grzewcza", "8.0")
    for _ in range(days * 24 * 12):
        h.tick(5)
    return h.m.brief()


# ── the numbers ───────────────────────────────────────────────────────────────
def test_the_brief_carries_energy_per_period():
    brief = _brief()
    periods = brief["periods"]
    assert set(periods) == {"today", "yesterday", "last7", "last30", "month", "prev_month"}
    assert periods["yesterday"]["el"] == pytest.approx(2.1 * 24, rel=0.02) and periods["yesterday"]["cost"] > 0
    assert periods["yesterday"]["days"] == 1 and periods["prev_month"]["days"] == 0
    json.dumps(brief)


# ── AI ────────────────────────────────────────────────────────────────────────
def test_ai_lines_say_what_the_pump_does_and_who_drives_it():
    text = "\n".join(hp.prompt_lines(_brief()))
    for part in ("Pompa ciepła", "pobór 2100 W", "COP 3.8", "woda 44.0 °C", "zł"):
        assert part in text
    assert "tylko domownicy" in text
    auto = "\n".join(hp.prompt_lines(_brief(AUTO)))
    assert "tryb automatyczny" in auto and "tylko domownicy" not in auto


def test_ai_lines_leave_out_what_is_unknown():
    brief = {**_brief(), "power_w": None, "cop": None, "cop_today": None, "dhw_c": None, "buffer_c": None, "outdoor_c": None}
    text = "\n".join(hp.prompt_lines(brief))
    assert "None" not in text and "COP" not in text and "woda" not in text
    assert hp.prompt_lines(None) == [] and hp.prompt_lines({}) == []


def test_ai_is_told_about_a_fault():
    brief = {**_brief(), "alarms": [{"id": "fault", "level": "critical", "title": "Usterka pompy ciepła", "message": "x", "action": ""}]}
    assert "Usterka pompy ciepła" in "\n".join(hp.prompt_lines(brief))


def _prompts(**extra):
    data = {"pv_power": 3000, "load": 500, "battery_soc": 80, "managed_loads": {}, **extra}
    strategy = sc.AutopilotStrategy.MAX_SELF_CONSUMPTION
    plan = eng.AutopilotEngine().estimate_strategy(strategy, data)
    a = adv.AIAdvisor.__new__(adv.AIAdvisor)
    a._energy_provider, a._tariff_plan = "tauron", "G11"
    return [eng.build_autopilot_ai_prompt(strategy, data, plan), eng.build_ai_controller_prompt(data),
            eng.build_ai_strategist_prompt(data, plan), a._build_context(data)]


def test_every_prompt_knows_the_pump_and_none_mentions_one_that_is_not_there():
    line = hp.prompt_lines(_brief())[1]
    for prompt in _prompts(heat_pump=_brief()):
        assert line in prompt
    plain = _prompts()
    for prompt in plain + _prompts(heat_pump=None):
        assert "Pompa ciepła" not in prompt
    assert [len(p) for p in plain] == [len(p) for p in _prompts(heat_pump=None)]


def test_the_data_of_the_ai_carries_the_pump():
    assert sc._build_ai_data({"heat_pump": {"name": "x"}}, {})["heat_pump"] == {"name": "x"}
    assert sc._build_ai_data({}, {})["heat_pump"] is None


# ── the main panel ────────────────────────────────────────────────────────────
_PAGE = """
const page = (brief, admin = true) => {
  const p = make({});
  const els = {};
  p.shadowRoot = { getElementById: id => (els[id] ||= { style: {}, innerHTML: '' }) };
  p._hass = { user: { is_admin: admin }, connection: { sendMessagePromise: async () => brief } };
  p.els = els;
  return p;
};
"""


def _tile(brief, admin=True):
    return _node(_PAGE + f"const p = page({json.dumps(brief)}); p._hp = {json.dumps(brief)}; p._renderHeatPumpTile();"
                         "return [p.els['ov-heat-pump'].style.display, p.els['ov-heat-pump'].innerHTML];")


def test_the_start_page_shows_the_pump():
    display, html = _tile(_brief())
    assert display != "none"
    for part in ("Pompa ciepła", "2,1 kW", "3,8", "44,0 °C", "kWh", "zł", "_openHeatPump()"):
        assert part in html
    assert "undefined" not in html and "NaN" not in html and "null" not in html


def test_without_a_pump_the_start_page_is_as_before():
    assert _tile(None) == ["none", ""]
    assert 'id="ov-heat-pump" style="display:none' in SOURCE


def test_the_tile_shows_a_fault_and_escapes_names():
    brief = {**_brief(), "name": "<img src=x>", "alarms": [{"id": "f", "level": "critical", "title": "Usterka <b>", "message": "", "action": ""}]}
    html = _tile(brief)[1]
    assert "<img" not in html and "Usterka &lt;b&gt;" in html


def test_a_tile_without_readings_says_so():
    brief = {**_brief(running=False), "power_w": None, "cop": None, "cop_today": None, "dhw_c": None, "buffer_c": None}
    html = _tile(brief)[1]
    assert "undefined" not in html and "NaN" not in html and "null" not in html


def _settings_card(status, admin=True):
    return _node(_PAGE + f"const p = page(null, {str(admin).lower()}); p._hpCfg = {json.dumps(status)}; p._renderHeatPumpCard();"
                         "return p.els['hp-content'].innerHTML;")


def test_the_settings_card_opens_hides_and_brings_back_the_pump():
    h = House(settings=ALLOW)
    h.tick(1)
    shown = _settings_card(h.m.ws_payload(True))
    assert "_openHeatPump()" in shown and "_setHeatPump(false)" in shown
    hidden = _settings_card({**h.m.ws_payload(True), "enabled": False, "config": {**h.m.cfg, "enabled": False}})
    assert "_setHeatPump(true)" in hidden and "_openHeatPump()" not in hidden
    none = _settings_card({"enabled": False, "detected": None, "config": {"enabled": True}})
    assert "Nie widzę" in none and "_setHeatPump(true)" in none
    assert "_setHeatPump" not in _settings_card(h.m.ws_payload(False), admin=False)


# ── the site panel ────────────────────────────────────────────────────────────
_SITE = """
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
const p = new Panel();
p._hass = { states: {}, entities: {}, devices: {}, areas: {}, panels: {}, config: {} };
p._hp = JSON.parse(fs.readFileSync(0, 'utf8'));
console.log(JSON.stringify([p._statusHtml(), p._weatherHtml()]));
"""


def _site(brief):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    run = subprocess.run([node, "-e", _SITE, str(SITE)], input=json.dumps(brief), capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-1500:]
    return json.loads(run.stdout)


def test_the_site_panel_has_a_chip_and_a_shortcut():
    chips, weather = _site(_brief())
    assert "Grzeje" in chips or "Pracuje" in chips
    assert '/smartinghome-pompa-ciepla' in chips and '/smartinghome-pompa-ciepla' in weather
    chips, weather = _site(None)
    assert "pompa-ciepla" not in chips + weather
