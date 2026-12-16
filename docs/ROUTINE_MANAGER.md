# Routine manager (0.7)

## Open the interface

Install/update the integration, restart Home Assistant, then reload the browser.
Administrators get a **Roborock Routines** sidebar panel automatically. There is
no dashboard card/resource to configure. The companion still attaches to the
existing official Roborock account/device, without another login or connection.
Headless installations retain the service actions.

Use the **Routines / Backups** navigation to switch between editing and the local
snapshot library. [Local backup/restore and service examples](BACKUPS.md) describes
named snapshots, subset selection, guarded previews and recovery-job review.

The sidebar panel is for editing routines. The integration's **Configure** button
is separate: it opens the native **General settings / Vacuum maps** Options menu.
Version **0.6.2** fixes a registration error in 0.4–0.6.1 that redirected Configure
to the routine editor. Update the integration, restart HA, then reload the browser
to clear that old routing.

Select a vacuum to see searchable routine cards with enabled/disabled status and
cleaning-flow icons. Open **Edit routine**, or choose **New routine**:

1. **Cleaning** — name the routine; add whole-house, room or zone steps. Expand
   one step to edit it. Room chips select areas; arrows change room/step order.
   Friendly suction/water/mop choices use the vacuum's supported modes.
2. **Schedule** — optionally add weekly schedules using time and weekday controls.
   New schedules are disabled by default. Existing schedules are preserved unless
   edited. Advanced cron/JSON is in an expandable section.
3. **Review** — generate a server-validated preview showing the ordered cleaning
   flow, settings, schedules and expected enablement. Inspect **Technical details**
   for the exact plan, then **Confirm and apply** with a final confirmation.

The interface follows HA theme colors, card styling and spacing, with mobile
layouts, local icons, keyboard focus indicators and touch-sized controls. Leaving
an edited draft via the panel's navigation/refresh/device picker asks before
discarding it. A lost write response blocks applying again until refreshed and
reviewed; read/preview validation errors leave the draft editable.

The whole editor is enclosed in a HA-style outer card. Map drawing is under the zone step; exact millimetre entry remains available in
**Rectangle coordinates**. **Advanced maintenance & recovery jobs** is collapsed
by default and contains the experimental native task reconciliation and job audit.

The panel supports:

- Create, rename, modify, and delete app routines, retaining IDs when editing.
- Add/remove/reorder whole-house, room, and rectangular-zone steps.
- Select rooms from the current map, then reorder them with the arrow controls.
- Change fan/water/mop modes using model-specific labels exposed by the official
  status trait. Unknown codes and advanced settings remain available and preserved.
- Add/edit/remove weekly timers with time, weekdays, timezone and enablement.
  Advanced cron/unknown timer metadata remains visible in the JSON editor.
- Draw rectangles on a HA camera/image carrying `calibration_points`, or enter
  exported `[x1,y1,x2,y2]` coordinates in robot map millimetres. The picker does not
  crop/rotate the image. Use original full-image calibration, not a floorplan's
  unrelated coordinates. Drawing does not send commands.
- Inspect a preview before confirming any cloud/device mutation; inspect durable
  jobs after interrupted or failed operations.

Saving never sends a start-cleaning command. Enabled schedules may execute later.
New routines default disabled; new weekly timers default disabled. Existing timers
and unknown fields are preserved unless explicitly edited. Updating a disabled
workflow may cause Roborock to re-enable it; the panel requires explicit consent.
There is no guessed enable/disable endpoint: manage standalone enablement in the
Roborock app. Parallel/nested workflows and multi-data commands are shown read-only
rather than flattened or partially rewritten. They can still be deleted with an
explicit preview/confirmation. Per-room Customize data is preserved when geometry
is unchanged; changing its room/zone binding is rejected until supported safely.

## Persistent maps and routine icons

Under **Settings → Devices & services → Roborock Routines → Configure → Vacuum
maps**, choose the vacuum (if the account has more than one), then its map
camera/image entity. This is saved in the integration's Options **per vacuum**,
not in browser storage. Refresh the routine panel after changing it. Every zone
step uses that map automatically; there is no repeated map picker. Clearing the
entity removes only that vacuum's map selection and preserves other Options.

Choose the entity showing this vacuum's current map, with `calibration_points`
for the original full image. Unsupported calibration, missing/unavailable images
or a removed entity show a warning instead of guessing another map. Numeric
rectangle entry remains available. This preference does not switch, freeze,
restore or otherwise change the robot's map.

Routine cards and editor titles have **automatic icons**: a flow containing a
whole-house step uses a house; room-only flows use rooms; zone-only flows use a
zone; other mixed/unsupported flows use the routine mark. In an existing routine, expand
**Routine icon** to choose Automatic, Robot routine, Whole house, Rooms, Zones or
Schedule. Selecting a choice saves immediately, independently of unsaved cleaning
changes. New routines use Automatic until saved once.

Overrides are stored privately in Home Assistant by account, vacuum and routine
ID. They survive browser reloads, HA restarts, and map restores that keep the same
routine IDs. Choosing Automatic removes the override. They are **not Roborock app
icons** and are not inserted into exported cloud workflows. No undocumented cloud
icon-write endpoint is assumed. The admin-only `set_routine_icon` action is local
only, works with experimental writes disabled, and sends no robot/cloud commands.

## Write safety

Read-only is still the default. Enable **Allow experimental routine writes** in
the companion's **Options → General settings** to apply operations. The panel/WebSocket bridge and all
management actions are admin-only. Every write requires `dry_run: false`,
`confirm: true`, and the `expected_revision` returned by a fresh management read.
That revision includes the routine graph, current map flag and room table. Stale
previews/app edits are rejected. Writes recheck the account, runtime, authorization,
docked state, cleaning state, map and room table.

Recovery snapshots, pending operations and acknowledgements are written to private,
atomic HA Store files before/throughout mutations. Unknown/partial management jobs
block another mutation until an administrator reviews current state and explicitly
acknowledges the job. Acknowledgement does not retry or undo any operation.
For PUT read-back, only observed legacy aliases are accepted: `matchType: NONE`
may be omitted, a TIMER's `entityId: TIMER` may become an empty target, timer row
IDs may change, and timer JSON whitespace/key order may change. Decoded timer
settings and all other workflow fields remain strict; these are not ignored
schedule/cleaning changes. Rename-only operations do not rewrite workflows merely
to canonicalize metadata.

Cloud calls and native registrations are never automatically retried. A tool timeout
is not cancellation: refresh the panel and inspect its job before doing anything.
No credentials or raw transport/auth payloads are stored in management journals.

Creation uses the captured two-phase protocol: native task registration, then a
JSON-object workflow at `POST /v2/user/scene`. Modification uses
`PUT /user/scene/{id}/param`; renames use a Hawk-signed form `name=` at
`PUT /user/scene/{id}/name`. Deletion uses `DELETE /user/scene/{id}` and verifies
absence without deleting other cloud routines. Read-back verifies the final
workflow/name/enablement and unchanged unrelated routines. Do not mistake a
cloud acknowledgement for a completed verified operation.

## Zone fixes

### Coordinates survive edits, restart and backups

The component stores known rectangles privately, bound to exact routine/action/
zone positions **and** the acknowledged native `tid`, `zid`, and map flag. Existing
private backup geometry migrates only when those references match the current
routine; missing/changed bindings do not invent coordinates. The backup action
now includes known geometry even when `zone_ranges` is omitted. A successful
restore rebinds stored rectangles to its new task IDs.

Existing app rectangles not present in a matching backup cannot be exported
magically: their cloud references are not rectangle coordinates. Such steps show
unknown coordinates. An unchanged inventory-verified reference can be retained;
new/changed or unverified geometry requires original coordinates. Enter/import
those once through a deliberate zone edit, then subsequent backups retain them.

If old script `zone_ranges` defaults disagree with known current geometry, backup
fails before map restoration rather than silently overwriting the newer data.
Remove/update the stale override after reviewing the new geometry. Existing
explicit values that agree remain compatible.

### Avoid orphan allocation

Settings-only edits reuse the existing task only when
`get_scenes_valid_tids` verifies its ID, map flag and room/zone identities. If
inventory cannot verify it, rebuilding requires explicit `rebuild_tasks: true`;
the editor does not silently allocate duplicates. Identical geometry within one
save/restore is registered once and its validated acknowledgement reused across
steps/routines; each step retains its own cleaning settings and order. The default
transport remains Core's existing MQTT-only channel, not a new client or a
local-first write/fallback attempt.

### Explicit reconciliation

After geometry changes or deletion, **Preview task reconciliation** computes every
cloud-referenced task ID, including disabled/scheduled routines. The experimental
`reunion_scenes` request retains that complete set. Only confirmation sends it;
there is no automatic cleanup during edits, deletion, backup or restore. The
native task inventory is read back to verify retained IDs and task contents, and
cloud routines must remain unchanged.

Reconciliation blocks on unknown workflow commands, missing referenced tasks,
unsupported inventory, unresolved restore/management jobs, or an empty retained
set. This is intentionally device-wide, not limited to tasks originally created
by this companion. Inspect the retained/unreferenced IDs before confirming. No
cleanup should be attempted based on an assumed storage limit alone.

Protocol evidence is from
[the local server's inventory synchronization](https://github.com/Python-roborock/local_roborock_server/blob/main/src/roborock_local_server/bundled_backend/shared/routine_runner.py)
and its tests, using `{"data":[{"tid":"..."}, ...]}`. Cleanup behavior is **not
live-validated on every device, including the original Q Revo**, so it remains
explicit and experimental. The editor fails closed on unsupported responses.

Keep `clear_invalid_flags: false` in restore automations. An accepted empty
validity report was observed disabling an otherwise repaired routine. Management
does not use that endpoint.

## Automation/API actions

All actions return response data. Read first:

```yaml
action: roborock_routines.get_management_data
data:
  device_id: YOUR_HA_VACUUM_DEVICE_ID
response_variable: view
```

Preview creation (room IDs come from `view.rooms`; modes are native model codes):

```yaml
action: roborock_routines.save_routine
data:
  device_id: YOUR_HA_VACUUM_DEVICE_ID
  expected_revision: "{{ view.revision }}"
  name: Kitchen pass
  enabled: false
  steps:
    - kind: rooms
      rooms: [19]
      settings:
        fan_power: 102
        water_box_mode: 200
        mop_mode: 300
        repeat: 1
  dry_run: true
response_variable: preview
```

For updates, supply `routine_id` and the editable `steps` from a fresh read,
retaining `action_id` for existing steps; omit it for new steps. Omit `triggers`
to preserve timers. Set `allow_auto_enable: true` only after considering the
explicit warning for a disabled workflow. To apply a reviewed preview, keep the
same draft/revision and pass `dry_run: false, confirm: true`.

Additional actions:

- `delete_routine`: device, revision, routine ID; preview/confirm gates as above.
  Cloud deletion does not secretly clean up native tasks.
- `reconcile_saved_tasks`: device and revision; preview the retained IDs before
  opting into the experimental native reconciliation.
- `acknowledge_management_job`: device, fresh revision, job ID, and confirmation;
  records administrator review without replaying mutations.

The original export, backup and restore actions remain available. `create_routine`
is the older low-level workflow endpoint; use `save_routine`/the sidebar builder
for task registration, geometry provenance and verified CRUD.

## Verification status

The existing 0.3.3 map/routine recovery was live-tested previously. New 0.4/0.5/0.6 CRUD,
frontend, task reuse/deduplication, storage migration, and reconciliation are tested
with real HA/library classes and mocked robot/cloud boundaries plus a real
Chromium desktop/mobile panel smoke test. **No 0.4/0.5/0.6/0.7 code was deployed or live
create/edit/delete/reconcile operation performed as part of implementation.**
Installation and controlled real-device validation require separate authorization.
