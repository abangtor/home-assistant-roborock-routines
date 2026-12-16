"""A restore must repair saved tasks, not reorder commands or just clear flags."""

from copy import deepcopy

import pytest

from custom_components.roborock_routines.api import RoutineDataError, decode_routines
from custom_components.roborock_routines.restore import (
    apply_task_response,
    build_plan,
    encoded_workflow,
    workflows_match,
)
from tests.test_extended_api import workflow


def saved_routine():
    data = workflow()
    data["action"]["items"][0]["param"]["params"]["data"][0].update(map_flag=0, tid="old-task")
    return {"id": 123, "name": "Kitchen", "enabled": False, "extra": None, "param": data}


def snapshot(routines=None):
    return {
        "version": 1,
        "backup_id": "saved",
        "created_at": "2026-01-01T00:00:00+00:00",
        "duid": "duid-1",
        "map_flag": 0,
        "rooms": {"19": "Kitchen"},
        "zone_ranges": {},
        "routines": routines or [saved_routine()],
    }


def plan_for(saved=None, **kwargs):
    saved = saved or snapshot()
    return build_plan(saved, deepcopy(saved["routines"]), {7: "Kitchen"}, 0, "duid-1", **kwargs)


def test_unknown_backup_enablement_blocks_restore():
    saved = snapshot()
    saved["routines"][0].pop("enabled")
    plan = plan_for(saved)
    assert not plan["ready"]
    assert "intended routine enablement" in plan["blockers"][0]["reason"]


def test_cloud_timer_ids_are_not_schedule_definitions():
    saved = snapshot([full_routine()])
    saved["zone_ranges"] = {"123:2:0:0": [100, 200, 300, 400]}
    saved["routines"][0]["param"]["triggers"][0]["id"] = 101
    original = deepcopy(saved)
    current = deepcopy(saved["routines"])
    current[0]["param"]["triggers"][0]["id"] = 202
    plan = build_plan(saved, current, {7: "Kitchen"}, 0, "duid-1")
    assert plan["ready"]
    assert workflows_match(saved["routines"][0]["param"], current[0]["param"])
    assert saved == original
    assert current[0]["param"]["triggers"][0]["id"] == 202


@pytest.mark.parametrize(
    "field,value",
    [
        ("param", '{"enabled":true}'),
        ("entityId", "other"),
        ("type", "OTHER"),
        ("unknown", "changed"),
        ("id", "invalid-id"),
    ],
)
def test_timer_id_normalization_does_not_hide_other_schedule_changes(field, value):
    before = full_routine()["param"]
    before["triggers"][0]["id"] = 101
    after = deepcopy(before)
    after["triggers"][0].update(id=202)
    after["triggers"][0][field] = value
    assert not workflows_match(before, after)


def test_timer_normalization_preserves_actions_and_other_trigger_ids():
    before = full_routine()["param"]
    after = deepcopy(before)
    after["action"]["items"][0]["param"]["params"]["data"][0]["tid"] = "unexpected"
    assert not workflows_match(before, after)
    before["triggers"] = [{"id": 101, "type": "EVENT"}]
    after = deepcopy(before)
    after["triggers"][0]["id"] = 202
    assert not workflows_match(before, after)


def test_room_name_mapping_preserves_settings_and_order():
    backup = snapshot()
    original = deepcopy(backup)
    plan = plan_for(backup)
    assert plan["ready"] is True
    item = plan["routines"][0]
    task = item["tasks"][0]
    assert task["params"] == {"data": [{"segs": [{"sid": 7}]}]}
    apply_task_response(item, task, [{"tid": "new-task", "map_flag": 0, "segs": [{"sid": 7}]}], 0)
    data = item["workflow"]["action"]["items"][0]["param"]["params"]["data"][0]
    assert data == {"tid": "new-task", "map_flag": 0, "segs": [{"sid": 7}], "repeat": 2}
    assert backup == original
    encoded = encoded_workflow(item["workflow"])
    assert (
        decode_routines({"success": True, "result": [{"id": 123, "name": "K", "param": encoded}]})[
            0
        ]["param"]
        == item["workflow"]
    )


def full_routine():
    routine = saved_routine()
    routine["name"] = "Full"
    zone = routine["param"]["action"]["items"][0]
    zone["id"] = 2
    zone["param"]["method"] = "do_scenes_zones"
    zone["param"]["params"]["data"] = [
        {"tid": "old-zone", "map_flag": 0, "zones": [{"zid": 0, "repeat": 2}], "fan_power": 108}
    ]
    routine["param"]["action"]["items"].append(
        {
            "id": 3,
            "type": "CMD",
            "entityId": "duid-1",
            "param": {
                "method": "do_scenes_app_start",
                "params": [{"fan_power": 106, "water_box_mode": 204}],
            },
        }
    )
    routine["param"]["triggers"] = [{"type": "TIMER", "param": '{"enabled":false}'}]
    return routine


def test_missing_zone_geometry_blocks_all_writes_not_only_the_zone_step():
    other = saved_routine()
    other["id"] = 456
    plan = plan_for(snapshot([full_routine(), other]))
    assert plan["ready"] is False
    assert "123:2:0:0" in plan["blockers"][0]["reason"]


def test_full_remains_zone_then_full_house_and_preserves_schedule():
    original = full_routine()
    plan = plan_for(snapshot([original]), zone_ranges={"123:2:0:0": [100, 200, 300, 400]})
    assert plan["ready"]
    item = plan["routines"][0]
    assert len(item["tasks"]) == 1
    task = item["tasks"][0]
    assert task["command"] == "set_scenes_zones"
    assert task["params"] == {"data": [{"zones": [{"range": [100, 200, 300, 400]}]}]}
    apply_task_response(item, task, [{"tid": "new-zone", "map_flag": 0, "zones": [{"zid": 8}]}], 0)
    steps = item["workflow"]["action"]["items"]
    assert [step["param"]["method"] for step in steps] == ["do_scenes_zones", "do_scenes_app_start"]
    assert steps[0]["param"]["params"]["data"][0]["zones"] == [{"zid": 8, "repeat": 2}]
    assert steps[1] == original["param"]["action"]["items"][1]
    assert item["workflow"]["triggers"] == original["param"]["triggers"]


@pytest.mark.parametrize(
    "geometry", [[1, 2, 1, 4], [1, 2, 3], [1, 2, 3, float("nan")], [True, 2, 3, 4]]
)
def test_bad_zone_geometry_blocks(geometry):
    assert not plan_for(snapshot([full_routine()]), zone_ranges={"123:2:0:0": geometry})["ready"]


def test_invalid_source_room_mapping_must_be_explicit():
    saved = snapshot()
    saved["routines"][0]["extra"] = '{"invalidActions":[5]}'
    assert not plan_for(saved)["ready"]
    assert plan_for(saved, room_mapping={"19": 7})["ready"]


@pytest.mark.parametrize("rooms", [{7: "Elsewhere"}, {7: "Kitchen", 8: "Kitchen"}])
def test_missing_or_ambiguous_names_block(rooms):
    saved = snapshot()
    assert not build_plan(saved, saved["routines"], rooms, 0, "duid-1")["ready"]


@pytest.mark.parametrize("change", ["duid", "map_flag", "version"])
def test_backup_scope_and_version_fail_closed(change):
    saved = snapshot()
    saved[change] = "wrong"
    with pytest.raises(RoutineDataError):
        plan_for(saved)


def test_customize_is_not_silently_dropped():
    saved = snapshot()
    saved["routines"][0]["param"]["action"]["items"][0]["param"]["params"]["data"][0][
        "new_segments"
    ] = [{"id": 19}]
    assert not plan_for(saved)["ready"]


@pytest.mark.parametrize(
    "response",
    [
        None,
        ["ok"],
        [{"tid": "new", "map_flag": 1}],
        [{"tid": "new", "map_flag": 0, "segs": [{"sid": 99}]}],
    ],
)
def test_bad_task_acknowledgement_cannot_patch_workflow(response):
    item = plan_for()["routines"][0]
    before = deepcopy(item["workflow"])
    with pytest.raises(RoutineDataError):
        apply_task_response(item, item["tasks"][0], response, 0)
    assert item["workflow"] == before


def test_duplicate_action_ids_are_a_preflight_blocker():
    saved = snapshot()
    items = saved["routines"][0]["param"]["action"]["items"]
    items.append(deepcopy(items[0]))
    assert not plan_for(saved)["ready"]


def test_restore_cannot_reenable_changed_backup_timer():
    backup = snapshot([full_routine()])
    current = deepcopy(backup["routines"])
    current[0]["param"]["triggers"] = []
    plan = build_plan(
        backup, current, {7: "Kitchen"}, 0, "duid-1", zone_ranges={"123:2:0:0": [1, 2, 3, 4]}
    )
    assert not plan["ready"]
    assert "Schedule differs" in plan["blockers"][0]["reason"]
