"""Opaque snapshot revisions shared by routine management and guarded restores."""

import hashlib
import json


def revision(routines):
    return hashlib.sha256(
        json.dumps(
            sorted(routines, key=lambda r: r["id"]), sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def management_revision(routines, flag, rooms):
    data = {"routines": revision(routines), "map_flag": flag, "rooms": rooms}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
