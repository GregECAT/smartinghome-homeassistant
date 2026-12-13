"""Houses with and without a weather station, for the tests of weather_sources.py.

The author's house is the entity registry read on 2026-12-13: the WS90 station 9747 with its
gateway, where the integration had also left a second set of the same readings.
"""
from __future__ import annotations

import types

# reading → (key of the Ecowitt Local integration, name in its entity_id)
READINGS = {
    "local_temp": ("0x02", "outdoor_temp"),
    "local_humidity": ("0x07", "outdoor_humidity"),
    "local_dewpoint": ("0x03", "dewpoint"),
    "local_feels_like": ("3", "feels_like_temp"),
    "local_wind_speed": ("0x0B", "wind_speed"),
    "local_wind_gust": ("0x0C", "wind_gust"),
    "local_wind_direction": ("0x0A", "wind_direction"),
    "local_rain_rate": ("0x0E", "rain_rate"),
    "local_daily_rain": ("0x10", "daily_rain"),
    "local_solar_radiation": ("0x15", "solar_radiation"),
    "local_solar_lux": ("solar_lux", "solar_lux"),
    "local_uv_index": ("0x17", "uv_index"),
}
_NOT_USED = {"max_daily_gust": "0x19", "wind_direction_avg": "0x6D", "rain_event": "0x0D", "vpd": "5",
             "hourly_rain": "0x7D", "24h_rain": "0x7C", "battery": "wh90batt"}
_LEFTOVERS = {
    "outdoor_temp_ch02": "0x02", "outdoor_humidity_ch07": "0x07", "dewpoint_ch03": "0x03",
    "wind_speed_0x0b": "0x0B", "wind_gust_0x0c": "0x0C", "max_daily_gust_ch19": "0x19",
    "solar_radiation_ch15": "0x15", "solar_lux_solar_lux": "solar_lux", "uv_index_ch17": "0x17",
    "wind_direction_0x0a": "0x0A", "wind_direction_avg_0x6d": "0x6D", "rain_rate_0x0e": "0x0E",
    "daily_rain_ch10": "0x10",
}
_GATEWAY = "01HZZZZZZZZZZZZZZZZZZZZZZZ"  # config entry id


def entry(entity_id, unique_id, platform, device="", disabled=None):
    return types.SimpleNamespace(entity_id=entity_id, unique_id=unique_id, platform=platform,
                                 device_id=device, disabled_by=disabled)


def station(number, platform="ecowitt_local"):
    """A WS90 station and its gateway, as the Ecowitt Local integration registers them."""
    own = {name: key for key, name in READINGS.values()} | _NOT_USED
    return [entry(f"sensor.ecowitt_{name}_{number}", f"{platform}_{number}_{key}", platform, f"ws90-{number}")
            for name, key in own.items()] + gateway()


def gateway():
    return [entry(f"sensor.ecowitt_{name}", f"ecowitt_local_{_GATEWAY}_{key}", "ecowitt_local", "gateway")
            for name, key in (("temperature_indoor", "tempinf"), ("humidity_humidityin", "humidityin"),
                              ("pressure_absolute", "baromabsin"), ("pressure_relative", "baromrelin"))]


def leftovers():
    """The second, dead set of readings on the gateway's device."""
    return [entry(f"sensor.ecowitt_{name}", f"ecowitt_local_{_GATEWAY}_{key}", "ecowitt_local", "gateway")
            for name, key in _LEFTOVERS.items()]


def core_ecowitt(model="gw2000a", key="A1B2C3"):
    """The same station in Home Assistant's own Ecowitt integration (metric units)."""
    names = {
        "outdoor_temperature": "tempc", "indoor_temperature": "tempinc", "humidity": "humidity",
        "indoor_humidity": "humidityin", "dewpoint": "dewpointc", "indoor_dewpoint": "dewpointinc",
        "feels_like_temperature": "tempfeelsc", "wind_speed": "windspeedkmh", "wind_gust": "windgustkmh",
        "max_daily_gust": "maxdailygustkmh", "wind_direction": "winddir", "rain_rate_piezo": "rrain_piezomm",
        "daily_rain_piezo": "drain_piezomm", "solar_radiation": "solarradiation", "solar_lux": "solarradiation_lux",
        "uv_index": "uv", "relative_pressure": "baromrelhpa", "absolute_pressure": "baromabshpa",
    }
    return [entry(f"sensor.{model}_{name}", f"{key}-{sensor}", "ecowitt", model) for name, sensor in names.items()]


ACCU = {"realfeel": ("temperatura_realfeel", "realfeeltemperature")}
ACCU_DAY = {  # reading → (entity_id on the author's house, AccuWeather's key)
    "sun": ("godziny_sloneczne_dzien", "hoursofsun"), "uv": ("indeks_uv_dzien", "uvindex"),
    "realfeel_max": ("maksymalna_temperatura_realfeel_dzien", "realfeeltemperaturemax"),
    "wind": ("predkosc_wiatru_dzien", "windday"),
    # The Polish translation of Home Assistant has the two conditions the wrong way round
    "condition": ("warunki_pogodowe_noc", "longphraseday"),
}


def accuweather(place="dom", location="274663", day_names=ACCU_DAY):
    out = [entry(f"weather.{place}", location, "accuweather", place),
           entry(f"sensor.{place}_{ACCU['realfeel'][0]}", f"{location}-{ACCU['realfeel'][1]}", "accuweather", place)]
    for name, key in [*day_names.values(), ("warunki_pogodowe_dzien", "longphrasenight")]:
        out += [entry(f"sensor.{place}_{name}_{i}", f"{location}-{key}-{i}", "accuweather", place) for i in range(5)]
    return out


# What the sensor map of the author's house said on v1.120.3 (read from the live system) …
AUTHORS_MAP = {
    "local_temp": "sensor.ecowitt_outdoor_temp_9747",
    "local_humidity": "sensor.ecowitt_outdoor_humidity_9747",
    "local_dewpoint": "sensor.ecowitt_dewpoint_9747",
    "local_wind_speed": "sensor.ecowitt_wind_speed_9747",
    "local_wind_gust": "sensor.ecowitt_wind_gust_9747",
    "local_wind_direction": "sensor.ecowitt_wind_direction_9747",
    "local_rain_rate": "sensor.ecowitt_rain_rate_9747",
    "local_daily_rain": "sensor.ecowitt_daily_rain_9747",
    "local_solar_radiation": "sensor.ecowitt_solar_radiation_9747",
    "local_solar_lux": "sensor.ecowitt_solar_lux_9747",
    "local_uv_index": "sensor.ecowitt_uv_index_9747",
    "local_pressure": "sensor.ecowitt_pressure_relative",
    # … and an entity that a newer Ecowitt Local had renamed: the panel showed "—" since 8 Nov
    "local_feels_like": "sensor.ecowitt_feels_like_temp_ch3",
}
AUTHORS_HOUSE = [*leftovers(), *station("9747"), *accuweather()]


class States:
    def __init__(self, values):
        self.values = values

    def get(self, entity_id):
        value = self.values.get(entity_id)
        if value is None:
            return None
        state, attributes = value if isinstance(value, tuple) else (value, {})
        return types.SimpleNamespace(entity_id=entity_id, state=str(state), attributes=attributes)

    def async_entity_ids(self, domain):
        return [e for e in self.values if e.startswith(f"{domain}.")]


DEAD = ("unavailable", {"restored": True})  # in the registry, not provided by its integration


def house(registry=(), states=None, location="Dom", provided=lambda e: True):
    """hass of a house: every registered entity has a state, as Home Assistant arranges it."""
    values = {e.entity_id: ("1", {}) if provided(e.entity_id) else DEAD for e in registry if not e.disabled_by}
    by_id = {e.entity_id: e for e in registry}
    return types.SimpleNamespace(
        states=States({**values, **(states or {})}),
        config=types.SimpleNamespace(location_name=location),
        registry=types.SimpleNamespace(entities=by_id, async_get=by_id.get),
    )
