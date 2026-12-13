"""The panel of an installation without a grid meter (sensor map attribute grid_meter = false).

The overview showed the house using 0 W and nothing bought from the grid, 0.00 zł of cost, a
green "Pomiar OK" for a meter that is not there, and the health score fell for its silence.

Runs the real panel.js in node (skipped when node is not installed).
"""
import json

import pytest
from test_panel_no_battery import SOURCE, _node

_PAGE = """
const page = (attrs, states = {}, nm = {}) => {
  const p = make({has_battery: false}, nm);
  const els = {};
  p.shadowRoot = { getElementById: id => (els[id] ||= { style: {}, classList: { add() {}, remove() {} }, textContent: null,
    querySelectorAll: () => [] }), querySelectorAll: () => [], querySelector: () => null };
  p._setText = Panel.prototype._setText;
  p._hass = { states: { 'sensor.x_sensor_map': { attributes: { a: 1, b: 1, c: 1, ...attrs } }, ...states } };
  p.els = els;
  return p;
};
"""


def _page(script):
    return _node(_PAGE + script)


@pytest.mark.parametrize("attrs, has_meter", [("{grid_meter: false}", False), ("{grid_meter: true}", True), ("{}", True)])
def test_the_flag_comes_from_the_sensor_map(attrs, has_meter):
    """A backend older than v1.123 does not send it: nothing changes."""
    assert _page(f"return page({attrs})._hasGridMeter;") is has_meter


def test_what_is_not_measured_is_a_dash():
    ids = ["v-load", "v-grid", "v-grid-import", "v-surplus", "ov-cost", "ov-balance", "v-en-autarky",
           "roi-import", "hist-cost-val", "at-meter-import", "hac-sb-sur"]
    out = _page(f"""
      const show = attrs => {{ const p = page(attrs); return {json.dumps(ids)}.map(id => {{ p._setText(id, '0 W'); return p.els[id].textContent; }}); }};
      return [show({{grid_meter: false}}), show({{grid_meter: true}})];""")
    assert out == [["—"] * len(ids), ["0 W"] * len(ids)]


def test_production_is_still_shown():
    out = _page("""
      const p = page({grid_meter: false});
      for (const id of ['v-pv', 'v-pv-today', 'v-en-pv-today', 'roi-pv']) p._setText(id, '3.0');
      return Object.values(p.els).map(e => e.textContent);""")
    assert out == ["3.0"] * 4


def test_the_flow_picture_does_not_claim_a_house_without_consumption():
    out = _page("""
      const draw = attrs => {
        const p = page(attrs, {}, {pv_power: 3000, grid_power: attrs.grid_meter ? 2400 : null, load_power: attrs.grid_meter ? 600 : null});
        p.flows = {};
        p._flow = (id, on) => { p.flows[id] = on; };
        p._renderSubstringBoxes = p._renderOverviewWeather = p._inverterAcW = () => 0;
        try { p._updateFlow(); } catch (e) { if (!p.flows['fl-inv-load']) throw e; }
        return [p.els['v-grid-dir'].textContent, p.els['v-load'].textContent, p.flows['fl-inv-load'], p.flows['fl-inv-grid'],
                p.els['home-node'].style.borderColor === 'rgba(46,204,113,0.5)'];
      };
      return [draw({grid_meter: false}), draw({grid_meter: true})];""")
    assert out[0] == ["BRAK LICZNIKA SIECI", "—", True, False, False]
    assert out[1] == ["ODDAWANIE DO SIECI", "600 W", True, True, True]


def test_health_score_does_not_count_a_meter_that_is_not_there():
    values = "{pv_power: 3000, inverter_power: 2950, voltage_l1: 235}"
    out = _page(f"""
      const total = attrs => page(attrs, {{}}, {values})._calcHealthScore([]).total;
      return [total({{grid_meter: false}}), total({{grid_meter: true}})];""")
    assert out[0] == 100 and out[1] < 100


def test_an_inverter_that_sends_no_temperature_but_works_is_healthy():
    out = _page("""
      const t = v => page({}, {}, v)._calcHealthScore([]).scores?.inv ?? page({}, {}, v)._calcHealthScore([]).inv;
      return [t({pv_power: 3000}), t({})];""")
    assert out == [100, 50]


def test_the_overview_says_why():
    assert ":host(:not([no-grid-meter])) .only-no-grid-meter { display: none !important; }" in SOURCE
    note = SOURCE[SOURCE.index('id="ov-no-meter"'):][:900]
    assert "only-no-grid-meter" in SOURCE[SOURCE.index('id="ov-no-meter"') - 60:][:200]
    assert "licznika sieci" in note and "Energia i koszty" in note


def test_power_given_in_kilowatts_is_shown_in_watts():
    """Growatt MIX reports kW; its battery and grid come as computed sensors."""
    out = _page("""
      const kw = (state, unit) => ({ state, attributes: { unit_of_measurement: unit } });
      const p = page({pv_power: 'sensor.pv', battery_soc: 'sensor.soc', battery_power: '', entity_ids: {synthetic_battery_power: 'sensor.bat'}},
        {'sensor.pv': kw('2.5', 'kW'), 'sensor.soc': kw('55', '%'), 'sensor.bat': kw('-900', 'W')});
      p._nm = Panel.prototype._nm;
      return [p._nm('pv_power'), p._nm('battery_soc'), p._nm('battery_power')];""")
    assert out == [2500, 55, -900]


def test_the_chart_of_the_last_hours_asks_for_watts():
    """The recorder keeps the unit of the sensor; the live point of the same line is in W."""
    chart = SOURCE[SOURCE.index("[SH] Forecast charts: fetching fresh data"):][:1500]
    assert "units: { power: 'W' }" in chart


def test_the_guide_describes_the_integration_that_home_assistant_has():
    guide = SOURCE[SOURCE.index("brand === 'growatt') {\n      sec2"):][:1800]
    assert "HACS → Integracje" not in guide and "growatt_" not in guide
    assert "Dodaj integrację" in guide and "Smart Meter" in guide
