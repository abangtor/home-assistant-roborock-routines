"""Durable recovery, no-cleaning RPC whitelist, and partial-failure behaviour."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.roborock_routines import async_setup
from custom_components.roborock_routines.api import decode_routines
from custom_components.roborock_routines.coordinator import RoutinesCoordinator, VacuumSource
from tests.test_restore import full_routine, saved_routine, snapshot


@pytest.fixture
async def restore_setup(hass, source, entry):
    state = {
        "archive": {"backups": {"saved": snapshot()}, "jobs": {}},
        "current": [saved_routine()],
        "events": [],
    }

    async def load():
        return deepcopy(state["archive"])

    async def save(value):
        state["events"].append("save")
        state["archive"] = deepcopy(value)

    store = SimpleNamespace(
        async_load=AsyncMock(side_effect=load), async_save=AsyncMock(side_effect=save)
    )

    async def read(*args):
        return deepcopy(state["current"])

    async def rpc(command, params):
        state["events"].append(command)
        assert len(state["archive"]["backups"]) >= 2  # Recovery was durable first.
        assert command in ("set_scenes_segments", "set_scenes_zones")
        return [{"tid": "new", "map_flag": 0, "segs": params["data"][0]["segs"]}]

    async def cloud(session, data, method, path, **kwargs):
        state["events"].append(path)
        if path.endswith("/param"):
            record = deepcopy(state["current"][0])
            record["param"] = kwargs["body"]
            state["current"] = decode_routines({"success": True, "result": [record]})
        return {"success": True, "result": None}

    properties = SimpleNamespace(
        status=SimpleNamespace(refresh=AsyncMock(), state=8, in_cleaning=0, in_returning=0),
        maps=SimpleNamespace(current_map=0),
        rooms=SimpleNamespace(
            refresh=AsyncMock(), rooms=[SimpleNamespace(segment_id=7, raw_name="Kitchen")]
        ),
        command=SimpleNamespace(send=AsyncMock(side_effect=rpc)),
    )
    properties._mqtt_rpc_channel = SimpleNamespace(send_command=properties.command.send)
    source.runtime_data = {"duid-1": SimpleNamespace(duid="duid-1", properties_api=properties)}
    entry.runtime_data = RoutinesCoordinator(
        hass, entry, [VacuumSource("duid-1", "device-1", "Vacuum")]
    )
    entry.options = {"allow_experimental_writes": True}
    hass.config_entries.async_entries.return_value = [entry]
    hass.config_entries.async_get_entry.return_value = source
    with (
        patch("custom_components.roborock_routines.restore_services._store", return_value=store),
        patch(
            "custom_components.roborock_routines.restore_services.async_get_clientsession",
            return_value="session",
        ),
        patch(
            "custom_components.roborock_routines.restore_services.async_get_raw_routines",
            new_callable=AsyncMock,
            side_effect=read,
        ),
        patch(
            "custom_components.roborock_routines.restore_services.async_request",
            new_callable=AsyncMock,
            side_effect=cloud,
        ) as request,
    ):
        await async_setup(hass, {})
        yield entry, properties, state, store, request


async def call(hass, service="restore_routines", **kwargs):
    # These tests assert service/journal behavior, not wall-clock delays. The
    # transport's synthetic-clock regressions separately assert reconnect timing.
    with patch("custom_components.roborock_routines.task_transport.asyncio.sleep", new=AsyncMock()):
        return await hass.services.async_call(
            "roborock_routines",
            service,
            {
                "device_id": "device-1",
                **({"backup_id": "saved"} if service == "restore_routines" else {}),
                **kwargs,
            },
            blocking=True,
            return_response=True,
        )


async def test_default_preview_never_registers_tasks_or_updates_cloud(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    result = await call(hass)
    assert result["plan"]["ready"] and result["dry_run"]
    props.command.send.assert_not_called()
    request.assert_not_called()
    store.async_save.assert_not_called()


async def test_saved_tasks_use_existing_mqtt_channel_not_adaptive_control(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    mqtt_send = props._mqtt_rpc_channel.send_command
    props.command.send = AsyncMock(side_effect=AssertionError("Adaptive channel must not be used"))
    result = await call(hass, dry_run=False, confirm=True)
    assert result["workflow_verified"]
    mqtt_send.assert_awaited_once()
    props.command.send.assert_not_called()


async def test_missing_mqtt_channel_blocks_before_writes(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    del props._mqtt_rpc_channel
    result = await call(hass, dry_run=False, confirm=True)
    assert result["status"] == "blocked_before_writes"
    assert "MQTT" in result["plan"]["blockers"][0]["reason"]
    request.assert_not_called()
    props.command.send.assert_not_called()
    store.async_save.assert_not_called()


async def test_unchanged_whole_house_workflow_is_verified_without_put(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    original = saved_routine()
    command = original["param"]["action"]["items"][0]["param"]
    command.update(method="do_scenes_app_start", params=[{"fan_power": 104}])
    original["param"]["matchType"] = "NONE"
    state["archive"]["backups"]["saved"] = snapshot([original])
    state["current"] = [deepcopy(original)]
    result = await call(hass, dry_run=False, confirm=True, clear_invalid_flags=True)
    assert result["workflow_verified"]
    assert result["job"]["completed"] == [{"routine_id": 123, "unchanged_workflow_verified": True}]
    request.assert_not_called()
    props.command.send.assert_not_called()
    assert state["current"] == [original]


async def test_backup_is_private_local_archive_not_a_cloud_change(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    result = await call(hass, "backup_routines")
    bid = result["backup"]["backup_id"]
    assert bid in state["archive"]["backups"]
    assert state["archive"]["backups"][bid]["rooms"] == {"7": "Kitchen"}
    assert not result["cloud_modified"]
    props.command.send.assert_not_called()
    request.assert_not_called()
    listed = await call(hass, "get_routine_backups")
    assert len(listed["backups"]) == 2


async def test_actual_restore_preserves_id_and_settings_and_records_recovery(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    result = await call(hass, dry_run=False, confirm=True)
    assert result["workflow_verified"] and not result["execution_tested"]
    assert result["job"]["status"] == "workflow_restore_verified"
    assert result["job"]["recovery_backup_id"] in state["archive"]["backups"]
    props.command.send.assert_awaited_once_with(
        "set_scenes_segments", params={"data": [{"segs": [{"sid": 7}]}]}
    )
    request.assert_awaited_once()
    assert request.await_args.args[2:4] == ("put", "/user/scene/123/param")
    assert state["current"][0]["id"] == 123
    assert state["current"][0]["enabled"] is False
    assert state["events"].index("save") < state["events"].index("set_scenes_segments")


@pytest.mark.parametrize("inventory_timeouts", [0, 2, 3])
async def test_lost_room_ack_is_reconciled_durably_then_cloud_verified(
    hass, restore_setup, inventory_timeouts
):
    entry, props, state, store, request = restore_setup
    ack = [{"tid": "confirmed", "map_flag": 0, "segs": [{"sid": 7}]}]
    reads = 0
    original_request = request.side_effect

    async def verified_cloud(*args, **kwargs):
        job = next(iter(state["archive"]["jobs"].values()))
        assert job["completed"][0]["acknowledgement"] == ack
        assert job["completed"][0]["timeout_reconciliation"]["read_attempts"] == (
            inventory_timeouts + 1
        )
        return await original_request(*args, **kwargs)

    request.side_effect = verified_cloud

    async def rpc(command, **kwargs):
        nonlocal reads
        job = next(iter(state["archive"]["jobs"].values()))
        assert job["pending_operation"]["task"]["command"] == "set_scenes_segments"
        if command == "set_scenes_segments":
            raise TimeoutError()
        assert command == "get_scenes_valid_tids"
        assert job["pending_operation"]["timeout_reconciliation"]["status"] == "checking_inventory"
        reads += 1
        if reads <= inventory_timeouts:
            raise TimeoutError()
        return deepcopy(ack)

    props.command.send.side_effect = rpc
    with patch("custom_components.roborock_routines.task_transport.asyncio.sleep", new=AsyncMock()):
        result = await call(hass, dry_run=False, confirm=True)
    assert result["workflow_verified"]
    assert result["job"]["pending_operation"] is None
    completed = result["job"]["completed"][0]
    assert completed["timeout_reconciliation"]["status"] == "inventory_verified"
    assert completed["timeout_reconciliation"]["write_retried"] is False
    assert [c.args[0] for c in props.command.send.await_args_list] == [
        "set_scenes_segments",
        *(["get_scenes_valid_tids"] * (inventory_timeouts + 1)),
    ]
    assert request.await_count == 1
    assert (
        state["current"][0]["param"]["action"]["items"][0]["param"]["params"]["data"][0]["tid"]
        == "confirmed"
    )


async def test_blocked_full_zone_prevents_any_other_task_writes(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    state["archive"]["backups"]["saved"] = snapshot([full_routine()])
    state["current"] = [full_routine()]
    result = await call(hass, dry_run=False, confirm=True)
    assert result["status"] == "blocked_before_writes"
    props.command.send.assert_not_called()
    request.assert_not_called()


@pytest.mark.parametrize(
    "options,confirm", [({}, True), ({"allow_experimental_writes": True}, False)]
)
async def test_explicit_write_gates(hass, restore_setup, options, confirm):
    entry, props, state, store, request = restore_setup
    entry.options = options
    with pytest.raises(ServiceValidationError):
        await call(hass, dry_run=False, confirm=confirm)
    props.command.send.assert_not_called()
    request.assert_not_called()


async def test_busy_vacuum_cannot_register_tasks(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    props.status.in_cleaning = 1
    result = await call(hass, dry_run=False, confirm=True)
    assert result["status"] == "blocked_before_writes"
    props.command.send.assert_not_called()
    request.assert_not_called()


async def test_native_timeout_records_pending_operation_and_does_not_retry(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    props.command.send.side_effect = TimeoutError()
    with pytest.raises(HomeAssistantError, match="before any retry"):
        await call(hass, dry_run=False, confirm=True)
    assert [c.args[0] for c in props.command.send.await_args_list] == [
        "set_scenes_segments",
        *["get_scenes_valid_tids"] * 4,
    ]
    request.assert_not_called()
    job = next(iter(state["archive"]["jobs"].values()))
    assert job["status"] == "partial_or_unknown_do_not_retry_blindly"
    assert job["pending_operation"]["task"]["command"] == "set_scenes_segments"


async def test_recovery_storage_failure_prevents_all_mutations(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    store.async_save.side_effect = OSError("disk full")
    with pytest.raises(HomeAssistantError, match="storage failed"):
        await call(hass, dry_run=False, confirm=True)
    props.command.send.assert_not_called()
    request.assert_not_called()


async def test_cloud_timeout_stops_before_flags_with_recovery_and_no_retry(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    request.side_effect = TimeoutError()
    with pytest.raises(HomeAssistantError, match="before any retry"):
        await call(hass, dry_run=False, confirm=True, clear_invalid_flags=True)
    assert request.await_count == 1
    job = next(iter(state["archive"]["jobs"].values()))
    assert job["pending_operation"]["cloud_param_update"] is True
    assert job["recovery_backup_id"] in state["archive"]["backups"]


async def test_cloud_readback_mismatch_never_clears_flags(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    request.side_effect = None
    request.return_value = {"success": True, "result": None}
    with pytest.raises(HomeAssistantError, match="Restore stopped"):
        await call(hass, dry_run=False, confirm=True, clear_invalid_flags=True)
    assert request.await_count == 1


async def test_flags_are_opt_in_and_only_sent_after_verified_workflow(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    result = await call(hass, dry_run=False, confirm=True, clear_invalid_flags=True)
    assert result["workflow_verified"]
    assert [c.args[3] for c in request.await_args_list] == [
        "/user/scene/123/param",
        "/user/scene/validity",
    ]
    assert not result["validity_persistence_verified"]


async def test_map_invalidated_routine_can_return_to_clean_backup_enablement(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    state["archive"]["backups"]["saved"]["routines"][0]["enabled"] = True
    state["current"][0].update(enabled=False, extra='{"invalidActions":[1]}')
    original_request = request.side_effect

    async def cloud(*args, **kwargs):
        result = await original_request(*args, **kwargs)
        # Observed OEM behaviour: updating valid task references re-enables it.
        state["current"][0].update(enabled=True, extra=None)
        return result

    request.side_effect = cloud
    result = await call(hass, dry_run=False, confirm=True)
    assert result["workflow_verified"]
    assert result["job"]["enablement_check"] == {
        "routine_id": 123,
        "expected": True,
        "actual": True,
    }
    assert not result["enable_request_sent"]
    assert len(request.await_args_list) == 1


async def test_user_disabled_backup_is_not_silently_reenabled(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    original_request = request.side_effect

    async def cloud(*args, **kwargs):
        result = await original_request(*args, **kwargs)
        state["current"][0]["enabled"] = True
        return result

    request.side_effect = cloud
    with pytest.raises(HomeAssistantError, match="enablement differs from the source backup"):
        await call(hass, dry_run=False, confirm=True, clear_invalid_flags=True)
    job = next(iter(state["archive"]["jobs"].values()))
    assert job["failure"]["phase"] == "cloud_readback"
    assert job["enablement_check"] == {"routine_id": 123, "expected": False, "actual": True}
    assert len(request.await_args_list) == 1


async def test_enabled_backup_requires_enabled_readback(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    state["archive"]["backups"]["saved"]["routines"][0]["enabled"] = True
    with pytest.raises(HomeAssistantError, match="enablement differs from the source backup"):
        await call(hass, dry_run=False, confirm=True)
    job = next(iter(state["archive"]["jobs"].values()))
    assert job["enablement_check"]["actual"] is False


async def test_malformed_acknowledgement_keeps_safe_failure_details(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    props.command.send.side_effect = None
    props.command.send.return_value = ["untrusted response content"]
    with pytest.raises(HomeAssistantError, match="native_task_response_validation"):
        await call(hass, dry_run=False, confirm=True)
    job = next(iter(state["archive"]["jobs"].values()))
    assert job["failure"]["exception_type"] == "RoutineDataError"
    assert job["pending_operation"]["response_shape"] == {"type": "list", "length": 1}
    assert "untrusted response content" not in str(job)
    request.assert_not_called()
    assert props.command.send.await_count == 1


async def test_native_error_code_is_kept_without_raw_transport_payload(hass, restore_setup):
    from roborock.exceptions import RoborockException

    entry, props, state, store, request = restore_setup
    props.command.send.side_effect = RoborockException(
        "{'code':-10000,'message':'private-device-payload'}"
    )
    with pytest.raises(HomeAssistantError, match="native_task_request") as caught:
        await call(hass, dry_run=False, confirm=True)
    job = next(iter(state["archive"]["jobs"].values()))
    assert job["failure"]["native_error_code"] == -10000
    assert "private-device-payload" not in str(job)
    assert "private-device-payload" not in str(caught.value)
    assert props.command.send.await_count == 1


async def test_library_wrapped_timeout_is_classified_without_retry(hass, restore_setup):
    from roborock.exceptions import RoborockException

    entry, props, state, store, request = restore_setup
    props.command.send.side_effect = RoborockException("Command timed out after 10.0s")
    with pytest.raises(HomeAssistantError, match="timed out"):
        await call(hass, dry_run=False, confirm=True)
    job = next(iter(state["archive"]["jobs"].values()))
    assert job["failure"]["reason"] == "Request timed out; its outcome may be unknown"
    assert [c.args[0] for c in props.command.send.await_args_list] == [
        "set_scenes_segments",
        *["get_scenes_valid_tids"] * 4,
    ]
    request.assert_not_called()


async def test_local_jobs_remain_readable_when_official_entry_unloaded(hass, restore_setup, source):
    from homeassistant.config_entries import ConfigEntryState

    source.state = ConfigEntryState.NOT_LOADED
    result = await call(hass, "get_routine_backups")
    assert result["backups"][0]["backup_id"] == "saved"


async def test_full_zone_then_house_restores_end_to_end_without_cleaning(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    original = full_routine()
    state["archive"]["backups"]["saved"] = snapshot([original])
    state["current"] = [deepcopy(original)]

    async def register(command, params):
        assert command == "set_scenes_zones"
        assert len(state["archive"]["backups"]) >= 2
        return [{"tid": "new-zone", "map_flag": 0, "zones": [{"zid": 8}]}]

    props.command.send.side_effect = register
    result = await call(
        hass, dry_run=False, confirm=True, zone_ranges={"123:2:0:0": [100, 200, 300, 400]}
    )
    assert result["workflow_verified"]
    assert props.command.send.await_count == 1
    steps = state["current"][0]["param"]["action"]["items"]
    assert [s["param"]["method"] for s in steps] == ["do_scenes_zones", "do_scenes_app_start"]
    assert steps[1] == original["param"]["action"]["items"][1]
    assert state["current"][0]["param"]["triggers"] == original["param"]["triggers"]


async def test_cloud_reassigned_timer_id_does_not_fail_verified_restore(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    original = full_routine()
    original["param"]["triggers"][0]["id"] = 101
    state["archive"]["backups"]["saved"] = snapshot([original])
    state["current"] = [deepcopy(original)]
    props.command.send.side_effect = None
    props.command.send.return_value = [{"tid": "new-zone", "map_flag": 0, "zones": [{"zid": 8}]}]
    original_request = request.side_effect

    async def cloud(*args, **kwargs):
        result = await original_request(*args, **kwargs)
        state["current"][0]["param"]["triggers"][0]["id"] = 202
        return result

    request.side_effect = cloud
    result = await call(
        hass, dry_run=False, confirm=True, zone_ranges={"123:2:0:0": [100, 200, 300, 400]}
    )
    assert result["workflow_verified"]
    assert state["current"][0]["param"]["triggers"][0]["param"] == '{"enabled":false}'
    assert props.command.send.await_count == 1


async def test_map_change_after_task_registration_prevents_cloud_write(hass, restore_setup):
    entry, props, state, store, request = restore_setup

    async def register(command, params):
        props.maps.current_map = 1
        return [{"tid": "new", "map_flag": 0, "segs": [{"sid": 7}]}]

    props.command.send.side_effect = register
    with pytest.raises(HomeAssistantError, match="Restore stopped"):
        await call(hass, dry_run=False, confirm=True)
    request.assert_not_called()


async def test_storage_uses_private_atomic_store(hass, entry):
    from custom_components.roborock_routines.restore_services import _store

    entry.runtime_data = SimpleNamespace()
    vacuum = VacuumSource("duid-1", "device-1", "Vacuum")
    with patch("custom_components.roborock_routines.restore_services.Store") as factory:
        first = _store(hass, entry, vacuum)
        assert _store(hass, entry, vacuum) is first
        factory.assert_called_once_with(
            hass,
            1,
            "roborock_routines.companion-entry.duid-1.routine_backups",
            private=True,
            atomic_writes=True,
        )


async def test_restore_reuses_identical_registration_across_routines(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    first = saved_routine()
    second = deepcopy(first)
    second.update(id=456, name="Another room routine")
    state["archive"]["backups"]["saved"] = snapshot([first, second])
    state["current"] = decode_routines(
        {"success": True, "result": [deepcopy(first), deepcopy(second)]}
    )

    async def cloud(session, data, method, path, **kwargs):
        rid = int(path.split("/")[-2])
        r = next(x for x in state["current"] if x["id"] == rid)
        r["param"] = kwargs["body"]
        state["current"] = decode_routines({"success": True, "result": state["current"]})
        return {"success": True, "result": None}

    request.side_effect = cloud
    result = await call(hass, dry_run=False, confirm=True)
    assert result["workflow_verified"]
    props.command.send.assert_awaited_once()
    assert all(
        r["param"]["action"]["items"][0]["param"]["params"]["data"][0]["tid"] == "new"
        for r in state["current"]
    )


async def test_backup_rejects_stale_zone_override_before_replacing_geometry(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    with patch(
        "custom_components.roborock_routines.restore_services.known_ranges",
        new_callable=AsyncMock,
        return_value={"123:2:0:0": [1, 2, 3, 4]},
    ):
        with pytest.raises(ServiceValidationError, match="conflicts"):
            await call(hass, "backup_routines", zone_ranges={"123:2:0:0": [10, 20, 30, 40]})
    store.async_save.assert_not_called()
    props.command.send.assert_not_called()
    request.assert_not_called()


async def test_named_backup_is_local_and_old_snapshots_still_list(hass, restore_setup):
    entry, props, state, _, request = restore_setup
    entry.options = {}
    result = await call(hass, "backup_routines", name="  Before holiday  ")
    assert result["backup"]["name"] == "Before holiday"
    assert result["backup"]["version"] == 1
    listed = await call(hass, "get_routine_backups")
    old = next(b for b in listed["backups"] if b["backup_id"] == "saved")
    assert old["name"] == "" and old["routine_ids"] == [123]
    assert old["routine_count"] == 1
    request.assert_not_called()
    props._mqtt_rpc_channel.send_command.assert_not_called()


def token(state):
    from custom_components.roborock_routines.revision import management_revision

    return management_revision(state["current"], 0, {7: "Kitchen"})


async def test_guarded_restore_preview_includes_revision_and_never_writes(hass, restore_setup):
    _, props, state, _, request = restore_setup
    result = await call(hass, expected_revision=token(state))
    assert result["current_revision"] == token(state)
    assert result["plan"]["ready"]
    assert result["cloud_modified"] is False
    props._mqtt_rpc_channel.send_command.assert_not_called()
    request.assert_not_called()


async def test_stale_guarded_restore_blocks_before_any_snapshot_or_write(hass, restore_setup):
    _, props, state, _, request = restore_setup
    revision = token(state)
    state["current"][0]["name"] = "Changed in app"
    with pytest.raises(ServiceValidationError, match="changed"):
        await call(hass, expected_revision=revision, dry_run=False, confirm=True)
    assert len(state["archive"]["backups"]) == 1
    assert state["archive"]["jobs"] == {}
    props._mqtt_rpc_channel.send_command.assert_not_called()
    request.assert_not_called()


async def test_guarded_restore_records_named_safety_snapshot(hass, restore_setup):
    _, _, state, _, _ = restore_setup
    result = await call(hass, expected_revision=token(state), dry_run=False, confirm=True)
    assert result["workflow_verified"]
    safety = state["archive"]["backups"][result["job"]["recovery_backup_id"]]
    assert safety["kind"] == "pre_restore"
    assert safety["name"] == "Before routine restore"


async def test_guarded_pending_job_needs_confirmed_local_review(hass, restore_setup):
    _, props, state, _, request = restore_setup
    state["archive"]["jobs"]["failed"] = {
        "job_id": "failed",
        "status": "partial_or_unknown_do_not_retry_blindly",
        "pending_operation": {"task": "saved"},
    }
    result = await call(hass, expected_revision=token(state))
    assert not result["plan"]["ready"]
    blocked = await call(hass, expected_revision=token(state), dry_run=False, confirm=True)
    assert blocked["status"] == "blocked_before_writes"
    props._mqtt_rpc_channel.send_command.assert_not_called()
    request.assert_not_called()
    with pytest.raises(ServiceValidationError, match="Confirm review"):
        await call(hass, "acknowledge_restore_job", job_id="failed")
    ack = await call(hass, "acknowledge_restore_job", job_id="failed", confirm=True)
    assert ack["job"]["previous_status"] == "partial_or_unknown_do_not_retry_blindly"
    assert ack["job"]["pending_operation"] == {"task": "saved"}
    assert ack["cloud_modified"] is False
    ready = await call(hass, expected_revision=token(state))
    assert ready["plan"]["ready"]


async def test_restore_review_rejects_verified_or_missing_jobs(hass, restore_setup):
    _, _, state, _, _ = restore_setup
    state["archive"]["jobs"]["done"] = {"status": "workflow_restore_verified"}
    for job_id in ("done", "missing"):
        with pytest.raises(ServiceValidationError):
            await call(hass, "acknowledge_restore_job", job_id=job_id, confirm=True)


async def test_restore_review_available_when_source_unloaded(hass, restore_setup, source):
    from homeassistant.config_entries import ConfigEntryState

    _, props, state, _, request = restore_setup
    state["archive"]["jobs"]["failed"] = {"status": "in_progress", "job_id": "failed"}
    source.state = ConfigEntryState.NOT_LOADED
    result = await call(hass, "acknowledge_restore_job", job_id="failed", confirm=True)
    assert result["job"]["status"] == "reviewed_by_admin"
    props._mqtt_rpc_channel.send_command.assert_not_called()
    request.assert_not_called()


async def test_new_backup_and_restore_actions_are_admin_only(hass, restore_setup):
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized

    hass.auth = SimpleNamespace(
        async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=False))
    )
    for service, extra in [
        ("backup_routines", {}),
        ("get_routine_backups", {}),
        ("restore_routines", {"backup_id": "saved"}),
        ("acknowledge_restore_job", {"job_id": "failed", "confirm": True}),
    ]:
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                "roborock_routines",
                service,
                {"device_id": "device-1", **extra},
                blocking=True,
                return_response=True,
                context=Context(user_id="ordinary"),
            )


async def test_failed_review_save_does_not_mutate_loaded_archive(hass, restore_setup):
    _, _, state, store, _ = restore_setup
    state["archive"]["jobs"]["failed"] = {"status": "in_progress", "job_id": "failed"}
    store.async_load.side_effect = None
    store.async_load.return_value = state["archive"]
    store.async_save.side_effect = OSError("disk full")
    with pytest.raises(HomeAssistantError, match="storage failed"):
        await call(hass, "acknowledge_restore_job", job_id="failed", confirm=True)
    assert state["archive"]["jobs"]["failed"]["status"] == "in_progress"


async def test_real_local_store_persists_named_backups_and_reviews(hass, restore_setup):
    from homeassistant.helpers.storage import Store

    entry, props, _, _, request = restore_setup
    key = f"roborock_routines.{entry.entry_id}.duid-1.routine_backups"
    disk = Store(hass, 1, key, private=True, atomic_writes=True)
    await disk.async_save(
        {
            "backups": {"saved": snapshot()},
            "jobs": {"failed": {"job_id": "failed", "status": "in_progress"}},
        }
    )
    with patch("custom_components.roborock_routines.restore_services._store", return_value=disk):
        created = await call(hass, "backup_routines", name="On-disk snapshot")
        backup_id = created["backup"]["backup_id"]
        listed = await call(hass, "get_routine_backups")
        assert any(item["backup_id"] == backup_id for item in listed["backups"])
        await call(hass, "acknowledge_restore_job", job_id="failed", confirm=True)
    reopened = await Store(hass, 1, key, private=True, atomic_writes=True).async_load()
    assert reopened["backups"][backup_id]["name"] == "On-disk snapshot"
    assert reopened["backups"][backup_id]["routines"] == created["backup"]["routines"]
    assert reopened["jobs"]["failed"]["status"] == "reviewed_by_admin"
    props._mqtt_rpc_channel.send_command.assert_not_called()
    request.assert_not_called()


async def test_delete_backup_requires_confirmation_and_keeps_other_data(hass, restore_setup):
    entry, props, state, _, request = restore_setup
    entry.options = {}
    state["archive"]["backups"]["keep"] = {**snapshot(), "backup_id": "keep"}
    state["archive"]["jobs"]["done"] = {
        "job_id": "done",
        "status": "workflow_restore_verified",
        "source_backup_id": "saved",
    }
    jobs = deepcopy(state["archive"]["jobs"])
    with pytest.raises(ServiceValidationError, match="Confirm permanent"):
        await call(hass, "delete_routine_backup", backup_id="saved")
    assert "saved" in state["archive"]["backups"]
    result = await call(hass, "delete_routine_backup", backup_id="saved", confirm=True)
    assert result["deleted_backup_id"] == "saved"
    assert result["cloud_modified"] is False
    assert set(state["archive"]["backups"]) == {"keep"}
    assert state["archive"]["jobs"] == jobs
    props._mqtt_rpc_channel.send_command.assert_not_called()
    request.assert_not_called()


@pytest.mark.parametrize("field", ["source_backup_id", "recovery_backup_id"])
@pytest.mark.parametrize(
    "status", ["in_progress", "partial_or_unknown_do_not_retry_blindly", "unknown_future_status"]
)
async def test_delete_protects_snapshots_needed_by_unresolved_jobs(
    hass, restore_setup, field, status
):
    _, _, state, _, _ = restore_setup
    state["archive"]["jobs"]["failed"] = {"job_id": "failed", "status": status, field: "saved"}
    with pytest.raises(ServiceValidationError, match="unresolved restore"):
        await call(hass, "delete_routine_backup", backup_id="saved", confirm=True)
    assert "saved" in state["archive"]["backups"]


async def test_reviewed_restore_snapshot_can_be_deleted_offline(hass, restore_setup, source):
    from homeassistant.config_entries import ConfigEntryState

    _, props, state, _, request = restore_setup
    source.state = ConfigEntryState.NOT_LOADED
    state["archive"]["jobs"]["reviewed"] = {
        "status": "reviewed_by_admin",
        "recovery_backup_id": "saved",
    }
    await call(hass, "delete_routine_backup", backup_id="saved", confirm=True)
    assert not state["archive"]["backups"]
    assert "reviewed" in state["archive"]["jobs"]
    request.assert_not_called()
    props._mqtt_rpc_channel.send_command.assert_not_called()


async def test_delete_storage_failure_leaves_loaded_archive_untouched(hass, restore_setup):
    _, _, state, store, _ = restore_setup
    store.async_load.side_effect = None
    store.async_load.return_value = state["archive"]
    store.async_save.side_effect = OSError("disk full")
    with pytest.raises(HomeAssistantError, match="storage failed"):
        await call(hass, "delete_routine_backup", backup_id="saved", confirm=True)
    assert "saved" in state["archive"]["backups"]


async def test_delete_rejects_unknown_backup_and_non_admin(hass, restore_setup):
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized

    with pytest.raises(ServiceValidationError, match="Unknown backup"):
        await call(hass, "delete_routine_backup", backup_id="missing", confirm=True)
    hass.auth = SimpleNamespace(
        async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=False))
    )
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "roborock_routines",
            "delete_routine_backup",
            {"device_id": "device-1", "backup_id": "saved", "confirm": True},
            blocking=True,
            return_response=True,
            context=Context(user_id="ordinary"),
        )


async def interrupted_room_task(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    props.command.send.side_effect = TimeoutError()
    with pytest.raises(HomeAssistantError):
        await call(hass, dry_run=False, confirm=True)
    jid = next(iter(state["archive"]["jobs"]))
    props.command.send.reset_mock()
    request.reset_mock()
    store.async_save.reset_mock()
    props.command.send.side_effect = None
    props.command.send.return_value = [
        {"tid": "existing-room-task", "map_flag": 0, "segs": [{"sid": 7}]}
    ]
    return jid


async def test_unresolved_restore_blocks_automation_without_revision(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    jid = await interrupted_room_task(hass, restore_setup)
    result = await call(hass, dry_run=False, confirm=True)
    assert result["status"] == "blocked_before_writes"
    assert result["plan"]["blockers"][0]["restore_jobs"] == [jid]
    props.command.send.assert_not_called()
    request.assert_not_called()
    store.async_save.assert_not_called()


async def test_resume_preview_reuses_pending_room_task_without_any_write(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    jid = await interrupted_room_task(hass, restore_setup)
    original = deepcopy(state["archive"])
    result = await call(hass, resume_job_id=jid)
    assert result["plan"]["ready"]
    assert result["plan"]["routines"][0]["tasks"] == []
    assert len(result["plan"]["resume"]["reused_tasks"]) == 1
    props.command.send.assert_awaited_once_with("get_scenes_valid_tids")
    request.assert_not_called()
    store.async_save.assert_not_called()
    assert state["archive"] == original


async def test_resume_applies_cloud_reference_without_repeating_native_write(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    jid = await interrupted_room_task(hass, restore_setup)
    backups = set(state["archive"]["backups"])
    result = await call(hass, resume_job_id=jid, dry_run=False, confirm=True)
    assert result["workflow_verified"]
    assert result["job"]["job_id"] == jid
    assert result["job"]["status"] == "workflow_restore_verified"
    assert "failure" not in result["job"]
    assert result["job"]["resume_attempts"][0]["previous_failure"]["phase"] == "native_task_request"
    assert set(state["archive"]["backups"]) == backups
    props.command.send.assert_awaited_once_with("get_scenes_valid_tids")
    assert request.await_count == 1
    assert (
        state["current"][0]["param"]["action"]["items"][0]["param"]["params"]["data"][0]["tid"]
        == "existing-room-task"
    )


async def test_resume_missing_inventory_stays_blocked_without_replaying_write(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    jid = await interrupted_room_task(hass, restore_setup)
    props.command.send.return_value = []
    result = await call(hass, resume_job_id=jid, dry_run=False, confirm=True)
    assert result["status"] == "blocked_before_writes"
    assert "exactly one" in result["plan"]["blockers"][0]["reason"]
    request.assert_not_called()
    store.async_save.assert_not_called()


async def test_resume_requires_normal_write_confirmation(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    jid = await interrupted_room_task(hass, restore_setup)
    with pytest.raises(ServiceValidationError, match="confirm"):
        await call(hass, resume_job_id=jid, dry_run=False)
    props.command.send.assert_not_called()
    request.assert_not_called()


async def test_return_failure_details_preserves_error_checkpoint_and_never_retries(
    hass, restore_setup
):
    entry, props, state, store, request = restore_setup
    props.command.send.side_effect = TimeoutError()
    result = await call(hass, dry_run=False, confirm=True, return_failure_details=True)
    assert result["workflow_verified"] is False
    assert result["job"]["pending_operation"]["task"]["command"] == "set_scenes_segments"
    assert "timed out" in result["job"]["failure"]["reason"]
    assert [c.args[0] for c in props.command.send.await_args_list] == [
        "set_scenes_segments",
        *["get_scenes_valid_tids"] * 4,
    ]
    assert result["job"]["pending_operation"]["timeout_reconciliation"]["status"] == "unconfirmed"
    request.assert_not_called()


async def test_resume_skips_finished_zone_and_adopts_room_task_end_to_end(hass, restore_setup):
    from custom_components.roborock_routines.restore import apply_task_response, build_plan

    entry, props, state, store, request = restore_setup
    zone = full_routine()
    zone["id"] = 124
    zone["name"] = "Full"
    kitchen = saved_routine()
    kitchen["enabled"] = True
    zone["enabled"] = True
    original = [zone, kitchen]
    source = snapshot(original)
    source["zone_ranges"] = {"124:2:0:0": [100, 200, 300, 400]}
    state["archive"]["backups"]["saved"] = source
    recovery = snapshot(original)
    recovery.update(backup_id="recovery", rooms={"7": "Kitchen"})
    state["archive"]["backups"]["recovery"] = recovery
    plan = build_plan(source, original, {7: "Kitchen"}, 0, "duid-1")
    zone_task = deepcopy(plan["routines"][0]["tasks"][0])
    zone_ack = [{"tid": "zone", "map_flag": 0, "zones": [{"zid": 0}]}]
    apply_task_response(plan["routines"][0], zone_task, zone_ack, 0)
    repaired_zone = deepcopy(zone)
    repaired_zone["param"] = plan["routines"][0]["workflow"]
    state["current"] = [repaired_zone, deepcopy(kitchen)]
    state["archive"]["jobs"]["interrupted"] = {
        "job_id": "interrupted",
        "status": "partial_or_unknown_do_not_retry_blindly",
        "source_backup_id": "saved",
        "recovery_backup_id": "recovery",
        "completed": [
            {"routine_id": 124, "task": zone_task, "acknowledgement": zone_ack},
            {"routine_id": 124, "cloud_param_acknowledged": True},
        ],
        "pending_operation": {"routine_id": 123, "task": plan["routines"][1]["tasks"][0]},
        "failure": {"phase": "native_task_request", "reason": "Request timed out"},
    }
    props.command.send.side_effect = None
    props.command.send.return_value = [
        *zone_ack,
        {"tid": "room", "map_flag": 0, "segs": [{"sid": 7}]},
    ]

    async def cloud(session, data, method, path, **kwargs):
        assert path == "/user/scene/123/param"  # Full is never rewritten.
        records = []
        for record in state["current"]:
            record = deepcopy(record)
            if record["id"] == 123:
                record["param"] = kwargs["body"]
            records.append(record)
        state["current"] = decode_routines({"success": True, "result": records})
        return {"success": True}

    request.side_effect = cloud
    result = await call(hass, resume_job_id="interrupted", dry_run=False, confirm=True)
    assert result["workflow_verified"]
    props.command.send.assert_awaited_once_with("get_scenes_valid_tids")
    assert request.await_count == 1
    assert len(result["job"]["completed"]) == 4
    assert len(result["job"]["resume_attempts"][0]["reused_tasks"]) == 2
    assert result["job"]["resume_attempts"][0]["skipped_routine_ids"] == [124]


async def test_resume_rechecks_skipped_routine_before_success(hass, restore_setup):
    entry, props, state, store, request = restore_setup
    result = await call(hass, dry_run=False, confirm=True)
    jid = result["job"]["job_id"]
    job = state["archive"]["jobs"][jid]
    job["status"] = "partial_or_unknown_do_not_retry_blindly"
    job["pending_operation"] = {"routine_id": 123, "cloud_param_update": True}
    props.command.send.side_effect = None
    props.command.send.return_value = [{"tid": "new", "map_flag": 0, "segs": [{"sid": 7}]}]
    request.reset_mock()
    result = await call(hass, resume_job_id=jid, dry_run=False, confirm=True)
    assert result["workflow_verified"]
    request.assert_not_called()
    assert result["job"]["resume_attempts"][0]["skipped_routine_ids"] == [123]
