"""The capacity of the battery in the panel: one reading for every tab and a field to type it in.

Seven places read the setting on their own with 10.2 kWh built in, the Bateria tab said
"10.2 kWh (LiFePO4)" to everybody, the ROI tab counted the battery of the author as "Moja
instalacja" — and there was no field to enter another one (2026-12-13).

Runs the real panel.js in node (skipped when node is not installed).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest
from test_battery_capacity import CASES, ENTITY, const
from test_panel_history import COUNTERS, METER, _ledger
from test_panel_history import _run as _history
from test_panel_no_battery import _HARNESS, PANEL, SOURCE

# 50 % SOC, 2 kW into the battery, the house takes 1 kW, 10 kWh were discharged today
_PAGE = """
const els = {}, sent = [];
const el = id => (els[id] ||= { style: {}, value: '', disabled: false, textContent: null, innerHTML: '',
  classList: { add() {}, remove() {}, toggle() {} }, matches: () => false });
const page = ({ settings = {}, reading = null, admin = true, answer = async m => ({ updated: Object.keys(m.settings) }) } = {}) => {
  const p = make(settings, { battery_soc: 50, battery_power: -2000, load_power: 1000, pv_power: 3000, grid_power: 0,
    battery_charge_today: 12, battery_discharge_today: 10 });
  p._setText = Panel.prototype._setText;
  p.shadowRoot = { getElementById: el, querySelectorAll: () => [], querySelector: () => null, activeElement: null };
  const [value, unit] = reading || [];
  p._hass = {
    user: { is_admin: admin },
    states: { 'sensor.x_sensor_map': { attributes: { a: 1, b: 1, c: 1, battery_capacity_kwh: reading ? '%(entity)s' : '' } },
      ...(reading ? { '%(entity)s': { state: value, attributes: unit ? { unit_of_measurement: unit } : {} } } : {}) },
    connection: { sendMessagePromise: m => { sent.push(m); return answer(m); } },
  };
  p._roiPeriod = 'day';
  p.refreshed = 0;
  p._updateAll = () => { p.refreshed += 1; p._updateStats(); };
  return p;
};
const type = (p, text) => { el('batt-cap-input').value = text; p._onCapacityInput(); };
const text = id => els[id]?.textContent ?? null;
const quiet = () => { ctx.console = { ...console, warn() {}, error() {}, log() {} }; };
quiet();
""" % {"entity": ENTITY}


def _run(script: str, **page):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    code = (f"{_HARNESS}{_PAGE}const given = {json.dumps(page)}; const p = page(given);"
            f"(async () => {{ {script} }})().then(r => console.log(JSON.stringify(r)))"
            ".then(() => process.exit(0), e => { console.error(e); process.exit(1); });")
    run = subprocess.run([node, "-e", code, str(PANEL)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-1500:]
    return json.loads(run.stdout)


# ── one reading, the same as the backend's ───────────────────────

@pytest.mark.parametrize("settings, reading, expected", CASES)
def test_the_panel_takes_the_same_capacity_as_the_planner(settings, reading, expected):
    assert _run("return p._batteryCapacityKwh;", settings=settings, reading=reading) == pytest.approx(expected)


def test_the_range_and_the_default_are_those_of_the_backend():
    assert _run("return Panel.BATTERY_CAPACITY;") == {
        "min": const.BATTERY_CAPACITY_MIN_KWH, "max": const.BATTERY_CAPACITY_MAX_KWH,
        "default": const.DEFAULT_BATTERY_CAPACITY / 1000}


def test_a_mapped_entity_silent_for_a_while_keeps_its_last_value():
    out = _run("""
      const before = p._batteryCapacityKwh;
      p._hass.states['%s'].state = 'unavailable';
      const silent = p._batteryCapacityKwh;
      p._hass.states['%s'].state = '12';
      return [before, silent, p._batteryCapacityKwh];""" % (ENTITY, ENTITY), reading=["16", "kWh"])
    assert out == [16, 16, 12]


def test_before_home_assistant_answers_it_is_the_default():
    assert _run("const q = make(undefined); return q._batteryCapacityKwh;") == 10.2


def test_no_tab_has_a_capacity_of_its_own():
    assert "|| 10.2" not in SOURCE and "|| 10200" not in SOURCE
    its_block = SOURCE.split("/* ── Capacity of the battery")[1].split("/* ── Installation without a grid meter")[0]
    read = re.compile(r"_settings\??\.battery_capacity_kwh")
    assert len(read.findall(SOURCE)) == len(read.findall(its_block)) > 0
    assert "10.2 kWh (LiFePO4)" not in SOURCE


# ── every tab ────────────────────────────────────────────────────

_TABS = """
  p._updateStats(); p._updatePeakSellDisplay(30);
  try { p._updateFlow(); } catch (e) { if (!text('v-batt-eta-text')) throw e; }   // the rest needs the SVG
  return Object.fromEntries(['v-battery-energy-tab', 'v-battery-runtime-tab', 'v-batt-cycles-tab', 'v-batt-capacity-spec',
    'v-batt-capacity-tab', 'v-batt-wear-spec', 'v-arbitrage-tab', 'v-en-batt-energy', 'v-en-batt-runtime', 'v-batt-eta-text',
    'ap-peak-sell-kwh', 'ap-peak-sell-reserve'].map(id => [id, text(id)]));"""

# what the panel showed before this change (v1.123.4)
DEFAULT = {
    "v-battery-energy-tab": "5.1 kWh", "v-battery-runtime-tab": "4h 35min", "v-batt-cycles-tab": "1.0",
    "v-batt-capacity-spec": "10,2 kWh", "v-batt-capacity-tab": "10,2 kWh (LiFePO4)",
    "v-batt-wear-spec": "0.98 · 1.60 zł (0.16 zł/kWh)", "v-arbitrage-tab": "3.67 zł",
    "v-en-batt-energy": "5.1 kWh", "v-en-batt-runtime": "4h 35min", "v-batt-eta-text": "~2h 33min do pełna",
    "ap-peak-sell-kwh": "3.1 kWh", "ap-peak-sell-reserve": "1.5 kWh",
}
TWENTY = {
    "v-battery-energy-tab": "10.0 kWh", "v-battery-runtime-tab": "9h 0min", "v-batt-cycles-tab": "0.5",
    "v-batt-capacity-spec": "20 kWh", "v-batt-capacity-tab": "20 kWh (LiFePO4)",
    "v-batt-wear-spec": "0.50 · 1.60 zł (0.16 zł/kWh)", "v-arbitrage-tab": "7.20 zł",
    "v-en-batt-energy": "10.0 kWh", "v-en-batt-runtime": "9h 0min", "v-batt-eta-text": "~5h 0min do pełna",
    "ap-peak-sell-kwh": "6.0 kWh", "ap-peak-sell-reserve": "3.0 kWh",
}


@pytest.mark.parametrize("page, expected", [
    ({}, DEFAULT),
    ({"reading": ["200", "Ah"]}, DEFAULT),
    ({"settings": {"battery_capacity_kwh": 20}}, TWENTY),
    ({"settings": {"battery_capacity_kwh": "20"}}, TWENTY),
    ({"reading": ["20000", "Wh"]}, TWENTY),
])
def test_every_tab_counts_with_the_capacity_of_this_house(page, expected):
    assert _run(_TABS, **page) == expected


@pytest.mark.parametrize("kwh, shown", [(7.68, "7,68 kWh"), (14.2, "14,2 kWh"), (30, "30 kWh")])
def test_the_capacity_is_shown_as_it_was_typed(kwh, shown):
    assert _run("p._updateStats(); return text('v-batt-capacity-spec');", settings={"battery_capacity_kwh": kwh}) == shown


def test_the_history_tab_counts_cycles_of_the_mapped_battery():
    t = _history(f"""
      p._hass.states['{ENTITY}'] = {{ state: '20000', attributes: {{ unit_of_measurement: 'Wh' }} }};
      await open('day', '2026-12-01'); return texts();""",
        ledger=_ledger({0: (2.0, 20.0, 0.0)}), stats=COUNTERS, battery=True,
        sensor_map={**METER, "battery_capacity_kwh": ENTITY})
    assert (t["hist-bat-cycles"], t["hist-bat-cap"]) == ("0.24", "20.0")


def test_the_roi_of_my_installation_uses_my_battery():
    out = _run("""
      const cards = (settings, profile) => {
        const q = page({ settings: { roi_investment: 50000, roi_profile: profile, ...settings } });
        q._ledgerSummary = () => ({ pv_kwh: 30, import_kwh: 6, export_kwh: 12, pv_to_home_kwh: 10, pv_to_battery_kwh: 8,
          load_kwh: 24, coverage_h: 24 });
        el('roi-scenario-cards').innerHTML = '';
        q._updateRoi();
        return el('roi-scenario-cards').innerHTML;
      };
      const own = kwh => cards({ battery_capacity_kwh: kwh }, 'real'), preset = Object.keys(Panel.INSTALLATION_PRESETS)[1];
      return [cards({}, 'real').length > 1000, cards({}, 'real') === own(10.2), own(20) === own(10.2),
              cards({}, preset) === cards({ battery_capacity_kwh: 20 }, preset)];""")
    assert out == [True, True, False, True]


# ── the field ────────────────────────────────────────────────────

def _tag(element_id: str) -> str:
    tags = [t for t in re.findall(r"<[a-z][^<>]*>", SOURCE) if f'id="{element_id}"' in t]
    assert len(tags) == 1, f"{element_id}: {len(tags)} elements"
    return tags[0]


def test_the_battery_tab_has_the_field():
    battery_tab = SOURCE.split('<div class="tab-content" data-tab="battery">')[1].split('<div class="tab-content"')[0]
    for element_id in ("batt-cap-input", "batt-cap-save", "batt-cap-hint", "batt-cap-msg"):
        assert _tag(element_id) in battery_tab
    # text, not number: a browser in English drops the comma of "12,5" in a number field → 125
    assert 'type="text"' in _tag("batt-cap-input") and 'inputmode="decimal"' in _tag("batt-cap-input")
    assert "_onCapacityInput()" in _tag("batt-cap-input")
    assert "_saveBatteryCapacity()" in _tag("batt-cap-save")


_FIELD = "p._updateStats(); return [els['batt-cap-input'].value, els['batt-cap-input'].placeholder, text('batt-cap-hint')];"


@pytest.mark.parametrize("page, value, placeholder, hint", [
    ({"settings": {"battery_capacity_kwh": 14.2}}, "14,2", "10,2", "puste pole = domyślne 10,2 kWh"),
    ({"settings": {"battery_capacity_kwh": 14.2}, "reading": ["16", "kWh"]}, "14,2", "16", f"puste pole = 16 kWh z encji {ENTITY}"),
    ({"reading": ["16", "kWh"]}, "", "16", f"16 kWh z encji {ENTITY}"),
    ({}, "", "10,2", "domyślne 10,2 kWh"),
    ({"reading": ["200", "Ah"]}, "", "10,2", f"{ENTITY} podaje Ah"),
    ({"reading": ["unavailable", "kWh"]}, "", "10,2", f"{ENTITY} nie podaje pojemności"),
    ({"settings": {"battery_capacity_kwh": 10240}}, "", "10,2", "domyślne 10,2 kWh"),
])
def test_the_field_says_where_the_capacity_comes_from(page, value, placeholder, hint):
    out = _run(_FIELD, **page)
    assert out[:2] == [value, placeholder]
    assert hint in out[2]


def test_a_refresh_does_not_erase_what_is_being_typed():
    assert _run("type(p, '14'); p._updateStats(); return els['batt-cap-input'].value;") == "14"


def test_the_answer_to_the_last_save_goes_away_with_the_next_number():
    out = _run("""
      type(p, '20'); await p._saveBatteryCapacity(); const saved = text('batt-cap-msg');
      type(p, '21'); return [saved, text('batt-cap-msg')];""")
    assert "Zapisano" in out[0] and out[1] == ""


def test_only_an_administrator_can_change_it():
    script = """p._updateStats();
      return [els['batt-cap-input'].disabled, els['batt-cap-save'].style.display, text('batt-cap-hint')];"""
    disabled, button, hint = _run(script, admin=False)
    assert (disabled, button) == (True, "none") and "zmienia administrator" in hint
    disabled, button, hint = _run(script)
    assert (disabled, button) == (False, "") and "administrator" not in hint


_SAVE = """
  p._updateStats(); type(p, %s); await p._saveBatteryCapacity();
  return { sent: sent.map(m => [m.type, m.settings]), kwh: p._batteryCapacityKwh, setting: p._settings.battery_capacity_kwh ?? null,
           msg: text('batt-cap-msg'), refreshed: p.refreshed, spec: text('v-batt-capacity-spec'), input: els['batt-cap-input'].value };"""


@pytest.mark.parametrize("typed, kwh, shown", [("14,2", 14.2, "14,2"), ("7.68", 7.68, "7,68"), (" 20 ", 20, "20"),
                                               ("1", 1, "1"), ("200", 200, "200"), ("20 kWh", 20, "20")])
def test_a_typed_capacity_is_saved_and_shown_at_once(typed, kwh, shown):
    out = _run(_SAVE % json.dumps(typed))
    assert out["sent"] == [["smartinghome/settings/update", {"battery_capacity_kwh": kwh}]]
    assert (out["kwh"], out["spec"], out["input"]) == (kwh, f"{shown} kWh", shown)
    assert "Zapisano" in out["msg"] and "plan" in out["msg"] and out["refreshed"] == 1


@pytest.mark.parametrize("typed", ["10240", "0,5", "0", "-3", "dużo", "201", "1,2,3", "200 Ah"])
def test_a_capacity_no_battery_has_is_refused(typed):
    out = _run(_SAVE % json.dumps(typed), settings={"battery_capacity_kwh": 14.2})
    assert out["sent"] == [] and out["kwh"] == 14.2
    assert "od 1 do 200 kWh" in out["msg"] and "Zapisano" not in out["msg"]
    assert out["input"] == typed      # left to be corrected


@pytest.mark.parametrize("reading, kwh", [(None, 10.2), (["16", "kWh"], 16)])
def test_an_empty_field_goes_back_to_the_entity_or_the_default(reading, kwh):
    out = _run(_SAVE % '""', settings={"battery_capacity_kwh": 14.2}, reading=reading)
    assert out["sent"] == [["smartinghome/settings/update", {"battery_capacity_kwh": None}]]
    assert out["kwh"] == kwh and out["input"] == "" and "Zapisano" in out["msg"]


@pytest.mark.parametrize("settings, kwh", [({"battery_capacity_kwh": 14.2}, 14.2), ({}, 10.2)])
def test_a_refused_save_is_said_and_changes_nothing(settings, kwh):
    out = _run("""
      p._hass.connection.sendMessagePromise = async () => { throw new Error('unauthorized'); };
      """ + _SAVE % '"20"', settings=settings)
    assert (out["kwh"], out["setting"]) == (kwh, settings.get("battery_capacity_kwh"))
    assert "Nie zapisano" in out["msg"] and "✅" not in out["msg"]
    assert out["input"] == "20"
