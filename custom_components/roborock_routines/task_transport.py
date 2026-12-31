"""Reconcile a lost room-task acknowledgement without ever replaying a write."""

import asyncio
import re
from copy import deepcopy

from roborock.exceptions import RoborockException

from .api import RoutineDataError
from .recovery import inventory_records

# Core may restart MQTT on the second inventory timeout (the write was the
# first), or one read later if other successful MQTT traffic reset its counter.
# Its reconnect loop waits at least 10s. A final read after only 5s used to hit
# "MQTT client not connected" and exhaust reconciliation before it could recover.
# Give both later attempts a 15s grace; the fourth read also covers a restart
# triggered by the third read. Only reads are repeated, never the registration.
_INVENTORY_READ_DELAYS = (0, 2, 15, 15)


def is_request_timeout(error):
    """Only recognize explicit timeouts, never device rejection or arbitrary errors."""
    return isinstance(error, TimeoutError) or (
        isinstance(error, RoborockException)
        and re.fullmatch(r"Command timed out after \d+(?:\.\d+)?s", str(error)) is not None
    )


async def send_saved_task(channel, task, map_flag, check_context, checkpoint_timeout):
    """Send once; after a timeout only poll the existing channel's read-only inventory.

    Exact unique ordered room identity is the same proof used by explicit resume.
    Zone inventory lacks rectangles, so an unknown zone write is never adopted.
    All reads and waits are bounded; cancellation and checkpoint failures propagate.
    """
    try:
        async with asyncio.timeout(30):
            return await channel.send_command(task["command"], params=task["params"]), None
    except (TimeoutError, RoborockException) as error:
        if not is_request_timeout(error) or task["command"] != "set_scenes_segments":
            raise
        original_error = error

    await checkpoint_timeout({"status": "checking_inventory", "write_retried": False})
    requested = task["params"]["data"][0]["segs"]
    for attempt, delay in enumerate(_INVENTORY_READ_DELAYS, start=1):
        if delay:
            await asyncio.sleep(delay)
        await check_context()
        try:
            # Core's RPC deadline is 10s. Leave headroom for its timeout and
            # health-manager reconnect handling instead of cancelling it first.
            async with asyncio.timeout(15):
                inventory = inventory_records(await channel.send_command("get_scenes_valid_tids"))
        except (TimeoutError, RoborockException, RoutineDataError):
            continue
        matches = [
            record
            for record in inventory.values()
            if record.get("map_flag") == map_flag
            and record.get("segs") == requested
            and not record.get("zones")
        ]
        if len(matches) > 1:
            await checkpoint_timeout(
                {"status": "ambiguous_inventory", "read_attempts": attempt, "write_retried": False}
            )
            raise original_error
        if len(matches) == 1:
            await check_context()
            evidence = {
                "status": "inventory_verified",
                "read_attempts": attempt,
                "write_retried": False,
            }
            await checkpoint_timeout(evidence)
            return [deepcopy(matches[0])], evidence
    await checkpoint_timeout(
        {
            "status": "unconfirmed",
            "read_attempts": len(_INVENTORY_READ_DELAYS),
            "write_retried": False,
        }
    )
    raise original_error
