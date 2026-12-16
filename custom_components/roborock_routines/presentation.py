"""Local presentation preferences, never serialized into Roborock workflows."""

from homeassistant.helpers.storage import Store

from .api import RoutineDataError
from .const import DOMAIN

ROUTINE_ICONS = ("auto", "routines", "whole_house", "rooms", "zones", "calendar")


def icon_store(hass, entry, vacuum):
    return Store(
        hass,
        1,
        f"{DOMAIN}.{entry.entry_id}.{vacuum.duid}.presentation",
        private=True,
        atomic_writes=True,
    )


async def routine_icons(hass, entry, vacuum):
    data = await icon_store(hass, entry, vacuum).async_load() or {}
    return {
        key: value
        for key, value in data.get("icons", {}).items()
        if value in ROUTINE_ICONS and value != "auto"
    }


async def save_routine_icon(hass, entry, vacuum, routine_id, icon):
    if type(routine_id) is not int or routine_id <= 0 or icon not in ROUTINE_ICONS:
        raise RoutineDataError("Choose a supported icon and a valid routine ID")
    current = (entry.runtime_data.data or {}).get(vacuum.duid, [])
    if not any(r.get("id") == routine_id for r in current):
        raise RoutineDataError("Routine does not belong to this vacuum; refresh the routine list")
    store = icon_store(hass, entry, vacuum)
    icons = await routine_icons(hass, entry, vacuum)
    if icon == "auto":
        icons.pop(str(routine_id), None)
    else:
        icons[str(routine_id)] = icon
    await store.async_save({"icons": icons})
    return {"routine_id": routine_id, "icon": icon, "routine_icons": icons, "local_only": True}
