import test from "node:test";
import assert from "node:assert/strict";
import { Window } from "happy-dom";
const window = new Window({ url: "http://localhost/" });
for (const key of [
  "document",
  "HTMLElement",
  "Node",
  "customElements",
  "Event",
])
  globalThis[key] = window[key];
globalThis.window = window;
const { affine, RoborockRoutinesPanel } =
  await import("../custom_components/roborock_routines/www/panel.js");
function harness(
  handler = async () => ({ dry_run: true, plan: { tasks: [] } }),
) {
  const p = new RoborockRoutinesPanel(),
    calls = [];
  p.started = true;
  p.device = "device";
  p.devices = [{ device_id: "device", name: "Test vacuum" }];
  p._hass = {
    states: {},
    config: { time_zone: "UTC" },
    callWS: async (msg) => {
      calls.push(msg);
      return handler(msg);
    },
  };
  p.model = {
    revision: "rev",
    rooms: { 1: "Kitchen", 2: "Hall" },
    routines: [],
    jobs: {},
    writes_enabled: true,
  };
  document.body.replaceChildren(p);
  return { p, calls };
}
test("map calibration exports robot coordinates and rejects degenerate transforms", () => {
  const convert = affine([
    { map: { x: 0, y: 0 }, vacuum: { x: 1000, y: 2000 } },
    { map: { x: 100, y: 0 }, vacuum: { x: 2000, y: 2000 } },
    { map: { x: 0, y: 100 }, vacuum: { x: 1000, y: 3000 } },
  ]);
  assert.deepEqual(convert(50, 40), [1500, 2400]);
  assert.equal(affine([]), null);
  assert.equal(
    affine(Array(3).fill({ map: { x: 0, y: 0 }, vacuum: { x: 1, y: 1 } })),
    null,
  );
});
test("new routine has visual controls and does not execute API writes on edit", () => {
  const { p, calls } = harness();
  p.edit(null);
  assert.match(p.shadowRoot.textContent, /Cleaning sequence/);
  assert.equal(p.draft.steps.length, 1);
  assert.equal(calls.length, 0);
  assert.equal(
    p.shadowRoot.querySelector("input[type=checkbox]").checked,
    false,
  );
});
test("preview never writes and cancel confirmation never writes", async () => {
  const { p, calls } = harness();
  p.edit(null);
  p.draft.name = "Plan";
  await p.previewAction("save");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].data.dry_run, true);
  assert.equal(calls[0].data.confirm, false);
  window.confirm = () => false;
  await p.commit();
  assert.equal(calls.length, 1);
});
test("editing the draft invalidates an existing preview", async () => {
  const { p, calls } = harness();
  p.edit(null);
  p.draft.name = "Plan";
  await p.previewAction("save");
  p.draft.name = "Changed";
  p.invalidate();
  window.confirm = () => true;
  await p.commit();
  assert.equal(calls.length, 1);
});
test("lost mutation response clears preview and cannot be blindly replayed", async () => {
  const { p, calls } = harness(async (msg) => {
    if (msg.data.dry_run === false) throw new Error("Lost response");
    return { plan: {} };
  });
  p.edit(null);
  p.draft.name = "Plan";
  await p.previewAction("save");
  window.confirm = () => true;
  await p.commit();
  assert.equal(p.preview, null);
  assert.match(p.error, /Lost response/);
  await p.commit();
  assert.equal(calls.filter((c) => c.data.dry_run === false).length, 1);
});
test("weekly timers default disabled and preserve existing workflow unless edited", () => {
  const { p } = harness();
  p.edit(null);
  assert.equal("triggers" in p.draftData(), false);
  p.addWeekly();
  const t = p.draftData().triggers[0];
  assert.equal(JSON.parse(t.param).enabled, false);
  assert.equal(JSON.parse(t.param).timeZoneId, "UTC");
  assert.ok(p.shadowRoot.querySelector("input[type=time]"));
});
test("routine names are text, not executable HTML", () => {
  const { p } = harness();
  p.model.routines = [
    {
      name: "<img src=x onerror=alert(1)>",
      enabled: true,
      steps: [],
      param: { triggers: [] },
    },
  ];
  p.render();
  assert.equal(p.shadowRoot.querySelector("img"), null);
  assert.match(p.shadowRoot.textContent, /<img src=x/);
});
test("parallel unsupported routine remains visible and read-only", () => {
  const { p, calls } = harness();
  p.edit({
    name: "Advanced",
    read_only_reason: "Unsupported nested workflow",
    param: { action: { type: "P", items: [] } },
  });
  assert.equal(p.draft, null);
  assert.match(p.shadowRoot.textContent, /Unsupported nested workflow/);
  assert.equal(calls.length, 0);
});

test("model mode labels are shown and unknown existing codes stay selectable", () => {
  const { p } = harness();
  p.model.mode_options = { fan_power: { 102: "balanced", 104: "max" } };
  p.edit(null);
  p.draft.steps[0].settings.fan_power = 1999;
  p.render();
  assert.match(p.shadowRoot.textContent, /balanced/);
  assert.match(p.shadowRoot.textContent, /Existing code 1999/);
});

test("custom sidebar icon is registered locally and scales to HA icon viewBox", async () => {
  const icons = window.customIcons["roborock-routines"];
  assert.ok(icons);
  const icon = await icons.getIcon("routines");
  assert.equal(icon.viewBox, "0 0 24 24");
  assert.match(icon.path, /^M/);
  assert.equal(await icons.getIcon("unknown"), undefined);
  assert.deepEqual(await icons.getIconList(), [{ name: "routines" }]);
});

test("guided navigation preserves draft, separates schedules and requires a preview", () => {
  const { p, calls } = harness();
  p.edit(null);
  const click = (label) =>
    p.shadowRoot.querySelector(`button[aria-label="${label}"]`).click();
  assert.equal(p.shadowRoot.querySelector("input[type=time]"), null);
  p.draft.name = "Evening";
  click("Next: Schedule");
  assert.equal(p.stage, "schedule");
  assert.match(
    p.shadowRoot.querySelector("main").textContent,
    /No weekly schedules/,
  );
  assert.equal(p.draft.name, "Evening");
  click("3. Review");
  assert.equal(p.stage, "review");
  assert.equal(
    p.shadowRoot.querySelector('button[aria-label="Confirm and apply"]'),
    null,
  );
  assert.equal(calls.length, 0);
  assert.equal(
    p.shadowRoot
      .querySelector('[aria-current="step"]')
      .getAttribute("aria-label"),
    "3. Review",
  );
});

test("overview has searchable routine cards and collapsed maintenance", () => {
  const { p, calls } = harness();
  p.model.routines = ["Kitchen", "Hall"].map((name, id) => ({
    id,
    name,
    enabled: id === 0,
    steps: [],
    param: { triggers: [] },
  }));
  p.render();
  assert.equal(p.shadowRoot.querySelectorAll(".routine-card").length, 2);
  const search = p.shadowRoot.querySelector('input[type="search"]');
  search.value = "kit";
  search.dispatchEvent(new Event("input"));
  assert.equal(p.shadowRoot.querySelectorAll(".routine-card").length, 1);
  assert.match(
    p.shadowRoot.querySelector(".routine-card").textContent,
    /Kitchen/,
  );
  assert.equal(p.shadowRoot.querySelector(".maintenance").open, false);
  assert.equal(calls.length, 0);
});

test("cancelled discard keeps the draft and device unchanged", () => {
  const { p, calls } = harness();
  p.edit(null);
  assert.equal(p.dirty(), false);
  p.draft.name = "Unsaved";
  window.confirm = () => false;
  p.closeEditor();
  p.edit({ id: 3, name: "Another", steps: [], param: { triggers: [] } });
  assert.equal(p.draft.name, "Unsaved");
  const select = p.shadowRoot.querySelector(".toolbar select");
  select.value = "other-device";
  select.dispatchEvent(new Event("change"));
  assert.equal(p.device, "device");
  assert.equal(calls.length, 0);
  window.confirm = () => true;
  p.closeEditor();
  assert.equal(p.draft, null);
});

test("preview validation error does not lock editing or mark write uncertainty", async () => {
  const { p } = harness(async () => {
    throw new Error("Choose a room");
  });
  p.edit(null);
  await p.previewAction("save");
  assert.match(p.error, /Choose a room/);
  assert.equal(p.model.writes_uncertain, undefined);
  assert.ok(p.draft);
});

test("lost write response prevents a new preview from being committed until refreshed", async () => {
  const { p, calls } = harness(async (msg) => {
    if (msg.data.dry_run === false) throw new Error("timeout");
    return { plan: {} };
  });
  p.edit(null);
  p.draft.name = "Clean";
  await p.previewAction("save");
  window.confirm = () => true;
  await p.commit();
  assert.equal(p.model.writes_uncertain, true);
  await p.previewAction("save");
  assert.equal(
    p.shadowRoot.querySelector('button[aria-label="Confirm and apply"]')
      .disabled,
    true,
  );
  await p.commit();
  assert.equal(calls.filter((c) => c.data.dry_run === false).length, 1);
});

test("refresh clears a previously selected read-only workflow", async () => {
  const { p } = harness(async () => ({
    revision: "new",
    rooms: {},
    routines: [],
    jobs: {},
    writes_enabled: false,
  }));
  p.edit({
    id: 1,
    name: "Advanced",
    read_only_reason: "Unsupported",
    param: {},
  });
  await p.load();
  assert.equal(p.readonly, null);
  assert.equal(p.original, null);
  assert.equal(p.draft, null);
});

test("review shows modes, schedules, enablement, and collapsed exact server plan", async () => {
  const { p } = harness(async () => ({
    plan: { tasks: [], reused_tasks: [{ tid: 1 }], expected_enabled: false },
  }));
  p.model.mode_options = { fan_power: { 102: "balanced" } };
  p.edit(null);
  p.draft.name = "Test";
  p.addWeekly();
  await p.previewAction("save");
  const review = p.shadowRoot.querySelector(".review");
  assert.match(review.textContent, /Suction: balanced/);
  assert.match(review.textContent, /Disabled · 10:00 · Mon, Wed, Fri · UTC/);
  assert.match(review.textContent, /After saving: disabled/);
  assert.equal(review.querySelector("details").open, false);
});

test("area choices and room/step ordering keep IDs and invalidate preview", () => {
  const { p } = harness();
  p.edit(null);
  p.shadowRoot
    .querySelector('.area-choices button[aria-label="Rooms"]')
    .click();
  assert.equal(p.draft.steps[0].kind, "rooms");
  p.draft.steps[0].rooms = [1, 2];
  p.draft.steps[0].action_id = 99;
  p.render();
  p.preview = {};
  p.shadowRoot.querySelector('button[aria-label="Move Hall earlier"]').click();
  assert.deepEqual(p.draft.steps[0].rooms, [2, 1]);
  assert.equal(p.draft.steps[0].action_id, 99);
  assert.equal(p.preview, null);
  p.draft.steps.push(p.newStep());
  p.render();
  const move = [...p.shadowRoot.querySelectorAll("button")].find(
    (b) => b.getAttribute("aria-label") === "Move step down",
  );
  move.click();
  assert.equal(p.draft.steps[1].action_id, 99);
  assert.equal(p.openStep, 1);
});

test("invalid advanced schedule structure never breaks rendering or adding timers", () => {
  const { p } = harness();
  p.edit(null);
  p.stage = "schedule";
  for (const text of ["{}", "null", "[null]", "invalid"]) {
    p.scheduleText = text;
    assert.doesNotThrow(() => p.render());
  }
  p.scheduleText = "{}";
  assert.doesNotThrow(() => p.addWeekly());
  assert.match(p.error, /Fix the timer JSON/);
});

test("unresolved recovery jobs are prominent and block another write", async () => {
  const { p, calls } = harness();
  p.model.jobs = {
    job: {
      action: "save",
      status: "partial_or_unknown_do_not_retry",
      job_id: "job",
    },
  };
  p.edit(null);
  await p.previewAction("save");
  assert.equal(p.shadowRoot.querySelector(".maintenance").open, true);
  assert.match(
    p.shadowRoot.querySelector("main").textContent,
    /recovery job needs attention/,
  );
  assert.equal(
    p.shadowRoot.querySelector('button[aria-label="Confirm and apply"]')
      .disabled,
    true,
  );
  window.confirm = () => true;
  await p.commit();
  assert.equal(calls.filter((c) => c.data.dry_run === false).length, 0);
});

test("automatic routine icons follow areas and saved overrides win", () => {
  const { p } = harness();
  const routine = { id: 11, steps: [{ kind: "zones" }] };
  assert.equal(p.routineIcon(routine), "zones");
  routine.steps.push({ kind: "whole_house" });
  assert.equal(p.routineIcon(routine), "whole_house");
  routine.steps = [{ kind: "rooms" }];
  assert.equal(p.routineIcon(routine), "rooms");
  routine.steps = [{ kind: "rooms" }, { kind: "zones" }];
  assert.equal(p.routineIcon(routine), "routines");
  p.model.routine_icons = { 11: "calendar" };
  assert.equal(p.routineIcon(routine), "calendar");
  assert.equal(p.routineIcon(routine, "auto"), "routines");
});

test("configured map is used without a per-editor map selector", () => {
  const { p } = harness();
  p.model.map_entity_id = "image.configured";
  p._hass.states = {
    "image.configured": {
      state: "idle",
      attributes: {
        friendly_name: "Saved floor map",
        entity_picture: "/api/image/test",
        calibration_points: [],
      },
    },
  };
  const picker = p.mapPicker({ zones: [] });
  assert.equal(picker.querySelector("select"), null);
  assert.match(picker.textContent, /Saved floor map/);
  assert.equal(
    picker.querySelector("a").getAttribute("href"),
    "/config/integrations/integration/roborock_routines",
  );
});

test("missing map doesn't silently choose another vacuum map", () => {
  const { p } = harness();
  p._hass.states = {
    "image.other": { attributes: { entity_picture: "/api/other" } },
  };
  const picker = p.mapPicker({ zones: [] });
  assert.match(picker.textContent, /Choose a map once in integration Options/);
  assert.equal(picker.querySelector("canvas"), null);
  assert.equal(picker.querySelector("img"), null);
});

test("icon save stays local and doesn't change the cleaning draft or preview", async () => {
  const { p, calls } = harness(async () => ({
    routine_icons: { 7: "calendar" },
    local_only: true,
  }));
  p.edit({
    id: 7,
    name: "Rooms",
    enabled: true,
    steps: [p.newStep()],
    param: { triggers: [] },
  });
  p.draft.name = "Unsaved new name";
  const before = p.draftData();
  p.preview = { action: "save", data: before, result: { plan: {} } };
  const preview = p.preview;
  await p.saveIcon("calendar");
  assert.equal(calls[0].action, "set_icon");
  assert.deepEqual(calls[0].data, {
    device_id: "device",
    routine_id: 7,
    icon: "calendar",
  });
  assert.deepEqual(p.draftData(), before);
  assert.equal(p.preview, preview);
  assert.equal(p.model.routine_icons[7], "calendar");
  assert.equal(p.model.writes_uncertain, undefined);
  assert.ok(p.shadowRoot.querySelector(".editor"));
});

test("failed local icon save doesn't claim cloud write uncertainty", async () => {
  const { p } = harness(async () => {
    throw new Error("Icon storage unavailable");
  });
  p.model.routine_icons = { 7: "rooms" };
  p.edit({
    id: 7,
    name: "Rooms",
    enabled: true,
    steps: [p.newStep()],
    param: { triggers: [] },
  });
  await p.saveIcon("calendar");
  assert.equal(p.model.routine_icons[7], "rooms");
  assert.equal(p.model.writes_uncertain, undefined);
  assert.match(p.error, /Icon storage unavailable/);
});

test("configured but non-invertible or unavailable map never opens a broken canvas", () => {
  const { p } = harness();
  p.model.map_entity_id = "image.configured";
  const state = {
    state: "idle",
    attributes: {
      entity_picture: "/api/map",
      calibration_points: [
        { map: { x: 0, y: 0 }, vacuum: { x: 0, y: 0 } },
        { map: { x: 10, y: 0 }, vacuum: { x: 10, y: 0 } },
        { map: { x: 0, y: 10 }, vacuum: { x: 20, y: 0 } },
      ],
    },
  };
  p._hass.states = { "image.configured": state };
  assert.equal(p.mapPicker({ zones: [] }).querySelector("canvas"), null);
  state.state = "unavailable";
  assert.match(
    p.mapPicker({ zones: [] }).textContent,
    /configured map is unavailable/,
  );
});

test("form controls have stable accessible labels independent of selected option", () => {
  const { p } = harness();
  p.edit({
    id: 7,
    name: "Rooms",
    enabled: true,
    steps: [p.newStep()],
    param: { triggers: [] },
  });
  assert.equal(
    p.shadowRoot
      .querySelector(".icon-settings select")
      .getAttribute("aria-label"),
    "Icon",
  );
});
