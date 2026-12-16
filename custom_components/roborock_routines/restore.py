"""Pure, fail-closed restore planning. No cleaning commands are sent here."""

import json
import math
from copy import deepcopy

from .api import RoutineDataError, _compact_json, _decode_actions, _decode_object


def command_items(workflow):
    """Yield commands in their original group order; reject unsupported structures."""
    workflow = _decode_object(workflow, "workflow")
    _decode_actions(workflow.get("action"))

    def walk(item):
        if not isinstance(item, dict):
            raise RoutineDataError("Action must be an object")
        if item.get("type") in ("S", "P"):
            if not isinstance(item.get("items"), list) or not item["items"]:
                raise RoutineDataError("Restore requires nonempty action groups")
            for child in item["items"]:
                yield from walk(child)
        elif item.get("type") == "CMD":
            yield item
        else:
            raise RoutineDataError("Unsupported action type in restore")

    return workflow, list(walk(workflow.get("action")))


def encoded_workflow(workflow):
    """PUT /param expects the workflow object with JSON-string command params."""
    result, items = command_items(workflow)
    for item in items:
        item["param"] = _compact_json(item["param"])
    return result


def schedule_definition(triggers):
    """Ignore only positive numeric TIMER row IDs reassigned by the cloud.

    Order, timer parameters (including enabled/cron/timezone), entity targets,
    types, and unknown fields still compare exactly. Never mutate snapshots.
    """
    result = deepcopy(triggers)
    if isinstance(result, list):
        for trigger in result:
            if isinstance(trigger, dict) and trigger.get("type") == "TIMER":
                if isinstance(trigger.get("param"), str):
                    try:
                        decoded = json.loads(trigger["param"])
                    except (json.JSONDecodeError, TypeError):
                        pass
                    else:
                        if isinstance(decoded, dict):
                            trigger["param"] = decoded
            if (
                isinstance(trigger, dict)
                and trigger.get("type") == "TIMER"
                and type(trigger.get("id")) is int
                and trigger["id"] > 0
            ):
                trigger.pop("id")
    return result


def workflows_match(expected, actual):
    """Compare every workflow field except cloud-managed timer row IDs."""
    left, right = deepcopy(expected), deepcopy(actual)
    for workflow in (left, right):
        if isinstance(workflow, dict) and "triggers" in workflow:
            workflow["triggers"] = schedule_definition(workflow["triggers"])
    return left == right


def _rectangle(value):
    if (
        not isinstance(value, list)
        or len(value) != 4
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in value)
        or value[0] >= value[2]
        or value[1] >= value[3]
    ):
        raise RoutineDataError(
            "Zone range must be [x1,y1,x2,y2] with increasing finite coordinates"
        )
    return list(value)


def build_plan(snapshot, current, rooms, map_flag, duid, room_mapping=None, zone_ranges=None):
    """Preflight ALL routines before any mutation; return blockers instead of guessing.

    zone_ranges keys are '<routine_id>:<action_id>:<data_index>:<zone_index>'.
    Explicit room_mapping maps old numeric segment IDs (string keys) to current IDs.
    """
    if snapshot.get("version") != 1 or snapshot.get("duid") != duid:
        raise RoutineDataError("Backup belongs to another vacuum or has an unsupported version")
    if (
        snapshot.get("map_flag") != map_flag
        or type(map_flag) is not int
        or type(snapshot.get("map_flag")) is not int
    ):
        raise RoutineDataError("Selected map does not match the backup; maps are never switched")
    saved = snapshot.get("routines")
    if not isinstance(saved, list) or not saved:
        raise RoutineDataError("Backup has no routine definitions")
    current_by_id = {str(item["id"]): item for item in current}
    by_name = {}
    for sid, name in rooms.items():
        by_name.setdefault(name, []).append(sid)
    room_mapping, zone_ranges = room_mapping or {}, zone_ranges or {}
    plans, blockers = [], []
    seen = set()
    for routine in saved:
        rid = str(routine["id"])
        if rid in seen:
            raise RoutineDataError("Backup contains duplicate routine IDs")
        seen.add(rid)
        live = current_by_id.get(rid)
        if live is None or live["name"] != routine["name"]:
            blockers.append(
                {"routine_id": routine["id"], "reason": "Existing routine missing or renamed"}
            )
            continue
        try:
            if type(routine.get("enabled")) is not bool:
                raise RoutineDataError("Backup is missing the intended routine enablement")
            workflow, items = command_items(routine["param"])
            if schedule_definition(workflow.get("triggers", [])) != schedule_definition(
                live.get("param", {}).get("triggers", [])
            ):
                raise RoutineDataError(
                    "Schedule differs from backup; live timers will not be overwritten"
                )
            action_ids = [item.get("id") for item in items]
            if any(type(i) is not int or i < 0 for i in action_ids) or len(set(action_ids)) != len(
                action_ids
            ):
                raise RoutineDataError("Backup requires unique numeric action IDs")
            tasks = []
            for item in items:
                if item.get("entityId") != duid:
                    raise RoutineDataError("Backup command targets a different vacuum")
                command = item["param"]
                method = command.get("method")
                if method == "do_scenes_app_start":
                    continue  # Full-house cleaning has no saved task to recreate.
                if method not in ("do_scenes_segments", "do_scenes_zones"):
                    raise RoutineDataError("Unsupported workflow command; refusing partial restore")
                data = command.get("params", {}).get("data")
                if not isinstance(data, list) or not data:
                    raise RoutineDataError("Saved task has no data entries")
                for index, entry in enumerate(data):
                    if entry.get("map_flag") != map_flag:
                        raise RoutineDataError("Task belongs to another map")
                    if entry.get("new_segments") or entry.get("new_zones"):
                        raise RoutineDataError(
                            "Per-room/zone Customize restoration is not yet supported"
                        )
                    if method == "do_scenes_segments":
                        refs = entry.get("segs")
                        if not isinstance(refs, list) or not refs:
                            raise RoutineDataError("Room task has no segments")
                        mapped = []
                        for ref in refs:
                            old_sid = ref.get("sid")
                            name = snapshot.get("rooms", {}).get(str(old_sid))
                            if str(old_sid) in room_mapping:
                                sid = room_mapping[str(old_sid)]
                            else:
                                # A backup taken while invalid is not evidence that
                                # a current SID had the same name on the original map.
                                if routine.get("extra"):
                                    extra = _decode_object(routine["extra"], "routine extra")
                                    if item.get("id") in extra.get("invalidActions", []):
                                        raise RoutineDataError(
                                            "Invalid-source backup: provide room_mapping "
                                            f"for segment {old_sid}"
                                        )
                                matches = by_name.get(name, [])
                                if len(matches) != 1:
                                    raise RoutineDataError(
                                        f"Missing or ambiguous room name for segment {old_sid}"
                                    )
                                sid = matches[0]
                            if type(sid) is not int or sid not in rooms:
                                raise RoutineDataError("Mapped room ID is not in the current map")
                            mapped.append({**ref, "sid": sid})
                        payload = {"segs": mapped}
                    else:
                        refs = entry.get("zones")
                        if not isinstance(refs, list) or not refs:
                            raise RoutineDataError("Zone task has no zones")
                        zones = []
                        for zi, ref in enumerate(refs):
                            key = f"{rid}:{item['id']}:{index}:{zi}"
                            value = zone_ranges.get(
                                key, snapshot.get("zone_ranges", {}).get(key, ref.get("range"))
                            )
                            if value is None:
                                raise RoutineDataError(f"Missing original zone coordinates: {key}")
                            zones.append({"range": _rectangle(value)})
                        payload = {"zones": zones}
                    tasks.append(
                        {
                            "action_id": item["id"],
                            "data_index": index,
                            "command": method.replace("do_scenes_", "set_scenes_"),
                            "params": {"data": [payload]},
                        }
                    )
            plans.append(
                {
                    "routine_id": routine["id"],
                    "name": routine["name"],
                    "workflow": workflow,
                    "expected_enabled": routine["enabled"],
                    "tasks": tasks,
                    "previous_routine": deepcopy(live),
                }
            )
        except (RoutineDataError, KeyError, TypeError, AttributeError) as err:
            reason = str(err) if isinstance(err, RoutineDataError) else "Malformed backup task"
            blockers.append({"routine_id": routine["id"], "reason": reason})
    return {"ready": not blockers, "blockers": blockers, "routines": plans, "map_flag": map_flag}


def apply_task_response(plan, task, response, map_flag):
    """Validate robot acknowledgement before patching the cloud workflow."""
    if not isinstance(response, list) or len(response) != 1 or not isinstance(response[0], dict):
        raise RoutineDataError("Unsupported saved-task response; no cloud update sent")
    result = response[0]
    if (
        not isinstance(result.get("tid"), str)
        or not result["tid"]
        or type(result.get("map_flag")) is not int
        or result.get("map_flag") != map_flag
    ):
        raise RoutineDataError("Saved-task response missing task ID or matching map")
    workflow, items = command_items(plan["workflow"])
    matches = [item for item in items if item.get("id") == task["action_id"]]
    if len(matches) != 1:
        raise RoutineDataError("Ambiguous action ID in restored workflow")
    entry = matches[0]["param"]["params"]["data"][task["data_index"]]
    if task["command"] == "set_scenes_segments":
        expected = task["params"]["data"][0]["segs"]
        if result.get("segs") != expected:
            raise RoutineDataError("Robot did not acknowledge the requested rooms exactly")
        entry["segs"] = deepcopy(expected)
    else:
        returned = result.get("zones")
        if (
            not isinstance(returned, list)
            or len(returned) != len(entry["zones"])
            or any(
                not isinstance(z, dict) or type(z.get("zid")) is not int or z["zid"] < 0
                for z in returned
            )
            or len({z["zid"] for z in returned}) != len(returned)
        ):
            raise RoutineDataError("Robot did not return matching zone IDs")
        entry["zones"] = [
            {**{k: v for k, v in old.items() if k != "range"}, "zid": new["zid"]}
            for old, new in zip(entry["zones"], returned, strict=True)
        ]
    entry["tid"] = result["tid"]
    entry["map_flag"] = map_flag
    plan["workflow"] = workflow
