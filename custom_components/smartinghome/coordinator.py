# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Data update coordinator for Smarting HOME."""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .heat_pump_ha import get_manager as heat_pump_manager
from .grid_sign import pcc_to_meter, split_grid_power, state_watts
from .pl_holidays import is_day_off
from .const import (
    has_battery,
    is_grid_only,
    DOMAIN,
    FEATURE_PV_CALIBRATION,
    SENSOR_PV_POWER,
    SENSOR_PV1_POWER,
    SENSOR_PV2_POWER,
    SENSOR_PV_GENERATION_TODAY,
    SENSOR_PV_GENERATION_TOTAL,
    SENSOR_GRID_POWER_TOTAL,
    SENSOR_GRID_POWER_L1,
    SENSOR_GRID_POWER_L2,
    SENSOR_GRID_POWER_L3,
    SENSOR_GRID_VOLTAGE_L1,
    SENSOR_GRID_VOLTAGE_L2,
    SENSOR_GRID_VOLTAGE_L3,
    SENSOR_GRID_FREQUENCY_L1,
    SENSOR_GRID_FREQUENCY_L2,
    SENSOR_GRID_FREQUENCY_L3,
    SENSOR_BATTERY_SOC,
    SENSOR_BATTERY_POWER,
    SENSOR_BATTERY_VOLTAGE,
    SENSOR_BATTERY_CURRENT,
    SENSOR_BATTERY_TEMPERATURE,
    SENSOR_BATTERY_MODE,
    SENSOR_BATTERY_CHARGE_TODAY,
    SENSOR_BATTERY_DISCHARGE_TODAY,
    SENSOR_LOAD_TOTAL,
    SENSOR_LOAD_L1,
    SENSOR_LOAD_L2,
    SENSOR_LOAD_L3,
    SENSOR_LOAD_TODAY,
    SENSOR_WORK_MODE,
    SENSOR_INVERTER_TEMP,
    SENSOR_BATTERY_SOH,
    SENSOR_BATTERY_CHARGE_LIMIT,
    SENSOR_BATTERY_DISCHARGE_LIMIT,
    SENSOR_INVERTER_TEMP_RADIATOR,
    SENSOR_DIAG_STATUS_CODE,
    SENSOR_METER_POWER_FACTOR,
    SENSOR_BACKUP_LOAD,
    SENSOR_UPS_LOAD,
    SENSOR_EMS_MODE,
    SENSOR_RCE_PRICE,
    SENSOR_RCE_SELL_PROSUMER,
    SENSOR_RCE_NEXT_PERIOD,
    SENSOR_RCE_PREV_PERIOD,
    SENSOR_RCE_AVG_TODAY,
    SENSOR_RCE_MIN_TODAY,
    SENSOR_RCE_MAX_TODAY,
    SENSOR_RCE_MEDIAN_TODAY,
    SENSOR_RCE_PRICE_TOMORROW,
    SENSOR_RCE_AVG_TOMORROW,
    SENSOR_RCE_TOMORROW_VS_TODAY,
    SENSOR_RCE_COMPASS_TODAY,
    SENSOR_RCE_CHEAP_WINDOW_AVG,
    SENSOR_RCE_EXPENSIVE_WINDOW_AVG,
    SENSOR_FORECAST_POWER_1,
    SENSOR_FORECAST_POWER_2,
    SENSOR_FORECAST_TODAY_1,
    SENSOR_FORECAST_TODAY_2,
    SENSOR_FORECAST_REMAINING_1,
    SENSOR_FORECAST_REMAINING_2,
    SENSOR_FORECAST_TOMORROW_1,
    SENSOR_FORECAST_TOMORROW_2,
    CONF_TARIFF,
    CONF_RCE_ENABLED,
    TariffType,
    G13_PRICES,
    G13Zone,
    G13_WINTER_SCHEDULE,
    G13_SUMMER_SCHEDULE,
    WINTER_MONTHS,
    RCE_PROSUMER_COEFFICIENT,
    RCE_PRICE_THRESHOLDS,
    RCEPriceLevel,
    RCETrend,
    DEFAULT_BATTERY_MIN_SOC,
    CONF_INVERTER_BRAND,
    INVERTER_BRAND_DEYE,
    INVERTER_BRAND_GOODWE,
    INVERTER_BRAND_GROWATT,
    SENSOR_MAP_KEYS,
    CONF_ECOWITT_ENABLED,
    CONF_SENSOR_MAP,
    DEFAULT_SENSOR_MAP,
    get_sensor_map_defaults,
    CONF_ENERGY_PROVIDER,
    DEFAULT_ENERGY_PROVIDER,
    DYNAMIC_PRICE_THRESHOLDS,
    SENSOR_ENTSOE_PRICE_NOW,
    SENSOR_ENTSOE_ALLIN_NOW,
    SENSOR_ENTSOE_ALLIN_NEXT,
    SENSOR_ENTSOE_ALLIN_MIN,
    SENSOR_ENTSOE_ALLIN_MAX,
    SENSOR_ENTSOE_AVG_TODAY,
    SENSOR_ENTSOE_RANK,
    SENSOR_ENTSOE_PERCENTILE,
)
from .arbitrage import buy_price as arb_buy_price
from .battery_capacity import CAPACITY_KEY, battery_capacity_kwh, state_capacity_kwh
from .alert_engine import Alert, AlertEngine
from .energy_ledger import PV_UNKNOWN_SHARE, EnergyLedger, Sample
from .load_forecast import LoadForecaster
from .meter_device import num, to_base
from .pv_forecast import PVForecaster
from .settings_io import read_async as settings_read_async
from . import unsigned_meter
from .license import LicenseManager
from .weather_sources import discover_station

_LOGGER = logging.getLogger(__name__)

# Source sensors to read from HA state machine
SOURCE_SENSORS: list[str] = [
    SENSOR_PV_POWER, SENSOR_PV1_POWER, SENSOR_PV2_POWER,
    SENSOR_PV_GENERATION_TODAY, SENSOR_PV_GENERATION_TOTAL,
    SENSOR_GRID_POWER_TOTAL, SENSOR_GRID_POWER_L1,
    SENSOR_GRID_POWER_L2, SENSOR_GRID_POWER_L3,
    SENSOR_GRID_VOLTAGE_L1, SENSOR_GRID_VOLTAGE_L2, SENSOR_GRID_VOLTAGE_L3,
    SENSOR_GRID_FREQUENCY_L1, SENSOR_GRID_FREQUENCY_L2, SENSOR_GRID_FREQUENCY_L3,
    SENSOR_BATTERY_SOC, SENSOR_BATTERY_POWER,
    SENSOR_BATTERY_VOLTAGE, SENSOR_BATTERY_CURRENT,
    SENSOR_BATTERY_TEMPERATURE, SENSOR_BATTERY_MODE,
    SENSOR_BATTERY_CHARGE_TODAY, SENSOR_BATTERY_DISCHARGE_TODAY,
    SENSOR_LOAD_TOTAL, SENSOR_LOAD_L1, SENSOR_LOAD_L2, SENSOR_LOAD_L3,
    SENSOR_LOAD_TODAY,
    SENSOR_WORK_MODE, SENSOR_INVERTER_TEMP,
    # GoodWe extended (Phase 1 — health & diagnostics)
    SENSOR_BATTERY_SOH, SENSOR_BATTERY_CHARGE_LIMIT, SENSOR_BATTERY_DISCHARGE_LIMIT,
    SENSOR_INVERTER_TEMP_RADIATOR, SENSOR_DIAG_STATUS_CODE,
    SENSOR_METER_POWER_FACTOR, SENSOR_BACKUP_LOAD, SENSOR_UPS_LOAD,
    SENSOR_EMS_MODE,
    SENSOR_RCE_PRICE, SENSOR_RCE_SELL_PROSUMER,
    SENSOR_RCE_NEXT_PERIOD, SENSOR_RCE_PREV_PERIOD,
    SENSOR_RCE_AVG_TODAY, SENSOR_RCE_MIN_TODAY, SENSOR_RCE_MAX_TODAY,
    SENSOR_RCE_MEDIAN_TODAY,
    SENSOR_RCE_PRICE_TOMORROW, SENSOR_RCE_AVG_TOMORROW,
    SENSOR_RCE_TOMORROW_VS_TODAY,
    SENSOR_RCE_COMPASS_TODAY,
    SENSOR_RCE_CHEAP_WINDOW_AVG, SENSOR_RCE_EXPENSIVE_WINDOW_AVG,
    SENSOR_FORECAST_POWER_1, SENSOR_FORECAST_POWER_2,
    SENSOR_FORECAST_TODAY_1, SENSOR_FORECAST_TODAY_2,
    SENSOR_FORECAST_REMAINING_1, SENSOR_FORECAST_REMAINING_2,
    SENSOR_FORECAST_TOMORROW_1, SENSOR_FORECAST_TOMORROW_2,
    # ENTSO-E dynamic pricing sensors
    SENSOR_ENTSOE_PRICE_NOW, SENSOR_ENTSOE_ALLIN_NOW,
    SENSOR_ENTSOE_ALLIN_NEXT, SENSOR_ENTSOE_ALLIN_MIN,
    SENSOR_ENTSOE_ALLIN_MAX, SENSOR_ENTSOE_AVG_TODAY,
    SENSOR_ENTSOE_RANK, SENSOR_ENTSOE_PERCENTILE,
]

# Map sensor_map keys → canonical SENSOR_* constant entity_ids
# This lets _read_source_sensors() bridge user-configured entity_ids
# (e.g. "sensor.sofarsolar_pv_power") to the hardcoded SENSOR_* constants
# that _compute_derived() uses (e.g. SENSOR_PV_POWER = "sensor.pv_power").
# Sensor map readings of power: an inverter may give them in kW (Growatt MIX)
_POWER_KEYS = frozenset(
    k for k in SENSOR_MAP_KEYS if k.endswith("_power") or k.startswith("power_l") or k == "backup_load")
# Published values that need a meter at the grid connection (see _hide_unmeasured)
_NEEDS_GRID_METER = (
    "grid_import_power", "grid_export_power", "hems_pv_surplus_power", "grid_import_daily", "grid_export_daily",
    "goodwe_net_grid_today", "goodwe_autarky_today", "goodwe_self_consumption_today",
    "goodwe_home_consumption_from_pv_today", "load_day_kwh", "load_night_kwh", "load_pv_to_home_kwh",
    "energy_import_cost_today", "energy_export_revenue_today", "energy_savings_today", "energy_net_balance_today",
)

_SENSOR_MAP_TO_CANONICAL: dict[str, str] = {
    # Core
    "pv_power": SENSOR_PV_POWER,
    "load_power": SENSOR_LOAD_TOTAL,
    "grid_power": SENSOR_GRID_POWER_TOTAL,
    "battery_power": SENSOR_BATTERY_POWER,
    "battery_soc": SENSOR_BATTERY_SOC,
    # PV Strings
    "pv1_power": SENSOR_PV1_POWER,
    "pv2_power": SENSOR_PV2_POWER,
    # Battery extended
    "battery_voltage": SENSOR_BATTERY_VOLTAGE,
    "battery_current": SENSOR_BATTERY_CURRENT,
    "battery_temp": SENSOR_BATTERY_TEMPERATURE,
    "battery_soh": SENSOR_BATTERY_SOH,
    "battery_charge_limit": SENSOR_BATTERY_CHARGE_LIMIT,
    "battery_discharge_limit": SENSOR_BATTERY_DISCHARGE_LIMIT,
    # Grid extended
    "voltage_l1": SENSOR_GRID_VOLTAGE_L1,
    "voltage_l2": SENSOR_GRID_VOLTAGE_L2,
    "voltage_l3": SENSOR_GRID_VOLTAGE_L3,
    "power_l1": SENSOR_GRID_POWER_L1,
    "power_l2": SENSOR_GRID_POWER_L2,
    "power_l3": SENSOR_GRID_POWER_L3,
    # Daily totals
    "pv_today": SENSOR_PV_GENERATION_TODAY,
    "battery_charge_today": SENSOR_BATTERY_CHARGE_TODAY,
    "battery_discharge_today": SENSOR_BATTERY_DISCHARGE_TODAY,
    # Inverter
    "inverter_temp": SENSOR_INVERTER_TEMP,
    "inverter_temp_radiator": SENSOR_INVERTER_TEMP_RADIATOR,
    # Diagnostics
    "diag_status_code": SENSOR_DIAG_STATUS_CODE,
    "meter_power_factor": SENSOR_METER_POWER_FACTOR,
    "backup_load": SENSOR_BACKUP_LOAD,
    "ups_load_pct": SENSOR_UPS_LOAD,
    "ems_mode": SENSOR_EMS_MODE,
}


def _resolve_goodwe_entity(hass: HomeAssistant, entity_id: str) -> str:
    """Return entity_id, or its goodwe_-prefix variant if only that one exists.

    GoodWe entity IDs depend on how the GoodWe integration was set up: newer
    installs prefix them with the device name (sensor.goodwe_today_energy_import),
    older ones don't (sensor.today_energy_import) — often mixed on one install.
    """
    if not entity_id or hass.states.get(entity_id) is not None:
        return entity_id
    domain, _, object_id = entity_id.partition(".")
    if object_id.startswith("goodwe_"):
        alt = f"{domain}.{object_id[len('goodwe_'):]}"
    else:
        alt = f"{domain}.goodwe_{object_id}"
    return alt if hass.states.get(alt) is not None else entity_id


def has_grid_meter(hass: HomeAssistant, sensor_map: dict[str, Any], brand: str = "") -> bool:
    """Does anything measure the connection to the grid (or the house itself)?

    A meter that is silent for a while still is one; without any, the import, the export and
    the use of the house are unknown — not zero.
    """
    if any(_exists(hass, sensor_map.get(k)) for k in (
            "grid_power", "load_power", "current_l1", "current_l2", "current_l3")):
        return True
    if brand == INVERTER_BRAND_GROWATT:
        from . import growatt_ha

        return growatt_ha.has_grid_meter(hass)
    return False


def _exists(hass: HomeAssistant, entity_id: str | None) -> bool:
    return bool(entity_id) and (
        hass.states.get(entity_id) is not None or er.async_get(hass).async_get(entity_id) is not None)


def connect_unsigned_meter(
    hass: HomeAssistant, sensor_map: dict[str, Any], meter: dict[str, Any] | None, brand: str = ""
) -> bool:
    """Is a meter without a sign (settings "meter") the one that measures the grid here?

    Not when another source knows the direction. Its two counters go to the sensor map as the import
    and the export.
    """
    if not any(_exists(hass, e) for e in unsigned_meter.power_entities(meter).values()):
        return False
    own = {str(v) for k, v in (meter or {}).items() if v and k.startswith(("power_", "current_"))}
    # Its own readings mapped as the grid power are no other source — they have no sign
    others = {k: v for k, v in sensor_map.items() if v not in own and k != "load_power"}
    if has_grid_meter(hass, others, brand):
        return False
    for key in ("grid_power", "power_l1", "power_l2", "power_l3"):
        if sensor_map.get(key) in own:
            sensor_map[key] = ""
    for key, entity_id in zip(("total_energy_import", "total_energy_export"), unsigned_meter.counters(meter)):
        if not _exists(hass, sensor_map.get(key)):
            sensor_map[key] = entity_id
    return True


def build_sensor_map(
    hass: HomeAssistant | None, entry_data: dict[str, Any]
) -> dict[str, str]:
    """Merge the user's sensor map with brand defaults and resolve missing entities."""
    user_map = entry_data.get(CONF_SENSOR_MAP) or {}
    brand = entry_data.get(CONF_INVERTER_BRAND, INVERTER_BRAND_GOODWE)
    brand_defaults = get_sensor_map_defaults(brand)
    resolve = hass is not None and brand == INVERTER_BRAND_GOODWE
    resolve_deye = hass is not None and brand == INVERTER_BRAND_DEYE
    if resolve_deye:
        from .deye_ha import resolve_sensor
    growatt: dict[str, str] = {}
    if hass is not None and brand == INVERTER_BRAND_GROWATT:
        from . import growatt_ha

        growatt = growatt_ha.sensors(hass, has_battery(entry_data))
    result: dict[str, str] = {}
    battery = has_battery(entry_data)
    for key in SENSOR_MAP_KEYS:
        if not battery and "battery" in key:
            result[key] = ""
            continue
        entity_id = user_map.get(key) or brand_defaults.get(key, "")
        if resolve:
            entity_id = _resolve_goodwe_entity(hass, entity_id)
        elif resolve_deye:
            # Deye defaults (sensor.deye_*) predate ha-solarman's names — use its entities
            entity_id = resolve_sensor(hass, key, entity_id, brand_defaults.get(key, ""))
        elif growatt and entity_id == brand_defaults.get(key, "") and hass.states.get(entity_id) is None:
            # Growatt defaults (sensor.growatt_*) are no names of growatt_server — use its entities
            entity_id = growatt.get(key, "")
        result[key] = entity_id
    if hass is not None:
        discover_station(hass, result)
    return result


# Raw values that don't exist without a battery. Some inverters still report an empty
# battery input (SOC 0 %, a few watts) and the GoodWe sensors are read by name.
_BATTERY_SOURCES = (
    SENSOR_BATTERY_SOC, SENSOR_BATTERY_VOLTAGE, SENSOR_BATTERY_CURRENT, SENSOR_BATTERY_TEMPERATURE,
    SENSOR_BATTERY_SOH, SENSOR_BATTERY_CHARGE_LIMIT, SENSOR_BATTERY_DISCHARGE_LIMIT,
    SENSOR_BATTERY_CHARGE_TODAY, SENSOR_BATTERY_DISCHARGE_TODAY,
)


def _inverter_asleep(hass: HomeAssistant) -> bool:
    """Too dark for an inverter that lives on PV alone (it starts a while after sunrise)."""
    sun = hass.states.get("sun.sun")
    if sun is None:
        return False
    try:
        return float(sun.attributes["elevation"]) < 5
    except (KeyError, TypeError, ValueError):
        return sun.state == "below_horizon"


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Convert a value to float safely."""
    if value is None:
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


class SmartingHomeCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator for Smarting HOME data updates."""

    _capacity_reading: tuple[str, Any] = ("", None)  # entity of the battery capacity, its last usable state
    # Grid meter without a sign (unsigned_meter.py): phase → entity, {} — none; is it the one that
    # measures the grid here (else only the "Energia i koszty" panel shows it)
    _unsigned: dict[str, str] = {}
    _unsigned_grid = False
    _unsigned_key: tuple[Any, ...] = ()
    _meter_live: dict[str, Any] | None = None

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        license_manager: LicenseManager,
        update_interval: timedelta,
    ) -> None:
        """Initialize coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=update_interval,
        )
        self.entry = entry
        self.license_manager = license_manager
        self._tariff = entry.data.get(CONF_TARIFF, TariffType.G13)
        self._rce_enabled = entry.data.get(CONF_RCE_ENABLED, True)
        self._ecowitt_enabled = entry.data.get(CONF_ECOWITT_ENABLED, False)
        self._sensor_map = build_sensor_map(hass, entry.data)
        self._has_battery = has_battery(entry.data)
        self._strategy_controller = None
        self._schedule_manager = None
        self._wind_calendar = None

        # ── Day/Night energy accumulation (server-side, 24/7) ──
        self._load_day_ws: float = 0.0    # watt-seconds during daytime
        self._load_night_ws: float = 0.0  # watt-seconds during nighttime
        self._last_load_ts: float | None = None  # monotonic timestamp
        self._accum_date: str = ""        # YYYY-MM-DD for midnight reset

        # ── Grid daily midnight reset (GoodWe "daily" sensors reset at sunrise, not midnight) ──
        self._grid_baseline_date: str = ""  # date for which baselines are valid
        self._grid_import_baseline: float = 0.0  # snapshot at midnight
        self._grid_export_baseline: float = 0.0  # snapshot at midnight

        # ── Grid daily from lifetime grid-meter totals (preferred when mapped) ──
        # {"date", "import_eid", "export_eid", "import", "export"} — persisted so a
        # restart mid-day doesn't reset today's import/export to zero.
        self._grid_totals_baseline: dict[str, Any] = {}
        self._grid_totals_active: bool = False
        self._grid_store: Store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.grid_baseline")
        self._grid_store_loaded: bool = False

        # ── Forecasts: PV per panel plane (Open-Meteo) and house load (HA history) ──
        self.pv_forecaster = PVForecaster(hass, hass.config.latitude, hass.config.longitude)
        self.load_forecaster = LoadForecaster(hass, SENSOR_LOAD_TOTAL)
        self._forecast_settings: dict[str, Any] = {}
        self._forecast_settings_ts = 0.0

        # ── Energy ledger: flows, money and HEMS score (persisted) ──
        self.ledger = EnergyLedger(hass, entry.entry_id)
        self._ledger_backfilled = False
        self._is_peak = False
        self._reconcile_ts = -1e9
        self._rad_scale = 0.0  # local irradiance sensor ÷ forecast GHI on clear hours (learned)
        self._rad_scale_saved = -1e9
        self._reconcile_base_day = ""
        self._reconcile_base: dict[str, float] = {}

        # ── Alerts & notifications (backend — one push per incident) ──
        self.alerts = AlertEngine(
            hass, entry.entry_id, settings_read_async,
            feature_check=license_manager.has_feature,
        )
        self.pv_calibration = None

    def set_strategy_controller(self, controller) -> None:
        """Set the strategy controller for autonomous HEMS control."""
        self._strategy_controller = controller

    def set_schedule_manager(self, manager) -> None:
        """Set the schedule manager for hourly autopilot/manual orchestration."""
        self._schedule_manager = manager

    def set_wind_calendar(self, calendar) -> None:
        """Set the wind calendar for daily wind energy tracking."""
        self._wind_calendar = calendar
        calendar.set_price_fn(lambda when: self._tariff_price(when)[0])
        calendar.set_sources(self._sensor_map.get("local_wind_speed"), self._sensor_map.get("local_wind_gust"))

    def update_sensor_map(self, key: str, entity_id: str) -> None:
        """Update a single sensor mapping in-memory (no restart needed)."""
        self._sensor_map[key] = entity_id

    def _read_power(self, entity_id: str) -> float | None:
        state = self.hass.states.get(entity_id) if entity_id else None
        return state_watts(state) if state else None

    def _read_total(self, entity_id: str) -> float | None:
        """Read a lifetime energy counter; None if missing/invalid."""
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if not state or state.state in ("unknown", "unavailable"):
            return None
        value = _safe_float(state.state, -1.0)
        return value if value > 0 else None

    async def _async_totals_at_midnight(
        self, entity_ids: list[str], midnight: datetime
    ) -> dict[str, float]:
        """Look up lifetime counter values at local midnight from the recorder."""
        try:
            from homeassistant.components.recorder import get_instance, history

            states = await get_instance(self.hass).async_add_executor_job(
                history.get_significant_states,
                self.hass,
                midnight,
                midnight + timedelta(seconds=1),
                entity_ids,
                None,  # filters
                True,  # include_start_time_state
                False,  # significant_changes_only
                False,  # minimal_response
                True,  # no_attributes
            )
        except Exception as err:  # noqa: BLE001 — recorder optional
            _LOGGER.debug("Grid baseline: recorder lookup failed: %s", err)
            return {}
        result: dict[str, float] = {}
        for entity_id in entity_ids:
            for state in states.get(entity_id, []):
                value = _safe_float(getattr(state, "state", None), -1.0)
                if value > 0:
                    result[entity_id] = value
                    break
        return result

    async def _async_update_grid_totals_baseline(self) -> None:
        """Maintain today's midnight snapshot of the grid-meter lifetime totals.

        Daily sensors of some inverters don't measure grid exchange (GoodWe ET
        today_energy_import/export are the inverter AC side) or reset at sunrise.
        Grid import/export today = lifetime meter total − value at local midnight.
        """
        imp_eid = self._sensor_map.get("total_energy_import", "")
        exp_eid = self._sensor_map.get("total_energy_export", "")
        imp = self._read_total(imp_eid)
        exp = self._read_total(exp_eid)
        if imp is None or exp is None:
            self._grid_totals_active = False
            return
        self._grid_totals_active = True

        today = dt_util.now().date().isoformat()
        base = self._grid_totals_baseline
        same_entities = (
            base.get("import_eid") == imp_eid and base.get("export_eid") == exp_eid
        )
        if base.get("date") == today and same_entities:
            if imp < base["import"] or exp < base["export"]:
                # Meter reset / replaced — restart today's count from here
                base["import"] = min(imp, base["import"])
                base["export"] = min(exp, base["export"])
                await self._grid_store.async_save(base)
            return

        if not self._grid_store_loaded:
            self._grid_store_loaded = True
            stored = await self._grid_store.async_load() or {}
            if (
                stored.get("date") == today
                and stored.get("import_eid") == imp_eid
                and stored.get("export_eid") == exp_eid
            ):
                self._grid_totals_baseline = stored
                return

        # Midnight passed while running → current reading is the new baseline.
        # Otherwise (startup mid-day) ask the recorder for the midnight values.
        at_midnight: dict[str, float] = {}
        if not (base and same_entities):
            at_midnight = await self._async_totals_at_midnight(
                [imp_eid, exp_eid], dt_util.start_of_local_day()
            )
        new_base = {
            "date": today,
            "import_eid": imp_eid,
            "export_eid": exp_eid,
            "import": min(at_midnight.get(imp_eid, imp), imp),
            "export": min(at_midnight.get(exp_eid, exp), exp),
        }
        self._grid_totals_baseline = new_base
        await self._grid_store.async_save(new_base)
        _LOGGER.debug("Grid totals baseline for %s: %s", today, new_base)

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from HA state machine and compute HEMS values."""
        try:
            # Periodic license check
            await self.license_manager.periodic_check()
            if self._strategy_controller is not None:
                # An expired PRO leaves a PRO-only strategy for the FREE fallback
                await self._strategy_controller.enforce_license()

            # Re-resolve sensor map each cycle — inverter entities may load after us
            self._sensor_map = build_sensor_map(self.hass, self.entry.data)

            try:
                await self._async_refresh_settings()
            except Exception as settings_err:  # noqa: BLE001 — never break the cycle
                _LOGGER.warning("Reading the panel settings failed: %s", settings_err)
            self._connect_meter()

            await self._async_update_grid_totals_baseline()

            # Read all source sensors
            raw = self._read_source_sensors()
            self._normalize_rce(raw)

            # Compute derived values
            computed = self._compute_derived(raw)

            try:
                await self._async_update_forecasts(computed)
            except Exception as fc_err:  # noqa: BLE001 — never break the cycle
                _LOGGER.warning("Forecast update failed: %s", fc_err, exc_info=True)

            try:
                await self._async_update_ledger(raw, computed)
            except Exception as ledger_err:  # noqa: BLE001 — never break the cycle
                _LOGGER.warning("Energy ledger update failed: %s", ledger_err, exc_info=True)
            computed["grid_metered"] = self._grid_metered()
            self._hide_unmeasured(computed)
            self._publish_meter(computed)
            pump = heat_pump_manager(self.hass)
            computed["heat_pump"] = pump.brief() if pump is not None else None

            # Read the weather station, if there is one
            if self._ecowitt_enabled or any(
                self._sensor_map.get(k) for k in ("local_solar_radiation", "local_temp", "local_wind_speed")
            ):
                ecowitt = self._read_ecowitt_sensors()
                computed.update(ecowitt)

                # Feed wind data to calendar accumulator
                if self._wind_calendar:
                    self._wind_calendar.set_sources(
                        self._sensor_map.get("local_wind_speed"), self._sensor_map.get("local_wind_gust"),
                    )
                    self._wind_calendar.accumulate_sample(
                        ecowitt.get("ecowitt_wind_speed"),
                        ecowitt.get("ecowitt_wind_gust"),
                    )
                    computed["wind_calendar_today"] = (
                        self._wind_calendar.get_today_status()
                    )
                self._update_radiation_nowcast(raw, computed)

            # Evaluate schedule manager (if enabled)
            schedule_result = {}
            if self._schedule_manager:
                try:
                    merged_for_schedule = {**raw, **computed}
                    schedule_result = await self._schedule_manager.evaluate_tick(
                        merged_for_schedule
                    )
                    computed["schedule_status"] = schedule_result
                except Exception as sched_err:
                    _LOGGER.error(
                        "Schedule manager tick failed: %s", sched_err
                    )
                    schedule_result = {}
                    computed["schedule_status"] = {"error": str(sched_err)}

            # Inverter watchdog — heal a stuck GoodWe integration (always on)
            if self._strategy_controller:
                try:
                    heal = await self._strategy_controller.energy_manager.async_watchdog(
                        self._sensor_map.get("battery_power", "")
                    )
                    if heal:
                        self._strategy_controller.on_inverter_healed(heal)
                        self.alerts.record_event(Alert(
                            id="INV_WATCHDOG", level="info", source="Falownik",
                            title="Automatyczna naprawa połączenia z falownikiem",
                            message=heal.replace("🔧 Watchdog: ", ""),
                        ))
                    for note in self._strategy_controller.energy_manager.pop_inverter_notes():
                        self._strategy_controller.on_inverter_note(note)
                except Exception as wd_err:  # noqa: BLE001
                    _LOGGER.debug("Inverter watchdog error: %s", wd_err)

            # Execute strategy controller tick (autonomous HEMS control)
            # Schedule manager controls whether full strategy or safety-only runs
            autopilot_should_run = schedule_result.get(
                "autopilot_should_run", self._strategy_controller.enabled if self._strategy_controller else False
            )
            safety_only = schedule_result.get("safety_only", False)
            self._autopilot_ran = bool(autopilot_should_run and not safety_only)

            if self._strategy_controller:
                try:
                    merged = {**raw, **computed}
                    if safety_only:
                        # Manual mode — only safety layers (W0/W3/W4)
                        ctrl_result = await self._strategy_controller.execute_safety_only(merged)
                    elif autopilot_should_run:
                        # Autopilot mode — full strategy execution
                        ctrl_result = await self._strategy_controller.execute_tick(merged)
                    else:
                        # Autopilot disabled, no schedule — skip
                        ctrl_result = {
                            "enabled": False,
                            "strategy": self._strategy_controller.active_strategy.value,
                        }

                    computed["autopilot_status"] = ctrl_result
                    computed["autopilot_active_strategy"] = (
                        self._strategy_controller.active_strategy.value
                    )
                    computed["autopilot_enabled"] = (
                        self._strategy_controller.enabled
                    )
                    computed["autopilot_decision_log"] = (
                        self._strategy_controller.decision_log[-10:]
                    )
                    computed["autopilot_disabled_automations"] = list(
                        self._strategy_controller.disabled_automations
                    )

                    # Persist live autopilot data for frontend polling
                    await self._write_autopilot_live(ctrl_result)

                except Exception as ctrl_err:
                    _LOGGER.error(
                        "Strategy controller tick failed: %s", ctrl_err
                    )
                    computed["autopilot_status"] = {"error": str(ctrl_err)}

            try:
                await self._async_evaluate_alerts(raw, computed)
            except Exception as alert_err:  # noqa: BLE001 — never break the cycle
                _LOGGER.warning("Alert engine failed: %s", alert_err, exc_info=True)

            return {**raw, **computed}

        except Exception as err:
            raise UpdateFailed(f"Error updating Smarting HOME data: {err}") from err

    # ── Panel settings ───────────────────────────────────────────

    async def _async_refresh_settings(self) -> None:
        """The panel's settings for this cycle (cached ≤ 5 min)."""
        import time as _time

        if _time.time() - self._forecast_settings_ts > 300:
            self._forecast_settings = await settings_read_async(self.hass)
            self._forecast_settings_ts = _time.time()

    def forget_settings(self) -> None:
        """Something was saved in the panel: the next cycle reads the settings again."""
        self._forecast_settings_ts = 0.0

    # ── Grid meter without a sign ────────────────────────────────

    @property
    def meter_settings(self) -> dict[str, Any]:
        """Settings "meter" of the panel."""
        return self._forecast_settings.get("meter") or {}

    def _connect_meter(self) -> None:
        cfg = self.meter_settings
        self._unsigned = unsigned_meter.power_entities(cfg)
        self._unsigned_grid = connect_unsigned_meter(
            self.hass, self._sensor_map, cfg, self.entry.data.get(CONF_INVERTER_BRAND, ""))
        key = (*self._unsigned.items(), *unsigned_meter.counters(cfg)) if self._unsigned else ()
        if key != self._unsigned_key:  # another meter: what was learned about the old one is not true
            self._unsigned_key, self._unsigned_meter = key, unsigned_meter.UnsignedMeter()

    def _grid_metered(self) -> bool:
        return self._unsigned_grid or has_grid_meter(
            self.hass, self._sensor_map, self.entry.data.get(CONF_INVERTER_BRAND, ""))

    def _read_unsigned_meter(self, data: dict[str, Any]) -> None:
        """Grid power (+ export / − import) of a meter that shows only how much flows."""
        self._meter_live = None
        if not self._unsigned:
            return
        now, meter = time.time(), self._unsigned_meter
        for counter, entity_id in zip(
                (meter.imported, meter.exported), unsigned_meter.counters(self.meter_settings)):
            state = self.hass.states.get(entity_id) if entity_id else None
            if state is None:
                continue
            changed = getattr(state, "last_changed", None)
            counter.feed(changed.timestamp() if changed else now,
                         to_base(num(state.state), state.attributes.get("unit_of_measurement"), "energy"), now)
        supply = num(data.get(SENSOR_PV_POWER))
        if supply is not None:
            supply += max(_safe_float(data.get(SENSOR_BATTERY_POWER)), 0.0)  # + discharge
        elif is_grid_only(self.entry.data) and meter.exported.quiet(now):
            supply = 0.0  # no inverter and nothing sold: the house buys
        self._meter_live = live = meter.read(now, {p: self._read_power(e) for p, e in self._unsigned.items()}, supply)
        if not self._unsigned_grid:
            return
        data[SENSOR_GRID_POWER_TOTAL] = None if live["grid_w"] is None else str(live["grid_w"])
        for phase, canonical in zip(
                unsigned_meter.PHASES, (SENSOR_GRID_POWER_L1, SENSOR_GRID_POWER_L2, SENSOR_GRID_POWER_L3)):
            watts = live["phases"].get(phase)
            data[canonical] = None if watts is None else str(watts)

    def _publish_meter(self, computed: dict[str, Any]) -> None:
        """The live reading for the panel; a direction not known yet is not 0 W."""
        computed["meter_live"] = self._meter_live
        if self._unsigned_grid and self._meter_live["grid_w"] is None:
            computed.update(grid_import_power=None, grid_export_power=None)

    def _battery_capacity_kwh(self) -> float:
        """Capacity of this battery; a mapped entity silent for a while keeps its last value."""
        entity_id = self._sensor_map.get(CAPACITY_KEY) or ""
        state = self.hass.states.get(entity_id) if entity_id else None
        if state_capacity_kwh(state) is not None or self._capacity_reading[0] != entity_id:
            self._capacity_reading = (entity_id, state)
        return battery_capacity_kwh(self._forecast_settings, self._capacity_reading[1])

    # ── Energy ledger ────────────────────────────────────────────

    def _tariff_price(self, when: datetime) -> tuple[float, bool]:
        """(buy zł/kWh, is expensive zone) of the configured tariff at a moment."""
        provider = str(self.entry.data.get(CONF_ENERGY_PROVIDER, DEFAULT_ENERGY_PROVIDER))
        zone, price = arb_buy_price(dt_util.as_local(when), str(self._tariff), provider)
        return price, zone not in ("off_peak", "flat")

    def _ledger_price_at(self, when: datetime, rce_mwh: float | None) -> tuple[float, float, bool]:
        buy, peak = self._tariff_price(when)
        from .rce_units import market_scale

        sell = max(rce_mwh or 0.0, 0.0) * market_scale(self.hass) / 1000 * RCE_PROSUMER_COEFFICIENT
        return buy, sell, peak

    def _update_radiation_nowcast(self, raw: dict[str, Any], data: dict[str, Any]) -> None:
        """Local station irradiance vs the forecast for this hour → cloudiness right now.

        The station's sensor reads its own way (a WH90 ≈ half of the
        forecast GHI on a clear day), so its scale is learned: in hours when PV
        matches its forecast (clear sky), scale = measured / forecast irradiance.
        radiation_nowcast = (measured / forecast) / scale — 1.0 as forecast,
        0.3 a thick cloud. pv_expected_now_w = PV forecast for this hour × that.
        """
        pvf = self.pv_forecaster
        rad = data.get("ecowitt_solar_radiation")
        now = dt_util.now()
        if rad is None or not pvf.available:
            return
        fc_ghi = pvf.ghi_now(now)
        fc_pv_w = pvf.power_now_w(now)
        pv_w = _safe_float(raw.get(SENSOR_PV_POWER), -1.0)
        if not fc_ghi or fc_ghi < 150 or fc_pv_w < 500:
            return
        if not self._rad_scale:
            saved = _safe_float(self._forecast_settings.get("radiation_sensor_scale"))
            self._rad_scale = saved if 0.1 < saved < 2.5 else 0.0
        ratio = rad / fc_ghi
        clear = pv_w > 0 and 0.85 <= pv_w / fc_pv_w <= 1.3
        if clear and 0.1 < ratio < 2.5:
            self._rad_scale = ratio if not self._rad_scale else self._rad_scale + 0.05 * (ratio - self._rad_scale)
        if not self._rad_scale:
            return
        if clear and time.monotonic() - self._rad_scale_saved > 1800:
            self._rad_scale_saved = time.monotonic()
            from .settings_io import write_async

            self.hass.async_create_task(write_async(self.hass, {"radiation_sensor_scale": round(self._rad_scale, 3)}))
        nowcast = min(max(ratio / self._rad_scale, 0.1), 1.4)
        data["radiation_nowcast"] = round(nowcast, 2)
        data["radiation_sensor_scale"] = round(self._rad_scale, 2)
        data["pv_expected_now_w"] = round(fc_pv_w * nowcast)

    def _lifetime_counters(self) -> dict[str, str]:
        """Inverter / meter lifetime counters (kWh) per ledger key."""
        m = self._sensor_map

        def pick(key: str, *fallbacks: str) -> str:
            if m.get(key):
                return m[key]
            return next((e for e in fallbacks if self.hass.states.get(e)), "")

        counters = {
            "pv": pick("total_production", "sensor.total_pv_generation", "sensor.goodwe_total_pv_generation"),
            "load": pick("total_load_consumption", "sensor.total_load", "sensor.goodwe_total_load"),
            "import": m.get("total_energy_import", ""),
            "export": m.get("total_energy_export", ""),
        }
        if self._has_battery:
            counters["charge"] = pick(
                "total_battery_charge", "sensor.total_battery_charge", "sensor.goodwe_total_battery_charge")
            counters["discharge"] = pick("total_battery_discharge", "sensor.total_battery_discharge",
                                         "sensor.goodwe_total_battery_discharge")
        return counters

    async def _async_reconcile_ledger(self, now: datetime, data: dict[str, Any]) -> None:
        """Fill today's ledger from the lifetime counters (outages / restarts lose samples)."""
        counters = {k: e for k, e in self._lifetime_counters().items() if e}
        if not counters:
            return
        today = now.date().isoformat()
        if self._reconcile_base_day != today:
            midnight = dt_util.start_of_local_day(now)
            at_midnight = await self._async_totals_at_midnight(list(counters.values()), midnight)
            self._reconcile_base = {k: at_midnight[e] for k, e in counters.items() if e in at_midnight}
            self._reconcile_base_day = today
        counted: dict[str, float | None] = {}
        for key, entity_id in counters.items():
            current = self._read_total(entity_id)
            base = self._reconcile_base.get(key)
            if current is None or base is None or current < base:
                continue
            counted[key] = current - base
        if not counted:
            return
        if is_grid_only(self.entry.data):
            counted["pv"] = 0.0  # no inverter: known, not missing
        elif "pv" not in counted and not self._has_battery and self._read_power(self._sensor_map.get("pv_power", "")):
            # Silent at midnight, so there is nothing to count from: its own count of the day. Only while
            # it produces — before sunrise many inverters still show the day before
            counted["pv"] = self._read_total(self._sensor_map.get("pv_today", ""))
        buy, peak = self._tariff_price(now)
        added = self.ledger.reconcile(
            now.date(), counted,
            buy_price=buy, sell_price=_safe_float(data.get("rce_sell_price")), is_peak=peak,
            elapsed_min=(now - dt_util.start_of_local_day(now)).total_seconds() / 60,
            battery=self._has_battery,
            mppt_weights=tuple(
                self._read_power(eid) for i in range(1, 5)
                if (eid := self._sensor_map.get(f"pv{i}_power"))
            ),
        )
        if added:
            _LOGGER.info(
                "Energy ledger: filled a data gap from the counters — %s",
                ", ".join(f"{k} {v:.2f} kWh" for k, v in added.items() if v > 0.01),
            )

    def _note_morning_forecast(self, now: datetime, data: dict[str, Any]) -> None:
        """Once a day (from 8:00): the PV forecast the day is compared with later — in every
        house, also without a battery or its plan."""
        today = now.date()
        if not 8 <= now.hour < 16 or not self.ledger.has_day(today) or "pv_forecast_morning" in self.ledger.day(today):
            return
        forecast = _safe_float(data.get("pv_forecast_today_total"))
        if forecast > 0:
            self.ledger.set_value(today, "pv_forecast_morning", forecast)

    def _note_plan_full_time(self, now: datetime, data: dict[str, Any]) -> None:
        """Once a day (first plan from 8:00): when the plan expects the battery full
        from the sun, and the PV forecast it had — compared later with the real time."""
        if now.hour < 8 or now.hour >= 16:
            return
        today = self.ledger.day(now.date())
        # Kept once a day; a "not full" from before v1.69.1 (99 % threshold vs the plan's
        # level grid topping out at ~98 %) is retried until noon
        if "plan_full_at_min" in today and not (today["plan_full_at_min"] == -1 and now.hour < 12):
            return
        ctrl = self._strategy_controller
        plan = getattr(ctrl, "_arb_plan", None) if ctrl else None
        params = getattr(ctrl, "_arb_params", None) if ctrl else None
        if plan is None or not plan.hours or params is None:
            return
        day_key = now.strftime("%Y-%m-%d")
        if not plan.hours[0].start.startswith(day_key):
            return
        full = -1.0
        for hp in plan.hours:
            if not hp.start.startswith(day_key):
                break
            if hp.soc_end >= params.max_soc - 3.0:  # the plan's SOC levels top out a step below 100
                t = datetime.strptime(hp.start, "%Y-%m-%d %H:%M") + timedelta(minutes=params.slot_minutes)
                full = float(t.hour * 60 + t.minute)
                break
        self.ledger.set_value(now.date(), "plan_full_at_min", full)
        self.ledger.set_value(now.date(), "plan_made_min", float(now.hour * 60 + now.minute))
        self.ledger.set_value(now.date(), "pv_forecast_morning", _safe_float(data.get("pv_forecast_today_total")))

    async def _async_refresh_pv_calibration(self, now: datetime) -> None:
        """Learn this installation's PV forecast confidence (per sky class) from its
        history: the ledger's morning forecast vs the day's PV, plus a recorder
        backfill (forecast sensor statistics vs PV power) for the days before."""
        from . import pv_calibration as pc

        today = now.date()
        rows: dict[date, tuple[date, float, float]] = {}
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.statistics import statistics_during_period

            fc_id = er.async_get(self.hass).async_get_entity_id(
                "sensor", DOMAIN, f"{DOMAIN}_{self.entry.entry_id}_pv_forecast_today_total"
            )
            pv_id = self._sensor_map.get("pv_power") or SENSOR_PV_POWER
            if fc_id:
                stats = await get_instance(self.hass).async_add_executor_job(
                    statistics_during_period, self.hass, dt_util.as_utc(now - timedelta(days=90)), None,
                    {fc_id, pv_id}, "hour", None, {"state", "mean"},
                )

                def hours(sid: str, field: str) -> list[tuple[date, int, float]]:
                    out = []
                    for row in stats.get(sid, []):
                        ts, val = row.get("start"), row.get(field)
                        if ts is None or val is None:
                            continue
                        t = dt_util.as_local(dt_util.utc_from_timestamp(ts) if isinstance(ts, (int, float)) else ts)
                        out.append((t.date(), t.hour, float(val)))
                    return out

                for r in pc.daily_rows(hours(fc_id, "state"), hours(pv_id, "mean"), today):
                    rows[r[0]] = r
        except Exception as err:  # noqa: BLE001 — no recorder / statistics
            _LOGGER.debug("PV calibration backfill unavailable: %s", err)
        if self.ledger is not None:
            for r in self.ledger.forecast_rows(today):
                rows[r[0]] = r  # the ledger's own record beats the backfill
        model = pc.learn(list(rows.values()))
        model["updated"] = now.isoformat(timespec="minutes")
        self.pv_calibration = model
        if self._strategy_controller is not None:
            self._strategy_controller.pv_calibration = model

    async def async_rebuild_ledger_day(self, day: date) -> dict[str, Any]:
        """Rebuild a day of the energy ledger from recorder history, then fill its
        gaps from the lifetime counters at the start and end of that day."""
        ledger = self.ledger
        ok = await ledger.async_backfill_day(
            day, self._ledger_entities(), self._ledger_price_at, self._battery_capacity_kwh())
        if not ok:
            return {"rebuilt": False}
        counters = {k: e for k, e in self._lifetime_counters().items() if e}
        start = dt_util.start_of_local_day(day)
        now = dt_util.now()
        end = min(start + timedelta(days=1), now)
        at_start = await self._async_totals_at_midnight(list(counters.values()), start)
        if end >= now:
            at_end = {e: v for e in counters.values() if (v := self._read_total(e)) is not None}
        else:
            at_end = await self._async_totals_at_midnight(list(counters.values()), end)
        counted = {
            k: at_end[e] - at_start[e] for k, e in counters.items()
            if e in at_start and e in at_end and at_end[e] >= at_start[e]
        }
        added: dict[str, float] = {}
        if counted:
            # One aggregate interval at the day's average prices
            buy, peak = self._tariff_price(start + timedelta(hours=12))
            v = ledger.day(day)
            exp = v.get("export", 0.0)
            sell = v.get("export_revenue", 0.0) / exp if exp > 0.05 else 0.0
            added = ledger.reconcile(
                day, counted, buy_price=buy, sell_price=sell, is_peak=False,
                elapsed_min=(end - start).total_seconds() / 60,
                battery=self._has_battery,
            )
        # Money of the export hour by hour: meter kWh × RCE of that hour from PSE (the
        # same prices as the prosumer deposit) — a gap priced at the day's average
        # sold midday energy at the morning's prices
        revenue = await self._async_export_revenue_by_hour(day, start, end)
        if revenue is not None:
            ledger.set_value(day, "export_revenue", revenue)
        if day == now.date():
            self._reconcile_base_day = None  # re-read the midnight baseline on the next tick
        await ledger.async_save(force=True)
        return {"rebuilt": True, "gap_filled": {k: round(x, 2) for k, x in added.items()},
                "summary": EnergyLedger.summarise(ledger.day(day))}

    async def _async_export_revenue_by_hour(
        self, day: date, start: datetime, end: datetime
    ) -> float | None:
        """Σ hourly export (grid meter statistics) × max(RCE, 0) × 1.23 for one day."""
        export_id = self._sensor_map.get("total_energy_export", "")
        if not export_id:
            return None
        try:
            from . import prosumer_deposit as pd
            from .deposit_service import get_tracker

            tracker = get_tracker(self.hass)
            rce = pd.hourly_rce(await tracker._rce_month(pd.month_key(day), dt_util.now()))
            hours = [(t, k) for t, k in await tracker._hours(export_id, start) if t.date() == day]
        except Exception as err:  # noqa: BLE001 — recorder / PSE unavailable
            _LOGGER.debug("Export revenue by hour unavailable: %s", err)
            return None
        if not hours or any(t not in rce for t, k in hours if k > 0):
            return None
        return round(sum(k * max(rce[t], 0.0) / 1000 * RCE_PROSUMER_COEFFICIENT for t, k in hours), 2)

    def _ledger_entities(self) -> dict[str, str]:
        m = self._sensor_map
        battery = {"bat": m.get("battery_power", ""), "soc": m.get("battery_soc", "")}
        return {
            "pv": m.get("pv_power", ""),
            "grid": m.get("grid_power", ""),
            **(battery if self._has_battery else {}),
            "import_total": m.get("total_energy_import", ""),
            "export_total": m.get("total_energy_export", ""),
            "rce": SENSOR_RCE_PRICE,
            **{f"pv{i}": m.get(f"pv{i}_power", "") for i in range(1, 5) if m.get(f"pv{i}_power")},
        }

    async def _async_update_forecasts(self, data: dict[str, Any]) -> None:
        """Open-Meteo PV forecast per plane replaces Forecast.Solar totals; load model refresh.

        settings "pv_forecast_source": "auto" (default — Open-Meteo when the PV
        strings are configured) / "open_meteo" / "forecast_solar".
        """
        settings = self._forecast_settings
        source = str(settings.get("pv_forecast_source") or "auto")
        now = dt_util.now()

        pv = self.pv_forecaster
        if source != "forecast_solar":
            # The first cycle after a restart: the forecast is corrected with the measured days
            await self.ledger.async_load()
            await pv.async_refresh(
                settings.get("pv_string_config"), self.ledger,
                api_key=str(settings.get("open_meteo_api_key") or ""),
            )
        for key in ("pv_forecast_today_total", "pv_forecast_remaining_today_total",
                    "pv_forecast_tomorrow_total", "pv_forecast_power_now_total"):
            data[f"{key}_fs"] = data.get(key)  # Forecast.Solar kept for comparison
        if source != "forecast_solar" and pv.available:
            data["pv_forecast_today_total"] = round(pv.day_total(now.date()), 2)
            data["pv_forecast_remaining_today_total"] = round(pv.remaining_today(now), 2)
            data["pv_forecast_tomorrow_total"] = round(pv.day_total(now.date() + timedelta(days=1)), 2)
            data["pv_forecast_power_now_total"] = round(pv.power_now_w(now))
            data["pv_forecast_source"] = "open_meteo"
            data["pv_forecast_status"] = pv.status(now)
        else:
            data["pv_forecast_source"] = "forecast_solar"
            data["pv_forecast_status"] = {"source": "forecast_solar", "error": pv.error}

        await self.load_forecaster.async_refresh(pv.daily_temps())
        data["load_forecast_status"] = self.load_forecaster.status()

    async def _async_update_ledger(self, raw: dict[str, Any], data: dict[str, Any]) -> None:
        """Feed this cycle into the ledger and publish today's KPIs + HEMS score."""
        ledger = self.ledger
        await ledger.async_load()
        now = dt_util.now()
        cap = self._battery_capacity_kwh()

        if not self._ledger_backfilled:
            # First run: rebuild days the ledger doesn't know yet (recorder keeps ~10)
            self._ledger_backfilled = True
            entities = self._ledger_entities()
            for back in range(10, -1, -1):
                day = now.date() - timedelta(days=back)
                if not ledger.has_day(day):
                    await ledger.async_backfill_day(day, entities, self._ledger_price_at, cap)
            await ledger.async_save(force=True)

        def num(key: str) -> float | None:
            value = raw.get(key)
            try:
                return float(value) if value is not None else None
            except (TypeError, ValueError):
                return None

        pv, bat, grid = num(SENSOR_PV_POWER), num(SENSOR_BATTERY_POWER), num(SENSOR_GRID_POWER_TOTAL)
        pv_known = pv is not None or is_grid_only(self.entry.data)
        if pv is None and grid is not None and not self._has_battery:
            # The inverter is silent, the meter is not: what is sold comes from the roof, what is
            # bought goes to the house — at least that much
            pv = max(grid, 0.0) if not pv_known else 0.0
        if pv is None or bat is None or grid is None:
            ledger.update_gap()
        else:
            if self._is_dynamic():
                buy = _safe_float(data.get("g13_buy_price"))
                peak = not data.get("g13_is_off_peak", True)
            else:
                buy, peak = self._tariff_price(now)
            self._is_peak = peak
            sun = self.hass.states.get("sun.sun")
            ledger.update(Sample(
                ts=now,
                pv_w=pv, bat_w=bat, grid_w=grid,
                soc=num(SENSOR_BATTERY_SOC),
                buy_price=buy,
                sell_price=_safe_float(data.get("rce_sell_price")),
                is_peak=peak,
                sun_up=sun is not None and sun.state == "above_horizon",
                import_total=self._read_total(self._sensor_map.get("total_energy_import", "")),
                export_total=self._read_total(self._sensor_map.get("total_energy_export", "")),
                mppt_w=tuple(
                    num(eid) for i in range(1, 5)
                    if (eid := self._sensor_map.get(f"pv{i}_power"))
                ),
                pv_known=pv_known,
            ), cap)
        self._note_morning_forecast(now, data)
        self._note_plan_full_time(now, data)
        if not self.license_manager.has_feature(FEATURE_PV_CALIBRATION):
            # FREE: the planner uses the uncalibrated per-plane forecast
            self._pv_cal_ts = -1e9  # learn right away once the license allows it
            if self.pv_calibration is not None:
                self.pv_calibration = None
                if self._strategy_controller is not None:
                    self._strategy_controller.pv_calibration = None
        elif time.monotonic() - getattr(self, "_pv_cal_ts", -1e9) > 6 * 3600:
            self._pv_cal_ts = time.monotonic()
            self.hass.async_create_task(self._async_refresh_pv_calibration(now))
        if pv is not None and time.monotonic() - self._reconcile_ts > 600:
            self._reconcile_ts = time.monotonic()
            await self._async_reconcile_ledger(now, data)
        await ledger.async_save()

        kpi = EnergyLedger.summarise(ledger.day(now.date()))
        # PV vs forecast so far (not vs the whole day — that's always low in the morning)
        f_total = _safe_float(data.get("pv_forecast_today_total"))
        f_left = _safe_float(data.get("pv_forecast_remaining_today_total"))
        f_so_far = max(0.0, f_total - f_left)
        # a production not seen for a while tells nothing about the forecast
        pv_seen = kpi["pv_unknown_h"] <= PV_UNKNOWN_SHARE * (kpi["coverage_h"] + kpi["pv_unknown_h"])
        pv_vs_fc = round(min(100.0, kpi["pv_kwh"] / f_so_far * 100), 1) if f_so_far >= 0.5 and pv_seen else None
        data["pv_forecast_accuracy_today"] = pv_vs_fc if pv_vs_fc is not None else 0.0
        data["pv_forecast_so_far_kwh"] = round(f_so_far, 2)
        score = EnergyLedger.score(kpi, pv_vs_fc)

        data["energy_today"] = kpi
        data["hems_score"] = score["score"]
        data["hems_score_details"] = {**score, "kpi": kpi}
        cost, revenue = kpi["import_cost_pln"], kpi["export_revenue_pln"]
        data["energy_import_cost_today"] = cost
        data["energy_export_revenue_today"] = revenue
        data["energy_savings_today"] = kpi["savings_pln"]
        # Without a grid meter both are unknown, and so is the balance
        data["energy_net_balance_today"] = None if cost is None or revenue is None else round(revenue - cost, 2)
        # Ledger-based values replace the older approximations
        for key, share in (("goodwe_autarky_today", "autarky_pct"),
                           ("goodwe_self_consumption_today", "self_consumption_pct")):
            data[key] = kpi[share] if kpi[share] is not None else 0.0 if pv_seen else None
        data["goodwe_home_consumption_from_pv_today"] = kpi["pv_to_home_kwh"]
        data["load_day_kwh"] = kpi["load_day_kwh"]
        data["load_night_kwh"] = kpi["load_night_kwh"]
        data["load_pv_to_home_kwh"] = kpi["pv_to_home_kwh"]

    @staticmethod
    def _hide_unmeasured(data: dict[str, Any]) -> None:
        """Without a grid meter everything about the house and the grid is unknown, not zero."""
        if data.get("grid_metered"):
            return
        for key in _NEEDS_GRID_METER:
            if key in data:
                data[key] = None
        if data.get("hems_score_details"):
            # What is left is the PV forecast's accuracy — no mark for the house
            data["hems_score"] = None
            data["hems_score_details"] = {**data["hems_score_details"], "score": None, "label": None}

    # ── Alerts & daily report ────────────────────────────────────

    async def _async_evaluate_alerts(self, raw: dict[str, Any], computed: dict[str, Any]) -> None:
        ctrl = self._strategy_controller
        em = ctrl.energy_manager if ctrl else None
        status = computed.get("autopilot_status") or {}
        arb = status.get("arbitrage") if isinstance(status, dict) else None
        hours = (arb or {}).get("hours") or []
        params = getattr(ctrl, "_arb_params", None) if ctrl else None
        context = {
            "grid_only": is_grid_only(self.entry.data),
            "has_battery": self._has_battery,
            "is_peak": self._is_peak,
            "autopilot_active": bool(ctrl and getattr(self, "_autopilot_ran", False)),
            "manual_hold": bool(ctrl and ctrl.manual_hold_active),
            "intent": getattr(em, "intent", None),
            "plan_action": hours[0].get("action") if hours else None,
            "peak_floor_soc": getattr(params, "peak_floor_soc", 5),
            "control_unavailable_since": getattr(em, "_control_unavailable_since", 0.0) if em else 0.0,
            "autopilot_error": status.get("error") if isinstance(status, dict) else None,
            "report_time": self._daily_report_time(),
            "report_builder": lambda: self._build_daily_report(computed, arb),
        }
        active = await self.alerts.async_evaluate({**raw, **computed}, context)
        computed["active_alerts"] = len(active)
        computed["alerts_active"] = [a.as_panel() for a in active]

    def _daily_report_time(self) -> datetime:
        """5 min after today's last expensive tariff hour (21:05 on days without peaks)."""
        today = dt_util.start_of_local_day()
        last_peak_end = None
        for hour in range(6, 24):
            moment = today + timedelta(hours=hour)
            if self._tariff_price(moment)[1]:
                last_peak_end = moment + timedelta(hours=1)
        base = last_peak_end if last_peak_end and last_peak_end.hour >= 15 else today + timedelta(hours=21)
        return base + timedelta(minutes=5)

    def _build_daily_report(self, data: dict[str, Any], arb: dict[str, Any] | None) -> tuple[str, str]:
        def n(value: float, digits: int = 1) -> str:
            return f"{value:.{digits}f}".replace(".", ",")

        kpi = data.get("energy_today") or {}
        details = data.get("hems_score_details") or {}
        score, label = details.get("score"), details.get("label")
        now = dt_util.now()
        title = f"Raport dnia {now.day}.{now.month:02d}"
        if score is not None:
            title += f" — HEMS {score}/100 ({label})"
        if kpi.get("load_kwh", 0) is None:
            lines = [
                f"☀️ PV {n(kpi.get('pv_kwh', 0))} kWh",
                "🔌 Zużycie domu i wymiana z siecią: brak pomiaru (instalacja bez licznika sieci)",
            ]
        else:
            balance = kpi.get("export_revenue_pln", 0) - kpi.get("import_cost_pln", 0)
            lines = [
                f"☀️ PV {n(kpi.get('pv_kwh', 0))} kWh · 🏠 zużycie {n(kpi.get('load_kwh', 0))} kWh",
                (f"🔌 Kupiono {n(kpi.get('import_kwh', 0))} kWh za {n(kpi.get('import_cost_pln', 0), 2)} zł · "
                 f"sprzedano {n(kpi.get('export_kwh', 0))} kWh za {n(kpi.get('export_revenue_pln', 0), 2)} zł"),
                (f"💰 Bilans {'+' if balance >= 0 else ''}{n(balance, 2)} zł · "
                 f"oszczędność {n(kpi.get('savings_pln', 0), 2)} zł vs. bez instalacji"),
            ]
        extras = []
        if kpi.get("peak_battery_pct") is not None:
            source = "z baterii" if self._has_battery else "bez sieci"
            extras.append(f"szczyt {source} {kpi['peak_battery_pct']:.0f}%")
        if kpi.get("autarky_pct") is not None:
            extras.append(f"autarkia {kpi['autarky_pct']:.0f}%")
        if extras:
            lines.append(("🔋 " if self._has_battery else "🏠 ") + " · ".join(extras))
        if arb:
            plan = []
            if arb.get("charge_start"):
                plan.append(f"ładowanie z sieci od {arb['charge_start']}")
            if arb.get("next_peak"):
                plan.append(f"szczyt {arb['next_peak']}")
            if plan:
                lines.append("📅 Plan: " + " · ".join(plan))
        active = self.alerts.active
        lines.append(f"⚠️ Aktywne alerty: {len(active)}" if active else "✅ Bez aktywnych alertów")
        return title, "\n".join(lines)

    def _normalize_rce(self, raw: dict[str, Any]) -> None:
        """RCE PSE prices → market PLN/MWh (its gross / PLN/kWh options, see rce_units)."""
        from .rce_units import market_scale, unit_scale

        scale, unit = market_scale(self.hass), unit_scale(self.hass)
        self._rce_scale = scale
        if scale == 1.0 and unit == 1.0:
            return
        for eid in (SENSOR_RCE_PRICE, SENSOR_RCE_NEXT_PERIOD, SENSOR_RCE_PREV_PERIOD,
                    SENSOR_RCE_AVG_TODAY, SENSOR_RCE_MIN_TODAY, SENSOR_RCE_MAX_TODAY,
                    SENSOR_RCE_MEDIAN_TODAY, SENSOR_RCE_PRICE_TOMORROW, SENSOR_RCE_AVG_TOMORROW,
                    SENSOR_RCE_CHEAP_WINDOW_AVG, SENSOR_RCE_EXPENSIVE_WINDOW_AVG,
                    SENSOR_RCE_SELL_PROSUMER):
            value = raw.get(eid)
            if value is None:
                continue
            try:
                raw[eid] = float(value) * (unit if eid == SENSOR_RCE_SELL_PROSUMER else scale)
            except (TypeError, ValueError):
                continue

    def _read_source_sensors(self) -> dict[str, Any]:
        """Read current values from HA state machine.

        Two-pass approach:
        1. Read all fixed SOURCE_SENSORS (RCE, forecast, ENTSO-E, etc.)
        2. Read all sensor_map entries (brand-specific entity IDs)

        Sensor_map entries are stored with their canonical key (e.g. "pv_power")
        AND with the actual entity_id for backward compatibility.
        """
        data: dict[str, Any] = {}

        # Pass 1: Fixed sensors (non-inverter: RCE, forecast, ENTSO-E, etc.)
        for entity_id in SOURCE_SENSORS:
            state = self.hass.states.get(entity_id)
            if state is not None and state.state not in ("unknown", "unavailable"):
                data[entity_id] = state.state
            else:
                data[entity_id] = None

        # Pass 2: sensor_map — brand-specific entity IDs
        # This overrides fixed sensors when a sensor_map entry maps to the
        # same canonical key. E.g. sensor_map["pv_power"] = "sensor.sofarsolar_pv_power"
        # will be accessible as data["sensor.sofarsolar_pv_power"] AND as
        # the canonical SENSOR_* constant if it matches.
        for key, entity_id in self._sensor_map.items():
            if not entity_id:
                continue
            state = self.hass.states.get(entity_id)
            val = state.state if state and state.state not in ("unknown", "unavailable") else None
            if val is not None and key in _POWER_KEYS:
                watts = state_watts(state)
                # Only a reading in kW is rewritten, the others stay as the inverter sent them
                val = val if watts is None or watts == _safe_float(val) else str(watts)
            # Store under the mapped entity_id
            data[entity_id] = val
            # Also store under the canonical SENSOR_* constant so that
            # _compute_derived() works without changes.
            canonical = _SENSOR_MAP_TO_CANONICAL.get(key)
            if canonical:
                data[canonical] = val

        brand = self.entry.data.get(CONF_INVERTER_BRAND)
        if brand == INVERTER_BRAND_GROWATT:
            from . import growatt_ha

            # One sensor per direction: no single entity to map for the grid and the battery
            for key, watts in growatt_ha.flows(self.hass, self._has_battery).items():
                if not self._sensor_map.get(key):
                    data[_SENSOR_MAP_TO_CANONICAL[key]] = None if watts is None else str(round(watts))

        if not self._has_battery:
            data.update(dict.fromkeys(_BATTERY_SOURCES))
            data[SENSOR_BATTERY_POWER] = "0"
            if data.get(SENSOR_PV_POWER) is None and _inverter_asleep(self.hass):
                data[SENSOR_PV_POWER] = "0"

        self._read_unsigned_meter(data)

        # Pass 3: Synthetic sensors — compute missing grid/load from available data
        # Sofar/Solarman has no dedicated grid_power or load_power sensor.
        # grid_power = sum(V_phase * I_pcc) per phase (PCC = Point of Common Coupling)
        # load_power = pv_power + battery_power - grid_power (energy balance)
        self._synthesize_missing_sensors(data)

        return data

    def _synthesize_missing_sensors(self, data: dict[str, Any]) -> None:
        """Compute synthetic sensors when native sensors are unavailable.

        Called after Pass 2 (sensor_map). Fills in:
        - SENSOR_GRID_POWER_TOTAL from per-phase V×I (Sofar PCC sensors)
        - SENSOR_LOAD_TOTAL from energy balance
        - Per-phase power (power_l1/l2/l3)

        Sign conventions (matching GoodWe / panel.js expectations):
        - grid_power: +export / -import (panel.js inverts with -1×)
        - battery_power: +charging / -discharging
            Sofar uses opposite: -charging / +discharging → we invert
        - load_power: always positive
        """
        pv = _safe_float(data.get(SENSOR_PV_POWER))
        batt = _safe_float(data.get(SENSOR_BATTERY_POWER))

        # ── Detect brand for grid V×I sign convention ──
        is_sofar = any(
            "sofarsolar" in str(self._sensor_map.get(k, ""))
            for k in ("pv_power", "battery_power", "battery_soc")
        )
        # Note: Sofar battery_power uses SAME convention as GoodWe:
        # positive = discharge, negative = charge

        # ── Synthetic grid_power from V × I per phase ──
        # (a meter without a sign has none in its currents either — its unknown stays unknown)
        if data.get(SENSOR_GRID_POWER_TOTAL) is None and not self._unsigned_grid:
            v_keys = ["voltage_l1", "voltage_l2", "voltage_l3"]
            i_keys = ["current_l1", "current_l2", "current_l3"]
            grid_total = 0.0
            has_any_phase = False
            measured = False
            phase_powers = []
            for vk, ik in zip(v_keys, i_keys):
                v_eid = self._sensor_map.get(vk, "")
                i_eid = self._sensor_map.get(ik, "")
                v_val = _safe_float(data.get(v_eid)) if v_eid else 0.0
                i_val = _safe_float(data.get(i_eid)) if i_eid else 0.0
                measured = measured or (v_val > 100 and bool(i_eid) and data.get(i_eid) is not None)
                # Minimum 100V to filter garbage data (0.7V etc.)
                if v_val > 100 and abs(i_val) > 0.01:
                    phase_p = v_val * i_val
                    grid_total += phase_p
                    has_any_phase = True
                    phase_powers.append(phase_p)
                else:
                    phase_powers.append(0.0)

            if has_any_phase:
                # Sofar PCC: positive I = import → negate for GoodWe convention (+export)
                grid_for_store = pcc_to_meter(grid_total, is_sofar)
                data[SENSOR_GRID_POWER_TOTAL] = str(round(grid_for_store))
                _LOGGER.debug(
                    "Synthetic grid_power from V×I: %.0f W (phases: %s, sofar=%s)",
                    grid_for_store, phase_powers, is_sofar,
                )
                # Also fill per-phase power if missing
                phase_canonical = [SENSOR_GRID_POWER_L1, SENSOR_GRID_POWER_L2, SENSOR_GRID_POWER_L3]
                for canon, pp in zip(phase_canonical, phase_powers):
                    if data.get(canon) is None:
                        data[canon] = str(round(pp))
            elif measured:
                data[SENSOR_GRID_POWER_TOTAL] = "0"  # the meter works: nothing flows

        # ── Synthetic load_power from energy balance ──
        # Without the grid there is no balance: the house may draw any power from it
        if data.get(SENSOR_LOAD_TOTAL) is None and data.get(SENSOR_GRID_POWER_TOTAL) is not None:
            grid = _safe_float(data.get(SENSOR_GRID_POWER_TOTAL))
            # GoodWe convention: grid+ = export, grid- = import
            # Energy balance: load = PV + battery_discharge + grid_import - grid_export
            #   battery+ = discharge, grid+ = export
            #   load = pv + batt - grid
            load = pv + batt - grid
            if pv > 0 or abs(batt) > 10 or abs(grid) > 10:
                data[SENSOR_LOAD_TOTAL] = str(round(max(load, 0)))
                _LOGGER.debug(
                    "Synthetic load_power: %.0f W (pv=%.0f, batt=%.0f, grid=%.0f, sofar=%s)",
                    max(load, 0), pv, batt, grid, is_sofar,
                )

    def _read_ecowitt_sensors(self) -> dict[str, Any]:
        """Read Ecowitt local weather sensors via sensor_map."""
        data: dict[str, Any] = {"ecowitt_enabled": True}

        # Map of local_* sensor_map keys → ecowitt_* output keys
        ecowitt_keys = {
            "local_temp": "ecowitt_temp",
            "local_humidity": "ecowitt_humidity",
            "local_dewpoint": "ecowitt_dewpoint",
            "local_wind_speed": "ecowitt_wind_speed",
            "local_wind_gust": "ecowitt_wind_gust",
            "local_wind_direction": "ecowitt_wind_direction",
            "local_rain_rate": "ecowitt_rain_rate",
            "local_daily_rain": "ecowitt_daily_rain",
            "local_solar_radiation": "ecowitt_solar_radiation",
            "local_solar_lux": "ecowitt_solar_lux",
            "local_uv_index": "ecowitt_uv_index",
            "local_pressure": "ecowitt_pressure",
            "local_feels_like": "ecowitt_feels_like",
        }

        for map_key, out_key in ecowitt_keys.items():
            entity_id = self._sensor_map.get(map_key, "")
            if entity_id:
                state = self.hass.states.get(entity_id)
                if state and state.state not in ("unknown", "unavailable"):
                    data[out_key] = _safe_float(state.state)
                else:
                    data[out_key] = None
            else:
                data[out_key] = None

        return data

    def _compute_battery(
        self, data: dict[str, Any], raw: dict[str, Any], soc: float, load: float
    ) -> None:
        """Stored energy, runtime and battery health (all None without a battery)."""
        if not self._has_battery:
            data.update(dict.fromkeys((
                "goodwe_battery_energy_available", "goodwe_battery_runtime", "battery_soh",
                "battery_charge_limit_a", "battery_discharge_limit_a", "battery_health_score",
            )))
            return
        capacity_kwh = self._battery_capacity_kwh()
        data[CAPACITY_KEY] = capacity_kwh  # for the planner, the AI and the services: capacity_in()
        data["goodwe_battery_energy_available"] = round(
            (soc - DEFAULT_BATTERY_MIN_SOC) / 100 * capacity_kwh, 2
        )
        data["goodwe_battery_runtime"] = (
            round(data["goodwe_battery_energy_available"] / (load / 1000), 1)
            if load > 0 else 0.0
        )
        soh = _safe_float(raw.get(SENSOR_BATTERY_SOH), 100.0)
        data["battery_soh"] = soh
        data["battery_charge_limit_a"] = _safe_float(raw.get(SENSOR_BATTERY_CHARGE_LIMIT))
        data["battery_discharge_limit_a"] = _safe_float(raw.get(SENSOR_BATTERY_DISCHARGE_LIMIT))
        if soh >= 90:
            data["battery_health_score"] = "good"
        elif soh >= 70:
            data["battery_health_score"] = "warning"
        else:
            data["battery_health_score"] = "critical"

    def _compute_derived(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Compute all HEMS derived sensors."""
        now = datetime.now()
        data: dict[str, Any] = {}

        # —— Grid directional power ——
        meter = _safe_float(raw.get(SENSOR_GRID_POWER_TOTAL))
        # Canonical grid power: + export / − import (grid_sign.py)
        data["grid_import_power"], data["grid_export_power"] = split_grid_power(meter)

        # —— Synthetic sensors for brands without native load/grid ——
        # These become HA entities: sensor.smarting_home_*_load_power_computed etc.
        load_raw = _safe_float(raw.get(SENSOR_LOAD_TOTAL))
        data["synthetic_load_power"] = round(load_raw) if load_raw > 0 else None
        data["synthetic_grid_power"] = round(meter) if raw.get(SENSOR_GRID_POWER_TOTAL) is not None else None
        data["synthetic_battery_power"] = (
            round(_safe_float(raw.get(SENSOR_BATTERY_POWER)))
            if self._has_battery and raw.get(SENSOR_BATTERY_POWER) is not None else None
        )
        # Grid frequency — pass through if we computed it
        f_avg = _safe_float(raw.get(SENSOR_GRID_FREQUENCY_L1))
        data["synthetic_grid_frequency"] = round(f_avg, 2) if f_avg > 0 else None

        # —— PV surplus ——
        pv_power = _safe_float(raw.get(SENSOR_PV_POWER))
        load = _safe_float(raw.get(SENSOR_LOAD_TOTAL))
        data["hems_pv_surplus_power"] = (
            max(pv_power - load, 0) if raw.get(SENSOR_LOAD_TOTAL) is not None or pv_power <= 0 else None
        )

        # —— Battery calculations ——
        soc = _safe_float(raw.get(SENSOR_BATTERY_SOC))
        data["has_battery"] = self._has_battery
        self._compute_battery(data, raw, soc, load)

        # —— Grid frequency average ——
        f1 = _safe_float(raw.get(SENSOR_GRID_FREQUENCY_L1))
        f2 = _safe_float(raw.get(SENSOR_GRID_FREQUENCY_L2))
        f3 = _safe_float(raw.get(SENSOR_GRID_FREQUENCY_L3))
        freqs = [f for f in [f1, f2, f3] if f > 0]
        data["goodwe_grid_frequency_average"] = (
            round(sum(freqs) / len(freqs), 2) if freqs else 0.0
        )

        # —— Load balance ——
        l1 = _safe_float(raw.get(SENSOR_LOAD_L1))
        l2 = _safe_float(raw.get(SENSOR_LOAD_L2))
        l3 = _safe_float(raw.get(SENSOR_LOAD_L3))
        loads = [l1, l2, l3]
        data["goodwe_load_balance_difference"] = (
            max(loads) - min(loads) if all(load_val > 0 for load_val in loads) else 0
        )

        # —— Active loads count ——
        active = sum(1 for load_val in loads if load_val > 100)
        data["hems_active_loads"] = f"{active}/3"

        # —— Tariff zone ——
        if self._is_dynamic():
            tariff_data = self._compute_dynamic_tariff(raw)
        else:
            tariff_data = self._compute_g13(now)
        data.update(tariff_data)

        # —— Tariff config for AI prompts ——
        data["tariff_type"] = TariffType.DYNAMIC if self._is_dynamic() else self._tariff
        data["energy_provider"] = self._provider()

        # —— RCE calculations ——
        if self._rce_enabled:
            rce_data = self._compute_rce(raw, tariff_data)
            data.update(rce_data)

        # —— Forecast totals ——
        fp1 = _safe_float(raw.get(SENSOR_FORECAST_POWER_1))
        fp2 = _safe_float(raw.get(SENSOR_FORECAST_POWER_2))
        data["pv_forecast_power_now_total"] = fp1 + fp2

        ft1 = _safe_float(raw.get(SENSOR_FORECAST_TODAY_1))
        ft2 = _safe_float(raw.get(SENSOR_FORECAST_TODAY_2))
        data["pv_forecast_today_total"] = round(ft1 + ft2, 2)

        fr1 = _safe_float(raw.get(SENSOR_FORECAST_REMAINING_1))
        fr2 = _safe_float(raw.get(SENSOR_FORECAST_REMAINING_2))
        data["pv_forecast_remaining_today_total"] = round(fr1 + fr2, 2)

        fm1 = _safe_float(raw.get(SENSOR_FORECAST_TOMORROW_1))
        fm2 = _safe_float(raw.get(SENSOR_FORECAST_TOMORROW_2))
        data["pv_forecast_tomorrow_total"] = round(fm1 + fm2, 2)

        # —— Forecast accuracy ——
        pv_gen = _safe_float(raw.get(SENSOR_PV_GENERATION_TODAY))
        forecast_today = data["pv_forecast_today_total"]
        if forecast_today > 0 and pv_gen > 0:
            data["pv_forecast_accuracy_today"] = round(
                min(pv_gen / forecast_today * 100, 100), 1
            )
        else:
            data["pv_forecast_accuracy_today"] = 0.0

        # —— Autarky & self-consumption ——
        load_today = _safe_float(raw.get(SENSOR_LOAD_TODAY))

        # Grid import/export daily — read from sensor_map (inverter-specific)
        grid_import_entity = (
            self._sensor_map.get("grid_import_today")
            or DEFAULT_SENSOR_MAP.get("grid_import_today", "")
        )
        grid_export_entity = (
            self._sensor_map.get("grid_export_today")
            or DEFAULT_SENSOR_MAP.get("grid_export_today", "")
        )

        def _read_entity(entity_id: str) -> float:
            if not entity_id:
                return 0.0
            state = self.hass.states.get(entity_id)
            if state and state.state not in ("unknown", "unavailable"):
                return _safe_float(state.state)
            return 0.0

        grid_import_raw = _read_entity(grid_import_entity)
        grid_export_raw = _read_entity(grid_export_entity)

        # ── Midnight correction for GoodWe "daily" sensors ──
        # GoodWe resets daily sensors at inverter wake-up (sunrise), not midnight.
        # We snapshot values at midnight and subtract to get true "today" values.
        today_str = now.strftime("%Y-%m-%d")
        if self._grid_baseline_date and self._grid_baseline_date != today_str:
            # New day detected — set baselines to last known raw values
            # (these are yesterday's end-of-day totals still reported by GoodWe)
            self._grid_import_baseline = grid_import_raw
            self._grid_export_baseline = grid_export_raw
            self._grid_baseline_date = today_str
            _LOGGER.debug(
                "Grid midnight baseline set: import=%.1f, export=%.1f",
                self._grid_import_baseline, self._grid_export_baseline,
            )
        elif not self._grid_baseline_date:
            self._grid_baseline_date = today_str
            # First run — no baseline, assume raw values are correct for today
            self._grid_import_baseline = 0.0
            self._grid_export_baseline = 0.0

        # Detect GoodWe natural reset: raw value drops significantly below baseline
        if grid_import_raw < self._grid_import_baseline * 0.5:
            self._grid_import_baseline = 0.0
        if grid_export_raw < self._grid_export_baseline * 0.5:
            self._grid_export_baseline = 0.0

        # Apply correction: today = raw - baseline
        grid_import = max(0.0, grid_import_raw - self._grid_import_baseline)
        grid_export = max(0.0, grid_export_raw - self._grid_export_baseline)

        # Preferred: grid-meter lifetime totals − midnight snapshot
        base = self._grid_totals_baseline
        if self._grid_totals_active and base:
            imp_now = self._read_total(base["import_eid"])
            exp_now = self._read_total(base["export_eid"])
            if imp_now is not None and exp_now is not None:
                grid_import = max(0.0, imp_now - base["import"])
                grid_export = max(0.0, exp_now - base["export"])
        data["grid_import_daily"] = round(grid_import, 2)
        data["grid_export_daily"] = round(grid_export, 2)

        if load_today > 0:
            home_from_pv = max(pv_gen - grid_export, 0) if pv_gen > 0 else 0
            data["goodwe_autarky_today"] = round(
                max(0, (1 - grid_import / load_today)) * 100, 1
            ) if load_today > 0 else 0.0
            data["goodwe_self_consumption_today"] = round(
                (home_from_pv / pv_gen * 100) if pv_gen > 0 else 0, 1
            )
            data["goodwe_home_consumption_from_pv_today"] = round(home_from_pv, 2)
        else:
            home_from_pv = 0.0
            data["goodwe_autarky_today"] = 0.0
            data["goodwe_self_consumption_today"] = 0.0
            data["goodwe_home_consumption_from_pv_today"] = 0.0

        data["goodwe_net_grid_today"] = round(grid_import - grid_export, 2)

        # —— Day/Night energy accumulation (server-side) ——
        day_night = self._accumulate_day_night(load, load_today, home_from_pv)
        data.update(day_night)

        # —— Inverter thermal (dual sensor) ——
        temp_air = _safe_float(raw.get(SENSOR_INVERTER_TEMP))
        temp_radiator = _safe_float(raw.get(SENSOR_INVERTER_TEMP_RADIATOR))
        data["inverter_temp_radiator"] = temp_radiator
        max_temp = max(temp_air, temp_radiator)
        if max_temp >= 65:
            data["inverter_thermal_status"] = "critical"
        elif max_temp >= 55:
            data["inverter_thermal_status"] = "hot"
        elif max_temp >= 45:
            data["inverter_thermal_status"] = "warm"
        else:
            data["inverter_thermal_status"] = "normal"

        # —— Grid power factor ——
        pf = _safe_float(raw.get(SENSOR_METER_POWER_FACTOR))
        data["grid_power_factor"] = round(pf, 3) if pf > 0 else None
        if pf >= 0.95:
            data["grid_quality"] = "excellent"
        elif pf >= 0.90:
            data["grid_quality"] = "good"
        elif pf > 0:
            data["grid_quality"] = "poor"
        else:
            data["grid_quality"] = "unknown"

        # —— Backup / UPS status ——
        backup_load_w = _safe_float(raw.get(SENSOR_BACKUP_LOAD))
        ups_pct = _safe_float(raw.get(SENSOR_UPS_LOAD))
        data["backup_load_w"] = backup_load_w
        data["ups_load_pct"] = ups_pct

        # —— Diagnostics ——
        diag_code = int(_safe_float(raw.get(SENSOR_DIAG_STATUS_CODE)))
        data["diag_status_code"] = diag_code
        # diag_status_code is a bitmap of operating states (e.g. "export limit set"),
        # not faults — errors are the inverter's error/warning codes
        codes = []
        for eid in ("sensor.error_codes", "sensor.goodwe_error_codes", "sensor.warning_code", "sensor.goodwe_warning_code"):
            st = self.hass.states.get(eid)
            if st is not None and st.state not in ("unknown", "unavailable"):
                codes.append(_safe_float(st.state))
        data["has_active_errors"] = any(c != 0 for c in codes)

        # —— EMS Mode (pass-through) ——
        ems_raw = raw.get(SENSOR_EMS_MODE)
        data["ems_mode"] = ems_raw if ems_raw else "unknown"

        # —— System status ——
        data["goodwe_system_status"] = self._compute_system_status(raw, soc)

        # —— HEMS recommendation ——
        data["hems_rce_recommendation"] = self._compute_recommendation(
            raw, data, soc, now
        )

        # —— License info ——
        data["license_valid"] = self.license_manager.is_valid
        data["license_tier"] = self.license_manager.tier.value
        # Gated features enabled for this install (panel: sensor license_tier → features)
        data["license_features"] = sorted(self.license_manager.features)
        data["license_free_legacy"] = self.license_manager.free_legacy

        return data

    def _accumulate_day_night(
        self,
        load_w: float,
        load_today_kwh: float,
        pv_to_home_kwh: float,
    ) -> dict[str, Any]:
        """Accumulate load energy into day/night buckets (server-side, 24/7).

        Cycle: midnight → midnight (24h).
        Day   = sunrise → sunset  (sun.sun above_horizon)
        Night = (00:00 → sunrise) + (sunset → 24:00)

        Both accumulators reset at midnight. Night is the SUM of the
        morning segment (00:00→sunrise) and evening segment (sunset→24:00)
        within the same calendar day.

        Calibrates against load_today from inverter for accuracy.
        """
        now_ts = time.monotonic()
        today_str = datetime.now().strftime("%Y-%m-%d")

        # ── Midnight reset ──
        # Reset BOTH accumulators at midnight — new 24h cycle begins.
        if self._accum_date and self._accum_date != today_str:
            _LOGGER.debug(
                "Day/night midnight reset: day=%.0f Ws, night=%.0f Ws",
                self._load_day_ws,
                self._load_night_ws,
            )
            self._load_day_ws = 0.0
            self._load_night_ws = 0.0
            self._accum_date = today_str
            # Reset timestamp to avoid a huge delta after date change
            self._last_load_ts = now_ts

        if not self._accum_date:
            self._accum_date = today_str

        # ── Determine if it's daytime ──
        sun_state = self.hass.states.get("sun.sun")
        is_day = sun_state is not None and sun_state.state == "above_horizon"

        # ── Accumulate energy ──
        # Night accumulates in two segments within the same day:
        #   1. Morning: 00:00 → sunrise (sun below horizon)
        #   2. Evening: sunset → 24:00 (sun below horizon)
        if self._last_load_ts is not None and load_w > 0:
            dt_sec = now_ts - self._last_load_ts
            if 0 < dt_sec < 120:  # Cap at 2 min to avoid spikes after sleep
                watt_sec = load_w * dt_sec
                if is_day:
                    self._load_day_ws += watt_sec
                else:
                    self._load_night_ws += watt_sec
        self._last_load_ts = now_ts

        # ── Calibrate against load_today from inverter ──
        # The inverter's load_today is the ground truth. Our accumulators
        # provide the day/night RATIO, which we apply to the inverter value.
        total_ws = self._load_day_ws + self._load_night_ws
        day_kwh = 0.0
        night_kwh = 0.0

        if total_ws > 0 and load_today_kwh > 0:
            day_ratio = self._load_day_ws / total_ws
            day_kwh = round(load_today_kwh * day_ratio, 2)
            night_kwh = round(load_today_kwh * (1 - day_ratio), 2)
        elif total_ws > 0:
            # No load_today yet — use raw accumulator values
            day_kwh = round(self._load_day_ws / 3_600_000, 2)
            night_kwh = round(self._load_night_ws / 3_600_000, 2)

        # ── PV-based fallback ──
        # If accumulators missed daytime (e.g. HA restart after sunset),
        # PV self-consumption is the physical minimum for day consumption
        if day_kwh == 0 and pv_to_home_kwh > 0 and load_today_kwh > 0:
            day_kwh = round(min(load_today_kwh, pv_to_home_kwh), 2)
            night_kwh = round(max(0, load_today_kwh - day_kwh), 2)

        # ── PV to home (server-side, for frontend) ──
        pv_to_home = round(pv_to_home_kwh, 2) if pv_to_home_kwh > 0 else 0.0

        return {
            "load_day_kwh": day_kwh,
            "load_night_kwh": night_kwh,
            "load_pv_to_home_kwh": pv_to_home,
        }

    def _compute_g13(self, now: datetime) -> dict[str, Any]:
        """Compute G13 tariff data."""
        data: dict[str, Any] = {}
        is_weekend = is_day_off(now.date())
        hour = now.hour
        is_winter = now.month in WINTER_MONTHS

        if is_weekend:
            data["g13_current_zone"] = G13Zone.OFF_PEAK
            data["g13_buy_price"] = G13_PRICES[G13Zone.OFF_PEAK]
            data["g13_is_afternoon_peak"] = False
            data["g13_is_off_peak"] = True
        else:
            schedule = G13_WINTER_SCHEDULE if is_winter else G13_SUMMER_SCHEDULE
            zone = G13Zone.OFF_PEAK  # default

            for (start, end), z in schedule.items():
                if start < end:
                    if start <= hour < end:
                        zone = z
                        break
                else:  # wraps midnight
                    if hour >= start or hour < end:
                        zone = z
                        break

            data["g13_current_zone"] = zone
            data["g13_buy_price"] = G13_PRICES[zone]
            data["g13_is_afternoon_peak"] = zone == G13Zone.AFTERNOON_PEAK
            data["g13_is_off_peak"] = zone == G13Zone.OFF_PEAK

        return data

    def _provider(self) -> str:
        """Energy provider: the panel's choice (settings, cached ≤ 5 min), else the config entry."""
        return str(
            (self._forecast_settings or {}).get("energy_provider")
            or self.entry.data.get(CONF_ENERGY_PROVIDER, DEFAULT_ENERGY_PROVIDER)
        )

    def _is_dynamic(self) -> bool:
        """Dynamic tariff: configured as such, or Pstryk (hourly prices only)."""
        from .pstryk import is_pstryk

        return self._tariff == TariffType.DYNAMIC or is_pstryk(self._provider())

    def _compute_dynamic_tariff(
        self, raw: dict[str, Any]
    ) -> dict[str, Any]:
        """Compute dynamic (ENTSO-E) tariff data."""
        data: dict[str, Any] = {}

        # Current all-in price
        allin_now = _safe_float(raw.get(SENSOR_ENTSOE_ALLIN_NOW))
        allin_next = _safe_float(raw.get(SENSOR_ENTSOE_ALLIN_NEXT))
        allin_min = _safe_float(raw.get(SENSOR_ENTSOE_ALLIN_MIN))
        allin_max = _safe_float(raw.get(SENSOR_ENTSOE_ALLIN_MAX))
        avg_today = _safe_float(raw.get(SENSOR_ENTSOE_AVG_TODAY))
        rank = _safe_float(raw.get(SENSOR_ENTSOE_RANK))
        percentile = _safe_float(raw.get(SENSOR_ENTSOE_PERCENTILE))
        market_price = _safe_float(raw.get(SENSOR_ENTSOE_PRICE_NOW))
        # Pstryk prices replace ENTSO-E's all-in only when chosen (provider Pstryk, or
        # settings dynamic_price_source = "pstryk") — never just because the sensors exist
        pstryk = None
        try:
            from .pstryk_ha import dynamic_tariff_data

            pstryk = dynamic_tariff_data(
                self.hass, self._forecast_settings, dt_util.now(), self._provider(), TariffType.DYNAMIC,
            )
        except Exception as err:  # noqa: BLE001 — never break the update on it
            _LOGGER.debug("Pstryk prices unavailable: %s", err)
        if pstryk is not None:
            allin_now, allin_next = pstryk["allin_now"], pstryk["allin_next"]
            allin_min, allin_max, avg_today = pstryk["min"], pstryk["max"], pstryk["avg"]
            rank, percentile = pstryk["rank"], pstryk["percentile"]
            data["dynamic_price_source"] = "pstryk"
            data["pstryk_buy_hourly"] = pstryk["hourly"]
        else:
            data["dynamic_price_source"] = "entsoe"

        # Determine dynamic zone based on percentile
        thresholds = DYNAMIC_PRICE_THRESHOLDS
        if allin_now <= thresholds["very_cheap"]:
            dynamic_zone = "very_cheap"
        elif allin_now <= thresholds["cheap"]:
            dynamic_zone = "cheap"
        elif allin_now <= thresholds["normal"]:
            dynamic_zone = "normal"
        elif allin_now <= thresholds["expensive"]:
            dynamic_zone = "expensive"
        else:
            dynamic_zone = "very_expensive"

        data["dynamic_buy_price"] = round(allin_now, 4)
        data["dynamic_next_price"] = round(allin_next, 4)
        data["dynamic_min_today"] = round(allin_min, 4)
        data["dynamic_max_today"] = round(allin_max, 4)
        data["dynamic_avg_today"] = round(avg_today, 4)
        data["dynamic_market_price"] = round(market_price, 4)
        data["dynamic_rank"] = int(rank)
        data["dynamic_percentile"] = round(percentile, 1)
        data["dynamic_zone"] = dynamic_zone

        # Map to G13-compatible keys for backward compat with strategy controller
        zone_to_g13 = {
            "very_cheap": G13Zone.OFF_PEAK,
            "cheap": G13Zone.OFF_PEAK,
            "normal": G13Zone.MORNING_PEAK,
            "expensive": G13Zone.AFTERNOON_PEAK,
            "very_expensive": G13Zone.AFTERNOON_PEAK,
        }
        data["g13_current_zone"] = zone_to_g13.get(dynamic_zone, G13Zone.OFF_PEAK)
        data["g13_buy_price"] = round(allin_now, 4)
        data["g13_is_afternoon_peak"] = dynamic_zone in ("expensive", "very_expensive")
        data["g13_is_off_peak"] = dynamic_zone in ("very_cheap", "cheap")

        # Read prices_today attribute for frontend 24h chart
        entsoe_state = self.hass.states.get(SENSOR_ENTSOE_PRICE_NOW)
        if entsoe_state and entsoe_state.attributes:
            prices_today = entsoe_state.attributes.get("prices_today", [])
            data["dynamic_prices_today"] = prices_today
        else:
            data["dynamic_prices_today"] = []

        return data

    def _get_price_lookahead(self, hours_ahead: int = 3) -> dict[str, float]:
        """Extract future prices from the 96-point prices attribute (v2).

        RCE PSE v2 provides 15-min resolution data in the 'prices' attribute
        of sensor.rce_pse_cena (96 entries per day). We use this to compute
        +1h, +2h, +3h lookahead — replacing the removed v1 sensors.
        """
        state = self.hass.states.get(SENSOR_RCE_PRICE)
        if not state or not state.attributes:
            _LOGGER.debug("RCE lookahead: sensor %s has no state/attributes", SENSOR_RCE_PRICE)
            return {}

        # Try multiple attribute names (v2 may use 'prices', 'forecast', etc.)
        prices = (
            state.attributes.get("prices")
            or state.attributes.get("forecast")
            or state.attributes.get("price_list")
            or []
        )
        if not prices:
            _LOGGER.debug(
                "RCE lookahead: no prices attribute found. Available attrs: %s",
                list(state.attributes.keys()),
            )
            return {}

        # Use timezone-aware now to match RCE PSE v2 datetime format
        now = datetime.now(tz=timezone.utc)
        result: dict[str, float] = {}

        for offset in range(1, hours_ahead + 1):
            target_time = now + timedelta(hours=offset)
            # Find the price entry covering the target time
            for entry in prices:
                try:
                    dtime_str = entry.get("dtime", "") or entry.get("period", "")
                    entry_time = datetime.fromisoformat(str(dtime_str))
                    # If entry_time is naive, assume local timezone
                    if entry_time.tzinfo is None:
                        entry_time = entry_time.astimezone()
                    # Normalize target_time to same tz for comparison
                    if target_time.tzinfo != entry_time.tzinfo:
                        target_time_cmp = target_time.astimezone(entry_time.tzinfo)
                    else:
                        target_time_cmp = target_time
                    if entry_time >= target_time_cmp:
                        result[f"rce_lookahead_{offset}h_mwh"] = float(
                            entry.get("rce_pln", 0)
                        ) * getattr(self, "_rce_scale", 1.0)
                        break
                except (ValueError, TypeError) as exc:
                    _LOGGER.debug("RCE lookahead parse error: %s (entry=%s)", exc, entry)
                    continue

        if not result:
            _LOGGER.debug(
                "RCE lookahead: no future prices found (prices entries: %d, now: %s)",
                len(prices), now.isoformat(),
            )
        return result

    def _compute_rce(
        self, raw: dict[str, Any], g13_data: dict[str, Any]
    ) -> dict[str, Any]:
        """Compute RCE-derived values (v2 — 15-min resolution)."""
        data: dict[str, Any] = {}

        rce_mwh = _safe_float(raw.get(SENSOR_RCE_PRICE))
        rce_kwh = rce_mwh / 1000 if rce_mwh else 0
        rce_sell = rce_kwh * RCE_PROSUMER_COEFFICIENT

        data["rce_sell_price"] = round(rce_sell, 4)

        # —— Next period price (v2: 15min or 1h depending on config) ——
        rce_next = _safe_float(raw.get(SENSOR_RCE_NEXT_PERIOD)) / 1000
        data["rce_sell_price_next_hour"] = round(
            rce_next * RCE_PROSUMER_COEFFICIENT, 4
        )

        # —— Lookahead prices (computed from 96-point attribute) ——
        lookahead = self._get_price_lookahead(hours_ahead=3)
        rce_2h_mwh = lookahead.get("rce_lookahead_2h_mwh", rce_mwh)
        rce_3h_mwh = lookahead.get("rce_lookahead_3h_mwh", rce_mwh)
        rce_2h = rce_2h_mwh / 1000
        rce_3h = rce_3h_mwh / 1000

        data["rce_sell_price_2h"] = round(rce_2h * RCE_PROSUMER_COEFFICIENT, 4)
        data["rce_sell_price_3h"] = round(rce_3h * RCE_PROSUMER_COEFFICIENT, 4)

        # —— Statistics ——
        avg = _safe_float(raw.get(SENSOR_RCE_AVG_TODAY)) / 1000
        data["rce_average_today"] = round(avg * RCE_PROSUMER_COEFFICIENT, 4)

        min_rce = _safe_float(raw.get(SENSOR_RCE_MIN_TODAY)) / 1000
        data["rce_min_today"] = round(min_rce * RCE_PROSUMER_COEFFICIENT, 4)

        max_rce = _safe_float(raw.get(SENSOR_RCE_MAX_TODAY)) / 1000
        data["rce_max_today"] = round(max_rce * RCE_PROSUMER_COEFFICIENT, 4)

        # v2: Median — more robust than average for skewed distributions
        median_mwh = _safe_float(raw.get(SENSOR_RCE_MEDIAN_TODAY))
        data["rce_median_today"] = round(
            median_mwh / 1000 * RCE_PROSUMER_COEFFICIENT, 4
        ) if median_mwh else 0.0

        # —— Tomorrow awareness (available after ~14:00) ——
        tomorrow_mwh = _safe_float(raw.get(SENSOR_RCE_PRICE_TOMORROW))
        data["rce_tomorrow_price"] = round(tomorrow_mwh / 1000, 4) if tomorrow_mwh else None
        tomorrow_avg = _safe_float(raw.get(SENSOR_RCE_AVG_TOMORROW))
        data["rce_avg_tomorrow"] = round(
            tomorrow_avg / 1000 * RCE_PROSUMER_COEFFICIENT, 4
        ) if tomorrow_avg else None
        data["rce_tomorrow_vs_today_pct"] = _safe_float(
            raw.get(SENSOR_RCE_TOMORROW_VS_TODAY)
        )

        # —— Energy Compass (PDGSZ) — PSE grid demand signal ——
        compass_state = self.hass.states.get(SENSOR_RCE_COMPASS_TODAY)
        if compass_state and compass_state.state not in ("unknown", "unavailable"):
            data["rce_compass"] = compass_state.state
        else:
            data["rce_compass"] = "unknown"

        # —— Configurable window averages ——
        cheap_window_avg = _safe_float(raw.get(SENSOR_RCE_CHEAP_WINDOW_AVG))
        expensive_window_avg = _safe_float(raw.get(SENSOR_RCE_EXPENSIVE_WINDOW_AVG))
        data["rce_cheap_window_avg"] = round(cheap_window_avg / 1000, 4) if cheap_window_avg else 0.0
        data["rce_expensive_window_avg"] = round(expensive_window_avg / 1000, 4) if expensive_window_avg else 0.0
        # Real arbitrage margin from actual window data
        if cheap_window_avg > 0 and expensive_window_avg > 0:
            data["rce_window_arbitrage_margin"] = round(
                (expensive_window_avg - cheap_window_avg) / 1000, 4
            )
        else:
            data["rce_window_arbitrage_margin"] = 0.0

        # —— Spread: G13 buy - RCE sell ——
        g13_price = g13_data.get("g13_buy_price", 0.63)
        data["g13_rce_spread"] = round(g13_price - rce_sell, 4)

        # —— Trend ——
        if rce_kwh > 0 and rce_next > 0:
            change_pct = (rce_next - rce_kwh) / rce_kwh * 100
            if change_pct > 10:
                data["rce_price_trend"] = RCETrend.RISING
            elif change_pct < -10:
                data["rce_price_trend"] = RCETrend.FALLING
            else:
                data["rce_price_trend"] = RCETrend.STABLE
        else:
            data["rce_price_trend"] = RCETrend.STABLE

        # —— Good sell evaluation ——
        thresholds = RCE_PRICE_THRESHOLDS
        if rce_mwh >= thresholds["very_expensive"]:
            data["rce_good_sell"] = RCEPriceLevel.EXCELLENT
        elif rce_mwh >= thresholds["expensive"]:
            data["rce_good_sell"] = RCEPriceLevel.GOOD
        elif rce_mwh >= thresholds["normal"]:
            data["rce_good_sell"] = RCEPriceLevel.NORMAL
        elif rce_mwh >= thresholds["cheap"]:
            data["rce_good_sell"] = RCEPriceLevel.POOR
        else:
            data["rce_good_sell"] = RCEPriceLevel.TERRIBLE

        # Arbitrage potential — dynamic, SOC-aware
        peak_price = G13_PRICES[G13Zone.AFTERNOON_PEAK]
        off_peak_price = G13_PRICES[G13Zone.OFF_PEAK]
        capacity_kwh = self._battery_capacity_kwh() if self._has_battery else 0.0
        soc_val = _safe_float(raw.get(SENSOR_BATTERY_SOC))
        min_soc_pct = DEFAULT_BATTERY_MIN_SOC
        rt_efficiency = 0.92  # round-trip efficiency

        # Static potential (full cycle) — backward compat
        data["g13_battery_arbitrage_potential"] = round(
            capacity_kwh * (peak_price - off_peak_price), 2
        )

        # Dynamic potential — available RIGHT NOW based on SOC
        available_kwh = max(0, (soc_val - min_soc_pct) / 100 * capacity_kwh)
        arbitrage_margin = peak_price - off_peak_price
        data["arbitrage_potential_now"] = round(
            available_kwh * arbitrage_margin * rt_efficiency, 2
        )
        data["arbitrage_margin_per_kwh"] = round(arbitrage_margin, 4)
        data["arbitrage_buy_price"] = off_peak_price
        data["arbitrage_sell_price"] = peak_price
        data["arbitrage_available_kwh"] = round(available_kwh, 2)

        # If dynamic tariff — override with actual ENTSO-E prices
        if self._is_dynamic():
            # ENTSO-E all-in min / max — or Pstryk's (_compute_dynamic_tariff)
            entsoe_min = _safe_float(g13_data.get("dynamic_min_today", raw.get(SENSOR_ENTSOE_ALLIN_MIN)))
            entsoe_max = _safe_float(g13_data.get("dynamic_max_today", raw.get(SENSOR_ENTSOE_ALLIN_MAX)))
            if entsoe_min > 0 and entsoe_max > 0:
                dyn_margin = entsoe_max - entsoe_min
                data["arbitrage_margin_per_kwh"] = round(dyn_margin, 4)
                data["arbitrage_buy_price"] = round(entsoe_min, 4)
                data["arbitrage_sell_price"] = round(entsoe_max, 4)
                data["arbitrage_potential_now"] = round(
                    available_kwh * dyn_margin * rt_efficiency, 2
                )

        # Arbitrage profit today — estimated from battery throughput
        charge_today = _safe_float(raw.get(SENSOR_BATTERY_CHARGE_TODAY))
        discharge_today = _safe_float(raw.get(SENSOR_BATTERY_DISCHARGE_TODAY))
        # Estimated arbitrage profit: min(charge, discharge) × margin × efficiency
        arb_cycles_kwh = min(charge_today, discharge_today)
        data["arbitrage_profit_today"] = round(
            arb_cycles_kwh * data["arbitrage_margin_per_kwh"] * rt_efficiency, 2
        )

        # Next arbitrage action — context-aware recommendation
        g13_zone = g13_data.get("g13_current_zone", G13Zone.OFF_PEAK)
        now = datetime.now()
        data["arbitrage_next_action"] = self._compute_next_arb_action(
            g13_zone, soc_val, now
        )

        return data

    def _compute_next_arb_action(
        self, zone: str, soc: float, now: datetime
    ) -> str:
        """Compute the next recommended arbitrage action."""
        if not self._has_battery:
            return "Instalacja bez magazynu energii — bez arbitrażu"
        hour = now.hour
        is_weekend = is_day_off(now.date())

        if is_weekend:
            if soc < 50:
                return "🔋 Weekend off-peak — ładuj baterię (0.63 zł/kWh)"
            return "✅ Weekend — autokonsumpcja, bateria w standby"

        if zone == G13Zone.OFF_PEAK:
            if soc < 80:
                return "🔋 Off-peak — ładuj baterię tanio (0.63 zł/kWh)"
            return "✅ Off-peak — bateria naładowana, czekaj na szczyt"

        if zone == G13Zone.MORNING_PEAK:
            if soc > 30:
                return "💰 Szczyt poranny — bateria zasila dom (0.91 zł/kWh)"
            return "⚠️ Szczyt poranny — SOC niski, oszczędzaj na popołudnie"

        if zone == G13Zone.AFTERNOON_PEAK:
            if soc > 20:
                return "🔥 Szczyt popołudniowy — MAX rozładowanie! (1.50 zł/kWh)"
            return "⚠️ Bateria wyczerpana — import z sieci w szczycie"

        # Dynamic tariff
        if self._is_dynamic():
            if hour < 6:
                return "🌙 Noc — tanio, ładuj baterię z sieci"
            if 16 <= hour <= 21:
                return "🔥 Peak wieczorny — rozładowuj baterię"
            return "📊 Dynamiczna — AI analizuje ceny RCE"

        return "✅ System w trybie auto"

    def _compute_system_status(
        self, raw: dict[str, Any], soc: float
    ) -> str:
        """Compute system status text."""
        pv = _safe_float(raw.get(SENSOR_PV_POWER))
        battery_power = _safe_float(raw.get(SENSOR_BATTERY_POWER))
        meter = _safe_float(raw.get(SENSOR_GRID_POWER_TOTAL))

        statuses = []
        if pv > 100:
            statuses.append(f"PV: {pv:.0f}W")
        if battery_power > 50:
            statuses.append(f"Charging: {battery_power:.0f}W")
        elif battery_power < -50:
            statuses.append(f"Discharging: {abs(battery_power):.0f}W")
        # Meter: + export / − import
        if meter < -100:
            statuses.append(f"Importing: {abs(meter):.0f}W")
        elif meter > 100:
            statuses.append(f"Exporting: {meter:.0f}W")

        if self._has_battery:
            statuses.append(f"SOC: {soc:.0f}%")
        return " | ".join(statuses) if statuses else "System idle"

    def _compute_recommendation(
        self,
        raw: dict[str, Any],
        data: dict[str, Any],
        soc: float,
        now: datetime,
    ) -> str:
        """Compute HEMS recommendation text."""
        rce_mwh = _safe_float(raw.get(SENSOR_RCE_PRICE))
        g13_zone = data.get("g13_current_zone", G13Zone.OFF_PEAK)
        hour = now.hour

        if not self._has_battery:
            if rce_mwh < 0:
                return "💰 RCE negative — Enable all loads, exported energy earns nothing"
            if _safe_float(raw.get(SENSOR_PV_POWER)) > 500:
                return "☀️ PV is producing — Run large loads now instead of exporting"
            if g13_zone != G13Zone.OFF_PEAK:
                return "⏰ Expensive tariff hours — Postpone large loads"
            return "✅ System operating in auto mode"

        # Emergency
        if soc < 20:
            return "⚠️ EMERGENCY: SOC < 20% — Force charging battery NOW"

        # Negative RCE — always charge
        if rce_mwh < 0:
            return "💰 RCE negative — Charge battery + enable all loads (free energy!)"

        # Very expensive RCE + evening = max export
        if rce_mwh > 500 and hour >= 16:
            return "🔥 RCE very high — Maximum export, disable all non-essential loads"

        # Afternoon peak — use battery
        if g13_zone == G13Zone.AFTERNOON_PEAK:
            return "💰 G13 afternoon peak (1.50 PLN/kWh) — Battery powers home, minimize import"

        # Morning peak — sell PV
        if g13_zone == G13Zone.MORNING_PEAK:
            pv = _safe_float(raw.get(SENSOR_PV_POWER))
            if pv > 500:
                return "☀️ G13 morning peak — Block charging, export PV to grid"
            return "⏰ G13 morning peak — Low PV, charge when RCE drops"

        # Off-peak — charge battery
        if g13_zone == G13Zone.OFF_PEAK:
            if soc < 50:
                return "🔋 Off-peak — Charge battery (SOC low)"
            return "🌙 Off-peak — Auto-consumption mode, battery standby"

        return "✅ System operating in auto mode"

    async def _write_autopilot_live(self, ctrl_result: dict[str, Any]) -> None:
        """Persist live autopilot tick data into settings.json for frontend polling."""
        from .settings_io import write_sync

        # Include current arbitrage data from coordinator
        arb_data = {}
        if self.data:
            arb_data = {
                "arbitrage_potential_now": self.data.get("arbitrage_potential_now", 0),
                "arbitrage_margin": self.data.get("arbitrage_margin_per_kwh", 0),
                "arbitrage_profit_today": self.data.get("arbitrage_profit_today", 0),
                "arbitrage_next_action": self.data.get("arbitrage_next_action", ""),
            }

        updates: dict[str, Any] = {
            "autopilot_live": {
                "enabled": ctrl_result.get("enabled", False),
                "strategy": ctrl_result.get("strategy", ""),
                "strategy_label": ctrl_result.get("strategy_label", ""),
                "actions": ctrl_result.get("actions", []),
                "soc": ctrl_result.get("soc"),
                "pv": ctrl_result.get("pv"),
                "load": ctrl_result.get("load"),
                "surplus": ctrl_result.get("surplus"),
                "g13_zone": ctrl_result.get("g13_zone"),
                "g13_price": ctrl_result.get("g13_price"),
                "rce_price_mwh": ctrl_result.get("rce_price_mwh"),
                "ai_reasoning": ctrl_result.get("ai_reasoning", ""),
                "timestamp": ctrl_result.get("timestamp"),
                "manual_hold_until": ctrl_result.get("manual_hold_until", 0),
                "arbitrage_plan": ctrl_result.get("arbitrage"),
                # Read-only inverters (Deye, Growatt) and the Deye write preview
                "inverter_control": (
                    self._strategy_controller.energy_manager.control_status()
                    if self._strategy_controller else None
                ),
                **arb_data,
            },
        }

        # Also persist decision log (last 15 entries)
        if self._strategy_controller:
            updates["autopilot_decision_log"] = (
                self._strategy_controller.decision_log[-15:]
            )

        # DEBOUNCE: prevent excessive I/O writes (fixes HA freeze/crash)
        def _get_hashable(u: dict) -> str:
            live = dict(u.get("autopilot_live", {}))
            live.pop("timestamp", None)
            return str(live) + str(u.get("autopilot_decision_log", []))

        import time
        current_hash = _get_hashable(updates)
        now_ts = time.time()

        if hasattr(self, "_last_autopilot_hash") and getattr(self, "_last_autopilot_hash") == current_hash:
            last_ts = getattr(self, "_last_autopilot_ts", 0)
            if now_ts - last_ts < 300:
                return  # Skip write if state hasn't changed and 5 mins haven't passed

        self._last_autopilot_hash = current_hash
        self._last_autopilot_ts = now_ts

        def _do_write() -> None:
            try:
                write_sync(self.hass, updates)
            except Exception:
                pass  # Non-critical — don't break coordinator

        await self.hass.async_add_executor_job(_do_write)

