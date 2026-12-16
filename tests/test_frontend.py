from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import Unauthorized

from custom_components.roborock_routines.frontend import (
    async_setup_panel,
    async_unload_panel,
    websocket_manager,
)


@pytest.mark.parametrize(
    "action", ["devices", "backup", "backups", "delete_backup", "restore", "acknowledge_restore"]
)
def test_websocket_rejects_non_admin_before_accessing_manager(hass, action):
    connection = SimpleNamespace(user=SimpleNamespace(is_admin=False))
    with pytest.raises(Unauthorized):
        websocket_manager(
            hass, connection, {"id": 1, "type": "roborock_routines/manager", "action": action}
        )


async def test_panel_served_once_and_removed_only_after_last_companion(hass, entry):
    hass.http = SimpleNamespace(async_register_static_paths=AsyncMock())
    hass.config.components.add("frontend")
    second = SimpleNamespace(entry_id="second")
    with (
        patch(
            "custom_components.roborock_routines.frontend.panel_custom.async_register_panel",
            new_callable=AsyncMock,
        ) as register,
        patch(
            "custom_components.roborock_routines.frontend.websocket_api.async_register_command"
        ) as websocket,
        patch("custom_components.roborock_routines.frontend.frontend.async_remove_panel") as remove,
        patch("custom_components.roborock_routines.frontend.frontend.add_extra_js_url") as extra,
    ):
        await async_setup_panel(hass, entry)
        await async_setup_panel(hass, second)
        register.assert_awaited_once()
        websocket.assert_called_once()
        hass.http.async_register_static_paths.assert_awaited_once()
        assert register.await_args.kwargs["require_admin"] is True
        assert register.await_args.kwargs.get("config_panel_domain") is None
        assert register.await_args.kwargs["sidebar_icon"] == "roborock-routines:routines"
        assert register.await_args.kwargs["module_url"] == "/roborock_routines/panel.js?v=0.7.1"
        extra.assert_called_once_with(hass, "/roborock_routines/icons.js?v=0.6.1")
        assert len(hass.http.async_register_static_paths.await_args.args[0]) == 2
        hass.data["frontend_panels"] = {"roborock-routines": {}}
        async_unload_panel(hass, entry)
        remove.assert_not_called()
        async_unload_panel(hass, second)
        remove.assert_called_once_with(hass, "roborock-routines")


async def test_real_sidebar_registration_leaves_native_map_options_accessible(hass, entry):
    """HA redirects Configure whenever any panel claims config_panel_domain."""
    from homeassistant.data_entry_flow import FlowResultType

    from custom_components.roborock_routines.config_flow import RoborockRoutinesOptionsFlow

    hass.http = SimpleNamespace(async_register_static_paths=AsyncMock())
    hass.config.components.add("frontend")
    entry.options = {"allow_experimental_writes": True}
    entry.runtime_data = SimpleNamespace(
        vacuums=[SimpleNamespace(device_id="vacuum-device", name="Test vacuum")]
    )
    hass.config_entries.async_get_known_entry.return_value = entry
    with (
        patch("custom_components.roborock_routines.frontend.websocket_api.async_register_command"),
        patch("custom_components.roborock_routines.frontend.frontend.add_extra_js_url"),
    ):
        # Use HA's real panel_custom + frontend registration, not a mock.
        await async_setup_panel(hass, entry)
    panel = hass.data["frontend_panels"]["roborock-routines"].to_response()
    assert panel["config_panel_domain"] is None
    assert panel["url_path"] == "roborock-routines"
    assert panel["require_admin"] is True
    assert panel["title"] == "Roborock Routines"
    assert not any(
        p.config_panel_domain == "roborock_routines" for p in hass.data["frontend_panels"].values()
    )
    options = RoborockRoutinesOptionsFlow()
    options.hass = hass
    options.handler = entry.entry_id
    menu = await options.async_step_init()
    assert menu["type"] == FlowResultType.MENU
    assert menu["menu_options"] == ["settings", "maps"]
    map_form = await options.async_step_maps()
    assert map_form["type"] == FlowResultType.FORM
    assert map_form["step_id"] == "map"
    assert [str(k) for k in map_form["data_schema"].schema] == ["map_entity_id"]
    assert entry.options == {"allow_experimental_writes": True}
    async_unload_panel(hass, entry)
    assert "roborock-routines" not in hass.data["frontend_panels"]
