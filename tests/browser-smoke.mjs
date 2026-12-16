import { chromium } from "playwright";
import { createServer } from "node:http";
import { readFile, mkdir, readdir, access } from "node:fs/promises";
import { join } from "node:path";
import assert from "node:assert/strict";
const source = await readFile(
  new URL(
    "../custom_components/roborock_routines/www/panel.js",
    import.meta.url,
  ),
  "utf8",
);
const iconSource = await readFile(
  new URL(
    "../custom_components/roborock_routines/www/icons.js",
    import.meta.url,
  ),
  "utf8",
);
const html = `<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0;--primary-color:#00796b;--primary-text-color:#202020;--primary-background-color:#f5f7f8;--card-background-color:#fff;--divider-color:#d9dfe2;--secondary-text-color:#616161;--secondary-background-color:#e8f1f1;font-family:Arial}</style></head><body><script type="module">
import '/panel.js';
const routine={id:101,name:'Quick kitchen clean',enabled:true,extra:null,param:{triggers:[]},steps:[{action_id:1,kind:'zones',zones:[[1000,1000,2000,2000]],settings:{fan_power:102,water_box_mode:200,mop_mode:300,mop_template_id:300,repeat:1}}]};
const model={map_entity_id:'image.mock',routine_icons:{},revision:'example-revision',rooms:{1:'Kitchen',2:'Hall'},routines:[routine,{...routine,id:102,name:'Full house',steps:[routine.steps[0],{kind:'whole_house',settings:{fan_power:102,water_box_mode:200,mop_mode:300,repeat:1}}]},{...routine,id:103,name:'Evening rooms',enabled:false,steps:[{kind:'rooms',rooms:[1,2],settings:{fan_power:102,repeat:1}}]}],mode_options:{fan_power:{101:'quiet',102:'balanced',104:'max'},water_box_mode:{200:'off',201:'low',202:'medium'},mop_mode:{300:'standard',301:'deep'}},writes_enabled:true,jobs:{}};
const library={backups:[{backup_id:'saved-local',name:'Before changes',created_at:'2026-12-16T10:00:00Z',routine_ids:[101,102,103],routine_names:['Quick kitchen clean','Full house','Evening rooms'],routine_count:3,map_flag:0}],jobs:{}};
window.calls=[];const p=document.createElement('roborock-routines-panel');p.started=true;p.device='mock-device';p.devices=[{device_id:'mock-device',name:'Test robot'}];p._hass={states:{'image.mock':{attributes:{entity_picture:'/api/map',friendly_name:'Calibrated map',calibration_points:[{map:{x:0,y:0},vacuum:{x:1000,y:1000}},{map:{x:400,y:0},vacuum:{x:5000,y:1000}},{map:{x:0,y:300},vacuum:{x:1000,y:4000}}]}}},config:{time_zone:'UTC'},callWS:async m=>{window.calls.push(m);if(m.action==='list')return model;if(m.action==='backups')return structuredClone(library);if(m.action==='backup'){library.backups.push({backup_id:'new-local',name:m.data.name,created_at:'2026-12-16T12:00:00Z',routine_ids:[101,102,103],routine_names:['Quick kitchen clean','Full house','Evening rooms'],routine_count:3,map_flag:0});return{backup:{backup_id:'new-local'}};}if(m.action==='delete_backup'){library.backups=library.backups.filter(b=>b.backup_id!==m.data.backup_id);return{deleted_backup_id:m.data.backup_id};}if(m.action==='restore'){if(m.data.dry_run===false)throw new Error('No real restores in smoke tests');return{dry_run:true,current_revision:model.revision,plan:{ready:true,blockers:[],routines:model.routines.filter(r=>m.data.routine_ids.includes(r.id)).map(r=>({name:r.name,tasks:[]}))}};}if(m.action==='set_icon'){if(m.data.icon==='auto')delete model.routine_icons[m.data.routine_id];else model.routine_icons[m.data.routine_id]=m.data.icon;return{routine_icons:{...model.routine_icons},local_only:true};}return{dry_run:true,plan:{name:m.data.name,expected_enabled:true,tasks:[],reused_tasks:[{tid:'existing',action_id:1}]}};}};p.model=model;document.body.append(p);window.panel=p;
</script></body></html>`;
const svg =
  '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"><rect width="400" height="300" fill="#f3f8f8"/><path d="M20 20H380V280H20ZM200 20V180H380M20 180H200" fill="none" stroke="#546e7a" stroke-width="8"/><text x="70" y="100" font-size="18">Kitchen</text><text x="250" y="100" font-size="18">Hall</text></svg>';
const server = createServer((req, res) => {
  const pathname = new URL(req.url, "http://localhost").pathname;
  res.setHeader(
    "Content-Type",
    ["/panel.js", "/icons.js"].includes(pathname)
      ? "text/javascript"
      : pathname === "/api/map"
        ? "image/svg+xml"
        : "text/html",
  );
  res.end(
    pathname === "/icons.js"
      ? iconSource
      : pathname === "/panel.js"
        ? source
        : pathname === "/api/map"
          ? svg
          : html,
  );
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
let browser;
try {
  const cache = join(process.env.HOME, ".cache/ms-playwright");
  const candidates = (await readdir(cache))
    .filter((n) => /^chromium-\d+$/.test(n))
    .sort((a, b) => Number(b.split("-")[1]) - Number(a.split("-")[1]));
  let executablePath;
  for (const candidate of candidates) {
    for (const path of ["chrome-linux64/chrome", "chrome-linux/chrome"]) {
      try {
        await access(join(cache, candidate, path));
        executablePath = join(cache, candidate, path);
        break;
      } catch {}
    }
    if (executablePath) break;
  }
  browser = await chromium.launch({
    headless: true,
    executablePath,
    args: ["--no-sandbox"],
  });
  const page = await browser.newPage({
      viewport: { width: 1440, height: 1100 },
    }),
    errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(`http://127.0.0.1:${server.address().port}`);
  await page.getByRole("heading", { name: "Your routines" }).waitFor();
  // Guard the actual rendered glyph against merged shapes at HA icon sizes.
  const components = await page.evaluate(async () => {
    const result = [];
    for (const size of [24, 32, 48]) {
      const svg = window.panel.icon("routines");
      svg.setAttribute("xmlns", "http://www.w3.org/2000/svg");
      svg.setAttribute("width", size);
      svg.setAttribute("height", size);
      svg.setAttribute("fill", "black");
      const image = new Image();
      image.src =
        "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg.outerHTML);
      await image.decode();
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = size;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(image, 0, 0);
      const pixels = ctx.getImageData(0, 0, size, size).data;
      const visited = new Set();
      let count = 0;
      for (let i = 0; i < size * size; i++) {
        if (pixels[i * 4 + 3] < 128 || visited.has(i)) continue;
        count++;
        const stack = [i];
        visited.add(i);
        while (stack.length) {
          const at = stack.pop(),
            x = at % size,
            y = Math.floor(at / size);
          for (let dy = -1; dy <= 1; dy++)
            for (let dx = -1; dx <= 1; dx++) {
              const nx = x + dx,
                ny = y + dy,
                next = ny * size + nx;
              if (
                nx >= 0 &&
                nx < size &&
                ny >= 0 &&
                ny < size &&
                pixels[next * 4 + 3] >= 128 &&
                !visited.has(next)
              ) {
                visited.add(next);
                stack.push(next);
              }
            }
        }
      }
      result.push(count);
    }
    return result;
  });
  assert.deepEqual(
    components,
    [3, 3, 3],
    "Shell, lidar and brush must stay separate",
  );
  await mkdir("/tmp/roborock-routines-ui", { recursive: true });
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: "/tmp/roborock-routines-ui/overview-desktop.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: "/tmp/roborock-routines-ui/overview-mobile.png",
    fullPage: true,
  });
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    ),
    false,
  );
  await page.setViewportSize({ width: 1440, height: 1100 });
  await page
    .getByRole("button", { name: "Edit routine", exact: true })
    .first()
    .click();
  const editorStyle = await page.locator(".editor").evaluate((element) => {
    const style = getComputedStyle(element);
    return {
      border: style.borderTopWidth,
      style: style.borderTopStyle,
      background: style.backgroundColor,
    };
  });
  assert.equal(editorStyle.border, "1px");
  assert.equal(editorStyle.style, "solid");
  assert.notEqual(editorStyle.background, "rgba(0, 0, 0, 0)");
  await page.locator(".icon-settings > summary").click();
  await page.getByLabel("Icon", { exact: true }).selectOption("calendar");
  await page.waitForFunction(
    () => window.panel.model.routine_icons[101] === "calendar",
  );
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await page.locator('.routine-card [data-icon="calendar"]').waitFor();
  await page
    .getByRole("button", { name: "Edit routine", exact: true })
    .first()
    .click();
  await page.getByText("Draw zones on a map", { exact: true }).click();
  await page.waitForFunction(() => {
    const c = document
      .querySelector("roborock-routines-panel")
      .shadowRoot.querySelector("canvas");
    return c && c.width === 400;
  });
  const canvas = page.locator("roborock-routines-panel canvas");
  await canvas.scrollIntoViewIfNeeded();
  const box = await canvas.boundingBox();
  await page.mouse.move(box.x + box.width * 0.4, box.y + box.height * 0.4);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.7, box.y + box.height * 0.7);
  await page.mouse.up();
  const zones = await page.evaluate(() => window.panel.draft.steps[0].zones);
  assert.equal(zones.length, 2);
  assert.ok(zones[1].every(Number.isFinite));
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: "/tmp/roborock-routines-ui/editor-desktop.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: "/tmp/roborock-routines-ui/editor-mobile.png",
    fullPage: false,
  });
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    ),
    false,
  );
  await page
    .getByRole("button", { name: "Next: Schedule", exact: true })
    .click();
  await page.getByRole("button", { name: "Add schedule", exact: true }).click();
  await page.locator('input[type="time"]').fill("09:30");
  await page.locator('input[type="time"]').press("Tab");
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: "/tmp/roborock-routines-ui/schedule-mobile.png",
    fullPage: true,
  });
  await page
    .getByRole("button", { name: "Review changes", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Confirm and apply", exact: true })
    .waitFor();
  assert.equal(
    await page.evaluate(
      () => window.calls.filter((c) => c.data.dry_run === false).length,
    ),
    0,
  );
  await page.setViewportSize({ width: 1440, height: 1100 });
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: "/tmp/roborock-routines-ui/desktop.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: "/tmp/roborock-routines-ui/mobile.png",
    fullPage: true,
  });
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    ),
    false,
  );
  await page.evaluate(() => {
    document.body.style.setProperty("--primary-background-color", "#11151a");
    document.body.style.setProperty("--card-background-color", "#1c232b");
    document.body.style.setProperty("--primary-text-color", "#e5e9ee");
    document.body.style.setProperty("--secondary-text-color", "#aab4bd");
    document.body.style.setProperty("--divider-color", "#36424c");
    document.body.style.setProperty("--secondary-background-color", "#27343e");
    document.body.style.setProperty("--primary-color", "#4db6d9");
  });
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: "/tmp/roborock-routines-ui/review-dark-mobile.png",
    fullPage: false,
  });
  await page
    .getByRole("button", { name: "Cancel preview", exact: true })
    .click();
  page.once("dialog", (d) => d.dismiss());
  await page.getByRole("button", { name: "All routines", exact: true }).click();
  assert.equal(await page.locator('input[type="search"]').count(), 0);
  assert.equal(
    await page.evaluate(
      () => window.calls.filter((c) => c.data.dry_run === false).length,
    ),
    0,
  );
  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Backups", exact: true }).click();
  await page
    .getByRole("heading", { name: "Routine backups", exact: true })
    .waitFor();
  await page
    .getByLabel("Backup name (optional)", { exact: true })
    .fill("Before map restore");
  await page.getByRole("button", { name: "Back up now", exact: true }).click();
  await page
    .getByText("Backup saved locally in Home Assistant.", { exact: false })
    .waitFor();
  await page
    .getByRole("button", { name: "Preview restore", exact: true })
    .click();
  await page
    .getByRole("heading", { name: "Review routine restore", exact: true })
    .waitFor();
  await page.evaluate(() => {
    for (const name of [
      "--primary-background-color",
      "--card-background-color",
      "--primary-text-color",
      "--secondary-text-color",
      "--divider-color",
      "--secondary-background-color",
      "--primary-color",
    ])
      document.body.style.removeProperty(name);
    window.scrollTo(0, 0);
  });
  await page.setViewportSize({ width: 1440, height: 1100 });
  await page.screenshot({
    path: "/tmp/roborock-routines-ui/backups-desktop.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({
    path: "/tmp/roborock-routines-ui/backups-mobile.png",
    fullPage: true,
  });
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    ),
    false,
  );
  assert.equal(
    await page.evaluate(
      () => window.calls.filter((c) => c.data.dry_run === false).length,
    ),
    0,
  );
  assert.ok(
    await page.evaluate(() => window.calls.some((c) => c.action === "backup")),
  );
  assert.ok(
    await page.evaluate(() =>
      window.calls.some(
        (c) => c.action === "restore" && c.data.dry_run === true,
      ),
    ),
  );
  page.once("dialog", (d) => d.dismiss());
  await page
    .getByRole("button", { name: "Delete backup", exact: true })
    .click();
  assert.ok(
    await page.evaluate(() =>
      window.panel.backupLibrary.backups.some(
        (b) => b.backup_id === "new-local",
      ),
    ),
  );
  page.once("dialog", (d) => d.accept());
  await page
    .getByRole("button", { name: "Delete backup", exact: true })
    .click();
  await page.getByText("Local backup deleted.", { exact: false }).waitFor();
  assert.equal(
    await page.evaluate(() =>
      window.panel.backupLibrary.backups.some(
        (b) => b.backup_id === "new-local",
      ),
    ),
    false,
  );
  assert.equal(await page.evaluate(() => window.panel.backupPreview), null);
  assert.equal(
    await page.evaluate(
      () => window.calls.filter((c) => c.data.dry_run === false).length,
    ),
    0,
  );
  assert.deepEqual(errors, []);
  console.log(
    "Browser smoke passed: configured map, framed editor, icon persistence, zone drawing, preview only, desktop/mobile layout; screenshots /tmp/roborock-routines-ui",
  );
} finally {
  if (browser) await browser.close();
  server.close();
}
