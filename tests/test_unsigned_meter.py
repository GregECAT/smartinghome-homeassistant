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


# ── one counter ──


def test_the_rate_is_what_was_counted_between_the_last_two_reports():
    counter = um.Counter()
    for minute, kwh in ((0, 5.0), (2, 5.02), (7, 5.12)):
        counter.feed(minute * MIN, kwh)
    assert counter.rate_w(8 * MIN) == pytest.approx(0.10 / (5 / 60) * 1000)


def test_a_repeated_reading_is_not_a_report():
    counter = um.Counter()
    for minute, kwh in ((0, 5.0), (2, 5.02), (7, 5.12), (7.5, 5.12), (8, 5.12)):
        counter.feed(minute * MIN, kwh)
    assert counter.rate_w(8 * MIN) == pytest.approx(1200)


def test_after_the_start_one_report_says_nothing_yet():
    """Nobody knows since when the first step had been growing."""
    counter = um.Counter()
    assert counter.rate_w(0) is None
    counter.feed(0, 5.0)
    assert counter.rate_w(MIN) is None
    counter.feed(MIN, 5.2)
    assert counter.rate_w(2 * MIN) is None


def test_a_counter_that_stands_still_counts_nothing():
    counter = um.Counter()
    counter.feed(0, 5.0)
    assert counter.rate_w(5.9 * MIN) is None
    assert counter.rate_w(6 * MIN) == 0
    counter.feed(7 * MIN, 5.1)
    counter.feed(12 * MIN, 5.2)
    assert counter.rate_w(13 * MIN) > 0
    assert counter.rate_w(18 * MIN) == 0


def test_the_first_step_after_a_pause_counts_as_one_report():
    """Two hours of selling, then the house starts to buy: not 0.1 kWh in two hours, but in one report."""
    counter = um.Counter()
    for minute, kwh in ((0, 5.0), (2, 5.1), (122, 5.2)):
        counter.feed(minute * MIN, kwh)
    assert counter.rate_w(123 * MIN) == pytest.approx(1000)


def test_two_reports_in_a_row_are_not_a_huge_power():
    counter = um.Counter()
    for minute, kwh in ((0, 5.0), (2, 5.1), (7, 5.2), (7.1, 5.21)):
        counter.feed(minute * MIN, kwh)
    assert counter.rate_w(8 * MIN) == pytest.approx(0.11 / (5.1 / 60) * 1000)


def test_a_replaced_meter_starts_again():
    counter = um.Counter()
    for minute, kwh in ((0, 500.0), (2, 500.1), (7, 500.2), (12, 0.0)):
        counter.feed(minute * MIN, kwh)
    assert counter.rate_w(13 * MIN) is None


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
    """3 kW from the roof is 1 kW per phase; the cooker takes 2 kW from the third one."""
    reading = _read(_fed(**SELLING), 9, (900, 900, 1700), 3000)
    assert reading["phases"] == {"l1": 900, "l2": 900, "l3": -1700}
    assert reading["grid_w"] == 100


def test_a_single_phase_inverter_sells_on_its_own_phase():
    reading = _read(_fed(**SELLING), 9, (2400, 100, 150), 2800)
    assert reading["phases"] == {"l1": 2400, "l2": -100, "l3": -150}
    assert reading["grid_w"] == 2150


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
    reading = _read(_fed(**SELLING), 9, (800, 700, 900), 500)
    assert reading["grid_w"] == -2400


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
    """Less than 0.01 kWh in 6 minutes: under 100 W, the sign hardly matters."""
    meter = _fed(imported=[(0, 10.0)], exported=[(0, 4.0)])
    assert abs(_read(meter, 7, (20, 10, 30), 900)["grid_w"]) <= 60


def test_a_silent_phase_makes_the_sum_unknown():
    reading = _read(_fed(**BUYING), 9, (500, None, 900), 1000)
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


def _simulate(kwp, inverter_phases, cloudy, per_phase, seed, hours=4):
    """→ (mean error of the module, of the raw reading), W. The meter reports like the real one:
    the phases every minute, the counters every 5 minutes in steps of 0.01 kWh — of the sum of the
    phases or of each phase on its own (which of the two this meter does is not documented)."""
    rnd = random.Random(seed)
    meter = um.UnsignedMeter()
    loads = [300.0, 400.0, 250.0]
    pv, imported, exported = kwp * 700.0, 100.0, 50.0
    shown, shown_pv, counters = [0.0] * 3, 0.0, (100.0, 50.0)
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
            shown, shown_pv = [abs(w) for w in true], pv
        if second % 300 == 0:
            counters = (round(imported, 2), round(exported, 2))
        meter.imported.feed(second, counters[0])
        meter.exported.feed(second, counters[1])
        if second % 30:
            continue  # the coordinator's cycle
        reading = meter.read(second, dict(zip(("l1", "l2", "l3"), shown)), shown_pv)
        if second > 1200:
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
