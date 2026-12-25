"""Private local snapshots and two-phase, non-cleaning restoration of existing routines."""

import asyncio
import re
from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4

import voluptuous as vol
from aiohttp import ClientError
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store
from roborock.exceptions import RoborockException

from .api import (
    RoutineDataError,
    _compact_json,
    async_get_raw_routines,
    async_request,
    prepare_validity_report,
)
from .const import CONF_ALLOW_WRITES, DOMAIN
from .context import resolve_device
from .recovery import inventory_records, prepare_resume
from .restore import _rectangle, apply_task_response, build_plan, encoded_workflow, workflows_match
from .revision import management_revision
from .task_transport import send_saved_task
from .zone_store import known_ranges, remember_ranges


def _failure_details(err, phase):
    """Keep useful diagnostics without saving arbitrary transport/auth payloads."""
    details = {"phase": phase, "exception_type": type(err).__name__}
    if isinstance(err, RoutineDataError):
        details["reason"] = str(err)
    elif isinstance(err, TimeoutError) or (
        phase == "native_task_request"
        and isinstance(err, RoborockException)
        and re.fullmatch(r"Command timed out after \d+(?:\.\d+)?s", str(err))
    ):
        details["reason"] = "Request timed out; its outcome may be unknown"
    else:
        details["reason"] = "Request or checkpoint failed; inspect the pending operation"
        if phase == "native_task_request" and isinstance(err, RoborockException):
            # Only a numeric device error code is safe to extract from raw errors.
            match = re.search(r"[\"']?code[\"']?\s*[:=]\s*(-?\d{1,10})\b", str(err))
            if match:
                details["native_error_code"] = int(match[1])
    return details


def _response_shape(response):
    """Describe unsupported native acknowledgements without retaining raw data."""
    shape = {"type": type(response).__name__}
    if isinstance(response, list):
        shape["length"] = len(response)
        if response and isinstance(response[0], dict):
            # Fixed protocol keys only; never copy arbitrary keys or values.
            shape["first_item_fields"] = [
                key for key in ("tid", "map_flag", "zones", "segs", "error") if key in response[0]
            ]
    return shape


def _routine_id(value):
    if type(value) is not int or value <= 0:
        raise vol.Invalid("Routine IDs must be positive integers")
    return value


def _properties(source, duid):
    values = getattr(getattr(source, "runtime_data", None), "values", None)
    if not callable(values):
        raise RoutineDataError("Official Roborock runtime is not ready")
    matches = [
        item.properties_api
        for item in values()
        if getattr(item, "duid", None) == duid and hasattr(item, "properties_api")
    ]
    if len(matches) != 1:
        raise RoutineDataError("Cannot uniquely resolve the official vacuum runtime")
    return matches[0]


async def _refresh_map(properties):
    await properties.status.refresh()
    await properties.rooms.refresh()
    flag = properties.maps.current_map
    if type(flag) is not int:
        raise RoutineDataError("Current map is unknown")
    rooms = {
        item.segment_id: item.raw_name for item in properties.rooms.rooms or [] if item.raw_name
    }
    if len(set(rooms.values())) != len(rooms):
        raise RoutineDataError("Current room names are ambiguous")
    return flag, rooms


async def _require_idle(properties, map_flag):
    await properties.status.refresh()
    status = properties.status
    if (
        status.state != 8
        or status.in_cleaning != 0
        or status.in_returning != 0
        or properties.maps.current_map != map_flag
    ):
        raise RoutineDataError(
            "Restore requires the matching map, docked vacuum and completed cleaning"
        )


def _store(hass, entry, vacuum):
    coordinator = entry.runtime_data
    if not hasattr(coordinator, "restore_stores"):
        coordinator.restore_stores = {}
    if vacuum.duid not in coordinator.restore_stores:
        coordinator.restore_stores[vacuum.duid] = Store(
            hass,
            1,
            f"{DOMAIN}.{entry.entry_id}.{vacuum.duid}.routine_backups",
            private=True,
            atomic_writes=True,
        )
    return coordinator.restore_stores[vacuum.duid]


def _snapshot(routines, duid, flag, rooms, zone_ranges, name=None):
    return {
        "version": 1,
        **({"name": name.strip()} if name and name.strip() else {}),
        "backup_id": uuid4().hex,
        "created_at": datetime.now(UTC).isoformat(),
        "duid": duid,
        "map_flag": flag,
        "rooms": {str(k): v for k, v in rooms.items()},
        "zone_ranges": deepcopy(zone_ranges),
        "routines": deepcopy(routines),
    }


def async_setup_restore_services(hass):
    async def handle(call):
        entry, source, vacuum = resolve_device(
            hass,
            call.data["device_id"],
            allow_source_unloaded=call.service
            in ("get_routine_backups", "acknowledge_restore_job", "delete_routine_backup"),
        )
        coordinator = entry.runtime_data
        store = _store(hass, entry, vacuum)
        try:
            async with coordinator.mutation_lock:
                archive = deepcopy(await store.async_load() or {"backups": {}, "jobs": {}})
                if call.service == "delete_routine_backup":
                    if not call.data["confirm"]:
                        raise RoutineDataError("Confirm permanent deletion of this local backup")
                    backup_id = call.data["backup_id"]
                    if backup_id not in archive["backups"]:
                        raise RoutineDataError("Unknown backup ID")
                    protected = [
                        key
                        for key, job in archive["jobs"].items()
                        if backup_id in (job.get("source_backup_id"), job.get("recovery_backup_id"))
                        and job.get("status")
                        not in ("workflow_restore_verified", "reviewed_by_admin")
                    ]
                    if protected:
                        raise RoutineDataError(
                            "Backup is referenced by unresolved restore jobs; "
                            "inspect and acknowledge those jobs first"
                        )
                    del archive["backups"][backup_id]
                    await store.async_save(archive)
                    return {
                        "deleted_backup_id": backup_id,
                        "cloud_modified": False,
                        "robot_tasks_modified": False,
                    }
                if call.service == "acknowledge_restore_job":
                    if not call.data["confirm"]:
                        raise RoutineDataError(
                            "Confirm review of the restore job; this does not retry or undo writes"
                        )
                    job = archive["jobs"].get(call.data["job_id"])
                    if job is None:
                        raise RoutineDataError("Unknown restore job")
                    if job.get("status") not in (
                        "in_progress",
                        "partial_or_unknown_do_not_retry_blindly",
                    ):
                        raise RoutineDataError("Only unresolved restore jobs can be acknowledged")
                    job["previous_status"] = job["status"]
                    job["status"] = "reviewed_by_admin"
                    job["reviewed_at"] = datetime.now(UTC).isoformat()
                    await store.async_save(archive)
                    return {
                        "job": deepcopy(job),
                        "cloud_modified": False,
                        "robot_tasks_modified": False,
                    }
                if call.service == "get_routine_backups":
                    backup_id = call.data.get("backup_id")
                    if backup_id:
                        if backup_id not in archive["backups"]:
                            raise RoutineDataError("Unknown backup ID")
                        return {"backup": deepcopy(archive["backups"][backup_id])}
                    return {
                        "backups": [
                            {
                                "backup_id": k,
                                "created_at": v["created_at"],
                                "name": v.get("name", ""),
                                "kind": v.get("kind", "snapshot"),
                                "routine_count": len(v["routines"]),
                                "routine_ids": [r["id"] for r in v["routines"]],
                                "routine_names": [r["name"] for r in v["routines"]],
                                "map_flag": v["map_flag"],
                            }
                            for k, v in archive["backups"].items()
                        ],
                        "jobs": deepcopy(archive["jobs"]),
                    }

                is_restore = call.service == "restore_routines"
                actual = is_restore and not call.data["dry_run"]
                if actual and (
                    not entry.options.get(CONF_ALLOW_WRITES, False) or not call.data["confirm"]
                ):
                    raise RoutineDataError(
                        "Enable experimental writes in Options and set confirm: true"
                    )
                properties = _properties(source, vacuum.duid)
                flag, rooms = await _refresh_map(properties)
                session = async_get_clientsession(hass)
                current = await async_get_raw_routines(session, dict(source.data), vacuum.duid)
                if not is_restore:
                    ranges = await known_ranges(hass, entry, vacuum, current, flag, archive)
                    for key, value in call.data["zone_ranges"].items():
                        if key in ranges and _rectangle(value) != ranges[key]:
                            raise RoutineDataError(
                                "Zone override conflicts with known current geometry; "
                                "remove stale script defaults or edit geometry in the manager"
                            )
                    ranges.update(call.data["zone_ranges"])
                    await remember_ranges(hass, entry, vacuum, current, flag, ranges)
                    snapshot = _snapshot(
                        current, vacuum.duid, flag, rooms, ranges, call.data.get("name")
                    )
                    archive["backups"][snapshot["backup_id"]] = snapshot
                    await store.async_save(archive)
                    return {
                        "backup": snapshot,
                        "cloud_modified": False,
                        "note": (
                            "Task-ID-only zones need original rectangle coordinates before restore"
                        ),
                    }
                saved = deepcopy(archive["backups"].get(call.data["backup_id"]))
                if saved is None:
                    raise RoutineDataError("Unknown backup ID")
                token = management_revision(current, flag, rooms)
                resume_id = call.data.get("resume_job_id")
                resume_job = None
                guarded = "expected_revision" in call.data
                if guarded and call.data["expected_revision"] != token:
                    raise RoutineDataError(
                        "Routines or map/rooms changed; refresh and generate a new restore preview"
                    )
                selected = call.data.get("routine_ids")
                if resume_id:
                    if selected is not None:
                        raise RoutineDataError("Resume uses the job's original routine selection")
                    resume_job = archive["jobs"].get(resume_id)
                    if not resume_job or resume_job.get("source_backup_id") != saved["backup_id"]:
                        raise RoutineDataError("Resume job does not match the source backup")
                    selected = resume_job.get("routine_ids")
                if selected is not None:
                    if not selected or len(set(selected)) != len(selected):
                        raise RoutineDataError("Choose a nonempty list of unique routine IDs")
                    if not set(selected).issubset({r["id"] for r in saved["routines"]}):
                        raise RoutineDataError("Selected routine is not in this backup")
                    saved["routines"] = [r for r in saved["routines"] if r["id"] in selected]
                plan = build_plan(
                    saved,
                    current,
                    rooms,
                    flag,
                    vacuum.duid,
                    call.data["room_mapping"],
                    call.data["zone_ranges"],
                )
                # Unresolved-job guards apply to automation calls too.
                unresolved = [
                    key
                    for key, job in archive["jobs"].items()
                    if key != resume_id
                    and job.get("status") not in ("workflow_restore_verified", "reviewed_by_admin")
                ]
                journal = (
                    await Store(
                        hass,
                        1,
                        f"{DOMAIN}.{entry.entry_id}.{vacuum.duid}.management",
                        private=True,
                        atomic_writes=True,
                    ).async_load()
                    or {}
                )
                pending_management = [
                    key
                    for key, job in journal.get("jobs", {}).items()
                    if job.get("status") in ("in_progress", "partial_or_unknown_do_not_retry")
                ]
                if unresolved or pending_management:
                    plan["ready"] = False
                    plan["blockers"].append(
                        {
                            "reason": (
                                "Review and acknowledge unresolved recovery jobs before restoring"
                            ),
                            "restore_jobs": unresolved,
                            "management_jobs": pending_management,
                        }
                    )
                # The app registers saved tasks through MQTT. Reuse Core's
                # existing MQTT-only channel: no new connection or monkey patch,
                # and no local attempt that can time out after a successful write.
                task_channel = getattr(properties, "_mqtt_rpc_channel", None)
                if any(item["tasks"] for item in plan["routines"]) and not callable(
                    getattr(task_channel, "send_command", None)
                ):
                    plan["ready"] = False
                    plan["blockers"].append(
                        {"reason": "Official MQTT saved-task channel is unavailable"}
                    )
                if (
                    properties.status.state != 8
                    or properties.status.in_cleaning != 0
                    or properties.status.in_returning != 0
                ):
                    plan["ready"] = False
                    plan["blockers"].append(
                        {"reason": "Vacuum must be docked with cleaning completed"}
                    )
                resume_info, resume_cache = None, {}
                if resume_id:
                    if call.data["clear_invalid_flags"]:
                        raise RoutineDataError(
                            "Resume cannot change selection or send optional validity reports"
                        )
                    resume_job = archive["jobs"].get(resume_id)
                    if not resume_job or resume_job.get("source_backup_id") != saved["backup_id"]:
                        raise RoutineDataError("Resume job does not match the source backup")
                    if plan["ready"]:
                        try:
                            async with asyncio.timeout(30):
                                inventory = inventory_records(
                                    await task_channel.send_command("get_scenes_valid_tids")
                                )
                            resume_info, resume_cache = prepare_resume(
                                plan,
                                resume_job,
                                archive["backups"].get(resume_job.get("recovery_backup_id")),
                                inventory,
                                rooms,
                                vacuum.duid,
                            )
                            plan["resume"] = resume_info
                        except (
                            RoutineDataError,
                            RoborockException,
                            TimeoutError,
                            AttributeError,
                        ) as err:
                            plan["ready"] = False
                            plan["blockers"].append(
                                {
                                    "reason": (
                                        str(err)
                                        if isinstance(err, RoutineDataError)
                                        else "Task inventory unavailable; resume blocked"
                                    )
                                }
                            )
                if call.data["dry_run"]:
                    return {
                        "dry_run": True,
                        "current_revision": token,
                        "plan": plan,
                        "cloud_modified": False,
                        "robot_tasks_modified": False,
                    }
                if not plan["ready"]:
                    return {
                        "dry_run": False,
                        "plan": plan,
                        "cloud_modified": False,
                        "robot_tasks_modified": False,
                        "status": "blocked_before_writes",
                    }
                if resume_job is not None:
                    job_id = resume_id
                    job = resume_job
                    recovery = archive["backups"][job["recovery_backup_id"]]
                    job.setdefault("resume_attempts", []).append(
                        {
                            "started_at": datetime.now(UTC).isoformat(),
                            "previous_failure": deepcopy(job.get("failure")),
                            "previous_pending_operation": deepcopy(job.get("pending_operation")),
                            **deepcopy(resume_info),
                        }
                    )
                    # Persist adopted task acknowledgements before any cloud writes.
                    for record in resume_info["reused_tasks"]:
                        if not any(
                            r.get("routine_id") == record["routine_id"]
                            and r.get("task") == record["task"]
                            for r in job["completed"]
                        ):
                            job["completed"].append(deepcopy(record))
                    job["status"] = "in_progress"
                    job["pending_operation"] = None
                else:
                    recovery = _snapshot(
                        current, vacuum.duid, flag, rooms, {}, "Before routine restore"
                    )
                    recovery["kind"] = "pre_restore"
                    archive["backups"][recovery["backup_id"]] = recovery
                    job_id = uuid4().hex
                    job = {
                        "job_id": job_id,
                        "status": "in_progress",
                        "recovery_backup_id": recovery["backup_id"],
                        "source_backup_id": saved["backup_id"],
                        "routine_ids": [r["routine_id"] for r in plan["routines"]],
                        "completed": [],
                        "pending_operation": None,
                    }
                    archive["jobs"][job_id] = job
                await store.async_save(archive)  # Durable recovery state BEFORE writes.

                def check_context():
                    live_entry, live_source, _ = resolve_device(hass, vacuum.device_id)
                    if (
                        live_entry is not entry
                        or live_source is not source
                        or entry.runtime_data is not coordinator
                        or not entry.options.get(CONF_ALLOW_WRITES, False)
                        or _properties(source, vacuum.duid) is not properties
                        or getattr(properties, "_mqtt_rpc_channel", None) is not task_channel
                    ):
                        raise RoutineDataError(
                            "Integration/account or write permission changed during restore"
                        )

                async def check_task_context():
                    check_context()
                    await _require_idle(properties, flag)
                    await properties.rooms.refresh()
                    live_rooms = {
                        r.segment_id: r.raw_name for r in properties.rooms.rooms or [] if r.raw_name
                    }
                    if live_rooms != rooms:
                        raise RoutineDataError("Room table changed during task reconciliation")
                    check_context()

                async def checkpoint_timeout(evidence):
                    job["pending_operation"]["timeout_reconciliation"] = deepcopy(evidence)
                    await store.async_save(archive)

                try:
                    phase = "restore_context"
                    task_ack_cache = deepcopy(resume_cache)
                    for item in plan["routines"]:
                        if item.get("resume_verified"):
                            phase = "resume_readback"
                            await _require_idle(properties, flag)
                            check_context()
                            fresh = await async_get_raw_routines(
                                session, dict(source.data), vacuum.duid
                            )
                            live = [r for r in fresh if r["id"] == item["routine_id"]]
                            if len(live) != 1 or live[0] != item["previous_routine"]:
                                raise RoutineDataError("Verified routine changed during resume")
                            continue
                        for task in item["tasks"]:
                            phase = "restore_context"
                            await _require_idle(properties, flag)
                            check_context()
                            job["pending_operation"] = {
                                "routine_id": item["routine_id"],
                                "task": deepcopy(task),
                            }
                            await store.async_save(archive)
                            # These two methods register saved tasks; they do NOT clean.
                            if task["command"] not in ("set_scenes_segments", "set_scenes_zones"):
                                raise RoutineDataError("Unsupported saved-task command")
                            phase = "native_task_request"
                            signature = _compact_json([task["command"], task["params"]])
                            if signature in task_ack_cache:
                                result = deepcopy(task_ack_cache[signature])
                                evidence = None
                            else:
                                result, evidence = await send_saved_task(
                                    task_channel, task, flag, check_task_context, checkpoint_timeout
                                )
                            phase = "native_task_response_validation"
                            job["pending_operation"]["response_shape"] = _response_shape(result)
                            await store.async_save(archive)
                            apply_task_response(item, task, result, flag)
                            task_ack_cache[signature] = deepcopy(result)
                            job["completed"].append(
                                {
                                    "routine_id": item["routine_id"],
                                    "task": deepcopy(task),
                                    "acknowledgement": deepcopy(result),
                                    **({"timeout_reconciliation": evidence} if evidence else {}),
                                }
                            )
                            job["pending_operation"] = None
                            await store.async_save(archive)
                        phase = "cloud_concurrency_check"
                        await _require_idle(properties, flag)
                        check_context()
                        # Refuse concurrent app edits before updating this existing routine.
                        fresh = await async_get_raw_routines(
                            session, dict(source.data), vacuum.duid
                        )
                        live = [r for r in fresh if r["id"] == item["routine_id"]]
                        if len(live) != 1 or live[0] != item["previous_routine"]:
                            raise RoutineDataError(
                                "Routine changed in the app during restore; stopped"
                            )
                        if (
                            not item["tasks"]
                            and workflows_match(item["workflow"], live[0]["param"])
                            and live[0].get("enabled") == item["expected_enabled"]
                            and live[0].get("extra") is None
                        ):
                            # Whole-house steps have no map-bound task references.
                            # Avoid needless PUTs that reassign timer/legacy metadata.
                            job["completed"].append(
                                {
                                    "routine_id": item["routine_id"],
                                    "unchanged_workflow_verified": True,
                                }
                            )
                            await store.async_save(archive)
                            continue
                        await _require_idle(properties, flag)
                        check_context()
                        job["pending_operation"] = {
                            "routine_id": item["routine_id"],
                            "cloud_param_update": True,
                        }
                        await store.async_save(archive)
                        phase = "cloud_param_request"
                        await async_request(
                            session,
                            dict(source.data),
                            "put",
                            f"/user/scene/{item['routine_id']}/param",
                            body=encoded_workflow(item["workflow"]),
                        )
                        job["completed"].append(
                            {"routine_id": item["routine_id"], "cloud_param_acknowledged": True}
                        )
                        await store.async_save(archive)
                        phase = "cloud_readback"
                        readback = await async_get_raw_routines(
                            session, dict(source.data), vacuum.duid
                        )
                        restored = [r for r in readback if r["id"] == item["routine_id"]]
                        if len(restored) != 1:
                            raise RoutineDataError(
                                "Cloud routine missing or duplicated on read-back"
                            )
                        if not workflows_match(item["workflow"], restored[0]["param"]):
                            raise RoutineDataError("Cloud workflow read-back mismatch; stopped")
                        # A map restore can disable/flag the live routine. PUT /param
                        # may automatically re-enable it. The clean backup, not that
                        # transient live invalid state, defines the intended outcome.
                        job["enablement_check"] = {
                            "routine_id": item["routine_id"],
                            "expected": item["expected_enabled"],
                            "actual": restored[0].get("enabled"),
                        }
                        if restored[0].get("enabled") != item["expected_enabled"]:
                            raise RoutineDataError(
                                "Cloud routine enablement differs from the source backup; stopped"
                            )
                        job["pending_operation"] = None
                        # The verified new references inherit the source rectangles.
                        ranges = {**saved.get("zone_ranges", {}), **call.data["zone_ranges"]}
                        await remember_ranges(hass, entry, vacuum, readback, flag, ranges)
                        if call.data["clear_invalid_flags"]:
                            check_context()
                            job["pending_operation"] = {
                                "routine_id": item["routine_id"],
                                "validity_report": True,
                            }
                            await store.async_save(archive)
                            phase = "validity_report_request"
                            await async_request(
                                session,
                                dict(source.data),
                                "put",
                                "/user/scene/validity",
                                body=prepare_validity_report(restored[0], []),
                            )
                            job["completed"].append(
                                {
                                    "routine_id": item["routine_id"],
                                    "validity_report_acknowledged": True,
                                }
                            )
                            job["pending_operation"] = None
                        await store.async_save(archive)
                    phase = "final_cloud_readback"
                    await _require_idle(properties, flag)
                    check_context()
                    final = await async_get_raw_routines(session, dict(source.data), vacuum.duid)
                    for item in plan["routines"]:
                        live = [r for r in final if r["id"] == item["routine_id"]]
                        if (
                            len(live) != 1
                            or not workflows_match(item["workflow"], live[0]["param"])
                            or live[0].get("enabled") != item["expected_enabled"]
                        ):
                            raise RoutineDataError(
                                "Final workflow verification failed; inspect job"
                            )
                    job["status"] = "workflow_restore_verified"
                    job.pop("failure", None)
                    await store.async_save(archive)
                    return {
                        "job": deepcopy(job),
                        "workflow_verified": True,
                        "execution_tested": False,
                        "enable_request_sent": False,
                        "validity_persistence_verified": False,
                    }
                except Exception as err:
                    # Writes are not transactional. Preserve partial progress, do not
                    # erase task registrations or blindly retry on a lost response.
                    job["status"] = "partial_or_unknown_do_not_retry_blindly"
                    job["failure"] = _failure_details(err, phase)
                    await store.async_save(archive)
                    if call.data["return_failure_details"]:
                        return {
                            "job": deepcopy(job),
                            "workflow_verified": False,
                            "status": job["status"],
                            "execution_tested": False,
                        }
                    raise HomeAssistantError(
                        f"Restore stopped during {phase} ({job['failure']['reason']}); "
                        f"inspect job {job_id} "
                        f"and recovery backup {recovery['backup_id']} "
                        "before any retry. Some saved-task or cloud writes may have succeeded."
                    ) from None
        except OSError as err:
            raise HomeAssistantError(
                "Local backup/checkpoint storage failed; restore stopped. "
                "Inspect saved jobs before retrying."
            ) from err
        except RoutineDataError as err:
            raise ServiceValidationError(str(err)) from err
        except (RoborockException, ClientError, TimeoutError) as err:
            raise HomeAssistantError(
                "Unable to prepare routine backup/restore; no cleaning was requested"
            ) from err

    base = {vol.Required("device_id"): cv.string}
    for name, fields in {
        "backup_routines": {
            vol.Optional("zone_ranges", default=dict): dict,
            vol.Optional("name"): vol.All(cv.string, vol.Length(max=120)),
        },
        "delete_routine_backup": {
            vol.Required("backup_id"): cv.string,
            vol.Optional("confirm", default=False): cv.boolean,
        },
        "acknowledge_restore_job": {
            vol.Required("job_id"): cv.string,
            vol.Optional("confirm", default=False): cv.boolean,
        },
        "get_routine_backups": {vol.Optional("backup_id"): cv.string},
        "restore_routines": {
            vol.Optional("expected_revision"): cv.string,
            vol.Optional("resume_job_id"): cv.string,
            vol.Optional("return_failure_details", default=False): cv.boolean,
            vol.Required("backup_id"): cv.string,
            vol.Optional("routine_ids"): [_routine_id],
            vol.Optional("room_mapping", default=dict): dict,
            vol.Optional("zone_ranges", default=dict): dict,
            vol.Optional("dry_run", default=True): cv.boolean,
            vol.Optional("confirm", default=False): cv.boolean,
            vol.Optional("clear_invalid_flags", default=False): cv.boolean,
        },
    }.items():
        async_register_admin_service(
            hass,
            DOMAIN,
            name,
            handle,
            schema=vol.Schema({**base, **fields}),
            supports_response=SupportsResponse.ONLY,
        )
