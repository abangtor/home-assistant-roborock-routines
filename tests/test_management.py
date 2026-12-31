"""Routine CRUD and zone lifecycle without live cloud or robot writes."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.exceptions import HomeAssistantError

from custom_components.roborock_routines.api import RoutineDataError, decode_routines
from custom_components.roborock_routines.management import (
    editable_steps,
    inventory_records,
    make_plan,
    management_revision,
    retained_tids,
    validate_cron,
)
from tests.test_restore import full_routine, saved_routine
from tests.test_restore_services import restore_setup  # noqa: F401


def current():
    r = saved_routine()
    r["enabled"] = True
    r["param"]["action"]["items"][0]["param"]["params"]["data"][0]["segs"] = [{"sid": 7}]
    return r


def draft(r=None):
    r = r or current()
    return {"routine_id": r["id"], "name": r["name"], "steps": editable_steps(r, {})}


def plan(data=None, r=None, inventory=None):
    r = r or current()
    return make_plan(
        [r],
        data or draft(r),
        "duid-1",
        0,
        {7: "Kitchen"},
        {},
        inventory
        if inventory is not None
        else {"old-task": {"tid": "old-task", "map_flag": 0, "segs": [{"sid": 7}]}},
    )


def test_settings_edit_reuses_inventory_verified_task_and_preserves_unknown_fields():
    r = current()
    r["param"]["action"]["items"][0]["param"]["params"]["data"][0]["future_setting"] = {"x": 1}
    data = draft(r)
    data["steps"][0]["settings"]["repeat"] = 1
    result = plan(data, r)
    assert result["tasks"] == [] and result["reused_tasks"][0]["tid"] == "old-task"
    step = result["workflow"]["action"]["items"][0]["param"]["params"]["data"][0]
    assert step["future_setting"] == {"x": 1} and step["repeat"] == 1
    assert r["param"]["action"]["items"][0]["param"]["params"]["data"][0]["repeat"] == 2


def test_rename_only_never_rebuilds_tasks():
    data = draft()
    data["name"] = "New name"
    result = plan(data)
    assert result["tasks"] == [] and not result["workflow_changed"]


def test_missing_inventory_does_not_allocate_duplicates_without_explicit_rebuild():
    with pytest.raises(RoutineDataError, match="rebuild_tasks"):
        plan(inventory={})
    data = draft()
    data["rebuild_tasks"] = True
    assert len(plan(data, inventory={})["tasks"]) == 1


def test_unknown_zone_rectangle_can_reuse_verified_existing_refs():
    r = full_routine()
    r["enabled"] = True
    data = draft(r)
    result = plan(data, r, {"old-zone": {"tid": "old-zone", "map_flag": 0, "zones": [{"zid": 0}]}})
    assert result["tasks"] == []
    assert result["workflow"]["action"]["items"][1] == r["param"]["action"]["items"][1]
    with pytest.raises(RoutineDataError):
        plan(data, r, {})


def test_new_geometry_registers_only_geometry_not_cleaning_and_retains_settings():
    r = full_routine()
    r["enabled"] = True
    data = draft(r)
    data["steps"][0]["zones"] = [[100, 200, 300, 400]]
    result = plan(data, r, {})
    assert result["tasks"][0]["command"] == "set_scenes_zones"
    assert result["tasks"][0]["params"] == {"data": [{"zones": [{"range": [100, 200, 300, 400]}]}]}
    assert result["zone_ranges"] == {"123:2:0:0": [100, 200, 300, 400]}
    assert result["workflow"]["action"]["items"][1] == r["param"]["action"]["items"][1]


@pytest.mark.parametrize(
    "rectangle", [[1, 2, 1, 4], [1, 2, 3, None], [1, 2, float("nan"), 4], [1, 2, 3]]
)
def test_bad_zone_coordinates_block_before_writes(rectangle):
    r = full_routine()
    r["enabled"] = True
    data = draft(r)
    data["steps"][0]["zones"] = [rectangle]
    with pytest.raises(RoutineDataError):
        plan(data, r, {})


def test_disabled_edit_requires_explicit_reenable_consent():
    r = current()
    r["enabled"] = False
    data = draft(r)
    data["steps"][0]["settings"]["repeat"] = 1
    with pytest.raises(RoutineDataError, match="re-enable"):
        plan(data, r)
    data["allow_auto_enable"] = True
    assert plan(data, r)["expected_enabled"] is True


def test_cross_device_and_wrong_map_are_not_rewritten():
    r = current()
    r["param"]["action"]["items"][0]["entityId"] = "other"
    with pytest.raises(RoutineDataError, match="Multi-device"):
        plan(draft(r), r)
    r = current()
    r["param"]["action"]["items"][0]["param"]["params"]["data"][0]["map_flag"] = 1
    with pytest.raises(RoutineDataError, match="map"):
        plan(draft(r), r)


def test_cleanup_keeps_disabled_and_scheduled_routines_and_blocks_unknown_methods():
    a = current()
    b = full_routine()
    b["enabled"] = False
    assert retained_tids([a, b], "duid-1") == ["old-task", "old-zone"]
    b["param"]["action"]["items"][0]["param"]["method"] = "future_command"
    with pytest.raises(RoutineDataError):
        retained_tids([a, b], "duid-1")


@pytest.mark.parametrize("value", ["bad", "0 50 * * *", "0 1 * 13 *", "0 1 * * x", "*/0 * * * *"])
def test_invalid_cron_is_rejected(value):
    with pytest.raises(RoutineDataError):
        validate_cron(value)


def test_weekly_timer_and_timezone_are_validated():
    validate_cron("0 10 * * 1,3,5")
    d = draft()
    d["triggers"] = [
        {
            "type": "TIMER",
            "entityId": "",
            "param": {
                "cron": "0 10 * * 1,3,5",
                "enabled": False,
                "timeZoneId": "Asia/Kuala_Lumpur",
            },
        }
    ]
    assert "Asia/Kuala_Lumpur" in plan(d)["workflow"]["triggers"][0]["param"]
    d["triggers"][0]["param"]["timeZoneId"] = "not/a/timezone"
    with pytest.raises(RoutineDataError):
        plan(d)


@pytest.mark.parametrize(
    "value",
    [
        {},
        [1],
        [{"tid": "x", "map_flag": True}],
        [{"tid": "x", "map_flag": 0}, {"tid": "x", "map_flag": 0}],
    ],
)
def test_unknown_task_inventory_fails_closed(value):
    with pytest.raises(RoutineDataError):
        inventory_records(value)


@pytest.fixture
async def management_setup(hass, restore_setup):  # noqa: F811
    entry, props, state, store, _ = restore_setup
    state["current"] = [current()]
    state["ranges"] = {}
    state["inventory"] = {"old-task": {"tid": "old-task", "map_flag": 0, "segs": [{"sid": 7}]}}
    state["journal"] = {"jobs": {}}

    async def load():
        return deepcopy(state["journal"])

    async def save(v):
        state["journal"] = deepcopy(v)

    journal = SimpleNamespace(
        async_load=AsyncMock(side_effect=load), async_save=AsyncMock(side_effect=save)
    )

    async def read(*args):
        return deepcopy(state["current"])

    async def rpc(command, params=None):
        if command == "get_scenes_valid_tids":
            return deepcopy(list(state["inventory"].values()))
        if command == "reunion_scenes":
            keep = {x["tid"] for x in params["data"]}
            state["inventory"] = {k: v for k, v in state["inventory"].items() if k in keep}
            return {}
        assert command in ("set_scenes_segments", "set_scenes_zones")
        assert state["journal"]["jobs"]  # durable recovery before native writes
        key = "segs" if command.endswith("segments") else "zones"
        refs = deepcopy(params["data"][0][key]) if key == "segs" else [{"zid": 4}]
        result = {"tid": "new-task", "map_flag": 0, key: refs}
        state["inventory"]["new-task"] = result
        return [result]

    props._mqtt_rpc_channel.send_command.side_effect = rpc

    async def cloud(session, data, method, path, **kwargs):
        assert state["journal"]["jobs"]
        if method == "delete":
            state["current"] = [
                r for r in state["current"] if r["id"] != int(path.rsplit("/", 1)[1])
            ]
        elif method == "post":
            body = kwargs["body"]
            r = {
                "id": 456,
                "name": body["name"],
                "param": body["param"],
                "enabled": body["enabled"],
                "extra": None,
            }
            state["current"] += decode_routines({"success": True, "result": [r]})
        else:
            rid = int(path.split("/")[-2])
            r = next(r for r in state["current"] if r["id"] == rid)
            if path.endswith("/name"):
                r["name"] = kwargs["formdata"]["name"]
            else:
                r["param"] = kwargs["body"]
                state["current"] = decode_routines({"success": True, "result": state["current"]})
        return {"success": True, "result": None}

    with (
        patch(
            "custom_components.roborock_routines.management.async_get_clientsession",
            return_value="session",
        ),
        patch("custom_components.roborock_routines.management.Store", return_value=journal),
        patch("custom_components.roborock_routines.management._store", return_value=store),
        patch(
            "custom_components.roborock_routines.management.async_get_raw_routines",
            side_effect=read,
        ),
        patch(
            "custom_components.roborock_routines.management.known_ranges",
            new_callable=AsyncMock,
            return_value={},
        ),
        patch(
            "custom_components.roborock_routines.management.remember_ranges", new_callable=AsyncMock
        ) as remember,
        patch(
            "custom_components.roborock_routines.management.async_get_home_id",
            new_callable=AsyncMock,
            return_value=12,
        ),
        patch(
            "custom_components.roborock_routines.management.async_request",
            new_callable=AsyncMock,
            side_effect=cloud,
        ) as request,
    ):
        yield entry, props, state, journal, request, remember


async def manage(hass, action, **data):
    return await hass.data["roborock_routines"]["manager"].handle(
        action, {"device_id": "device-1", **data}
    )


async def test_preview_does_not_mutate_or_allocate(hass, management_setup):
    _, props, state, journal, request, _ = management_setup
    d = draft()
    d["steps"][0]["settings"]["repeat"] = 1
    r = await manage(
        hass,
        "save",
        expected_revision=management_revision(state["current"], 0, {7: "Kitchen"}),
        **d,
    )
    assert r["dry_run"] and r["plan"]["tasks"] == []
    request.assert_not_called()
    journal.async_save.assert_not_called()
    assert [a.args[0] for a in props._mqtt_rpc_channel.send_command.await_args_list] == [
        "get_scenes_valid_tids"
    ]


@pytest.mark.parametrize("inventory_timeouts", [0, 2, 3])
async def test_editor_save_recovers_lost_room_ack_without_replay(
    hass, management_setup, inventory_timeouts
):
    _, props, state, journal, request, _ = management_setup
    state["inventory"] = {}
    original_rpc = props._mqtt_rpc_channel.send_command.side_effect
    reads = 0
    original_request = request.side_effect

    async def verified_cloud(*args, **kwargs):
        job = next(iter(state["journal"]["jobs"].values()))
        assert job["completed"][0]["timeout_reconciliation"]["read_attempts"] == (
            inventory_timeouts + 1
        )
        return await original_request(*args, **kwargs)

    request.side_effect = verified_cloud

    async def lost_ack(command, params=None):
        nonlocal reads
        if command == "set_scenes_segments":
            await original_rpc(command, params=params)
            raise TimeoutError()
        if state["journal"]["jobs"]:
            job = next(iter(state["journal"]["jobs"].values()))
            assert job["pending"]["timeout_reconciliation"]["status"] == "checking_inventory"
            reads += 1
            if reads <= inventory_timeouts:
                raise TimeoutError()
        return await original_rpc(command, params=params)

    props._mqtt_rpc_channel.send_command.side_effect = lost_ack
    data = draft()
    data["rebuild_tasks"] = True
    data["steps"][0]["settings"]["repeat"] = 1
    with patch("custom_components.roborock_routines.task_transport.asyncio.sleep", new=AsyncMock()):
        result = await manage(
            hass,
            "save",
            expected_revision=management_revision(state["current"], 0, {7: "Kitchen"}),
            dry_run=False,
            confirm=True,
            **data,
        )
    job = next(iter(state["journal"]["jobs"].values()))
    assert job["pending"] is None
    assert job["completed"][0]["timeout_reconciliation"]["status"] == "inventory_verified"
    assert [c.args[0] for c in props.command.send.await_args_list] == [
        "get_scenes_valid_tids",
        "set_scenes_segments",
        *(["get_scenes_valid_tids"] * (inventory_timeouts + 1)),
    ]
    assert request.await_count == 1
    assert result["verified"] and job["status"] == "verified"
    assert (
        state["current"][0]["param"]["action"]["items"][0]["param"]["params"]["data"][0]["tid"]
        == "new-task"
    )


async def test_update_and_rename_preserve_ids_and_reuse_task(hass, management_setup):
    _, props, state, _, request, _ = management_setup
    d = draft()
    d["name"] = "New Kitchen"
    d["steps"][0]["settings"]["repeat"] = 1
    r = await manage(
        hass,
        "save",
        expected_revision=management_revision(state["current"], 0, {7: "Kitchen"}),
        dry_run=False,
        confirm=True,
        **d,
    )
    assert r["verified"] and state["current"][0]["id"] == 123
    assert [a.args[3] for a in request.await_args_list] == [
        "/user/scene/123/param",
        "/user/scene/123/name",
    ]
    assert request.await_args.kwargs["formdata"] == {"name": "New Kitchen"}
    assert not any(
        a.args[0].startswith("set_") for a in props._mqtt_rpc_channel.send_command.await_args_list
    )


async def test_creation_uses_object_param_and_native_ack_before_cloud(hass, management_setup):
    _, _, state, _, request, remember = management_setup
    r = await manage(
        hass,
        "save",
        expected_revision=management_revision(state["current"], 0, {7: "Kitchen"}),
        name="Zone",
        steps=[
            {"kind": "zones", "zones": [[1, 2, 3, 4]], "settings": {"fan_power": 108, "repeat": 1}}
        ],
        enabled=False,
        dry_run=False,
        confirm=True,
    )
    assert r["verified"] and r["routine"]["id"] == 456
    body = request.await_args.kwargs["body"]
    assert isinstance(body["param"], dict)
    assert "new-task" in body["param"]["action"]["items"][0]["param"]
    assert remember.await_args.args[-1] == {"456:1:0:0": [1, 2, 3, 4]}


async def test_delete_preview_then_confirmed_delete_with_private_recovery(hass, management_setup):
    _, props, state, journal, request, _ = management_setup
    token = management_revision(state["current"], 0, {7: "Kitchen"})
    preview = await manage(hass, "delete", routine_id=123, expected_revision=token)
    assert preview["dry_run"]
    request.assert_not_called()
    r = await manage(
        hass, "delete", routine_id=123, expected_revision=token, dry_run=False, confirm=True
    )
    assert r["verified"] and not state["current"]
    j = next(iter(state["journal"]["jobs"].values()))
    assert j["before"][0]["id"] == 123 and j["status"] == "verified"
    props._mqtt_rpc_channel.send_command.assert_not_called()


@pytest.mark.parametrize(
    "fields",
    [
        {"expected_revision": "stale", "confirm": True},
        {"confirm": False},
        {"writes_off": True, "confirm": True},
    ],
)
async def test_write_gates_and_stale_revision_prevent_mutations(hass, management_setup, fields):
    entry, props, state, _, request, _ = management_setup
    if fields.pop("writes_off", False):
        entry.options = {}
    data = {
        "expected_revision": management_revision(state["current"], 0, {7: "Kitchen"}),
        "dry_run": False,
        **draft(),
        **fields,
    }
    with pytest.raises(RoutineDataError):
        await manage(hass, "save", **data)
    request.assert_not_called()
    assert not any(
        a.args[0].startswith("set_") for a in props._mqtt_rpc_channel.send_command.await_args_list
    )


async def test_uncertain_cloud_write_records_job_and_blocks_replay(hass, management_setup):
    _, _, state, _, request, _ = management_setup
    request.side_effect = TimeoutError()
    d = draft()
    d["name"] = "Renamed"
    token = management_revision(state["current"], 0, {7: "Kitchen"})
    with pytest.raises(HomeAssistantError, match="inspect job"):
        await manage(hass, "save", expected_revision=token, dry_run=False, confirm=True, **d)
    j = next(iter(state["journal"]["jobs"].values()))
    assert j["pending"] and j["status"] == "partial_or_unknown_do_not_retry"
    with pytest.raises(RoutineDataError, match="unfinished"):
        await manage(hass, "save", expected_revision=token, dry_run=False, confirm=True, **d)
    assert request.await_count == 1
    await manage(
        hass,
        "acknowledge",
        job_id=j["job_id"],
        expected_revision=token,
        dry_run=False,
        confirm=True,
    )
    assert state["journal"]["jobs"][j["job_id"]]["status"] == "reviewed_by_admin"


async def test_reconcile_is_explicit_and_preserves_cloud_referenced_task(hass, management_setup):
    _, props, state, _, request, _ = management_setup
    state["inventory"]["orphan"] = {"tid": "orphan", "map_flag": 0, "segs": [{"sid": 7}]}
    token = management_revision(state["current"], 0, {7: "Kitchen"})
    preview = await manage(hass, "reconcile", expected_revision=token)
    assert preview["plan"]["retained_tids"] == ["old-task"] and preview["plan"][
        "unreferenced_tids"
    ] == ["orphan"]
    assert "orphan" in state["inventory"]
    result = await manage(hass, "reconcile", expected_revision=token, dry_run=False, confirm=True)
    assert result["verified"] and set(state["inventory"]) == {"old-task"}
    request.assert_not_called()


async def test_management_service_rejects_unknown_schema_fields(hass, management_setup):
    with pytest.raises((vol.Invalid, HomeAssistantError)):
        await hass.services.async_call(
            "roborock_routines",
            "delete_routine",
            {
                "device_id": "device-1",
                "routine_id": 123,
                "expected_revision": "x",
                "unexpected": True,
            },
            blocking=True,
            return_response=True,
        )


async def test_duplicate_zone_geometry_is_registered_once_per_save(hass, management_setup):
    _, props, state, _, _, _ = management_setup
    steps = [
        {"kind": "zones", "zones": [[1, 2, 3, 4]], "settings": {"repeat": 1}},
        {"kind": "zones", "zones": [[1, 2, 3, 4]], "settings": {"repeat": 2}},
    ]
    result = await manage(
        hass,
        "save",
        expected_revision=management_revision(state["current"], 0, {7: "Kitchen"}),
        name="Two passes",
        steps=steps,
        dry_run=False,
        confirm=True,
        enabled=False,
    )
    assert result["verified"]
    sends = [
        a
        for a in props._mqtt_rpc_channel.send_command.await_args_list
        if a.args[0] == "set_scenes_zones"
    ]
    assert len(sends) == 1
    items = result["routine"]["param"]["action"]["items"]
    assert [item["param"]["params"]["data"][0]["repeat"] for item in items] == [1, 2]
    assert {item["param"]["params"]["data"][0]["tid"] for item in items} == {"new-task"}


async def test_non_admin_cannot_call_management_services(hass, management_setup):
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized

    _, props, _, _, request, _ = management_setup
    hass.auth = SimpleNamespace(
        async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=False))
    )
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "roborock_routines",
            "get_management_data",
            {"device_id": "device-1"},
            blocking=True,
            return_response=True,
            context=Context(user_id="ordinary-user"),
        )
    request.assert_not_called()
    props._mqtt_rpc_channel.send_command.assert_not_called()


async def test_room_change_invalidates_preview_before_any_write(hass, management_setup):
    _, props, state, _, request, _ = management_setup
    token = management_revision(state["current"], 0, {7: "Kitchen"})
    props.rooms.rooms[0].raw_name = "Different room"
    with pytest.raises(RoutineDataError, match="changed"):
        await manage(hass, "save", expected_revision=token, dry_run=False, confirm=True, **draft())
    request.assert_not_called()


async def test_list_returns_model_specific_mode_mappings(hass, management_setup):
    _, props, _, _, _, _ = management_setup
    props.status.fan_speed_mapping = {102: "balanced", 104: "max"}
    result = await manage(hass, "list")
    assert result["mode_options"]["fan_power"] == {102: "balanced", 104: "max"}


@pytest.mark.parametrize(
    "key,value", [("repeat", 0), ("repeat", 1.5), ("fan_power", True), ("mop_mode", -1)]
)
def test_invalid_native_settings_are_not_stored(key, value):
    d = draft()
    d["steps"][0]["settings"][key] = value
    with pytest.raises(RoutineDataError):
        plan(d)


def test_readback_allows_only_observed_legacy_aliases_and_timer_json_format():
    from custom_components.roborock_routines.management import management_workflows_match

    before = full_routine()["param"]
    before["matchType"] = "NONE"
    before["triggers"] = [
        {
            "id": 1,
            "type": "TIMER",
            "entityId": "TIMER",
            "param": '{"enabled":false, "cron":"0 10 * * 1,3,5"}',
        }
    ]
    after = deepcopy(before)
    after.pop("matchType")
    after["triggers"][0].update(
        id=2, entityId="", param='{"cron": "0 10 * * 1,3,5", "enabled": false}'
    )
    assert management_workflows_match(before, after)
    changed = deepcopy(after)
    changed["triggers"][0]["param"] = '{"cron":"0 11 * * 1,3,5","enabled":false}'
    assert not management_workflows_match(before, changed)
    changed = deepcopy(after)
    changed["new_flag"] = "unrecognized"
    assert not management_workflows_match(before, changed)


def test_customized_zone_task_is_reused_but_never_rebuilt_with_stale_zone_ids():
    r = full_routine()
    r["enabled"] = True
    entry = r["param"]["action"]["items"][0]["param"]["params"]["data"][0]
    entry["zones"][0]["range"] = [1, 2, 3, 4]
    entry["new_zones"] = [{"id": 0, "fan_power": 105}]
    d = draft(r)
    result = plan(d, r, {"old-zone": {"tid": "old-zone", "map_flag": 0, "zones": [{"zid": 0}]}})
    assert not result["tasks"]
    assert (
        result["workflow"]["action"]["items"][0]["param"]["params"]["data"][0]["new_zones"]
        == entry["new_zones"]
    )
    d["rebuild_tasks"] = True
    with pytest.raises(RoutineDataError, match="Customized tasks"):
        plan(d, r, {})


async def test_local_icon_saves_in_read_only_mode_without_cloud_or_map_reads(
    hass, management_setup
):
    entry, props, state, _, request, _ = management_setup
    entry.options = {"map_entities": {"device-1": "image.map"}}
    entry.runtime_data.data = {"duid-1": state["current"]}
    rid = state["current"][0]["id"]
    with patch(
        "custom_components.roborock_routines.management._refresh_map", new_callable=AsyncMock
    ) as refresh:
        result = await manage(hass, "set_icon", routine_id=rid, icon="calendar")
    assert result["local_only"] is True
    assert result["routine_icons"][str(rid)] == "calendar"
    refresh.assert_not_called()
    request.assert_not_called()
    props._mqtt_rpc_channel.send_command.assert_not_called()
    loaded = await manage(hass, "list")
    assert loaded["map_entity_id"] == "image.map"
    assert loaded["routine_icons"][str(rid)] == "calendar"
    assert loaded["writes_enabled"] is False


async def test_local_icon_service_is_admin_only(hass, management_setup):
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized

    hass.auth = SimpleNamespace(
        async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=False))
    )
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "roborock_routines",
            "set_routine_icon",
            {"device_id": "device-1", "routine_id": 123, "icon": "rooms"},
            blocking=True,
            return_response=True,
            context=Context(user_id="ordinary-user"),
        )


async def test_map_selection_is_per_device_not_first_account_default(hass, management_setup):
    entry, _, _, _, _, _ = management_setup
    entry.options["map_entities"] = {"device-2": "image.other_robot"}
    loaded = await manage(hass, "list")
    assert loaded["map_entity_id"] is None


async def test_unresolved_restore_blocks_management_writes_until_review(hass, management_setup):
    _, props, state, _, request, _ = management_setup
    state["archive"]["jobs"]["restore-failed"] = {
        "job_id": "restore-failed",
        "status": "partial_or_unknown_do_not_retry_blindly",
    }
    token = management_revision(state["current"], 0, {7: "Kitchen"})
    with pytest.raises(RoutineDataError, match="unresolved restore"):
        await manage(hass, "save", expected_revision=token, dry_run=False, confirm=True, **draft())
    request.assert_not_called()
    assert not any(
        a.args[0].startswith("set_") for a in props._mqtt_rpc_channel.send_command.await_args_list
    )
