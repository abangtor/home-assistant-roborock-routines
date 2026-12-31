<img src="custom_components/roborock_routines/brand/icon.svg" alt="Roborock Routines icon" width="96" align="right">

# Roborock Routines for Home Assistant

A **balcony on the official Roborock integration**, read-only by default: see the complete
configuration of your Roborock app routines without replacing Core, logging in
again, or starting a cleaning job.

## Routine management (0.7)

An admin-only **Roborock Routines** sidebar panel now supports creating, editing,
renaming and deleting app routines, ordered room/zone/whole-house steps, model-aware
mode choices, weekly schedules, calibrated map drawing, and preview/confirmation.
Version 0.5 adds searchable routine cards, local action icons and a HA-themed
**Cleaning → Schedule → Review** flow, with expandable advanced controls,
room-order arrows, readable previews and unsaved-change protection.
Version 0.6 adds a full editor frame, a persistent map per vacuum in integration
Options, and automatic or locally saved routine icons (without cloud writes).
Version 0.6.2 fixes Configure opening the editor: it now opens the native settings
menu, while routine editing stays in the sidebar.
Zone geometry is stored durably, settings-only edits reuse verified task references,
and identical geometry is registered once per operation. Experimental native-task
reconciliation is a separate, explicitly confirmed maintenance action.

See the [routine manager guide](docs/ROUTINE_MANAGER.md) for installation, API
examples, supported workflow shapes, zone migration and safety/validation limits.
No new HA deployment or live routine mutation was performed while building 0.4/0.5/0.6/0.7.

## Local backups and restore (0.7)

The sidebar now has a **Backups** screen: create named local snapshots, browse
existing backups, select routines and review a guarded restore. The same actions
are available as `roborock_routines.backup_routines`, `get_routine_backups` and
`restore_routines`; existing automation calls and backup IDs remain compatible.
`acknowledge_restore_job` records explicit review after an interrupted restore.
Version 0.7.1 adds confirmed **Delete backup** / `delete_routine_backup`, protecting
snapshots referenced by unresolved jobs and preserving recovery-job history.
Version 0.7.2 adds explicit inventory-verified interrupted-restore resume, structured
failure responses, and unresolved-job protection for automation calls too.
Version 0.7.3 handles lost room-task acknowledgements with bounded read-only
inventory reconciliation in both restore and editor saves. No write is resent.
Version 0.7.4 extends that read window through the library's MQTT reconnect
backoff; missing or ambiguous tasks still stop safely.

See [local backups and service-call examples](docs/BACKUPS.md). Restore repairs
**existing IDs**; it does not recreate deleted routines, overwrite changed schedules,
restore the vacuum map, or start cleaning. Version 0.7.2 interrupted-job resume was
live-verified on an original Q Revo; see the backup guide for the tested path and limits.

## What it adds

- A **Routine configurations** sensor on each supported **existing vacuum
  device**. Its state is the number of routines; its `routines` attribute contains
  their decoded workflows.
- A response-returning **`roborock_routines.get_routines`** action for exporting
  or inspecting those workflows in automations, scripts, or Developer Tools.
- Hourly cloud refreshes, plus explicit refresh requests (debounced for 60 seconds).
- Multiple official Roborock accounts, with one companion entry per account.

The official integration and its existing routine buttons remain untouched.
There are **no execute-cleaning, map-backup, or map-restore actions**, and no
cleaning-sequence runner. Version 0.2 adds experimental creation/validity writes;
version 0.3 adds local routine backups and a guarded two-phase routine restore.
Version 0.4 adds the admin sidebar manager and guarded CRUD/zone lifecycle actions.
Version 0.5 refines the manager UI; the guarded write APIs stay unchanged.
All cloud/device writes remain disabled by default.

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

<!-- ha-marketplace:exclude-start -->
## Install from Marketplace

Requires **HA 2026.12+**. Marketplace is built in; do not install HACS.

1. Open **Settings → Marketplace → menu → Custom repositories**.
2. Add `https://github.com/abangtor/home-assistant-roborock-routines` as an
   **Integration** repository.
3. Install **Roborock Routines**. Restart if requested (required for updates).
4. Go to **Settings → Devices & services → Add integration → Roborock Routines**.
5. Select the existing official Roborock account to attach to.
6. Open the vacuum's existing device page and find **Routine configurations**.

Manual installation: copy `custom_components/roborock_routines` into your HA
`config/custom_components/` directory, restart, then add the integration.

<!-- ha-marketplace:exclude-end -->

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

The read actions return **the original app configurations**, including the IDs
referenced by the app; reading does not remap or repair them. Validity-report
writes only change reported metadata and are not themselves a repair mechanism.
Version 0.3 adds a separate, explicit two-phase restore action that can recreate
saved task references and map saved room names to current IDs. See its safeguards
and geometry requirements below. Your own room-name-to-ID mapping can also be
supplied, or reused when translating exports into HA-managed cleaning sequences. The original action order is preserved, but the API's internal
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

For the v0.2 create/report actions, no local export file is written automatically. Preview/response snapshots are
not durable backups: save them yourself before confirmation. This integration
intentionally has no delete endpoint; creation must be undone in the Roborock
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

## Routine backup and restore (0.3)

Three additional **admin-only** response actions:

- **`roborock_routines.backup_routines`**: fresh cloud workflow snapshot plus
  current map flag, named-room table, and any supplied `zone_ranges`. Writes only
  private local HA storage, not robot tasks or cloud routines. Returns the full
  `backup` including its generated `backup_id`.
- **`roborock_routines.get_routine_backups`**: list local backup IDs and restore-job
  checkpoints. Supply `backup_id` to retrieve a complete snapshot for export.
- **`roborock_routines.restore_routines`**: preview/restore a specified snapshot
  **into the existing routine IDs**. Does not create replacements or start cleaning.

### Why restoring the cloud JSON alone is insufficient

A room/zone step refers to a `tid` stored on the robot. After a map restore, that
saved task can be missing even if its cloud definition and room IDs still exist.
The app's captured two-phase protocol is:

1. Register each room task with **`set_scenes_segments`**, or zone task with
   **`set_scenes_zones`**. These are saved-task registration commands, **not** the
   `do_scenes_*` commands that execute cleaning.
   Since 0.3.3 these use the official entry's already-connected MQTT-only RPC
   channel, like the captured app protocol, rather than the adaptive local-first
   command trait. This avoids local timeout/fallback attempts for these writes.
   No new connection is opened and normal vacuum controls are unchanged. The
   private `PropertiesApi._mqtt_rpc_channel` compatibility dependency is checked
   before any write; a missing channel blocks instead of falling back.
2. Validate the returned `tid`, map flag and room/zone IDs. Substitute only these
   references into the saved workflow, keeping its settings and group order.
3. **`PUT /user/scene/{id}/param`** updates the existing cloud workflow. Read it
   back and compare the decoded workflow and routine enablement.

Whole-house `do_scenes_app_start` steps need no saved task registration. A **Full**
routine that does **zone → whole-house cleaning** stays in that exact order; its
whole-house command and settings are not replaced with room cleaning.
Since 0.3.3 an already-matching, unflagged whole-house-only routine is verified
without rewriting it, avoiding unnecessary timer/legacy metadata normalization
by the cloud. Different workflows still require normal verified restoration.

**Evidence and limits:** [captured app protocol](https://github.com/DonSidro/LocalRock/issues/144)
was demonstrated on an a294 vacuum. Version 0.3.3 was also live-tested on an
original Q Revo: a separately requested map restore, a one-minute wait, eight
acknowledged saved-task registrations, and verification of six routines. Cleaning
settings and action order matched the clean backup after substituting acknowledged
task references and allowing cloud-managed timer IDs. This is not validation on
every model or firmware.
An unsupported response fails closed. A successful restore response verifies the
cloud workflow, **not** a cleaning run. No cleaning test runs automatically.

### Missing zones and invalid-source snapshots

Cloud routine exports normally contain only `tid` / `zid`, **not the rectangular
coordinates**. Supply the original rectangles once when backing up or restoring:

- `zone_ranges` is an object whose keys are
  **`routine_id:action_id:data_index:zone_index`**. Both indices are zero-based.
- Each value is **`[x1, y1, x2, y2]` in map millimetres**, with increasing finite
  coordinates. Use the original map coordinate frame; coordinates are never
  invented or transformed. Matching map flags alone cannot prove that a remapped
  floor has the same coordinate frame.
- A snapshot stores supplied rectangles so future restores can reuse them.
- Missing geometry blocks the **entire selected restore before any task write**,
  not just the affected zone step. You can explicitly select only known-good room
  routines with `routine_ids`, but Full is never silently reduced to whole-house
  cleaning by dropping its zone step.

Healthy snapshots map room IDs through **exact, unique saved room names**. Missing
or ambiguous names fail closed. An optional `room_mapping` object maps old segment
IDs (string keys) to current numeric IDs, so you can pass the result of your
existing HA/Jinja mapping rather than replacing that logic. If a snapshot was
captured with an invalid room-action report, restore requires an explicit mapping
for that action instead of assuming its current room names were historically correct.
Per-room/zone **Customize** payloads (`new_segments` / `new_zones`) are deliberately
blocked until their remapping contract is verified.

### Example flow

Back up **before** restoring/changing the map, while the routine references are
still healthy. Save the returned backup ID and export the snapshot privately.
Zone routines need original rectangle data as described above.

```yaml
action: roborock_routines.backup_routines
data:
  device_id: YOUR_HA_VACUUM_DEVICE_ID
response_variable: saved_routines
```

After a separately managed map restore, preview the routine restore:

```yaml
action: roborock_routines.restore_routines
data:
  device_id: YOUR_HA_VACUUM_DEVICE_ID
  backup_id: "{{ saved_routines.backup.backup_id }}"
  dry_run: true
response_variable: restore_preview
```

The preview returns `plan.ready`, detailed `plan.blockers`, native task-registration
requests and proposed workflows. It uses fresh status, room mapping and cloud
reads, but performs **no task or cloud writes**. A snapshot taken after references
are already invalid is still useful for recovery, but cannot recreate missing
zone geometry or prove the original room-name assignment.

After checking a **ready** preview, an actual restore requires the existing
**Allow experimental routine writes** option and **both** `dry_run: false` and
`confirm: true`. The selected map must match the backup and Morvin must be docked
with cleaning complete. These are rechecked during the restore. Maps are never
switched, backed up, or restored by this integration.

Routine IDs, names, settings, step order, and timer definitions are preserved.
Version 0.3.2 ignores only cloud-reassigned positive numeric `TIMER` row IDs
when comparing schedules and workflow read-back. Timer order, parameters,
enablement, targets, and unknown fields still compare exactly, as do all cleaning
actions and saved-task references. This does not ignore actual schedule changes.
A live timer configuration that differs from the backup blocks restoration;
disabled timers are not overwritten with enabled backup timers. There is no
explicit enable request. Read-back must match the **source backup's intended
enablement**, not the transient disabled state after a map restore. Roborock has
been observed automatically re-enabling a repaired workflow and clearing its
invalid-action metadata on a successful workflow PUT. Version 0.3.1 accepts this
when the clean source backup was enabled; a disabled backup becoming enabled
still stops the job. No enable/disable endpoint is guessed.

Keep `clear_invalid_flags: false`. Live testing showed that an accepted empty
client-validity report could leave a repaired routine **disabled**, even with
`invalidActions: []`. Workflow PUTs already cleared invalid metadata and restored
the intended enablement in the successful test. The optional reporting endpoint
is experimental, is not a repair shortcut, and should not be used in an automatic
map-recovery sequence. A response acknowledging a report does not verify its
subsequent enablement effects.

### Partial failures and local recovery

Before any actual restore write, a durable recovery snapshot of the current
cloud definitions is saved through HA's **Store** API with private file
permissions and atomic writes. Every pending operation and acknowledgement is
checkpointed. Backups are not automatically overwritten/pruned; they belong to
this companion config entry and contain private device/room/routine data, **not**
credentials. They are not encrypted by this component. Include them in your HA
backup, and export important snapshots before removing/recreating the companion.

Inspect `get_routine_backups` after an interrupted job. Version 0.3.1 records a
safe `failure` summary (phase, exception type, controlled validation reason, and
numeric native error code when available), plus the shape of an unsupported
native acknowledgement. Arbitrary transport/auth payloads are not retained in
these diagnostics. A native-task timeout or
cloud timeout can mean the operation succeeded. The companion does **not** retry
or automatically replay/rollback mutations; the underlying official device
transport remains responsible for its own delivery behaviour. Some task
registrations may remain on the robot after a partial failure. There is no
verified cleanup command, so the integration does not guess one.

From 0.7.4, a recognized **room-task registration timeout** first saves a pending
reconciliation checkpoint and makes at most four read-only inventory requests
(with 2-, 15- and 15-second pauses after the first attempt). The later pauses
allow the library's observed 10-second MQTT reconnect backoff to finish, even
when its health manager restarts on the third inventory read. Each inventory
request retains its 15-second deadline. Only a unique task matching
the current map and exact ordered room IDs can be adopted, using the same proof
as explicit resume. The checkpoint records `timeout_reconciliation` and
`write_retried: false`. Successful acknowledgement handling is unchanged.
Duplicate matches, missing tasks, unreadable inventory or changed map/room/runtime
context leave the job blocked; no automatic integration reload or write retry is
performed. Zone timeouts still require manual review because zone IDs do not
prove rectangle geometry. Cloud-write timeouts are not retried either.
This is recovery from a lost acknowledgement, not a claimed fix to the underlying
network/firmware connection. A service can run longer while checking inventory;
inspect its durable job if your client disconnects, instead of calling it again.
The extended window does not force a reconnect or resend the registration.
If MQTT remains unavailable or the task genuinely does not exist after reconnect,
the job remains unresolved. Longer reconnect delays can still exceed this bounded
window. The 0.7.4 timing change is regression-tested, not yet deployed/live-tested.

Repeated standalone registration tests eventually received native `-10007`
(`invalid status`) while docked. A subsequent map restore reset the observed zone
IDs and the complete restore succeeded. Do not infer an exact storage limit or
send undocumented cleanup commands from this observation. Avoid repeatedly
re-registering tasks merely to test availability.

A client/MCP timeout does not mean the HA service stopped. Read the saved job
before any retry; a complete restore can take longer than the tool's timeout.

A recovery snapshot is **not a transactional undo**: restoring old definitions
cannot magically recover previously missing native tasks or zone coordinates.
Re-read the app and inspect saved checkpoints before any manual retry. There is
no automatic post-cleaning or map-restore automation included in this release.

MIT licensed. Not affiliated with Roborock or the Home Assistant project.

## Marketplace and legacy HACS

See [Marketplace compatibility](docs/MARKETPLACE.md) for store migration,
update behavior, and publishing references.
