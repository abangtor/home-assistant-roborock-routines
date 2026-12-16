from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from custom_components.roborock_routines.zone_store import known_ranges, remember_ranges
from tests.test_restore import full_routine


async def test_geometry_requires_exact_task_binding_and_migrates_old_backups(hass, entry):
    vacuum = SimpleNamespace(duid="duid-1")
    r = full_routine()
    r["enabled"] = True
    store = SimpleNamespace(async_load=AsyncMock(return_value={}), async_save=AsyncMock())
    archive = {
        "backups": {
            "old": {"map_flag": 0, "routines": [r], "zone_ranges": {"123:2:0:0": [1, 2, 3, 4]}}
        }
    }
    with patch("custom_components.roborock_routines.zone_store.geometry_store", return_value=store):
        assert await known_ranges(hass, entry, vacuum, [r], 0, archive) == {
            "123:2:0:0": [1, 2, 3, 4]
        }
        changed = deepcopy(r)
        changed["param"]["action"]["items"][0]["param"]["params"]["data"][0]["tid"] = "other"
        assert await known_ranges(hass, entry, vacuum, [changed], 0, archive) == {}
        await remember_ranges(hass, entry, vacuum, [r], 0, {"123:2:0:0": [1, 2, 3, 4]})
        saved = store.async_save.await_args.args[0]
        store.async_load.return_value = saved
        assert await known_ranges(hass, entry, vacuum, [r], 0) == {"123:2:0:0": [1, 2, 3, 4]}


async def test_current_geometry_store_takes_priority_over_old_backup_copies(hass, entry):
    vacuum = SimpleNamespace(duid="duid-1")
    r = full_routine()
    binding = {"tid": "old-zone", "zid": 0, "map_flag": 0}
    store = SimpleNamespace(
        async_load=AsyncMock(
            return_value={"123:2:0:0": {"binding": binding, "range": [10, 20, 30, 40]}}
        )
    )
    archive = {
        "backups": {
            "old": {"map_flag": 0, "routines": [r], "zone_ranges": {"123:2:0:0": [1, 2, 3, 4]}}
        }
    }
    with patch("custom_components.roborock_routines.zone_store.geometry_store", return_value=store):
        assert await known_ranges(hass, entry, vacuum, [r], 0, archive) == {
            "123:2:0:0": [10, 20, 30, 40]
        }
