"""The "Historia" tab of any house (2026-12-13).

The calendar asked the recorder for `sensor.today_s_pv_generation`, an entity of the author's
GoodWe: with another inverter every day of the calendar had 0 kWh. Days before the energy ledger
were read from five more fixed entities, with import and export swapped and priced with the
author's tariff. The calendar now shows the ledger; the days before it come from the counters of
the sensor map, and what nobody recorded or measures is said to be so instead of a zero.

The days are made by the real energy_ledger.py and drawn by the real panel.js in node
(skipped when node is not installed).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import date, timedelta

import pytest
from test_energy_history import _count, el
from test_panel_no_battery import _HARNESS, PANEL

TODAY = date(2026, 12, 13)
METER = {"grid_meter": True, "pv_today": "sensor.roof_today", "total_energy_import": "sensor.meter_in",
         "total_energy_export": "sensor.meter_out", "battery_charge_today": "sensor.bat_in",
         "battery_discharge_today": "sensor.bat_out"}
NO_METER = {"grid_meter": False, "pv_today": "sensor.growatt_day", "brand": "growatt"}

_PAGE = """
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
vm.runInContext(`{ const Real = Date, now = new Real('2026-12-13T18:00:00').getTime();
  globalThis.Date = class extends Real { constructor(...a) { a.length ? super(...a) : super(now); } static now() { return now; } }; }`, ctx);
const D = vm.runInContext('Date', ctx), asked = [], files = [], els = {};
ctx.Blob = class { constructor(parts) { files.push(parts.join('')); } };
ctx.URL = { createObjectURL: () => '', revokeObjectURL() {} };
ctx.document.createElement = () => ({ click() {} });
const el = id => (els[id] ||= { style: {}, classList: { add() {}, remove() {}, toggle() {} }, textContent: null, innerHTML: '' });
const p = make({ has_battery: input.battery }, { pv_power: 1000, pv1_power: 600, pv2_power: 400 });
p._setText = Panel.prototype._setText;
p.shadowRoot = { getElementById: el, querySelectorAll: () => [], querySelector: () => null };
p._hass = {
  states: { 'sensor.x_sensor_map': { attributes: { a: 1, b: 1, c: 1, ...input.map } } },
  callWS: async q => {
    asked.push(q);
    if (q.type === 'smartinghome/energy/ledger') {
      if (!input.days) throw new Error('not ready');
      const days = Object.fromEntries(Object.entries(input.days).filter(([d]) => d >= q.start && d <= q.end));
      return { summary: input.summaries[`${q.start} ${q.end}`], ...(q.days ? { days } : {}) };
    }
    if (!input.stats) throw new Error('no recorder');
    return Object.fromEntries(q.statistic_ids.filter(id => input.stats[id]).map(id => [id,
      Object.entries(input.stats[id]).map(([d, change]) => ({ start: new D(d + 'T00:00:00').getTime(), change }))
        .filter(s => s.start >= new D(q.start_time).getTime() && s.start <= new D(q.end_time).getTime())]));
  },
};
Object.assign(p, { _activeTab: 'history', _histPeriod: 'day', _histDate: new D(), _histCalendarDirty: false });
const open = async (period, day) => { p._histPeriod = period; if (day) p._histDate = new D(day + 'T12:00:00'); await p._updateHistoryTab(); };
const texts = () => Object.fromEntries(Object.entries(els).map(([k, e]) => [k, e.textContent]));
"""


def _ledger(days):
    """{days back: (pv, import, export[, hours])} of a house; import None — no grid meter."""
    ledger = el.EnergyLedger(None, "test")
    for back, (pv, imp, exp, *hours) in days.items():
        day = TODAY - timedelta(days=back)
        if pv == 0 and imp is None:
            ledger._record(day)
        else:
            _count(ledger, day, pv, imp, exp, *hours)
    return ledger


def _run(script, ledger=None, sensor_map=METER, stats=None, battery=False):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    one_day = [(d, d) for d in (TODAY - timedelta(days=b) for b in range(370))]
    year, month, week = date(2026, 1, 1), TODAY.replace(day=1), TODAY - timedelta(days=TODAY.weekday())
    data = {"map": sensor_map, "stats": stats, "battery": battery}
    if ledger is not None:
        data["days"] = {d: ledger.summarise(ledger.day(date.fromisoformat(d))) for d in ledger._days}
        data["summaries"] = {f"{a} {b}": ledger.summarise(ledger.period(a, b))
                             for a, b in [*one_day, (year, TODAY), (month, TODAY), (week, TODAY)]}
    run = subprocess.run(
        [node, "-e", _HARNESS + _PAGE + f"(async () => {{ {script} }})().then(r => console.log(JSON.stringify(r)))", str(PANEL)],
        input=json.dumps(data), capture_output=True, text=True, timeout=60, env={**os.environ, "TZ": "Europe/Warsaw"},
    )
    assert run.returncode == 0, run.stderr[-1500:]
    return json.loads(run.stdout.splitlines()[-1])


def _calendar(period="day", **house):
    """[(label, title, colour)] of the cells, and the questions sent to Home Assistant."""
    html, asked = _run(f"""p._histPeriod = '{period}'; await p._renderHistCalendar();
        return [els['hist-calendar-grid'].innerHTML, asked];""", **house)
    cells = re.findall(r'<div class="hist-cal-cell" style="background:([^;]+);[^"]*" title="([^"]*)".*?<span>(.*?)</span>', html, re.S)
    return [(label, title, colour) for colour, title, label in cells], asked


def _recorder(asked):
    return [q for q in asked if q["type"].startswith("recorder/")]


ROOF = (2.0, 1.0, 5.0, 12.5, 8.0)
WHOLE_MONTH = {back: (ROOF[back % 5], 20.0, 1.0) for back in range(30)}


# ── the calendar of 30 days ──


@pytest.mark.parametrize("sensor_map, days", [
    (METER, WHOLE_MONTH), (NO_METER, {b: (pv, None, None, 14.5) for b, (pv, *_) in WHOLE_MONTH.items()})])
def test_the_calendar_shows_the_days_of_the_ledger(sensor_map, days):
    ledger = _ledger(days)
    cells, asked = _calendar(ledger=ledger, sensor_map=sensor_map)
    assert len(cells) == 30
    for back, (label, title, _) in enumerate(reversed(cells)):
        day = TODAY - timedelta(days=back)
        assert label == str(day.day)
        assert title.endswith(f"| {ledger.summarise(ledger.day(day))['pv_kwh']:.1f} kWh"), title
    assert not _recorder(asked), "the ledger knows every day"


def test_a_day_nobody_recorded_is_not_a_day_without_sun():
    ledger = _ledger({0: (2.0, 20.0, 0.0), 1: (0.0, 30.0, 0.0), 3: (10.0, 10.0, 2.0)})
    cells, _ = _calendar(ledger=ledger, stats={})
    today, snow, unknown, best = cells[-1], cells[-2], cells[-3], cells[-4]
    assert snow[1] == "12: 0% | 0.0 kWh"
    assert unknown[1] == "11: brak danych"
    assert best[1] == "10: 100% | 10.0 kWh" and today[1] == "13: 20% | 2.0 kWh"
    assert unknown[2] != snow[2], "the legend has its own colour for no data"


def test_the_first_hours_of_the_installation_are_marked():
    """Installed at 18:00 on the 11th: the sun of that day is unknown. On the 12th: from noon."""
    cells, _ = _calendar(ledger=_ledger({0: (2.0, 20.0, 0.0), 1: (3.0, 8.0, 0.0, 12.0), 2: (0.0, 4.0, 0.0, 5.8)}), stats={})
    assert cells[-2][1] == "12: 100% | 3.0 kWh | dane z 12,0 h"
    assert cells[-3][1] == "11: brak danych"


def test_days_before_the_ledger_come_from_the_counters_of_this_house():
    days = {f"2026-11-{d:02d}": 6.0 for d in range(14, 31)}
    cells, asked = _calendar(ledger=_ledger({b: (3.0, 20.0, 0.0) for b in range(13)}), stats={"sensor.roof_today": days})
    assert [c[1] for c in cells[16:18]] == ["30: 100% | 6.0 kWh", "1: 50% | 3.0 kWh"]
    (question,) = _recorder(asked)
    assert set(question["statistic_ids"]) <= set(METER.values())
    assert question["units"] == {"energy": "kWh"}, "some inverters count in Wh"


def test_a_lifetime_counter_replaces_the_missing_counter_of_the_day():
    """Sofar has no PV counter of the day."""
    cells, _ = _calendar(ledger=_ledger({}), sensor_map={**METER, "pv_today": "", "total_production": "sensor.sofar_total"},
                         stats={"sensor.sofar_total": {"2026-12-10": 7.0}})
    assert cells[-4][1] == "10: 100% | 7.0 kWh"


def test_a_replaced_or_silent_counter_is_no_data():
    """Counters that stand still (the inverter is not read) or jump back (it was added to Home Assistant again)."""
    stats = {"sensor.roof_today": {"2026-12-08": 0.0, "2026-12-09": -4000.0, "2026-12-10": 0.0, "2026-12-11": 4.0},
             "sensor.meter_in": {"2026-12-08": 0.0, "2026-12-09": -3000.0, "2026-12-10": 21.0, "2026-12-11": 20.0}}
    cells, _ = _calendar(ledger=_ledger({0: (2.0, 20.0, 0.0)}), stats=stats)
    assert [c[1] for c in cells[-6:-2]] == [
        "8: brak danych", "9: brak danych", "10: 0% | 0.0 kWh", "11: 100% | 4.0 kWh"]


@pytest.mark.parametrize("period, count", [("day", 30), ("year", 12)])
def test_without_any_answer_the_calendar_has_no_data(period, count):
    cells, _ = _calendar(period, ledger=None, stats=None)
    assert len(cells) == count and not any("kWh" in c[1] for c in cells)


def test_a_click_opens_the_day_of_the_cell():
    """Around the end of February two cells have the same number."""
    out = _run("""
      vm.runInContext(`{ const now = new Date('2026-03-05T18:00:00').getTime(), Was = Date;
        globalThis.Date = class extends Was { constructor(...a) { a.length ? super(...a) : super(now); } }; }`, ctx);
      await p._renderHistCalendar();
      const first = els['hist-calendar-grid'].innerHTML.match(/_histCalendarClick\\('([^']*)'\\)/)[1];
      p._updateHistoryTab = () => {};
      p._histCalendarClick(first);
      return p._ymd(p._histDate);""", ledger=_ledger({}), stats={})
    assert out == "2026-02-04"


# ── the calendar of the year ──


def _year(**house):
    cells, asked = _calendar("year", **house)
    assert [c[0] for c in cells] == ["Sty", "Lut", "Mar", "Kwi", "Maj", "Cze", "Lip", "Sie", "Wrz", "Paź", "Lis", "Gru"]
    return {label: (title, colour) for label, title, colour in cells}, asked


def test_months_the_house_was_not_recorded_are_no_data():
    """Installed on 1 December."""
    year, _ = _year(ledger=_ledger({b: (4.0, None, None) for b in range(13)}), sensor_map=NO_METER, stats={})
    assert year["Gru"][0] == "Gru: 100% | 52.0 kWh"
    assert {year[m][0] for m in list(year)[:11]} == {f"{m}: brak danych" for m in list(year)[:11]}
    assert year["Lis"][1] != year["Gru"][1]


def test_a_month_with_missing_days_says_so_and_is_judged_by_its_days():
    """12 kWh a day in the last 3 days of November is a better month than 6 kWh a day in December."""
    days = {b: (6.0, 20.0, 0.0) for b in range(13)} | {b: (12.0, 20.0, 0.0) for b in (13, 14, 15)}
    year, _ = _year(ledger=_ledger(days), stats={})
    assert year["Lis"][0] == "Lis: 100% | 36.0 kWh | dane z 3 z 30 dni"
    assert year["Gru"][0] == "Gru: 50% | 78.0 kWh"


def test_the_months_before_the_ledger_come_from_the_counters():
    stats = {"sensor.roof_today": {f"2026-06-{d:02d}": 30.0 if d < 20 else 0.0 for d in range(1, 29)},
             "sensor.meter_in": {f"2026-06-{d:02d}": 10.0 if d < 20 else 0.0 for d in range(1, 29)}}
    year, _ = _year(ledger=_ledger({b: (3.0, 20.0, 0.0) for b in range(13)}), stats=stats)
    assert year["Cze"][0] == "Cze: 100% | 570.0 kWh | dane z 19 z 30 dni"
    assert year["Lip"][0] == "Lip: brak danych"


def test_an_answer_for_another_period_does_not_replace_the_calendar():
    """Year → Day while Home Assistant still counts the year."""
    out = _run("""
      p._histPeriod = 'year'; const slow = p._renderHistCalendar();
      p._histPeriod = 'day'; await p._renderHistCalendar(); await slow;
      return (els['hist-calendar-grid'].innerHTML.match(/hist-cal-cell/g) || []).length;""", ledger=_ledger(WHOLE_MONTH), stats={})
    assert out == 30


# ── a day before the ledger ──


COUNTERS = {"sensor.roof_today": {"2026-12-01": 10.0}, "sensor.meter_in": {"2026-12-01": 30.6},
            "sensor.meter_out": {"2026-12-01": 4.0}, "sensor.bat_in": {"2026-12-01": 5.0}, "sensor.bat_out": {"2026-12-01": 4.5}}


def _day(day="2026-12-01", script="return texts();", **house):
    return _run(f"await open('day', '{day}'); {script}", **house)


def test_import_is_what_the_meter_counted_as_import():
    """The tab used to show grid_import_daily as export; it follows the import of the meter."""
    t = _day(ledger=_ledger({0: (2.0, 20.0, 0.0)}), stats=COUNTERS, battery=True)
    assert (t["hist-pv-val"], t["hist-import-val"], t["hist-export-val"]) == ("10.0 kWh", "30.6 kWh", "4.0 kWh")
    assert (t["hist-bat-chg"], t["hist-bat-dischg"]) == ("5.0 kWh", "4.5 kWh")
    assert "z liczników" in t["hist-date-label"]


def test_the_money_of_a_day_without_prices_is_not_invented():
    t = _day(ledger=_ledger({0: (2.0, 20.0, 0.0)}), stats=COUNTERS)
    assert [t[f"hist-{k}-val"] for k in ("cost", "rev", "sav", "bal")] == ["—"] * 4


def test_own_use_is_counted_only_where_the_battery_cannot_hide_it():
    """What left for the grid may have been bought at night and stored: then PV − export is not the own use."""
    without = _day(ledger=_ledger({0: (2.0, 20.0, 0.0)}), stats=COUNTERS)
    assert (without["hist-selfuse-val"], without["hist-selfcons-val"]) == ("6.0 kWh", "60%")
    assert without["hist-autarky-val"] == "16%"  # 6 of 36.6 kWh
    battery = _day(ledger=_ledger({0: (2.0, 20.0, 0.0)}), stats=COUNTERS, battery=True)
    assert (battery["hist-selfuse-val"], battery["hist-selfcons-val"]) == ("—", "—")
    assert battery["hist-autarky-val"] == "25%"  # 10 of 40.6 kWh


@pytest.mark.parametrize("stats", [None, {}])
def test_a_day_without_any_record_does_not_show_today(stats):
    t = _run("p._shN = () => 12.0; await open('day', '2026-12-01'); return texts();",  # 12 kWh forecast for today
             ledger=_ledger({0: (2.0, 20.0, 0.0)}), stats=stats)
    shown = {k: t[f"hist-{k}-val"] for k in ("pv", "import", "export", "selfuse", "cost", "rev", "sav", "bal", "perf")}
    assert set(shown.values()) == {"—"}, shown
    assert "brak danych" in t["hist-date-label"]


def test_a_day_of_the_ledger_is_shown_from_the_ledger():
    t = _day("2026-12-12", ledger=_ledger({1: (2.0, 26.0, 1.0)}), stats=None)
    assert (t["hist-pv-val"], t["hist-import-val"], t["hist-cost-val"]) == ("2.0 kWh", "26.0 kWh", "26.00 zł")
    assert "dane z" not in t["hist-date-label"] and "liczników" not in t["hist-date-label"]


# ── a house without a grid meter ──

GRID_TILES = ("import", "export", "selfuse", "cost", "rev", "sav", "bal", "autarky", "selfcons")


@pytest.mark.parametrize("period, day", [("day", "2026-12-12"), ("day", "2026-12-11"), ("month", None), ("year", None)])
def test_without_a_grid_meter_it_is_not_measured(period, day):
    """The 11th was too dark for a kWh; the day of the 12th ended with the last kWh at 14:30."""
    house = {"ledger": _ledger({0: (1.0, None, None), 1: (6.0, None, None, 14.5), 2: (0.0, None, None)}), "sensor_map": NO_METER, "stats": {}}
    script = f"await open('{period}', {json.dumps(day)}); await 0; await new Promise(r => setTimeout(r)); await open('{period}'); return [texts(), els['hist-compare-body'].innerHTML];"
    t, projection = _run(script, **house)
    assert {k: t[f"hist-{k}-val"] for k in GRID_TILES} == dict.fromkeys(GRID_TILES, "nie mierzone")
    assert t["hist-pv-val"].endswith(" kWh")
    assert projection.count("nie mierzone") == 3 and "0.0 kWh" not in projection.split("Import")[1]
    assert "14,5 h" not in t["hist-date-label"], "the counter of the production misses nothing"


def test_the_exported_file_has_no_zeros_for_what_is_not_measured():
    script = """await open('month'); await new Promise(r => setTimeout(r));
      p._exportHistoryData('csv'); p._exportHistoryData('json'); return files;"""
    csv, text = _run(script, ledger=_ledger({1: (6.0, None, None)}), sensor_map=NO_METER, stats={})
    assert "Produkcja PV;6.00;kWh" in csv
    for row in ("Import z sieci", "Eksport do sieci", "Koszt importu", "Bilans netto", "Autarkia"):
        assert re.search(rf"{row};nie mierzone;", csv), row
    exported = json.loads(text)
    assert exported["energy"] == {"pv_kwh": 6.0, "import_kwh": None, "export_kwh": None, "self_use_kwh": None}
    assert set(exported["financial"].values()) == {None}


def test_with_a_grid_meter_zero_is_zero():
    t = _day("2026-12-12", ledger=_ledger({1: (2.0, 26.0, 0.0)}), stats=None)
    assert t["hist-export-val"] == "0.0 kWh" and t["hist-rev-val"] == "0.00 zł"


# ── week / month / year ──


@pytest.mark.parametrize("period, note", [("week", ""), ("month", ""), ("year", "dane z 13 z 347 dni")])
def test_a_period_longer_than_the_ledger_says_so(period, note):
    script = f"await open('{period}'); await new Promise(r => setTimeout(r)); await open('{period}'); return texts();"
    t = _run(script, ledger=_ledger({b: (2.0, 20.0, 0.0) for b in range(13)}), stats={})
    label = t["hist-date-label"]
    assert note in label if note else "dane z" not in label
    assert t["hist-pv-val"] == ("14.0 kWh" if period == "week" else "26.0 kWh")


def test_before_the_first_answer_nothing_is_zero():
    t = _run("await p._updateHistoryTab(); return texts();", ledger=_ledger({}), stats={})
    assert t["hist-pv-val"] == "—" and t["hist-import-val"] == "—"
