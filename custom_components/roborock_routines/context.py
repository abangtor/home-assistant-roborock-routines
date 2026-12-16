"""Resolve a companion's existing official vacuum and account."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN, SOURCE_DOMAIN


def resolve_device(hass, device_id, *, allow_source_unloaded=False):
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        for vacuum in entry.runtime_data.vacuums:
            if vacuum.device_id == device_id:
                source = hass.config_entries.async_get_entry(entry.runtime_data.source_entry_id)
                if not allow_source_unloaded and (
                    source is None
                    or source.domain != SOURCE_DOMAIN
                    or source.state is not ConfigEntryState.LOADED
                ):
                    raise ServiceValidationError("The official Roborock integration is not loaded")
                return entry, source, vacuum
    raise ServiceValidationError("No loaded companion owns this vacuum")
