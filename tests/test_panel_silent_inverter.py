"""The panel while the inverter says nothing (2026-12-30, a cloud inverter whose account was locked).

In full daylight the start page showed "Produkcja PV 0 W", the surplus −2214 W and, on the tab Awarie,
"Produkcja w normie": a missing reading passed for no production, and the house seemed to use only what
it bought.

Runs the real panel.js in node (skipped when node is not installed).
"""
import pytest
from test_panel_no_grid_meter import _page

_HOUSE = """
const DAY = 'above_horizon', NIGHT = 'below_horizon';
const house = ({pv = null, sun = DAY, exists = true, load = null, nm = {}} = {}) => {
  const states = { 'sun.sun': { state: sun, attributes: {} } };
  if (exists) states['sensor.roof'] = { state: pv === null ? 'unavailable' : String(pv), attributes: {} };
  if (load !== null) states['sensor.house'] = { state: String(load), attributes: {} };
  const p = page({grid_meter: true}, states, {pv_power: pv, load_power: 2214, grid_power: -2214, ...nm});
  p._m = k => ({ pv_power: 'sensor.roof', load_power: 'sensor.house' })[k] || '';
  p._flow = () => {};
  p._renderSubstringBoxes = p._renderOverviewWeather = () => {};
  const byId = p.shadowRoot.getElementById;
  p.shadowRoot.getElementById = id => (id === 'v-inv-img' ? null : byId(id));
  p._inverterAcW = () => pv;
  p._renderAlertTiles = Panel.prototype._renderAlertTiles;
  p._setTileStatus = (id, level, el, text) => p._setText(el, text);
  return p;
};
const show = (p, ...ids) => { p._updateFlow(); p._updateLivePower(); return ids.map(id => p.els[id].textContent); };
"""


def _show(house, *ids):
    return _page(_HOUSE + f"return show(house({house}), {', '.join(repr(i) for i in ids)});")


def test_no_reading_in_daylight_is_not_zero_production():
    assert _show("", "v-pv", "v-pv-today", "v-inv-p", "v-en-pv-power", "v-en-pv-total", "v-en-forecast-now") == [
        "—", "brak danych z falownika", "—", "—", "—", "—"]


def test_without_the_production_there_is_no_surplus_to_tell():
    assert _show("", "v-surplus", "v-en-surplus") == ["—", "—"]


def test_the_house_uses_at_least_what_it_buys():
    assert _show("", "v-load", "v-en-load-power") == ["≥ 2.2 kW", "≥ 2.2 kW"]


def test_a_house_that_sells_with_an_unknown_production_says_nothing_about_its_use():
    assert _show("{nm: {load_power: null, grid_power: 900}}", "v-load", "v-en-load-power") == ["—", "—"]


def test_a_measured_use_stays_as_it_is():
    assert _show("{load: 2214}", "v-load", "v-en-load-power") == ["2.2 kW", "2.2 kW"]


@pytest.mark.parametrize("house", [
    "{sun: NIGHT}",  # many inverters go silent after sunset
    "{exists: false}",  # no inverter in the house, or none chosen yet
    "{pv: 0}",  # it says itself that it gives nothing
])
def test_otherwise_zero_is_zero(house):
    assert _show(house, "v-pv", "v-load", "v-surplus", "v-en-pv-power", "v-inv-p") == [
        "0 W", "2.2 kW", "-2214 W", "0 W", "0 W"]


def test_a_working_inverter():
    assert _show("{pv: 3000}", "v-pv", "v-load", "v-surplus", "v-en-surplus", "v-en-pv-total") == [
        "3.0 kW", "2.2 kW", "+786 W", "+786 W", "3.0 kW"]


@pytest.mark.parametrize("house, text", [
    ("{}", "⚫ Brak danych z falownika"), ("{pv: 900}", "✅ Produkcja w normie"),
    ("{sun: NIGHT}", "🌙 Noc — brak produkcji")])
def test_the_alarm_tab_does_not_praise_a_production_it_cannot_see(house, text):
    assert _page(_HOUSE + f"const p = house({house}); p._renderAlertTiles(); return p.els['at-pv-issue'].textContent;") == text
