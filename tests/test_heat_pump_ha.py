"""Heat pump in Home Assistant (heat_pump_ha.py): finding it, the loop, commands, automatic work, who may do what.

Home Assistant is faked: states of a pump, registry rows and a list of service calls. Nothing real is switched.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from ha_stub_import import load
from heat_pump_house import TECH

hha, = load("smartinghome_hp_ha", "heat_pump_ha")
T0 = datetime(2026, 12, 14, 10, 0)          # Monday

STATES = {
    "sensor.tech_temperatura_zewnetrzna_current_temperature": ("2.0", {"unit_of_measurement": "°C"}),
    "sensor.tech_temperatura_c_w_u_current_temperature": ("44.0", {"unit_of_measurement": "°C"}),
    "sensor.tech_temperatura_bufora_gorna_current_temperature": ("36.0", {"unit_of_measurement": "°C"}),
    "sensor.tech_moc_elektryczna": ("0.0", {"unit_of_measurement": "kW"}),
    "sensor.tech_moc_grzewcza": ("0.0", {"unit_of_measurement": "kW"}),
    "binary_sensor.tech_sprezarka": ("off", {}),
    "binary_sensor.tech_brak_przeplywu": ("off", {"friendly_name": "Pompa ciepła Brak przepływu"}),
    "switch.tech_praca": ("on", {}),
    "switch.tech_cwu": ("on", {}),
    "number.tech_ustawienia_cwu_temp_zadana_cwu": ("45.0", {"min": 20, "max": 60, "step": 1}),
    "number.tech_ustawienia_ogrzewania_temperatura_zadana_stala": ("37.0", {"min": 20, "max": 60, "step": 1}),
    "select.tech_ustawienia_ogrzewania_tryb_regulacji": ("Krzywa", {"options": ["Stała", "Krzywa"]}),
}
DHW = "number.tech_ustawienia_cwu_temp_zadana_cwu"
HEAT = "number.tech_ustawienia_ogrzewania_temperatura_zadana_stala"
MODE = "select.tech_ustawienia_ogrzewania_tryb_regulacji"


class House:
    """The parts of Home Assistant the manager touches, replaced by plain data."""

    def __init__(self, rows=TECH, settings=None, tariff="G12", features=("heat_pump_auto",), obey=True):
        self.states = {k: SimpleNamespace(state=v, attributes=dict(a)) for k, (v, a) in STATES.items()}
        self.calls, self.sent, self.panel = [], [], False
        self.settings = settings if settings is not None else {}
        hass = SimpleNamespace(states=SimpleNamespace(get=self.states.get), data={},
                               config_entries=SimpleNamespace(async_entries=lambda _domain: []))
        self.now = T0
        self.pv = (None, None)
        m = self.m = hha.HeatPumpManager.__new__(hha.HeatPumpManager)
        m._init(hass)
        m._now = lambda: self.now
        m._rows = lambda: rows
        m.has = lambda f: f in features
        m._solar = lambda: self.pv

        async def read():
            return {"heat_pump": self.settings, "meter": {"tariff": tariff}, "notification_config": {"enabled": True}}

        async def write(stored):
            self.settings = stored

        async def call(domain, service, data):
            self.calls.append((domain, service, data))
            if obey and "value" in data:
                self.states[data["entity_id"]].state = str(data["value"])
            elif obey and service in ("turn_on", "turn_off"):
                self.states[data["entity_id"]].state = service[5:]

        async def show():
            self.panel = True

        async def deliver(ncfg, **kw):
            self.sent.append(kw)
            return ["ha_push"]

        async def nothing(*_a, **_k):
            return None

        m._read_settings, m._write_settings, m._call, m._show_panel = read, write, call, show
        m._deliver, m._save, m._persistent = deliver, nothing, nothing
        m._hide_panel = lambda: setattr(self, "panel", False)
        m.ensure_entities = lambda: None
        self.run(m.async_reload_settings(force=True))

    def run(self, coro):
        return asyncio.run(coro)

    def tick(self, minutes=0.0):
        self.now += timedelta(minutes=minutes)
        self.run(self.m.async_tick())
        return self.m.snapshot

    def set(self, entity, state):
        self.states[entity].state = state

    def command(self, action, admin=True, **kw):
        return self.run(self.m.async_command(action, kw, admin))


AUTO = {"control": {"allow": True, "mode": "auto"}}
ALLOW = {"control": {"allow": True}}


def test_a_pump_in_home_assistant_is_used_without_any_settings():
    h = House()
    assert h.m.enabled and h.panel
    s = h.tick()
    assert s["state"]["key"] == "idle" and s["r"]["dhw"] == 44.0 and s["controls"]["set_dhw_temp"]["value"] == 45.0
    assert h.calls == []


def test_without_a_pump_there_is_no_panel():
    h = House(rows=[])
    assert not h.m.enabled and not h.panel and h.tick() == {}


def test_the_panel_can_be_opened_to_point_at_the_entities_by_hand():
    h = House(rows=[], settings={"show": True})
    assert h.m.enabled and h.panel


def test_the_owner_can_turn_the_module_off():
    assert not House(settings={"enabled": False}).m.enabled


def test_saved_entities_win_over_the_detected_ones():
    h = House(settings={"entities": {"outdoor": "sensor.mine", "cop": ""}})
    e = h.m.cfg["entities"]
    assert e["outdoor"] == "sensor.mine" and e["cop"] == "" and e["dhw"].startswith("sensor.tech_")


def test_nothing_is_changed_at_the_pump_until_the_owner_allows_it():
    h = House()
    h.tick()
    with pytest.raises(ValueError, match="[Ss]terowanie"):
        h.command("set", role="set_dhw_temp", value=50)
    assert h.calls == []


def test_buttons_of_the_panel():
    h = House(settings=ALLOW)
    h.tick()
    h.command("set", role="set_dhw_temp", value=50)
    h.command("set", role="set_power", value=False)
    assert h.calls == [("number", "set_value", {"entity_id": DHW, "value": 50.0}),
                       ("switch", "turn_off", {"entity_id": "switch.tech_praca"})]
    with pytest.raises(ValueError):
        h.command("set", role="set_dhw_temp", value=80)
    with pytest.raises(ValueError):
        h.command("set", role="outdoor", value=1)
    assert len(h.calls) == 2


def test_the_household_sets_temperatures_the_administrator_the_rest():
    h = House(settings=ALLOW)
    h.tick()
    h.command("set", admin=False, role="set_dhw_temp", value=48)
    h.command("dhw_now", admin=False, on=True)
    for action, kw in (("set", {"role": "set_power", "value": False}), ("mode", {"mode": "auto"}), ("factor", {"value": 1.1})):
        with pytest.raises(PermissionError):
            h.command(action, admin=False, **kw)


def test_automatic_work_follows_the_tariff_and_gives_the_set_point_back():
    h = House(settings=AUTO)
    h.set(MODE, "Stała")
    h.now = T0.replace(hour=23)
    s = h.tick()
    assert s["plan"]["key"] == "cheap"
    assert (("number", "set_value", {"entity_id": DHW, "value": 48.0}) in h.calls
            and ("number", "set_value", {"entity_id": HEAT, "value": 39.0}) in h.calls)
    n = len(h.calls)
    h.tick(1)
    assert len(h.calls) == n                                      # nothing is repeated
    h.command("mode", mode="off")
    assert h.states[DHW].state == "45.0" and h.states[HEAT].state == "37.0"


def test_a_heating_curve_leaves_the_heating_alone():
    h = House(settings=AUTO)
    h.now = T0.replace(hour=23)
    s = h.tick()
    assert {c[2]["entity_id"] for c in h.calls} == {DHW} and "krzyw" in s["heat_note"].lower()


def test_a_change_made_by_the_household_is_respected():
    h = House(settings=AUTO)
    h.now = T0.replace(hour=23)
    h.tick()
    h.tick(10)
    h.set(DHW, "40.0")                                            # at the pump's own display
    n = len(h.calls)
    s = h.tick(1)
    h.tick(60)
    assert len(h.calls) == n and s["base"]["dhw"] == 40.0 and s["hold"]["dhw"]
    h.tick(6 * 60)                                                # the pause is over: works again from 40 °C
    assert h.states[DHW].state != "40.0" and abs(float(h.states[DHW].state) - 40.0) <= 4


def test_a_temperature_set_in_the_panel_is_the_new_base_in_automatic_work():
    h = House(settings=AUTO)
    h.now = T0.replace(hour=23)
    h.tick()
    h.command("set", role="set_dhw_temp", value=47)
    s = h.tick(20)
    assert s["base"]["dhw"] == 47.0 and h.states[DHW].state == "50.0"


def test_automatic_work_needs_the_licence():
    h = House(settings=AUTO, features=())
    h.now = T0.replace(hour=23)
    s = h.tick()
    assert h.calls == [] and s["mode"] == "off" and s["locked"] is True


def test_the_pump_switched_off_is_left_alone():
    h = House(settings=AUTO)
    h.set("switch.tech_praca", "off")
    h.now = T0.replace(hour=23)
    h.tick()
    assert h.calls == []


def test_hot_water_now_ends_by_itself():
    h = House(settings=ALLOW)
    h.tick()
    h.command("dhw_now", on=True)
    assert h.states[DHW].state == "55.0" and h.m.snapshot["dhw_now"]
    h.tick(30)
    h.set("sensor.tech_temperatura_c_w_u_current_temperature", "54.5")
    s = h.tick(1)
    assert not s["dhw_now"] and h.states[DHW].state == "45.0"


def test_hot_water_now_can_be_called_off_and_never_lasts_for_ever():
    h = House(settings=ALLOW)
    h.tick()
    h.command("dhw_now", on=True)
    h.command("dhw_now", on=False)
    assert h.states[DHW].state == "45.0"
    h.command("dhw_now", on=True)
    h.tick(200)
    assert h.states[DHW].state == "45.0"


@pytest.mark.parametrize("settings", [AUTO, ALLOW])
def test_a_change_at_the_pump_ends_the_heating_on_demand(settings):
    h = House(settings=settings, tariff="G11")
    h.tick()
    h.command("dhw_now", on=True)
    h.tick(9)
    h.set(DHW, "46.0")
    for _ in range(30):
        s = h.tick(2)
        assert h.states[DHW].state == "46.0" and not s["dhw_now"]
    assert any("46 °C" in e["text"] and "podgrzewania" in e["text"] for e in h.m.log)


def test_a_temperature_set_in_the_panel_ends_the_heating_on_demand():
    h = House(settings=AUTO)
    h.tick()
    h.command("dhw_now", on=True)
    h.command("set", role="set_dhw_temp", value=42)
    assert not h.m.snapshot["dhw_now"] and float(h.states[DHW].state) < 46


def test_the_heating_on_demand_never_leaves_its_temperature_behind():
    h = House(settings=AUTO, tariff="G11")
    h.tick()
    h.tick(10)
    h.set(DHW, "40.0")                                            # by hand: the automatic work keeps off for 6 hours
    h.tick(1)
    for end in ("call it off", "warm", "time"):
        h.command("dhw_now", on=True)
        assert h.states[DHW].state == "55.0"
        if end == "call it off":
            h.command("dhw_now", on=False)
        elif end == "warm":
            h.tick(20)
            h.set("sensor.tech_temperatura_c_w_u_current_temperature", "54.5")
            h.tick(1)
            h.set("sensor.tech_temperatura_c_w_u_current_temperature", "44.0")
        else:
            h.tick(200)
        assert h.states[DHW].state == "40.0" and h.m.snapshot["base"]["dhw"] == 40.0, end
        h.tick(6)


def test_the_pump_switched_off_ends_the_heating_on_demand():
    for settings in (AUTO, ALLOW):
        h = House(settings=settings)
        h.tick()
        h.command("dhw_now", on=True)
        h.set("switch.tech_praca", "off")
        s = h.tick(5)
        assert h.states[DHW].state == "45.0" and not s["dhw_now"]
        n = len(h.calls)
        h.tick(60)
        assert len(h.calls) == n


def test_the_hot_water_switched_off_ends_the_heating_on_demand():
    h = House(settings=AUTO)
    h.tick()
    h.command("dhw_now", on=True)
    h.set("switch.tech_cwu", "off")
    s = h.tick(5)
    assert h.states[DHW].state == "45.0" and not s["dhw_now"]


def test_an_old_value_from_a_late_cloud_is_not_a_choice_of_the_household():
    h = House(settings=AUTO, tariff="G11")
    h.tick()
    h.command("dhw_now", on=True)
    h.tick(20)
    h.command("dhw_now", on=False)
    wanted = h.states[DHW].state
    h.tick(0.5)
    h.set(DHW, "55.0")                                            # the cloud still has the old one, or lost the new
    for _ in range(12):
        s = h.tick(1)
    assert s["base"]["dhw"] == 45.0 and not s["hold"]
    h.tick(5)
    assert h.states[DHW].state == wanted                          # sent once more


def test_the_high_temperature_is_taken_back_until_the_pump_accepts_it():
    h = House(settings=ALLOW)
    h.tick()
    h.command("dhw_now", on=True)
    h.tick(20)
    h.command("dhw_now", on=False)
    h.set(DHW, "55.0")
    h.command("dhw_now", on=True)                                 # 55 °C is not what the household had
    h.tick(1)
    h.command("dhw_now", on=False)
    h.set(DHW, "55.0")
    h.tick(6)
    assert h.states[DHW].state == "55.0"
    h.tick(10)
    assert h.states[DHW].state == "45.0"
    h.tick(6)
    h.set(DHW, "50.0")                                            # settled: from now on the pump is left alone
    n = len(h.calls)
    h.tick(60)
    assert len(h.calls) == n and h.m.base["dhw"] is None


def test_a_pump_that_takes_no_commands_is_not_asked_for_ever():
    h = House(settings=ALLOW)
    h.tick()
    h.command("dhw_now", on=True)
    h.tick(6)
    h.set(DHW, "55.0")

    async def deaf(*_a):
        h.calls.append(_a)
    h.m._call = deaf
    h.command("dhw_now", on=False)
    for _ in range(300):
        h.tick(1)
    n = len(h.calls)
    h.tick(60)
    assert 10 <= n <= 13 and len(h.calls) == n and "nie przyj" in h.m.log[-1]["text"]


def test_a_temperature_set_in_the_panel_reaches_the_pump():
    h = House(settings=ALLOW)
    h.tick()
    h.command("set", role="set_dhw_temp", value=48)
    h.set(DHW, "45.0")                                            # the cloud lost it
    h.tick(16)
    assert h.states[DHW].state == "48.0"
    h.tick(6)
    h.set(DHW, "43.0")
    h.tick(30)
    assert h.states[DHW].state == "43.0"


def test_a_change_at_the_pump_is_respected_also_when_nothing_was_sent_before():
    h = House(settings={"control": {**AUTO["control"], "dhw_comfort": 0, "dhw_eco": 0}}, tariff="G11")
    h.tick()
    h.set(DHW, "50.0")
    h.tick(1)
    h.tick(30)
    assert h.calls == [] and h.m.snapshot["base"]["dhw"] == 50.0
    h.set(DHW, "43.0")                                            # and once more, during the pause
    h.tick(30)
    assert h.calls == [] and h.m.snapshot["base"]["dhw"] == 43.0


def test_the_last_choice_counts_also_when_the_pump_was_off():
    h = House(settings={"control": {**AUTO["control"], "dhw_comfort": 0, "dhw_eco": 0}}, tariff="G11")
    h.tick()
    h.set("switch.tech_praca", "off")
    h.tick(1)
    h.set(DHW, "48.0")                                            # at the pump
    h.tick(30)
    h.command("set", role="set_dhw_temp", value=41)               # and later in the panel
    h.tick(30)
    assert h.calls == []
    h.set("switch.tech_praca", "on")
    h.tick(1)
    assert h.states[DHW].state == "41.0" and h.m.snapshot["base"]["dhw"] == 41.0


SUN = {"control": {**AUTO["control"], "dhw_boost": 46, "dhw_pv": 58}}


@pytest.mark.parametrize(("pv", "export", "stores"), [
    (6000.0, 4000.0, True), (6000.0, 2000.0, False),              # a grid meter: only what the house does not use
    (4900.0, None, False), (5100.0, None, True),                  # without one: more than the house could ever use
    (None, None, False),
])
def test_only_a_surplus_of_the_sun_stores_heat(pv, export, stores):
    h = House(settings=SUN, tariff="G11")
    h.pv = (pv, export)
    for _ in range(40):
        s = h.tick(0.5)
    assert (s["plan"]["key"] == "pv") is stores and (h.states[DHW].state == "58.0") is stores


def test_the_heat_taken_by_the_pump_does_not_end_the_surplus():
    h = House(settings=SUN, tariff="G11")
    h.pv = (6000.0, 4000.0)
    for _ in range(40):
        h.tick(0.5)
    h.set("binary_sensor.tech_sprezarka", "on")
    h.set("sensor.tech_moc_elektryczna", "2.4")
    h.pv = (6000.0, 1600.0)
    for _ in range(60):
        s = h.tick(0.5)
    assert s["plan"]["key"] == "pv"
    h.pv = (3000.0, 0.0)
    for _ in range(60):
        s = h.tick(0.5)
    assert s["plan"]["key"] != "pv" and float(h.states[DHW].state) < 50


def test_a_failed_command_is_reported_not_hidden():
    h = House(settings=ALLOW)
    h.tick()

    async def broken(*_a):
        raise RuntimeError("cloud down")
    h.m._call = broken
    with pytest.raises(ValueError, match="cloud down"):
        h.command("set", role="set_dhw_temp", value=50)
    h.run(h.m.async_tick())                                       # the loop survives


def test_the_panel_and_the_book_follow_the_temperatures_not_a_stuck_valve():
    h = House()
    valve, water, top = (f"sensor.tech_{n}" for n in ("zawor_bufor_cwu", "temperatura_c_w_u_current_temperature",
                                                      "temperatura_bufora_gorna_current_temperature"))
    h.states[valve] = SimpleNamespace(state="CWU", attributes={})
    h.set("binary_sensor.tech_sprezarka", "on")
    h.set(water, "41.0")
    h.set(top, "30.5")
    assert h.tick()["state"]["key"] == "dhw"
    for i in range(30):
        if i == 5:
            h.set(top, "33.0")
        snap = h.tick(1)
    assert snap["state"]["key"] == "heating" and snap["r"]["valve"] == "heating"
    day = h.m.book.day(h.now.date())
    assert day["heat_min"] == pytest.approx(24) and day["dhw_min"] == pytest.approx(6)


def test_a_pause_is_seen_although_the_pump_still_reports_work():
    h = House()
    run, idle = "sensor.tech_czas_pracy_sprezarki", "sensor.tech_czas_postoju_sprezarki"
    h.states[run] = SimpleNamespace(state="70", attributes={"unit_of_measurement": "min"})
    h.states[idle] = SimpleNamespace(state="42", attributes={"unit_of_measurement": "min"})
    h.set("binary_sensor.tech_sprezarka", "on")
    h.set("sensor.tech_moc_elektryczna", "2.3")
    assert h.tick()["state"]["key"] == "running"
    h.set(run, "80")
    h.tick(10)
    h.set(idle, "8")
    assert h.tick(1)["state"]["key"] == "idle"
    counted = h.m.book.total_el
    for _ in range(30):
        s = h.tick(1)
    assert h.m.book.total_el == counted and s["r"]["power_el"] == 0.0 and h.m.brief()["power_w"] == 0.0
    other = House()
    other.m._restore(h.m._data())                                 # Home Assistant restarts during the pause
    other.states.update(h.states)
    assert other.tick()["state"]["key"] == "idle"


def test_a_fault_is_announced_once_and_then_cleared():
    h = House()
    h.tick()
    h.set("binary_sensor.tech_brak_przeplywu", "on")
    s = h.tick(1)
    h.tick(1)
    assert s["state"]["key"] == "fault" and [x["key"] for x in h.sent] == ["heat_pump_fault"]
    assert "Brak przepływu" in h.sent[0]["message"] and "Pompa ciepła Brak" not in h.sent[0]["message"]
    h.set("binary_sensor.tech_brak_przeplywu", "off")
    h.tick(1)
    assert h.sent[-1]["level"] == "resolved"


def test_a_lost_connection_is_not_announced_at_once():
    h = House()
    h.tick()
    for e in h.states.values():
        e.state = "unavailable"
    assert h.tick(5)["state"]["key"] == "nodata" and h.sent == []
    h.tick(31)
    assert [x["key"] for x in h.sent] == ["heat_pump_nodata"]


def test_readings_of_the_sub_meter():
    h = House()
    h.tick()
    h.command("reading", admin=False, kwh=12345.6)
    h.set("sensor.tech_moc_elektryczna", "2.0")
    for _ in range(121):
        h.tick(5)
    h.command("reading", kwh=12369.6)
    cal = h.m.ws_payload(True)["calibration"]
    assert cal["factor"] == pytest.approx(1.2, abs=0.02)
    h.command("factor", value=cal["factor"])
    assert h.settings["energy_factor"] == cal["factor"] and h.m.book.factor == cal["factor"]
    with pytest.raises(ValueError):
        h.command("reading", kwh=5)


def test_saving_keeps_only_what_differs_from_the_detected_entities():
    """A row nobody touched must follow the detection (an entity renamed later)."""
    h = House()
    e = dict(h.m.cfg["entities"])
    e["outdoor"] = "sensor.mine"
    h.run(h.m.async_save({"entities": e}))
    assert h.settings["entities"] == {"outdoor": "sensor.mine"}


def test_the_panel_gets_everything_in_one_message():
    h = House(settings=ALLOW)
    h.tick()
    p = h.m.ws_payload(False)
    assert p["admin"] is False and p["status"]["state"]["label"] and p["roles"]["dhw"]["label"]
    assert p["detected"]["platform"] == "tech" and p["summary"]["today"]["el"] == 0
    assert p["features"]["auto"] is True
    import json
    json.dumps(p)


def test_a_command_still_on_its_way_is_taken_back_too():
    """The cloud shows the old value for a minute: switching the automatic work off then must not leave the new one behind."""
    h = House(settings=AUTO, obey=False)
    h.now = T0.replace(hour=23)
    h.tick()
    assert h.calls[-1][2] == {"entity_id": DHW, "value": 48.0} and h.states[DHW].state == "45.0"
    h.now += timedelta(minutes=1)
    h.command("mode", mode="off")
    assert h.calls[-1][2] == {"entity_id": DHW, "value": 45.0}


def test_hot_water_now_needs_the_water_heating_switched_on():
    h = House(settings=ALLOW)
    h.set("switch.tech_cwu", "off")
    h.tick()
    with pytest.raises(ValueError, match="wody"):
        h.command("dhw_now", on=True)


# ── wiring ──

def test_every_entity_has_a_name_in_both_languages():
    import json
    from pathlib import Path
    root = Path(hha.__file__).parent
    for name in ("strings.json", "translations/pl.json", "translations/en.json"):
        e = json.loads((root / name).read_text())["entity"]
        for d in hha.SENSORS:
            assert e["sensor"][d["key"]]["name"], (name, d["key"])
        assert set(e["sensor"]["heat_pump_state"]["state"]) == set(hha._STATES)
        assert e["binary_sensor"]["heat_pump_running"]["name"] and set(e["select"]["heat_pump_mode"]["state"]) == {"off", "auto"}


def test_every_state_of_the_pump_is_an_option_of_the_sensor():
    import re
    from pathlib import Path
    source = (Path(hha.__file__).parent / "heat_pump.py").read_text()
    assert set(re.findall(r'\bst\("(\w+)"', source)) <= set(hha._STATES)


def test_the_module_is_started_stopped_and_fed_by_the_platforms():
    from pathlib import Path
    root = Path(hha.__file__).parent
    init = (root / "__init__.py").read_text()
    assert "from .heat_pump_ha import async_start" in init and "from .heat_pump_ha import async_stop" in init
    for platform in ("sensor", "binary_sensor", "select"):
        assert f'_heat_pump_platform(hass, entry, "{platform}"' in (root / f"{platform}.py").read_text()
    assert '"heat_pump"' in (root / "ws_api.py").read_text()


def test_a_house_without_saved_cost_settings_is_priced_by_the_tariff_of_the_integration():
    """Nothing saved in "Energia i koszty": a home on G11, not a company on C13 (the default of that panel)."""
    h = House()
    entry = SimpleNamespace(data={"tariff": "g11"})
    h.m.hass.config_entries = SimpleNamespace(async_entries=lambda _domain: [entry])

    async def nothing_saved():
        return {"heat_pump": {}}

    h.m._read_settings = nothing_saved
    h.run(h.m.async_reload_settings(force=True))
    assert h.m.meter["tariff"] == "G11" and h.m.meter["site_kind"] == "home"
