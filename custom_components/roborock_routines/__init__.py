"""A balcony on the official Roborock integration with opt-in experimental writes."""

from __future__ import annotations

from copy import deepcopy

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.update_coordinator import UpdateFailed

from .api import RoutineDataError
from .const import CONF_SOURCE_ENTRY_ID, DOMAIN, SERVICE_GET_ROUTINES, SOURCE_DOMAIN
from .coordinator import RoutinesCoordinator, discover_vacuums
from .management import async_setup_management_services
from .restore_services import async_setup_restore_services
from .services import async_setup_services

PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the read-only, response-returning action once."""

    async def async_get_routines(call: ServiceCall) -> dict:
        for entry in hass.config_entries.async_entries(DOMAIN):
            if entry.state is not ConfigEntryState.LOADED:
                continue
            coordinator = entry.runtime_data
            for vacuum in coordinator.vacuums:
                if vacuum.device_id != call.data["device_id"]:
                    continue
                source = hass.config_entries.async_get_entry(coordinator.source_entry_id)
                if source is None or source.state is not ConfigEntryState.LOADED:
                    raise HomeAssistantError("The official Roborock integration is not loaded")
                if call.data["refresh"]:
                    await coordinator.async_request_refresh()
                if not coordinator.last_update_success:
                    raise HomeAssistantError(
                        "Routine configurations are unavailable; refresh failed"
                    )
                return {
                    "device_id": vacuum.device_id,
                    "routines": deepcopy(coordinator.data[vacuum.duid]),
                }
        raise ServiceValidationError("No loaded Roborock Routines companion owns this vacuum")

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_ROUTINES,
        async_get_routines,
        schema=vol.Schema(
            {
                vol.Required("device_id"): cv.string,
                vol.Optional("refresh", default=False): cv.boolean,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    async_setup_services(hass)
    async_setup_restore_services(hass)
    async_setup_management_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    source = hass.config_entries.async_get_entry(entry.data[CONF_SOURCE_ENTRY_ID])
    if source is None or source.domain != SOURCE_DOMAIN:
        raise ConfigEntryNotReady("The selected official Roborock entry no longer exists")
    if source.state is not ConfigEntryState.LOADED:
        raise ConfigEntryNotReady("Waiting for the official Roborock integration")
    try:
        vacuums = discover_vacuums(hass, source)
    except RoutineDataError as err:
        raise ConfigEntryNotReady(str(err)) from err
    if not vacuums:
        raise ConfigEntryNotReady("Waiting for supported V1 Roborock vacuum devices")
    coordinator = RoutinesCoordinator(hass, entry, vacuums)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    @callback
    def source_state_changed() -> None:
        if source.state is ConfigEntryState.LOADED:
            # Reload to rediscover devices/runtime objects after Core reloads.
            hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
        else:
            coordinator.async_set_update_error(
                UpdateFailed("The official Roborock integration is not loaded")
            )

    entry.async_on_unload(source.async_on_state_change(source_state_changed))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    from .frontend import async_setup_panel

    await async_setup_panel(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        from .frontend import async_unload_panel

        async_unload_panel(hass, entry)
    return unloaded
