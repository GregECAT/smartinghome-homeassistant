"""The "Energia i koszty" panel (frontend/meter.js) of a house: the roof, the heat pump, the night load.

A home with eLicznik, a PV inverter and a heat pump saw "Stałe obciążenie 1845 W … 15 743 zł rocznie"
(a frosty December night of the heat pump times 365) and an empty "Moc teraz". Runs the real file in node.
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest

JS = pathlib.Path(__file__).parents[1] / "custom_components" / "smartinghome" / "frontend" / "meter.js"

_HARNESS = """
const vm = require('vm'), fs = require('fs');
let Panel;
const ctx = vm.createContext({
  HTMLElement: class { attachShadow() { return this.shadowRoot = { querySelector: () => null, querySelectorAll: () => [], addEventListener() {} }; } },
  console, setTimeout, clearTimeout, setInterval, clearInterval, requestAnimationFrame: () => 0, CustomEvent: class {},
  customElements: { get: () => undefined, define: (_n, c) => { Panel = c; } },
  window: { addEventListener() {} }, document: { addEventListener() {} }, navigator: {}, localStorage: { getItem: () => null, setItem() {} },
});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const p = new Panel();
p._data = JSON.parse(fs.readFileSync(0, 'utf8'));
p._hass = { states: {}, panels: {} };
p._catalog = { vat: 1.23, tariffs: [{ id: 'G11', label: 'G11', zones: ['flat'], energy: {}, dist: {}, fixed: {} }], zone_labels: {}, fixed_labels: {} };
"""


def _node(script, data):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    run = subprocess.run([node, "-e", _HARNESS + f"console.log(JSON.stringify((() => {{ {script} }})()))", str(JS)],
                         input=json.dumps(data), capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-1500:]
    return json.loads(run.stdout)


BLOCK = {"hours": 240, "production_kwh": 62.0, "export_kwh": 12.5, "import_kwh": 442.9, "self_kwh": 49.5,
         "house_kwh": 492.4, "autarky_pct": 10.1, "self_pct": 79.8, "saved": 39.2}
PUMP = {
    "name": "Pompa Kołton", "url": "/smartinghome-pompa-ciepla", "state": {"key": "heating", "label": "Grzeje dom"}, "power_w": 2100,
    "el_today": 18.2, "cost_today": 17.71, "cop_today": 3.4, "alarms": [],
    "periods": {"today": {"el": 18.2, "cost": 17.71, "days": 1}, "yesterday": {"el": 41.0, "cost": 39.9, "days": 1},
                "last7": {"el": 280.0, "cost": 272.0, "days": 7}, "last30": {"el": 280.0, "cost": 272.0, "days": 7},
                "month": {"el": 298.2, "cost": 289.7, "days": 8}, "prev_month": {"el": 0, "cost": 0, "days": 0}},
    "share": {"days": 6, "pump_kwh": 246.0, "house_kwh": 400.0, "pct": 61.5},
}


def _house(**kw):
    """What the backend sends for a home with eLicznik (a day late), a roof and a heat pump."""
    data = {
        "settings": {"site_kind": "home", "tariff": "G11", "baseload_alert_w": 150, "import_stats": [], "export_stats": [], "pv_stat": ""},
        "assumed": False, "source": {"id": "tauron_importer:zuzycie", "ids": ["tauron_importer:zuzycie"], "name": "eLicznik"},
        "export_source": {"id": "tauron_importer:oddanie", "name": "eLicznik oddanie"}, "pv_source": {"id": "sensor.pv_total", "name": "Falownik"},
        "sources": [], "energy_all": [{"id": "sensor.pv_total", "name": "Falownik"}], "hours_count": 338, "data_until": "2026-12-12T03:00",
        "tariff": {"id": "G11", "label": "G11 — cena stała", "zones": ["flat"]}, "cost_basis": "balanced", "fixed_breakdown": {},
        "current_month": {"kwh": 442.9, "total": 367.27, "days_with_data": 12, "days": 31, "zones": {}, "forecast_total": 1013.11},
        "previous_month": None, "profile": {}, "zone_by_hour": [], "peak": {},
        "daily": [{"date": "2026-12-10", "kwh": 38.1, "variable": 30.2, "hours": 24, "zones": {}},
                  {"date": "2026-12-11", "kwh": 40.5, "variable": 32.1, "hours": 24, "zones": {}},
                  {"date": "2026-12-12", "kwh": 4.2, "variable": 3.3, "hours": 3, "zones": {}}],
        "baseload": {"w": 1845, "heat_pump": "included", "year_kwh": None, "year_cost": None, "free_day_avg_w": 1625, "work_hours_avg_w": 1031},
        "balance": {"current_month": BLOCK, "previous_month": None}, "heat_pump": PUMP,
    }
    data.update(kw)
    return data


def _text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html)).replace(" ", " ").replace(" ", " ").strip()


def _overview(**kw):
    return _node("return p._overviewHtml();", _house(**kw))


def _card(html, title):
    """The text of one card of the overview."""
    found = [_text(part) for part in html.split('<div class="card')[1:] if title in _text(part)[:120]]
    assert found, title
    return found[0]


JUNK = re.compile(r"undefined|NaN|\[object|>null<|Infinity")


@pytest.mark.parametrize("change", [
    {}, {"balance": None}, {"heat_pump": None}, {"heat_pump": {**PUMP, "share": None}}, {"daily": []}, {"assumed": True},
    {"balance": {"current_month": {**BLOCK, "self_pct": None, "autarky_pct": None}, "previous_month": BLOCK}}])
def test_the_overview_has_no_holes(change):
    assert not JUNK.search(_overview(**change))


# ── the house and its roof ──

def test_balance_of_the_house():
    card = _card(_overview(), "Bilans domu")
    for text in ("62,0 kWh", "12,5 kWh", "49,5 kWh", "492,4 kWh", "10%", "80%", "48,22 zł"):
        assert text in card, (text, card)


def test_without_the_roof_there_is_no_balance():
    assert "Bilans domu" not in _overview(balance=None)


# ── the heat pump ──

def test_the_heat_pump_has_its_own_costs():
    html = _overview()
    card = _card(html, "Pompa Kołton")
    for text in ("18,2 kWh", "17,71 zł", "41,0 kWh", "298,2 kWh", "289,70 zł", "62%"):
        assert text in card, (text, card)
    assert 'data-nav="/smartinghome-pompa-ciepla"' in html
    assert "Poprzedni miesiąc" not in card            # nothing recorded then → no row


def test_the_share_of_the_pump_waits_for_common_days():
    card = _card(_overview(heat_pump={**PUMP, "share": None}), "Pompa Kołton")
    assert "%" not in card and "Udział" in card


def test_without_a_heat_pump_there_is_no_card():
    assert "Pompa" not in _text(_overview(heat_pump=None, baseload={"w": 120, "heat_pump": None, "year_kwh": 1051, "year_cost": 800}))


# ── the night load ──

def test_a_night_with_the_heat_pump_is_no_alarm_and_no_yearly_bill():
    html = _overview()
    for title in ("Nocny pobór", "Pobór w nocy"):
        card = _card(html, title)
        assert "pompą ciepła" in card and "roczn" not in card.lower() and "przekracza próg" not in card, card
    assert not re.search(r'class="card kpi (bad|warn)"', html)


def test_the_load_without_the_heat_pump_is_judged_as_usual():
    html = _overview(baseload={"w": 320, "heat_pump": "excluded", "year_kwh": 2803, "year_cost": 2200, "free_day_avg_w": 1625, "work_hours_avg_w": 1031})
    assert "bez pompy ciepła" in _card(html, "Stałe obciążenie") and "rocznie" in _card(html, "Stałe obciążenie")
    assert 'class="card kpi bad"' in html


def test_a_house_without_a_heat_pump_sees_what_it_saw():
    html = _overview(heat_pump=None, baseload={"w": 320, "heat_pump": None, "year_kwh": 2803, "year_cost": 2200, "free_day_avg_w": 400, "work_hours_avg_w": 500})
    assert "pompy ciepła" not in _text(html) and "rocznie" in _card(html, "Stałe obciążenie")


# ── power now ──

def test_without_a_live_meter_the_last_whole_day_is_shown():
    card = _card(_overview(), "Ostatni pełny dzień")
    assert "40,5 kWh" in card and "11.12" in card and "39,48 zł" in card
    assert "Moc teraz" not in _overview()


def test_with_a_live_meter_the_power_now_stays():
    settings = {**_house()["settings"], "power_entity": "sensor.shelly_power"}
    html = _overview(settings=settings)
    assert "Moc teraz" in html and "Ostatni pełny dzień" not in html
    assert "Moc teraz" in _overview(settings={**_house()["settings"], "pstryk_meter": True})


# ── settings ──

def test_assumed_settings_are_named():
    html = _text(_overview(assumed=True))
    assert "G11 — cena stała" in html and "Ustawieniach" in html and "zapisz" in html.lower()
    assert "Panel liczy według taryfy" not in _text(_overview())


def test_the_production_counter_can_be_chosen():
    html = _node("return p._settingsHtml();", _house())
    select = re.search(r'<select name="pv_stat">(.*?)</select>', html, re.S).group(1)
    assert "automatycznie" in select and "sensor.pv_total" in select and "selected" not in select.replace('value="" selected', "")
    chosen = _house()
    chosen["settings"]["pv_stat"] = "sensor.pv_total"
    assert 'value="sensor.pv_total" selected' in _node("return p._settingsHtml();", chosen)
    assert "\"pv_stat\"" in re.search(r"const fields = \[(.*?)\];", JS.read_text(), re.S).group(1)


# ── a meter whose power has no sign (Tuya) ──

_UNSIGNED = {"site_kind": "home", "tariff": "G11", "power_sign": "unsigned", "import_stats": [], "export_stats": [],
             **{f"power_{p}": f"sensor.f{p}" for p in ("l1", "l2", "l3")}, "import_counter": "sensor.imp",
             "export_counter": "sensor.exp"}


def _live(live):
    """HA states: the meter itself (always positive, kW) and what the coordinator made of it."""
    states = {f"sensor.f{p}": {"entity_id": f"sensor.f{p}", "state": "0.9", "attributes": {"unit_of_measurement": "kW"}}
              for p in ("l1", "l2", "l3")}
    states["sensor.home_sensor_map"] = {"state": "defaults", "attributes": {
        "entity_ids": {"synthetic_grid_power": "sensor.home_grid"}}}
    states["sensor.home_grid"] = {"state": "x", "attributes": {"details": live} if live else {}}
    return f"p._hass.states = {json.dumps(states)};"


_SELLING = {"grid_w": 1500, "direction": "export", "phases": {"l1": 900, "l2": 900, "l3": -300}}
_UNKNOWN = {"grid_w": None, "direction": None, "phases": {"l1": None, "l2": None, "l3": None}}


@pytest.mark.parametrize("live, total, l1, l3", [
    (_SELLING, -1500, -900, 300), (_UNKNOWN, None, None, None), (None, None, None, None)])
def test_the_direction_of_an_unsigned_meter_comes_from_the_backend(live, total, l1, l3):
    got = _node(_live(live) + "return [p._totalDrawW(), p._phaseDrawW('l1'), p._phaseDrawW('l3')]", _house(settings=_UNSIGNED))
    assert got == [total, l1, l3]


def test_the_phases_of_a_signed_meter_are_read_as_before():
    settings = {**_UNSIGNED, "power_sign": "export_positive"}
    assert _node(_live(None) + "return [p._totalDrawW(), p._phaseDrawW('l1')]", _house(settings=settings)) == [-2700, -900]


def test_an_unknown_direction_is_explained():
    note = _node(_live(_UNKNOWN) + "return p._noPowerNote()", _house(settings=_UNSIGNED))
    assert "kierunek" in note and "10 minut" in note


def test_the_magnitude_of_the_day_is_not_shown_as_a_range():
    """min–max of |power| would say the house never sold."""
    today = {"power_entity": {"min": 10, "max": 4000}}
    script = _live(_SELLING) + "return p._phasesBody()"
    settings = {**_UNSIGNED, "power_entity": "sensor.total"}
    assert "Moc całkowita dziś" not in _text(_node(script, _house(settings=settings, phases_today=today)))
    settings["power_sign"] = "import_positive"
    assert "Moc całkowita dziś" in _text(_node(script, _house(settings=settings, phases_today=today)))


def test_the_settings_offer_a_meter_without_a_sign_and_its_counters():
    states = _live(None) + """p._hass.states['sensor.imp'] = { entity_id: 'sensor.imp', state: '10',
      attributes: { device_class: 'energy', unit_of_measurement: 'kWh', friendly_name: 'Pobrana' } };"""
    html = _node(states + "return p._settingsHtml()", _house(settings=_UNSIGNED))
    assert '<option value="unsigned" selected>' in html and "Tuya" in html
    assert 'name="import_counter"' in html and '<option value="sensor.imp" selected>Pobrana' in html
    signed = _node(states + "return p._settingsHtml()", _house(settings={**_UNSIGNED, "power_sign": "import_positive"}))
    assert '<option value="unsigned">' in signed and 'name="import_counter"' not in signed


@pytest.mark.parametrize("before, proposal, roles, expected", [
    ("import_positive", {"power_sign": "unsigned"}, ["power_l1"], "unsigned"),
    ("unsigned", {}, ["power_l1"], "import_positive"),           # a Shelly after the Tuya
    ("export_positive", {}, ["power_l1"], "export_positive"),    # as until now
    ("import_positive", {"power_sign": "unsigned"}, ["energy_stat"], "import_positive"),  # only the energy taken
])
def test_a_chosen_proposal_brings_its_sign(before, proposal, roles, expected):
    script = (f"const s = {{ power_sign: {json.dumps(before)} }};"
              f"p._applyProposal(s, {json.dumps({'mapping': {'power_l1': 'sensor.a', 'energy_stat': 'sensor.b'}, 'device_name': 'X', **proposal})},"
              f" {json.dumps(roles)}); return s;")
    got = _node(script, _house())
    assert got["power_sign"] == expected and got["meter_device"] == "X"
    assert (got.get("power_l1"), got.get("energy_stat")) == (
        "sensor.a" if "power_l1" in roles else None, "sensor.b" if "energy_stat" in roles else None)
