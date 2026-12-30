"""The "Historia" tab of any house (2026-12-13).

The calendar asked the recorder for `sensor.today_s_pv_generation`, an entity of the author's
GoodWe: with another inverter every day of the calendar had 0 kWh. Days before the energy ledger
were read from five more fixed entities, with import and export swapped and priced with the
author's tariff. The calendar now shows the ledger; the days before it come from the counters of
the sensor map, and what nobody recorded or measures is said to be so instead of a zero.

The rest of a past day was made of the present moment: the exported file had today's numbers, the
strings shared the energy by their power now (nothing in the evening) and every period was
compared with the forecast for today.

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
const p = make({ has_battery: input.battery, ...input.settings }, { pv_power: 1000, pv1_power: 600, pv2_power: 400 });
p._setText = Panel.prototype._setText;
p.shadowRoot = { getElementById: el, querySelectorAll: () => [], querySelector: () => null };
p._hass = {
  states: {
    'sensor.x_sensor_map': { attributes: { a: 1, b: 1, c: 1, ...input.map, entity_ids: {
      energy_net_balance_today: 'sensor.today', pv_forecast_today_total: 'sensor.fc', pv_forecast_accuracy_today: 'sensor.fc_acc' } } },
    ...(input.days?.['2026-12-13'] ? { 'sensor.today': { state: '0', attributes: { details: input.days['2026-12-13'] } } } : {}),
    'sensor.fc': { state: '20' }, 'sensor.fc_acc': { state: String(input.accuracy) },
  },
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


def _run(script, ledger=None, sensor_map=METER, stats=None, battery=False, settings=None, accuracy=0.0):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    one_day = [(d, d) for d in (TODAY - timedelta(days=b) for b in range(370))]
    year, month, week = date(2026, 1, 1), TODAY.replace(day=1), TODAY - timedelta(days=TODAY.weekday())
    data = {"map": sensor_map, "stats": stats, "battery": battery, "settings": settings, "accuracy": accuracy}
    if ledger is not None:
        data["days"] = {d: ledger.summarise(ledger.day(date.fromisoformat(d))) for d in ledger._days}
        data["summaries"] = {f"{a} {b}": ledger.summary(a, b, TODAY)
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


@pytest.mark.parametrize("day", ["2026-12-13", "2026-12-12"])
def test_a_day_with_a_silent_inverter_shows_the_least_it_produced(day):
    """The meter went on counting; the production is at least what it saw going out."""
    ledger = _ledger({0: (2.0, 20.0, 1.0), 1: (2.0, 20.0, 1.0)})
    for rec in ledger._days.values():
        rec.values.update({"covered_min": 960.0, "pv_unknown_min": 330.0})
    t = _day(day, ledger=ledger, stats=None)
    assert (t["hist-pv-val"], t["hist-import-val"], t["hist-autarky-val"]) == ("≥ 2.0 kWh", "20.0 kWh", "—")
    assert "falownik bez danych przez 5,5 h" in t["hist-date-label"] and "dane z" not in t["hist-date-label"]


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


# ── the file of a past day ──


def _export(script, **house):
    """The files as {row: value} of the CSV and the JSON."""
    csv, text = _run(script + " return files;", **house)
    return dict(line.split(";")[:2] for line in csv.lstrip("\ufeff").splitlines()), json.loads(text)


EXPORT = "await p._exportHistoryData('csv'); await p._exportHistoryData('json');"


def test_the_file_of_a_past_day_has_the_numbers_of_that_day():
    csv, data = _export(f"await open('day', '2026-12-12'); {EXPORT}",
                        ledger=_ledger({0: (9.0, 20.0, 0.0), 1: (2.0, 26.0, 1.0)}), battery=True)
    assert (csv["Data"], csv["Produkcja PV"], csv["Import z sieci"], csv["Koszt importu"]) == (
        "2026-12-12", "2.00", "26.00", "26.00")
    assert data["meta"]["date"] == "2026-12-12"
    assert (data["energy"]["pv_kwh"], data["energy"]["import_kwh"]) == (2.0, 26.0)


def test_the_file_of_today_has_the_numbers_of_today():
    csv, _ = _export(f"await open('day'); {EXPORT}", ledger=_ledger({0: (9.0, 20.0, 0.0), 1: (2.0, 26.0, 1.0)}))
    assert (csv["Data"], csv["Produkcja PV"], csv["PV1 moc"]) == ("2026-12-13", "9.00", "600")


def test_the_file_of_a_day_before_the_ledger_comes_from_the_counters():
    csv, _ = _export(f"await open('day', '2026-12-01'); {EXPORT}",
                     ledger=_ledger({0: (9.0, 20.0, 0.0)}), stats=COUNTERS, battery=True)
    assert (csv["Data"], csv["Produkcja PV"], csv["Import z sieci"]) == ("2026-12-01", "10.00", "30.60")
    assert csv["Koszt importu"] == "brak danych"


def test_the_file_of_a_day_nobody_recorded_is_not_filled_with_today():
    csv, data = _export(f"await open('day', '2026-12-01'); {EXPORT}", ledger=_ledger({0: (9.0, 20.0, 0.0)}), stats={})
    assert {csv[k] for k in ("Produkcja PV", "Import z sieci", "PV1 produkcja", "PV1 udzial")} == {"brak danych"}
    assert set(data["energy"].values()) == {None}


def test_the_power_of_the_strings_now_is_not_written_under_a_past_day():
    csv, data = _export(f"await open('day', '2026-12-12'); {EXPORT}", ledger=_strings({1: (10.0, 3.0, 7.0)}))
    assert "PV1 moc" not in csv and csv["PV1 produkcja"] == "3.00" and csv["PV2 udzial"] == "70.0"
    assert data["strings"][0] == {"label": "PV1", "power_w": None, "production_kwh": 3.0, "share_pct": 30.0}


def test_the_file_keeps_the_day_that_was_open_when_the_button_was_pressed():
    csv, _ = _export("""await open('day', '2026-12-12');
        const csv = p._exportHistoryData('csv'), json = p._exportHistoryData('json'); p._histNavigate(-1); await csv; await json;""",
                     ledger=_ledger({1: (2.0, 26.0, 1.0), 2: (5.0, 10.0, 0.0)}))
    assert (csv["Data"], csv["Produkcja PV"]) == ("2026-12-12", "2.00")


# ── the strings ──


def _strings(days):
    """{days back: (pv, string 1, string 2, ...)} of a house with a grid meter."""
    ledger = _ledger({back: (pv, 20.0, 0.0) for back, (pv, *_) in days.items()})
    for back, (_, *strings) in days.items():
        for i, kwh in enumerate(strings, start=1):
            ledger._record(TODAY - timedelta(days=back)).add(f"mppt{i}", kwh)
    return ledger


def _table(period="day", day=None, **house):
    """Rows of the table as (string, power, energy, share)."""
    html = _run(f"""p._nm = k => ({{ pv_power: 0, pv1_power: 0, pv2_power: 0 }})[k] ?? null;  // it is dark now
        const when = [{json.dumps(period)}, {json.dumps(day)}];
        await open(...when); await new Promise(r => setTimeout(r)); await open(when[0]);
        return els['hist-string-tbody'].innerHTML;""", **house)
    rows = [re.sub(r"<[^>]+>", " ", row).split("  ") for row in html.split("</tr>")[:-1]]
    return [tuple(cell.strip() for cell in row if cell.strip()) for row in rows]


def test_the_strings_of_a_past_day_are_those_the_ledger_measured():
    """In the evening yesterday's strings used to have 0 kWh."""
    assert _table("day", "2026-12-12", ledger=_strings({0: (4.0, 2.0, 2.0), 1: (10.0, 3.0, 7.0)})) == [
        ("PV1", "—", "3.0 kWh", "30.0%"), ("PV2", "—", "7.0 kWh", "70.0%"), ("Σ SUMA", "—", "10.0 kWh", "100%")]


@pytest.mark.parametrize("period", ["month", "year"])
def test_the_strings_of_a_period_are_the_sum_of_its_days(period):
    rows = _table(period, ledger=_strings({0: (4.0, 1.0, 3.0), 1: (10.0, 3.0, 7.0), 2: (6.0, 1.0, 5.0)}))
    assert [r[0] + " " + r[2] + " " + r[3] for r in rows] == ["PV1 5.0 kWh 25.0%", "PV2 15.0 kWh 75.0%", "Σ SUMA 20.0 kWh 100%"]


def test_a_third_string_of_the_past_day_is_shown():
    rows = _table("day", "2026-12-12", ledger=_strings({1: (10.0, 2.0, 3.0, 5.0)}))
    assert [r[0] for r in rows] == ["PV1", "PV2", "PV3", "Σ SUMA"] and rows[2][2:] == ("5.0 kWh", "50.0%")


def test_strings_nobody_measured_are_not_guessed_from_the_power_now():
    for day, stats in (("2026-12-12", None), ("2026-12-01", COUNTERS)):  # in the ledger, before it
        rows = _run(f"await open('day', '{day}'); return els['hist-string-tbody'].innerHTML;",
                    ledger=_ledger({1: (10.0, 20.0, 0.0)}), stats=stats)
        assert "10.0 kWh" in rows.split("SUMA")[1] and "kWh" not in rows.split("SUMA")[0]


def test_production_without_a_string_is_named():
    """The first day: the strings were read only from the afternoon."""
    rows = _table("day", "2026-12-12", ledger=_strings({1: (40.0, 6.0, 18.0)}))
    assert rows[2] == ("Bez podziału", "—", "16.0 kWh", "40.0%")
    assert (rows[0][3], rows[1][3]) == ("15.0%", "45.0%")


def test_a_small_difference_between_the_strings_and_the_production_is_not_a_row():
    """The ledger leaves up to 1 kWh of a day unassigned."""
    rows = _table("day", "2026-12-12", ledger=_strings({1: (5.0, 1.0, 3.0)}))
    assert [(r[0], r[3]) for r in rows] == [("PV1", "25.0%"), ("PV2", "75.0%"), ("Σ SUMA", "100%")]


# ── production against the forecast ──


def _forecasts(days):
    """{days back: (pv, morning forecast or None)}."""
    ledger = _ledger({back: (pv, 20.0, 0.0) for back, (pv, _) in days.items()})
    for back, (_, forecast) in days.items():
        if forecast is not None:
            ledger.set_value(TODAY - timedelta(days=back), "pv_forecast_morning", forecast)
    return ledger


def _ratio(period="day", day=None, **house):
    return _run(f"""await open({json.dumps(period)}, {json.dumps(day)}); await new Promise(r => setTimeout(r)); await open({json.dumps(period)});
        return [els['hist-perf-val'].textContent, els['hist-perf-bar'].style.width];""", **house)


def test_a_past_day_is_compared_with_the_forecast_for_that_day():
    """Today's forecast is 20 kWh, that day's was 8."""
    house = {"ledger": _forecasts({0: (1.0, 20.0), 1: (6.0, 8.0)}), "accuracy": 90.0}
    assert _ratio("day", "2026-12-12", **house) == ["75%", "75%"]


@pytest.mark.parametrize("period", ["month", "year"])
def test_a_period_is_compared_with_the_forecasts_for_its_finished_days(period):
    """6 + 4 kWh of 8 + 12 kWh; the 12th has no forecast and today is not over."""
    ledger = _forecasts({0: (1.0, 20.0), 1: (50.0, None), 2: (6.0, 8.0), 3: (4.0, 12.0)})
    assert _ratio(period, ledger=ledger, accuracy=90.0) == ["50%", "50%"]


def test_today_is_compared_with_the_hours_that_passed():
    """1 kWh by 9:00 is not 5 % of a day of 20 kWh."""
    assert _ratio(ledger=_forecasts({0: (1.0, 20.0)}), accuracy=90.0) == ["90%", "90%"]


@pytest.mark.parametrize("period, day", [("day", "2026-12-12"), ("month", None), ("year", None)])
def test_without_the_forecast_of_that_time_there_is_no_ratio(period, day):
    assert _ratio(period, day, ledger=_forecasts({0: (1.0, 20.0), 1: (6.0, None)}), accuracy=90.0) == ["—", "0%"]


def test_more_sun_than_promised_is_the_whole_forecast():
    assert _ratio("day", "2026-12-12", ledger=_forecasts({1: (20.0, 12.5)})) == ["100%", "100%"]


# ── battery cycles ──


@pytest.mark.parametrize("settings, cycles, capacity", [(None, "0.47", "10.2"), ({"battery_capacity_kwh": 20}, "0.24", "20.0")])
def test_the_cycles_are_those_of_the_battery_of_this_house(settings, cycles, capacity):
    t = _day(ledger=_ledger({0: (2.0, 20.0, 0.0)}), stats=COUNTERS, battery=True, settings=settings)
    assert (t["hist-bat-cycles"], t["hist-bat-cap"]) == (cycles, capacity)


def test_one_counter_of_the_battery_does_not_make_half_a_cycle():
    only_charge = {k: v for k, v in COUNTERS.items() if k != "sensor.bat_out"}
    assert _day(ledger=_ledger({0: (2.0, 20.0, 0.0)}), stats=only_charge, battery=True)["hist-bat-cycles"] == "—"


def test_the_note_about_the_cycles_names_the_capacity_that_was_used():
    source = PANEL.read_text(encoding="utf-8")
    assert 'id="hist-bat-cap"' in source and "pojemność baterii (10.2 kWh)" not in source
    assert "dostępne tylko w widoku dziennym" not in source, "the ledger has the battery of every period"
