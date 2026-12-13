"""The start page of a house without a live grid meter uses what the operator's meter has sent.

Such a page was almost empty after dark: 0 W of production and "—" in two dozen places, while the
last day, the cost of the month and the forecast of the bill were already known to the cost panel.

Runs the real panel.js in node (skipped when node is not installed).
"""
import json
import re

import pytest
from test_panel_no_battery import SOURCE
from test_panel_no_grid_meter import _page

SUMMARY = {
    "tariff": {"id": "G11", "kind": "home", "needs_input": False},
    "source": {"id": "tauron:in"}, "data_until": "2026-12-12T03:00",
    "daily": [
        {"date": "2026-12-10", "kwh": 30.0, "hours": 24, "variable": 20.0},
        {"date": "2026-12-11", "kwh": 24.0, "hours": 24, "variable": 10.0},
        {"date": "2026-12-12", "kwh": 5.0, "hours": 4, "variable": 4.0},
    ],
    "current_month": {"kwh": 440.0, "total": 300.0, "forecast_total": 1000.0, "days_with_data": 12, "days": 31},
    "exchange": {"current_month": {"import_kwh": 446.0, "export_kwh": 25.0}},
    "balance": None, "heat_pump": {"name": "Pompa ciepła", "power_w": 2400},
}
MONTH = {"hours": 240, "house_kwh": 500.0, "autarky_pct": 12.4, "self_pct": 71.0, "saved": 40.0}


def _view(**changes):
    out = _page(f"return page({{grid_meter: false}})._operatorMeterView({json.dumps({**SUMMARY, **changes})});")
    text = {k: " ".join(re.sub(r"<[^>]+>", " ", v).split()) for k, v in out.items()}
    return {**text, "house": text["day"] + " " + text["house"]}       # two parts of one card


def test_the_last_whole_day_stands_in_for_the_live_power():
    house = _view()["house"]
    assert "24,0 kWh" in house and "11.12" in house and "12,30 zł" in house        # 10.00 net + VAT
    assert "5,0 kWh" not in house, "a day of four hours is not a day"
    assert "z sieci" in house, "what was bought is not all the house used"


def test_the_pump_is_the_one_thing_known_live():
    assert "2,4 kW" in _view()["house"]
    assert "Pompa" not in _view(heat_pump=None)["house"]


def test_the_bill_is_the_one_from_the_cost_panel():
    bill = _view()["bill"]
    assert "369,00 zł" in bill and "12 z 31 dni" in bill and "1 230 zł" in bill
    assert "25 kWh" in _view()["grid"] and "440 kWh" in _view()["grid"]


def test_a_company_sees_net_prices_as_in_the_cost_panel():
    bill = _view(tariff={"id": "C13", "kind": "business", "needs_input": False})["bill"]
    assert "300,00 zł" in bill and "netto" in bill and "netto" not in _view()["bill"]


def test_no_price_no_cost():
    out = _view(tariff={"id": "own", "kind": "home", "needs_input": True})
    assert "zł" not in "".join(out.values()) and "24,0 kWh" in out["house"]


def test_the_sun_share_comes_with_the_first_common_hours():
    assert "słońce" not in _view()["house"].lower()
    house = _view(balance={"current_month": MONTH, "previous_month": None})["house"]
    assert "500 kWh" in house and "12%" in house


def test_the_first_days_have_no_forecast():
    month = {"kwh": 20.0, "total": 15.0, "days_with_data": 1, "days": 31}
    bill = _view(current_month=month, daily=[])["bill"]
    assert "undefined" not in bill and "NaN" not in bill and "po 3 dniach" in bill


@pytest.mark.parametrize("summary", ["null", "{}", "{source: null, daily: []}"])
def test_without_an_operator_meter_only_the_explanation_stays(summary):
    out = _page(f"return page({{grid_meter: false}})._operatorMeterView({summary});")
    assert "licznika sieci" in out["house"] and out["grid"] == "" and out["bill"] == ""


def test_the_meter_is_asked_rarely_and_only_where_it_is_needed():
    out = _page(f"""
      const run = (attrs, reply, times) => {{
        const p = page(attrs); let asked = 0;
        p._hass.connection = {{ sendMessagePromise: m => {{ asked++; p.type = m.type; return reply(); }} }};
        for (const t of times) {{ p._now = () => t; p._updateOperatorMeter(); }}
        return [asked, p.type || ''];
      }};
      const ok = () => Promise.resolve({json.dumps(SUMMARY)});
      const min = 60000;
      return [run({{grid_meter: false}}, ok, [1, 2 * min, 9 * min, 11 * min]), run({{grid_meter: true}}, ok, [1, 20 * min])];""")
    assert out == [[2, "smartinghome/meter/summary"], [0, ""]]


def test_the_pump_in_the_house_card_is_as_fresh_as_its_own_tile():
    """The operator's data is asked for every 10 minutes, the pump every 30 seconds — one page, one power."""
    out = _page(f"""
      const p = page({{grid_meter: false}});
      p._op = {json.dumps(SUMMARY)};
      return [2400, 0, null].map(w => {{
        p._hp = w === null ? null : {{ name: 'Pompa ciepła', state: {{ key: 'heating', label: 'Grzeje dom' }}, mode: 'auto', power_w: w, alarms: [] }};
        p._renderHeatPumpTile();
        return p.shadowRoot.getElementById('ov-no-meter').innerHTML || '';
      }});""")
    runs, stops, gone = (" ".join(re.sub(r"<[^>]+>", " ", v).split()) for v in out)
    assert "2,4 kW" in runs and "0,0 kW" in stops and "kW" not in gone and "licznika sieci" in gone


@pytest.mark.parametrize("anchor", [
    'id="v-load"', 'id="ov-phases"', 'id="ov-grid-live"', 'id="ov-autarky"', 'id="ov-surplus"', 'id="ov-net-grid"',
    'id="ov-money"', 'id="ov-hems-score"'])
def test_places_that_could_only_show_a_dash_are_hidden(anchor):
    tags = [t for t in re.findall(r"<[a-z][^<>]*>", SOURCE) if anchor in t]
    assert len(tags) == 1 and re.search(r'class="[^"]*\bneeds-grid-meter\b', tags[0]), tags


@pytest.mark.parametrize("anchor", ['id="ov-no-meter"', 'id="ov-operator-day"', 'id="ov-operator-grid"', 'id="ov-operator-bill"'])
def test_the_replacements_are_only_for_such_a_house(anchor):
    tags = [t for t in re.findall(r"<[a-z][^<>]*>", SOURCE) if anchor in t]
    assert len(tags) == 1 and re.search(r'class="[^"]*\bonly-no-grid-meter\b', tags[0]), tags


def test_health_tiles_without_a_reading_are_left_out():
    out = _page("""
      const draw = (attrs, values) => {
        const p = page(attrs);
        for (const [id, v] of Object.entries(values)) p.shadowRoot.getElementById(id).textContent = v;
        p._hideEmptyHealthTiles();
        return ['sh-inv-tile', 'sh-grid-tile', 'sh-diag-tile', 'sh-card'].map(id => p.shadowRoot.getElementById(id).style.display || '');
      };
      const none = { 'sh-inv-temp': '—', 'sh-pf-val': '—', 'sh-diag-icon': '—' };
      return [draw({grid_meter: false}, none), draw({grid_meter: false}, {...none, 'sh-inv-temp': '41.0'}), draw({grid_meter: true}, none)];""")
    assert out == [["none"] * 4, ["", "none", "none", ""], [""] * 4]
