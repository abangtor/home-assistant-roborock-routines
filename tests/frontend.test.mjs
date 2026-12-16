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
  assert.match(p.shadowRoot.textContent, /Weekly schedules/);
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
  assert.match(p.shadowRoot.textContent, /balanced \(102\)/);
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
