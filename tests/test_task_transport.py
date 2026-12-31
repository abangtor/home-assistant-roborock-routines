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


@pytest.mark.parametrize("restart_on_read", [2, 3])
async def test_waits_through_library_reconnect_before_confirming_task(
    setup_transport, restart_on_read
):
    """Model the observed 10s RPC timeout followed by Core's 10s reconnect backoff."""
    channel, _, ack, _, save = setup_transport
    clock = SimpleNamespace(now=0, reads=0, restarted_at=None)
    read_times = []
    delays = []

    async def sleep(delay):
        delays.append(delay)
        clock.now += delay

    async def rpc(command, **kwargs):
        if command == "set_scenes_segments":
            clock.now += 10
            raise RoborockException("Command timed out after 10.0s")
        assert command == "get_scenes_valid_tids"
        clock.reads += 1
        read_times.append(clock.now)
        if clock.reads <= restart_on_read:
            clock.now += 10
            if clock.reads == restart_on_read:
                clock.restarted_at = clock.now
            raise RoborockException("Command timed out after 10.0s")
        if clock.now - clock.restarted_at < 10:
            raise RoborockException(
                "Failed to publish MQTT message: "
                "Could not publish message, MQTT client not connected"
            )
        return deepcopy(ack)

    channel.send_command.side_effect = rpc
    with patch(
        "custom_components.roborock_routines.task_transport.asyncio.sleep", side_effect=sleep
    ):
        result, evidence = await send_saved_task(
            channel, setup_transport[1], 0, setup_transport[3], save
        )
    assert result == ack
    assert evidence == {
        "status": "inventory_verified",
        "read_attempts": restart_on_read + 1,
        "write_retried": False,
    }
    assert read_times[-1] - clock.restarted_at >= 10
    assert delays == [2, 15] + ([15] if restart_on_read == 3 else [])
    assert [c.args[0] for c in channel.send_command.await_args_list] == [
        "set_scenes_segments",
        *(["get_scenes_valid_tids"] * (restart_on_read + 1)),
    ]


async def test_reconnected_inventory_cannot_confirm_a_genuinely_missing_task(setup_transport):
    channel, _, _, _, save = setup_transport
    error = RoborockException("Command timed out after 10.0s")
    channel.send_command.side_effect = [error, error, error, [], []]
    with pytest.raises(RoborockException) as raised:
        await run(setup_transport)
    assert raised.value is error
    assert channel.send_command.await_count == 5
    assert save.await_args.args[0] == {
        "status": "unconfirmed",
        "read_attempts": 4,
        "write_retried": False,
    }


async def test_permanently_unavailable_inventory_has_four_bounded_reads(setup_transport):
    channel, _, _, _, save = setup_transport
    error = TimeoutError()
    channel.send_command.side_effect = error
    original_timeout = asyncio.timeout
    with (
        patch("custom_components.roborock_routines.task_transport.asyncio.sleep") as sleep,
        patch(
            "custom_components.roborock_routines.task_transport.asyncio.timeout",
            wraps=original_timeout,
        ) as timeout,
    ):
        with pytest.raises(TimeoutError) as raised:
            await send_saved_task(channel, setup_transport[1], 0, setup_transport[3], save)
    assert raised.value is error
    assert [c.args[0] for c in sleep.await_args_list] == [2, 15, 15]
    assert [c.args[0] for c in timeout.call_args_list] == [30, 15, 15, 15, 15]
    assert [c.args[0] for c in channel.send_command.await_args_list] == [
        "set_scenes_segments",
        *(["get_scenes_valid_tids"] * 4),
    ]
    assert save.await_args.args[0]["read_attempts"] == 4


async def test_cancellation_during_reconnect_grace_prevents_further_reads(setup_transport):
    channel, task, _, check, save = setup_transport
    channel.send_command.side_effect = TimeoutError()
    with patch(
        "custom_components.roborock_routines.task_transport.asyncio.sleep",
        side_effect=[None, asyncio.CancelledError()],
    ):
        with pytest.raises(asyncio.CancelledError):
            await send_saved_task(channel, task, 0, check, save)
    assert [c.args[0] for c in channel.send_command.await_args_list] == [
        "set_scenes_segments",
        "get_scenes_valid_tids",
        "get_scenes_valid_tids",
    ]
    assert save.await_args.args[0]["status"] == "checking_inventory"


async def test_context_change_after_reconnect_grace_stops_before_read(setup_transport):
    channel, task, _, check, save = setup_transport
    channel.send_command.side_effect = TimeoutError()
    check.side_effect = [None, None, RoutineDataError("context changed")]
    with patch("custom_components.roborock_routines.task_transport.asyncio.sleep") as sleep:
        with pytest.raises(RoutineDataError, match="context changed"):
            await send_saved_task(channel, task, 0, check, save)
    assert [c.args[0] for c in sleep.await_args_list] == [2, 15]
    assert [c.args[0] for c in channel.send_command.await_args_list] == [
        "set_scenes_segments",
        "get_scenes_valid_tids",
        "get_scenes_valid_tids",
    ]


async def test_reconnected_match_must_be_checkpointed_before_returning(setup_transport):
    channel, _, ack, _, save = setup_transport
    channel.send_command.side_effect = [TimeoutError(), TimeoutError(), TimeoutError(), ack]
    save.side_effect = [None, OSError("disk full")]
    with pytest.raises(OSError, match="disk full"):
        await run(setup_transport)
    assert save.await_args.args[0]["status"] == "inventory_verified"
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
    channel.send_command.side_effect = [TimeoutError(), record, record, record, record]
    with pytest.raises(TimeoutError):
        await run(setup_transport)
    calls = channel.send_command.await_args_list
    assert calls[0].args[0] == "set_scenes_segments"
    assert all(c.args[0] == "get_scenes_valid_tids" for c in calls[1:])
    assert len(calls) <= 5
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
