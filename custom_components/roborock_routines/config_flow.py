"""Select an existing official integration; never ask for credentials."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import selector

from .const import CONF_SOURCE_ENTRY_ID, DOMAIN, SOURCE_DOMAIN


class RoborockRoutinesConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure one companion per official Roborock account."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        configured = {entry.data[CONF_SOURCE_ENTRY_ID] for entry in self._async_current_entries()}
        entries = {
            entry.entry_id: entry
            for entry in self.hass.config_entries.async_entries(SOURCE_DOMAIN)
            if entry.state is ConfigEntryState.LOADED and entry.entry_id not in configured
        }
        if not entries:
            return self.async_abort(reason="no_available_roborock")
        errors = {}
        if user_input is not None:
            source_id = user_input[CONF_SOURCE_ENTRY_ID]
            if source_id not in entries:
                errors["base"] = "source_unavailable"
            else:
                await self.async_set_unique_id(source_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Roborock Routines — {entries[source_id].title}",
                    data={CONF_SOURCE_ENTRY_ID: source_id},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SOURCE_ENTRY_ID): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(value=key, label=entry.title)
                                for key, entry in entries.items()
                            ],
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
            errors=errors,
        )
