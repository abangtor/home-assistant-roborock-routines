"""Read raw workflows without monkey-patching python-roborock.

Only the signed GET request builder is private API. Keep it isolated here so a
library change fails closed rather than executing or modifying anything.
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


async def async_get_raw_routines(
    session: Any, source_data: dict[str, Any], duid: str
) -> list[dict[str, Any]]:
    """Use current official-entry credentials for one authenticated GET.

    No separate login, credential copy in companion config, or additional MQTT
    connection. Rebuild from current entry data on each call to follow reauth.
    """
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
    path = f"/user/scene/device/{quote(duid, safe='')}"
    async with asyncio.timeout(30):
        request = client._rriot_request(user_data, path)  # noqa: SLF001
        response = await request.request("get", path)
    if isinstance(response, dict) and response.get("code") in (401, 403):
        raise RoborockInvalidCredentials("Reauthenticate the official Roborock integration")
    if not isinstance(response, dict) or response.get("success") is not True:
        # Do not log server payloads: they can contain account/device metadata.
        raise RoborockException("Roborock rejected the read-only routine request")
    return decode_routines(response)
