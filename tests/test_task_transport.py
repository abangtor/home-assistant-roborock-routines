"""Lost acknowledgements permit bounded reads, never blind write retries."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from roborock.exceptions import RoborockException

from custom_components.roborock_routines.api import RoutineDataError
from custom_components.roborock_routines.task_transport import send_saved_task


@pytest.fixture
def setup_transport():
    task = {"command": "set_scenes_segments", "params": {"data": [{"segs": [{"sid": 7}]}]}}
    ack = [{"tid": "registered", "map_flag": 0, "segs": [{"sid": 7}]}]
    channel = SimpleNamespace(send_command=AsyncMock())
    check, save = AsyncMock(), AsyncMock()
    return channel, task, ack, check, save


async def run(case):
    channel, task, _, check, save = case
    with patch("custom_components.roborock_routines.task_transport.asyncio.sleep", new=AsyncMock()):
        return await send_saved_task(channel, task, 0, check, save)


async def test_normal_ack_needs_no_inventory_or_extra_checkpoint(setup_transport):
    channel, _, ack, check, save = setup_transport
    channel.send_command.return_value = ack
    assert await run(setup_transport) == (ack, None)
    channel.send_command.assert_awaited_once()
    check.assert_not_called()
    save.assert_not_called()


async def test_inventory_deadline_allows_core_timeout_handling(setup_transport):
    channel, _, ack, _, _ = setup_transport
    channel.send_command.side_effect = [TimeoutError(), ack]
    original_timeout = asyncio.timeout
    with patch(
        "custom_components.roborock_routines.task_transport.asyncio.timeout",
        wraps=original_timeout,
    ) as timeout:
        await run(setup_transport)
    assert [call.args[0] for call in timeout.call_args_list] == [30, 15]


@pytest.mark.parametrize(
    "error", [TimeoutError(), RoborockException("Command timed out after 10.0s")]
)
async def test_adopts_unique_room_after_timeout_without_resending(setup_transport, error):
    channel, _, ack, check, save = setup_transport
    channel.send_command.side_effect = [error, ack]
    result, evidence = await run(setup_transport)
    assert result == ack and evidence["status"] == "inventory_verified"
    assert evidence["write_retried"] is False
    assert [c.args[0] for c in channel.send_command.await_args_list] == [
        "set_scenes_segments",
        "get_scenes_valid_tids",
    ]
    assert check.await_count == 2
    assert save.await_args_list[0].args[0]["status"] == "checking_inventory"


async def test_polls_delayed_visibility_and_transient_read_timeout(setup_transport):
    channel, _, ack, _, _ = setup_transport
    channel.send_command.side_effect = [TimeoutError(), TimeoutError(), [], ack]
    result, evidence = await run(setup_transport)
    assert result == ack and evidence["read_attempts"] == 3
    assert [c.args[0] for c in channel.send_command.await_args_list].count(
        "set_scenes_segments"
    ) == 1


@pytest.mark.parametrize(
    "change", ["absent", "duplicate", "wrong_map", "wrong_order", "zone", "bad"]
)
async def test_ambiguous_or_wrong_inventory_never_guesses(setup_transport, change):
    channel, _, ack, _, save = setup_transport
    record = deepcopy(ack)
    if change == "absent":
        record = []
    elif change == "duplicate":
        record.append({**record[0], "tid": "other"})
    elif change == "wrong_map":
        record[0]["map_flag"] = 1
    elif change == "wrong_order":
        record[0]["segs"] = [{"sid": 8}, {"sid": 7}]
    elif change == "zone":
        record[0]["zones"] = [{"zid": 0}]
    else:
        record = {"invalid": True}
    channel.send_command.side_effect = [TimeoutError(), record, record, record]
    with pytest.raises(TimeoutError):
        await run(setup_transport)
    calls = channel.send_command.await_args_list
    assert calls[0].args[0] == "set_scenes_segments"
    assert all(c.args[0] == "get_scenes_valid_tids" for c in calls[1:])
    assert len(calls) <= 4
    assert save.await_args.args[0]["status"] in ("unconfirmed", "ambiguous_inventory")


async def test_zone_timeout_never_adopts_geometry_free_inventory(setup_transport):
    channel, task, _, _, save = setup_transport
    task["command"] = "set_scenes_zones"
    channel.send_command.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await run(setup_transport)
    channel.send_command.assert_awaited_once()
    save.assert_not_called()


@pytest.mark.parametrize("error", [RoborockException("invalid status"), asyncio.CancelledError()])
async def test_rejection_or_cancellation_never_enters_reconciliation(setup_transport, error):
    channel, _, _, _, save = setup_transport
    channel.send_command.side_effect = error
    with pytest.raises(type(error)):
        await run(setup_transport)
    channel.send_command.assert_awaited_once()
    save.assert_not_called()


async def test_checkpoint_failure_prevents_reads_and_cloud_progress(setup_transport):
    channel, _, _, _, save = setup_transport
    channel.send_command.side_effect = TimeoutError()
    save.side_effect = OSError("disk full")
    with pytest.raises(OSError):
        await run(setup_transport)
    channel.send_command.assert_awaited_once()


async def test_map_or_authorization_change_stops_before_read(setup_transport):
    channel, _, _, check, _ = setup_transport
    channel.send_command.side_effect = TimeoutError()
    check.side_effect = RoutineDataError("context changed")
    with pytest.raises(RoutineDataError, match="context changed"):
        await run(setup_transport)
    channel.send_command.assert_awaited_once()


async def test_change_after_inventory_prevents_adoption(setup_transport):
    channel, _, ack, check, _ = setup_transport
    channel.send_command.side_effect = [TimeoutError(), ack]
    check.side_effect = [None, RoutineDataError("context changed")]
    with pytest.raises(RoutineDataError):
        await run(setup_transport)


async def test_cancelled_inventory_propagates_without_more_reads(setup_transport):
    channel, _, _, _, _ = setup_transport
    channel.send_command.side_effect = [TimeoutError(), asyncio.CancelledError()]
    with pytest.raises(asyncio.CancelledError):
        await run(setup_transport)
    assert channel.send_command.await_count == 2
