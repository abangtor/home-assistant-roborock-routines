"""A resume must prove prior write outcomes, not repeat them."""

from copy import deepcopy

import pytest

from custom_components.roborock_routines.api import RoutineDataError
from custom_components.roborock_routines.recovery import inventory_records, prepare_resume
from custom_components.roborock_routines.restore import apply_task_response, build_plan
from tests.test_restore import saved_routine, snapshot


def example():
    original = saved_routine()
    backup = snapshot([original])
    current = [deepcopy(original)]
    recovery = snapshot(current)
    recovery["rooms"] = {"7": "Kitchen"}
    plan = build_plan(backup, current, {7: "Kitchen"}, 0, "duid-1")
    task = deepcopy(plan["routines"][0]["tasks"][0])
    ack = [{"tid": "registered", "map_flag": 0, "segs": [{"sid": 7}]}]
    job = {
        "status": "partial_or_unknown_do_not_retry_blindly",
        "completed": [],
        "pending_operation": {"routine_id": 123, "task": task},
    }
    return plan, job, recovery, {"registered": deepcopy(ack[0])}, task, ack


def prepare(case):
    plan, job, recovery, inventory, _, _ = case
    return prepare_resume(plan, job, recovery, inventory, {7: "Kitchen"}, "duid-1")


def test_adopt_unique_timed_out_room_registration_without_allocating_task():
    case = example()
    info, cache = prepare(case)
    assert info["skipped_routine_ids"] == []
    assert len(info["reused_tasks"]) == 1
    assert len(cache) == 1
    assert case[0]["routines"][0]["tasks"] == []
    assert (
        case[0]["routines"][0]["workflow"]["action"]["items"][0]["param"]["params"]["data"][0][
            "tid"
        ]
        == "registered"
    )


@pytest.mark.parametrize("change", ["absent", "duplicate", "different_map", "different_order"])
def test_unknown_write_is_never_replayed_without_exact_unique_inventory(change):
    case = example()
    inventory = case[3]
    if change == "absent":
        inventory.clear()
    elif change == "duplicate":
        inventory["other"] = {**deepcopy(inventory["registered"]), "tid": "other"}
    elif change == "different_map":
        inventory["registered"]["map_flag"] = 1
    else:
        inventory["registered"]["segs"] = [{"sid": 8}, {"sid": 7}]
    with pytest.raises(RoutineDataError, match="exactly one"):
        prepare(case)


def test_skip_cloud_verified_routine_after_checking_inventory_and_workflow():
    case = example()
    plan, job, recovery, inventory, task, ack = case
    target = deepcopy(plan["routines"][0])
    apply_task_response(target, task, ack, 0)
    plan["routines"][0]["previous_routine"]["param"] = target["workflow"]
    job["completed"] = [
        {"routine_id": 123, "task": task, "acknowledgement": ack},
        {"routine_id": 123, "cloud_param_acknowledged": True},
    ]
    job["pending_operation"] = None
    info, _ = prepare(case)
    assert info["skipped_routine_ids"] == [123]
    assert plan["routines"][0]["resume_verified"]


@pytest.mark.parametrize("change", ["settings", "enablement", "missing_task", "task_changed"])
def test_completed_routine_cannot_be_overwritten_after_changes(change):
    case = example()
    plan, job, _, inventory, task, ack = case
    target = deepcopy(plan["routines"][0])
    apply_task_response(target, task, ack, 0)
    plan["routines"][0]["previous_routine"]["param"] = target["workflow"]
    job["completed"] = [
        {"routine_id": 123, "task": task, "acknowledgement": ack},
        {"routine_id": 123, "cloud_param_acknowledged": True},
    ]
    job["pending_operation"] = None
    if change == "settings":
        target["workflow"]["action"]["items"][0]["param"]["params"]["data"][0]["fan_power"] = 999
    elif change == "enablement":
        plan["routines"][0]["previous_routine"]["enabled"] = True
    elif change == "missing_task":
        inventory.clear()
    else:
        inventory["registered"]["segs"] = [{"sid": 8}]
    with pytest.raises(RoutineDataError, match="changed|missing"):
        prepare(case)


@pytest.mark.parametrize("change", ["map", "rooms", "device", "missing"])
def test_resume_is_bound_to_recovery_map_rooms_and_device(change):
    case = list(example())
    if change == "map":
        case[2]["map_flag"] = 1
    elif change == "rooms":
        case[2]["rooms"]["7"] = "Renamed"
    elif change == "device":
        case[2]["duid"] = "other-device"
    else:
        case[2] = None
    with pytest.raises(RoutineDataError, match="context"):
        prepare(case)


def test_unknown_zone_registration_cannot_be_matched_by_zone_ids():
    case = example()
    case[1]["pending_operation"]["task"]["command"] = "set_scenes_zones"
    with pytest.raises(RoutineDataError, match="Unknown zone"):
        prepare(case)


def test_changed_geometry_in_completed_checkpoint_blocks_resume():
    case = example()
    task, ack = deepcopy(case[4]), case[5]
    task["params"]["data"][0]["segs"] = [{"sid": 9}]
    case[1]["completed"] = [{"routine_id": 123, "task": task, "acknowledgement": ack}]
    case[1]["pending_operation"] = None
    with pytest.raises(RoutineDataError, match="geometry or room mapping"):
        prepare(case)


@pytest.mark.parametrize(
    "status", ["in_progress", "workflow_restore_verified", "reviewed_by_admin"]
)
def test_only_stopped_partial_jobs_can_be_resumed(status):
    case = example()
    case[1]["status"] = status
    with pytest.raises(RoutineDataError, match="stopped partial"):
        prepare(case)


@pytest.mark.parametrize(
    "raw", [None, {}, [{"tid": "a", "map_flag": True}], [{"tid": "a", "map_flag": 0}] * 2]
)
def test_inventory_rejects_unsupported_or_ambiguous_response(raw):
    with pytest.raises(RoutineDataError):
        inventory_records(raw)


def test_acknowledged_zone_needs_exact_request_and_matching_live_id():
    from tests.test_restore import full_routine

    source = snapshot([full_routine()])
    source["zone_ranges"] = {"123:2:0:0": [100, 200, 300, 400]}
    plan = build_plan(source, source["routines"], {7: "Kitchen"}, 0, "duid-1")
    task = deepcopy(plan["routines"][0]["tasks"][0])
    ack = [{"tid": "zone", "map_flag": 0, "zones": [{"zid": 2}]}]
    target = deepcopy(plan["routines"][0])
    apply_task_response(target, task, ack, 0)
    plan["routines"][0]["previous_routine"]["param"] = target["workflow"]
    recovery = snapshot(source["routines"])
    recovery["rooms"] = {"7": "Kitchen"}
    job = {
        "status": "partial_or_unknown_do_not_retry_blindly",
        "completed": [
            {"routine_id": 123, "task": task, "acknowledgement": ack},
            {"routine_id": 123, "cloud_param_acknowledged": True},
        ],
        "pending_operation": None,
    }
    info, _ = prepare_resume(plan, job, recovery, inventory_records(ack), {7: "Kitchen"}, "duid-1")
    assert info["skipped_routine_ids"] == [123]
    assert plan["routines"][0]["tasks"] == []
