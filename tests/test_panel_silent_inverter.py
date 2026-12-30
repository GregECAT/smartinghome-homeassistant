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
const house = ({pv = null, sun = DAY, exists = true, load = null, battery = false, nm = {}} = {}) => {
  const states = { 'sun.sun': { state: sun, attributes: {} } };
  if (exists) states['sensor.roof'] = { state: pv === null ? 'unavailable' : String(pv), attributes: {} };
  if (load !== null) states['sensor.house'] = { state: String(load), attributes: {} };
  const p = page({grid_meter: true}, states, {pv_power: pv, load_power: 2214, grid_power: -2214, ...nm});
  p._settings.has_battery = battery;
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

_SELLS = "{nm: {load_power: null, grid_power: 1385}}"


def _show(house, *ids):
    return _page(_HOUSE + f"return show(house({house}), {', '.join(repr(i) for i in ids)});")


def test_no_reading_in_daylight_is_not_zero_production():
    assert _show("", "v-pv", "v-pv-today", "v-inv-p", "v-en-pv-power", "v-en-pv-total", "v-en-forecast-now") == [
        "—", "brak danych z falownika", "—", "—", "—", "—"]


def test_the_surplus_of_a_house_without_a_battery_is_what_the_meter_shows():
    """Production − use = what goes to the grid, whatever the two are."""
    assert _show("", "v-surplus", "v-en-surplus") == ["-2214 W", "-2214 W"]
    assert _show(_SELLS, "v-surplus", "v-en-surplus") == ["+1385 W", "+1385 W"]


def test_with_a_battery_there_is_no_surplus_to_tell():
    assert _show("{battery: true}", "v-surplus", "v-en-surplus") == ["—", "—"]


def test_the_house_uses_at_least_what_it_buys():
    assert _show("", "v-load", "v-en-load-power", "v-load-today") == [
        "≥ 2.2 kW", "≥ 2.2 kW", "Tyle dom bierze z sieci. Prądu z paneli nie widać — brak danych z falownika."]


def test_a_house_that_sells_with_an_unknown_production_says_why_its_use_is_not_known():
    """30.12.2026: a bare dash looked like a meter connected the wrong way."""
    assert _show(_SELLS, "v-load", "v-en-load-power", "v-load-today") == [
        "nieznane", "nieznane", "Licznik widzi tylko prąd oddawany do sieci. Zużycie policzę, gdy wrócą dane z falownika."]


@pytest.mark.parametrize("battery", ["true", "false"])
def test_when_the_meter_is_silent_too_nothing_is_said_about_it(battery):
    """The meter of many inverters is read through the inverter: both go silent together."""
    house = f"{{battery: {battery}, nm: {{load_power: null, grid_power: null}}}}"
    assert _show(house, "v-load", "v-load-today", "v-pv", "v-surplus") == ["—", "", "—", "—"]


def test_the_roof_gives_at_least_what_is_sold():
    assert _show(_SELLS, "v-pv", "v-pv-today", "v-en-pv-power") == [
        "≥ 1.4 kW", "brak danych z falownika — tyle na pewno idzie do sieci", "≥ 1.4 kW"]


def test_what_a_house_with_a_battery_sells_may_come_from_it():
    assert _show("{battery: true, nm: {load_power: null, grid_power: 1385}}", "v-pv", "v-pv-today") == [
        "—", "brak danych z falownika"]


def test_the_note_goes_away_with_the_silence():
    out = _page(_HOUSE + """
      const p = house(); show(p, 'v-load');
      p._nm = k => ({pv_power: 3000, load_power: 1600, grid_power: 1400})[k] ?? null;
      return show(p, 'v-load', 'v-load-today');""")
    assert out == ["1.6 kW", ""]


@pytest.mark.parametrize("hours, text", [(2.4, "≥ 2.0"), (0, "2.0")])
def test_the_use_of_a_day_with_silent_hours_is_the_least_it_was(hours, text):
    out = _page(_HOUSE + f"""
      const p = house();
      p._ledgerToday = () => ({{pv_unknown_h: {hours}, battery_charge_kwh: 0, battery_discharge_kwh: 0}});
      p._hass.states['sensor.smartinghome_load_day'] = {{ state: '2.0', attributes: {{}} }};
      return show(p, 'v-load-day');""")
    assert out == [text]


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


def test_the_alarm_tab_does_not_say_all_is_well_with_a_silent_inverter():
    out = _page(_HOUSE + """
      const text = pv => { const p = house({pv}); p._renderActiveAlerts([]); p._renderAlertTiles();
        return [p.els['alert-list-items'].innerHTML.replace(/<[^>]*>/g, ''), p.els['at-comm-issue'].textContent, p._calcHealthScore([]).pv]; };
      return [text(null), text(900)];""")
    assert out == [["⚫Brak alertów, ale falownik nie podaje danych", "🟡 Brak danych z falownika — sprawdź jego połączenie", 50],
                   ["✅Brak aktywnych alertów — instalacja działa prawidłowo", "✅ Połączenie stabilne", 100]]


# ── a meter without a sign that has not told the direction yet (after a restart in daylight) ──

_WAITING = """
const waiting = (details, nm = {}) => {
  const p = house({pv: 3000, nm: {load_power: null, grid_power: null, ...nm}});
  p._shId = k => (k === 'synthetic_grid_power' ? 'sensor.grid' : null);
  p._hass.states['sensor.grid'] = { state: 'unknown', attributes: details ? { details } : {} };
  return p;
};
const IDS = ['v-grid', 'v-grid-dir', 'v-load', 'v-load-today', 'v-en-load-power', 'v-surplus', 'v-en-surplus', 'v-pv'];
"""


def test_a_direction_not_known_yet_is_not_zero():
    out = _page(_HOUSE + _WAITING + "return show(waiting({grid_w: null, direction: null, phases: {}}), ...IDS);")
    assert out == ["—", "CZEKAM NA LICZNIK", "—", "Czekam, aż licznik poda kierunek.", "—", "—", "—", "3.0 kW"]


def test_a_known_direction_is_shown():
    out = _page(_HOUSE + _WAITING + """
      return show(waiting({grid_w: 1100, direction: 'export', phases: {}}, {grid_power: 1100, load_power: 1900}), ...IDS);""")
    assert out == ["1.1 kW", "ODDAWANIE DO SIECI", "1.9 kW", "", "1.9 kW", "+1100 W", "+1100 W", "3.0 kW"]


def test_other_meters_stay_as_they_were():
    """A meter that is only silent for a moment has no direction to wait for."""
    out = _page(_HOUSE + _WAITING + "return show(waiting(null), 'v-grid', 'v-grid-dir', 'v-load');")
    assert out == ["0 W", "", "0 W"]
