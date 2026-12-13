"""The panel of an installation without a battery (Settings.has_battery = false).

The battery tab, the battery node of the energy flow, the arbitrage card and the "SOC" tiles
describe hardware that is not there; the health score took 15 % off for a "BMS without data"
and the alert tile stayed red. With a battery nothing changes.

Runs the real panel.js in node (skipped when node is not installed).
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

PANEL = pathlib.Path(__file__).resolve().parents[1] / "custom_components/smartinghome/frontend/panel.js"
SOURCE = PANEL.read_text(encoding="utf-8")

_HARNESS = """
const vm = require('vm'), fs = require('fs');
let Panel;
const ctx = vm.createContext({
  HTMLElement: class {}, console, setTimeout, clearTimeout, setInterval, clearInterval, Event: class {},
  customElements: { get: () => undefined, define: (_n, c) => { Panel = c; } },
  window: {}, document: {}, navigator: {}, localStorage: {}, sessionStorage: {},
});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const make = (settings, values = {}) => {
  const p = Object.create(Panel.prototype);
  p._settings = settings;
  p._nm = k => (k in values ? values[k] : null);
  p.texts = {}; p.tiles = {}; p.attrs = {};
  p._setText = (id, t) => { p.texts[id] = t; };
  p._setTileStatus = (id, s, _i, issue) => { p.tiles[id] = [s, issue]; };
  p.toggleAttribute = (n, on) => { p.attrs[n] = on; };
  p._switchTab = t => { p._activeTab = t; };
  return p;
};
"""


def _node(script: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    # "-" keeps node reading the script from stdin; the panel's path is argv[1] of the script
    run = subprocess.run(
        [node, "-e", _HARNESS + f"console.log(JSON.stringify((() => {{ {script} }})()))", str(PANEL)],
        capture_output=True, text=True, timeout=60,
    )
    assert run.returncode == 0, run.stderr[-1500:]
    return json.loads(run.stdout)


def _marked(anchor: str) -> bool:
    """The element that carries `anchor` in its opening tag is hidden without a battery."""
    tags = [t for t in re.findall(r"<[a-z][^<>]*>", SOURCE) if anchor in t]
    assert len(tags) == 1, f"{anchor}: {len(tags)} elements"
    return bool(re.search(r'class="[^"]*\bneeds-battery\b', tags[0]))


def test_panel_marks_itself_and_leaves_the_battery_tab():
    out = _node("""
      const p = make({has_battery: false}); p._activeTab = 'battery'; p._applyBatteryView();
      return [p.attrs, p._activeTab];""")
    assert out == [{"no-battery": True}, "overview"]


@pytest.mark.parametrize("settings", ["{}", "{has_battery: true}"])
def test_with_a_battery_nothing_is_hidden(settings):
    """Settings written before v1.121 have no has_battery key."""
    out = _node(f"""
      const p = make({settings}); p._activeTab = 'battery'; p._applyBatteryView();
      return [p.attrs, p._activeTab];""")
    assert out == [{"no-battery": False}, "battery"]


def test_hidden_parts_are_marked():
    assert ":host([no-battery]) .needs-battery { display: none !important; }" in SOURCE
    for anchor in (
        'data-tab="battery" onclick', 'class="batt-area', 'id="line-batt-inv"', 'id="fl-batt-inv"',
        'id="fl-inv-batt"', 'id="fl-inv-batt-pv"', 'id="sh-soh-tile"', 'id="en-batt-tile"',
        'id="en-batt-params"', 'id="en-batt-today"', 'id="en-quick-actions"', 'id="hems-kpi-soc-tile"',
        'id="hems-manual-card"', 'id="hems-layer-w0"', 'id="hems-layer-w1"', 'id="hems-layer-w2"',
        'id="hems-layer-w3"', 'id="hems-layer-prepeak"', 'id="hac-emergency"', 'id="hist-battery"',
        'id="ap-live-soc-tile"', 'id="ap-arb-card"', 'id="ap-ctx-soc-tile"', 'id="fc-integ-battery-item"',
        'id="alert-tile-bat"', 'id="hf-bat-row"',
    ):
        assert _marked(anchor), anchor


def test_health_score_does_not_count_a_missing_battery():
    values = "{pv_power: 900, load_power: 400, grid_power: 500, inverter_temp: 40}"
    out = _node(f"""
      return [make({{has_battery: false}}, {values})._calcHealthScore([]).total,
              make({{}}, {values})._calcHealthScore([]).total];""")
    assert out[0] == 100
    assert out[1] < 90      # an installation with a battery whose readings are gone


# the actions that switch a load are listed only when the load is chosen (test_panel_loads.py)
_LOADS = "boiler_surplus: {entity: 'switch.b'}, managed_loads: {ac: 'switch.a', socket2: 'switch.s'}"


def test_autopilot_lists_only_actions_that_work_without_a_battery():
    out = _node("""
      const ids = s => { const d = make(s)._getActionDefs();
        return d.actions.map(a => a.id).concat(Object.values(d.presets).flat()); };
      return [ids({has_battery: false, %s}), ids({%s}).length];""" % (_LOADS, _LOADS))
    assert out[0] == ["voltage_boiler", "voltage_klima", "voltage_critical",
                      "surplus_boiler", "surplus_klima", "surplus_gniazdko"]
    assert out[1] > 30


def test_autopilot_action_texts_do_not_mention_the_battery():
    texts = _node("""
      return make({has_battery: false, %s})._getActionDefs().actions.map(a => a.desc + a.slots.join());""" % _LOADS)
    assert not [t for t in texts if re.search(r"SOC|bateri|battery", t)]


def test_action_list_follows_a_changed_setting():
    """The settings arrive after the first render and change with the options."""
    out = _node("""
      const p = make({%s}); const before = p._getActionDefs().actions.length;
      p._settings = {has_battery: false, %s}; return [before, p._getActionDefs().actions.length];""" % (_LOADS, _LOADS))
    assert out[0] > out[1] == 6


_GUARD = "peak_load_control: {devices: [{entity: 'switch.x', name: 'Grzejnik', power_w: 2000, mode: 'shed'}]}"
_RENDER = """
      const p = make(%s);
      const els = {};
      p.shadowRoot = { getElementById: id => (els[id] = els[id] || { style: {} }) };
      p._hass = { states: { 'sensor.score': { attributes: { details:
        { score: 70, factors: { peak: 60 }, weights: { peak: 0.2 } } } } } };
      p._shId = () => 'sensor.score'; p._esc = t => t;
      p._fcStatus = {}; p._deposit = { export_value_factor: 0 };
      p._calcHEMSScore(); p._renderBoilerSurplus(); p._renderLoads(); p._renderPeakGuard(); p._renderVoltageGuard();
      p._renderStrategyPresets();
      return Object.values(els).map(e => e.innerHTML || '').join(' ');"""


def test_rendered_texts_do_not_mention_the_battery():
    html = _node(_RENDER % f"{{has_battery: false, {_GUARD}}}")
    visible = re.sub(r'<(span|label)[^>]*needs-battery.*?</\1>', "", html, flags=re.S)
    found = re.findall(r".{0,40}(?:[Bb]ateri|Ochrona Bat|SOC).{0,30}", visible)
    assert not found
    assert 'id="w4b-soc"' in html       # hidden, not removed: saving reads this field


def test_rendered_texts_with_a_battery_are_unchanged():
    html = _node(_RENDER % f"{{{_GUARD}}}")
    for text in ("Szczyt z baterii", "gdy bateria jest pełna", "ponad moc baterii",
                 "najpierw bateria przejmuje energię", "Ochrona Bat."):
        assert text in html
