"""Test actual library request construction and lossless workflow decoding."""

import json
from copy import deepcopy
from unittest.mock import AsyncMock, patch

import pytest
from roborock.exceptions import RoborockException, RoborockInvalidCredentials

from custom_components.roborock_routines.api import (
    RoutineDataError,
    async_get_raw_routines,
    decode_routines,
)


def response():
    return {
        "success": True,
        "result": [
            {
                "id": 123,
                "name": "Test plan",
                "enabled": True,
                "extra": {"unknown": 42},
                "param": json.dumps(
                    {
                        "action": {
                            "type": "S",
                            "items": [
                                {
                                    "type": "CMD",
                                    "param": json.dumps(
                                        {
                                            "method": "do_scenes_app_start",
                                            "params": [
                                                {
                                                    "fan_power": 104,
                                                    "water_box_mode": 200,
                                                    "mop_mode": 300,
                                                    "repeat": 2,
                                                }
                                            ],
                                        }
                                    ),
                                },
                                {
                                    "type": "CMD",
                                    "param": json.dumps(
                                        {
                                            "method": "do_scenes_segments",
                                            "params": {
                                                "data": [
                                                    {
                                                        "segs": [{"sid": 19}, {"sid": 18}],
                                                        "map_flag": 0,
                                                        "auto_dry": 1,
                                                    }
                                                ]
                                            },
                                        }
                                    ),
                                },
                            ],
                        },
                        "triggers": [],
                    }
                ),
            }
        ],
    }


def test_nested_decoding_is_lossless_and_does_not_mutate():
    raw = response()
    before = deepcopy(raw)
    routine = decode_routines(raw)[0]
    assert raw == before
    assert routine["extra"] == {"unknown": 42}
    assert routine["configuration_available"] is True
    items = routine["param"]["action"]["items"]
    assert [i["param"]["method"] for i in items] == ["do_scenes_app_start", "do_scenes_segments"]
    assert items[0]["param"]["params"][0]["repeat"] == 2
    assert items[1]["param"]["params"]["data"][0]["segs"] == [{"sid": 19}, {"sid": 18}]


def test_already_decoded_objects_and_nested_groups():
    raw = response()
    workflow = json.loads(raw["result"][0]["param"])
    workflow["action"]["items"] = [{"type": "P", "items": workflow["action"]["items"]}]
    raw["result"][0]["param"] = workflow
    result = decode_routines(raw)
    assert isinstance(result[0]["param"]["action"]["items"][0]["items"][0]["param"], dict)


def test_missing_workflow_is_not_a_fabricated_empty_configuration():
    assert decode_routines({"success": True, "result": [{"id": 1, "name": "Plan"}]}) == [
        {"id": 1, "name": "Plan", "configuration_available": False}
    ]


def test_no_routines():
    assert decode_routines({"success": True, "result": []}) == []


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        {"success": False},
        {"success": True, "result": {}},
        {"success": True, "result": [None]},
        {"success": True, "result": [{"id": 1}]},
        {"success": True, "result": [{"id": 1, "name": "P", "param": "bad json"}]},
        {"success": True, "result": [{"id": 1, "name": "P", "param": "[]"}]},
        {"success": True, "result": [{"id": 1, "name": "P", "param": {"action": []}}]},
        {"success": True, "result": [{"id": 1, "name": "P", "param": {"action": {"items": {}}}}]},
        {
            "success": True,
            "result": [{"id": 1, "name": "P", "param": {"action": {"items": [{"param": "bad"}]}}}],
        },
    ],
)
def test_reject_malformed_data(raw):
    with pytest.raises(RoutineDataError):
        decode_routines(raw)


def test_reject_excessive_nesting():
    action = {}
    for _ in range(35):
        action = {"items": [action]}
    with pytest.raises(RoutineDataError, match="nesting"):
        decode_routines(
            {"success": True, "result": [{"id": 1, "name": "P", "param": {"action": action}}]}
        )


async def test_real_library_signs_only_get_with_existing_session(source):
    fake_session = object()
    # Patch only transport, not the library client, model or signing function.
    with patch(
        "roborock.web_api._request.PreparedRequest.request", new_callable=AsyncMock
    ) as request:
        request.return_value = response()
        result = await async_get_raw_routines(fake_session, source.data, "device/id")
    request.assert_awaited_once_with("get", "/user/scene/device/device%2Fid")
    assert result[0]["configuration_available"] is True


async def test_real_library_reuses_http_session_and_regional_endpoint(source):
    from roborock.web_api._request import PreparedRequest

    observed = {}

    async def transport(self, method, path):
        observed.update(
            session=self.session, url=self.base_url, headers=self.base_headers, method=method
        )
        return {"success": True, "result": []}

    session = object()
    with patch.object(PreparedRequest, "request", transport):
        await async_get_raw_routines(session, source.data, "vacuum")
    assert observed["session"] is session
    assert observed["url"] == "https://api.example.invalid"
    assert observed["method"] == "get"
    assert observed["headers"]["Authorization"].startswith("Hawk ")


@pytest.mark.parametrize("code", [401, 403])
async def test_authentication_failure(source, code):
    with patch(
        "roborock.web_api._request.PreparedRequest.request", new_callable=AsyncMock
    ) as request:
        request.return_value = {"success": False, "code": code}
        with pytest.raises(RoborockInvalidCredentials):
            await async_get_raw_routines(object(), source.data, "vacuum")


async def test_server_failure_does_not_leak_payload(source):
    with patch(
        "roborock.web_api._request.PreparedRequest.request", new_callable=AsyncMock
    ) as request:
        request.return_value = {"success": False, "result": "PRIVATE VALUE"}
        with pytest.raises(RoborockException) as err:
            await async_get_raw_routines(object(), source.data, "vacuum")
        assert "PRIVATE VALUE" not in str(err.value)


async def test_missing_credentials_fail_closed():
    with pytest.raises(RoutineDataError):
        await async_get_raw_routines(object(), {}, "vacuum")
