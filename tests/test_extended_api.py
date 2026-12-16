"""Exercise real library signing, lossless creation encoding and metadata-only writes."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from roborock.data import UserData
from roborock.web_api._hawk import _get_hawk_authentication
from roborock.web_api._request import PreparedRequest

from custom_components.roborock_routines.api import (
    MutationOutcomeUnknown,
    RoutineDataError,
    async_get_home_id,
    async_get_home_routines,
    async_get_routine_order,
    async_request,
    prepare_creation,
    prepare_validity_report,
)


def workflow():
    return {
        "triggers": [],
        "action": {
            "type": "S",
            "items": [
                {
                    "id": 5,
                    "type": "CMD",
                    "entityId": "duid-1",
                    "param": {
                        "method": "do_scenes_segments",
                        "params": {"data": [{"segs": [{"sid": 19}], "repeat": 2}]},
                    },
                }
            ],
        },
        "matchType": "NONE",
    }


def routine():
    return {
        "id": 123,
        "name": "Test plan",
        "param": workflow(),
        "extra": '{"other":42,"invalidActions":[5]}',
    }


def test_creation_encodes_both_json_layers_and_never_mutates_input():
    data = workflow()
    original = deepcopy(data)
    body = prepare_creation(" Test plan ", data, "duid-1", 12)
    assert data == original
    assert body["enabled"] is False
    assert body["homeId"] == 12 and body["deviceId"] == "duid-1"
    assert body["name"] == "Test plan"
    parsed = json.loads(body["param"])
    assert json.loads(parsed["action"]["items"][0]["param"]) == data["action"]["items"][0]["param"]


@pytest.mark.parametrize(
    "mutation",
    [
        lambda w: w.update(triggers=[{"event": "timer"}]),
        lambda w: w.update(action={}),
        lambda w: w["action"].update(items=[]),
        lambda w: w["action"].update(items=[None]),
        lambda w: w["action"]["items"][0].update(entityId="other-vacuum"),
        lambda w: w["action"]["items"][0]["param"].update(method="app_start"),
    ],
)
def test_creation_rejects_unsafe_or_unsupported_workflows(mutation):
    data = workflow()
    mutation(data)
    with pytest.raises(RoutineDataError):
        prepare_creation("Test", data, "duid-1", 12)


@pytest.mark.parametrize("name", ["", "  ", "x" * 101])
def test_creation_rejects_bad_names(name):
    with pytest.raises(RoutineDataError):
        prepare_creation(name, workflow(), "duid-1", 12)


@pytest.mark.parametrize("invalid", [[], [5]])
def test_validity_updates_only_report_and_preserves_unrelated_metadata(invalid):
    before = routine()
    original = deepcopy(before)
    body = prepare_validity_report(before, invalid)
    assert before == original
    assert body == [
        {
            "sceneId": 123,
            "extra": json.dumps({"other": 42, "invalidActions": invalid}, separators=(",", ":")),
        }
    ]
    assert "param" not in body[0]


@pytest.mark.parametrize("invalid", [[8], [True], ["5"], [5, 5]])
def test_validity_rejects_unknown_or_ambiguous_action_ids(invalid):
    with pytest.raises(RoutineDataError):
        prepare_validity_report(routine(), invalid)


async def test_home_id_is_from_authenticated_account(source):
    with patch(
        "roborock.web_api.RoborockApiClient.get_home_data_v3", new_callable=AsyncMock
    ) as read:
        read.return_value = SimpleNamespace(id=12)
        assert await async_get_home_id(object(), source.data) == 12
        read.assert_awaited_once()


async def test_home_routines_endpoint_decodes_workflows(source):
    with patch.object(PreparedRequest, "request", new_callable=AsyncMock) as request:
        request.return_value = {"success": True, "result": [routine()]}
        result = await async_get_home_routines(object(), source.data, 12)
    request.assert_awaited_once_with("get", "/user/scene/home/12")
    assert result[0]["configuration_available"] is True


async def test_order_passes_signed_home_query(source):
    observed = {}

    async def transport(self, method, path, **kwargs):
        observed.update(method=method, path=path, **kwargs)
        return {"success": True, "result": [{"duid": "duid-1", "sceneIds": [123, 456]}]}

    with patch.object(PreparedRequest, "request", transport):
        result = await async_get_routine_order(object(), source.data, 12)
    assert observed == {"method": "get", "path": "/user/scene/order", "params": {"homeId": 12}}
    assert result[0]["sceneIds"] == [123, 456]


@pytest.mark.parametrize("result", [{}, [123], [{"duid": "x", "sceneIds": [True]}]])
async def test_bad_order_response_is_not_a_success(source, result):
    with patch.object(PreparedRequest, "request", new_callable=AsyncMock) as request:
        request.return_value = {"success": True, "result": result}
        with pytest.raises(RoutineDataError):
            await async_get_routine_order(object(), source.data, 12)


@pytest.mark.parametrize(
    "body,method,path",
    [
        ({"name": "Küche", "param": "{}"}, "post", "/v2/user/scene"),
        ([{"sceneId": 123, "extra": '{"invalidActions":[]}'}], "put", "/user/scene/validity"),
    ],
)
async def test_write_hawk_signs_the_exact_bytes_sent_once(source, body, method, path):
    observed = []

    async def transport(self, verb, url, **kwargs):
        observed.append((verb, url, self.base_headers, kwargs))
        return {"success": True, "result": None}

    with (
        patch.object(PreparedRequest, "request", transport),
        patch("roborock.web_api._hawk.time.time", return_value=1234567890),
        patch("roborock.web_api._hawk.secrets.token_urlsafe", return_value="nonce"),
    ):
        await async_request(object(), source.data, method, path, body=body)
        expected = _get_hawk_authentication(
            UserData.from_dict(source.data["user_data"]).rriot, path, body=body
        )
    assert len(observed) == 1
    verb, url, headers, kwargs = observed[0]
    assert (verb, url) == (method, path)
    assert headers["Content-Type"] == "application/json"
    assert headers["Authorization"] == expected
    assert kwargs == {"data": json.dumps(body, separators=(",", ":")).encode()}


@pytest.mark.parametrize("error", [TimeoutError(), ValueError("bad response")])
async def test_write_failure_is_uncertain_and_not_retried(source, error):
    with patch.object(
        PreparedRequest, "request", new_callable=AsyncMock, side_effect=error
    ) as request:
        with pytest.raises(MutationOutcomeUnknown):
            await async_request(object(), source.data, "post", "/v2/user/scene", body={})
        assert request.await_count == 1


async def test_write_missing_acknowledgement_is_uncertain(source):
    with patch.object(PreparedRequest, "request", new_callable=AsyncMock) as request:
        request.return_value = {"result": {"id": 123}}
        with pytest.raises(MutationOutcomeUnknown, match="acknowledgement"):
            await async_request(object(), source.data, "post", "/v2/user/scene", body={})
        assert request.await_count == 1


def test_creation_rejects_nonfinite_json_parameters():
    data = workflow()
    data["action"]["items"][0]["param"]["params"]["data"][0]["repeat"] = float("nan")
    with pytest.raises(RoutineDataError, match="finite"):
        prepare_creation("Test", data, "duid-1", 12)


async def test_rename_form_signs_and_sends_identical_form_data(source):
    observed = []

    async def transport(self, verb, url, **kwargs):
        observed.append((verb, url, self.base_headers, kwargs))
        return {"success": True, "result": None}

    with (
        patch.object(PreparedRequest, "request", transport),
        patch("roborock.web_api._hawk.time.time", return_value=1234567890),
        patch("roborock.web_api._hawk.secrets.token_urlsafe", return_value="nonce"),
    ):
        await async_request(
            object(), source.data, "put", "/user/scene/123/name", formdata={"name": "Küche"}
        )
        expected = _get_hawk_authentication(
            UserData.from_dict(source.data["user_data"]).rriot,
            "/user/scene/123/name",
            formdata={"name": "Küche"},
        )
    assert len(observed) == 1
    assert observed[0][2]["Authorization"] == expected
    assert observed[0][3] == {"data": {"name": "Küche"}}
