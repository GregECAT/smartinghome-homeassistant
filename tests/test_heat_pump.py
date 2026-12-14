"""Heat pump: readings, state, daily book-keeping, plan of work, alarms (heat_pump.py)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from ha_stub_import import load

hp, = load("smartinghome_hp", "heat_pump")

T0 = datetime(2026, 12, 14, 10, 0)


# ── readings ──

@pytest.mark.parametrize("role,state,unit,expected", [
    ("power_el", "2.4", "kW", 2400.0),
    ("power_el", "2400", "W", 2400.0),
    ("energy_el", "1.5", "MWh", 1500.0),
    ("energy_el", "900", "Wh", 0.9),
    ("outdoor", "50", "°F", 10.0),
    ("flow", "20", "L/min", 1200.0),
    ("idle_time", "300", "s", 5.0),
    ("run_time", "35", "min", 35.0),
    ("flow", "1.2", "m³/h", 1200.0),
    ("compressor", "on", "", True),
    ("compressor", "0", "Hz", False),
    ("compressor", "45", "Hz", True),
    ("heater_buffer", "0", "", False),
    ("defrost", "Defrosting", "", True),
    ("valve", "CWU", "", "dhw"),
    ("valve", "Bufor", "", "heating"),
    ("valve", "C.O.", "", "heating"),
    ("valve", "C.W.U.", "", "dhw"),
    ("valve", "Tank", "", "dhw"),
    ("dhw", "unavailable", "°C", None),
    ("compressor", "unknown", "", None),
    ("cop", "0.0", "", 0.0),
    ("model", "P0916", "", "P0916"),
])
def test_states_become_one_unit(role, state, unit, expected):
    assert hp.reading(role, state, unit) == (pytest.approx(expected) if isinstance(expected, float) else expected)


@pytest.mark.parametrize("r,key", [
    ({}, "nodata"),
    ({"set_power": False, "dhw": 40.0}, "off"),
    ({"compressor": True, "blocked": True}, "blocked"),
    ({"compressor": True, "defrost": True}, "defrost"),
    ({"compressor": True, "valve": "dhw"}, "dhw"),
    ({"compressor": True, "valve": "heating"}, "heating"),
    ({"compressor": True}, "running"),
    ({"compressor": True, "valve": "dhw", "disinfection": True}, "disinfection"),
    ({"compressor": False, "heater_dhw": True}, "heater"),
    ({"compressor": False, "dhw": 42.0}, "idle"),
    ({"power_el": 1800.0}, "running"),          # no compressor sensor: the power tells
    ({"power_el": 40.0}, "idle"),
])
def test_what_the_pump_is_doing(r, key):
    st = hp.state_of(r, [])
    assert st["key"] == key and st["label"]


def test_an_active_fault_is_named():
    st = hp.state_of({"compressor": False}, ["Brak przepływu"])
    assert st["key"] == "fault" and "Brak przepływu" in st["detail"]


def test_cop_only_while_the_pump_heats():
    assert hp.cop_now({"compressor": True, "power_el": 2000.0, "power_heat": 7000.0}) == 3.5
    assert hp.cop_now({"compressor": True, "cop": 4.1, "power_el": 2000.0, "power_heat": 7000.0}) == 4.1
    assert hp.cop_now({"compressor": False, "cop": 0.0, "power_el": 0.0, "power_heat": 0.0}) is None
    assert hp.cop_now({"compressor": True, "defrost": True, "cop": 2.0}) is None
    assert hp.cop_now({"compressor": True, "power_el": 30.0, "power_heat": 900.0}) is None


# ── the valve against the temperatures ──

def heats(check, start, steps, **fixed):
    """Feed a reading every minute; `steps` is {minute: changed readings}, the last key ends the run."""
    r, out = {"compressor": True, "valve": "dhw", **fixed}, {}
    for i in range(max(steps) + 1):
        r = {**r, **steps.get(i, {})}
        out[i] = check.read(start + timedelta(minutes=i), r)
    return out


def test_a_valve_left_on_water_does_not_hide_that_the_buffer_is_heated():
    out = heats(hp.ValveCheck(), T0, {0: {"dhw": 41.0, "buffer_top": 30.5, "buffer_bottom": 30.5, "supply": 42.0},
                                      10: {"buffer_top": 32.8, "buffer_bottom": 32.7}, 12: {"dhw": 40.9}, 60: {}})
    assert out[9] == "dhw"                                       # nothing speaks against the valve yet
    assert {out[i] for i in range(10, 61)} == {"heating"}        # and it stays so when the buffer stops rising


def test_water_is_not_heated_by_a_colder_supply():
    out = heats(hp.ValveCheck(), T0, {0: {"dhw": 45.0, "buffer_top": 38.0, "supply": 41.0}, 40: {}})
    assert out[19] == "dhw" and out[20] == out[40] == "heating"


def test_the_slow_start_of_water_heating_is_still_water_heating():
    # the water mixes and falls first, the supply is reported late (every 10–20 min)
    out = heats(hp.ValveCheck(), T0, {0: {"dhw": 37.7, "buffer_top": 38.8, "buffer_bottom": 28.4, "supply": 30.7},
                                      2: {"dhw": 36.7}, 14: {"dhw": 37.5}, 21: {"supply": 41.2}, 22: {"dhw": 39.8},
                                      31: {"supply": 44.6}, 32: {"dhw": 43.1}, 45: {}})
    assert set(out.values()) == {"dhw"}


def test_after_the_water_is_hot_the_same_run_heats_the_house():
    out = heats(hp.ValveCheck(), T0, {0: {"dhw": 43.1, "buffer_top": 38.4, "supply": 44.6},
                                      19: {"dhw": 45.0, "supply": 42.9}, 60: {}})
    assert out[19] == out[38] == "dhw" and out[39] == out[60] == "heating"


def test_water_heating_switched_off_means_the_house():
    check = hp.ValveCheck()
    r = {"compressor": True, "valve": "dhw", "dhw": 47.8, "set_dhw_on": False}
    assert check.read(T0, r) == "heating"
    assert check.read(T0, {**r, "disinfection": True}) == "dhw"


def test_a_valve_caught_lying_is_not_believed_at_the_next_start():
    check = hp.ValveCheck()
    heats(check, T0, {0: {"dhw": 41.0, "buffer_top": 30.0, "supply": 42.0}, 10: {"buffer_top": 33.0}, 20: {}})
    check.read(T0 + timedelta(minutes=21), {"compressor": False, "valve": "dhw", "dhw": 40.0})
    check.read(T0 + timedelta(minutes=22), {"dhw": None})        # a break in the connection changes nothing
    out = heats(check, T0 + timedelta(minutes=60), {0: {"dhw": 34.0, "buffer_top": 33.0, "supply": 38.0},
                                                    12: {"dhw": 36.0}, 20: {}})
    assert out[0] is out[11] is None                             # "Pracuje": nobody knows yet
    assert out[12] == out[20] == "dhw"                           # the water gets warmer
    check.read(T0 + timedelta(minutes=90), {"compressor": True, "valve": "heating"})
    assert check.read(T0 + timedelta(minutes=120), {"compressor": True, "valve": "dhw", "dhw": 36.0}) == "dhw"   # it moves again


def test_other_positions_of_the_valve_are_taken_as_they_are():
    for valve in ("heating", None):
        out = heats(hp.ValveCheck(), T0, {0: {"dhw": 40.0, "buffer_top": 38.0, "supply": 48.0}, 10: {"dhw": 44.0}, 30: {}}, valve=valve)
        assert set(out.values()) == {valve}


def test_defrosting_says_nothing_about_the_valve():
    out = heats(hp.ValveCheck(), T0, {0: {"dhw": 44.0, "buffer_top": 34.0, "supply": 47.0},
                                      5: {"defrost": True, "supply": 25.0}, 15: {"defrost": False}, 28: {"supply": 47.0}, 30: {}})
    assert set(out.values()) == {"dhw"}                          # cold for 23 min, but only 13 of them heating


# ── the compressor against its own counters ──

WORKS = {"compressor": True, "power_el": 2600.0, "power_heat": 8000.0}


def counts(check, steps, start=T0, **fixed):
    """Feed a reading every minute; `steps` is {minute: changed readings}, the last key ends the run."""
    r, out = {**WORKS, **fixed}, {}
    for i in range(max(steps) + 1):
        r = {**r, **steps.get(i, {})}
        out[i] = check.read(r)
    return out


def test_a_pause_the_pump_did_not_report_is_seen_by_its_counters():
    # a real night: "on" and 2.6 kW all the time, while the compressor stood for over an hour and a half
    out = counts(hp.CompressorCheck(), {0: {"run_time": 37.0, "idle_time": 44.0}, 12: {"run_time": 38.0, "idle_time": 10.0},
                                        22: {"idle_time": 22.0}, 92: {"idle_time": 90.0},
                                        103: {"idle_time": 99.0, "run_time": 4.0}, 120: {}})
    assert all(hp.running(out[i]) for i in [*range(12), *range(103, 121)])
    pause = [out[i] for i in range(12, 103)]
    assert not any(hp.running(r) for r in pause)
    assert {(r["power_el"], r["power_heat"]) for r in pause} == {(0.0, 0.0)}
    assert out[103]["power_el"] == 2600.0 and hp.state_of(out[50], [])["key"] == "idle" and hp.cop_now(out[50]) is None


def test_the_unreported_pause_is_not_put_into_the_book():
    log = hp.DayLog()
    out = counts(hp.CompressorCheck(), {0: {"run_time": 50.0, "idle_time": 5.0}, 10: {"run_time": 60.0, "idle_time": 1.0}, 70: {}})
    for i, r in out.items():
        log.tick(T0 + timedelta(minutes=i), r, price=1.0, pv_w=0)
    d = log.day(T0.date())
    assert d["el"] == pytest.approx(2.6 * 10 / 60, abs=0.01) and d["heat"] == pytest.approx(8.0 * 10 / 60, abs=0.01)
    assert d["run_min"] == pytest.approx(10)


def test_a_start_is_not_taken_for_a_pause():
    # at the start the last value of the pause comes in together with the first minutes of work, or even before them
    out = counts(hp.CompressorCheck(), {0: {"compressor": False, "power_el": 0.0, "run_time": 33.0, "idle_time": 32.0},
                                        10: {"idle_time": 43.0, "compressor": True, "power_el": 1700.0},
                                        17: {"idle_time": 44.0, "run_time": 7.0}, 30: {"run_time": 20.0}, 40: {}})
    assert [hp.running(out[i]) for i in (9, 10, 17, 30, 40)] == [False, True, True, True, True]


@pytest.mark.parametrize("sign", [{"run_time": 12.0}, {"power_el": 2400.0}])
def test_any_sign_of_work_ends_the_pause(sign):
    out = counts(hp.CompressorCheck(), {0: {"run_time": 80.0, "idle_time": 42.0}, 5: {"idle_time": 3.0}, 30: sign, 31: {}})
    assert not hp.running(out[29]) and hp.running(out[30]) and hp.running(out[31])


def test_when_the_counters_do_not_tell_the_pump_is_believed():
    out = counts(hp.CompressorCheck(), {0: {"run_time": 26.0, "idle_time": 8.0}, 10: {"run_time": 30.0, "idle_time": 12.0}, 11: {}})
    assert hp.running(out[10]) and out[11]["power_el"] == 2600.0
    for only in ({"run_time": 26.0}, {"idle_time": 8.0}):        # one counter alone could hold the pump still for ever
        r = {**WORKS, **only}
        check = hp.CompressorCheck()
        check.read(r)
        assert check.read({**r, **{k: v + 5 for k, v in only.items()}})["compressor"] is True


def test_a_heater_works_without_the_compressor():
    out = counts(hp.CompressorCheck(), {0: {"run_time": 80.0, "idle_time": 42.0}, 5: {"idle_time": 3.0}, 6: {}}, heater_buffer=True)
    assert not hp.running(out[6]) and out[6]["power_el"] == 2600.0 and out[6]["power_heat"] == 0.0


def test_the_pause_outlives_a_break_in_the_connection_and_a_restart():
    check = hp.CompressorCheck()
    counts(check, {0: {"run_time": 80.0, "idle_time": 42.0}, 5: {"idle_time": 3.0}, 6: {}})
    lost = {k: None for k in (*WORKS, "run_time", "idle_time")}
    assert check.read(lost) == lost                              # no data is no data, not a standing pump
    check = hp.CompressorCheck(check.dump())
    r = {**WORKS, "run_time": 80.0, "idle_time": 3.0}
    assert not hp.running(check.read(r))
    assert hp.running(check.read({**r, "run_time": 2.0, "idle_time": 25.0}))
    assert hp.running(hp.CompressorCheck({"last": {"idle_time": "junk"}}).read(r)) and hp.running(hp.CompressorCheck(None).read(r))


def test_a_pump_without_the_counters_is_left_as_it_is():
    check = hp.CompressorCheck()
    for r in (dict(WORKS), {**WORKS, "power_el": 2500.0}, {"power_el": 2500.0}, {}):
        assert check.read(r) == r


# ── daily book-keeping ──

def run(log, start, minutes, step=1, price=1.0, pv=0.0, **r):
    for i in range(0, minutes + 1, step):
        log.tick(start + timedelta(minutes=i), r, price=price, pv_w=pv)
    return start + timedelta(minutes=minutes)


def test_energy_from_power_and_its_cost():
    log = hp.DayLog()
    run(log, T0, 60, compressor=True, valve="dhw", power_el=2000.0, power_heat=7000.0, price=0.9)
    d = log.day(T0.date())
    assert d["el"] == pytest.approx(2.0, abs=0.01) and d["heat"] == pytest.approx(7.0, abs=0.01)
    assert d["cost"] == pytest.approx(1.8, abs=0.01)
    assert d["run_min"] == pytest.approx(60) and d["dhw_min"] == pytest.approx(60)
    assert hp.cop_of(d) == pytest.approx(3.5)


def test_a_counter_wins_over_power():
    log = hp.DayLog()
    log.tick(T0, {"power_el": 2000.0, "energy_el": 100.0}, price=1.0, pv_w=0)
    log.tick(T0 + timedelta(minutes=1), {"power_el": 2000.0, "energy_el": 100.5}, price=1.0, pv_w=0)
    assert log.day(T0.date())["el"] == pytest.approx(0.5) and log.source == "counter"


def test_a_sub_meter_wins_over_everything():
    log = hp.DayLog()
    for i, kwh in enumerate((12345.6, 12346.1)):
        log.tick(T0 + timedelta(minutes=i), {"power_el": 2000.0, "energy_el": 5.0 + i, "meter_energy": kwh}, price=1.0, pv_w=0)
    assert log.day(T0.date())["el"] == pytest.approx(0.5) and log.source == "meter"


def test_a_counter_that_starts_again_or_jumps_adds_nothing():
    """A counter reset, or another entity chosen in the settings, is not energy."""
    log = hp.DayLog()
    for i, kwh in enumerate((100.0, 0.0, 0.2, 5000.0, 5000.1)):
        log.tick(T0 + timedelta(minutes=i), {"energy_el": kwh}, price=1.0, pv_w=0)
    assert log.day(T0.date())["el"] == pytest.approx(0.3)


def test_the_first_reading_of_a_counter_after_a_change_of_source_counts_nothing():
    log = hp.DayLog()
    log.tick(T0, {"energy_el": 10.0}, price=1.0, pv_w=0)
    log.tick(T0 + timedelta(minutes=1), {"meter_energy": 10.4}, price=1.0, pv_w=0)
    assert log.day(T0.date())["el"] == 0


def test_a_break_in_the_data_is_not_filled_in():
    log = hp.DayLog()
    log.tick(T0, {"compressor": True, "power_el": 2000.0}, price=1.0, pv_w=0)
    log.tick(T0 + timedelta(hours=3), {"compressor": True, "power_el": 2000.0}, price=1.0, pv_w=0)
    d = log.day(T0.date())
    assert d["el"] == 0 and d["run_min"] == 0


def test_energy_of_a_counter_survives_a_restart():
    """The counter ran on while Home Assistant was down — the energy is known, only its hours are not."""
    log = hp.DayLog()
    log.tick(T0, {"energy_el": 10.0}, price=1.0, pv_w=0)
    log = hp.DayLog(log.dump())
    log.tick(T0 + timedelta(minutes=40), {"energy_el": 11.0}, price=1.0, pv_w=0)
    assert log.day(T0.date())["el"] == pytest.approx(1.0)


def test_starts_defrosts_and_heater():
    log = hp.DayLog()
    t = T0
    for on in (False, True, True, False, True):
        log.tick(t, {"compressor": on, "defrost": on and t > T0 + timedelta(minutes=3), "heater_dhw": not on}, price=1.0, pv_w=0)
        t += timedelta(minutes=1)
    d = log.day(T0.date())
    assert d["starts"] == 2 and d["defrosts"] == 1 and d["heater_min"] == pytest.approx(2)


def test_a_compressor_found_running_after_a_restart_is_not_a_start():
    log = hp.DayLog()
    log.tick(T0, {"compressor": True}, price=1.0, pv_w=0)
    assert log.day(T0.date())["starts"] == 0


def test_midnight_opens_a_new_day_and_old_days_are_dropped():
    log = hp.DayLog()
    run(log, datetime(2026, 12, 14, 23, 30), 60, power_el=1000.0, outdoor=-2.0)
    assert log.day(T0.date())["el"] == pytest.approx(0.5, abs=0.02)
    assert log.day(T0.date() + timedelta(days=1))["el"] == pytest.approx(0.5, abs=0.02)
    for n in range(500):
        log.tick(T0 + timedelta(days=n + 2), {"outdoor": 1.0}, price=1.0, pv_w=0)
    assert len(log.days) <= hp.KEEP_DAYS


def test_outdoor_average_and_energy_under_pv():
    log = hp.DayLog()
    run(log, T0, 30, power_el=2000.0, outdoor=0.0, pv=5000.0)
    run(log, T0 + timedelta(minutes=30), 30, power_el=2000.0, outdoor=4.0, pv=500.0)
    d = log.day(T0.date())
    assert d["out_avg"] == pytest.approx(2.0, abs=0.1) and d["out_min"] == 0.0 and d["out_max"] == 4.0
    assert d["pv"] == pytest.approx(1.25, abs=0.05)      # min(pump, PV)


def test_manual_readings_of_the_sub_meter_show_what_the_pump_does_not_count():
    log = hp.DayLog()
    log.add_reading(T0, 12345.6)
    run(log, T0, 600, step=5, power_el=2000.0)           # 20 kWh by the pump's own power
    log.add_reading(T0 + timedelta(hours=10), 12369.6)
    cal = log.calibration()
    assert cal["meter"] == pytest.approx(24.0) and cal["own"] == pytest.approx(20.0, abs=0.1)
    assert cal["factor"] == pytest.approx(1.2, abs=0.01)


def test_a_reading_lower_than_the_previous_one_is_refused():
    log = hp.DayLog()
    log.add_reading(T0, 12345.6)
    with pytest.raises(ValueError):
        log.add_reading(T0 + timedelta(days=1), 1162.2)


def test_calibration_needs_enough_energy():
    log = hp.DayLog()
    log.add_reading(T0, 100.0)
    run(log, T0, 30, power_el=2000.0)
    log.add_reading(T0 + timedelta(minutes=30), 101.1)
    assert log.calibration()["factor"] is None


def test_the_correction_factor_scales_energy_but_not_a_meter():
    log = hp.DayLog()
    log.factor = 1.2
    run(log, T0, 60, power_el=1000.0)
    assert log.day(T0.date())["el"] == pytest.approx(1.2, abs=0.01)
    log = hp.DayLog()
    log.factor = 1.2
    log.tick(T0, {"meter_energy": 1.0}, price=1.0, pv_w=0)
    log.tick(T0 + timedelta(minutes=1), {"meter_energy": 2.0}, price=1.0, pv_w=0)
    assert log.day(T0.date())["el"] == pytest.approx(1.0)


def test_summary_of_periods():
    log = hp.DayLog()
    for n in range(40):
        day = T0 - timedelta(days=39 - n)
        log.days[day.date().isoformat()] = {**hp.empty_day(), "el": 10.0, "heat": 35.0, "cost": 9.0, "starts": 6,
                                            "run_min": 300.0, "out_sum": 2.0 * 600, "out_min": 0.0, "out_max": 4.0, "out_n": 600.0}
    s = log.summary(T0)
    assert s["today"]["el"] == 10.0 and s["yesterday"]["el"] == 10.0
    assert s["last7"]["el"] == 70.0 and s["last7"]["cop"] == 3.5         # seven full days before today
    assert s["month"]["el"] == 140.0 and s["prev_month"]["el"] == 260.0   # recorded days only
    assert s["month"]["days"] == 14
    assert s["last7"]["per_hdd"] == pytest.approx(10.0 / (hp.HDD_BASE - 2.0), abs=0.01)
    assert s["month_forecast"]["el"] == pytest.approx(310.0) and s["month_forecast"]["cost"] == pytest.approx(279.0)
    assert len(s["days"]) == 31 and s["days"][-1]["date"] == T0.date().isoformat()


# ── plan of work ──

CFG = hp.settings({"control": {"mode": "auto"}})
BASE = {"dhw": 45.0, "heat": 37.0}
R = {"outdoor": 2.0, "dhw": 44.0, "compressor": False}


def plan(now=T0, cfg=CFG, base=BASE, r=R, zone="normal", pv_boost=False, **kw):
    return hp.plan(now, cfg, base, r, zone=zone, pv_boost=pv_boost, **kw)


def test_expensive_hours_wait_cheap_hours_store_heat():
    cheap, dear = plan(zone="cheap"), plan(zone="dear")
    assert cheap["dhw"] > BASE["dhw"] > dear["dhw"]
    assert cheap["heat"] > BASE["heat"] > dear["heat"]
    assert "tania" in cheap["reason"].lower() and "droga" in dear["reason"].lower()


def test_pv_surplus_wins_over_the_tariff():
    p = plan(zone="dear", pv_boost=True)
    assert p["key"] == "pv" and p["dhw"] == CFG["control"]["dhw_boost"]


def test_flat_tariff_heats_water_in_the_warm_part_of_the_day():
    assert plan(T0.replace(hour=13), zone="flat")["key"] == "day"
    assert plan(T0.replace(hour=13), zone="flat")["dhw"] > plan(T0.replace(hour=3), zone="flat")["dhw"]
    assert plan(T0.replace(hour=3), zone="flat")["heat"] == BASE["heat"]


def test_hard_frost_never_lowers_the_heating():
    assert plan(zone="dear", r={**R, "outdoor": -10.0})["heat"] >= BASE["heat"]


def test_cold_water_is_not_put_off():
    assert plan(zone="dear", r={**R, "dhw": 36.0})["dhw"] >= BASE["dhw"]


def test_the_plan_stays_within_the_limits():
    cfg = hp.settings({"control": {"mode": "auto", "dhw_boost": 90, "heat_pv": 40}})
    p = plan(cfg=cfg, pv_boost=True)
    assert p["dhw"] <= hp.LIMITS["dhw"][1] and p["heat"] - BASE["heat"] <= hp.MAX_SHIFT


def test_one_off_hot_water_request():
    p = plan(zone="dear", dhw_now=True)
    assert p["dhw"] == CFG["control"]["dhw_boost"] and "Podgrz" in p["reason"]


def test_weekly_disinfection_only_when_switched_on():
    sunday = datetime(2026, 12, 13, 13, 30)
    assert plan(sunday, zone="flat")["dhw"] < 60
    cfg = hp.settings({"control": {"mode": "auto", "legionella": True, "legionella_day": 6, "legionella_hour": 13}})
    assert plan(sunday, cfg=cfg, zone="flat")["dhw"] == 60
    assert plan(sunday + timedelta(days=1), cfg=cfg, zone="flat")["dhw"] < 60


def test_without_a_base_there_is_no_target():
    p = plan(base={"dhw": None, "heat": None}, zone="cheap")
    assert p["dhw"] is None and p["heat"] is None


def test_pv_boost_needs_the_surplus_to_last():
    b = hp.PvBoost(start_w=2000, hold_min=10)
    t = T0
    assert b.update(t, 3000) is False
    assert b.update(t + timedelta(minutes=5), 3000) is False
    assert b.update(t + timedelta(minutes=11), 3000) is True
    assert b.update(t + timedelta(minutes=13), 900) is True      # a cloud
    assert b.update(t + timedelta(minutes=25), 900) is False
    assert b.update(t + timedelta(minutes=26), None) is False


# ── writing to the pump ──

def test_a_write_respects_step_range_and_pause():
    w = hp.Writer()
    ent = {"value": 45.0, "min": 20.0, "max": 60.0, "step": 1.0}
    assert w.step(T0, "dhw", 50.4, ent) == 50.0
    w.sent(T0, "dhw", 50.0)
    # a few minutes later the cloud still shows the old value — no repeat and not a manual change
    assert w.step(T0 + timedelta(minutes=2), "dhw", 50.0, ent) is None
    assert not w.by_hand(T0 + timedelta(minutes=2), "dhw", 45.0)
    ent["value"] = 50.0
    assert w.step(T0 + timedelta(minutes=6), "dhw", 42.0, ent) is None          # too soon
    assert w.step(T0 + timedelta(minutes=20), "dhw", 42.0, ent) == 42.0
    assert w.step(T0 + timedelta(minutes=20), "dhw", 99.0, ent) == 60.0


def test_a_change_made_at_the_pump_is_noticed():
    w = hp.Writer()
    w.sent(T0, "dhw", 50.0)
    assert not w.by_hand(T0 + timedelta(minutes=10), "dhw", 50.0)
    assert w.by_hand(T0 + timedelta(minutes=12), "dhw", 47.0)


def test_a_write_that_never_reached_the_pump_is_not_a_manual_change():
    """The cloud dropped the command: the value is still the one from before the write."""
    w = hp.Writer()
    w.sent(T0, "dhw", 50.0, before=45.0)
    assert not w.by_hand(T0 + timedelta(minutes=12), "dhw", 45.0)
    assert w.by_hand(T0 + timedelta(minutes=12), "dhw", 47.0)


def test_a_value_shown_once_is_not_yet_settled():
    """Home Assistant shows the new value at once; a minute later the cloud still gives the old one."""
    w = hp.Writer()
    w.sent(T0, "dhw", 38.0, before=55.0)
    assert not w.by_hand(T0, "dhw", 38.0) and not w.settled("dhw")
    assert not w.by_hand(T0 + timedelta(minutes=6), "dhw", 55.0)
    assert not w.by_hand(T0 + timedelta(minutes=7), "dhw", 38.0) and w.settled("dhw")
    assert w.by_hand(T0 + timedelta(minutes=20), "dhw", 55.0)                   # now it is a choice


def test_the_cloud_may_show_any_value_from_before_two_quick_writes():
    w = hp.Writer()
    w.sent(T0, "dhw", 40.0, before=43.0)
    w.hurry("dhw")
    ent = {"value": 40.0, "min": 20.0, "max": 60.0, "step": 1.0}
    assert w.step(T0, "dhw", 46.0, ent) == 46.0                                 # a command of the household does not wait
    w.sent(T0, "dhw", 46.0, before=40.0)
    w = hp.Writer(w.dump())
    late = T0 + timedelta(minutes=6)
    assert not w.by_hand(late, "dhw", 43.0) and not w.by_hand(late, "dhw", 40.0)
    assert w.by_hand(late, "dhw", 44.0)


# ── settings ──

def test_the_sun_has_its_own_temperature_and_threshold():
    c = hp.settings({})["control"]
    assert (c["dhw_pv"], c["dhw_boost"], c["pv_w"], c["pv_alone"]) == (55, 55, 2500, 5000)
    c = hp.settings({"control": {"dhw_boost": 46, "pv_w": 6000}})["control"]    # saved before there were two of each
    assert (c["dhw_pv"], c["pv_alone"]) == (46, 6000)
    c = hp.settings({"control": {"dhw_boost": 46, "dhw_pv": 58, "pv_w": 6000, "pv_alone": 4000}})["control"]
    assert (c["dhw_pv"], c["pv_alone"]) == (58, 4000)
    cfg = hp.settings({"control": {"mode": "auto", "dhw_boost": 46, "dhw_pv": 58}})
    assert plan(cfg=cfg, pv_boost=True)["dhw"] == 58 and plan(cfg=cfg, dhw_now=True)["dhw"] == 46


def test_without_shifts_the_hour_changes_nothing():
    cfg = hp.settings({"control": {"mode": "auto", "dhw_comfort": 0, "dhw_eco": 0}})
    for hour in (3, 13):
        p = plan(T0.replace(hour=hour), cfg=cfg, zone="flat")
        assert p["key"] == "normal" and p["dhw"] == BASE["dhw"]


def test_defaults_do_not_control_anything():
    cfg = hp.settings({})
    assert cfg["control"]["mode"] == "off" and cfg["control"]["allow"] is False


def test_damaged_settings_fall_back_to_defaults():
    cfg = hp.settings({"control": {"mode": "rocket", "dhw_eco": "x", "legionella_hour": 99}, "entities": None, "faults": "a"})
    assert cfg["control"]["mode"] == "off" and cfg["control"]["dhw_eco"] == hp.settings({})["control"]["dhw_eco"]
    assert cfg["control"]["legionella_hour"] == 23 and cfg["entities"] == {} and cfg["faults"] == []


# ── alarms ──

def ids(**kw):
    a = {"r": {"compressor": False, "dhw": 45.0}, "faults": [], "day": hp.empty_day(), "cfg": hp.settings({}),
         "starts_3h": 0, "dhw_cold_min": 0, "nodata_min": 0}
    a.update(kw)
    return [x.id for x in hp.alarms(**a)]


def test_alarms():
    assert ids() == []
    assert ids(r={"blocked": True}) == ["heat_pump_blocked"]
    assert ids(faults=["Brak przepływu"]) == ["heat_pump_fault"]
    assert ids(r={}, nodata_min=45) == ["heat_pump_nodata"] and ids(r={}, nodata_min=5) == []
    assert ids(day={**hp.empty_day(), "heater_min": 90}) == ["heat_pump_heater"]
    assert ids(starts_3h=9) == ["heat_pump_cycling"]
    assert ids(r={"dhw": 30.0, "set_dhw_on": True}, dhw_cold_min=150) == ["heat_pump_dhw_cold"]
    assert ids(r={"dhw": 30.0, "set_dhw_on": False}, dhw_cold_min=150) == []
    assert ids(r={"dhw": 30.0, "set_power": False}, dhw_cold_min=150) == []


# ── controls of the pump as Home Assistant shows them ──

def ctl(entity_id, state, **attrs):
    return hp.control_of(entity_id, state, attrs)


def test_every_kind_of_control_becomes_one_shape():
    n = ctl("number.cwu", "45.0", min=20, max=60, step=1)
    assert (n["kind"], n["value"], n["min"], n["max"], n["step"]) == ("number", 45.0, 20.0, 60.0, 1.0)
    c = ctl("climate.zone", "heat", temperature=21.5, min_temp=10, max_temp=30, target_temp_step=0.5)
    assert (c["kind"], c["value"], c["step"]) == ("number", 21.5, 0.5)
    w = ctl("water_heater.tank", "eco", temperature=48, min_temp=30, max_temp=60)
    assert w["value"] == 48.0
    assert ctl("switch.praca", "on")["value"] is True
    s = ctl("select.tryb", "Krzywa", options=["Stała", "Krzywa"])
    assert s["kind"] == "select" and s["options"] == ["Stała", "Krzywa"]
    assert ctl("number.cwu", "unavailable")["value"] is None
    assert hp.control_of("", None, {}) is None and ctl("button.reset", "unknown") is None


def test_a_change_becomes_a_service_call():
    n = ctl("number.cwu", "45.0", min=20, max=60, step=1)
    assert hp.call_for(n, 50) == ("number", "set_value", {"entity_id": "number.cwu", "value": 50.0})
    assert hp.call_for(ctl("climate.zone", "heat", temperature=21), 22) == (
        "climate", "set_temperature", {"entity_id": "climate.zone", "temperature": 22.0})
    assert hp.call_for(ctl("switch.praca", "on"), False) == ("switch", "turn_off", {"entity_id": "switch.praca"})
    assert hp.call_for(ctl("select.tryb", "Krzywa", options=["Stała", "Krzywa"]), "Stała")[1] == "select_option"


@pytest.mark.parametrize("control,value", [
    (("number.cwu", "45.0", {"min": 20, "max": 60}), 75), (("number.cwu", "45.0", {"min": 20, "max": 60}), "gorąco"),
    (("select.tryb", "Krzywa", {"options": ["Stała"]}), "Auto"), (("switch.praca", "on", {}), "maybe"),
    (("number.cwu", "unavailable", {}), 45)])
def test_a_wrong_value_never_reaches_the_pump(control, value):
    with pytest.raises(ValueError):
        hp.call_for(ctl(control[0], control[1], **control[2]), value)


def test_the_heating_set_point_counts_only_when_the_pump_uses_it():
    """With a weather curve the controller works the temperature out itself: moving the constant set-point does nothing."""
    temp = ctl("number.heat", "37", min=20, max=60, step=1)
    curve = ctl("select.tryb", "Krzywa", options=["Stała", "Krzywa"])
    const = ctl("select.tryb", "Stała", options=["Stała", "Krzywa"])
    assert hp.heat_channel({"set_heating_temp": temp})[0] == "set_heating_temp"
    assert hp.heat_channel({"set_heating_temp": temp, "set_heating_mode": const})[0] == "set_heating_temp"
    role, note = hp.heat_channel({"set_heating_temp": temp, "set_heating_mode": curve})
    assert role is None and "krzyw" in note.lower()
    shift = ctl("number.shift", "0", min=-5, max=5, step=1)
    assert hp.heat_channel({"set_heating_temp": temp, "set_heating_mode": curve, "set_heating_shift": shift})[0] == "set_heating_shift"
    assert hp.heat_channel({})[0] is None


# ── prices ──

def test_tariff_zones_as_cheap_and_dear():
    assert hp.tariff_now({"tariff": "G11"}, T0)["zone"] == "flat"
    assert hp.tariff_now({"tariff": "G12"}, T0)["zone"] == "dear"
    assert hp.tariff_now({"tariff": "G12"}, T0.replace(hour=23))["zone"] == "cheap"
    g13 = [hp.tariff_now({"tariff": "G13"}, T0.replace(hour=h))["zone"] for h in (3, 8, 17)]
    assert g13 == ["cheap", "normal", "dear"]
    assert hp.tariff_now({"tariff": "G11"}, T0)["price"] == pytest.approx(1.0, abs=0.12)   # gross
    own = hp.tariff_now({"tariff": "G11", "prices": {"energy": {"flat": 1.0}, "dist": {"flat": 0.0}, "per_kwh_fees": 0}}, T0)
    assert own["price"] == pytest.approx(1.23)


def test_the_writer_remembers_across_a_restart():
    w = hp.Writer()
    w.sent(T0, "dhw", 50.0, before=45.0)
    w = hp.Writer(w.dump())
    assert w.by_hand(T0 + timedelta(hours=1), "dhw", 47.0)
    assert not w.by_hand(T0 + timedelta(hours=1), "dhw", 50.0)
    assert hp.Writer({"dhw": "junk"}).dump() == {}


def test_every_role_of_the_detection_has_a_name_for_the_settings():
    det, = load("smartinghome_hp", "heat_pump_detect")
    assert set(det.RULES) | {"meter_energy", "meter_power"} == set(hp.ROLES)
