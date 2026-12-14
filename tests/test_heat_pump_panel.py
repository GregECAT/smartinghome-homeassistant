"""The "Pompa ciepła" panel (frontend/heat_pump.js) drawn in node from what the manager really sends.

Skipped when node is not installed.
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest
from test_heat_pump_ha import ALLOW, AUTO, House, T0, hha

JS = pathlib.Path(hha.__file__).parent / "frontend" / "heat_pump.js"

_HARNESS = """
const vm = require('vm'), fs = require('fs');
let Panel;
const ctx = vm.createContext({
  HTMLElement: class { attachShadow() { return this.shadowRoot = { getElementById: () => null, querySelector: () => null, querySelectorAll: () => [] }; } },
  console, setTimeout, clearTimeout, setInterval, clearInterval, requestAnimationFrame: () => 0, Event: class {}, CustomEvent: class {},
  customElements: { get: () => undefined, define: (_n, c) => { Panel = c; } },
  window: { innerWidth: 1280, addEventListener() {}, matchMedia: () => ({ matches: false }) }, document: { addEventListener() {} }, navigator: {},
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  location: {},
});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const p = new Panel();
p._data = input.data;
p.sent = [];
p._hass = { states: input.states || {}, callWS: async (m) => { p.sent.push(m); return input.data; } };
"""


def _node(script: str, data, states=None):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    run = subprocess.run([node, "-e", _HARNESS + f"(async () => {{ {script} }})().then(r => console.log(JSON.stringify(r)))", str(JS)],
                         input=json.dumps({"data": data, "states": states}), capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-1500:]
    return json.loads(run.stdout)


def _running(settings=ALLOW, admin=True, days=4, **kw):
    """A pump with some days of work behind it, heating the house now."""
    h = House(settings=settings, **kw)
    h.set("binary_sensor.tech_sprezarka", "on")
    h.set("sensor.tech_moc_elektryczna", "2.1")
    h.set("sensor.tech_moc_grzewcza", "8.0")
    for _ in range(days * 24 * 12):
        h.tick(5)
    h.command("reading", kwh=12345.6)
    return h.m.ws_payload(admin)


def _html(data, view="overview", states=None):
    return _node(f"p._view = '{view}'; return p._viewHtml();", data, states)


VIEWS = ("overview", "energy", "settings")
JUNK = re.compile(r"undefined|NaN|\[object|>null<|null °|Infinity")


@pytest.mark.parametrize("view", VIEWS)
@pytest.mark.parametrize("admin", [True, False])
def test_every_view_is_drawn_without_holes(view, admin):
    html = _html(_running(admin=admin), view)
    assert len(html) > 500 and not JUNK.search(html), JUNK.findall(html)


@pytest.mark.parametrize("view", VIEWS)
def test_a_pump_that_was_just_found_has_no_history_yet(view):
    h = House()
    h.tick()
    html = _html(h.m.ws_payload(True), view)
    assert not JUNK.search(html), JUNK.findall(html)


@pytest.mark.parametrize("view", VIEWS)
def test_a_pump_without_connection(view):
    h = House()
    for e in h.states.values():
        e.state = "unavailable"
    h.tick()
    html = _html(h.m.ws_payload(True), view)
    assert not JUNK.search(html), JUNK.findall(html)
    assert view != "overview" or "Brak danych" in html


def test_the_picture_shows_the_readings():
    html = _html(_running())
    for text in ("44,0", "36,0", "2,1 kW", "8,0 kW", "3,8"):
        assert text in html, text


def test_without_hot_water_there_is_no_tank():
    d = _running()
    for part in (d["status"]["r"], d["config"]["entities"]):
        for role in [r for r in part if "dhw" in r]:
            del part[role]
    d["status"]["controls"].pop("set_dhw_temp")
    html = _html(d)
    assert 'data-part="dhw"' not in html and 'data-part="buffer"' in html and 'data-act="dhwnow"' not in html


def test_names_from_home_assistant_are_text_not_html():
    d = _running()
    d["config"]["name"] = "<img src=x>"
    d["status"]["faults"] = ["<b>x</b>"]
    d["status"]["alarms"] = [{"id": "a", "level": "critical", "title": "<i>t</i>", "message": "<script>1</script>", "action": ""}]
    d["log"].append({"t": T0.isoformat(), "text": "<u>l</u>"})
    for view in VIEWS:
        html = _html(d, view)
        assert not re.search(r"<img src=x>|<script>1|<i>t|<u>l|<b>x", html), view


def test_control_is_locked_until_the_owner_allows_it():
    html = _html(_running(settings={}))
    assert "data-act=\"step\"" not in html and "Włącz sterowanie" in html
    assert "data-act=\"step\"" in _html(_running())


def test_the_household_sees_temperatures_but_no_switches():
    html = _html(_running(admin=False))
    assert 'data-act="step"' in html and 'data-act="switch"' not in html and 'data-act="mode"' not in html
    assert 'id="save"' not in _html(_running(admin=False), "settings")


def test_the_curve_is_explained_instead_of_a_dead_button():
    html = _html(_running())
    assert "krzyw" in html.lower() and 'data-role="set_heating_temp" data-dir' not in html


def test_automatic_work_says_what_it_does_and_why():
    d = _running(settings=AUTO)
    assert d["status"]["plan"]["reason"].split(" — ")[0] in _html(d)


def test_without_the_licence_the_automatic_work_is_offered_as_pro():
    html = _html(_running(settings=AUTO, features=()))
    assert "PRO" in html


def test_the_sub_meter_readings():
    html = _html(_running(), "energy")
    assert "12 345,60" in html.replace(" ", " ").replace(" ", " ") and 'data-act="reading"' in html


def test_settings_offer_every_role_and_save_only_the_form():
    d = _running()
    html = _html(d, "settings")
    for role in d["roles"]:
        assert f'name="e_{role}"' in html, role


def test_the_picker_lists_only_entities_that_fit_the_role():
    states = {
        "sensor.temp": {"entity_id": "sensor.temp", "state": "1", "attributes": {"unit_of_measurement": "°C", "friendly_name": "Temperatura"}},
        "sensor.kwh": {"entity_id": "sensor.kwh", "state": "1", "attributes": {"unit_of_measurement": "kWh", "friendly_name": "Podlicznik"}},
        "switch.x": {"entity_id": "switch.x", "state": "on", "attributes": {"friendly_name": "Wtyczka"}},
    }
    out = _node("return ['outdoor', 'meter_energy', 'set_power'].map(r => p._options(r, '').map(o => o[0]));", _running(), states)
    assert out == [["sensor.temp"], ["sensor.kwh"], ["switch.x"]]


def test_the_steppers_stay_in_the_range_of_the_pump():
    out = _node("""
      const c = { value: 59, min: 20, max: 60, step: 1 };
      return [p._stepped(c, 59, 1), p._stepped(c, 60, 1), p._stepped({ value: 45.5, min: 20, max: 60, step: 0.5 }, 45.5, -1)];""", _running())
    assert out == [60, 60, 45]


def test_the_panel_sends_only_commands_the_module_knows():
    source = JS.read_text()
    sent = set(re.findall(r'action: "(\w+)"', source))
    known = set(re.search(r'vol\.In\(\[([^\]]+)\]\)', pathlib.Path(hha.__file__).read_text()).group(1).replace('"', "").split(", "))
    assert sent and sent <= known


def test_the_bars_have_a_table_beside_them():
    html = _html(_running(), "energy")
    assert html.count("<rect") > 3 and "<details" in html and "<table" in html


def test_the_panel_says_when_the_sun_heats_the_water():
    h = House(settings={"control": {**AUTO["control"], "dhw_boost": 46, "dhw_pv": 58}}, tariff="G11")
    h.pv = (1200.0, None)
    h.tick()
    text = re.sub(r"<[^>]+>", "", _html(h.m.ws_payload(True)))
    assert "od 5,0 kW z dachu" in text and "woda do 58 °C" in text and "Podgrzej wodę teraz do 46 °C" in text
    h.pv = (3200.0, 900.0)
    h.tick(1)
    text = re.sub(r"<[^>]+>", "", _html(h.m.ws_payload(True)))
    assert "Nadwyżka ze słońca (od 2,5 kW oddawanych do sieci)" in text


def test_the_panel_does_not_promise_shifts_that_are_switched_off():
    h = House(settings={"control": {**AUTO["control"], "dhw_comfort": 0, "dhw_eco": 0}}, tariff="G11")
    h.tick()
    text = re.sub(r"<[^>]+>", "", _html(h.m.ws_payload(True)))
    assert "Przez całą dobę woda ma temperaturę ustawioną przez domowników" in text and "woda 0 °C" not in text


def test_every_number_of_the_automatic_work_has_a_field():
    h = House(settings=AUTO)
    h.tick()
    html = _html(h.m.ws_payload(True), view="settings")
    for key in hha.hp.CONTROL_RANGES:
        assert f'name="c_{key}"' in html, key
