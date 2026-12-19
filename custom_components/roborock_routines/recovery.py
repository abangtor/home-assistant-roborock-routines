"""Read-only reconciliation of interrupted restores; never replay an unknown write."""

from copy import deepcopy

from .api import RoutineDataError, _compact_json
from .restore import apply_task_response, workflows_match


def task_signature(task):
    return _compact_json([task["command"], task["params"]])


def inventory_records(raw):
    if not isinstance(raw, list):
        raise RoutineDataError("Task inventory is unavailable; resume cannot guess write outcomes")
    records = {}
    for item in raw:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("tid"), str)
            or not item["tid"]
            or type(item.get("map_flag")) is not int
            or item["tid"] in records
        ):
            raise RoutineDataError("Unsupported or ambiguous task inventory")
        records[item["tid"]] = deepcopy(item)
    return records


def prepare_resume(plan, job, recovery, inventory, rooms, duid):
    """Patch a fresh restore plan only with journal- and inventory-verified references.

    Incomplete room registrations may be adopted by exact, unique ordered segment
    identity. Zone IDs alone do not prove rectangles: unknown zone writes block.
    Acknowledged zones require both the exact saved request and matching inventory.
    """
    if job.get("status") != "partial_or_unknown_do_not_retry_blindly":
        raise RoutineDataError("Only a stopped partial restore job can be resumed")
    if (
        not recovery
        or recovery.get("duid") != duid
        or recovery.get("map_flag") != plan["map_flag"]
        or recovery.get("rooms") != {str(k): v for k, v in rooms.items()}
    ):
        raise RoutineDataError("Recovery map/room context changed or is missing; cannot resume")
    items = {item["routine_id"]: item for item in plan["routines"]}
    if job.get("routine_ids") and set(job["routine_ids"]) != set(items):
        raise RoutineDataError("Resume must use the original routine selection")
    baseline = {r["id"]: r for r in recovery.get("routines", [])}
    completed = job.get("completed", [])
    acknowledged = {}
    cloud_done = set()
    for record in completed:
        rid = record.get("routine_id")
        if rid not in items:
            raise RoutineDataError("Recovery checkpoint targets a routine outside this restore")
        if "task" in record:
            task = record["task"]
            key = (rid, task["action_id"], task["data_index"])
            if key in acknowledged:
                raise RoutineDataError("Duplicate task checkpoint; inspect the journal")
            acknowledged[key] = (task, record["acknowledgement"])
        if record.get("cloud_param_acknowledged") or record.get("unchanged_workflow_verified"):
            cloud_done.add(rid)
    pending = job.get("pending_operation") or {}
    pending_rid = pending.get("routine_id")
    if pending and pending_rid not in items:
        raise RoutineDataError("Pending operation targets another routine")
    if pending.get("validity_report"):
        raise RoutineDataError("Validity-report outcome needs manual inspection; not replayed")
    if pending.get("task"):
        task = pending["task"]
        key = (pending_rid, task["action_id"], task["data_index"])
        if key not in acknowledged:
            if task["command"] != "set_scenes_segments":
                raise RoutineDataError("Unknown zone write cannot be inferred from zone IDs alone")
            segs = task["params"]["data"][0]["segs"]
            matches = [
                r
                for r in inventory.values()
                if r.get("map_flag") == plan["map_flag"]
                and r.get("segs") == segs
                and not r.get("zones")
            ]
            if len(matches) != 1:
                raise RoutineDataError(
                    "Timed-out room task needs exactly one matching inventory record; not retried"
                )
            acknowledged[key] = (task, [deepcopy(matches[0])])
    reused, skipped, cache = [], [], {}
    consumed = set()
    for rid, item in items.items():
        remaining = []
        for task in item["tasks"]:
            key = (rid, task["action_id"], task["data_index"])
            if key not in acknowledged:
                remaining.append(task)
                continue
            recorded_task, ack = acknowledged[key]
            if recorded_task != task:
                raise RoutineDataError("Task geometry or room mapping changed since the checkpoint")
            if not isinstance(ack, list) or len(ack) != 1 or not isinstance(ack[0], dict):
                raise RoutineDataError("Malformed saved task acknowledgement")
            saved = ack[0]
            live = inventory.get(saved.get("tid"))
            field = "segs" if task["command"] == "set_scenes_segments" else "zones"
            if (
                live is None
                or live.get("map_flag") != plan["map_flag"]
                or live.get(field) != saved.get(field)
                or live.get("zones" if field == "segs" else "segs")
            ):
                raise RoutineDataError("Acknowledged task is missing or changed in robot inventory")
            apply_task_response(item, task, ack, plan["map_flag"])
            consumed.add(key)
            cache[task_signature(task)] = deepcopy(ack)
            reused.append({"routine_id": rid, "task": deepcopy(task), "acknowledgement": ack})
        item["tasks"] = remaining
        current = item["previous_routine"]
        matches_target = (
            not remaining
            and workflows_match(item["workflow"], current["param"])
            and current.get("enabled") == item["expected_enabled"]
            and current.get("extra") is None
        )
        if matches_target:
            item["resume_verified"] = True
            skipped.append(rid)
        elif rid in cloud_done:
            raise RoutineDataError(
                "Previously restored routine changed; resume will not overwrite it"
            )
        elif (
            rid not in baseline
            or not workflows_match(baseline[rid]["param"], current["param"])
            or baseline[rid].get("enabled") != current.get("enabled")
        ):
            raise RoutineDataError("Unfinished routine changed since the recovery snapshot")
    if consumed != set(acknowledged):
        raise RoutineDataError("Recovery task no longer belongs to the restore plan")
    return {"skipped_routine_ids": skipped, "reused_tasks": reused}, cache
