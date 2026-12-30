"""A meter that reports how much power flows, but not which way (2026-12-29, a neighbour's Tuya breaker).

Its three phases are always positive; only the two energy counters know the direction, and they are
reported every ~5 minutes in steps of 0.01 kWh. With the roof giving 3 kW the start page showed a house
that buys 2 kW while it was selling them.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import random

import pytest
from ha_stub_import import load

um = load("smartinghome_unsigned", "unsigned_meter")[0]

MIN = 60.0


def _fed(imported=(), exported=(), start=0.0):
    """A meter that has seen the counters: [(minute, kWh), …]; the first reading comes with the start."""
    meter = um.UnsignedMeter()
    for minute, kwh in imported:
        meter.imported.feed(start + minute * MIN, kwh)
    for minute, kwh in exported:
        meter.exported.feed(start + minute * MIN, kwh)
    return meter


BUYING = {"imported": [(0, 10.0), (3, 10.1), (8, 10.3)], "exported": [(0, 4.0)]}
SELLING = {"imported": [(0, 10.0)], "exported": [(0, 4.0), (3, 4.1), (8, 4.3)]}


def _read(meter, minute, phases, supply):
    return meter.read(minute * MIN, dict(zip(("l1", "l2", "l3"), phases)), supply)


# ── what the counters have reported ──


def test_after_the_start_one_report_says_nothing_yet():
    """Nobody knows since when the first step had been growing."""
    meter = _fed(imported=[(0, 10.0), (2, 10.2)], exported=[(0, 4.0)])
    assert _read(meter, 3, (500, 700, 900), 3000)["grid_w"] is None
    meter.imported.feed(7 * MIN, 10.4)
    assert _read(meter, 8, (500, 700, 900), 3000)["grid_w"] == -2100


def test_a_repeated_reading_is_not_a_report():
    meter = _fed(imported=[(0, 10.0), (2, 10.2), (4, 10.2), (6, 10.2)], exported=[(0, 4.0)])
    assert _read(meter, 7, (500, 700, 900), 3000)["grid_w"] is None


def test_two_steps_in_a_row_are_one_report():
    """Both counters of a meter that counts each phase on its own come a few seconds apart."""
    meter = _fed(imported=[(0, 10.0), (2, 10.02), (7, 10.06)], exported=[(0, 4.0), (2.1, 4.1), (7.1, 4.3)])
    assert _read(meter, 8, (900, 500, 1500), 4800)["grid_w"] == 1900  # +200 Wh − 40 Wh in 5 minutes


def test_a_replaced_meter_starts_again():
    meter = _fed(**SELLING)
    meter.exported.feed(12 * MIN, 0.0)
    meter.imported.feed(12 * MIN, 0.0)
    assert _read(meter, 13, (900, 800, 1000), 3600)["grid_w"] is None


def test_a_counter_nobody_could_read_starts_again():
    """The cloud was away for an hour: the step it came back with says nothing about the power now."""
    meter = um.UnsignedMeter()
    for minute, kwh in ((0, 4.0), (3, 4.1), (8, 4.3)):
        meter.imported.feed(0, 10.0, minute * MIN)
        meter.exported.feed(minute * MIN, kwh, minute * MIN)
    assert _read(meter, 9, (900, 800, 1000), 3600)["direction"] == "export"
    meter.imported.feed(0, 10.0, 70 * MIN)
    meter.exported.feed(70 * MIN, 6.0, 70 * MIN)
    assert _read(meter, 70, (900, 800, 1000), 3600)["direction"] is None


# ── the direction ──


def test_a_house_that_buys():
    reading = _read(_fed(**BUYING), 9, (500, 700, 900), 1000)
    assert reading["direction"] == "import"
    assert reading["grid_w"] == -2100
    assert reading["phases"] == {"l1": -500, "l2": -700, "l3": -900}


def test_a_house_that_sells():
    reading = _read(_fed(**SELLING), 9, (900, 800, 1000), 3600)
    assert reading["direction"] == "export"
    assert reading["grid_w"] == 2700
    assert reading["phases"] == {"l1": 900, "l2": 800, "l3": 1000}


def test_a_phase_that_flows_more_than_the_roof_can_give_it_is_buying():
    """3 kW from the roof is 1 kW per phase; then the cooker takes 2.7 kW from the third one."""
    meter = _fed(**SELLING)
    for minute in range(3, 9):
        assert _read(meter, minute, (900, 900, 600), 3000)["grid_w"] == 2400
    reading = _read(meter, 9, (900, 900, 1700), 3000)
    assert reading["phases"] == {"l1": 900, "l2": 900, "l3": -1700}
    assert reading["grid_w"] == 100


def test_a_single_phase_inverter_sells_on_its_own_phase():
    reading = _read(_fed(**SELLING), 9, (2650, 100, 150), 3000)  # 2.4 kW counted
    assert reading["phases"] == {"l1": 2650, "l2": -100, "l3": -150}
    assert reading["grid_w"] == 2400


def test_one_phase_sells_while_the_house_buys():
    """2.1 kW on L1; the other phases take more than L1 has to spare."""
    meter = _fed(imported=[(0, 10.0), (3, 10.03), (8, 10.09)], exported=[(0, 4.0)])  # 720 W
    reading = _read(meter, 9, (1800, 500, 2000), 2100)
    assert reading["phases"] == {"l1": 1800, "l2": -500, "l3": -2000}
    assert reading["grid_w"] == -700 and reading["direction"] == "import"


def test_the_counters_teach_it_how_many_phases_the_inverter_has():
    """L1 sells 1200 W, the other two buy 300 W each — by their size alone all three could be selling."""
    meter, phases = um.UnsignedMeter(), {"l1": 1200, "l2": 300, "l3": 300}
    for minute in range(0, 61, 5):
        meter.imported.feed(minute * MIN, 10.0)
        meter.exported.feed(minute * MIN, 4.0 + minute * 0.01)  # 600 W
        reading = meter.read(minute * MIN, phases, 2000)
    assert reading["phases"] == {"l1": 1200, "l2": -300, "l3": -300}


def test_a_cloud_is_seen_before_the_counters_report_it():
    """The counters still say "selling", but the roof gives 500 W — the 2.4 kW can only be bought."""
    meter = _fed(**SELLING)
    for minute in range(3, 9):
        assert _read(meter, minute, (800, 700, 900), 3000)["grid_w"] == 2400
    assert _read(meter, 9, (800, 700, 900), 500)["grid_w"] == -2400


def test_a_late_production_does_not_overrule_the_counters():
    """A cloud inverter tells its production minutes later: the sun is out and the house sells 2.4 kW."""
    meter = um.UnsignedMeter()
    for minute in range(0, 41, 5):
        meter.imported.feed(0, 10.0)
        meter.exported.feed(minute * MIN, 4.0 + minute / 60 * 2.4)
        reading = _read(meter, minute, (800, 700, 900), 500)
    assert reading["grid_w"] == 2400


def test_a_single_phase_house():
    assert _fed(**SELLING).read(9 * MIN, {"l1": 2000}, 2500)["grid_w"] == 2000
    assert _fed(**SELLING).read(9 * MIN, {"total": 2000}, 2500)["grid_w"] == 2000


def test_without_the_production_the_counters_decide_alone():
    assert _read(_fed(**SELLING), 9, (900, 800, 700), None)["grid_w"] == 2400


def test_at_night_the_house_can_only_buy():
    """Known at once, also right after a restart."""
    reading = _read(um.UnsignedMeter(), 0, (500, 700, 900), 0)
    assert reading["direction"] == "import" and reading["grid_w"] == -2100


def test_in_daylight_the_direction_is_unknown_until_the_counters_say_it():
    reading = _read(um.UnsignedMeter(), 0, (500, 700, 900), 3000)
    assert reading["direction"] is None
    assert reading["grid_w"] is None
    assert reading["phases"] == {"l1": None, "l2": None, "l3": None}


def test_nothing_counted_either_way_is_next_to_nothing():
    """Not 0.01 kWh in a quarter of an hour: under 40 W, the sign hardly matters."""
    meter = _fed(imported=[(0, 10.0)], exported=[(0, 4.0)])
    assert abs(_read(meter, 16, (20, 10, 30), 900)["grid_w"]) <= 60


def test_a_house_in_balance():
    """L1 sells what the other two buy; both counters stand still."""
    meter = _fed(**SELLING)
    assert _read(meter, 9, (900, 800, 1000), 3600)["grid_w"] == 2700
    for minute in range(10, 26):
        reading = _read(meter, minute, (900, 400, 500), 3000)
    assert reading["grid_w"] == 0


@pytest.mark.parametrize("silent", [("l1", "l2", "l3"), ("l1",)])
def test_moments_without_a_reading_are_left_out(silent):
    """The cloud blinks for four of the five minutes: two phases of three say nothing about the energy."""
    meter = um.UnsignedMeter()
    for minute in range(0, 31):
        meter.imported.feed(0, 10.0, minute * MIN)
        meter.exported.feed(minute // 5 * 5 * MIN, round(4.0 + minute // 5 * 0.2, 2), minute * MIN)
        powers = {"l1": 1500.0, "l2": 500.0, "l3": 400.0}
        if minute % 5:
            powers.update(dict.fromkeys(silent))
        reading = meter.read(minute * MIN, powers, 5000)
        assert minute % 5 == 0 or reading["grid_w"] is None
    assert reading["grid_w"] == 2400


def test_a_meter_that_has_shown_no_power_yet():
    meter = _fed(**SELLING)
    assert _read(meter, 9, (None, None, None), 3000)["grid_w"] is None


def test_an_export_of_the_last_half_hour_is_remembered():
    """A house without an inverter buys — unless its export counter has just moved."""
    meter = _fed(imported=[(0, 10.0)], exported=[(0, 4.0)])
    assert meter.exported.quiet(5 * MIN)
    meter.exported.feed(6 * MIN, 4.01)
    assert not meter.exported.quiet(20 * MIN) and meter.exported.quiet(40 * MIN)


# ── the counters are reported late ──

# An hour of a real house that buys only (Tuya breaker, winter morning): second → value. The import
# counter came after 1–11 minutes, the export counter never moved; at 14 minutes the heat pump starts.
MORNING = {
    "imported": "-562:24.33 -188:24.34 342:24.37 417:24.38 1020:24.51 1247:24.65 1346:24.72 1624:24.94 "
                "2051:25.23 2152:25.3 2229:25.35 2816:25.74 3058:25.88",
    "l1": "0:21 114:1 309:6 322:7 323:8 342:12 416:9 718:30 842:460 850:760 1020:844 1021:839 1247:855 1323:849 "
          "1534:800 1624:873 1646:847 1719:822 1720:829 1926:815 2152:832 2197:784 2229:790 2421:779 2430:793 "
          "2530:809 2832:793 3030:821 3057:802",
    "l2": "0:4 114:6 309:17 322:1156 323:64 342:61 417:53 718:41 842:413 850:571 1020:1611 1021:722 1247:615 1323:601 "
          "1534:2512 1624:2525 1646:2044 1647:602 1720:1828 1721:718 1926:658 2152:671 2198:749 2229:682 2421:1159 "
          "2422:761 2430:749 2530:666 2832:632 3030:606 3057:610",
    "l3": "0:135 114:134 309:198 342:125 417:118 718:101 842:591 850:790 1020:872 1021:861 1247:841 1323:826 1534:883 "
          "1624:855 1646:848 1647:826 1721:807 1926:934 2152:860 2198:835 2229:896 2421:872 2530:864 2832:798 3057:802",
}


def _at(series, second):
    return [(float(t), float(v)) for t, v in (e.split(":") for e in series.split()) if float(t) <= second][-1]


@pytest.mark.parametrize("supply", [None, 300, 1000, 2000, 5000])
def test_a_late_report_is_not_a_house_in_balance(supply):
    """The panel showed +541 W to the grid three times that hour, while the house was buying 2.2 kW."""
    meter, known, off = um.UnsignedMeter(), 0, []
    for second in range(6, 3090, 30):
        meter.imported.feed(*_at(MORNING["imported"], second), second)
        meter.exported.feed(-600, 0.29, second)
        powers = {p: _at(MORNING[p], second)[1] for p in ("l1", "l2", "l3")}
        reading = meter.read(second, powers, supply)
        if reading["grid_w"] is None:
            continue
        known += 1
        assert reading["direction"] == "import", f"{second} s: {reading['grid_w']} W"
        off.append(abs(reading["grid_w"] + sum(powers.values())))
    assert known >= 90  # of 103: unknown only until the second report
    assert sum(off) / len(off) < 20 and sum(w > 0 for w in off) <= 3


def test_a_silent_phase_makes_the_sum_unknown():
    meter = _fed(**BUYING)
    _read(meter, 8, (500, 700, 900), 1000)
    reading = _read(meter, 9, (500, None, 900), 1000)
    assert reading["grid_w"] is None
    assert reading["phases"] == {"l1": -500, "l2": None, "l3": -900}


def test_nothing_flows():
    reading = _read(_fed(**SELLING), 9, (0, 0, 0), 900)
    assert reading["grid_w"] == 0 and str(reading["grid_w"]) == "0"


# ── newer Tuya meters send the sign themselves (frame v02) ──


def test_a_meter_that_has_shown_a_minus_knows_the_direction():
    meter = _fed(**BUYING)
    reading = _read(meter, 9, (-900, 200, -800), 3000)
    assert reading["phases"] == {"l1": 900, "l2": -200, "l3": 800} and reading["grid_w"] == 1500
    # …and from then on also its plus is taken at its word
    late = _fed(**SELLING)
    _read(late, 9, (-900, -900, -900), 3000)
    assert _read(late, 9.5, (300, 200, 100), 3000)["grid_w"] == -600


# ── which settings mean such a meter ──


def test_the_counters_come_from_their_own_fields_or_from_the_energy():
    cfg = {"power_sign": "unsigned", "import_counter": "sensor.a", "export_counter": "sensor.b",
           "energy_stat": "tauron_importer:zuzycie", "export_stat": "tauron_importer:oddanie"}
    assert um.counters(cfg) == ("sensor.a", "sensor.b")
    assert um.counters({"energy_stat": "sensor.c", "export_stat": "sensor.d"}) == ("sensor.c", "sensor.d")
    # an external statistic has no state to watch
    assert um.counters({"energy_stat": "tauron_importer:zuzycie"}) == ("", "")


@pytest.mark.parametrize("cfg, expected", [
    ({"power_sign": "unsigned", "power_l1": "sensor.a", "power_l2": "sensor.b", "power_l3": "sensor.c"},
     {"l1": "sensor.a", "l2": "sensor.b", "l3": "sensor.c"}),
    ({"power_sign": "unsigned", "power_entity": "sensor.t"}, {"total": "sensor.t"}),
    # the phases say more than their sum
    ({"power_sign": "unsigned", "power_entity": "sensor.t", "power_l1": "sensor.a"}, {"l1": "sensor.a"}),
    ({"power_sign": "import_positive", "power_l1": "sensor.a"}, {}),
    ({"power_sign": "unsigned"}, {}),
    ({}, {}),
    (None, {}),
])
def test_what_is_read(cfg, expected):
    assert um.power_entities(cfg) == expected


# ── a day in the life: how wrong is it? ──


def _simulate(kwp, inverter_phases, cloudy, per_phase, seed, hours=4, late=False, pv_age=0):
    """→ (mean error of the module, of the raw reading), W. The meter reports like the real one:
    the phases every minute, the counters every 5 minutes in steps of 0.01 kWh — of the sum of the
    phases or of each phase on its own (which of the two this meter does is not documented).
    late — the counters come after 1½–11 minutes; pv_age — minutes the production is late, None — unknown."""
    rnd = random.Random(seed)
    meter = um.UnsignedMeter()
    loads = [300.0, 400.0, 250.0]
    pv, imported, exported = kwp * 700.0, 100.0, 50.0
    shown, produced, counters, report = [0.0] * 3, [], (100.0, 50.0), 0
    wrong = raw = n = 0.0
    for second in range(0, hours * 3600, 10):
        if second % 60 == 0:
            if cloudy and rnd.random() < 0.15:
                pv = kwp * rnd.uniform(100, 800)
            for i in range(3):
                if rnd.random() < 0.03:
                    loads[i] = rnd.choice([80, 200, 300, 500, 900, 2000])
        give = [pv / 3] * 3 if inverter_phases == 3 else [pv, 0, 0]
        true = [give[i] - loads[i] for i in range(3)]  # + export
        net = sum(true)
        for flow in true if per_phase else [net]:
            imported += max(-flow, 0) * 10 / 3.6e6
            exported += max(flow, 0) * 10 / 3.6e6
        if second % 60 == 0:
            shown = [abs(w) for w in true]
            produced.append(pv)
        if second >= report:
            counters = (round(imported, 2), round(exported, 2))
            report = second + (rnd.choice([80, 100, 240, 300, 430, 590, 610, 650]) if late else 300)
        meter.imported.feed(second, counters[0])
        meter.exported.feed(second, counters[1])
        if second % 30:
            continue  # the coordinator's cycle
        supply = None if pv_age is None else produced[max(0, len(produced) - 1 - pv_age)]
        reading = meter.read(second, dict(zip(("l1", "l2", "l3"), shown)), supply)
        if second > 1500:
            assert reading["grid_w"] is not None
            wrong += abs(reading["grid_w"] - net)
            raw += abs(-sum(shown) - net)
            n += 1
    return wrong / n, raw / n


@pytest.mark.parametrize("per_phase", [False, True])
@pytest.mark.parametrize("kwp, phases, cloudy, limit_w", [
    (3, 1, False, 60), (3, 1, True, 200), (3, 3, False, 250), (3, 3, True, 400), (8, 3, False, 200), (8, 3, True, 750)])
def test_the_direction_pays_off(kwp, phases, cloudy, limit_w, per_phase):
    runs = [_simulate(kwp, phases, cloudy, per_phase, seed) for seed in range(1, 13)]
    wrong, raw = (sum(r[i] for r in runs) / len(runs) for i in (0, 1))
    assert wrong < limit_w and wrong < raw * 0.4, f"{wrong:.0f} W off, raw {raw:.0f} W"


@pytest.mark.parametrize("kwp, phases, pv_age, limit_w", [
    (3, 1, 0, 200), (3, 1, 5, 250), (3, 1, None, 250), (3, 3, 0, 250), (3, 3, 5, 380), (3, 3, None, 430),
    (8, 3, 0, 420), (8, 3, 5, 500), (8, 3, None, 480)])
def test_it_pays_off_too_when_everything_is_late(kwp, phases, pv_age, limit_w):
    runs = [_simulate(kwp, phases, True, seed % 2 == 0, seed, late=True, pv_age=pv_age) for seed in range(1, 13)]
    wrong, raw = (sum(r[i] for r in runs) / len(runs) for i in (0, 1))
    assert wrong < limit_w and wrong < raw * 0.5, f"{wrong:.0f} W off, raw {raw:.0f} W"
