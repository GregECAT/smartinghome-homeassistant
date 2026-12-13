"""The panel shows the installation's own weather station and forecast, or says there is no data.

Up to v1.121.0 the panel read the station and the AccuWeather sensors of the author's house by
name. Another station was "not detected"; without one the HEMS cards said "0 W/m²", "0,0 mm/h"
and lit "Nagłe zachmurzenie", and the wind tab said "Cisza, 0 W, poniżej progu startu".

Runs the real panel.js in node (skipped when node is not installed).
"""
import json
import re

import pytest
from test_panel_no_battery import SOURCE, _node

READINGS = {
    "temp": 12.34, "humidity": 81, "dewpoint": 9.1, "feels_like": 10.9, "wind_speed": 18, "wind_gust": 30.6,
    "wind_direction": 270, "rain_rate": 1.2, "daily_rain": 4.4, "solar_radiation": 431, "solar_lux": 54000,
    "uv_index": 3, "pressure": 1013.2,
}


def _house(readings=READINGS, *, mapped=True, weather="weather.bziki", accuweather=True, settings="{}"):
    """JS: a panel of a house whose sensor map comes from the backend (weather_sources.py)."""
    sensor_map = {f"local_{k}": f"sensor.gw2000a_{k}" if mapped else "" for k in READINGS}
    states = {f"sensor.gw2000a_{k}": {"state": str(v)} for k, v in readings.items()}
    if weather:
        sensor_map["weather_entity"] = weather
        states[weather] = {"state": "cloudy", "attributes": {
            "temperature": 7.6, "humidity": 66, "cloud_coverage": 90, "wind_speed": 11}}
    sensor_map["accuweather"] = {}
    if accuweather:
        sensor_map["accuweather"] = {"realfeel": "sensor.bziki_realfeel", "days": [
            {k: f"sensor.bziki_{k}_{i}" for k in ("sun", "uv", "realfeel_max", "condition", "wind")} for i in range(5)]}
        states["sensor.bziki_realfeel"] = {"state": "5.1"}
        for i in range(5):
            for k, v in (("sun", 2 + i), ("uv", i), ("realfeel_max", 10 + i), ("condition", "Deszcz"), ("wind", 14.8)):
                states[f"sensor.bziki_{k}_{i}"] = {"state": str(v)}
    states["sensor.x_sensor_map"] = {"state": "configured", "attributes": sensor_map}
    return f"""
      const els = {{}};
      const el = id => (els[id] = els[id] || {{ style: {{}}, attrs: {{}}, setAttribute(k, v) {{ this.attrs[k] = v; }},
        classList: {{ add() {{}}, remove() {{}}, toggle() {{}}, contains: () => false }}, querySelectorAll: () => [] }});
      const p = make(Object.assign({{ ecowitt_enabled: true }}, {settings}), {{ battery_soc: 55 }});
      p.shadowRoot = {{ getElementById: el, querySelector: () => null, querySelectorAll: () => [] }};
      p._hass = {{ states: {json.dumps(states)} }};
      p._windDataLoaded = true;
      p._windTurbineDefaults = {{ power_kw: 3, rotor_diameter: 3.2, cut_in: 3, rated_speed: 12, investment: 25000,
        price_kwh: 0, sensor_height: 8, hub_height: 8, count: 1 }};
    """


OFF = dict.fromkeys(READINGS, "unavailable")
HOUSES = {"no station": {"readings": {}, "mapped": False}, "station off": {"readings": OFF}}


def _text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html)).strip()


# ── the station ──


def test_station_card_shows_the_stations_readings():
    html, sidebar = _node(_house() + "p._updateEcowittCard(); return [els['ecowitt-body'].innerHTML, p.texts];")
    card = _text(html)
    for reading in ("12.3°C", "Odczuwalna: 10.9°C", "81%", "Punkt rosy: 9.1°C", "18.0 km/h", "Porywy: 30.6 km/h",
                    "270° W", "1.2 mm/h", "Dziennie: 4.4 mm", "431 W/m²", "UV 3 (umiarkowany)", "1013.2 hPa"):
        assert reading in card, reading
    assert sidebar["pv-eco-solar"] == "431 W/m²" and sidebar["pv-eco-temp"] == "12.3°C"


@pytest.mark.parametrize("house", HOUSES.values(), ids=HOUSES)
def test_station_card_has_no_numbers_without_readings(house):
    html, sidebar = _node(_house(**house) + "p._updateEcowittCard(); return [els['ecowitt-body'].innerHTML, p.texts];")
    assert not re.search(r"\d", _text(html)) and "NaN" not in html
    assert set(sidebar.values()) == {"—"}


@pytest.mark.parametrize("house, expected", [
    ({}, "Wykryto stację"),
    ({"readings": {**OFF, "temp": 3, "humidity": 80}}, "Częściowo wykryto"),
    (HOUSES["station off"], "nie przesyła danych"),
    (HOUSES["no station"], "Mapowanie sensorów"),
])
def test_detection_says_what_is_wrong(house, expected):
    status = _node(_house(**house) + "p._detectEcowittSensors(); return els['ecowitt-detect-status'].innerHTML;")
    assert expected in status


# ── HEMS cards ──

_NOON = """vm.runInContext(`{ const D = Date; Date = class extends D {
  constructor(...a) { if (a.length) super(...a); else super(2026, 6, 13, 12, 0); } }; }`, ctx);"""
_HEMS = _NOON + """
  p._activeTab = 'hems';
  ['_renderArbStatus', '_renderBoilerSurplus', '_renderPeakGuard', '_renderLoads'].forEach(f => { if (p[f]) p[f] = () => {}; });
  p._rceN = () => null; p._fm = () => '0'; p._shN = () => 5;
  p._updateHEMSArbitrage();
  return [p.texts, els['hac-pp-cloud-st'].textContent, els['hac-pp-rain-st'].textContent];
"""
_HEMS_READINGS = ("hac-p10-rad", "hac-p18-rad", "hac-pc-rad", "hac-p10-uv", "hac-pr-rain")


def test_hems_cards_show_the_stations_readings():
    """At noon, with the battery at 55 %."""
    texts, cloud, rain = _node(_house() + _HEMS)
    assert [texts[k] for k in _HEMS_READINGS] == ["431 W/m²", "431 W/m²", "431 W/m²", "3.0", "1.2 mm/h"]
    assert "IDLE" in cloud and "AKTYWNE" in rain
    texts, cloud, rain = _node(_house({**READINGS, "solar_radiation": 0, "rain_rate": 0}) + _HEMS)
    assert texts["hac-pc-rad"] == "0 W/m²" and texts["hac-pr-rain"] == "0.0 mm/h"  # measured, not missing
    assert "AKTYWNE" in cloud and "IDLE" in rain


@pytest.mark.parametrize("house", HOUSES.values(), ids=HOUSES)
def test_hems_cards_say_there_is_no_data(house):
    texts, cloud, rain = _node(_house(**house) + _HEMS)
    assert {texts[k] for k in _HEMS_READINGS} == {"brak danych"}
    assert "IDLE" in cloud and "IDLE" in rain


# ── wind ──


def test_wind_tab_shows_the_stations_wind():
    texts, status = _node(_house() + "p._updateWindTab(); return [p.texts, els['wind-turbine-status'].textContent];")
    assert texts["wind-speed-val"] == "18.0" and texts["wind-gust-val"] == "30.6" and texts["wind-dir-val"] == "270° W"
    assert texts["wind-beaufort-scale"] == "3 Bft"
    assert re.fullmatch(r"\d+ W", texts["wind-instant-power"]) and texts["wind-instant-power"] != "0 W"
    assert "Produkcja częściowa" in status


@pytest.mark.parametrize("house", HOUSES.values(), ids=HOUSES)
def test_wind_tab_does_not_report_a_calm(house):
    texts, status, bar = _node(_house(**house) + """p._windToday = {hours: 0, avg_wind_kmh: 0, est_kwh: 0, est_revenue: 0, productive_hours: 0};
      p._updateWindTab(); return [p.texts, els['wind-turbine-status'].textContent, els['wind-power-bar-fill'].style.width];""")
    assert not [t for t in texts.values() if re.search(r"\d", t)], texts
    assert "Cisza" not in texts["wind-beaufort-name"]
    assert "Brak danych" in status and bar == "0%"


def test_wind_history_is_asked_only_for_the_stations_anemometer():
    script = """const asked = []; p._hass.callWS = async q => { asked.push(...q.statistic_ids); return {}; };
      p._fetchWindHistoricalStats(); return asked;"""
    assert _node(_house() + script) == ["sensor.gw2000a_wind_speed"]
    assert _node(_house(**HOUSES["no station"]) + script) == []


# ── the forecast ──


def test_overview_prefers_the_station_to_the_forecast():
    show = "p._renderOverviewWeather(); return [p.texts['v-weather'], p.texts['v-clouds']];"
    assert _node(_house() + show) == ["12°C", "81%"]
    for house in HOUSES.values():
        assert _node(_house(**house) + show) == ["8°C", "90%"]
    assert _node(_house(settings="{ecowitt_enabled: false}") + show) == ["8°C", "90%"]
    assert _node(_house(**HOUSES["no station"], weather=None) + show) == ["", "—%"]


def test_overview_label_follows_the_value():
    label = """const label = {}; p.shadowRoot.querySelector = () => ({ closest: () => ({ querySelector: () => label }) });
      const seen = []; p._renderOverviewWeather(); seen.push(label.textContent);
      p._settings.ecowitt_enabled = false; p._renderOverviewWeather(); seen.push(label.textContent); return seen;"""
    assert _node(_house() + label) == ["💧 Wilgotność", "☁️ Zachmurzenie"]


# ── one thermometer outside: the heat pump's, or any other that the user has mapped ──
_ONE = """
      const map = p._hass.states['sensor.x_sensor_map'].attributes;
      const label = { textContent: '' };
      p.shadowRoot.querySelector = () => ({ closest: () => ({ querySelector: () => label }) });
      const see = () => { p._renderOverviewWeather(); p._renderEnergyWeather();
        return [p.texts['v-weather'], p.texts['v-clouds'], label.textContent, p.texts['v-energy-temp']]; };
"""
FORECAST = ["8°C", "90%", "☁️ Zachmurzenie", "7.6°C"]


def test_the_thermometer_of_the_heat_pump_replaces_the_forecasts_temperature():
    house = _house({}, mapped=False, settings="{ecowitt_enabled: false}") + _ONE
    assert _node(house + "return [see(), (p._hp = {outdoor_c: -0.5}, see()), (p._hp = {outdoor_c: null}, see())];") == [
        FORECAST, ["-0.5°C", "90%", "☁️ Zachmurzenie", "-0.5°C"], FORECAST]


def test_a_single_mapped_thermometer_is_shown_without_pretending_to_be_a_station():
    house = _house({"temp": 0.2}, mapped=False, settings="{ecowitt_enabled: false}") + _ONE + """
      map.local_temp = 'sensor.gw2000a_temp'; p._hp = {outdoor_c: 5};"""
    assert _node(house + "return [see(), p._oneThermometer()];") == [["0.2°C", "90%", "☁️ Zachmurzenie", "0.2°C"], True]
    assert _node(_house() + _ONE + "return p._oneThermometer();") is False


def test_a_station_still_wins_over_the_heat_pump():
    out = _node(_house() + _ONE + "p._hp = {outdoor_c: 5}; return see();")
    assert out[:3] == ["12°C", "81%", "💧 Wilgotność"]


def test_energy_tab_shows_the_houses_forecast():
    texts = _node(_house() + "p._renderEnergyWeather(); return p.texts;")
    assert texts == {
        "v-energy-temp": "7.6°C", "v-energy-clouds": "90%", "v-energy-condition": "cloudy",
        "v-energy-wind": "14.8 km/h (4.1 m/s)", "v-energy-realfeel": "5.1°C", "v-energy-sunhours": "2 h", "v-energy-uv": "0"}


def test_energy_tab_without_accuweather_or_any_forecast():
    texts = _node(_house(accuweather=False) + "p._renderEnergyWeather(); return p.texts;")
    assert texts["v-energy-wind"] == "11 km/h (3.1 m/s)" and texts["v-energy-realfeel"] == "—°C"
    texts = _node(_house(accuweather=False, weather=None) + "p._renderEnergyWeather(); return p.texts;")
    assert texts == {"v-energy-wind": "—", "v-energy-realfeel": "—°C", "v-energy-sunhours": "— h", "v-energy-uv": "—"}


def test_autopilot_context_shows_the_houses_forecast():
    show = """p._shN = () => null; p._rceN = () => null; p._getTariffInfo = () => ({});
      p._updateAutopilotContext(); return [els['ap-ctx-temp'].textContent, els['ap-ctx-clouds'].textContent];"""
    assert _node(_house(**HOUSES["no station"]) + show) == ["7.6°C", "90%"]
    assert _node(_house() + show) == ["12.3°C", "90%"]      # the thermometer at the house wins, as in the AI prompt


def test_forecast_strip_uses_the_houses_accuweather():
    script = """const asked = []; p._hass.connection = { subscribeMessage: (_cb, q) => { asked.push(q.entity_id); return new Promise(() => {}); } };
      p._renderWeatherForecast(); return [els['weather-forecast-strip'].innerHTML, asked];"""
    html, asked = _node(_house() + script)
    cards = _text(html)
    assert asked == ["weather.bziki"]
    assert cards.count("Deszcz") == 5 and "2h" in cards and "6h" in cards and "14°" in cards
    html, asked = _node(_house(accuweather=False, weather=None) + script)
    assert "Brak danych AccuWeather" in html and asked == []


# ── status of the integrations ──


@pytest.mark.parametrize("house, expected", [
    ({}, "✅ 431 W/m²"), (HOUSES["station off"], "⚠️ Brak danych"), (HOUSES["no station"], "⚠️ Brak sensora"),
])
def test_integration_status_of_the_station(house, expected):
    out = _node(_house(**house) + "p._updateIntegrationStatus(); const e = els['fc-integ-ecowitt']; return e.innerHTML || e.textContent;")
    assert out == expected


def test_panel_names_no_model_of_a_station():
    assert "WH90" not in SOURCE
