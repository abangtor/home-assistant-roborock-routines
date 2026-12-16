"""Local icon preferences persist independently of cloud/device writes."""

from types import SimpleNamespace

import pytest

from custom_components.roborock_routines.api import RoutineDataError
from custom_components.roborock_routines.presentation import routine_icons, save_routine_icon


def vacuum(entry, duid="robot-one"):
    entry.runtime_data = SimpleNamespace(data={duid: [{"id": 123}, {"id": 456}]})
    return SimpleNamespace(duid=duid)


async def test_icons_persist_and_auto_removes_only_selected_override(hass, entry):
    v = vacuum(entry)
    result = await save_routine_icon(hass, entry, v, 123, "zones")
    assert result["local_only"] is True
    await save_routine_icon(hass, entry, v, 456, "calendar")
    assert await routine_icons(hass, entry, v) == {"123": "zones", "456": "calendar"}
    await save_routine_icon(hass, entry, v, 123, "auto")
    assert await routine_icons(hass, entry, v) == {"456": "calendar"}


@pytest.mark.parametrize(
    "rid,icon",
    [(0, "zones"), (True, "zones"), (999, "zones"), (123, "mdi:arbitrary"), (123, "<svg>")],
)
async def test_icons_validate_routine_ownership_and_allowlist(hass, entry, rid, icon):
    v = vacuum(entry)
    with pytest.raises(RoutineDataError):
        await save_routine_icon(hass, entry, v, rid, icon)
    assert await routine_icons(hass, entry, v) == {}


async def test_icon_scope_is_account_and_vacuum_not_just_routine_id(hass, entry):
    first = vacuum(entry)
    await save_routine_icon(hass, entry, first, 123, "rooms")
    second = vacuum(entry, "robot-two")
    assert await routine_icons(hass, entry, second) == {}
    entry.entry_id = "different-account"
    assert await routine_icons(hass, entry, first) == {}
