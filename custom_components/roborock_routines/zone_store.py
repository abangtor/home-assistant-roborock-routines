"""Private geometry provenance shared by management and routine backups."""

from copy import deepcopy

from homeassistant.helpers.storage import Store

from .api import RoutineDataError
from .restore import _rectangle, command_items


def geometry_store(hass, entry, vacuum):
    return Store(
        hass,
        1,
        f"roborock_routines.{entry.entry_id}.{vacuum.duid}.geometry",
        private=True,
        atomic_writes=True,
    )


def zone_bindings(routines, flag):
    result = {}
    for routine in routines:
        try:
            _, items = command_items(routine["param"])
            for item in items:
                if item["param"]["method"] != "do_scenes_zones":
                    continue
                for di, data in enumerate(item["param"]["params"]["data"]):
                    for zi, zone in enumerate(data["zones"]):
                        result[f"{routine['id']}:{item['id']}:{di}:{zi}"] = {
                            "tid": data["tid"],
                            "zid": zone["zid"],
                            "map_flag": data["map_flag"],
                        }
        except (KeyError, TypeError, RoutineDataError):
            continue
    return result


async def known_ranges(hass, entry, vacuum, routines, flag, archive=None):
    """Recover only geometry bound to the exact current tid/zid/map, never by name."""
    bindings = zone_bindings(routines, flag)
    saved = await geometry_store(hass, entry, vacuum).async_load() or {}
    result = {}
    for key, value in saved.items():
        if key in bindings and value.get("binding") == bindings[key]:
            result[key] = _rectangle(value["range"])
    # Existing private backups migrate automatically, but only exact task bindings.
    for snapshot in reversed(list((archive or {}).get("backups", {}).values())):
        if snapshot.get("map_flag") != flag:
            continue
        old = zone_bindings(snapshot.get("routines", []), flag)
        for key, value in snapshot.get("zone_ranges", {}).items():
            if key not in result and key in bindings and old.get(key) == bindings[key]:
                result[key] = _rectangle(value)
    return result


async def remember_ranges(hass, entry, vacuum, routines, flag, ranges):
    if not ranges:
        return
    bindings = zone_bindings(routines, flag)
    store = geometry_store(hass, entry, vacuum)
    saved = await store.async_load() or {}
    for key, value in ranges.items():
        if key in bindings:
            saved[key] = {"binding": deepcopy(bindings[key]), "range": _rectangle(value)}
    await store.async_save(saved)
