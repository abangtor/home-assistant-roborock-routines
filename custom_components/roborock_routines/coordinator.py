"""Coordinate low-frequency routine reads using the official integration."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from roborock.exceptions import RoborockException, RoborockInvalidCredentials

from .api import RoutineDataError, async_get_raw_routines
from .const import CONF_SOURCE_ENTRY_ID, DOMAIN, SOURCE_DOMAIN

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class VacuumSource:
    """Reference to an existing official Roborock device, not a new device."""

    duid: str
    device_id: str
    name: str


def discover_vacuums(hass: HomeAssistant, source: ConfigEntry) -> list[VacuumSource]:
    """Find supported V1 vacuum coordinators; ignore docks and other appliances."""
    runtime = getattr(source, "runtime_data", None)
    values = getattr(runtime, "values", None)
    if not callable(values):
        raise RoutineDataError("Official Roborock runtime API is unsupported or not ready")
    registry = dr.async_get(hass)
    vacuums = []
    for coordinator in values():
        properties = getattr(coordinator, "properties_api", None)
        if getattr(properties, "routines", None) is None:
            continue
        duid = coordinator.duid
        if lookup := getattr(registry, "async_get_device_by_identifier", None):
            device = lookup((SOURCE_DOMAIN, duid), source.entry_id)
        else:
            # Compatibility for baseline tests / older Core lookup APIs.
            device = registry.async_get_device(identifiers={(SOURCE_DOMAIN, duid)})
        if device is None or device.disabled_by:
            continue
        owner = getattr(device, "config_entry_id", None)
        if owner is not None:
            if owner != source.entry_id:
                continue
        elif source.entry_id not in device.config_entries:
            continue
        vacuums.append(
            VacuumSource(duid, device.id, device.name_by_user or device.name or "Roborock")
        )
    return vacuums


class RoutinesCoordinator(DataUpdateCoordinator[dict[str, list[dict[str, Any]]]]):
    """Fetch routines only; do not call device commands or change the source."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, vacuums: list[VacuumSource]
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(hours=1),
            request_refresh_debouncer=Debouncer(hass, _LOGGER, cooldown=60, immediate=True),
        )
        self.source_entry_id = entry.data[CONF_SOURCE_ENTRY_ID]
        self.vacuums = vacuums
        self.mutation_lock = asyncio.Lock()

    async def _async_update_data(self) -> dict[str, list[dict[str, Any]]]:
        source = self.hass.config_entries.async_get_entry(self.source_entry_id)
        if (
            source is None
            or source.domain != SOURCE_DOMAIN
            or source.state is not ConfigEntryState.LOADED
        ):
            raise UpdateFailed("The official Roborock integration must be loaded")
        result = {}
        try:
            # Sequential calls avoid a cloud request burst for multi-vacuum accounts.
            for vacuum in self.vacuums:
                result[vacuum.duid] = await async_get_raw_routines(
                    async_get_clientsession(self.hass), dict(source.data), vacuum.duid
                )
        except RoborockInvalidCredentials as err:
            # Authentication belongs to the official entry. Do not initiate a
            # companion login or raise ConfigEntryAuthFailed for this entry.
            raise UpdateFailed("Reauthenticate the official Roborock integration") from err
        except (RoutineDataError, RoborockException, ClientError, TimeoutError) as err:
            raise UpdateFailed(
                "Unable to read routine configurations; "
                "check Roborock connectivity and compatibility"
            ) from err
        if source.state is not ConfigEntryState.LOADED:
            raise UpdateFailed("The official Roborock integration unloaded during the read")
        return result
