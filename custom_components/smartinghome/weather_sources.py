# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Where the weather readings of this installation come from.

  the station    the sensors of the Ecowitt integrations (Home Assistant's own "ecowitt" and
                 "ecowitt_local"), found in the entity registry by what they measure — their
                 names carry the number of one particular station or the model of the gateway
  the forecast   the weather entity of this house; AccuWeather's daily sensors of that place

A reading without a sensor is missing: "" in the sensor map, None in the data — never 0.

Until v1.121.0 the code named the station and the forecast of the author's house. The options
("Enable Ecowitt") also saved those names in the customers' configuration; migrate() removes
the ones that the installation does not have, and the station found here takes their place.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from .const import CONF_SENSOR_MAP

_LOGGER = logging.getLogger(__name__)

# sensor map key → the station's keys in the unique_ids (ecowitt in metric units, ecowitt_local)
_STATION_KEYS: dict[str, tuple[str, ...]] = {
    "local_temp": ("tempc", "0x02"),
    "local_humidity": ("humidity", "0x07"),
    "local_dewpoint": ("dewpointc", "0x03"),
    "local_feels_like": ("tempfeelsc", "3"),
    "local_wind_speed": ("windspeedkmh", "0x0b"),
    "local_wind_gust": ("windgustkmh", "0x0c"),
    "local_wind_direction": ("winddir", "0x0a"),
    "local_rain_rate": ("rrain_piezomm", "rainratemm", "0x0e"),
    "local_daily_rain": ("drain_piezomm", "dailyrainmm", "0x10"),
    "local_solar_radiation": ("solarradiation", "0x15"),
    "local_solar_lux": ("solarradiation_lux", "solar_lux"),
    "local_uv_index": ("uv", "0x17"),
    "local_pressure": ("baromrelhpa", "baromrelin"),
}
_INDOOR = {"local_pressure"}  # measured by the gateway, which also outlives a dead station

# The same readings by name: sensors that come from outside those integrations (MQTT, templates)
_STATION_NAMES: dict[str, str] = {
    "local_temp": r"outdoor_temp(erature)?(_\w+)?$",
    "local_humidity": r"outdoor_humidity(_\w+)?$",
    "local_dewpoint": r"dew_?point(_\w+)?$",
    "local_wind_speed": r"(?<!max_daily_)wind_speed(_\w+)?$",
    "local_wind_gust": r"(?<!max_daily_)wind_gust(_\w+)?$",
    "local_wind_direction": r"wind_direction(_\w+)?$",
    "local_rain_rate": r"rain_rate(_\w+)?$",
    "local_daily_rain": r"daily_rain(_\w+)?$",
    "local_solar_radiation": r"solar_radiation(_\w+)?$",
    "local_solar_lux": r"solar_lux(_\w+)?$",
    "local_uv_index": r"uv_index(_\w+)?$",
    "local_pressure": r"pressure_relative(_\w+)?$",
    "local_feels_like": r"feels_like_temp(_\w+)?$",
}

# Entities of the author's house that the options of v1.121.0 and older saved for everyone
_SAVED_FOR_EVERYONE: dict[str, str] = {
    "local_temp": "sensor.ecowitt_outdoor_temp_9747",
    "local_humidity": "sensor.ecowitt_outdoor_humidity_9747",
    "local_dewpoint": "sensor.ecowitt_dewpoint_9747",
    "local_feels_like": "sensor.ecowitt_feels_like_temp_ch3",
    "local_wind_speed": "sensor.ecowitt_wind_speed_9747",
    "local_wind_gust": "sensor.ecowitt_wind_gust_9747",
    "local_wind_direction": "sensor.ecowitt_wind_direction_9747",
    "local_rain_rate": "sensor.ecowitt_rain_rate_9747",
    "local_daily_rain": "sensor.ecowitt_daily_rain_9747",
    "local_solar_radiation": "sensor.ecowitt_solar_radiation_9747",
    "local_solar_lux": "sensor.ecowitt_solar_lux_9747",
    "local_uv_index": "sensor.ecowitt_uv_index_9747",
    "local_pressure": "sensor.ecowitt_pressure_relative",
}

# AccuWeather: reading → its key in the unique_id "<place>-<key>[-<day>]"
_ACCU_DAY = {
    "sun": "hoursofsun", "uv": "uvindex", "realfeel_max": "realfeeltemperaturemax",
    "condition": "longphraseday", "wind": "windday",
}
_ACCU_DAYS = 5


# ── the station ─────────────────────────────────────────────────────────────

def _station_key(entry: Any) -> str:
    """What a sensor of an Ecowitt integration measures ("" — not such a sensor)."""
    unique_id = str(entry.unique_id).lower()
    if entry.platform == "ecowitt":  # <station>-<key>
        return unique_id.rpartition("-")[2]
    if entry.platform == "ecowitt_local":  # ecowitt_local_<sensor or config entry>_<key>
        return unique_id.removeprefix("ecowitt_local_").partition("_")[2]
    return ""


def _provided(hass: HomeAssistant, entity_id: str) -> bool:
    """False for an entity that is only left in the registry."""
    state = hass.states.get(entity_id)
    return state is not None and not state.attributes.get("restored")


def discover_station(hass: HomeAssistant, sensor_map: dict[str, str]) -> None:
    """Fill the local_* keys that the user has not mapped with the sensors of the station."""
    by_key = {own: key for key, names in _STATION_KEYS.items() for own in names}
    devices: dict[str, dict[str, str]] = {}
    for entry in er.async_get(hass).entities.values():
        key = by_key.get(_station_key(entry))
        if key and not entry.disabled_by and entry.entity_id.startswith("sensor."):
            sensors = devices.setdefault(entry.device_id or "", {})
            sensors[key] = min(sensors.get(key, entry.entity_id), entry.entity_id)

    def rank(device: str) -> tuple[int, int, str]:
        """A working station first, then the one that measures more."""
        outdoor = [e for key, e in devices[device].items() if key not in _INDOOR]
        return -sum(_provided(hass, e) for e in outdoor), -len(outdoor), device

    found: dict[str, str] = {}
    for device in sorted(devices, key=rank):
        found = {**devices[device], **found}
    by_name = [e for e in hass.states.async_entity_ids("sensor") if e.startswith("sensor.ecowitt")]
    for key, pattern in _STATION_NAMES.items():
        if sensor_map.get(key):
            continue
        named = (e for e in sorted(by_name) if re.search(r"^sensor\.ecowitt\w*?_" + pattern, e))
        sensor_map[key] = found.get(key) or next(named, "")


def migrate(hass: HomeAssistant, entry_data: dict[str, Any]) -> dict[str, Any] | None:
    """The configuration without the author's sensors that this house does not have (None: no change)."""
    saved = entry_data.get(CONF_SENSOR_MAP) or {}
    registry = er.async_get(hass)
    foreign = {
        key for key, entity_id in _SAVED_FOR_EVERYONE.items()
        if saved.get(key) == entity_id and not registry.async_get(entity_id) and hass.states.get(entity_id) is None
    }
    if not foreign:
        return None
    _LOGGER.info("Weather station: %d saved sensors do not exist here, looking for the station", len(foreign))
    return {**entry_data, CONF_SENSOR_MAP: {k: v for k, v in saved.items() if k not in foreign}}


def outdoor_temp(data: dict[str, Any]) -> float | None:
    """°C outside by the house's own thermometer (coordinator data): the mapped one, then the heat pump's.

    None — there is none, only the forecast knows. 0.0 is a reading: compare with None.
    """
    own = data.get("ecowitt_temp")
    return own if own is not None else (data.get("heat_pump") or {}).get("outdoor_c")


# ── the forecast ────────────────────────────────────────────────────────────

def forecast_entity(hass: HomeAssistant) -> str | None:
    """The weather entity of this house: named after it, then the usual names, then any."""
    home = slugify(hass.config.location_name)
    usual = [f"weather.{name}" for name in (
        home, "home", "accuweather", f"forecast_{home}", "forecast_home", "openweathermap")]

    def rank(entity_id: str) -> tuple[bool, int, str]:
        state = hass.states.get(entity_id)
        answers = state is not None and state.state not in ("unavailable", "unknown")
        return not answers, usual.index(entity_id) if entity_id in usual else len(usual), entity_id

    return min(hass.states.async_entity_ids("weather"), key=rank, default=None)


def accuweather_sensors(hass: HomeAssistant) -> dict[str, Any]:
    """AccuWeather's sensors of the place that the forecast shows ({} — no AccuWeather here).

    {"realfeel": entity_id, "days": [{"sun": …, "uv": …, "realfeel_max": …, "condition": …, "wind": …}, …]}
    Found by unique_id: the names follow the place and the language, and the Polish ones have
    the conditions of the day and of the night the wrong way round.
    """
    entries = [e for e in er.async_get(hass).entities.values() if e.platform == "accuweather" and not e.disabled_by]
    places = {e.entity_id: str(e.unique_id) for e in entries if e.entity_id.startswith("weather.")}
    place = places.get(forecast_entity(hass) or "") or (next(iter(places.values())) if len(places) == 1 else None)
    if place is None:
        return {}
    sensors = {str(e.unique_id).lower(): e.entity_id for e in entries}
    return {
        "realfeel": sensors.get(f"{place}-realfeeltemperature", ""),
        "days": [{name: sensors.get(f"{place}-{key}-{day}", "") for name, key in _ACCU_DAY.items()}
                 for day in range(_ACCU_DAYS)],
    }
