"""Guarded routine CRUD with verified task reuse and durable mutation journals."""

import asyncio
import json
import re
from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import voluptuous as vol
from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store
from roborock.exceptions import RoborockException

from .api import (
    RoutineDataError,
    _compact_json,
    async_get_home_id,
    async_get_raw_routines,
    async_request,
)
from .const import CONF_ALLOW_WRITES, CONF_MAP_ENTITIES, DOMAIN
from .context import resolve_device
from .presentation import ROUTINE_ICONS, routine_icons, save_routine_icon
from .restore import (
    _rectangle,
    apply_task_response,
    command_items,
    encoded_workflow,
    workflows_match,
)
from .restore_services import _failure_details, _properties, _refresh_map, _require_idle, _store
from .revision import management_revision, revision
from .task_transport import send_saved_task
from .zone_store import known_ranges, remember_ranges

KINDS = {
    "rooms": "do_scenes_segments",
    "zones": "do_scenes_zones",
    "whole_house": "do_scenes_app_start",
}
RESERVED = {"tid", "map_flag", "segs", "zones", "source"}


def validate_cron(value):
    fields = value.split()
    bounds = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]
    if len(fields) != 5:
        raise RoutineDataError("Use a five-field cron expression")
    for field, (low, high) in zip(fields, bounds, strict=True):
        for part in field.split(","):
            if not re.fullmatch(r"(?:\*|\d+(?:-\d+)?)(?:/\d+)?", part):
                raise RoutineDataError("Invalid cron field")
            span, _, stride = part.partition("/")
            if stride and not 1 <= int(stride) <= high + 1:
                raise RoutineDataError("Invalid cron interval")
            if span != "*":
                numbers = [int(n) for n in span.split("-")]
                if any(not low <= n <= high for n in numbers) or numbers[0] > numbers[-1]:
                    raise RoutineDataError("Cron value outside its valid range")


def management_workflows_match(expected, actual):
    """Allow only observed legacy aliases on cloud PUT read-back, not lost settings."""
    left, right = deepcopy(expected), deepcopy(actual)
    for workflow in (left, right):
        if workflow.get("matchType") == "NONE":
            workflow.pop("matchType")
        for trigger in workflow.get("triggers", []):
            if trigger.get("type") == "TIMER" and trigger.get("entityId") == "TIMER":
                trigger["entityId"] = ""
    return workflows_match(left, right)


def inventory_records(result):
    if not isinstance(result, list):
        raise RoutineDataError(
            "Unsupported task inventory; task reuse and reconciliation are unavailable"
        )
    records = {}
    for item in result:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("tid"), str)
            or type(item.get("map_flag")) is not int
        ):
            raise RoutineDataError("Unsupported task inventory record")
        if item["tid"] in records:
            raise RoutineDataError("Ambiguous task inventory")
        records[item["tid"]] = deepcopy(item)
    return records


def editable_steps(routine, ranges):
    """Losslessly describe the supported sequential, one-data-entry builder subset."""
    workflow, items = command_items(routine["param"])
    if workflow["action"]["type"] != "S" or len(workflow["action"]["items"]) != len(items):
        raise RoutineDataError("Nested/parallel workflows are preserved read-only in this editor")
    steps = []
    for item in items:
        cmd = item["param"]
        kind = next((k for k, v in KINDS.items() if v == cmd.get("method")), None)
        if kind is None:
            raise RoutineDataError("Unsupported cleaning command")
        if kind == "whole_house":
            data = cmd.get("params")
        else:
            data = cmd.get("params", {}).get("data")
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            raise RoutineDataError("Multi-data command is preserved read-only")
        data = data[0]
        step = {
            "action_id": item["id"],
            "kind": kind,
            "settings": {k: deepcopy(v) for k, v in data.items() if k not in RESERVED},
        }
        if kind == "rooms":
            step["rooms"] = [s["sid"] for s in data["segs"]]
        elif kind == "zones":
            step["zones"] = [
                ranges.get(f"{routine['id']}:{item['id']}:0:{i}", z.get("range"))
                for i, z in enumerate(data["zones"])
            ]
        steps.append(step)
    return steps


def make_plan(current, draft, duid, flag, rooms, ranges, inventory):
    """Validate a high-level draft without sending commands or discarding metadata."""
    rid = draft.get("routine_id")
    old = next((r for r in current if r["id"] == rid), None)
    if rid is not None and old is None:
        raise RoutineDataError("Routine does not belong to the selected vacuum")
    name = draft.get("name", "").strip()
    if not name or len(name) > 100:
        raise RoutineDataError("Name must contain 1 to 100 characters")
    if any(r["name"] == name and r["id"] != rid for r in current):
        raise RoutineDataError("A routine with this name already exists")
    steps = draft.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 50:
        raise RoutineDataError("Choose between 1 and 50 cleaning steps")
    if old:
        old_steps = editable_steps(old, ranges)  # Fail closed on unsupported structures.
        workflow, originals = command_items(old["param"])
        if any(item.get("entityId") != duid for item in originals):
            raise RoutineDataError("Multi-device workflows are preserved read-only")
    else:
        old_steps, originals = [], []
        workflow = {
            "triggers": [],
            "action": {"type": "S", "items": []},
            "matchType": "NONE",
            "tagId": "1004.0",
        }
    old_by_id = {x["id"]: x for x in originals}
    used = set()
    items = []
    tasks = []
    geometry = {}
    reused = []
    next_id = max([x["id"] for x in originals] + [0]) + 1
    for step in steps:
        if not isinstance(step, dict) or step.get("kind") not in KINDS:
            raise RoutineDataError("Unknown cleaning step type")
        aid = step.get("action_id")
        if aid is None:
            aid = next_id
            next_id += 1
        if type(aid) is not int or aid < 0 or aid in used:
            raise RoutineDataError("Step IDs must be unique integers")
        if old and aid not in old_by_id and step.get("action_id") is not None:
            raise RoutineDataError(
                "Existing step ID is not in this routine; add new steps without an ID"
            )
        used.add(aid)
        settings = deepcopy(step.get("settings", {}))
        if not isinstance(settings, dict) or RESERVED.intersection(settings):
            raise RoutineDataError("Settings cannot override device or task references")
        _compact_json(settings)  # Finite JSON only, including unknown model settings.
        for key in ("fan_power", "water_box_mode", "mop_mode", "mop_template_id"):
            if key in settings and (type(settings[key]) is not int or settings[key] < 0):
                raise RoutineDataError("Native mode codes must be non-negative integers")
        if "repeat" in settings and (
            type(settings["repeat"]) is not int or not 1 <= settings["repeat"] <= 3
        ):
            raise RoutineDataError("Repeat count must be an integer from 1 to 3")
        original = old_by_id.get(aid)
        prior_step = next((x for x in old_steps if x["action_id"] == aid), None)
        same_kind = prior_step is not None and step["kind"] == prior_step["kind"]
        customized = bool(settings.get("new_segments") or settings.get("new_zones"))
        if customized and not same_kind:
            raise RoutineDataError(
                "Customized step bindings cannot be changed safely in this editor"
            )
        prior_data = None
        if same_kind:
            p = original["param"]["params"]
            prior_data = deepcopy(p[0] if step["kind"] == "whole_house" else p["data"][0])
        item = (
            deepcopy(original)
            if original
            else {"id": aid, "type": "CMD", "entityId": duid, "name": "", "finishDpIds": [130]}
        )
        item["entityId"] = duid
        cmd = deepcopy(item.get("param", {}))
        cmd["method"] = KINDS[step["kind"]]
        if original is None or "id" in cmd:
            cmd["id"] = aid
        if step["kind"] == "whole_house":
            data = deepcopy(settings)
            if prior_data is None:
                data["source"] = 101
            elif "source" in prior_data:
                data["source"] = prior_data["source"]
            cmd["params"] = [data]
        else:
            payload = {}
            if step["kind"] == "rooms":
                selected = step.get("rooms")
                if (
                    not isinstance(selected, list)
                    or not selected
                    or len(set(map(str, selected))) != len(selected)
                    or any(type(s) is not int or s not in rooms for s in selected)
                ):
                    raise RoutineDataError("Select existing, unique rooms")
                unchanged = same_kind and selected == prior_step["rooms"]
                payload["segs"] = (
                    deepcopy(prior_data["segs"]) if unchanged else [{"sid": s} for s in selected]
                )
            else:
                zones = step.get("zones")
                if not isinstance(zones, list) or not 1 <= len(zones) <= 10:
                    raise RoutineDataError("Choose 1 to 10 zone rectangles")
                unchanged = same_kind and zones == prior_step["zones"]
                if any(z is None for z in zones) and not unchanged:
                    raise RoutineDataError(
                        "Import original coordinates before changing this zone geometry"
                    )
                for zi, rect in enumerate(zones):
                    if rect is not None:
                        geometry[f"{rid if rid is not None else 'new'}:{aid}:0:{zi}"] = _rectangle(
                            rect
                        )
                payload["zones"] = (
                    deepcopy(prior_data["zones"])
                    if unchanged
                    else [{"range": _rectangle(z)} for z in zones]
                )
            if (settings.get("new_segments") or settings.get("new_zones")) and not unchanged:
                raise RoutineDataError(
                    "Change per-room Customize data in the Roborock app before changing geometry"
                )
            if prior_data and prior_data.get("map_flag") != flag:
                raise RoutineDataError("Switch to this routine task map before editing it")
            record = inventory.get(prior_data.get("tid")) if prior_data else None
            ref_key = "segs" if step["kind"] == "rooms" else "zones"
            # Inventory verifies the task still exists after a map restore.
            identity_key = "sid" if ref_key == "segs" else "zid"
            valid = (
                record is not None
                and record.get("map_flag") == flag
                and isinstance(record.get(ref_key), list)
                and [r.get(identity_key) for r in record[ref_key] if isinstance(r, dict)]
                == [r.get(identity_key) for r in prior_data[ref_key]]
            )
            if unchanged and valid:
                data = {**prior_data, **settings}
                reused.append({"action_id": aid, "tid": prior_data["tid"]})
            else:
                if customized:
                    raise RoutineDataError(
                        "Customized tasks require a verified reusable binding; "
                        "rebuild them in the Roborock app first"
                    )
                if unchanged and not draft.get("rebuild_tasks", False):
                    raise RoutineDataError(
                        "Existing task cannot be verified; explicitly choose rebuild_tasks "
                        "after reviewing inventory. No duplicate task was allocated."
                    )
                if step["kind"] == "zones" and any(z is None for z in step["zones"]):
                    raise RoutineDataError(
                        "Zone task cannot be verified and its original coordinates are missing"
                    )
                # Re-registration contains only geometry, never cleaning execution.
                native = (
                    {"segs": payload["segs"]}
                    if ref_key == "segs"
                    else {"zones": [{"range": _rectangle(z)} for z in step["zones"]]}
                )
                tasks.append(
                    {
                        "action_id": aid,
                        "data_index": 0,
                        "command": KINDS[step["kind"]].replace("do_", "set_", 1),
                        "params": {"data": [native]},
                    }
                )
                data = {**settings, **payload, "map_flag": flag, "tid": ""}
                if ref_key == "zones":
                    for zone in data["zones"]:
                        zone.setdefault("repeat", settings.get("repeat", 1))
            params = deepcopy(original["param"].get("params", {})) if same_kind else {}
            params["data"] = [data]
            if not same_kind:
                params.setdefault("source", 101)
            cmd["params"] = params
        item["param"] = cmd
        items.append(item)
    workflow["action"]["items"] = items
    # Editing schedules is explicit; omitted schedules preserve the original exactly.
    if "triggers" in draft:
        triggers = deepcopy(draft["triggers"])
        if not isinstance(triggers, list) or len(triggers) > 10:
            raise RoutineDataError("Schedules must be a list of at most ten timers")
        for timer in triggers:
            if (
                not isinstance(timer, dict)
                or timer.get("type") != "TIMER"
                or timer.get("entityId", "") not in ("", "TIMER")
            ):
                raise RoutineDataError("Only TIMER schedules are supported")
            schedule = (
                json.loads(timer["param"])
                if isinstance(timer.get("param"), str)
                else timer.get("param")
            )
            if (
                not isinstance(schedule, dict)
                or type(schedule.get("enabled")) is not bool
                or not isinstance(schedule.get("cron"), str)
                or not isinstance(schedule.get("timeZoneId"), str)
            ):
                raise RoutineDataError("Timer needs cron, timezone and explicit enabled state")
            timer["param"] = _compact_json(schedule)
            validate_cron(schedule["cron"])
            try:
                ZoneInfo(schedule["timeZoneId"])
            except (ZoneInfoNotFoundError, ValueError) as err:
                raise RoutineDataError("Use a valid IANA timezone") from err
        workflow["triggers"] = triggers
    expected_enabled = draft.get("enabled", False) if old is None else old.get("enabled")
    if type(expected_enabled) is not bool:
        raise RoutineDataError("Routine enablement is unknown")
    changed = old is None or not workflows_match(workflow, old["param"]) or bool(tasks)
    if old and not expected_enabled and changed:
        if not draft.get("allow_auto_enable", False):
            raise RoutineDataError(
                "Editing a disabled workflow may re-enable it; "
                "explicitly allow_auto_enable or edit it in the app"
            )
        expected_enabled = True
    return {
        "routine_id": rid,
        "name": name,
        "workflow": workflow,
        "tasks": tasks,
        "zone_ranges": geometry,
        "reused_tasks": reused,
        "expected_enabled": expected_enabled,
        "workflow_changed": changed,
        "previous_routine": deepcopy(old),
    }


def retained_tids(routines, duid=None):
    """Collect references from every routine, including disabled and scheduled ones."""
    tids = set()
    for routine in routines:
        _, items = command_items(routine["param"])
        for item in items:
            if duid is not None and item.get("entityId") != duid:
                raise RoutineDataError("Multi-device workflows prevent safe reconciliation")
            cmd = item["param"]
            if cmd.get("method") == "do_scenes_app_start":
                continue
            if cmd.get("method") not in ("do_scenes_segments", "do_scenes_zones"):
                raise RoutineDataError("Unknown command: refusing to reconcile native tasks")
            for data in cmd["params"]["data"]:
                if not isinstance(data.get("tid"), str) or not data["tid"]:
                    raise RoutineDataError("Missing task ID: refusing to reconcile")
                tids.add(data["tid"])
    return sorted(tids)


class RoutineManager:
    def __init__(self, hass):
        self.hass = hass

    async def handle(self, action, data):
        if action == "devices":
            return {
                "devices": [
                    {
                        "device_id": v.device_id,
                        "name": v.name,
                        "writes_enabled": e.options.get(CONF_ALLOW_WRITES, False),
                    }
                    for e in self.hass.config_entries.async_entries(DOMAIN)
                    if e.state is ConfigEntryState.LOADED
                    for v in e.runtime_data.vacuums
                ]
            }
        entry, source, vacuum = resolve_device(self.hass, data["device_id"])
        coordinator = entry.runtime_data
        store = Store(
            self.hass,
            1,
            f"{DOMAIN}.{entry.entry_id}.{vacuum.duid}.management",
            private=True,
            atomic_writes=True,
        )
        async with coordinator.mutation_lock:
            if action == "set_icon":
                try:
                    return await save_routine_icon(
                        self.hass, entry, vacuum, data["routine_id"], data["icon"]
                    )
                except OSError as err:
                    raise HomeAssistantError("Unable to save the local routine icon") from err
            props = _properties(source, vacuum.duid)
            flag, rooms = await _refresh_map(props)
            session = async_get_clientsession(self.hass)
            current = await async_get_raw_routines(session, dict(source.data), vacuum.duid)
            token = management_revision(current, flag, rooms)
            archive = await _store(self.hass, entry, vacuum).async_load() or {}
            ranges = await known_ranges(self.hass, entry, vacuum, current, flag, archive)
            channel = getattr(props, "_mqtt_rpc_channel", None)
            inventory, inventory_warning = {}, None
            if action in ("list", "save", "reconcile"):
                try:
                    async with asyncio.timeout(15):
                        inventory = inventory_records(
                            await channel.send_command("get_scenes_valid_tids")
                        )
                except (RoborockException, TimeoutError, AttributeError, RoutineDataError):
                    inventory_warning = (
                        "Task inventory unavailable; saved task reuse and cleanup are disabled"
                    )
            if action == "list":
                mode_options = {}
                for field, attr in (
                    ("fan_power", "fan_speed_mapping"),
                    ("water_box_mode", "water_mode_mapping"),
                    ("mop_mode", "mop_route_mapping"),
                ):
                    try:
                        mapping = getattr(props.status, attr, {})
                        if isinstance(mapping, dict):
                            mode_options[field] = {int(k): str(v) for k, v in mapping.items()}
                    except (AttributeError, TypeError, ValueError, RoborockException):
                        mode_options[field] = {}
                editable = []
                for routine in current:
                    item = deepcopy(routine)
                    try:
                        item["steps"] = editable_steps(routine, ranges)
                    except (RoutineDataError, KeyError, TypeError) as err:
                        item["read_only_reason"] = (
                            str(err)
                            if isinstance(err, RoutineDataError)
                            else "Unsupported workflow data"
                        )
                    editable.append(item)
                coordinator.async_set_updated_data(
                    {**(coordinator.data or {}), vacuum.duid: current}
                )
                journal = await store.async_load() or {"jobs": {}}
                return {
                    "routines": editable,
                    "mode_options": mode_options,
                    "map_entity_id": entry.options.get(CONF_MAP_ENTITIES, {}).get(vacuum.device_id),
                    "routine_icons": {
                        key: value
                        for key, value in (await routine_icons(self.hass, entry, vacuum)).items()
                        if any(str(r["id"]) == key for r in current)
                    },
                    "revision": token,
                    "map_flag": flag,
                    "rooms": rooms,
                    "zone_ranges": ranges,
                    "task_inventory": list(inventory.values()),
                    "warning": inventory_warning,
                    "writes_enabled": entry.options.get(CONF_ALLOW_WRITES, False),
                    "jobs": journal["jobs"],
                }
            if action not in ("save", "delete", "reconcile", "acknowledge"):
                raise RoutineDataError("Unknown management action")
            dry_run = data.get("dry_run", True)
            actual = not dry_run
            if actual and (
                not entry.options.get(CONF_ALLOW_WRITES, False) or data.get("confirm") is not True
            ):
                raise RoutineDataError(
                    "Enable experimental writes in Options and confirm this operation"
                )
            if data.get("expected_revision") != token:
                raise RoutineDataError(
                    "Routine data changed or revision missing; refresh and preview again"
                )
            target = next((r for r in current if r["id"] == data.get("routine_id")), None)
            if action == "acknowledge":
                journal = await store.async_load() or {"jobs": {}}
                failed = journal["jobs"].get(data.get("job_id"))
                if failed is None or failed.get("status") not in (
                    "in_progress",
                    "partial_or_unknown_do_not_retry",
                ):
                    raise RoutineDataError("No unresolved management job with this ID")
                if actual:
                    failed["status"] = "reviewed_by_admin"
                    failed["reviewed_revision"] = token
                    await store.async_save(journal)
                return {
                    "dry_run": dry_run,
                    "job_id": data["job_id"],
                    "current_revision": token,
                    "current_routines": current,
                    "warning": (
                        "Review current robot/cloud state and previous job before acknowledging; "
                        "this neither retries nor rolls back anything."
                    ),
                }
            if action == "save":
                plan = make_plan(current, data, vacuum.duid, flag, rooms, ranges, inventory)
            elif action == "delete":
                if target is None:
                    raise RoutineDataError("Routine not found on selected vacuum")
                plan = {
                    "routine_id": target["id"],
                    "name": target["name"],
                    "previous_routine": deepcopy(target),
                    "native_cleanup": False,
                }
            else:
                if inventory_warning:
                    raise RoutineDataError(inventory_warning)
                restore_jobs = list(archive.get("jobs", {}).values())
                if restore_jobs and restore_jobs[-1].get("status") != "workflow_restore_verified":
                    raise RoutineDataError(
                        "Latest restore job is unresolved; inspect it before native reconciliation"
                    )
                keep = retained_tids(current, vacuum.duid)
                if not set(keep).issubset(inventory):
                    raise RoutineDataError(
                        "Referenced tasks missing from inventory; "
                        "repair routines before reconciling"
                    )
                if not keep:
                    raise RoutineDataError("Empty inventory reconciliation is not supported safely")
                plan = {
                    "retained_tids": keep,
                    "unreferenced_tids": sorted(set(inventory) - set(keep)),
                    "command": "reunion_scenes",
                    "warning": (
                        "Experimental: remove unreferenced native tasks across this device, "
                        "not cloud routines. Review all retained IDs. No automatic retry."
                    ),
                }
            result = {
                "dry_run": dry_run,
                "action": action,
                "revision": token,
                "plan": plan,
                "warning": inventory_warning,
            }
            if dry_run:
                return result
            await _require_idle(props, flag)
            if plan.get("tasks") and not callable(getattr(channel, "send_command", None)):
                raise RoutineDataError("Official MQTT saved-task channel unavailable")
            journal = await store.async_load() or {"jobs": {}}
            if any(
                j.get("status") in ("in_progress", "partial_or_unknown_do_not_retry_blindly")
                for j in archive.get("jobs", {}).values()
            ):
                raise RoutineDataError(
                    "An unresolved restore job exists; inspect Backups recovery jobs "
                    "before another write"
                )
            if any(
                j.get("status") in ("in_progress", "partial_or_unknown_do_not_retry")
                for j in journal["jobs"].values()
            ):
                raise RoutineDataError(
                    "An unfinished management job exists; inspect it before another write"
                )
            job_id = uuid4().hex
            job = {
                "job_id": job_id,
                "action": action,
                "status": "in_progress",
                "created_at": datetime.now(UTC).isoformat(),
                "before": deepcopy(current),
                "plan": deepcopy(plan),
                "completed": [],
                "pending": None,
            }
            journal["jobs"][job_id] = job
            await store.async_save(journal)
            phase = "context_check"

            async def check():
                live_entry, live_source, _ = resolve_device(self.hass, vacuum.device_id)
                if (
                    live_entry is not entry
                    or live_source is not source
                    or entry.runtime_data is not coordinator
                    or not entry.options.get(CONF_ALLOW_WRITES, False)
                    or _properties(source, vacuum.duid) is not props
                ):
                    raise RoutineDataError("Account, runtime or write authorization changed")
                await _require_idle(props, flag)
                await props.rooms.refresh()
                live_rooms = {
                    r.segment_id: r.raw_name for r in props.rooms.rooms or [] if r.raw_name
                }
                if live_rooms != rooms:
                    raise RoutineDataError("Room table changed during management operation")

            async def checkpoint(operation):
                await check()
                job["pending"] = operation
                await store.async_save(journal)

            async def checkpoint_timeout(evidence):
                job["pending"]["timeout_reconciliation"] = deepcopy(evidence)
                await store.async_save(journal)

            async def check_task_context():
                await check()
                if getattr(props, "_mqtt_rpc_channel", None) is not channel:
                    raise RoutineDataError("Saved-task channel changed during reconciliation")

            try:
                task_ack_cache = {}
                for task in plan.get("tasks", []):
                    phase = "native_task_request"
                    await checkpoint({"task": task})
                    signature = _compact_json([task["command"], task["params"]])
                    if signature in task_ack_cache:
                        ack = deepcopy(task_ack_cache[signature])
                        evidence = None
                    else:
                        ack, evidence = await send_saved_task(
                            channel, task, flag, check_task_context, checkpoint_timeout
                        )
                    apply_task_response(plan, task, ack, flag)
                    task_ack_cache[signature] = deepcopy(ack)
                    job["completed"].append(
                        {
                            "task": task,
                            "acknowledgement": ack,
                            **({"timeout_reconciliation": evidence} if evidence else {}),
                        }
                    )
                    job["pending"] = None
                    await store.async_save(journal)
                fresh = await async_get_raw_routines(session, dict(source.data), vacuum.duid)
                if revision(fresh) != revision(current):
                    raise RoutineDataError(
                        "App edits detected before cloud write; operation stopped"
                    )
                if action == "save":
                    rid = plan["routine_id"]
                    if rid is None:
                        phase = "home_lookup"
                        home_id = await async_get_home_id(session, dict(source.data))
                        phase = "cloud_create"
                        await checkpoint({"create": plan["name"]})
                        body = {
                            "name": plan["name"],
                            "homeId": home_id,
                            "type": "WORKFLOW",
                            "enabled": plan["expected_enabled"],
                            "param": encoded_workflow(plan["workflow"]),
                        }
                        await async_request(
                            session, dict(source.data), "post", "/v2/user/scene", body=body
                        )
                    else:
                        if plan["workflow_changed"]:
                            phase = "cloud_param"
                            await checkpoint({"routine_id": rid, "param": True})
                            await async_request(
                                session,
                                dict(source.data),
                                "put",
                                f"/user/scene/{rid}/param",
                                body=encoded_workflow(plan["workflow"]),
                            )
                            job["completed"].append({"cloud_param_acknowledged": True})
                            await store.async_save(journal)
                        if plan["name"] != plan["previous_routine"]["name"]:
                            phase = "cloud_rename"
                            await checkpoint({"routine_id": rid, "rename": True})
                            await async_request(
                                session,
                                dict(source.data),
                                "put",
                                f"/user/scene/{rid}/name",
                                formdata={"name": plan["name"]},
                            )
                    phase = "readback"
                    after = await async_get_raw_routines(session, dict(source.data), vacuum.duid)
                    matches = [
                        r
                        for r in after
                        if (
                            r["id"] == rid
                            if rid is not None
                            else r["id"] not in {x["id"] for x in current}
                            and r["name"] == plan["name"]
                        )
                    ]
                    if len(matches) != 1:
                        raise RoutineDataError(
                            "Created/updated routine cannot be uniquely verified; "
                            "do not retry creation"
                        )
                    saved = matches[0]
                    rid = saved["id"]
                    if (
                        saved["name"] != plan["name"]
                        or not management_workflows_match(plan["workflow"], saved["param"])
                        or saved.get("enabled") != plan["expected_enabled"]
                    ):
                        raise RoutineDataError(
                            "Cloud workflow, name or enablement read-back mismatch"
                        )
                    resolved = {
                        k.replace("new:", f"{rid}:", 1): v for k, v in plan["zone_ranges"].items()
                    }
                    await remember_ranges(self.hass, entry, vacuum, after, flag, resolved)
                    result["routine"] = saved
                elif action == "delete":
                    phase = "cloud_delete"
                    await checkpoint({"delete": target["id"]})
                    await async_request(
                        session, dict(source.data), "delete", f"/user/scene/{target['id']}"
                    )
                    after = await async_get_raw_routines(session, dict(source.data), vacuum.duid)
                    if any(r["id"] == target["id"] for r in after):
                        raise RoutineDataError("Delete not verified; do not repeat blindly")
                    expected = [r for r in current if r["id"] != target["id"]]
                    if revision(after) != revision(expected):
                        raise RoutineDataError("Other routine data changed during deletion")
                else:
                    phase = "native_reconciliation"
                    await checkpoint({"reconcile": plan["retained_tids"]})
                    async with asyncio.timeout(15):
                        await channel.send_command(
                            "reunion_scenes",
                            params={"data": [{"tid": tid} for tid in plan["retained_tids"]]},
                        )
                    verified = inventory_records(
                        await channel.send_command("get_scenes_valid_tids")
                    )
                    if set(verified) != set(plan["retained_tids"]):
                        raise RoutineDataError("Native reconciliation read-back mismatch")
                    for tid in plan["retained_tids"]:
                        for field in ("map_flag", "segs", "zones"):
                            if verified[tid].get(field) != inventory[tid].get(field):
                                raise RoutineDataError(
                                    "Native reconciliation changed a retained task"
                                )
                    after = await async_get_raw_routines(session, dict(source.data), vacuum.duid)
                    if revision(after) != revision(current):
                        raise RoutineDataError("Cloud routines changed during reconciliation")
                # Never let a multi-request operation silently change unrelated routines.
                if action == "save":
                    untouched = [r for r in current if r["id"] != plan["routine_id"]]
                    after_untouched = [r for r in after if r["id"] != rid]
                    if revision(untouched) != revision(after_untouched):
                        raise RoutineDataError("Unrelated routine data changed during save")
                job["status"] = "verified"
                job["pending"] = None
                await store.async_save(journal)
                coordinator.async_set_updated_data({**(coordinator.data or {}), vacuum.duid: after})
                return {**result, "job_id": job_id, "verified": True, "cleaning_started": False}
            except Exception as err:
                job["status"] = "partial_or_unknown_do_not_retry"
                job["failure"] = _failure_details(err, phase)
                await store.async_save(journal)
                raise HomeAssistantError(
                    f"Management stopped during {phase}; inspect job {job_id} before retrying"
                ) from None


def async_setup_management_services(hass):
    manager = RoutineManager(hass)
    hass.data.setdefault(DOMAIN, {})["manager"] = manager
    base = {vol.Required("device_id"): str}
    gates = {
        vol.Optional("dry_run", default=True): bool,
        vol.Optional("confirm", default=False): bool,
        vol.Required("expected_revision"): str,
    }
    schemas = {
        "get_management_data": ("list", base),
        "set_routine_icon": (
            "set_icon",
            {
                **base,
                vol.Required("routine_id"): vol.All(int, vol.Range(min=1)),
                vol.Required("icon"): vol.In(ROUTINE_ICONS),
            },
        ),
        "save_routine": (
            "save",
            {
                **base,
                **gates,
                vol.Optional("routine_id"): vol.All(int, vol.Range(min=1)),
                vol.Required("name"): str,
                vol.Required("steps"): [dict],
                vol.Optional("triggers"): [dict],
                vol.Optional("enabled", default=False): bool,
                vol.Optional("allow_auto_enable", default=False): bool,
                vol.Optional("rebuild_tasks", default=False): bool,
            },
        ),
        "delete_routine": (
            "delete",
            {**base, **gates, vol.Required("routine_id"): vol.All(int, vol.Range(min=1))},
        ),
        "reconcile_saved_tasks": ("reconcile", {**base, **gates}),
        "acknowledge_management_job": (
            "acknowledge",
            {**base, **gates, vol.Required("job_id"): str},
        ),
    }
    for name, (action, schema) in schemas.items():

        async def handle(call, action=action):
            try:
                return await manager.handle(action, dict(call.data))
            except (RoutineDataError, ValueError, KeyError, TypeError) as err:
                raise ServiceValidationError(
                    str(err) if isinstance(err, RoutineDataError) else "Invalid routine draft"
                ) from err
            except (RoborockException, ClientError, TimeoutError) as err:
                raise HomeAssistantError("Unable to prepare routine management operation") from err

        async_register_admin_service(
            hass,
            DOMAIN,
            name,
            handle,
            schema=vol.Schema(schema),
            supports_response=SupportsResponse.ONLY,
        )
    return manager
