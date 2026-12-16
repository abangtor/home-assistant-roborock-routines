# Roborock Routines for Home Assistant

A **balcony on the official Roborock integration**, read-only by default: see the complete
configuration of your Roborock app routines without replacing Core, logging in
again, or starting a cleaning job.

## What it adds

- A **Routine configurations** sensor on each supported **existing vacuum
  device**. Its state is the number of routines; its `routines` attribute contains
  their decoded workflows.
- A response-returning **`roborock_routines.get_routines`** action for exporting
  or inspecting those workflows in automations, scripts, or Developer Tools.
- Hourly cloud refreshes, plus explicit refresh requests (debounced for 60 seconds).
- Multiple official Roborock accounts, with one companion entry per account.

The official integration and its existing routine buttons remain untouched.
There are **no execute, delete, backup, or restore actions** and no automatic map
repair. Version 0.2 adds optional, experimental **creation** and **validity-report**
writes, disabled by default. This is not a cleaning sequence runner.

## Why a companion is necessary

`python-roborock` already requests:

```text
GET /user/scene/device/{device_id}
```

The raw response can include each routine's `param` JSON workflow. The library's
`HomeDataScene` model keeps only `id` and `name`, dropping those extra fields.
This companion uses the same library's authenticated request builder but keeps
and decodes the raw response instead.

Both JSON layers are decoded: the routine's `param`, then each command item's
`param`. Fields such as `fan_power`, `water_box_mode`, `mop_mode`, `repeat`,
`segs`, `map_flag`, cleaning-order options, and docking options remain intact.
Unknown fields and action order are preserved. Numeric modes are **not guessed**
or translated: their meaning can depend on model and firmware.

A list-only response is marked `configuration_available: false`. Malformed
workflow JSON fails the refresh rather than silently omitting a cleaning stage.

## Requirements and compatibility

- **Home Assistant 2026.12 or newer**, with the official Roborock integration
  already configured and loaded.
- A V1 Roborock vacuum whose Core coordinator provides the routines trait, such
  as the original Q Revo. Non-vacuum appliances and unsupported protocols are
  deliberately skipped.
- Internet access to Roborock's regional cloud API.

The raw endpoint, Core runtime discovery, and the private
`RoborockApiClient._rriot_request` method are compatibility dependencies. Their
usage is isolated in `api.py` / `coordinator.py`; no vendor or Core code is
monkey-patched, replaced, or pinned by the integration. A breaking change should
fail unavailable, not fall back to device commands.

The reference library version is **python-roborock 7.26.1**. CI targets HA
2026.12.2 on Python 3.14. Local baseline tests also run against real HA 2025.12.5
classes plus the reference library; that mixed test environment is not a claim
of support for HA 2025.12 installations. Installation on a
real HA instance and retrieval from a real account still require a live smoke
test; automated tests use mocked network responses, not your credentials.

## Install with HACS

1. Open **HACS → menu → Custom repositories**.
2. Add `https://github.com/abangtor/home-assistant-roborock-routines` as an
   **Integration** repository.
3. Install **Roborock Routines** and restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration → Roborock Routines**.
5. Select the existing official Roborock account to attach to.
6. Open the vacuum's existing device page and find **Routine configurations**.

Manual installation: copy `custom_components/roborock_routines` into your HA
`config/custom_components/` directory, restart, then add the integration.

No account email, password, token, or copied session is stored in the companion
config entry. It stores only the selected official config-entry ID. Every GET
reads the official entry's current authentication data and uses HA's shared HTTP
session; it does not open another MQTT connection or perform a separate login.
If authentication expires, reauthenticate the **official Roborock integration**.

## Read or export the routines

In **Developer Tools → Actions** (called **Tools** in newer HA versions), select
**Roborock Routines: Get routine configurations** and choose the vacuum device.

```yaml
action: roborock_routines.get_routines
data:
  device_id: YOUR_EXISTING_HA_VACUUM_DEVICE_ID
  refresh: true
response_variable: exported_routines
```

In a script, `exported_routines.routines` is the list of decoded routines.
`device_id` is the **HA device registry ID**, not a vacuum entity ID or a vendor
DUID. The UI action provides a device picker.

`refresh: false` (default) returns the last successful cached result without a
cloud call. `refresh: true` requests a refresh: within the 60-second debounce
window it may return cached data and schedule the refresh for later. Failed
refreshes make the sensor unavailable and cause the action to report an error;
stale data is not returned as a successful result. Source-account unloading is
also reflected as unavailable; loading it again reloads the companion.

An illustrative response (not a real account export):

```json
{
  "device_id": "your-ha-device-id",
  "routines": [
    {
      "id": 123,
      "name": "Kitchen",
      "configuration_available": true,
      "param": {
        "action": {
          "type": "S",
          "items": [
            {
              "type": "CMD",
              "param": {
                "method": "do_scenes_segments",
                "params": {"data": [{"segs": [{"sid": 19}], "repeat": 2}]}
              }
            }
          ]
        }
      }
    }
  ]
}
```

The sensor exposes the same list in its `routines` attribute. The large workflow
attribute is excluded from Recorder history by default, but remains visible to
clients authorized to read HA entity states. Treat exported files as private:
they can reveal device identifiers, room IDs, names, and cleaning habits.
The companion does not log raw cloud payloads or credentials.

## Room mappings and map restoration

These are **the original app configurations**, including the IDs referenced by
the app. This integration does not rewrite room IDs after a restore, repair
invalid app routines, or run commands from a workflow. Validity-report writes only
change reported metadata; they are not a map or routine repair mechanism. Use your own current
room-name-to-ID mapping when translating an export into HA-managed cleaning
sequences. The original action order is preserved, but the API's internal
workflow flags are not a documented execution contract.

New vacuum added to an existing account? Reload this companion after the
vacuum appears in the official integration. Renamed/removed routines are
reflected on the next successful refresh without creating orphan routine
entities. Uninstalling the companion leaves the official integration intact.

## Development

```sh
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-test.txt
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/pytest -q
```

Tests cover nested workflows, malformed responses, unknown fields, signed
GET-only requests using the real library, cloud/auth failures, config-flow
selection, duplicate accounts, source lifecycle, device identifiers, and the
response action. Cloud and source integration boundaries are mocked.

## References

- [python-roborock scenes API](https://github.com/Python-roborock/python-roborock/blob/v7.26.1/roborock/web_api/scenes.py)
- [Full workflow fixture (`HOME_DATA_SCENES_RAW`)](https://github.com/Python-roborock/python-roborock/blob/v7.26.1/tests/mock_data.py)
- [Library model and unknown-field filtering](https://github.com/Python-roborock/python-roborock/blob/v7.26.1/roborock/data/containers.py)

## Additional actions (0.2)

All actions return response data. Use `response_variable` in scripts. The existing
`get_routines` action and device-linked sensors are unchanged.

| Action | Purpose | Cloud endpoint |
| --- | --- | --- |
| `roborock_routines.get_home_routines` | Decode all routines in the authenticated home | `GET /user/scene/home/{home_id}` |
| `roborock_routines.get_routine_order` | App display order grouped by device | `GET /user/scene/order?homeId=...` |
| `roborock_routines.create_routine` | Preview/create a new disabled workflow | `POST /v2/user/scene` |
| `roborock_routines.report_routine_validity` | Preview/report `extra.invalidActions` | `PUT /user/scene/validity` |

Both home reads take only `device_id` (an existing HA vacuum device). The companion
resolves the home via the official account's `get_home_data_v3` call; no user-supplied
home ID or arbitrary endpoint is accepted. Home inventory can contain routines
for **other devices in the same home**. Display order is not cleaning-step order.
Validity metadata remains available in each exported routine's original `extra`
field (possibly itself a JSON string).

### Experimental writes: safeguards and limitations

These are reverse-engineered cloud interfaces. The local app-compatible server
implements creation, but **creation's real-cloud contract has not been verified
on this account**. A contributor replayed a validity report successfully to the
real cloud, but **cloud persistence was not verified**. Automated tests verify
our payloads, signing and gates with mocked responses, not cloud behaviour.

1. Export your existing routines and save the response privately before writing.
2. Use a disposable test routine. Both write actions require an **HA administrator**
   for user-originated calls (HA's standard admin-service rules still allow
   automations with no user context).
3. Run a preview with the default `dry_run: true`; no writes occur, but fresh cloud
   reads are used to check membership and duplicate names. Save the preview,
   including `previous_routine` for a validity report.
4. To permit a real write, open **Settings → Devices & services → Roborock Routines
   → Configure/Options → Allow experimental routine writes**. It is off for every
   entry until enabled. No reinstall or entry recreation is needed.
5. An actual mutation additionally requires **both** `dry_run: false` and
   `confirm: true` on that invocation. Confirmation is an explicit service field,
   not a browser popup. No writes run at startup, on polling, or when enabling Options.
6. A success response means **accepted**, not repaired, persisted, or executed.
   Responses include `persistence_verified: false`. Read back in the app/export.

Writes are serialized per account and are **never automatically retried**.
A timeout or unreadable response can mean the write succeeded: inspect the app
before retrying, especially creation, which could otherwise duplicate a routine.
Creation checks fresh names on the selected vacuum but is not a cloud-side
idempotency guarantee. There is no ETag/atomic conflict protection; the app could
change a routine between a preflight read and a write. Post-write reads are not
chained automatically, so a subsequent read failure cannot obscure write acceptance.
Existing sensors refresh on their normal schedule or a requested refresh.
Core may need its Roborock integration reloaded to discover a newly created
routine as a start button; the companion never triggers that reload itself.

No local export file is written automatically. Preview/response snapshots are
not durable backups: save them yourself before confirmation. This integration
intentionally has no delete/undo endpoint; creation must be undone in the Roborock
app. Previous validity flags can be resubmitted, but clearing flags cannot fix
invalid room/map/task references and the app may report them invalid again.

### Preview creating a routine

Supply the **decoded `param` object** from an export as `workflow`, not the entire
routine record. Nested command parameters are re-encoded to the API's JSON-string
format. Only `do_scenes_app_start`, `do_scenes_segments`, and `do_scenes_zones`
commands inside sequential/parallel action groups are accepted. Cross-device
steps and automatic triggers are rejected. Missing command `entityId` is filled
with the selected vacuum's DUID. The request always uses `enabled: false`; check
its actual state in the app before enabling it there.

```yaml
action: roborock_routines.create_routine
data:
  device_id: YOUR_HA_VACUUM_DEVICE_ID
  name: Disposable test routine
  workflow: "{{ exported_routines.routines[0].param }}"
  dry_run: true
response_variable: creation_preview
```

Room IDs are **not automatically remapped**. Use your existing room-name mapping
to prepare the workflow before previewing/submitting it.

### Preview clearing a validity report

```yaml
action: roborock_routines.report_routine_validity
data:
  device_id: YOUR_HA_VACUUM_DEVICE_ID
  routine_id: 123
  invalid_action_ids: []
  dry_run: true
response_variable: validity_preview
```

To report invalid steps rather than clear them, supply their **action IDs**, not
room IDs or list positions. Unknown/duplicate action IDs and routines not found
in a fresh read of the selected vacuum are rejected. Other `extra` fields are
preserved, and the write does not include action commands or workflow parameters.

Endpoint evidence:
- [Validity reports and real-cloud replay limits](https://github.com/Python-roborock/local_roborock_server/pull/154)
- [App-compatible creation handler](https://github.com/Python-roborock/local_roborock_server/blob/main/src/roborock_local_server/bundled_backend/https_server/routes/v2/user/scene.py)
- [Home inventory and order routes](https://github.com/Python-roborock/local_roborock_server/tree/main/src/roborock_local_server/bundled_backend/https_server/routes/user/scene)

MIT licensed. Not affiliated with Roborock or the Home Assistant project.
