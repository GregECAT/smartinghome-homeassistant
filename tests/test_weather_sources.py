"""Weather comes from the installation's own station and forecast (2026-12-13).

Until v1.121.0 the panel, the Ecowitt step of the options and the wind calendar named the
station of the author's house (number 9747): another customer's working station was "not
detected", and one who had no station saw 0 W/m² and 0 mm/h as if they had been measured.
The weather forecast was read from that house's entities, too.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import re
import sys
import types
from pathlib import Path

import pytest
from ha_stub_import import load
from weather_house import (
    AUTHORS_HOUSE, AUTHORS_MAP, DEAD, READINGS, accuweather, core_ecowitt, entry, gateway, house, leftovers, station,
)

PKG = "smartinghome_weather"
ws = load(PKG, "weather_sources")[0]
co, const, cf, wc, cron = load(PKG, "coordinator", "const", "config_flow", "wind_calendar", "cron_scheduler")
COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "smartinghome"
LOCAL = [k for k in const.SENSOR_MAP_KEYS if k.startswith("local_")]
NOTHING = dict.fromkeys(LOCAL, "")


@pytest.fixture(autouse=True)
def _home_assistant(monkeypatch):
    monkeypatch.setattr(ws, "er", types.SimpleNamespace(async_get=lambda hass: hass.registry))
    monkeypatch.setattr(ws, "slugify", lambda text: re.sub(r"\W+", "_", text.lower()))


def _read(hass, saved=None):
    """The station's part of the sensor map after the update has started in this house."""
    entry_data = {const.CONF_SENSOR_MAP: saved} if saved is not None else {}
    entry_data = ws.migrate(hass, entry_data) or entry_data
    resolved = co.build_sensor_map(hass, entry_data)
    return {k: resolved[k] for k in LOCAL}


def _of(number):
    return {**{key: f"sensor.ecowitt_{name}_{number}" for key, (_id, name) in READINGS.items()},
            "local_pressure": "sensor.ecowitt_pressure_relative"}


# ── the author's house ──


@pytest.mark.parametrize("provided", [lambda e: True, lambda e: not e.endswith("9747"), lambda e: False],
                         ids=["station on", "station off", "Home Assistant starting"])
def test_the_authors_house_reads_the_same_station_after_the_update(provided):
    before = {k: e for k, e in AUTHORS_MAP.items() if k != "local_feels_like"}
    after = _read(house(AUTHORS_HOUSE, provided=provided), AUTHORS_MAP)
    assert {k: after[k] for k in before} == before
    # this one had pointed at an entity that is gone; the station does measure it
    assert after["local_feels_like"] == "sensor.ecowitt_feels_like_temp_9747"


def test_the_authors_house_without_a_saved_map_still_finds_the_station():
    assert _read(house(AUTHORS_HOUSE)) == _of("9747")
    assert _read(house(AUTHORS_HOUSE, provided=lambda e: e.endswith("_relative"))) == _of("9747")


def test_an_entity_the_author_does_have_stays_in_the_map():
    old_release = [*AUTHORS_HOUSE, entry(AUTHORS_MAP["local_feels_like"], "ecowitt_local_9747_old", "ecowitt_local")]
    hass = house(old_release)
    assert ws.migrate(hass, {const.CONF_SENSOR_MAP: AUTHORS_MAP}) is None
    assert _read(hass, AUTHORS_MAP) == AUTHORS_MAP


def test_the_authors_map_is_kept_before_the_stations_integration_has_started():
    """Only the registry knows the sensors then — or only the state machine, for sensors outside it."""
    starting = house(AUTHORS_HOUSE)
    starting.states.values.clear()
    unregistered = house(states=dict.fromkeys(AUTHORS_MAP.values(), "1"))
    for hass, gone in ((starting, {"local_feels_like"}), (unregistered, set())):
        after = ws.migrate(hass, {const.CONF_SENSOR_MAP: AUTHORS_MAP}) or {const.CONF_SENSOR_MAP: AUTHORS_MAP}
        assert after[const.CONF_SENSOR_MAP] == {k: e for k, e in AUTHORS_MAP.items() if k not in gone}


# ── other houses ──


def test_a_station_with_another_number_is_found():
    assert _read(house(station("4E1F"))) == _of("4E1F")


def test_the_authors_numbers_saved_by_the_options_are_forgotten():
    """Settings → Configure → "Enable Ecowitt" wrote them into every customer's configuration."""
    assert _read(house(station("4E1F")), AUTHORS_MAP) == _of("4E1F")
    assert _read(house(), AUTHORS_MAP) == NOTHING


def test_the_migration_leaves_the_rest_of_the_configuration_alone():
    saved = {**AUTHORS_MAP, "pv_power": "sensor.inverter_pv", "local_temp": "sensor.my_thermometer"}
    data = {const.CONF_SENSOR_MAP: saved, "ecowitt_enabled": True}
    after = ws.migrate(house(), data)
    assert after == {const.CONF_SENSOR_MAP: {"pv_power": "sensor.inverter_pv", "local_temp": "sensor.my_thermometer"},
                     "ecowitt_enabled": True}
    assert saved["local_humidity"] and ws.migrate(house(), after) is None
    assert ws.migrate(house(), {}) is None


def test_home_assistants_own_ecowitt_integration_is_found():
    after = _read(house(core_ecowitt()))
    assert after == {
        "local_temp": "sensor.gw2000a_outdoor_temperature", "local_humidity": "sensor.gw2000a_humidity",
        "local_dewpoint": "sensor.gw2000a_dewpoint", "local_feels_like": "sensor.gw2000a_feels_like_temperature",
        "local_wind_speed": "sensor.gw2000a_wind_speed", "local_wind_gust": "sensor.gw2000a_wind_gust",
        "local_wind_direction": "sensor.gw2000a_wind_direction", "local_rain_rate": "sensor.gw2000a_rain_rate_piezo",
        "local_daily_rain": "sensor.gw2000a_daily_rain_piezo", "local_uv_index": "sensor.gw2000a_uv_index",
        "local_solar_radiation": "sensor.gw2000a_solar_radiation", "local_solar_lux": "sensor.gw2000a_solar_lux",
        "local_pressure": "sensor.gw2000a_relative_pressure",
    }


def test_renamed_entities_are_found_by_their_unique_id():
    renamed = station("4E1F")
    for e in renamed:
        e.entity_id = e.entity_id.replace("sensor.ecowitt_", "sensor.ogrod_")
    assert _read(house(renamed))["local_wind_speed"] == "sensor.ogrod_wind_speed_4E1F"


def test_readings_of_one_station_stay_together():
    """Two stations: the working one wins as a whole, whatever the names sort like."""
    both = [*station("0AAA")[:-4], *station("4E1F")]
    assert _read(house(both, provided=lambda e: not e.endswith("0AAA"))) == _of("4E1F")


def test_a_disabled_sensor_is_not_used():
    sensors = station("4E1F")
    next(e for e in sensors if "wind_speed" in e.entity_id).disabled_by = "user"
    assert _read(house(sensors))["local_wind_speed"] == ""


def test_the_users_own_choice_wins():
    after = _read(house(station("4E1F")), {"local_temp": "sensor.netatmo_temperature"})
    assert after == {**_of("4E1F"), "local_temp": "sensor.netatmo_temperature"}


def test_ecowitt_sensors_from_outside_the_integrations_are_still_found():
    """ecowitt2mqtt and templates: no registry entry of an Ecowitt integration."""
    hass = house(states={"sensor.ecowitt_solar_radiation_mqtt": 412, "sensor.ecowitt_max_daily_wind_speed": 30})
    assert _read(hass) == {**NOTHING, "local_solar_radiation": "sensor.ecowitt_solar_radiation_mqtt"}


def test_a_gateway_alone_is_not_an_outdoor_station():
    assert _read(house(gateway())) == {**NOTHING, "local_pressure": "sensor.ecowitt_pressure_relative"}
    assert _read(house(leftovers(), provided=lambda e: False))["local_temp"] == "sensor.ecowitt_outdoor_temp_ch02"


# ── without a station nothing is measured ──


def test_without_a_station_there_are_no_readings():
    hass = house(accuweather())
    assert _read(hass) == NOTHING
    c = co.SmartingHomeCoordinator.__new__(co.SmartingHomeCoordinator)
    c.hass, c._sensor_map = hass, co.build_sensor_map(hass, {})
    assert {v for k, v in c._read_ecowitt_sensors().items() if k != "ecowitt_enabled"} == {None}


def test_enabling_ecowitt_in_the_options_names_no_entities():
    data = {const.CONF_SENSOR_MAP: {"pv_power": "sensor.inverter_pv"}}
    flow = cf.SmartingHomeOptionsFlow(types.SimpleNamespace(data=data))
    saved = {}
    flow.hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(
        async_update_entry=lambda _entry, data: saved.update(data)))
    flow.async_create_entry = lambda **kw: kw
    asyncio.run(flow.async_step_ecowitt({const.CONF_ECOWITT_ENABLED: True}))
    assert saved == {**data, const.CONF_ECOWITT_ENABLED: True}


@pytest.fixture
def calendar(monkeypatch):
    for name in ("homeassistant", "homeassistant.helpers", "homeassistant.helpers.storage"):
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(Store=lambda *_args: None))
    tasks = []
    hass = types.SimpleNamespace(states=house().states, async_create_task=lambda t: (tasks.append(t.__name__), t.close()))
    calendar = wc.WindCalendar(hass)
    calendar.tasks = tasks
    return calendar


def test_wind_calendar_without_an_anemometer_asks_the_recorder_for_nothing(calendar):
    async def _recorder(*_period):
        calendar.tasks.append("recorder")
        return {}, {}

    calendar._hourly_stats = _recorder
    assert asyncio.run(calendar.bootstrap_from_recorder()) == 0
    calendar.accumulate_sample(None, None)
    assert calendar.tasks == []


def test_wind_calendar_reads_the_stations_anemometer(calendar):
    calendar.set_sources("sensor.ecowitt_wind_speed_4E1F", "")
    calendar.accumulate_sample(12.0, None)
    assert calendar._entity == "sensor.ecowitt_wind_speed_4E1F" and calendar.tasks == ["_refresh_today"]


# ── the weather forecast ──

MET = entry("weather.forecast_dom", "home", "met")


@pytest.mark.parametrize("registry, location, expected", [
    (AUTHORS_HOUSE, "Dom", "weather.dom"),
    ([MET], "Dom", "weather.forecast_dom"),
    ([*accuweather(), MET], "Dom", "weather.dom"),
    (accuweather("bziki"), "Bziki", "weather.bziki"),
    (accuweather("krakow"), "Dom", "weather.krakow"),
    ([entry("weather.zachod", "1", "met"), entry("weather.home", "2", "met")], "Dom", "weather.home"),
    ([], "Dom", None),
])
def test_the_forecast_is_the_houses_own(registry, location, expected):
    assert ws.forecast_entity(house(registry, location=location)) == expected


def test_a_forecast_that_does_not_answer_is_replaced_by_one_that_does():
    registry = [*accuweather(), MET]
    assert ws.forecast_entity(house(registry, {"weather.dom": "unavailable"})) == "weather.forecast_dom"
    assert ws.forecast_entity(house(registry, {"weather.dom": DEAD, "weather.forecast_dom": DEAD})) == "weather.dom"


def test_accuweather_of_the_authors_house():
    found = ws.accuweather_sensors(house(AUTHORS_HOUSE))
    assert found["realfeel"] == "sensor.dom_temperatura_realfeel"
    assert [d["sun"] for d in found["days"]] == [f"sensor.dom_godziny_sloneczne_dzien_{i}" for i in range(5)]
    assert found["days"][0] == {
        "sun": "sensor.dom_godziny_sloneczne_dzien_0", "uv": "sensor.dom_indeks_uv_dzien_0",
        "realfeel_max": "sensor.dom_maksymalna_temperatura_realfeel_dzien_0",
        "wind": "sensor.dom_predkosc_wiatru_dzien_0",
        "condition": "sensor.dom_warunki_pogodowe_noc_0",  # the day: see weather_house.ACCU_DAY
    }


def test_accuweather_of_the_place_that_the_forecast_shows():
    """Two places at AccuWeather: the sensors come from the same one as the weather entity."""
    hass = house([*accuweather("biuro", "111"), *accuweather("dom", "999")])
    assert ws.accuweather_sensors(hass)["realfeel"] == "sensor.dom_temperatura_realfeel"
    assert ws.accuweather_sensors(house([MET])) == {}
    # the forecast is Met.no's, AccuWeather still says how many hours of sun there will be
    assert ws.accuweather_sensors(house([*accuweather("krakow"), MET]))["realfeel"] == "sensor.krakow_temperatura_realfeel"
    assert ws.accuweather_sensors(house([*accuweather("krakow", "1"), *accuweather("biuro", "2"), MET])) == {}


def _ai(hass):
    scheduler = cron.AICronScheduler.__new__(cron.AICronScheduler)
    scheduler.hass = hass
    return scheduler._map_data({})


def test_ai_jobs_get_the_houses_weather():
    weather = ("snowy", {"temperature": -1, "cloud_coverage": 97})
    for place, location in (("dom", "Dom"), ("bziki", "Bziki")):
        data = _ai(house(accuweather(place), {
            f"weather.{place}": weather, f"sensor.{place}_temperatura_realfeel": -4.8,
            f"sensor.{place}_godziny_sloneczne_dzien_0": 1.2, f"sensor.{place}_indeks_uv_dzien_0": 0,
        }, location))
        assert {k: data[k] for k in ("weather_temp", "weather_clouds", "weather_condition", "weather_realfeel",
                                     "sun_hours_today", "uv_index")} == {
            "weather_temp": -1, "weather_clouds": 97, "weather_condition": "snowy", "weather_realfeel": "-4.8",
            "sun_hours_today": "1.2", "uv_index": "0"}
    assert "weather_temp" not in _ai(house())


# ── nothing of the author's house in the product ──

_AUTHORS = re.compile(r"9747|feels_like_temp_ch3|\bweather\.(?:forecast_)?dom\b|\bsensor\.dom_")


def test_the_authors_entities_are_only_in_the_migration():
    files = [p for p in COMPONENT.rglob("*") if p.suffix in {".py", ".js", ".json", ".yaml", ".html"}]
    found = {p.name: set(_AUTHORS.findall(p.read_text(encoding="utf-8"))) for p in files}
    assert {name: what for name, what in found.items() if what} == {
        "weather_sources.py": {"9747", "feels_like_temp_ch3"}}


def test_documentation_names_no_ones_station():
    root = COMPONENT.parents[1]
    for path in [*root.glob("*.md"), *(root / "docs").rglob("*.md")]:
        assert not _AUTHORS.findall(path.read_text(encoding="utf-8")), path.name


@pytest.mark.parametrize("language", ["pl", "en"])
def test_the_station_can_be_chosen_by_name_in_the_options(language):
    """Settings → Configure → Sensors: the fields of the station showed as "local_temp"."""
    import json

    texts = json.loads((COMPONENT / "translations" / f"{language}.json").read_text(encoding="utf-8"))
    assert set(LOCAL) <= set(texts["options"]["step"]["sensors"]["data"])
