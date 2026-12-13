# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Select platform for Smarting HOME."""
from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    MANUFACTURER,
    INTEGRATION_NAME,
    VERSION,
    ICON_HEMS,
    EMSMode,
    HEMSStrategy,
)
from .coordinator import SmartingHomeCoordinator

_LOGGER = logging.getLogger(__name__)


SELECT_DESCRIPTIONS: list[SelectEntityDescription] = [
    SelectEntityDescription(
        key="hems_ems_mode",
        name="EMS Mode",
        icon=ICON_HEMS,
        options=[mode.value for mode in EMSMode],
    ),
    SelectEntityDescription(
        key="hems_strategy",
        name="HEMS Strategy",
        icon=ICON_HEMS,
        options=[strategy.value for strategy in HEMSStrategy],
    ),
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Smarting HOME selects."""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator: SmartingHomeCoordinator = data["coordinator"]

    entities: list[SmartingHomeSelect] = []

    for description in SELECT_DESCRIPTIONS:
        entities.append(
            SmartingHomeSelect(
                coordinator=coordinator,
                description=description,
                entry=entry,
            )
        )

    async_add_entities(entities)

    # Solid-fuel boiler entities (device "Ogrzewanie") — added once the module is switched on
    from .heating_ha import register_platform as _heating_platform

    _heating_platform(hass, entry, "select", async_add_entities)

    # Heat pump entities (device "Pompa ciepła") — added once a pump is found
    from .heat_pump_ha import register_platform as _heat_pump_platform

    _heat_pump_platform(hass, entry, "select", async_add_entities)
    _LOGGER.info("Added %d Smarting HOME selects", len(entities))


class SmartingHomeSelect(
    CoordinatorEntity[SmartingHomeCoordinator], SelectEntity
):
    """Smarting HOME select entity."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SmartingHomeCoordinator,
        description: SelectEntityDescription,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the select."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_{description.key}"
        self._attr_options = list(description.options or [])
        self._current_option = self._attr_options[0] if self._attr_options else None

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
    def current_option(self) -> str | None:
        """Return current selected option."""
        return self._current_option

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        if option in self._attr_options:
            self._current_option = option
            self.async_write_ha_state()
            _LOGGER.info(
                "Smarting HOME select %s set to %s",
                self.entity_description.key,
                option,
            )
