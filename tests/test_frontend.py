from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import Unauthorized

from custom_components.roborock_routines.frontend import (
    async_setup_panel,
    async_unload_panel,
    websocket_manager,
)


def test_websocket_rejects_non_admin_before_accessing_manager(hass):
    connection = SimpleNamespace(user=SimpleNamespace(is_admin=False))
    with pytest.raises(Unauthorized):
        websocket_manager(
            hass, connection, {"id": 1, "type": "roborock_routines/manager", "action": "devices"}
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
        assert register.await_args.kwargs["sidebar_icon"] == "roborock-routines:routines"
        assert register.await_args.kwargs["module_url"] == "/roborock_routines/panel.js?v=0.6.1"
        extra.assert_called_once_with(hass, "/roborock_routines/icons.js?v=0.6.1")
        assert len(hass.http.async_register_static_paths.await_args.args[0]) == 2
        hass.data["frontend_panels"] = {"roborock-routines": {}}
        async_unload_panel(hass, entry)
        remove.assert_not_called()
        async_unload_panel(hass, second)
        remove.assert_called_once_with(hass, "roborock-routines")
