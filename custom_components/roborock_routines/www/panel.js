import { ROUTINE_ICON_PATH } from "./icons.js";

/* Local-only HA admin panel. No CDN, eval, remote scripts or credential copies. */
const clone = (value) => JSON.parse(JSON.stringify(value));
export function affine(points) {
  if (!Array.isArray(points) || points.length < 3) return null;
  const p = points.slice(0, 3);
  if (
    p.some(
      (v) =>
        !v?.map ||
        !v?.vacuum ||
        ![v.map.x, v.map.y, v.vacuum.x, v.vacuum.y].every(Number.isFinite),
    )
  )
    return null;
  const [a, b, c] = p,
    det =
      (b.map.x - a.map.x) * (c.map.y - a.map.y) -
      (c.map.x - a.map.x) * (b.map.y - a.map.y);
  if (Math.abs(det) < 1e-9) return null;
  return (x, y) => {
    const u =
      ((x - a.map.x) * (c.map.y - a.map.y) -
        (c.map.x - a.map.x) * (y - a.map.y)) /
      det;
    const v =
      ((b.map.x - a.map.x) * (y - a.map.y) -
        (x - a.map.x) * (b.map.y - a.map.y)) /
      det;
    return [
      Math.round(
        a.vacuum.x +
          u * (b.vacuum.x - a.vacuum.x) +
          v * (c.vacuum.x - a.vacuum.x),
      ),
      Math.round(
        a.vacuum.y +
          u * (b.vacuum.y - a.vacuum.y) +
          v * (c.vacuum.y - a.vacuum.y),
      ),
    ];
  };
}

export class RoborockRoutinesPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.devices = [];
    this.model = null;
    this.draft = null;
    this.busy = false;
    this.error = "";
    this.preview = null;
    this.selectedMap = "";
  }
  set hass(value) {
    this._hass = value;
    if (!this.started && this.isConnected) {
      this.started = true;
      this.loadDevices();
    }
  }
  connectedCallback() {
    if (this._hass && !this.started) {
      this.started = true;
      this.loadDevices();
    }
    this.render();
  }
  async api(action, data = {}) {
    return this._hass.callWS({
      type: "roborock_routines/manager",
      action,
      data,
    });
  }
  async work(fn) {
    if (this.busy) return;
    this.busy = true;
    this.error = "";
    this.render();
    try {
      await fn();
    } catch (e) {
      this.error = e.message || String(e);
      if (this.model) this.model.writes_uncertain = true;
    } finally {
      this.busy = false;
      this.render();
    }
  }
  async loadDevices() {
    await this.work(async () => {
      this.devices = (await this.api("devices")).devices;
      if (this.devices.length) {
        this.device = this.devices[0].device_id;
        await this.load();
      }
    });
  }
  async load() {
    this.model = await this.api("list", { device_id: this.device });
    this.preview = null;
    this.draft = null;
  }
  edit(r) {
    this.error = "";
    this.preview = null;
    this.original = r ? clone(r) : null;
    if (r?.read_only_reason) {
      this.draft = null;
      this.readonly = r;
      this.render();
      return;
    }
    this.readonly = null;
    this.draft = r
      ? {
          routine_id: r.id,
          name: r.name,
          steps: clone(r.steps),
          enabled: r.enabled,
          allow_auto_enable: false,
        }
      : {
          name: "",
          steps: [this.newStep()],
          enabled: false,
          allow_auto_enable: false,
        };
    this.scheduleText = JSON.stringify(r?.param?.triggers || [], null, 2);
    this.scheduleDirty = false;
    this.render();
  }
  newStep() {
    return {
      kind: "whole_house",
      settings: {
        fan_power: 102,
        water_box_mode: 200,
        mop_mode: 300,
        mop_template_id: 300,
        repeat: 1,
      },
    };
  }
  el(tag, props = {}, children = []) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (k === "text") e.textContent = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (k === "class") e.className = v;
      else if (k === "dataset") Object.assign(e.dataset, v);
      else if (k === "disabled" || k === "checked" || k === "value") e[k] = v;
      else e.setAttribute(k, v);
    }
    for (const c of [children].flat()) {
      if (c != null)
        e.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return e;
  }
  button(text, fn, disabled = false, kind = "") {
    return this.el("button", {
      text,
      onclick: fn,
      disabled: this.busy || disabled,
      class: kind,
    });
  }
  field(label, input) {
    return this.el("label", { class: "field" }, [
      this.el("span", { text: label }),
      input,
    ]);
  }
  input(value, change, type = "text") {
    return this.el("input", {
      type,
      value: value ?? "",
      disabled: this.busy,
      onchange: (e) => change(e.target.value),
    });
  }
  select(value, options, change) {
    return this.el(
      "select",
      { value, disabled: this.busy, onchange: (e) => change(e.target.value) },
      options.map(([v, l]) =>
        this.el(
          "option",
          {
            value: v,
            ...(String(v) === String(value) ? { selected: "" } : {}),
          },
          l,
        ),
      ),
    );
  }
  invalidate() {
    const hadPreview = Boolean(this.preview);
    this.preview = null;
    if (hadPreview) this.render();
  }
  draftData() {
    const d = clone(this.draft);
    if (this.scheduleDirty) d.triggers = JSON.parse(this.scheduleText);
    return {
      device_id: this.device,
      expected_revision: this.model.revision,
      ...d,
    };
  }
  async previewAction(action) {
    await this.work(async () => {
      const data =
        action === "save"
          ? this.draftData()
          : {
              device_id: this.device,
              expected_revision: this.model.revision,
              ...(action === "delete"
                ? { routine_id: this.draft?.routine_id ?? this.readonly?.id }
                : {}),
            };
      const result = await this.api(action, {
        ...data,
        dry_run: true,
        confirm: false,
      });
      this.preview = { action, data, result };
    });
  }
  async commit() {
    const preview = this.preview;
    if (!preview || !this.model?.writes_enabled) return;
    if (
      !window.confirm(
        preview.action === "delete"
          ? "Permanently delete this Roborock app routine? A recovery snapshot will be retained."
          : preview.action === "reconcile"
            ? "Reconcile the robot’s saved tasks? Unreferenced native tasks can be removed. Review retained IDs first."
            : "Apply this exact preview to Roborock? This does not start cleaning.",
      )
    )
      return;
    // Clear preview before the write: a lost answer never produces a Retry button.
    this.preview = null;
    await this.work(async () => {
      const result = await this.api(preview.action, {
        ...preview.data,
        dry_run: false,
        confirm: true,
      });
      this.lastResult = result;
      await this.load();
    });
  }
  addWeekly() {
    if (!this.draft) return;
    let timers;
    try {
      timers = JSON.parse(this.scheduleText);
    } catch {
      this.error = "Fix the timer JSON before adding a weekly schedule";
      this.render();
      return;
    }
    const cron = "0 10 * * 1,3,5";
    timers.push({
      type: "TIMER",
      entityId: "",
      param: JSON.stringify({
        cron,
        type: "NORMAL",
        enabled: false,
        repeated: true,
        timeZoneId: this._hass.config.time_zone,
      }),
    });
    this.scheduleText = JSON.stringify(timers, null, 2);
    this.scheduleDirty = true;
    this.invalidate();
    this.render();
  }
  scheduleCards() {
    const wrap = this.el("section", { class: "box" }, [
      this.el("h3", { text: "Weekly schedules" }),
    ]);
    let timers;
    try {
      timers = JSON.parse(this.scheduleText);
    } catch {
      wrap.append(
        this.el("p", {
          class: "notice",
          text: "Timer JSON is invalid; use the advanced editor below.",
        }),
      );
      return wrap;
    }
    const update = (i, change) => {
      const list = JSON.parse(this.scheduleText),
        timer = list[i];
      const value =
        typeof timer.param === "string" ? JSON.parse(timer.param) : timer.param;
      change(value, timer);
      timer.param = JSON.stringify(value);
      this.scheduleText = JSON.stringify(list, null, 2);
      this.scheduleDirty = true;
      this.invalidate();
      this.render();
    };
    timers.forEach((timer, i) => {
      let value;
      try {
        value =
          typeof timer.param === "string"
            ? JSON.parse(timer.param)
            : timer.param;
      } catch {
        return;
      }
      const fields = String(value?.cron || "").split(/\s+/),
        simple =
          fields.length === 5 &&
          /^\d+$/.test(fields[0]) &&
          /^\d+$/.test(fields[1]) &&
          fields[2] === "*" &&
          fields[3] === "*" &&
          /^(?:\*|[0-7](?:,[0-7])*)$/.test(fields[4]);
      const box = this.el("section", { class: "step" }, [
        this.el("h4", { text: `Timer ${i + 1}` }),
      ]);
      if (simple) {
        box.append(
          this.el("label", {}, [
            this.el("input", {
              type: "checkbox",
              checked: value.enabled,
              disabled: this.busy,
              onchange: (e) => update(i, (v) => (v.enabled = e.target.checked)),
            }),
            " Enabled",
          ]),
        );
        const time = `${fields[1].padStart(2, "0")}:${fields[0].padStart(2, "0")}`;
        box.append(
          this.field(
            "Time",
            this.input(
              time,
              (v) => {
                if (!/^\d\d:\d\d$/.test(v)) return;
                const [h, m] = v.split(":").map(Number);
                update(i, (t) => (t.cron = `${m} ${h} * * ${fields[4]}`));
              },
              "time",
            ),
          ),
        );
        const days =
            fields[4] === "*"
              ? [0, 1, 2, 3, 4, 5, 6]
              : fields[4].split(",").map((x) => Number(x) % 7),
          row = this.el("div", { class: "rooms" });
        ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].forEach((day, n) =>
          row.append(
            this.el("label", {}, [
              this.el("input", {
                type: "checkbox",
                checked: days.includes(n),
                disabled: this.busy,
                onchange: (e) => {
                  const selected = e.target.checked
                    ? [...days, n]
                    : days.filter((x) => x !== n);
                  if (!selected.length) {
                    this.error = "Select at least one weekday";
                    this.render();
                    return;
                  }
                  update(
                    i,
                    (t) =>
                      (t.cron = `${fields[0]} ${fields[1]} * * ${selected.sort().join(",")}`),
                  );
                },
              }),
              day,
            ]),
          ),
        );
        box.append(
          row,
          this.field(
            "IANA timezone",
            this.input(value.timeZoneId, (v) =>
              update(i, (t) => (t.timeZoneId = v)),
            ),
          ),
        );
      } else
        box.append(
          this.el("p", {
            text: "This timer uses an advanced cron format. It is preserved; edit its JSON below if needed.",
          }),
        );
      box.append(
        this.button("Remove timer", () => {
          timers.splice(i, 1);
          this.scheduleText = JSON.stringify(timers, null, 2);
          this.scheduleDirty = true;
          this.invalidate();
          this.render();
        }),
      );
      wrap.append(box);
    });
    wrap.append(
      this.button("＋ Add disabled weekly timer", () => this.addWeekly()),
    );
    return wrap;
  }
  stepCard(step, index) {
    const change = () => {
      this.invalidate();
      this.render();
    };
    const card = this.el("section", { class: "step" }, [
      this.el("div", { class: "row" }, [
        this.el("h3", { text: `Step ${index + 1}` }),
        this.button(
          "↑",
          () => {
            [this.draft.steps[index - 1], this.draft.steps[index]] = [
              step,
              this.draft.steps[index - 1],
            ];
            change();
          },
          index === 0,
        ),
        this.button(
          "↓",
          () => {
            [this.draft.steps[index + 1], this.draft.steps[index]] = [
              step,
              this.draft.steps[index + 1],
            ];
            change();
          },
          index === this.draft.steps.length - 1,
        ),
        this.button(
          "Remove",
          () => {
            this.draft.steps.splice(index, 1);
            change();
          },
          this.draft.steps.length === 1,
        ),
      ]),
      this.field(
        "Cleaning area",
        this.select(
          step.kind,
          [
            ["whole_house", "Whole house"],
            ["rooms", "Selected rooms"],
            ["zones", "Rectangular zones"],
          ],
          (v) => {
            step.kind = v;
            step.rooms = [];
            step.zones = [[null, null, null, null]];
            change();
          },
        ),
      ),
    ]);
    if (step.kind === "rooms") {
      const grid = this.el("div", { class: "rooms" });
      for (const [id, name] of Object.entries(this.model.rooms)) {
        const sid = Number(id),
          box = this.el("input", {
            type: "checkbox",
            checked: (step.rooms || []).includes(sid),
            disabled: this.busy,
            onchange: (e) => {
              step.rooms = e.target.checked
                ? [...(step.rooms || []), sid]
                : step.rooms.filter((x) => x !== sid);
              this.invalidate();
              this.render();
            },
          });
        grid.append(this.el("label", {}, [box, name]));
      }
      card.append(
        grid,
        this.el("small", {
          text: "Room order is selection order. Re-select rooms in the desired cleaning order.",
        }),
      );
      card.append(
        this.el("p", {
          text: (step.rooms || []).map((x) => this.model.rooms[x]).join(" → "),
        }),
      );
    }
    if (step.kind === "zones") {
      (step.zones || []).forEach((zone, zi) => {
        const row = this.el("div", { class: "zone-row" });
        if (zone === null)
          row.append(
            this.el("p", {
              class: "notice",
              text: "Original rectangle is not exported by Roborock. Unchanged, inventory-verified references can be retained. Enter coordinates to register new geometry.",
            }),
          );
        ["x1", "y1", "x2", "y2"].forEach((key, k) =>
          row.append(
            this.field(
              key,
              this.input(
                zone?.[k],
                (v) => {
                  if (!step.zones[zi])
                    step.zones[zi] = [null, null, null, null];
                  step.zones[zi][k] = v === "" ? null : Number(v);
                  this.invalidate();
                },
                "number",
              ),
            ),
          ),
        );
        row.append(
          this.button(
            "Remove zone",
            () => {
              step.zones.splice(zi, 1);
              change();
            },
            step.zones.length === 1,
          ),
        );
        card.append(row);
      });
      card.append(
        this.button("Add rectangle", () => {
          step.zones.push([null, null, null, null]);
          change();
        }),
        this.el("small", {
          text: "Coordinates are [x1,y1,x2,y2] in the robot’s map millimetres, not image pixels.",
        }),
      );
      card.append(this.mapPicker(step));
    }
    const settings = this.el("div", { class: "settings" });
    for (const [key, label] of [
      ["fan_power", "Fan power code"],
      ["water_box_mode", "Water code"],
      ["mop_mode", "Mop mode code"],
      ["mop_template_id", "Mop template code"],
      ["repeat", "Repeats"],
    ]) {
      const mapping = this.model.mode_options?.[key] || {};
      const update = (value) => {
        const old = step.settings[key];
        if (value === "") delete step.settings[key];
        else step.settings[key] = Number(value);
        if (key === "mop_mode" && step.settings.mop_template_id === old)
          step.settings.mop_template_id = step.settings[key];
        this.invalidate();
      };
      if (Object.keys(mapping).length) {
        const options = [
          ["", "Use default"],
          ...Object.entries(mapping).map(([code, name]) => [
            code,
            `${name.replaceAll("_", " ")} (${code})`,
          ]),
        ];
        if (
          step.settings[key] != null &&
          !Object.hasOwn(mapping, String(step.settings[key]))
        )
          options.push([
            String(step.settings[key]),
            `Existing code ${step.settings[key]}`,
          ]);
        settings.append(
          this.field(
            label.replace(" code", ""),
            this.select(String(step.settings[key] ?? ""), options, update),
          ),
        );
      } else
        settings.append(
          this.field(label, this.input(step.settings[key], update, "number")),
        );
    }
    card.append(
      settings,
      this.el("small", {
        text: "Codes vary by model/firmware. Existing values and unedited unknown settings are preserved. Preview native values before applying.",
      }),
    );
    const advanced = this.el("details", {}, [
      this.el("summary", { text: "Advanced step settings (lossless JSON)" }),
    ]);
    advanced.append(
      this.el("textarea", {
        rows: 6,
        value: JSON.stringify(step.settings, null, 2),
        disabled: this.busy,
        onchange: (e) => {
          try {
            const value = JSON.parse(e.target.value);
            if (!value || Array.isArray(value) || typeof value !== "object")
              throw new Error("Settings must be an object");
            step.settings = value;
            this.invalidate();
            this.error = "";
          } catch (err) {
            this.error = err.message;
          }
          this.render();
        },
      }),
    );
    card.append(advanced);
    return card;
  }
  mapPicker(step) {
    const options = Object.entries(this._hass.states).filter(
      ([id, s]) =>
        (id.startsWith("image.") || id.startsWith("camera.")) &&
        s.attributes.entity_picture?.startsWith("/api/"),
    );
    const details = this.el("details", {}, [
      this.el("summary", { text: "Draw a rectangle on a calibrated HA map" }),
    ]);
    details.append(
      this.el("p", {
        text: "Choose a map whose calibration_points refer to the full image. Drawing does not clean. If calibration is absent or the image is cropped, enter exported map coordinates instead.",
      }),
    );
    details.append(
      this.select(
        this.selectedMap,
        [
          ["", "Choose map"],
          ...options.map(([id, s]) => [id, s.attributes.friendly_name || id]),
        ],
        (v) => {
          this.selectedMap = v;
          this.render();
        },
      ),
    );
    const state = this._hass.states[this.selectedMap],
      convert = affine(state?.attributes.calibration_points);
    if (state && !convert)
      details.append(
        this.el("p", {
          class: "notice",
          text: "No supported 3-point calibration on this entity; coordinate entry remains available.",
        }),
      );
    if (state && convert) {
      const image = this.el("img", {
          src: state.attributes.entity_picture,
          alt: "Robot map",
          draggable: "false",
        }),
        canvas = this.el("canvas"),
        wrap = this.el("div", { class: "map" });
      let start = null;
      const forward = affine(
        state.attributes.calibration_points.map((p) => ({
          map: p.vacuum,
          vacuum: p.map,
        })),
      );
      const draw = () => {
        const ctx = canvas.getContext("2d");
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        ctx.strokeStyle = "#03a9f4";
        ctx.lineWidth = 4;
        for (const z of step.zones) {
          if (!Array.isArray(z) || !z.every(Number.isFinite)) continue;
          const points = [
            [z[0], z[1]],
            [z[2], z[1]],
            [z[2], z[3]],
            [z[0], z[3]],
          ].map((p) => forward(...p));
          ctx.beginPath();
          points.forEach((p, i) => (i ? ctx.lineTo(...p) : ctx.moveTo(...p)));
          ctx.closePath();
          ctx.stroke();
        }
      };
      image.onload = () => {
        canvas.width = image.naturalWidth;
        canvas.height = image.naturalHeight;
        draw();
      };
      const point = (e) => {
        const r = canvas.getBoundingClientRect();
        return [
          ((e.clientX - r.left) * canvas.width) / r.width,
          ((e.clientY - r.top) * canvas.height) / r.height,
        ];
      };
      canvas.onpointerdown = (e) => {
        if (this.busy) return;
        start = point(e);
        canvas.setPointerCapture(e.pointerId);
      };
      canvas.onpointermove = (e) => {
        if (!start) return;
        const p = point(e),
          ctx = canvas.getContext("2d");
        draw();
        ctx.strokeStyle = "#03a9f4";
        ctx.lineWidth = 4;
        ctx.strokeRect(start[0], start[1], p[0] - start[0], p[1] - start[1]);
      };
      canvas.onpointerup = (e) => {
        if (!start) return;
        const a = convert(...start),
          b = convert(...point(e));
        start = null;
        const rect = [
          Math.min(a[0], b[0]),
          Math.min(a[1], b[1]),
          Math.max(a[0], b[0]),
          Math.max(a[1], b[1]),
        ];
        const empty = step.zones.findIndex(
          (z) => z === null || z.some((v) => v === null),
        );
        if (empty >= 0) step.zones[empty] = rect;
        else step.zones.push(rect);
        this.invalidate();
        this.render();
      };
      wrap.append(image, canvas);
      details.append(wrap);
    }
    return details;
  }
  render() {
    if (!this.shadowRoot) return;
    const style = this.el("style", {
      text: `:host{display:block;color:var(--primary-text-color);background:var(--primary-background-color);font:14px/1.5 var(--paper-font-body1_-_font-family,Arial);min-height:100vh}*{box-sizing:border-box}header{padding:16px 24px;background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,white)}main{max-width:1450px;margin:auto;padding:20px}.layout{display:grid;grid-template-columns:300px minmax(0,1fr);gap:20px}.box,.step{padding:16px;border:1px solid var(--divider-color);border-radius:12px;background:var(--card-background-color);margin-bottom:16px}button,input,select,textarea{font:inherit;color:var(--primary-text-color);background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:6px;padding:8px}button{cursor:pointer;margin:3px}button.primary{background:var(--primary-color);color:white}button:disabled{opacity:.5;cursor:default}.field{display:flex;flex-direction:column;gap:4px;margin:8px 0}.settings,.zone-row{display:flex;flex-wrap:wrap;gap:8px}.settings input,.zone-row input{width:115px}.row{display:flex;align-items:center;gap:6px}.row h3{flex:1}.rooms{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:12px 0}textarea{width:100%;min-height:90px;font-family:monospace}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px monospace}.error{background:var(--error-color,#b71c1c);color:white;padding:12px;border-radius:6px;white-space:pre-wrap}.notice{display:block;padding:10px;background:var(--secondary-background-color);border-radius:8px}small{display:block;color:var(--secondary-text-color)}.routine{display:block;width:100%;text-align:left;margin:8px 0}.map{position:relative;margin-top:12px}.map img{display:block;width:100%}.map canvas{position:absolute;inset:0;width:100%;height:100%;touch-action:none}details{margin:12px 0}summary{cursor:pointer}@media(max-width:800px){.layout{grid-template-columns:1fr}main{padding:10px}}`,
    });
    const root = this.el("main"),
      header = this.el(
        "header",
        {},
        this.el("h2", { text: "Roborock Routines" }),
      );
    const mark = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    mark.setAttribute("viewBox", "0 0 24 24");
    mark.setAttribute("width", "36");
    mark.setAttribute("height", "36");
    mark.setAttribute("aria-hidden", "true");
    mark.style.cssText = "flex:none;fill:currentColor";
    const glyph = document.createElementNS(
      "http://www.w3.org/2000/svg",
      "path",
    );
    glyph.setAttribute("d", ROUTINE_ICON_PATH);
    mark.append(glyph);
    header.prepend(mark);
    header.style.cssText = "display:flex;align-items:center;gap:14px";
    root.append(
      this.el("p", {
        text: "Manage Roborock app routines using the existing official integration. Saving never sends a start-cleaning command; enabled schedules may run later. Preview every mutation; unknown outcomes are never automatically retried.",
      }),
    );
    root.append(
      this.el("div", { class: "row" }, [
        this.field(
          "Vacuum",
          this.select(
            this.device,
            this.devices.map((d) => [d.device_id, d.name]),
            (v) => {
              this.device = v;
              this.readonly = null;
              this.work(() => this.load());
            },
          ),
        ),
        this.button("Refresh", () => this.work(() => this.load())),
      ]),
    );
    if (this.busy)
      root.append(
        this.el("p", {
          role: "status",
          text: "Working… Native/cloud operations may take longer than 30 seconds. Do not retry after a timeout; refresh and inspect jobs.",
        }),
      );
    if (this.error)
      root.append(
        this.el("div", {
          class: "error",
          role: "alert",
          text:
            this.error +
            "\nRefresh to inspect current routines and the durable job before any further write.",
        }),
      );
    if (!this.model) {
      root.append(
        this.el("p", {
          text: this.devices.length
            ? "Loading routines…"
            : "No loaded companion devices. Add the companion in Devices & services first.",
        }),
      );
      this.shadowRoot.replaceChildren(style, header, root);
      return;
    }
    if (!this.model.writes_enabled)
      root.append(
        this.el("p", {
          class: "notice",
          text: "Read-only: enable “Allow experimental routine writes” in this integration’s Options before applying changes.",
        }),
      );
    if (this.model.warning)
      root.append(this.el("p", { class: "notice", text: this.model.warning }));
    const layout = this.el("div", { class: "layout" }),
      list = this.el("aside", { class: "box" }),
      editor = this.el("div");
    list.append(this.button("＋ New routine", () => this.edit(null)));
    for (const r of this.model.routines)
      list.append(
        this.button(
          `${r.name} · ${r.enabled ? "enabled" : "disabled"}${r.read_only_reason ? " · read-only" : ""}`,
          () => this.edit(r),
          false,
          "routine",
        ),
      );
    list.append(
      this.el("hr"),
      this.button("Preview task reconciliation", () =>
        this.previewAction("reconcile"),
      ),
      this.el("small", {
        text: "Experimental maintenance: keep every cloud-referenced task, including disabled/scheduled routines, and remove other native tasks only after confirmation.",
      }),
    );
    if (this.readonly)
      editor.append(
        this.el("p", { class: "notice", text: this.readonly.read_only_reason }),
        this.el("pre", { text: JSON.stringify(this.readonly.param, null, 2) }),
        this.button("Preview delete", () => this.previewAction("delete")),
      );
    if (this.draft) {
      editor.append(
        this.field(
          "Routine name",
          this.input(this.draft.name, (v) => {
            this.draft.name = v;
            this.invalidate();
          }),
        ),
      );
      if (!this.draft.routine_id)
        editor.append(
          this.el("label", {}, [
            this.el("input", {
              type: "checkbox",
              checked: this.draft.enabled,
              disabled: this.busy,
              onchange: (e) => {
                this.draft.enabled = e.target.checked;
                this.invalidate();
              },
            }),
            " Enable the new routine (does not start cleaning)",
          ]),
        );
      if (this.draft.routine_id && !this.original.enabled)
        editor.append(
          this.el("label", { class: "notice" }, [
            this.el("input", {
              type: "checkbox",
              checked: this.draft.allow_auto_enable,
              onchange: (e) => {
                this.draft.allow_auto_enable = e.target.checked;
                this.invalidate();
              },
            }),
            " I allow Roborock to automatically re-enable this disabled routine when its workflow is edited.",
          ]),
        );
      this.draft.steps.forEach((s, i) => editor.append(this.stepCard(s, i)));
      editor.append(
        this.el("label", { class: "notice" }, [
          this.el("input", {
            type: "checkbox",
            checked: this.draft.rebuild_tasks || false,
            disabled: this.busy,
            onchange: (e) => {
              this.draft.rebuild_tasks = e.target.checked;
              this.invalidate();
            },
          }),
          " Rebuild missing/unverified saved tasks (only for intentional repair; may allocate new native slots)",
        ]),
      );
      editor.append(
        this.button("＋ Add cleaning step", () => {
          this.draft.steps.push(this.newStep());
          this.invalidate();
          this.render();
        }),
      );
      editor.append(this.scheduleCards());
      const schedules = this.el("details", {}, [
        this.el("summary", {
          text: "Schedules (existing timers are preserved unless edited)",
        }),
      ]);
      schedules.append(
        this.button("Add disabled weekly timer", () => this.addWeekly()),
        this.el("small", {
          text: "Weekly timer defaults to Mon/Wed/Fri 10:00 in HA’s timezone, disabled. Edit cron, enabled and timeZoneId below, then review the preview. Existing timer metadata is preserved.",
        }),
        this.el("textarea", {
          rows: 10,
          value: this.scheduleText,
          disabled: this.busy,
          onchange: (e) => {
            this.scheduleText = e.target.value;
            this.scheduleDirty = true;
            this.invalidate();
          },
        }),
      );
      editor.append(
        schedules,
        this.button(
          "Preview save",
          () => this.previewAction("save"),
          false,
          "primary",
        ),
      );
      if (this.draft.routine_id)
        editor.append(
          this.button("Preview delete", () => this.previewAction("delete")),
        );
    } else if (!this.readonly)
      editor.append(this.el("p", { text: "Select a routine or create one." }));
    if (this.preview)
      editor.append(
        this.el("section", { class: "box" }, [
          this.el("h3", { text: `Review ${this.preview.action}` }),
          this.el("pre", {
            text: JSON.stringify(this.preview.result, null, 2),
          }),
          this.button(
            "Confirm and apply",
            () => this.commit(),
            !this.model.writes_enabled,
            "primary",
          ),
          this.button("Cancel preview", () => {
            this.preview = null;
            this.render();
          }),
        ]),
      );
    if (this.lastResult)
      editor.append(
        this.el("p", {
          class: "notice",
          text: `Last operation verified. Job: ${this.lastResult.job_id || "local review"}`,
        }),
      );
    layout.append(list, editor);
    root.append(layout);
    const jobs = this.el("details", {}, [
      this.el("summary", { text: "Recovery jobs / audit trail" }),
    ]);
    for (const j of Object.values(this.model.jobs || {}).reverse()) {
      const box = this.el("section", { class: "box" }, [
        this.el("strong", { text: `${j.action}: ${j.status}` }),
        this.el("pre", { text: JSON.stringify(j, null, 2) }),
      ]);
      if (["in_progress", "partial_or_unknown_do_not_retry"].includes(j.status))
        box.append(
          this.button("Acknowledge after reviewing current state", () => {
            if (
              !window.confirm(
                "Have you inspected this job and refreshed current robot/cloud state? This only records your review; it does not retry or undo writes.",
              )
            )
              return;
            this.work(async () => {
              await this.api("acknowledge", {
                device_id: this.device,
                job_id: j.job_id,
                expected_revision: this.model.revision,
                dry_run: false,
                confirm: true,
              });
              await this.load();
            });
          }),
        );
      jobs.append(box);
    }
    root.append(jobs);
    this.shadowRoot.replaceChildren(style, header, root);
  }
}
if (!customElements.get("roborock-routines-panel"))
  customElements.define("roborock-routines-panel", RoborockRoutinesPanel);
