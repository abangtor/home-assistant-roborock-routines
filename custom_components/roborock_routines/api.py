"""Read raw workflows without monkey-patching python-roborock.

Only the signed request builder is private API. Keep it isolated here so a
library change fails closed rather than falling back to device commands.
"""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from typing import Any
from urllib.parse import quote

from roborock.data import UserData
from roborock.exceptions import RoborockException, RoborockInvalidCredentials
from roborock.web_api import RoborockApiClient


class RoutineDataError(ValueError):
    """The cloud response cannot be safely interpreted."""


def _decode_object(value: Any, description: str) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError) as err:
            raise RoutineDataError(f"Invalid JSON in {description}") from err
    if not isinstance(value, dict):
        raise RoutineDataError(f"Expected an object in {description}")
    return deepcopy(value)


def decode_routines(response: Any) -> list[dict[str, Any]]:
    """Decode both JSON layers, preserving unknown fields and original order.

    No numeric mode is guessed or translated: codes vary by model/firmware.
    A malformed routine fails the refresh; never silently drop cleaning stages.
    """
    if not isinstance(response, dict) or response.get("success") is not True:
        raise RoutineDataError("Roborock did not return a successful routine response")
    if not isinstance(response.get("result"), list):
        raise RoutineDataError("Roborock routine result is not a list")
    result = []
    for raw in response["result"]:
        if not isinstance(raw, dict) or "id" not in raw or not isinstance(raw.get("name"), str):
            raise RoutineDataError("Routine is missing its ID or name")
        routine = deepcopy(raw)
        workflow = routine.get("param")
        if workflow is None:
            # Make list-only responses explicit; never invent an empty workflow.
            routine["configuration_available"] = False
        else:
            workflow = _decode_object(workflow, "routine param")
            _decode_actions(workflow.get("action"))
            routine["param"] = workflow
            routine["configuration_available"] = True
        result.append(routine)
    return result


def _decode_actions(action: Any, depth: int = 0) -> None:
    """Decode command parameters in nested sequential/parallel action groups."""
    if depth > 32:
        raise RoutineDataError("Routine nesting exceeds the safety limit")
    if action is None:
        return
    if not isinstance(action, dict):
        raise RoutineDataError("Routine action is not an object")
    if "param" in action and action["param"] is not None:
        action["param"] = _decode_object(action["param"], "action param")
    if "items" in action:
        if not isinstance(action["items"], list):
            raise RoutineDataError("Routine action items is not a list")
        for item in action["items"]:
            _decode_actions(item, depth + 1)


def authenticated_client(session: Any, source_data: dict[str, Any]):
    """Read current official-entry auth without storing a second credential copy."""
    try:
        user_data = UserData.from_dict(source_data["user_data"])
        username = source_data["username"]
        if not user_data or not user_data.rriot:
            raise RoutineDataError("Official Roborock session is missing")
    except (KeyError, TypeError, AttributeError, ValueError) as err:
        raise RoutineDataError("Official Roborock authentication format is unsupported") from err
    client = RoborockApiClient(
        username=username, base_url=source_data.get("base_url"), session=session
    )
    if not callable(getattr(client, "_rriot_request", None)):
        raise RoutineDataError("Installed python-roborock request API is unsupported")
    return client, user_data


class MutationOutcomeUnknown(RoborockException):
    """A write may have reached the server. Never retry it automatically."""


def _compact_json(value):
    try:
        return json.dumps(value, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError) as err:
        raise RoutineDataError("Payload must contain finite JSON-compatible values") from err


async def async_request(
    session, source_data, method, path, *, body=None, params=None, formdata=None
):
    """Sign and send identical JSON bytes, once, without logging raw responses."""
    from aiohttp import ClientError

    client, user_data = authenticated_client(session, source_data)
    kwargs = {}
    signing = {}
    if formdata is not None:
        if body is not None:
            raise RoutineDataError("Use either a JSON body or form data, not both")
        kwargs["data"] = formdata
        signing["formdata"] = formdata
    if params is not None:
        kwargs["params"] = params
        signing["params"] = params
    if body is not None:
        # Must match python-roborock's _compact_json exactly, including ASCII
        # escaping. Signing a dict then passing json= would change the bytes.
        kwargs["data"] = _compact_json(body).encode()
        signing.update(body=body, extra_headers={"Content-Type": "application/json"})
    try:
        async with asyncio.timeout(30):
            request = client._rriot_request(user_data, path, **signing)  # noqa: SLF001
            response = await request.request(method, path, **kwargs)
    except (TimeoutError, ClientError, ValueError) as err:
        if method != "get":
            raise MutationOutcomeUnknown(
                "Write outcome unknown. Read routines in the app before retrying; "
                "the request may already have succeeded."
            ) from err
        raise RoborockException("Unable to read Roborock cloud response") from err
    if isinstance(response, dict) and response.get("code") in (401, 403, "auth.err"):
        raise RoborockInvalidCredentials("Reauthenticate the official Roborock integration")
    if not isinstance(response, dict):
        if method != "get":
            raise MutationOutcomeUnknown(
                "Write response unreadable; inspect routines before retrying"
            )
        raise RoutineDataError("Roborock response is not an object")
    if method != "get" and "success" not in response:
        raise MutationOutcomeUnknown(
            "Write acknowledgement missing; inspect routines before retrying"
        )
    if response.get("success") is not True:
        raise RoborockException("Roborock rejected the routine request")
    return response


async def async_get_raw_routines(session, source_data, duid):
    """Retrieve workflows for one existing vacuum without running them."""
    path = f"/user/scene/device/{quote(duid, safe='')}"
    return decode_routines(await async_request(session, source_data, "get", path))


async def async_get_home_id(session, source_data):
    """Resolve the authenticated account's home, never a user-supplied home ID."""
    client, user_data = authenticated_client(session, source_data)
    async with asyncio.timeout(30):
        home = await client.get_home_data_v3(user_data)
    if type(home.id) is not int or home.id <= 0:
        raise RoutineDataError("Roborock returned an invalid home ID")
    return home.id


async def async_get_home_routines(session, source_data, home_id):
    response = await async_request(session, source_data, "get", f"/user/scene/home/{home_id}")
    return decode_routines(response)


async def async_get_routine_order(session, source_data, home_id):
    response = await async_request(
        session, source_data, "get", "/user/scene/order", params={"homeId": home_id}
    )
    result = response.get("result")
    if not isinstance(result, list) or any(
        not isinstance(item, dict)
        or not isinstance(item.get("duid"), str)
        or not isinstance(item.get("sceneIds"), list)
        or any(type(value) is not int for value in item["sceneIds"])
        for item in result
    ):
        raise RoutineDataError("Roborock routine order has an unsupported format")
    return deepcopy(result)


def prepare_creation(name, workflow, duid, home_id):
    """Build an experimental, disabled workflow for the selected vacuum only."""
    name = name.strip()
    if not name or len(name) > 100:
        raise RoutineDataError("Routine name must contain 1 to 100 characters")
    workflow = _decode_object(workflow, "workflow")
    if workflow.get("triggers", []) != []:
        raise RoutineDataError("Creation only supports workflows without automatic triggers")
    workflow.setdefault("triggers", [])
    workflow.setdefault("matchType", "NONE")
    action = workflow.get("action")
    if not isinstance(action, dict):
        raise RoutineDataError("Workflow must contain an action group")
    _decode_actions(action)
    count = 0

    def encode(item):
        nonlocal count
        if not isinstance(item, dict):
            raise RoutineDataError("Workflow actions must be objects")
        if item.get("type") in ("S", "P"):
            items = item.get("items")
            if not isinstance(items, list) or not items:
                raise RoutineDataError("Workflow groups must contain actions")
            for child in items:
                encode(child)
        elif item.get("type") == "CMD":
            param = item.get("param")
            if not isinstance(param, dict) or param.get("method") not in {
                "do_scenes_app_start",
                "do_scenes_segments",
                "do_scenes_zones",
            }:
                raise RoutineDataError("Only known cleaning workflow commands can be created")
            if item.get("entityId", duid) != duid:
                raise RoutineDataError("Workflow action targets a different vacuum")
            item["entityId"] = duid
            item["param"] = _compact_json(param)
            count += 1
        else:
            raise RoutineDataError("Unsupported workflow action type")

    encode(action)
    if not count:
        raise RoutineDataError("Workflow has no cleaning commands")
    return {
        "homeId": home_id,
        "deviceId": duid,
        "name": name,
        "type": "WORKFLOW",
        "enabled": False,
        "param": _compact_json(workflow),
    }


def prepare_validity_report(routine, invalid_action_ids):
    """Preserve unrelated metadata; report flags, never rewrite workflow actions."""
    extra = routine.get("extra")
    extra = {} if extra is None or extra == "" else _decode_object(extra, "routine extra")
    known_ids = set()

    def collect(action):
        if not isinstance(action, dict):
            return
        if type(action.get("id")) is int:
            known_ids.add(action["id"])
        for item in action.get("items", []):
            collect(item)

    workflow = _decode_object(routine.get("param"), "routine param")
    _decode_actions(workflow.get("action"))
    collect(workflow.get("action"))
    if any(type(value) is not int or value not in known_ids for value in invalid_action_ids):
        raise RoutineDataError("Validity report contains an unknown action ID")
    if len(set(invalid_action_ids)) != len(invalid_action_ids):
        raise RoutineDataError("Validity report contains duplicate action IDs")
    extra["invalidActions"] = list(invalid_action_ids)
    return [{"sceneId": routine["id"], "extra": json.dumps(extra, separators=(",", ":"))}]
