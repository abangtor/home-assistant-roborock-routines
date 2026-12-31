# Local routine backups and guarded restore

## Interface

Open **Roborock Routines → Backups** in the sidebar. Choose the vacuum, optionally
name the snapshot, and select **Back up now**. Snapshots are private files on the
**Home Assistant host**, not in browser storage or this GitHub repository. They
survive browser reloads and HA restarts. Protect these files with HA's own backups;
this feature is not a backup of HA itself.

Select a snapshot, choose all or a subset of its routines, then **Preview restore**.
The preview lists planned saved-task registrations and all blockers. **Confirm
restore** requires a second confirmation, experimental routine writes enabled,
a docked vacuum with cleaning complete, matching map, and a fresh state revision.
Restoring never switches/restores the robot's map and never starts cleaning.
Enabled routines/schedules may execute later.

A snapshot contains decoded workflows, settings, schedules, original room names,
map ID, intended enablement and known zone geometry. Unknown native zone rectangles
are **not guessed**. Enter confirmed mappings/coordinates under the advanced
restore section when the preview requires them. It contains no copied login data.
Local HA routine-icon preferences and the configured map-image entity are separate
settings and are not overwritten by workflow restoration.

## Important restore limits

This reuses the tested existing-ID recovery engine; it is **not an import into
another account/robot** or a delete-and-recreate operation. Missing/renamed routine
IDs, changed schedules, unsupported Customize data, map mismatch, or missing
geometry block restoration before writes. Names and live schedules are not silently
overwritten. Whole-house/room/zone workflow settings are restored on supported
existing routines. The source backup's intended enablement is checked on read-back;
Roborock's workflow update may re-enable a previously disabled routine.

Restoring may allocate native saved-task slots. It does not secretly clean up
old tasks. Before any restore writes, a private **Before routine restore** safety
snapshot and durable job/checkpoints are saved. Failures are not transactional:
some native/cloud operations may already have succeeded. Never blindly retry.

Use **Refresh backups → Restore recovery jobs** after a disconnect or timeout.
Review the job and current robot/cloud state before explicitly acknowledging an
unresolved job. Acknowledgement records review only; it does not retry, resume,
undo or clean anything. Unresolved jobs block all new restores (UI and automation service calls) and routine
management writes. A named, inventory-verified resume is the only restore exception. Local history and job review remain available while the
source Roborock integration is unavailable (the companion must remain loaded).

No automatic backup schedule, retention limit or automatic deletion is introduced.
Existing unnamed version-1 snapshots remain in the same store and are listed with
a timestamp and their original IDs; there is no second backup format.

## Service calls / HA actions

All actions below are **admin-only** and return response data. Local backup/list
and acknowledgement do not need experimental cloud writes enabled. Use the HA
vacuum device ID (not the Roborock serial or a vacuum entity ID).

### Back up now

```yaml
action: roborock_routines.backup_routines
data:
  device_id: YOUR_VACUUM_DEVICE_ID
  name: Before changing routines   # optional, max 120 characters
response_variable: local_backup
```

The ID is returned in `local_backup.backup.backup_id`. Optional `zone_ranges`
uses `routine_id:action_id:data_index:zone_index` keys and original
`[x1,y1,x2,y2]` map-millimetre rectangles. Known geometry is included automatically;
conflicting/stale overrides are rejected.

### List backups and recovery jobs

```yaml
action: roborock_routines.get_routine_backups
data:
  device_id: YOUR_VACUUM_DEVICE_ID
response_variable: local_archive
```

Returns `backups` (IDs, names, timestamps, routine IDs/names/count and map ID) and
`jobs`. Supplying `backup_id` returns that complete snapshot under `backup`.

### Preview a restore

Obtain a fresh `revision` with `roborock_routines.get_management_data`, then:

```yaml
action: roborock_routines.restore_routines
data:
  device_id: YOUR_VACUUM_DEVICE_ID
  backup_id: COPY_THE_LOCAL_BACKUP_ID
  expected_revision: COPY_THE_FRESH_REVISION
  # routine_ids: [123, 456]    # optional; omit to plan all backed-up routines
  dry_run: true
  confirm: false
  clear_invalid_flags: false
response_variable: restore_preview
```

Review `restore_preview.plan.ready`, `plan.blockers` and the full plan. The response
also includes `current_revision`. No cloud/device writes occur in a preview.
If the routines, map or room table change, refresh and preview again.

### Apply the reviewed restore

Only after the plan is ready and you have reviewed it, call the **same action**
with the same backup/subset/mappings, the preview's `current_revision` as
`expected_revision`, and `dry_run: false`, `confirm: true`. Keep
`clear_invalid_flags: false`: the optional Roborock validity-report endpoint can
change enablement and is not part of the safe automatic recovery path.

Legacy automation/script calls may continue to omit `expected_revision`, but as of
0.7.2 unresolved-job guards apply to **all** callers. New UI callers always supply
the revision for the additional stale-preview check. Existing write/dock/map/
geometry/schedule/read-back guards still apply to every restore. There is no
automatic retry in either path.

### Record manual review of an unresolved restore

```yaml
action: roborock_routines.acknowledge_restore_job
data:
  device_id: YOUR_VACUUM_DEVICE_ID
  job_id: COPY_THE_REVIEWED_RESTORE_JOB_ID
  confirm: true
```

The original failure/pending details are retained with `previous_status`; only the
review status/timestamp changes. Verified or unknown job IDs cannot be acknowledged.

## Delete a local backup (0.7.1)

Select a snapshot and choose **Delete backup**, then confirm its permanent deletion.
This deletes only that snapshot; it does not remove app routines, change the map,
erase job history, or acknowledge failed jobs. There is no undo in this interface.

Snapshots referenced as a source or safety backup by unresolved jobs are protected
on both the server and UI. Inspect and explicitly acknowledge those jobs first.
A later successful restore does not automatically review earlier failures. The
warning describes saved checkpoints, not necessarily currently running operations.
Do not rerun a restore just to clear the warning.

Admin service call (also works with experimental cloud writes off and the official
source unloaded, provided the companion remains loaded):

```yaml
action: roborock_routines.delete_routine_backup
data:
  device_id: YOUR_VACUUM_DEVICE_ID
  backup_id: COPY_THE_BACKUP_ID_TO_DELETE
  confirm: true
```

Confirmation defaults false. An unknown ID or an unresolved-job reference is
rejected; all other snapshots and job records are preserved.

## Verification

The original recovery path was live-tested on the owner's Q Revo in 0.3.3. The
0.7 backup-library UI, naming, revision and review additions are tested with HA
classes and mocked robot/cloud boundaries, plus Chromium desktop/mobile previews.
No live backup/restore, deployment or cleaning is performed as part of this build.


## Lost room-task acknowledgements (0.7.3; reconnect window fixed in 0.7.4)

Restore and editor saves send each native registration once. After an explicit
room-task timeout they save a checkpoint, then try up to four read-only task
inventory requests. A unique match for the current map and exact ordered rooms
can be adopted and normal cloud read-back verification continues. Pending and
completed checkpoints include `timeout_reconciliation` with read count and
`write_retried: false` so the evidence survives an interruption.

Missing/ambiguous matches and unavailable inventory still stop safely. Unknown
zone writes cannot be inferred from IDs; they remain blocked. No automatic reload,
map restore, cleaning, mutation retry or acknowledgement of failed jobs is added.
The transport's original timeout is unchanged. Each inventory read has a
15-second deadline; the pauses before reads 2, 3 and 4 are 2, 15 and 15 seconds.
This gives the library's observed 10-second MQTT reconnect backoff time to finish,
including when other successful traffic delays its health-manager restart until
the third inventory read. It does not add its own session restart or change
the shared library's connection behavior.

The previous 2- and 5-second pauses could exhaust reconciliation during that
reconnect delay. A controlled Q Revo observation confirmed local status requests
still worked while MQTT stopped answering: the library restarted MQTT, but the
last inventory read ran five seconds later and failed because the client was
still disconnected. After reconnect, inventory was readable again. The missing
room task still needed explicitly approved recovery; waiting cannot create a
task that never registered.

The 0.7.4 timing change is covered by synthetic-clock and restore/editor journal
regressions, not yet deployed/live-tested. A slower reconnect, unreadable
inventory or a genuinely absent task still leaves the job unresolved. No claim
is made that this fixes the underlying intermittent MQTT loss.

## Resume an interrupted restore (0.7.2)

Do **not** reset the map again or acknowledge a timed-out write just to get past
its guard. First inspect the job from `get_routine_backups`. A stopped partial job
can be explicitly resumed against the same source backup:

```yaml
action: roborock_routines.restore_routines
data:
  device_id: YOUR_VACUUM_DEVICE_ID
  backup_id: ORIGINAL_SOURCE_BACKUP_ID
  resume_job_id: STOPPED_PARTIAL_JOB_ID
  dry_run: true
  confirm: false
  clear_invalid_flags: false
  return_failure_details: true
response_variable: recovery_preview
```

Supply the original confirmed `zone_ranges` / `room_mapping` if needed. Resume
uses the job's original routine selection, so omit `routine_ids`. Review
`plan.ready`, `plan.blockers` and `plan.resume`: the latter identifies already
verified routine IDs to skip and task acknowledgements to reuse. Preview writes
nothing to the cloud, robot or local journal.

Only after inspection, call again with `dry_run: false`, `confirm: true`, and the
preview's `current_revision` as `expected_revision`. The planner reads the current
robot inventory again; it does not blindly trust the preview. It requires unchanged
map/room context, supported checkpoints and unchanged routine settings. A lost
room-task acknowledgement is recoverable only if exactly one inventory record
matches the ordered rooms and map. Missing/ambiguous records block without retry.
An unacknowledged **zone** registration cannot be recovered from zone IDs alone;
its geometry must never be guessed. Acknowledged zone references require the
saved request and matching task/zone IDs still present in inventory.

The same job ID and recovery snapshot are retained, with durable resume-attempt
history. Completed routines are read-verified and skipped, confirmed tasks are
reused, and only unfinished operations are executed. Afterward every target
workflow and enablement state is checked again. No map commands, routine execution,
automatic retries, slot cleanup, or validity-flag resets are introduced.

`return_failure_details: true` is optional and backward-compatible: partial
execution errors return `workflow_verified: false` and `job` with its safe failure
and pending-operation details. It does **not** mean success; consumers must inspect
`workflow_verified`. The default remains a service exception plus a durable job.
This field lets scripts report the actual checkpoint instead of an empty `{}`
when `continue_on_error` suppresses the exception.


### Live verification

Version 0.7.2 was live-tested on an original Q Revo using the official integration
and its existing MQTT channel. An interrupted job had two verified zone workflows
and a room registration whose acknowledgement timed out. The later inventory read
confirmed that room task existed. Resume reused those references, skipped the two
verified routines and the unchanged whole-house-only routine, updated the pending
room workflow, and repaired the remaining room workflows. Identical Entrance room
geometry was registered once and shared by its three cleaning stages.

The same job finished as `workflow_restore_verified` with no pending operation.
Independent cloud/inventory reads verified all six workflows, settings, step order,
schedules, enabled states, and absence of invalid-action flags. A fresh local
backup included both known zone rectangles and passed a read-only restore preview.
No additional map restore, cleaning execution, native-task cleanup or validity
report was performed during this recovery. This verifies this interrupted-job path
on one model/account; it does not guarantee transport reliability or other firmware.
