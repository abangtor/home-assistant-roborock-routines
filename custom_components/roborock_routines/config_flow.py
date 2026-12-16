"""Select an existing official integration; never ask for credentials."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_ALLOW_WRITES,
    CONF_MAP_ENTITIES,
    CONF_MAP_ENTITY_ID,
    CONF_SOURCE_ENTRY_ID,
    DOMAIN,
    SOURCE_DOMAIN,
)


class RoborockRoutinesConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure one companion per official Roborock account."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return RoborockRoutinesOptionsFlow()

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


class RoborockRoutinesOptionsFlow(config_entries.OptionsFlow):
    """Existing and new entries remain read-only unless explicitly enabled."""

    async def async_step_init(self, user_input=None):
        return self.async_show_menu(step_id="init", menu_options=["settings", "maps"])

    async def async_step_settings(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(
                title="", data={**self.config_entry.options, **user_input}
            )
        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_ALLOW_WRITES,
                        default=self.config_entry.options.get(CONF_ALLOW_WRITES, False),
                    ): bool
                }
            ),
        )

    def _vacuums(self):
        runtime = getattr(self.config_entry, "runtime_data", None)
        return {v.device_id: v for v in getattr(runtime, "vacuums", ())}

    async def async_step_maps(self, user_input=None):
        vacuums = self._vacuums()
        if not vacuums:
            return self.async_abort(reason="no_vacuums")
        errors = {}
        if len(vacuums) == 1:
            self._map_device = next(iter(vacuums))
            return await self.async_step_map()
        if user_input is not None:
            if user_input.get("device_id") not in vacuums:
                errors["base"] = "vacuum_unavailable"
            else:
                self._map_device = user_input["device_id"]
                return await self.async_step_map()
        return self.async_show_form(
            step_id="maps",
            data_schema=vol.Schema(
                {
                    vol.Required("device_id"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(value=key, label=v.name)
                                for key, v in vacuums.items()
                            ],
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_map(self, user_input=None):
        vacuums = self._vacuums()
        device_id = getattr(self, "_map_device", None)
        if device_id not in vacuums:
            return self.async_abort(reason="no_vacuums")
        mappings = dict(self.config_entry.options.get(CONF_MAP_ENTITIES, {}))
        errors = {}
        if user_input is not None:
            entity_id = user_input.get(CONF_MAP_ENTITY_ID)
            if entity_id and (
                not isinstance(entity_id, str)
                or entity_id.split(".", 1)[0] not in ("image", "camera")
                or self.hass.states.get(entity_id) is None
            ):
                errors[CONF_MAP_ENTITY_ID] = "invalid_map"
            else:
                if entity_id:
                    mappings[device_id] = entity_id
                else:
                    mappings.pop(device_id, None)
                return self.async_create_entry(
                    title="",
                    data={
                        **self.config_entry.options,
                        CONF_MAP_ENTITIES: mappings,
                    },
                )
        return self.async_show_form(
            step_id="map",
            description_placeholders={"vacuum": vacuums[device_id].name},
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_MAP_ENTITY_ID, description={"suggested_value": mappings.get(device_id)}
                    ): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain=["image", "camera"])
                    )
                }
            ),
            errors=errors,
        )
