"""Locally served, admin-only Home Assistant sidebar panel and WebSocket bridge."""

from pathlib import Path

import voluptuous as vol
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN

PANEL = "roborock-routines"
SERVICES = {
    "list": "get_management_data",
    "backups": "get_routine_backups",
    "backup": "backup_routines",
    "delete_backup": "delete_routine_backup",
    "restore": "restore_routines",
    "acknowledge_restore": "acknowledge_restore_job",
    "set_icon": "set_routine_icon",
    "save": "save_routine",
    "delete": "delete_routine",
    "reconcile": "reconcile_saved_tasks",
    "acknowledge": "acknowledge_management_job",
}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "roborock_routines/manager",
        vol.Required("action"): vol.In(["devices", *SERVICES]),
        vol.Optional("data", default=dict): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_manager(hass, connection, msg):
    try:
        if msg["action"] == "devices":
            result = await hass.data[DOMAIN]["manager"].handle("devices", {})
        else:
            result = await hass.services.async_call(
                DOMAIN,
                SERVICES[msg["action"]],
                msg["data"],
                blocking=True,
                return_response=True,
                context=connection.context(msg),
            )
        connection.send_result(msg["id"], result)
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "management_failed", str(err))


async def async_setup_panel(hass, entry):
    data = hass.data.setdefault(DOMAIN, {})
    if getattr(hass, "http", None) is None or "frontend" not in hass.config.components:
        return  # Headless installations retain every service action.
    if not data.get("panel_static_registered"):
        await hass.http.async_register_static_paths(
            [
                StaticPathConfig(
                    "/roborock_routines/panel.js",
                    str(Path(__file__).parent / "www" / "panel.js"),
                    False,
                ),
                StaticPathConfig(
                    "/roborock_routines/icons.js",
                    str(Path(__file__).parent / "www" / "icons.js"),
                    False,
                ),
            ]
        )
        frontend.add_extra_js_url(hass, "/roborock_routines/icons.js?v=0.6.1")
        websocket_api.async_register_command(hass, websocket_manager)
        data["panel_static_registered"] = True
    if not data.get("panel_entries"):
        # Keep this a sidebar-only panel. Claiming config_panel_domain redirects
        # HA's Configure button here and hides our native Options flow (maps).
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL,
            webcomponent_name="roborock-routines-panel",
            sidebar_title="Roborock Routines",
            sidebar_icon="roborock-routines:routines",
            module_url="/roborock_routines/panel.js?v=0.7.1",
            require_admin=True,
        )
    data.setdefault("panel_entries", set()).add(entry.entry_id)


def async_unload_panel(hass, entry):
    data = hass.data.get(DOMAIN, {})
    entries = data.get("panel_entries", set())
    entries.discard(entry.entry_id)
    if not entries and PANEL in hass.data.get("frontend_panels", {}):
        frontend.async_remove_panel(hass, PANEL)
