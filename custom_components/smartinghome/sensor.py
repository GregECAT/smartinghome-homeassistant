# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Sensor platform for Smarting HOME."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import breakers
from .const import (
    CONF_INVERTER_BRAND,
    INVERTER_BRAND_GROWATT,
    has_battery,
    DOMAIN,
    MANUFACTURER,
    INTEGRATION_NAME,
    VERSION,
    CONF_SENSOR_MAP,
    ICON_PV,
    ICON_BATTERY,
    ICON_GRID,
    ICON_LOAD,
    ICON_MONEY,
    ICON_TARIFF,
    ICON_HEMS,
    ICON_FORECAST,
    ICON_RCE,
    ICON_AUTARKY,
    ICON_IMPORT,
    ICON_EXPORT,
    ICON_FREQUENCY,
    ICON_ARBITRAGE,
    ICON_LICENSE,
    ICON_TEMPERATURE,
)
from .coordinator import SmartingHomeCoordinator, build_sensor_map, connect_unsigned_meter, has_grid_meter
from .weather_sources import accuweather_sensors, forecast_entity

_LOGGER = logging.getLogger(__name__)


# =============================================================================
# Sensor Descriptions — organized by category
# =============================================================================

HEMS_SENSOR_DESCRIPTIONS: list[SensorEntityDescription] = [
    # —— Grid Directional ——
    SensorEntityDescription(
        key="grid_import_power",
        name="Grid Import Power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_IMPORT,
    ),
    SensorEntityDescription(
        key="grid_export_power",
        name="Grid Export Power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_EXPORT,
    ),
    # —— HEMS ——
    SensorEntityDescription(
        key="hems_pv_surplus_power",
        name="PV Surplus Power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_PV,
    ),
    SensorEntityDescription(
        key="hems_active_loads",
        name="Active Loads",
        icon=ICON_LOAD,
    ),
    SensorEntityDescription(
        key="hems_rce_recommendation",
        name="HEMS Recommendation",
        icon=ICON_HEMS,
    ),
    # —— Battery Calculations ——
    SensorEntityDescription(
        key="goodwe_battery_energy_available",
        name="Battery Energy Available",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_BATTERY,
    ),
    SensorEntityDescription(
        key="goodwe_battery_runtime",
        name="Battery Runtime",
        native_unit_of_measurement="h",
        icon=ICON_BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    # —— Grid Stats ——
    SensorEntityDescription(
        key="goodwe_grid_frequency_average",
        name="Grid Frequency Average",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_FREQUENCY,
    ),
    SensorEntityDescription(
        key="goodwe_load_balance_difference",
        name="Load Balance Difference",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_LOAD,
    ),
    # —— G13 Tariff ——
    SensorEntityDescription(
        key="g13_current_zone",
        name="G13 Current Zone",
        icon=ICON_TARIFF,
    ),
    SensorEntityDescription(
        key="g13_buy_price",
        name="G13 Buy Price",
        native_unit_of_measurement="PLN/kWh",
        icon=ICON_MONEY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    # —— RCE Prices ——
    SensorEntityDescription(
        key="rce_sell_price",
        name="RCE Sell Price",
        native_unit_of_measurement="PLN/kWh",
        icon=ICON_RCE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="rce_sell_price_next_hour",
        name="RCE Sell Price +1h",
        native_unit_of_measurement="PLN/kWh",
        icon=ICON_RCE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="rce_sell_price_2h",
        name="RCE Sell Price +2h",
        native_unit_of_measurement="PLN/kWh",
        icon=ICON_RCE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="rce_sell_price_3h",
        name="RCE Sell Price +3h",
        native_unit_of_measurement="PLN/kWh",
        icon=ICON_RCE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="rce_average_today",
        name="RCE Average Today",
        native_unit_of_measurement="PLN/kWh",
        icon=ICON_RCE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="rce_min_today",
        name="RCE Min Today",
        native_unit_of_measurement="PLN/kWh",
        icon=ICON_RCE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="rce_max_today",
        name="RCE Max Today",
        native_unit_of_measurement="PLN/kWh",
        icon=ICON_RCE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="g13_rce_spread",
        name="G13 vs RCE Spread",
        native_unit_of_measurement="PLN/kWh",
        icon=ICON_ARBITRAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="rce_price_trend",
        name="RCE Price Trend",
        icon=ICON_RCE,
    ),
    SensorEntityDescription(
        key="rce_good_sell",
        name="RCE Sell Evaluation",
        icon=ICON_RCE,
    ),
    SensorEntityDescription(
        key="g13_battery_arbitrage_potential",
        name="Battery Arbitrage Potential",
        native_unit_of_measurement="PLN",
        icon=ICON_ARBITRAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    # —— Forecast Totals ——
    SensorEntityDescription(
        key="pv_forecast_power_now_total",
        name="PV Forecast Power Now (Total)",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_FORECAST,
    ),
    SensorEntityDescription(
        key="pv_forecast_today_total",
        name="PV Forecast Today (Total)",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon=ICON_FORECAST,
    ),
    SensorEntityDescription(
        key="pv_forecast_remaining_today_total",
        name="PV Forecast Remaining Today",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon=ICON_FORECAST,
    ),
    SensorEntityDescription(
        key="pv_forecast_tomorrow_total",
        name="PV Forecast Tomorrow (Total)",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon=ICON_FORECAST,
    ),
    SensorEntityDescription(
        key="pv_forecast_accuracy_today",
        name="PV Forecast Accuracy Today",
        native_unit_of_measurement=PERCENTAGE,
        icon=ICON_FORECAST,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    # —— Autarky & Self-consumption ——
    SensorEntityDescription(
        key="goodwe_autarky_today",
        name="Autarky Today",
        native_unit_of_measurement=PERCENTAGE,
        icon=ICON_AUTARKY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="goodwe_self_consumption_today",
        name="Self-Consumption Today",
        native_unit_of_measurement=PERCENTAGE,
        icon=ICON_AUTARKY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="goodwe_home_consumption_from_pv_today",
        name="Home Consumption from PV Today",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon=ICON_PV,
    ),
    SensorEntityDescription(
        key="goodwe_net_grid_today",
        name="Net Grid Today",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon=ICON_GRID,
    ),
    # —— Energy ledger: money & HEMS score (energy_ledger.py) ——
    SensorEntityDescription(
        key="hems_score",
        name="HEMS Efficiency Score",
        native_unit_of_measurement="pkt",
        icon="mdi:gauge",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="energy_import_cost_today",
        name="Import Cost Today",
        native_unit_of_measurement="PLN",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:cash-minus",
    ),
    SensorEntityDescription(
        key="energy_export_revenue_today",
        name="Export Revenue Today",
        native_unit_of_measurement="PLN",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:cash-plus",
    ),
    SensorEntityDescription(
        key="energy_savings_today",
        name="Savings Today",
        native_unit_of_measurement="PLN",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:piggy-bank",
    ),
    SensorEntityDescription(
        key="energy_net_balance_today",
        name="Net Balance Today",
        native_unit_of_measurement="PLN",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:scale-balance",
    ),
    SensorEntityDescription(
        key="active_alerts",
        name="Active Alerts",
        icon="mdi:alert-circle-outline",
    ),
    # —— System Status ——
    SensorEntityDescription(
        key="goodwe_system_status",
        name="System Status",
        icon=ICON_HEMS,
    ),
    # —— Day/Night Energy (server-side, 24/7) ——
    SensorEntityDescription(
        key="load_day_kwh",
        name="Load Day",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon=ICON_LOAD,
    ),
    SensorEntityDescription(
        key="load_night_kwh",
        name="Load Night",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon=ICON_LOAD,
    ),
    SensorEntityDescription(
        key="load_pv_to_home_kwh",
        name="PV to Home Today",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon=ICON_PV,
    ),
    # —— Grid Daily (midnight-corrected) ——
    SensorEntityDescription(
        key="grid_import_daily",
        name="Grid Import Today",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:transmission-tower-import",
    ),
    SensorEntityDescription(
        key="grid_export_daily",
        name="Grid Export Today",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:transmission-tower-export",
    ),
    # —— License ——
    SensorEntityDescription(
        key="license_tier",
        name="License Tier",
        icon=ICON_LICENSE,
    ),
    # —— Battery Health (Phase 1) ——
    SensorEntityDescription(
        key="battery_soh",
        name="Battery State of Health",
        native_unit_of_measurement=PERCENTAGE,
        icon=ICON_BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="battery_health_score",
        name="Battery Health Score",
        icon=ICON_BATTERY,
    ),
    SensorEntityDescription(
        key="battery_charge_limit_a",
        name="Battery Charge Limit",
        native_unit_of_measurement="A",
        icon=ICON_BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="battery_discharge_limit_a",
        name="Battery Discharge Limit",
        native_unit_of_measurement="A",
        icon=ICON_BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    # —— Inverter Thermal (Phase 1) ——
    SensorEntityDescription(
        key="inverter_temp_radiator",
        name="Inverter Temperature (Radiator)",
        native_unit_of_measurement="°C",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_TEMPERATURE,
    ),
    SensorEntityDescription(
        key="inverter_thermal_status",
        name="Inverter Thermal Status",
        icon=ICON_TEMPERATURE,
    ),
    # —— Grid Quality (Phase 1) ——
    SensorEntityDescription(
        key="grid_power_factor",
        name="Grid Power Factor",
        icon=ICON_GRID,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="grid_quality",
        name="Grid Quality",
        icon=ICON_GRID,
    ),
    # —— Backup / UPS (Phase 1) ——
    SensorEntityDescription(
        key="backup_load_w",
        name="Backup Load",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:power-plug-off-outline",
    ),
    SensorEntityDescription(
        key="ups_load_pct",
        name="UPS Load",
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:power-plug-off-outline",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    # —— Diagnostics (Phase 1) ——
    SensorEntityDescription(
        key="diag_status_code",
        name="Diagnostic Status Code",
        icon="mdi:alert-circle-outline",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="ems_mode",
        name="EMS Mode",
        icon="mdi:home-battery",
    ),
    # —— Synthetic sensors (computed by coordinator when native unavailable) ——
    SensorEntityDescription(
        key="synthetic_load_power",
        name="Load Power (Computed)",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_LOAD,
    ),
    SensorEntityDescription(
        key="synthetic_grid_power",
        name="Grid Power (Computed)",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_GRID,
    ),
    SensorEntityDescription(
        key="synthetic_battery_power",
        name="Battery Power (Computed)",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:home-battery",
    ),
    SensorEntityDescription(
        key="synthetic_grid_frequency",
        name="Grid Frequency (Computed)",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        icon=ICON_FREQUENCY,
    ),
]


# Sensor key → coordinator data key exposed as the "details" attribute
_DETAIL_ATTRS: dict[str, str] = {
    "hems_score": "hems_score_details",
    "energy_net_balance_today": "energy_today",
    "active_alerts": "alerts_active",
    "synthetic_grid_power": "meter_live",  # only a meter without a sign: phases with their direction
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Smarting HOME sensor platform."""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator: SmartingHomeCoordinator = data["coordinator"]

    entities: list[SensorEntity] = []

    # Only Growatt gives the battery in two sensors (charge / discharge) — see growatt_ha.flows
    one_battery_sensor = entry.data.get(CONF_INVERTER_BRAND) != INVERTER_BRAND_GROWATT or not has_battery(entry.data)
    for description in HEMS_SENSOR_DESCRIPTIONS:
        if description.key == "synthetic_battery_power" and one_battery_sensor:
            continue
        entities.append(
            SmartingHomeSensor(
                coordinator=coordinator,
                description=description,
                entry=entry,
            )
        )

    # Add sensor map diagnostic entity
    entities.append(SmartingHomeSensorMapSensor(entry=entry))

    async_add_entities(entities)

    # Solid-fuel boiler entities (device "Ogrzewanie") — added once the module is switched on
    from .heating_ha import register_platform as _heating_platform

    _heating_platform(hass, entry, "sensor", async_add_entities)

    # Heat pump entities (device "Pompa ciepła") — added once a pump is found
    from .heat_pump_ha import register_platform as _heat_pump_platform

    _heat_pump_platform(hass, entry, "sensor", async_add_entities)
    _LOGGER.info("Added %d Smarting HOME sensors (incl. sensor map)", len(entities))


class SmartingHomeSensor(
    CoordinatorEntity[SmartingHomeCoordinator], SensorEntity
):
    """Smarting HOME sensor entity."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"details"})

    def __init__(
        self,
        coordinator: SmartingHomeCoordinator,
        description: SensorEntityDescription,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_{description.key}"

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.entry.entry_id)},
            name=INTEGRATION_NAME,
            manufacturer=MANUFACTURER,
            model="HEMS — Home Energy Management System",
            sw_version=VERSION,
            configuration_url="https://smartinghome.pl",
        )

    @property
    def native_value(self) -> Any:
        """Return sensor value from coordinator data."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get(self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Structured details (score factors, today's ledger, alert list)."""
        if self.entity_description.key == "license_tier" and self.coordinator.data is not None:
            # Gated features of this install — the panel locks the rest (cosmetic;
            # the backend enforces them)
            return {
                "features": self.coordinator.data.get("license_features") or [],
                "free_legacy": bool(self.coordinator.data.get("license_free_legacy")),
            }
        source = _DETAIL_ATTRS.get(self.entity_description.key)
        if not source or self.coordinator.data is None:
            return None
        details = self.coordinator.data.get(source)
        return {"details": details} if details is not None else None

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return (
            super().available
            and self.coordinator.data is not None
            and self.entity_description.key in self.coordinator.data
        )


class SmartingHomeSensorMapSensor(SensorEntity):
    """Diagnostic sensor exposing the sensor mapping as attributes.

    Panel.js reads hass.states["sensor.smartinghome_sensor_map"].attributes
    to know which entity IDs to display for PV, grid, battery, etc.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:map-legend"
    _unrecorded_attributes = frozenset({"entity_ids", "accuweather", "breakers"})

    def __init__(self, entry: ConfigEntry) -> None:
        """Initialize sensor map entity."""
        self._entry = entry
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_sensor_map"
        self._attr_name = "Sensor Map"
        self._attrs: dict[str, Any] = {}

    def _resolve_entity_ids(self) -> dict[str, str]:
        """Map description key → actual entity_id via unique_id.

        Entity IDs are slugified from device + entity name (e.g.
        sensor.smarting_home_energy_management_rce_sell_price_1h), so they
        differ from description keys and change when the user renames them.
        Panel.js uses this map to always read the integration's own sensors.
        """
        registry = er.async_get(self.hass)
        result: dict[str, str] = {}
        for description in HEMS_SENSOR_DESCRIPTIONS:
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{DOMAIN}_{self._entry.entry_id}_{description.key}"
            )
            if entity_id:
                result[description.key] = entity_id
        return result

    def _build_attributes(self) -> dict[str, Any]:
        """Resolved sensor map (see build_sensor_map) + weather + integration entity_ids."""
        attrs: dict[str, Any] = build_sensor_map(self.hass, self._entry.data)
        # Nothing measures the grid connection → the panel says so instead of showing 0 W
        brand = self._entry.data.get(CONF_INVERTER_BRAND, "")
        entry_data = (getattr(self.hass, "data", None) or {}).get(DOMAIN, {}).get(self._entry.entry_id) or {}
        meter = getattr(entry_data.get("coordinator"), "meter_settings", None)
        unsigned = connect_unsigned_meter(self.hass, attrs, meter, brand)
        attrs["grid_meter"] = unsigned or has_grid_meter(self.hass, attrs, brand)
        attrs["breakers"] = breakers.find(self.hass)
        attrs["weather_entity"] = forecast_entity(self.hass) or ""
        attrs["accuweather"] = accuweather_sensors(self.hass)
        attrs["entity_ids"] = self._resolve_entity_ids()
        return attrs

    async def async_added_to_hass(self) -> None:
        """Keep attributes current: entities appear at startup, get renamed."""
        await super().async_added_to_hass()
        self._attrs = self._build_attributes()

        @callback
        def _refresh(*_: Any) -> None:
            attrs = self._build_attributes()
            if attrs != self._attrs:
                self._attrs = attrs
                self.async_write_ha_state()

        self.async_on_remove(
            self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _refresh)
        )
        # Inverter integrations may finish loading after us; the entity picker
        # updates the map without a reload — re-check every minute (cheap).
        self.async_on_remove(
            async_track_time_interval(self.hass, _refresh, timedelta(minutes=1))
        )

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name=INTEGRATION_NAME,
            manufacturer=MANUFACTURER,
            model="HEMS — Home Energy Management System",
            sw_version=VERSION,
            configuration_url="https://smartinghome.pl",
        )

    @property
    def native_value(self) -> str:
        """Return 'configured' if user has custom map, else 'defaults'."""
        sensor_map = self._entry.data.get(CONF_SENSOR_MAP)
        return "configured" if sensor_map else "defaults"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the resolved sensor mapping as attributes."""
        return self._attrs

    @property
    def available(self) -> bool:
        """Always available."""
        return True
