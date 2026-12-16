"""Expose decoded workflows on existing Roborock vacuum devices."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import SOURCE_DOMAIN
from .coordinator import RoutinesCoordinator, VacuumSource


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        RoutineConfigurationsSensor(coordinator, vacuum) for vacuum in coordinator.vacuums
    )


class RoutineConfigurationsSensor(CoordinatorEntity[RoutinesCoordinator], SensorEntity):
    """Count routines; their full decoded configurations live in attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "routine_configurations"
    _attr_icon = "mdi:clipboard-list-outline"
    _unrecorded_attributes = frozenset({"routines"})

    def __init__(self, coordinator: RoutinesCoordinator, vacuum: VacuumSource) -> None:
        super().__init__(coordinator)
        self._vacuum = vacuum
        self._attr_unique_id = f"{coordinator.source_entry_id}_{vacuum.duid}_routine_configurations"
        # Same identifier as Core: entities are attached to the existing vacuum,
        # not a duplicate vacuum or a synthetic account/dock device.
        self._attr_device_info = DeviceInfo(identifiers={(SOURCE_DOMAIN, vacuum.duid)})

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data[self._vacuum.duid])

    @property
    def extra_state_attributes(self):
        return {"routines": self.coordinator.data[self._vacuum.duid]}
