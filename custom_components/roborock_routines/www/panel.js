import { ROUTINE_ICON_PATH } from "./icons.js?v=0.6.1";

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
    this.stage = "cleaning";
    this.search = "";
    this.openStep = 0;
    this.view = "routines";
    this.backupLibrary = null;
    this.backupSelected = "";
    this.restoreRoutineIds = [];
    this.restoreUncertain = false;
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
  async work(fn, mutation = false) {
    if (this.busy) return;
    this.busy = true;
    this.error = "";
    this.render();
    try {
      await fn();
    } catch (e) {
      this.error = e.message || String(e);
      if (mutation && this.model) this.model.writes_uncertain = true;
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
    this.readonly = null;
    this.original = null;
    this.baseline = null;
    this.backupPreview = null;
    if (this.view === "backups") await this.loadBackupList();
  }
  dirty() {
    return (
      this.draft &&
      this.baseline !== JSON.stringify([this.draft, this.scheduleText])
    );
  }
  discard() {
    return (
      !this.dirty() || window.confirm("Discard your unsaved routine changes?")
    );
  }
  closeEditor() {
    if (this.busy || !this.discard()) return;
    this.draft = this.readonly = this.preview = null;
    this.render();
  }
  edit(r) {
    if (this.busy || !this.discard()) return;
    this.view = "routines";
    this.stage = "cleaning";
    this.openStep = 0;
    this.mapOpen = false;
    this.error = "";
    this.preview = null;
    this.original = r ? clone(r) : null;
    this.iconOpen = false;
    this.iconNotice = "";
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
    this.baseline = JSON.stringify([this.draft, this.scheduleText]);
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
      type: "button",
      onclick: fn,
      disabled: this.busy || disabled,
      class: kind,
    });
  }
  field(label, input) {
    input.setAttribute("aria-label", label);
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
    if (hadPreview && this.stage === "review") this.render();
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
      this.stage = "review";
    });
  }
  pendingJobs() {
    return [
      ...Object.values(this.model?.jobs || {}).filter((j) =>
        ["in_progress", "partial_or_unknown_do_not_retry"].includes(j.status),
      ),
      ...this.restorePending(),
    ];
  }
  async commit() {
    const preview = this.preview;
    if (
      !preview ||
      !this.model?.writes_enabled ||
      this.model.writes_uncertain ||
      this.pendingJobs().length ||
      this.busy
    )
      return;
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
    }, true);
  }
  addWeekly() {
    if (!this.draft) return;
    let timers;
    try {
      timers = JSON.parse(this.scheduleText);
      if (!Array.isArray(timers)) throw new Error("Schedules must be an array");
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
    this.stage = "schedule";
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
      if (!Array.isArray(timers)) throw new Error("Schedules must be an array");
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
    if (!timers.length)
      wrap.append(
        this.el("p", {
          class: "subtitle",
          text: "No weekly schedules. This routine is available to run manually in Roborock.",
        }),
      );
    timers.forEach((timer, i) => {
      let value;
      try {
        value =
          typeof timer?.param === "string"
            ? JSON.parse(timer.param)
            : timer?.param;
      } catch {
        value = null;
      }
      const fields = String(value?.cron || "").split(/\s+/),
        simple =
          timer?.type === "TIMER" &&
          fields.length === 5 &&
          /^\d+$/.test(fields[0]) &&
          /^\d+$/.test(fields[1]) &&
          fields[2] === "*" &&
          fields[3] === "*" &&
          /^(?:\*|[0-7](?:,[0-7])*)$/.test(fields[4]);
      const box = this.el("section", { class: "step" }, [
        this.el("h4", { text: `Schedule ${i + 1}` }),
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
        this.action("Remove schedule", "delete", () => {
          timers.splice(i, 1);
          this.scheduleText = JSON.stringify(timers, null, 2);
          this.scheduleDirty = true;
          this.invalidate();
          this.render();
        }),
      );
      wrap.append(box);
    });
    wrap.append(this.action("Add schedule", "add", () => this.addWeekly()));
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
        this.action(
          "Move step up",
          "up",
          () => {
            [this.draft.steps[index - 1], this.draft.steps[index]] = [
              step,
              this.draft.steps[index - 1],
            ];
            this.openStep = index - 1;
            change();
          },
          index === 0,
          "icon-button",
        ),
        this.action(
          "Move step down",
          "down",
          () => {
            [this.draft.steps[index + 1], this.draft.steps[index]] = [
              step,
              this.draft.steps[index + 1],
            ];
            this.openStep = index + 1;
            change();
          },
          index === this.draft.steps.length - 1,
          "icon-button",
        ),
        this.action(
          "Remove step",
          "delete",
          () => {
            this.draft.steps.splice(index, 1);
            this.openStep = Math.max(0, index - 1);
            change();
          },
          this.draft.steps.length === 1,
          "icon-button destructive",
        ),
      ]),
      this.el(
        "div",
        { class: "area-choices", role: "group", "aria-label": "Cleaning area" },
        [
          ["whole_house", "Whole house"],
          ["rooms", "Rooms"],
          ["zones", "Zones"],
        ].map(([kind, label]) => {
          const button = this.action(
            label,
            kind,
            () => {
              if (step.kind === kind) return;
              step.kind = kind;
              step.rooms = [];
              step.zones = [[null, null, null, null]];
              change();
            },
            false,
            step.kind === kind ? "area selected" : "area",
          );
          button.setAttribute("aria-pressed", String(step.kind === kind));
          return button;
        }),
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
          text: "Select rooms, then use the arrows below to set cleaning order.",
        }),
      );
      (step.rooms || []).forEach((sid, order) =>
        card.append(
          this.el("div", { class: "room-order row" }, [
            this.el("span", { class: "number", text: order + 1 }),
            this.el("span", {
              class: "grow",
              text: this.model.rooms[sid] || `Room ${sid}`,
            }),
            this.action(
              `Move ${this.model.rooms[sid] || sid} earlier`,
              "back",
              () => {
                [step.rooms[order - 1], step.rooms[order]] = [
                  sid,
                  step.rooms[order - 1],
                ];
                change();
              },
              order === 0,
              "room-move",
            ),
            this.action(
              `Move ${this.model.rooms[sid] || sid} later`,
              "next",
              () => {
                [step.rooms[order + 1], step.rooms[order]] = [
                  sid,
                  step.rooms[order + 1],
                ];
                change();
              },
              order === step.rooms.length - 1,
              "room-move",
            ),
          ]),
        ),
      );
    }
    if (step.kind === "zones") {
      card.append(this.mapPicker(step));
      if (
        (step.zones || []).some((z) => z === null || z.some((v) => v === null))
      )
        card.append(
          this.notice(
            "Some rectangle coordinates are unknown. Draw a calibrated rectangle or open Rectangle coordinates. Only inventory-verified unchanged references can be preserved.",
          ),
        );
      const coordinates = this.details("Rectangle coordinates", []);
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
        coordinates.append(this.el("h4", { text: `Rectangle ${zi + 1}` }), row);
      });
      coordinates.append(
        this.button("Add rectangle", () => {
          step.zones.push([null, null, null, null]);
          change();
        }),
        this.el("small", {
          text: "Coordinates are [x1,y1,x2,y2] in the robot’s map millimetres, not image pixels.",
        }),
      );
      card.append(coordinates);
    }
    const settings = this.el("div", { class: "settings" });
    for (const [key, label] of [
      ["fan_power", "Suction"],
      ["water_box_mode", "Water flow"],
      ["mop_mode", "Mop route"],
      ["repeat", "Cleaning passes"],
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
            name.replaceAll("_", " "),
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
          this.field(
            key === "repeat" ? label : `${label} (device code)`,
            this.input(step.settings[key], update, "number"),
          ),
        );
    }
    card.append(
      settings,
      this.el("small", {
        text: "Settings come from your vacuum. Unchanged device-specific values are preserved.",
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
    const accordion = this.el(
      "details",
      {
        class: "step-accordion",
        ...(this.openStep === index ? { open: "" } : {}),
        ontoggle: (e) => {
          if (e.target.open) this.openStep = index;
        },
      },
      [
        this.el("summary", {}, [
          this.el("span", { class: "number", text: index + 1 }),
          this.icon(step.kind),
          this.el("span", { class: "grow" }, [
            this.el("strong", { text: this.stepTitle(step) }),
            this.el("small", { text: this.stepDescription(step) }),
          ]),
          this.icon("chevron"),
        ]),
        card,
      ],
    );
    return accordion;
  }
  mapPicker(step) {
    const details = this.el(
      "details",
      {
        ...(this.mapOpen ? { open: "" } : {}),
        ontoggle: (e) => {
          this.mapOpen = e.target.open;
        },
      },
      [this.el("summary", {}, [this.icon("zones"), "Draw zones on a map"])],
    );
    details.append(
      this.el("p", {
        text: "Drag on your configured map to draw a rectangle. Drawing never starts cleaning. Without calibrated full-image coordinates, use Rectangle coordinates instead.",
      }),
    );
    const mapId = this.model.map_entity_id;
    const state = this._hass.states[mapId];
    const localImage =
      /^(image|camera)\./.test(mapId || "") &&
      state?.attributes.entity_picture?.startsWith("/api/") &&
      !["unavailable", "unknown"].includes(state.state);
    const calibration = state?.attributes.calibration_points;
    const forward =
      localImage && Array.isArray(calibration)
        ? affine(
            calibration
              .slice(0, 3)
              .map((point) => ({ map: point?.vacuum, vacuum: point?.map })),
          )
        : null;
    const convert = forward ? affine(calibration) : null;
    details.append(
      this.el("div", { class: "configured-map row" }, [
        this.icon("zones"),
        this.el("div", { class: "grow" }, [
          this.el("strong", {
            text:
              state?.attributes.friendly_name || mapId || "No map configured",
          }),
          this.el("small", { text: "Saved per vacuum in integration Options" }),
        ]),
        this.el("a", {
          href: "/config/integrations/integration/roborock_routines",
          text: "Configure map",
          "aria-label": "Configure vacuum map in integration options",
        }),
      ]),
    );
    if (!mapId || !state || !localImage)
      details.append(
        this.notice(
          !mapId
            ? "Choose a map once in integration Options → Vacuum maps, then refresh this panel. You can still enter rectangle coordinates manually."
            : "The configured map is unavailable or has no supported local image. Check integration Options → Vacuum maps, then refresh.",
        ),
      );
    if (state && localImage && !convert)
      details.append(
        this.el("p", {
          class: "notice",
          text: "This map has no supported calibration. Enter robot map coordinates in Rectangle coordinates instead.",
        }),
      );
    if (state && localImage && convert) {
      const image = this.el("img", {
          src: state.attributes.entity_picture,
          alt: "Robot map",
          draggable: "false",
        }),
        canvas = this.el("canvas"),
        wrap = this.el("div", { class: "map" });
      let start = null;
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
  async refreshDevice() {
    if (this.view !== "backups") return this.load();
    this.backupPreview = null;
    await this.loadBackupList();
    try {
      this.model = await this.api("list", { device_id: this.device });
    } catch (error) {
      this.model = null;
      this.error = `Live data unavailable: ${error.message || error}. Local backups remain readable.`;
    }
  }
  async loadBackupList() {
    const library = await this.api("backups", { device_id: this.device });
    this.backupLibrary = library;
    if (this.restoreUncertain && this.model)
      this.model.writes_uncertain = false;
    this.restoreUncertain = false;
    if (!library.backups.some((b) => b.backup_id === this.backupSelected)) {
      this.backupSelected = "";
      this.backupPreview = null;
    }
  }
  async openBackups() {
    if (this.busy || !this.discard()) return;
    this.draft = this.readonly = this.preview = null;
    this.backupPreview = null;
    this.view = "backups";
    await this.work(() => this.loadBackupList());
  }
  selectBackup(backup) {
    this.backupSelected = backup.backup_id;
    this.restoreRoutineIds = [...(backup.routine_ids || [])];
    this.roomMappingText = this.zoneRangesText = "{}";
    this.backupPreview = null;
    this.backupNotice = "";
    this.render();
  }
  backupProtected(backupId) {
    return Object.values(this.backupLibrary?.jobs || {}).some(
      (job) =>
        [job.source_backup_id, job.recovery_backup_id].includes(backupId) &&
        !["workflow_restore_verified", "reviewed_by_admin"].includes(
          job.status,
        ),
    );
  }
  async deleteBackup(backup) {
    if (this.busy || this.backupProtected(backup.backup_id)) return;
    if (
      !window.confirm(
        `Permanently delete the local backup “${backup.name || backup.backup_id}”? Its snapshot cannot be recovered here. Recovery-job history is kept. This does not delete Roborock routines or change the map.`,
      )
    )
      return;
    this.backupPreview = null;
    await this.work(async () => {
      await this.api("delete_backup", {
        device_id: this.device,
        backup_id: backup.backup_id,
        confirm: true,
      });
      await this.loadBackupList();
      this.backupNotice =
        "Local backup deleted. Roborock routines, map and job history are unchanged.";
    });
  }
  async backupNow() {
    await this.work(async () => {
      const result = await this.api("backup", {
        device_id: this.device,
        ...(this.backupName?.trim() ? { name: this.backupName.trim() } : {}),
      });
      await this.loadBackupList();
      const saved = this.backupLibrary.backups.find(
        (b) => b.backup_id === result.backup.backup_id,
      );
      if (saved) this.selectBackup(saved);
      this.backupName = "";
      this.backupNotice = `Backup saved locally in Home Assistant. ID: ${result.backup.backup_id}`;
    });
  }
  restorePending() {
    return Object.values(this.backupLibrary?.jobs || {}).filter((j) =>
      ["in_progress", "partial_or_unknown_do_not_retry_blindly"].includes(
        j.status,
      ),
    );
  }
  parseMapping(text) {
    const value = JSON.parse(text || "{}");
    if (!value || Array.isArray(value) || typeof value !== "object")
      throw new Error("Mappings and zone coordinates must be JSON objects");
    return value;
  }
  async previewRestore() {
    if (!this.backupSelected || !this.restoreRoutineIds?.length) return;
    await this.work(async () => {
      this.backupPreview = null;
      if (!this.model)
        this.model = await this.api("list", { device_id: this.device });
      const data = {
        device_id: this.device,
        backup_id: this.backupSelected,
        routine_ids: [...this.restoreRoutineIds],
        expected_revision: this.model.revision,
        room_mapping: this.parseMapping(this.roomMappingText),
        zone_ranges: this.parseMapping(this.zoneRangesText),
        clear_invalid_flags: false,
      };
      const result = await this.api("restore", {
        ...data,
        dry_run: true,
        confirm: false,
      });
      if (!result.current_revision || !result.plan)
        throw new Error(
          "A guarded restore preview is unavailable. Update the integration and refresh.",
        );
      this.backupPreview = {
        data: { ...data, expected_revision: result.current_revision },
        result,
      };
    });
  }
  async commitRestore() {
    const preview = this.backupPreview;
    if (
      !preview?.result.plan.ready ||
      this.busy ||
      !this.model?.writes_enabled ||
      this.model.writes_uncertain ||
      this.restoreUncertain ||
      this.restorePending().length ||
      this.pendingJobs().length
    )
      return;
    if (
      !window.confirm(
        "Restore these existing Roborock routines from this exact local backup? Saved tasks may be registered and routines may be re-enabled. Enabled schedules may run later. This does not restore the map or start cleaning.",
      )
    )
      return;
    this.backupPreview = null; // Never replay after a lost answer.
    await this.work(async () => {
      try {
        const result = await this.api("restore", {
          ...preview.data,
          dry_run: false,
          confirm: true,
        });
        if (result.status === "blocked_before_writes") {
          this.backupNotice =
            "Restore was blocked before writes. Refresh status and create another preview.";
          await this.loadBackupList();
          return;
        }
        if (!result.workflow_verified)
          throw new Error(
            "Restore outcome is not verified; refresh backups and inspect its recovery job. Do not retry.",
          );
        this.backupNotice = `Routine workflows verified. Cleaning was not started or tested. Job: ${result.job.job_id}`;
        await this.load();
        await this.loadBackupList();
      } catch (error) {
        this.restoreUncertain = true;
        if (this.model) this.model.writes_uncertain = true;
        throw error;
      }
    });
  }
  async acknowledgeRestore(job) {
    if (
      !window.confirm(
        "Have you inspected this job and the current robot/cloud state? Acknowledging records your review only. It does not retry, undo, or resume the restore.",
      )
    )
      return;
    await this.work(async () => {
      await this.api("acknowledge_restore", {
        device_id: this.device,
        job_id: job.job_id,
        confirm: true,
      });
      this.backupPreview = null;
      await this.loadBackupList();
    });
  }
  backupScreen() {
    const wrap = this.el("section", { class: "backup-screen" });
    wrap.append(
      this.el("div", { class: "section-heading" }, [
        this.el("div", {}, [
          this.el("h1", { text: "Routine backups" }),
          this.el("p", {
            class: "subtitle",
            text: "Private snapshots stored on your Home Assistant host, not in the browser.",
          }),
        ]),
        this.action("Refresh backups", "refresh", () =>
          this.work(() => this.loadBackupList()),
        ),
      ]),
    );
    const name = this.input(this.backupName || "", (value) => {
      this.backupName = value;
    });
    name.maxLength = 120;
    wrap.append(
      this.el("section", { class: "box backup-create" }, [
        this.field("Backup name (optional)", name),
        this.action(
          "Back up now",
          "backup",
          () => this.backupNow(),
          !this.model,
          "primary",
        ),
        this.el("small", {
          text: "Captures workflows, schedules, room names, map ID and known zone coordinates. No robot or cloud changes. Read-only mode is sufficient.",
        }),
      ]),
    );
    if (this.backupNotice) wrap.append(this.notice(this.backupNotice));
    if (this.restoreUncertain)
      wrap.append(
        this.notice(
          "Restore outcome unknown. Do not repeat it. Refresh backups to inspect the durable recovery job.",
          "error",
        ),
      );
    if (!this.model)
      wrap.append(
        this.notice(
          "Live routine data is unavailable. Local backups remain readable; a new backup or restore needs the official integration online.",
        ),
      );
    const library = this.backupLibrary;
    if (!library) {
      wrap.append(
        this.notice(
          "Open or refresh the local backup library to list snapshots.",
        ),
      );
      return wrap;
    }
    const layout = this.el("div", { class: "backup-layout" }),
      list = this.el("aside", {
        class: "backup-list",
        "aria-label": "Saved backups",
      }),
      content = this.el("div");
    const backups = [...library.backups].sort((a, b) =>
      String(b.created_at).localeCompare(String(a.created_at)),
    );
    if (!backups.length)
      list.append(
        this.el("p", {
          class: "box",
          text: "No local backups yet. Create your first snapshot above.",
        }),
      );
    backups.forEach((backup) => {
      const button = this.button(
        "",
        () => this.selectBackup(backup),
        false,
        backup.backup_id === this.backupSelected
          ? "backup-item selected"
          : "backup-item",
      );
      const date = new Date(backup.created_at);
      button.append(
        this.icon("backup"),
        this.el("span", { class: "grow" }, [
          this.el("strong", { text: backup.name || "Routine snapshot" }),
          this.el("small", {
            text: Number.isNaN(date.getTime())
              ? backup.created_at
              : date.toLocaleString(),
          }),
          this.el("small", {
            text: `${this.count(backup.routine_count ?? backup.routine_names?.length ?? 0, "routine")} · map ${backup.map_flag}${backup.kind === "pre_restore" ? " · safety snapshot" : ""}`,
          }),
        ]),
      );
      button.setAttribute(
        "aria-pressed",
        String(backup.backup_id === this.backupSelected),
      );
      list.append(button);
    });
    const selected = library.backups.find(
      (b) => b.backup_id === this.backupSelected,
    );
    if (selected) {
      const card = this.el("section", { class: "box" }, [
        this.el("div", { class: "section-heading" }, [
          this.el("h2", { text: selected.name || "Routine snapshot" }),
          this.action(
            "Delete backup",
            "delete",
            () => this.deleteBackup(selected),
            this.backupProtected(selected.backup_id),
            "destructive outlined",
          ),
        ]),
        ...(this.backupProtected(selected.backup_id)
          ? [
              this.notice(
                "This snapshot is protected by an unresolved restore job. Review and acknowledge that job below before deleting its backup.",
              ),
            ]
          : []),
        this.el("small", {
          class: "backup-id",
          text: `Backup ID: ${selected.backup_id}`,
        }),
        this.el("h3", { text: "Routines to restore" }),
      ]);
      (selected.routine_ids || []).forEach((id, index) =>
        card.append(
          this.el("label", { class: "check-row" }, [
            this.el("input", {
              type: "checkbox",
              checked: this.restoreRoutineIds.includes(id),
              disabled: this.busy,
              onchange: (event) => {
                this.restoreRoutineIds = event.target.checked
                  ? [...this.restoreRoutineIds, id]
                  : this.restoreRoutineIds.filter((rid) => rid !== id);
                this.backupPreview = null;
                this.render();
              },
            }),
            selected.routine_names[index] || `Routine ${id}`,
          ]),
        ),
      );
      card.append(
        this.notice(
          "Restore repairs existing routine IDs only. Missing/renamed routines or changed schedules block restoration. The map is never restored or switched. Enabled schedules may run later.",
        ),
      );
      const mappings = this.details(
        "Advanced room mapping and zone coordinates",
        [
          this.el("p", {
            class: "subtitle",
            text: "Only supply confirmed mappings/original map-millimetre rectangles. Nothing is guessed.",
          }),
        ],
      );
      for (const [property, label] of [
        ["roomMappingText", "Room mapping JSON"],
        ["zoneRangesText", "Zone rectangles JSON"],
      ])
        mappings.append(
          this.field(
            label,
            this.el("textarea", {
              rows: 4,
              value: this[property] || "{}",
              disabled: this.busy,
              onchange: (event) => {
                this[property] = event.target.value;
                this.backupPreview = null;
                this.render();
              },
            }),
          ),
        );
      card.append(
        mappings,
        this.action(
          "Preview restore",
          "restore",
          () => this.previewRestore(),
          !this.restoreRoutineIds.length,
          "primary",
        ),
      );
      if (!this.model?.writes_enabled)
        card.append(
          this.el("small", {
            text: "Preview is available in read-only mode. Applying requires Allow experimental routine writes in integration Options.",
          }),
        );
      content.append(card);
    } else
      content.append(
        this.el("section", { class: "box empty" }, [
          this.icon("backup"),
          this.el("h2", { text: "Choose a snapshot" }),
          this.el("p", {
            text: "Select a backup to choose routines and generate a guarded restore preview.",
          }),
        ]),
      );
    if (this.backupPreview) {
      const plan = this.backupPreview.result.plan;
      const review = this.el("section", { class: "box restore-review" }, [
        this.el("h2", {
          text: plan.ready
            ? "Review routine restore"
            : "Restore needs attention",
        }),
      ]);
      for (const item of plan.routines || [])
        review.append(
          this.el("p", {}, [
            this.icon("routines"),
            ` ${item.name} · ${this.count(item.tasks?.length || 0, "saved task registration")}`,
          ]),
        );
      for (const blocker of plan.blockers || [])
        review.append(
          this.notice(
            `${blocker.routine_id ? `Routine ${blocker.routine_id}: ` : ""}${blocker.reason}`,
            "error",
          ),
        );
      review.append(
        this.notice(
          "Restoring can allocate saved-task slots on the vacuum. A local pre-restore safety snapshot and durable job are recorded before changes. No automatic retry or cleanup is performed.",
        ),
        this.details("Exact restore plan", [
          this.el("pre", {
            text: JSON.stringify(this.backupPreview.result, null, 2),
          }),
        ]),
        this.el("div", { class: "footer" }, [
          this.action("Cancel restore preview", "back", () => {
            this.backupPreview = null;
            this.render();
          }),
          this.action(
            "Confirm restore",
            "restore",
            () => this.commitRestore(),
            !plan.ready ||
              !this.model?.writes_enabled ||
              this.model?.writes_uncertain ||
              this.restoreUncertain ||
              this.restorePending().length > 0 ||
              this.pendingJobs().length > 0,
            "primary",
          ),
        ]),
      );
      content.append(review);
    }
    layout.append(list, content);
    wrap.append(layout);
    const jobs = this.details("Restore recovery jobs", []);
    if (this.restorePending().length) {
      jobs.open = true;
      wrap.append(
        this.notice(
          "These are saved restore checkpoints, not necessarily running operations. Later successful restores do not automatically clear older failures. Expand each entry below, inspect it and choose Acknowledge after reviewing restore. Acknowledgement changes only the review status; it does not retry or undo a restore.",
          "error",
        ),
      );
    }
    Object.values(library.jobs || {})
      .reverse()
      .forEach((job) => {
        const detail = this.details(
          `${job.status === "in_progress" ? "Unfinished restore" : job.status === "partial_or_unknown_do_not_retry_blindly" ? "Failed restore · review needed" : "Restore record"} · ${(job.job_id || "unknown").slice(0, 8)}`,
          [this.el("pre", { text: JSON.stringify(job, null, 2) })],
        );
        if (
          ["in_progress", "partial_or_unknown_do_not_retry_blindly"].includes(
            job.status,
          )
        )
          detail.append(
            this.action("Acknowledge after reviewing restore", "check", () =>
              this.acknowledgeRestore(job),
            ),
          );
        jobs.append(detail);
      });
    wrap.append(jobs);
    return wrap;
  }
  icon(name) {
    const paths = {
      routines: ROUTINE_ICON_PATH,
      backup: "M4 3h16v18H4V3zm2 2v4h12V5H6zm6 7-4 4h3v3h2v-3h3l-4-4z",
      restore:
        "M12 4a8 8 0 1 1-8 8H2a10 10 0 1 0 3-7L2 2v8h8L6.4 6.4A8 8 0 0 1 12 4z",
      add: "M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6z",
      whole_house: "M12 3 2 12h3v9h6v-6h2v6h6v-9h3L12 3z",
      rooms: "M3 3h18v18H3V3zm2 2v6h6V5H5zm8 0v14h6V5h-6zM5 13v6h6v-6H5z",
      zones:
        "M3 3h6v2H5v4H3V3zm12 0h6v6h-2V5h-4V3zM3 15h2v4h4v2H3v-6zm16 0h2v6h-6v-2h4v-4zM8 8h8v8H8V8z",
      calendar: "M7 2h2v2h6V2h2v2h4v18H3V4h4V2zM5 10v10h14V10H5zm2 3h4v4H7v-4z",
      edit: "m16 3 5 5-12 12H4v-5L16 3zm0 3L6 16v2h2L18 8l-2-2z",
      delete:
        "M8 3h8l1 2h4v2H3V5h4l1-2zM5 9h14l-1 13H6L5 9zm4 2v8h2v-8H9zm4 0v8h2v-8h-2z",
      refresh:
        "M17.6 6.4A8 8 0 1 0 20 12h-2a6 6 0 1 1-1.8-4.2L13 11h8V3l-3.4 3.4z",
      back: "m12 4 1.4 1.4L7.8 11H21v2H7.8l5.6 5.6L12 20l-8-8 8-8z",
      up: "m12 4 8 8-1.4 1.4L13 7.8V21h-2V7.8l-5.6 5.6L4 12l8-8z",
      down: "m12 20-8-8 1.4-1.4L11 16.2V3h2v13.2l5.6-5.6L20 12l-8 8z",
      next: "m12 4-1.4 1.4L16.2 11H3v2h13.2l-5.6 5.6L12 20l8-8-8-8z",
      check: "m9 17-5-5-1.4 1.4L9 20 22 7l-1.4-1.4L9 17z",
      search:
        "M10 3a7 7 0 1 0 4.9 12L21 21l1-1-6-6A7 7 0 0 0 10 3zm0 2a5 5 0 1 1 0 10 5 5 0 0 1 0-10z",
      settings:
        "M3 5h12v2H3V5zm16-2h2v6h-2V3zM3 11h4v2H3v-2zm8-2h2v6h-2V9zm6 2h4v2h-4v-2zM3 17h12v2H3v-2zm16-2h2v6h-2v-6z",
      info: "M11 7h2v2h-2V7zm0 4h2v6h-2v-6zm1-9a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 2a8 8 0 1 1 0 16 8 8 0 0 1 0-16z",
      chevron: "m7 9 5 5 5-5 1.4 1.4L12 17l-6.4-6.6L7 9z",
    };
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "icon");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", paths[name] || paths.info);
    svg.append(path);
    return svg;
  }
  action(label, icon, fn, disabled = false, kind = "") {
    const button = this.button("", fn, disabled, kind);
    button.setAttribute("aria-label", label);
    button.setAttribute("title", label);
    button.append(this.icon(icon), this.el("span", { text: label }));
    return button;
  }
  routineIcon(routine, choice) {
    choice ??= this.model?.routine_icons?.[routine?.id] || "auto";
    if (
      ["routines", "whole_house", "rooms", "zones", "calendar"].includes(choice)
    )
      return choice;
    const kinds = (routine?.steps || []).map((s) => s.kind);
    if (kinds.includes("whole_house")) return "whole_house";
    if (kinds.length && kinds.every((k) => k === "rooms")) return "rooms";
    if (kinds.length && kinds.every((k) => k === "zones")) return "zones";
    return "routines";
  }
  async saveIcon(value) {
    const routine = this.original;
    if (this.busy || !routine?.id) return;
    this.iconNotice = "";
    this.iconOpen = true;
    await this.work(async () => {
      const result = await this.api("set_icon", {
        device_id: this.device,
        routine_id: routine.id,
        icon: value,
      });
      this.model.routine_icons = result.routine_icons;
      this.iconNotice =
        "Icon saved in Home Assistant. Roborock routines are unchanged.";
    });
  }
  iconSettings() {
    const routine = this.draft
      ? { ...this.draft, id: this.draft.routine_id }
      : this.readonly;
    const details = this.el(
      "details",
      {
        class: "icon-settings advanced",
        ...(this.iconOpen ? { open: "" } : {}),
        ontoggle: (e) => {
          this.iconOpen = e.target.open;
        },
      },
      [
        this.el("summary", {}, [
          this.icon(this.routineIcon(routine)),
          "Routine icon",
        ]),
      ],
    );
    if (this.original?.id)
      details.append(
        this.field(
          "Icon",
          this.select(
            this.model.routine_icons?.[this.original.id] || "auto",
            [
              ["auto", "Automatic · from cleaning areas"],
              ["routines", "Robot routine"],
              ["whole_house", "Whole house"],
              ["rooms", "Rooms"],
              ["zones", "Zones"],
              ["calendar", "Schedule"],
            ],
            (value) => this.saveIcon(value),
          ),
        ),
        this.el("small", {
          text: "Choosing an icon saves it immediately in Home Assistant only, not in the Roborock app. Automatic follows your cleaning areas.",
        }),
      );
    else
      details.append(
        this.el("p", {
          class: "subtitle",
          text: "New routines get an automatic icon. Save the routine first to choose a custom icon.",
        }),
      );
    if (this.iconNotice)
      details.append(this.notice(this.iconNotice, "success"));
    return details;
  }
  count(value, noun, plural = `${noun}s`) {
    return `${value} ${value === 1 ? noun : plural}`;
  }
  stepTitle(step) {
    return (
      {
        whole_house: "Whole house",
        rooms: "Selected rooms",
        zones: "Zone cleaning",
      }[step.kind] || step.kind
    );
  }
  stepDescription(step) {
    const area =
      step.kind === "rooms"
        ? (step.rooms || [])
            .map((id) => this.model.rooms[id] || `Room ${id}`)
            .join(" → ") || "Choose rooms in cleaning order"
        : step.kind === "zones"
          ? this.count(step.zones?.length || 0, "rectangle")
          : "All accessible rooms";
    return `${area} · ${this.count(step.settings?.repeat || 1, "pass", "passes")}`;
  }
  settingsDescription(step) {
    return [
      ["fan_power", "Suction"],
      ["water_box_mode", "Water"],
      ["mop_mode", "Mop route"],
    ]
      .map(([key, label]) => {
        const value = step.settings?.[key],
          name = this.model.mode_options?.[key]?.[value];
        return `${label}: ${name ? name.replaceAll("_", " ") : value == null ? "default" : `device code ${value}`}`;
      })
      .join(" · ");
  }
  timerDescription(timer) {
    try {
      const t =
        typeof timer.param === "string" ? JSON.parse(timer.param) : timer.param;
      const fields = String(t?.cron || "").split(/\s+/);
      const simple =
        fields.length === 5 &&
        /^\d+$/.test(fields[0]) &&
        /^\d+$/.test(fields[1]) &&
        fields[2] === "*" &&
        fields[3] === "*" &&
        /^(?:\*|[0-7](?:,[0-7])*)$/.test(fields[4]);
      const days =
        fields[4] === "*"
          ? "Every day"
          : fields[4]
              ?.split(",")
              .map(
                (d) =>
                  ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][
                    Number(d) % 7
                  ],
              )
              .join(", ");
      return simple
        ? `${t.enabled ? "Enabled" : "Disabled"} · ${fields[1].padStart(2, "0")}:${fields[0].padStart(2, "0")} · ${days} · ${t.timeZoneId || "device timezone"}`
        : "Advanced schedule · inspect Technical details";
    } catch {
      return "Advanced schedule · inspect Technical details";
    }
  }
  details(title, content) {
    return this.el("details", { class: "advanced" }, [
      this.el("summary", {}, [this.icon("settings"), title]),
      ...content,
    ]);
  }
  notice(text, kind = "") {
    return this.el(
      "div",
      { class: `notice ${kind}`, role: kind === "error" ? "alert" : "status" },
      [
        this.icon(kind === "success" ? "check" : "info"),
        this.el("span", { text }),
      ],
    );
  }
  overview() {
    const wrap = this.el("section"),
      routines = this.model.routines || [];
    wrap.append(
      this.el("div", { class: "section-heading" }, [
        this.el("div", {}, [
          this.el("h1", { text: "Your routines" }),
          this.el("p", {
            class: "subtitle",
            text: `${routines.length} routine${routines.length === 1 ? "" : "s"} · Create a cleaning flow that fits your home.`,
          }),
        ]),
        this.action(
          "New routine",
          "add",
          () => this.edit(null),
          false,
          "primary",
        ),
      ]),
    );
    const search = this.input(this.search, () => {}, "search");
    search.setAttribute("placeholder", "Search routines");
    search.setAttribute("aria-label", "Search routines");
    search.oninput = (e) => {
      const value = e.target.value,
        position = e.target.selectionStart;
      this.search = value;
      this.render();
      const replacement = this.shadowRoot.querySelector('input[type="search"]');
      replacement.focus();
      if (position !== null) {
        try {
          replacement.setSelectionRange(position, position);
        } catch {}
      }
    };
    if (routines.length)
      wrap.append(
        this.el("div", { class: "search" }, [this.icon("search"), search]),
      );
    const grid = this.el("div", { class: "routine-grid" });
    const filtered = routines.filter((r) =>
      r.name.toLowerCase().includes(this.search.toLowerCase()),
    );
    for (const r of filtered) {
      const card = this.el("article", { class: "routine-card" }, [
        this.el("div", { class: "row" }, [
          this.el(
            "span",
            { class: "routine-mark", "data-icon": this.routineIcon(r) },
            [this.icon(this.routineIcon(r))],
          ),
          this.el("span", {
            class: `chip ${r.enabled ? "enabled" : ""}`,
            text: r.enabled ? "Enabled" : "Disabled",
          }),
        ]),
        this.el("h2", { text: r.name }),
        this.el("p", {
          class: "subtitle",
          text: r.read_only_reason
            ? "Advanced workflow · view only"
            : `${this.count(r.steps?.length || 0, "cleaning step")} · ${this.count(r.param?.triggers?.length || 0, "schedule")}`,
        }),
        this.el(
          "div",
          { class: "routine-flow" },
          (r.steps || []).map((s) =>
            this.el("span", { class: "flow-chip" }, [
              this.icon(s.kind),
              this.stepTitle(s),
            ]),
          ),
        ),
        this.action(
          r.read_only_reason ? "View routine" : "Edit routine",
          "edit",
          () => this.edit(r),
          false,
          "text-button",
        ),
      ]);
      grid.append(card);
    }
    if (!filtered.length)
      grid.append(
        this.el("div", { class: "empty box" }, [
          this.icon(routines.length ? "search" : "routines"),
          this.el("h2", {
            text: routines.length
              ? "No matching routines"
              : "Your next clean starts here",
          }),
          this.el("p", {
            text: routines.length
              ? "Try another name."
              : "Create a routine, choose areas, then review before saving to Roborock.",
          }),
        ]),
      );
    wrap.append(grid);
    return wrap;
  }
  reviewCard() {
    const { action, data, result } = this.preview;
    const card = this.el("section", { class: "box review" }, [
      this.el("div", { class: "row" }, [
        this.icon(action === "delete" ? "delete" : "check"),
        this.el("h2", {
          text:
            action === "save"
              ? "Ready to save"
              : action === "delete"
                ? "Delete this routine?"
                : "Review task maintenance",
        }),
      ]),
      this.el("p", {
        class: "subtitle",
        text:
          action === "save"
            ? "Check your cleaning flow below. Nothing has been changed yet."
            : action === "delete"
              ? "This removes the routine from the Roborock app. A recovery snapshot is retained."
              : "Experimental: only unreferenced native tasks may be removed. Inspect the technical plan before continuing.",
      }),
    ]);
    if (action === "save") {
      card.append(this.el("h3", { text: data.name }));
      data.steps.forEach((s, i) =>
        card.append(
          this.el("div", { class: "review-step" }, [
            this.el("span", { class: "number", text: i + 1 }),
            this.icon(s.kind),
            this.el("div", {}, [
              this.el("strong", { text: this.stepTitle(s) }),
              this.el("small", { text: this.stepDescription(s) }),
              this.el("small", { text: this.settingsDescription(s) }),
            ]),
          ]),
        ),
      );
      card.append(
        this.notice(
          this.scheduleDirty
            ? "Schedules include your changes. New schedules are disabled by default; enabled schedules may run later."
            : "Existing schedules are preserved unchanged.",
        ),
      );
      const triggers = data.triggers ?? this.original?.param?.triggers ?? [];
      card.append(this.el("h3", { text: "Schedules" }));
      if (!triggers.length)
        card.append(
          this.el("p", {
            class: "subtitle",
            text: "Manual only · no scheduled runs",
          }),
        );
      triggers.forEach((timer) =>
        card.append(
          this.el("p", { class: "schedule-review" }, [
            this.icon("calendar"),
            this.timerDescription(timer),
          ]),
        ),
      );
      const plan = result.plan || {};
      if (typeof plan.expected_enabled === "boolean")
        card.append(
          this.notice(
            `After saving: ${plan.expected_enabled ? "enabled" : "disabled"} in Roborock. Saving itself never starts cleaning.`,
          ),
        );
      if (Array.isArray(plan.tasks) || Array.isArray(plan.reused_tasks))
        card.append(
          this.el("p", {
            class: "subtitle",
            text: `Saved tasks: ${plan.reused_tasks?.length || 0} reused · ${plan.tasks?.length || 0} planned registrations. See technical details for the exact plan.`,
          }),
        );
    }
    card.append(
      this.details("Technical details · exact server preview", [
        this.el("pre", { text: JSON.stringify(result, null, 2) }),
      ]),
      this.el("div", { class: "footer" }, [
        this.action("Cancel preview", "back", () => {
          this.preview = null;
          this.stage = "cleaning";
          this.render();
        }),
        this.action(
          "Confirm and apply",
          action === "delete" ? "delete" : "check",
          () => this.commit(),
          !this.model.writes_enabled ||
            this.model.writes_uncertain ||
            this.pendingJobs().length > 0,
          action === "delete" ? "danger" : "primary",
        ),
      ]),
    );
    return card;
  }
  editor() {
    const wrap = this.el("section", { class: "editor" });
    wrap.append(
      this.el("div", { class: "editor-toolbar row" }, [
        this.action(
          "All routines",
          "back",
          () => this.closeEditor(),
          false,
          "text-button",
        ),
        ...(this.draft?.routine_id || this.readonly
          ? [
              this.action(
                "Delete routine",
                "delete",
                () => this.previewAction("delete"),
                false,
                "icon-button destructive",
              ),
            ]
          : []),
      ]),
      this.el("div", { class: "section-heading" }, [
        this.el("div", {}, [
          this.el("h1", { class: "editor-title" }, [
            this.icon(
              this.routineIcon(
                this.draft
                  ? { ...this.draft, id: this.draft.routine_id }
                  : this.readonly,
              ),
            ),
            this.original ? this.original.name : "New routine",
          ]),
          this.el("p", {
            class: "subtitle",
            text: "Choose the clean. Set a schedule. Review before saving.",
          }),
        ]),
      ]),
    );
    wrap.append(this.iconSettings());
    if (this.readonly) {
      wrap.append(
        this.notice(this.readonly.read_only_reason),
        this.details("Original workflow", [
          this.el("pre", {
            text: JSON.stringify(this.readonly.param, null, 2),
          }),
        ]),
      );
      if (this.preview) wrap.append(this.reviewCard());
      return wrap;
    }
    const tabs = this.el("nav", {
      class: "stages",
      "aria-label": "Routine editing steps",
    });
    [
      ["cleaning", "Cleaning", "whole_house"],
      ["schedule", "Schedule", "calendar"],
      ["review", "Review", "check"],
    ].forEach(([id, label, icon], i) => {
      const button = this.action(
        `${i + 1}. ${label}`,
        icon,
        () => {
          this.stage = id;
          this.render();
        },
        false,
        this.stage === id ? "selected" : "",
      );
      if (this.stage === id) button.setAttribute("aria-current", "step");
      tabs.append(button);
    });
    wrap.append(tabs);
    if (this.stage === "cleaning") {
      const identity = this.el("section", { class: "box" }, [
        this.field(
          "Routine name",
          this.input(this.draft.name, (v) => {
            this.draft.name = v;
            this.invalidate();
          }),
        ),
      ]);
      if (!this.draft.routine_id)
        identity.append(
          this.el("label", { class: "check-row" }, [
            this.el("input", {
              type: "checkbox",
              checked: this.draft.enabled,
              disabled: this.busy,
              onchange: (e) => {
                this.draft.enabled = e.target.checked;
                this.invalidate();
              },
            }),
            this.el("span", {}, [
              "Enable in Roborock",
              this.el("small", {
                text: "New routines are disabled by default. Saving does not start cleaning.",
              }),
            ]),
          ]),
        );
      if (this.draft.routine_id && !this.original.enabled)
        identity.append(
          this.el("label", { class: "check-row notice" }, [
            this.el("input", {
              type: "checkbox",
              checked: this.draft.allow_auto_enable,
              disabled: this.busy,
              onchange: (e) => {
                this.draft.allow_auto_enable = e.target.checked;
                this.invalidate();
              },
            }),
            "I allow Roborock to re-enable this disabled routine when its workflow is edited.",
          ]),
        );
      wrap.append(
        identity,
        this.el("div", { class: "section-heading compact" }, [
          this.el("h2", { text: "Cleaning sequence" }),
          this.el("small", { text: "Runs from top to bottom" }),
        ]),
      );
      this.draft.steps.forEach((s, i) => wrap.append(this.stepCard(s, i)));
      wrap.append(
        this.action(
          "Add cleaning step",
          "add",
          () => {
            this.draft.steps.push(this.newStep());
            this.openStep = this.draft.steps.length - 1;
            this.invalidate();
            this.render();
          },
          false,
          "outlined",
        ),
      );
      wrap.append(
        this.details("Repair options", [
          this.el("label", { class: "check-row" }, [
            this.el("input", {
              type: "checkbox",
              checked: this.draft.rebuild_tasks || false,
              disabled: this.busy,
              onchange: (e) => {
                this.draft.rebuild_tasks = e.target.checked;
                this.invalidate();
              },
            }),
            "Rebuild missing/unverified saved tasks. Only use for intentional repair; this may allocate new native slots.",
          ]),
        ]),
      );
      wrap.append(
        this.el("div", { class: "footer" }, [
          this.action("Cancel", "back", () => this.closeEditor()),
          this.action(
            "Next: Schedule",
            "next",
            () => {
              this.stage = "schedule";
              this.render();
            },
            false,
            "primary",
          ),
        ]),
      );
    } else if (this.stage === "schedule") {
      wrap.append(
        this.notice(
          "Optional: run manually from Roborock, or add a weekly schedule. Existing schedules stay unchanged unless you edit them.",
        ),
        this.scheduleCards(),
        this.details("Advanced schedule JSON", [
          this.el("textarea", {
            rows: 10,
            value: this.scheduleText,
            disabled: this.busy,
            "aria-label": "Schedule JSON",
            onchange: (e) => {
              this.scheduleText = e.target.value;
              this.scheduleDirty = true;
              this.invalidate();
            },
          }),
        ]),
        this.el("div", { class: "footer" }, [
          this.action("Back: Cleaning", "back", () => {
            this.stage = "cleaning";
            this.render();
          }),
          this.action(
            "Review changes",
            "next",
            () => this.previewAction("save"),
            false,
            "primary",
          ),
        ]),
      );
    } else if (this.preview) wrap.append(this.reviewCard());
    else
      wrap.append(
        this.el("section", { class: "box empty" }, [
          this.icon("check"),
          this.el("h2", { text: "Review your changes" }),
          this.el("p", {
            text: "Generate a fresh preview to validate your routine against the current map and saved tasks.",
          }),
          this.action(
            "Review changes",
            "check",
            () => this.previewAction("save"),
            false,
            "primary",
          ),
        ]),
      );
    return wrap;
  }
  maintenance() {
    const content = [
      this.el("p", {
        class: "subtitle",
        text: "Experimental maintenance. Reconciliation preserves tasks referenced by every routine, including disabled and scheduled routines. Never retry an unknown write outcome.",
      }),
      this.action("Preview task reconciliation", "settings", () =>
        this.previewAction("reconcile"),
      ),
    ];
    for (const j of Object.values(this.model.jobs || {}).reverse()) {
      const box = this.details(`${j.action}: ${j.status}`, [
        this.el("pre", { text: JSON.stringify(j, null, 2) }),
      ]);
      if (["in_progress", "partial_or_unknown_do_not_retry"].includes(j.status))
        box.append(
          this.button("Acknowledge after reviewing current state", () => {
            if (
              !window.confirm(
                "Have you inspected this job and refreshed robot/cloud state? This records your review, not a retry or undo.",
              )
            )
              return;
            if (!this.discard()) return;
            this.work(async () => {
              await this.api("acknowledge", {
                device_id: this.device,
                job_id: j.job_id,
                expected_revision: this.model.revision,
                dry_run: false,
                confirm: true,
              });
              await this.load();
            }, true);
          }),
        );
      content.push(box);
    }
    const details = this.details(
      "Advanced maintenance & recovery jobs",
      content,
    );
    details.classList.add("maintenance", "box");
    if (this.pendingJobs().length) details.open = true;
    return details;
  }
  render() {
    if (!this.shadowRoot) return;
    const style = this.el("style", {
      text: `
      :host{display:block;color:var(--primary-text-color,#212121);background:var(--primary-background-color,#fafafa);font:14px/1.5 var(--ha-font-family-body,Roboto,Arial,sans-serif);min-height:100vh;--rr-primary:var(--primary-color,#03a9f4);--rr-card:var(--card-background-color,#fff);--rr-line:var(--divider-color,#e0e0e0);--rr-muted:var(--secondary-text-color,#727272)}
      *{box-sizing:border-box}h1,h2,h3,h4,p{margin:0}h1{font-size:26px;font-weight:500;line-height:1.3}h2{font-size:20px;font-weight:500}h3{font-size:17px;font-weight:500}h4{font-size:16px}p{margin:10px 0}header{height:64px;display:flex;align-items:center;gap:12px;padding:0 24px;border-bottom:1px solid var(--rr-line);background:var(--rr-card);position:sticky;top:0;z-index:10}header .icon{width:30px;height:30px;color:var(--rr-primary)}header h2{font-size:20px}.header-chip{margin-left:auto;color:var(--rr-muted);font-size:12px}
      main{max-width:1152px;margin:auto;padding:24px 32px 48px}.toolbar,.row,.section-heading,.footer{display:flex;align-items:center;gap:12px}.toolbar{margin-bottom:24px}.toolbar .field{margin:0;min-width:220px}.toolbar>button{margin-top:20px}.grow{flex:1;min-width:0}.section-heading{justify-content:space-between;margin:16px 0 24px}.section-heading.compact{margin:24px 0 12px}.subtitle,small{color:var(--rr-muted)}small{display:block;font-size:12px}.subtitle{margin:6px 0 0}.box,.routine-card,.step-accordion{background:var(--rr-card);border:1px solid var(--rr-line);border-radius:var(--ha-card-border-radius,12px);box-shadow:var(--ha-card-box-shadow,none)}.box{padding:24px;margin:16px 0}.routine-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:16px;margin-top:20px}.routine-card{padding:20px;display:flex;flex-direction:column;min-width:0}.routine-card h2{margin-top:18px;overflow-wrap:anywhere}.routine-card .row{justify-content:space-between}.routine-mark{display:grid;place-items:center;width:48px;height:48px;background:var(--secondary-background-color,#f0f7fb);border-radius:50%;color:var(--rr-primary)}.routine-mark .icon{width:28px;height:28px}.chip{display:inline-flex;align-items:center;font-size:12px;border-radius:20px;background:var(--secondary-background-color,#eee);padding:4px 10px;color:var(--rr-muted)}.chip.enabled{color:var(--success-color,#2e7d32);background:color-mix(in srgb,var(--success-color,#4caf50) 12%,transparent)}.routine-flow{display:flex;gap:6px;flex-wrap:wrap;margin:18px 0;flex:1}.flow-chip{display:flex;gap:6px;align-items:center;font-size:12px;color:var(--rr-muted);background:var(--secondary-background-color,#f5f5f5);border-radius:6px;padding:4px 8px}.flow-chip .icon{width:16px;height:16px}
      button,input,select,textarea{font:inherit;color:inherit}button{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:44px;padding:10px 16px;border:1px solid transparent;background:transparent;color:var(--rr-primary);border-radius:22px;cursor:pointer;font-weight:500;line-height:1.3}button:hover:not(:disabled){background:color-mix(in srgb,var(--rr-primary) 9%,transparent)}button:disabled{opacity:.45;cursor:default}button.primary{background:var(--rr-primary);color:var(--text-primary-color,#fff)}button.primary:hover:not(:disabled){filter:brightness(.93);background:var(--rr-primary)}button.outlined{border-color:var(--rr-line)}button.danger{background:var(--error-color,#db4437);color:#fff}button.destructive{color:var(--error-color,#db4437)}button.text-button{padding-left:8px;padding-right:8px}.routine-card>button{align-self:flex-start}.icon{display:inline-block;width:24px;height:24px;flex-shrink:0;fill:currentColor;vertical-align:middle}button:focus-visible,summary:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible{outline:2px solid var(--rr-primary);outline-offset:3px}input:not([type=checkbox]),select,textarea{width:100%;min-height:48px;padding:12px;border:1px solid var(--rr-line);border-radius:8px;background:var(--rr-card);min-width:0}input[type=checkbox]{accent-color:var(--rr-primary);width:20px;height:20px;flex-shrink:0}.field{display:flex;flex-direction:column;gap:6px;margin:12px 0;min-width:0}.field>span{font-size:12px;color:var(--rr-muted)}.search{display:flex;align-items:center;gap:12px;border:1px solid var(--rr-line);border-radius:28px;background:var(--rr-card);padding:0 16px;max-width:420px}.search input{border:0;background:transparent}.search>.icon{color:var(--rr-muted)}.empty{grid-column:1/-1;text-align:center;padding:48px 24px}.empty>.icon{width:48px;height:48px;color:var(--rr-primary);margin-bottom:16px}.empty h2{margin:8px 0}
      .editor{max-width:944px;margin:auto;padding:24px;background:var(--rr-card);border:1px solid var(--rr-line);border-radius:var(--ha-card-border-radius,12px);box-shadow:var(--ha-card-box-shadow,none)}.editor-title{display:flex;align-items:center;gap:12px;overflow-wrap:anywhere}.editor-title>.icon{color:var(--rr-primary);width:28px;height:28px}.icon-settings{margin-bottom:24px}.configured-map{border:1px solid var(--rr-line);border-radius:12px;padding:12px;flex-wrap:wrap}.configured-map>.icon{color:var(--rr-primary)}a{color:var(--rr-primary)}.stages{display:flex;border-bottom:1px solid var(--rr-line);margin-bottom:24px}.stages button{flex:1;border-radius:0;min-height:60px;color:var(--rr-muted);border-bottom:3px solid transparent}.stages .selected{color:var(--rr-primary);border-bottom-color:var(--rr-primary)}.step-accordion{margin:12px 0;overflow:hidden}.step-accordion>summary{display:flex;align-items:center;gap:12px;padding:18px 20px;list-style:none;min-height:76px}.step-accordion>summary::-webkit-details-marker{display:none}.step-accordion>summary>.icon{color:var(--rr-primary)}.step-accordion[open]>summary{border-bottom:1px solid var(--rr-line)}.step-accordion[open]>summary>.icon:last-child{transform:rotate(180deg)}.number{display:grid;place-items:center;background:var(--secondary-background-color,#eef5fa);color:var(--rr-primary);border-radius:50%;width:28px;height:28px;flex-shrink:0;font-size:13px;font-weight:500}.step{padding:20px}.step>.row{flex-wrap:wrap}.step .row h3{flex:1}.step .row button{padding:8px 12px}.settings{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px 16px;margin-top:16px}.zone-row{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;align-items:end}.zone-row>p,.zone-row>button{grid-column:1/-1}.rooms{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.rooms label{display:flex;align-items:center;gap:8px;padding:10px 14px;border:1px solid var(--rr-line);border-radius:24px;min-height:44px;cursor:pointer}.rooms label:has(input:checked){border-color:var(--rr-primary);background:color-mix(in srgb,var(--rr-primary) 9%,transparent)}.check-row{display:flex;align-items:center;gap:12px;min-height:48px}.check-row small{margin-top:4px}.footer{justify-content:space-between;position:sticky;bottom:0;z-index:5;background:var(--rr-card);padding:16px;margin:24px -1px 0;border-top:1px solid var(--rr-line);border-radius:0 0 12px 12px}.notice{display:flex;gap:12px;align-items:flex-start;padding:16px;background:var(--secondary-background-color,#edf6fc);border-radius:12px;margin:16px 0;overflow-wrap:anywhere}.notice>.icon{color:var(--rr-primary)}.notice.error{color:var(--error-color,#b71c1c);background:color-mix(in srgb,var(--error-color,#db4437) 10%,var(--rr-card))}.notice.error>.icon{color:inherit}.notice.success{color:var(--success-color,#2e7d32)}.review-step{display:flex;align-items:center;gap:16px;padding:16px 0;border-bottom:1px solid var(--rr-line)}.review-step>.icon{color:var(--rr-primary)}.review-step small{margin-top:4px}details{margin:12px 0}summary{cursor:pointer;min-height:44px}details.advanced>summary{display:flex;align-items:center;gap:10px;color:var(--rr-muted);font-size:13px}details.advanced>summary::after{content:'⌄';margin-left:auto}.advanced{border-top:1px solid var(--rr-line);padding-top:12px}.maintenance{margin-top:40px}textarea{font-family:monospace;min-height:100px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.6 monospace}.map{position:relative;margin:12px auto;max-width:650px}.map img{display:block;width:100%}.map canvas{position:absolute;inset:0;width:100%;height:100%;touch-action:none}.busy{height:3px;background:var(--rr-primary);animation:pulse 1s infinite alternate}@keyframes pulse{to{opacity:.3}}@media(prefers-reduced-motion:reduce){.busy{animation:none}}
      .manager-tabs{border-bottom:1px solid var(--rr-line);padding-bottom:16px;margin-bottom:24px}.manager-tabs .selected{background:color-mix(in srgb,var(--rr-primary) 10%,transparent)}.backup-layout{display:grid;grid-template-columns:300px minmax(0,1fr);gap:20px}.backup-create{display:flex;align-items:center;gap:16px;flex-wrap:wrap}.backup-create .field{flex:1;min-width:180px}.backup-create small{flex-basis:100%}.backup-item{display:flex;width:100%;text-align:left;align-items:flex-start;border:1px solid var(--rr-line);border-radius:12px;margin:8px 0;padding:16px;color:var(--primary-text-color);background:var(--rr-card)}.backup-item.selected{border-color:var(--rr-primary);background:color-mix(in srgb,var(--rr-primary) 8%,var(--rr-card))}.backup-item>.icon{color:var(--rr-primary)}.backup-item small{margin-top:4px}.backup-list{max-height:700px;overflow:auto}.backup-id{overflow-wrap:anywhere;margin:12px 0}.restore-review .footer{position:static;flex-wrap:wrap}.backup-screen h2,.backup-item strong{overflow-wrap:anywhere}.backup-screen h3{margin-top:20px}
      .editor-toolbar{justify-content:space-between}
      button.icon-button{width:44px;height:44px;padding:10px}button.icon-button>span{display:none}
      .area-choices{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:16px 0}.area-choices .area{flex-direction:column;border:1px solid var(--rr-line);border-radius:12px;padding:16px 8px;color:var(--rr-muted)}.area-choices .selected{color:var(--rr-primary);border-color:var(--rr-primary);background:color-mix(in srgb,var(--rr-primary) 8%,transparent)}.room-order{border-bottom:1px solid var(--rr-line);padding:4px 0}.room-move>span{display:none}.schedule-review{display:flex;align-items:center;gap:12px}.schedule-review>.icon{color:var(--rr-primary)}
      @media(max-width:800px){.backup-layout{grid-template-columns:1fr}.backup-list{max-height:300px}}
      @media(max-width:600px){.editor{padding:12px}.configured-map a{min-height:44px;display:flex;align-items:center}header{padding:0 16px}main{padding:16px 16px 32px}.header-chip{display:none}.toolbar{gap:4px}.toolbar .field{min-width:0;flex:1}.section-heading{align-items:flex-start;gap:12px;flex-wrap:wrap}h1{font-size:24px}.routine-grid{grid-template-columns:1fr}.box{padding:16px}.stages button{font-size:12px;gap:6px;padding:10px 4px}.stages .icon{width:20px;height:20px}.step{padding:16px}.step-accordion>summary{padding:14px 12px;gap:8px}.zone-row{grid-template-columns:repeat(2,minmax(0,1fr))}.footer{padding:12px 4px;gap:4px}.footer button{padding:10px 12px}.settings{gap:4px 10px}.review-step{gap:10px}.notice{padding:14px}.search{max-width:none}}
    `,
    });
    const header = this.el("header", {}, [
      this.icon("routines"),
      this.el("h2", { text: "Roborock Routines" }),
      this.el("span", { class: "header-chip", text: "Routine manager" }),
    ]);
    if (customElements.get("ha-menu-button")) {
      const menu = this.el("ha-menu-button");
      menu.hass = this._hass;
      menu.narrow = this.narrow;
      header.prepend(menu);
    }
    const root = this.el("main");
    root.append(
      this.el("div", { class: "toolbar" }, [
        this.field(
          "Vacuum",
          this.select(
            this.device,
            this.devices.map((d) => [d.device_id, d.name]),
            (v) => {
              if (!this.discard()) {
                this.render();
                return;
              }
              this.device = v;
              this.model = this.backupLibrary = this.backupPreview = null;
              this.draft = this.readonly = null;
              this.backupSelected = "";
              this.backupNotice = "";
              this.restoreUncertain = false;
              this.work(() => this.refreshDevice());
            },
          ),
        ),
        this.action("Refresh", "refresh", () => {
          if (this.discard()) this.work(() => this.refreshDevice());
        }),
      ]),
    );
    if (this.busy)
      root.append(
        this.el("div", {
          class: "busy",
          role: "progressbar",
          "aria-label": "Loading Roborock data",
        }),
        this.el("p", {
          role: "status",
          text: "Working… Wait for the result; do not repeat an operation after a timeout.",
        }),
      );
    if (this.error)
      root.append(
        this.notice(
          this.error +
            (this.model?.writes_uncertain
              ? " Refresh and inspect recovery jobs before another write."
              : ""),
          "error",
        ),
      );
    if (this.devices.length || this.model)
      root.append(
        this.el(
          "nav",
          {
            class: "manager-tabs row",
            "aria-label": "Routine manager sections",
          },
          [
            this.action(
              "Routines",
              "routines",
              () => {
                if (this.busy || !this.discard()) return;
                this.view = "routines";
                this.backupPreview = null;
                if (!this.model && this.device) this.work(() => this.load());
                else this.render();
              },
              false,
              this.view === "routines" ? "outlined selected" : "",
            ),
            this.action(
              "Backups",
              "backup",
              () => this.openBackups(),
              false,
              this.view === "backups" ? "outlined selected" : "",
            ),
          ],
        ),
      );
    if (this.view === "backups") {
      root.append(this.backupScreen());
      this.shadowRoot.replaceChildren(style, header, root);
      return;
    }
    if (!this.model) {
      root.append(
        this.notice(
          this.devices.length
            ? "Loading routines…"
            : "No loaded companion devices. Add the integration in Devices & services.",
        ),
      );
      this.shadowRoot.replaceChildren(style, header, root);
      return;
    }
    if (!this.model.writes_enabled)
      root.append(
        this.notice(
          "Read-only mode. To save changes, enable “Allow experimental routine writes” in the integration’s Options.",
        ),
      );
    if (this.model.warning) root.append(this.notice(this.model.warning));
    if (this.model.writes_uncertain)
      root.append(
        this.notice(
          "The last write has an unknown outcome. Do not retry. Refresh, then review Advanced maintenance & recovery jobs.",
          "error",
        ),
      );
    if (this.pendingJobs().length)
      root.append(
        this.notice(
          `${this.count(this.pendingJobs().length, "recovery job")} needs attention. Review Backups recovery jobs or Advanced maintenance before applying another change.`,
          "error",
        ),
      );
    if (this.lastResult)
      root.append(
        this.notice(
          `Last operation verified. Job: ${this.lastResult.job_id || "local review"}`,
          "success",
        ),
      );
    root.append(this.draft || this.readonly ? this.editor() : this.overview());
    if (
      this.preview &&
      this.preview.action === "reconcile" &&
      !this.draft &&
      !this.readonly
    )
      root.append(this.reviewCard());
    root.append(
      this.maintenance(),
      this.el("p", {
        class: "subtitle",
        text: "Saving never starts cleaning. Enabled schedules may run later. Every change requires a fresh preview and confirmation.",
      }),
    );
    this.shadowRoot.replaceChildren(style, header, root);
  }
}
if (!customElements.get("roborock-routines-panel"))
  customElements.define("roborock-routines-panel", RoborockRoutinesPanel);
