"use strict";
const $ = (id) => document.getElementById(id);
let meta, pending = 0;

/* Builds elements from text only, so nothing from a record or tool can run as code. */
function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && k !== "list") el[k] = v;
    else el.setAttribute(k, v);
  }
  el.append(...kids.flat(3).filter((x) => x !== null && x !== undefined && x !== false));
  return el;
}

async function api(path, body, method) {
  const res = await fetch("/api" + path, body ? { method: method || "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  const data = await res.json();
  if (res.status === 401 && data.sign_in && path !== "/sign-in") signIn();
  if (!res.ok) throw new Error(data.error || "Something went wrong");
  return data;
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text; $("toast").classList.add("on");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => $("toast").classList.remove("on"), 6000);
}

/* A button that shows progress and reports a failure instead of hiding it. */
function action(label, fn, props = {}) {
  return h("button", { type: "button", ...props, onclick: async (e) => {
    const b = e.currentTarget; b.disabled = true; b.setAttribute("aria-busy", "true");
    try { await fn(); } catch (err) { toast(err.message); }
    finally { b.disabled = false; b.removeAttribute("aria-busy"); }
  } }, label);
}

const words = (s) => s === "ok" ? "OK" : String(s).replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
const NAMES = { mpn: "Part number", unit_cost_inr: "Unit cost (INR)", unit_mass_g: "Unit mass (g)", mass_kg: "Mass (kg)", weighed_mass_kg: "Weighed mass (kg)", tolerance_pct: "Tolerance (%)", x_mm: "X (mm)", y_mm: "Y (mm)", z_mm: "Z (mm)", gcs_version: "Ground station version", log_sha256: "Log SHA-256", auto_key: "Check key", duration_min: "Duration (min)", sha256: "SHA-256", uin: "UIN",
  takeoff_mass_kg: "Take-off mass (kg)", propeller_diameter_m: "Propeller diameter (m)", motor_efficiency: "Motor efficiency (0 to 1)", esc_efficiency: "ESC efficiency (0 to 1)", figure_of_merit: "Figure of merit (0 to 1)", max_thrust_per_rotor_n: "Largest thrust of one rotor (N)", thrust_curve: "Motor test (evidence ID)", altitude_m: "Altitude (m)", temperature_c: "Air temperature (°C)",
  cell_voltage_v: "Cell voltage (V)", battery_capacity_ah: "Battery capacity (Ah)", battery_usable_pct: "Usable battery (%)", battery_resistance_mohm: "Battery resistance (mΩ)", battery_max_a: "Battery current limit (A)", tether_power_w: "Tether power (W)", reserve_min: "Reserve (min)", required_endurance_min: "Required flight time (min)", required_thrust_ratio: "Required thrust-to-weight ratio",
  voltage_v: "Voltage (V)", power_w: "Power (W)", peak_w: "Peak power (W)", duty_pct: "Duty (%)", current_a: "Current (A)", wire_awg: "Wire size (AWG)", length_m: "Length one way (m)", total_inr: "Total (INR)", capacity_ah: "Capacity (Ah)", measured_capacity_ah: "Measured capacity (Ah)", resistance_mohm: "Resistance (mΩ)", min_health_pct: "Lowest health (%)", time_min: "Time (min)", on_hand: "In stock", lead_time_days: "Lead time (days)" };
const name = (k) => NAMES[k] || words(k);
const TONE = { critical: "red", failed: "red", unknown: "red", problem: "red", incident: "red", "over limit": "red", "not better": "red", "at risk": "amber", incomplete: "amber", "no data": "amber", working: "amber", undone: "amber", "not set up": "amber", "within limit": "green", applied: "green", installed: "green", accepted: "green", weighed: "green", "not available": "amber", "waiting for approval": "amber", review_required: "amber", awaiting_approval: "amber", awaiting_decision: "amber", waiting_for_input: "amber", requires_reconciliation: "red", cancel_requested: "amber", insufficient_evidence: "amber", "not shown": "amber", stale: "red", unreachable: "red", "not ready": "amber", reachable: "green", medium: "amber", current: "green", in_service: "green", inspected: "green", error: "red", missing: "red", high: "amber", blocked: "amber", pending: "amber", review: "amber", running: "amber", "in progress": "amber", open: "amber",
  "not met": "red", grounded: "red", due: "red", "not valid": "red", refused: "red", soon: "amber", waiting: "amber", limit: "amber", stopped: "amber", part_received: "amber", quarantined: "amber", contained: "amber", "not known": "amber", "out of date": "amber", ok: "green", valid: "green", "meets its limits": "green", "meets the limit": "green", complete: "green", received: "green", in_use: "green", agreed: "green", reviewed: "green", measured: "green",
  verified: "green", passed: "green", approved: "green", done: "green", ready: "green", closed: "green", released: "green", on: "green", implemented: "green", decided: "green" };
const status = (s) => h("span", { className: `status ${TONE[s] || ""}` }, words(s));
const when = (t) => t ? new Date(t).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";

function table(heads, rows, empty) {
  if (!rows.length) return h("p", { className: "muted" }, empty);
  return h("div", { className: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, heads.map((x) => h("th", { scope: "col", style: rows[0]?.[heads.indexOf(x)]?.className === "num" || rows.some((r) => r[heads.indexOf(x)]?.className === "num") ? "text-align:right" : "" }, x)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => c instanceof HTMLTableCellElement ? c : h("td", {}, c ?? "")))))));
}
const refCell = (i) => h("td", { className: "ref" }, h("button", { type: "button", className: "text", onclick: () => openItem(i.ref) }, i.ref));
const num = (v) => h("td", { className: "num" }, v === undefined || v === null ? "" : Number(v).toLocaleString());
const bar = (title, ...kids) => h("div", { className: "bar" }, h("h1", {}, title), kids);

/* ---- records ---- */
const COLUMNS = {
  requirement: ["area", "method", "source"], task: ["area", "owner", "due", "priority"], milestone: ["area", "due", "exit_criteria"],
  decision: ["area", "choice"], change: ["area", "reason"], issue: ["area", "severity", "source"], risk: ["area", "effect", "severity", "occurrence", "detection", "rpn"],
  test: ["area", "type", "criteria"], part: ["assembly", "mpn", "supplier", "quantity", "stock", "unit_cost_inr", "unit_mass_g"], document: ["group", "number", "revision", "reviewed_by"],
  mass: ["configurations", "mass_kg", "tolerance_pct", "x_mm", "y_mm", "z_mm"], parameter: ["fusion_name", "value", "unit", "minimum", "maximum"],
  aircraft: ["serial_number", "configuration", "firmware_version", "weighed_mass_kg"], component: ["serial_number", "lot", "part", "supplier"],
  release: ["area", "version"], flight: ["date", "location", "configuration", "duration_min", "outcome"], evidence: ["path", "size"],
  design: ["configuration", "takeoff_mass_kg", "rotors"], load: ["rail", "role", "voltage_v", "power_w", "peak_w"], interface: ["from_unit", "to_unit", "type", "connector", "wire_awg"], analysis: ["area", "method", "result", "margin_of_safety"],
  supplier: ["country", "supplies", "lead_time_days"], purchase_order: ["supplier", "expected", "total_inr"], work_instruction: ["area", "revision", "station"], work_order: ["aircraft", "due"], inspection: ["type", "part", "quantity", "accepted_quantity", "inspector"],
  defect: ["found_at", "part", "severity", "cause", "disposition"], instrument: ["serial_number", "measures", "calibration_due"], battery: ["serial_number", "capacity_ah", "max_cycles"], maintenance: ["aircraft", "type", "due", "done_on"],
};
const numeric = new Set(["rpn", "quantity", "unit_cost_inr", "unit_mass_g", "takeoff_mass_kg", "size", "duration_min", "stock", "mass_kg", "weighed_mass_kg", "tolerance_pct", "x_mm", "y_mm", "z_mm", "value", "minimum", "maximum", "rotors", "voltage_v", "power_w", "peak_w", "wire_awg", "margin_of_safety", "lead_time_days", "total_inr", "accepted_quantity", "capacity_ah", "max_cycles"]);

function cell(item, col) {
  const v = col === "rpn" ? item.rpn : item.data[col];
  if (numeric.has(col) || (item.kind === "risk" && ["severity", "occurrence", "detection"].includes(col))) return num(v);
  return col === "severity" || col === "priority" ? (v ? status(v) : "") : v;
}

async function recordsPage(kind) {
  const spec = meta.kinds[kind], cols = COLUMNS[kind], list = h("div");
  const search = h("input", { type: "search", placeholder: "Search", "aria-label": "Search", oninput: draw });
  const pick = h("select", { "aria-label": "Status", onchange: draw }, h("option", { value: "" }, "Any status"), spec.statuses.map((s) => h("option", { value: s }, words(s))));
  const all = await api(`/items?kind=${kind}`);
  function draw() {
    const q = search.value.toLowerCase();
    let shown = all.filter((i) => (!pick.value || i.status === pick.value) && JSON.stringify([i.ref, i.title, i.body, i.data]).toLowerCase().includes(q));
    if (kind === "risk") shown = shown.toSorted((a, b) => (b.rpn || 0) - (a.rpn || 0));
    list.replaceChildren(table(["ID", "Title", ...cols.map((c) => c === "rpn" ? "RPN" : name(c)), "Status"],
      shown.map((i) => [refCell(i), i.title, ...cols.map((c) => cell(i, c)), status(i.status)]),
      all.length ? "Nothing matches this filter." : `No ${spec.label.toLowerCase()} yet.`));
  }
  draw();
  const extra = EXTRA[kind] ? await EXTRA[kind](all) : [];
  if (kind === "risk") extra.push(h("p", { className: "muted" }, "RPN is severity × occurrence × detection, each scored from 1 to 10. Records without all three scores have no RPN yet."));
  return [bar(spec.label, search, pick, h("button", { className: "primary", type: "button", onclick: () => kind === "evidence" ? evidenceForm() : editItem(kind) }, "Add")), extra, list];
}

function show(...kids) {
  const d = $("dialog"); d.replaceChildren(...kids.flat(4).filter(Boolean)); if (!d.open) d.showModal(); d.scrollTop = 0;
}
const closeButton = () => h("button", { type: "button", onclick: () => $("dialog").close() }, "Close");

function field(key, spec, value = "") {
  let input;
  if (Array.isArray(spec)) input = h("select", { name: key }, h("option", { value: "" }, "Not set"), spec.map((s) => h("option", { value: s, selected: s === value }, words(s))));
  else if (spec === "score") input = h("input", { name: key, type: "number", min: 1, max: 10, value });
  else input = h("input", { name: key, type: spec === "signed" ? "number" : spec, step: spec === "number" || spec === "signed" ? "any" : "", value });
  return h("label", {}, name(key), input);
}

function editItem(kind, item) {
  const fields = Object.fromEntries(Object.entries(meta.kinds[kind].fields).filter(([, s]) => s !== "system"));
  const form = h("form", { onsubmit: async (e) => {
    e.preventDefault();
    const f = new FormData(form), data = Object.fromEntries(Object.keys(fields).map((k) => [k, f.get(k)]));
    try {
      const saved = item ? await api(`/items/${item.ref}`, { title: f.get("title"), body: f.get("body"), data, rev: item.rev }, "PATCH")
        : await api("/items", { kind, title: f.get("title"), body: f.get("body"), data });
      await openItem(saved.ref); render();
    } catch (err) { toast(err.message); }
  } },
  h("h1", {}, item ? `Edit ${item.ref}` : `Add to ${meta.kinds[kind].label.toLowerCase()}`),
  h("label", {}, "Title", h("input", { name: "title", required: true, value: item?.title || "" })),
  h("label", {}, "Details", h("textarea", { name: "body", value: item?.body || "" })),
  h("div", { className: "fields" }, Object.entries(fields).map(([k, s]) => field(k, s, item?.data[k]))),
  h("div", { className: "bar" }, h("button", { className: "primary" }, "Save"), closeButton()));
  show(form);
}

function evidenceForm(link) {
  const form = h("form", { onsubmit: async (e) => {
    e.preventDefault(); const f = new FormData(form);
    try { const ev = await api("/evidence", { path: f.get("path"), title: f.get("title"), links: link ? [link] : [] }); await openItem(link || ev.ref); render(); }
    catch (err) { toast(err.message); }
  } }, h("h1", {}, "Add evidence"), h("p", {}, "The file stays where it is. Its checksum is recorded, so a later change to the file is noticed."),
  h("label", {}, "File path inside the workspace", h("input", { name: "path", required: true, placeholder: "reports/ground-tests/thrust-01.csv" })),
  h("label", {}, "Title", h("input", { name: "title" })), h("div", { className: "bar" }, h("button", { className: "primary" }, "Add"), closeButton()));
  show(form);
}

async function openItem(ref) {
  let i; try { i = await api(`/items/${ref}`); } catch (e) { return toast(e.message); }
  const spec = meta.kinds[i.kind], locked = spec.locked.includes(i.status);
  const again = async () => { await openItem(ref); render(); }, own = ITEM[i.kind] ? await ITEM[i.kind](i, again) : [];
  const linkTo = h("input", { placeholder: "ID to link, e.g. TST-001", "aria-label": "ID to link" });
  const next = h("select", { "aria-label": "New status" }, spec.statuses.map((s) => h("option", { value: s, selected: s === i.status }, words(s))));
  const note = h("input", { placeholder: "Note (optional)", "aria-label": "Note" });
  show(h("div", { className: "bar" }, h("h1", {}, `${i.ref} ${i.title}`), status(i.status)),
    i.body && h("p", { style: "white-space:pre-wrap" }, i.body),
    table(["Field", "Value"], [...Object.entries(i.data).filter(([k]) => !HIDDEN.has(k)).map(([k, v]) => [name(k), plain(v)]), ...(i.rpn ? [["RPN", String(i.rpn)]] : [])], "No fields filled in yet."), own,
    i.kind !== "evidence" && [h("h2", {}, "Status"), h("div", { className: "bar" }, next, note, action("Change status", async () => { await api(`/items/${ref}/status`, { status: next.value, note: note.value }); await again(); }))],
    h("h2", {}, "Linked records"),
    table(["ID", "Title", "Status", ""], i.links.map((l) => [refCell(l), l.title, status(l.status), action("Unlink", async () => { await api(`/items/${ref}/link`, { to: l.ref, remove: true }); await again(); })]), "No links yet."),
    h("div", { className: "bar" }, linkTo, action("Link", async () => { await api(`/items/${ref}/link`, { to: linkTo.value.trim().toUpperCase() }); await again(); }),
      i.kind !== "evidence" && h("button", { type: "button", onclick: () => evidenceForm(ref) }, "Add evidence")),
    h("h2", {}, "History"),
    table(["When", "Who", "What"], i.history.map((x) => [when(x.ts), x.actor, x.action === "status" ? `${words(x.detail.from)} to ${x.detail.to.replaceAll("_", " ")}${x.detail.note ? `: ${x.detail.note}` : ""}` : words(x.action)]), ""),
    h("div", { className: "bar", style: "margin:16px 0 0" }, !locked && h("button", { type: "button", className: "primary", onclick: () => editItem(i.kind, i) }, "Edit"),
      locked && i.kind !== "evidence" && h("span", { className: "muted" }, "Locked. Change the status to reopen it."),
      i.kind === "aircraft" && action("Make build record", async () => { const r = await api(`/aircraft/${ref}/record`, {}); show(h("h1", {}, "Build record"), files(r.files), r.gaps.length > 0 && h("p", {}, `Marked as missing: ${r.gaps.join(", ")}.`), closeButton()); }),
      closeButton()));
}

const fileLink = (path) => h("a", { href: `/api/files?path=${encodeURIComponent(path)}`, download: "" }, path.split("/").pop());
const files = (paths) => h("div", { className: "bar" }, paths.map(fileLink));

/* Sends a file from this computer into the workspace, and returns its path there. */
async function upload(input) {
  if (!input.files.length) throw new Error("Choose a file first");
  const f = input.files[0], res = await fetch(`/api/upload?name=${encodeURIComponent(f.name)}`, { method: "POST", body: f }), data = await res.json();
  if (!res.ok) throw new Error(data.error);
  return data.path;
}

/* ---- extra tools above some record lists ---- */
const EXTRA = {
  async part(all) {
    const [sums, boards] = await Promise.all([api("/bom"), api("/boards")]);
    const design = h("select", { "aria-label": "KiCad design" }, boards.map((b) => h("option", { value: b.path }, b.name))), csv = h("input", { type: "file", accept: ".csv", "aria-label": "Price file" });
    const report = (r) => show(h("h1", {}, "Import result"), table(["What", "Result"], Object.entries(r).map(([k, v]) => [words(k), Array.isArray(v) ? v.join(", ") || "None" : String(v)]), ""), closeButton());
    return [h("section", { className: "panel" }, h("h2", {}, "Import parts"),
      h("div", { className: "bar" }, design, action("Import from KiCad", async () => { report(await api("/bom/kicad", { design: design.value })); render(); }, { disabled: !boards.length }), action("Import from Fusion", () => callTool("aerora", "import_fusion_parts", {}, "Import parts from Fusion"))),
      h("div", { className: "bar", style: "margin:0" }, csv, action("Add prices and stock", async () => { report(await api("/bom/prices", { path: await upload(csv) })); render(); })),
      h("p", { className: "muted" }, "The price file is a CSV with the columns MPN, Unit cost INR, Stock, Supplier and Unit mass g.")),
      all.length > 0 && table(["Assembly", "Lines", "Pieces", "Cost (INR)", "Mass (g)", "Missing data", "Short of stock"], Object.entries(sums).map(([a, t]) => [a, num(t.lines), num(t.pieces), num(t.cost_inr), num(t.mass_g),
        t.no_cost || t.no_mass || t.no_quantity ? h("span", { className: "amber" }, `${t.no_cost} without cost, ${t.no_mass} without mass, ${t.no_quantity} without quantity. Totals are too low.`) : "None", t.short.join(", ") || "None recorded"]), ""), h("h2", {}, "Parts")];
  },
  async flight() {
    const tests = await api("/items?kind=test"), log = h("input", { type: "file", accept: ".csv,.tlog,.bin,.ulg", "aria-label": "Flight log" });
    const test = h("select", { "aria-label": "Test" }, h("option", { value: "" }, "No test"), tests.map((t) => h("option", { value: t.ref }, `${t.ref} ${t.title}`)));
    return [h("section", { className: "panel" }, h("h2", {}, "Import a flight log"), h("div", { className: "bar" }, log, test, action("Import and check", async () => {
      const r = await api("/flights/import", { path: await upload(log), tests: test.value ? [test.value] : [] });
      show(h("h1", {}, `${r.flight}: ${r.outcome || (Object.keys(r.problems).length ? "Problems found" : "No problem found")}`), table(["Problem", "Severity", "What happened", "At"], Object.entries(r.problems).map(([k, p]) => [k, status(p.severity), p.detail, `${p.at_s} s`]), "None."),
        h("p", {}, `Checked: ${r.checked.join(", ") || "nothing"}.`), r.not_in_log.length > 0 && h("p", { className: "amber" }, `This log has no data to check: ${r.not_in_log.join(", ")}.`), closeButton()); render();
    }, { className: "primary" })), h("p", { className: "muted" }, "CSV, MAVLink telemetry (.tlog), ArduPilot (.bin) and PX4 (.ulg) logs. The limits are starting values in config/flight_analysis.json. Set them for your aircraft."))];
  },
  aircraft: async () => [h("p", {}, "One record for each aircraft. Link its serialised components, tests, flights and issues to it. It can only be released when all of them are in order.")],
  parameter: async () => [h("p", {}, "The values here can be sent to Fusion. Each name must match a user parameter in the Fusion design, and each needs a minimum and a maximum."),
    h("div", { className: "bar" }, action("Update the Fusion model", async () => { const { cad } = await api("/automation"); if (!Object.keys(cad.table).length) throw new Error("Add a parameter with a value and a unit first"); await callTool("aerora", "update_cad", { parameters: cad.table }, "Update the model from the parameter table"); }, { className: "primary" }))],
};

/* ---- pages ---- */
async function overviewPage() {
  const o = await api("/overview"), ready = o.dgca.filter((g) => g.state === "ready").length;
  return [bar("Overview", action("Refresh", render)),
    o.audit_broken_at && h("div", { className: "note" }, h("b", { className: "red" }, "The audit log was altered. "), `The first entry that does not match is number ${o.audit_broken_at}.`),
    o.unknown_runs > 0 && h("div", { className: "note" }, h("b", { className: "red" }, "Check these tools. "), `${o.unknown_runs} calls ended without an answer and may have taken effect. `, h("a", { href: "#approvals" }, "See the calls")),
    h("div", { className: "facts" }, [[o.pending, "waiting for approval"], [o.overdue.length, "overdue tasks"], [o.open_issues, "open issues"], [`${o.verified} of ${o.requirements}`, "requirements verified"], [`${o.tasks_done} of ${o.tasks}`, "tasks done"], [`${ready} of ${o.dgca.length}`, "DGCA groups ready"]].map(([n, t]) => h("span", {}, h("b", {}, String(n)), ` ${t}`))),
    h("h2", {}, "Serious open issues"),
    table(["ID", "Issue", "Area", "Severity", "Status"], o.issues.map((i) => [refCell(i), i.title, i.data.area, status(i.data.severity), status(i.status)]), "None open."),
    h("div", { className: "cols" },
      h("section", {}, h("h2", {}, "Decisions waiting for you"), table(["ID", "Decision"], o.decisions.map((d) => [refCell(d), d.title]), "None waiting.")),
      h("section", {}, h("h2", {}, "Work in progress"), table(["ID", "Task", "Status"], o.doing.map((t) => [refCell(t), t.title, status(t.status)]), "No task has been started. Open Tasks to start one."),
        h("h2", {}, "Blocked milestones"), table(["ID", "Milestone", "Why"], o.blocked_milestones.map((m) => [refCell(m), m.title, m.why.join(", ")]), "None that the records show."),
        h("h2", {}, "Milestones"), table(["ID", "Milestone", "Due", "Status"], o.milestones.map((m) => [refCell(m), m.title, m.data.due || "No date", status(m.status)]), "None yet.")))];
}

function runPanel(r) {
  const confirm = h("input", { placeholder: `Type ${r.tool} to confirm`, "aria-label": `Type ${r.tool} to confirm` });
  const decide = async (approve) => { await api(`/runs/${r.id}/decide`, { approve, confirm: confirm.value.trim() }); render(); };
  return h("section", { className: "panel" }, h("h2", {}, `${r.connector}: ${r.tool} `, status(r.status)),
    h("p", {}, `Asked by ${r.requested_by}, ${when(r.created_at)}.`, r.risk === "critical" && h("b", { className: "red" }, " Critical action.")), r.reason && h("p", {}, r.reason),
    h("pre", {}, JSON.stringify(r.args, null, 2)), r.result && h("details", { open: r.status === "running" }, h("summary", {}, r.status === "running" ? "Progress" : "Result"), h("pre", {}, r.result)),
    r.status === "running" && r.connector === "aerora" && action("Stop", async () => { await api(`/runs/${r.id}/cancel`, {}); toast("Stopping. The job cleans up first."); }),
    r.status === "pending" && h("div", { className: "bar" }, r.risk === "critical" && confirm, action("Approve and run", () => decide(true), { className: "primary" }), action("Reject", () => decide(false))));
}

async function approvalsPage() {
  const runs = await api("/runs"); if (runs.some((r) => r.status === "running")) refreshSoon();
  const wait = runs.filter((r) => r.status === "pending"), rest = runs.filter((r) => r.status !== "pending");
  return [bar("Approvals", action("Refresh", render)), h("p", {}, "A tool call that can change something waits here. It runs once, exactly as shown."),
    wait.length ? wait.map(runPanel) : h("p", { className: "muted" }, "Nothing is waiting."),
    h("h2", {}, "Earlier calls"), rest.length ? rest.map(runPanel) : h("p", { className: "muted" }, "No calls yet.")];
}

async function callTool(connector, tool, args, reason) {
  const r = await api("/runs", { connector, tool, args, reason });
  show(runPanel(r), closeButton()); refreshPending();
}

async function toolsDialog(c) {
  show(h("h1", {}, c.label), h("p", {}, "Connecting…"), closeButton());
  const tools = await api(`/connectors/${c.id}/tools`).catch((e) => { show(h("h1", {}, c.label), h("div", { className: "note" }, e.message), h("p", {}, c.setup), closeButton()); });
  if (!tools) return;
  const RISK = { read: "Runs at once", write: "Needs approval", critical: "Critical", deny: "Not allowed" };
  show(h("h1", {}, c.label), tools.map((t) => h("details", { className: "panel" }, h("summary", {}, h("b", {}, t.name), ` (${RISK[t.risk].toLowerCase()})`), h("p", { style: "white-space:pre-wrap" }, t.description), (() => {
    const props = Object.keys(t.input_schema.properties || {}), box = h("textarea", { "aria-label": "Input as JSON", value: JSON.stringify(Object.fromEntries((t.input_schema.required || []).map((k) => [k, ""])), null, 2) });
    return [props.length > 0 && [h("details", {}, h("summary", {}, "Input format"), h("pre", {}, JSON.stringify(t.input_schema, null, 2))), h("label", {}, "Input (JSON)", box)],
      action(t.risk === "read" ? "Run" : "Ask to run", async () => { let args; try { args = JSON.parse(box.value); } catch { throw new Error("The input is not valid JSON"); } await callTool(c.id, t.name, args, "Started from the app"); })];
  })().flat())), closeButton());
  render();
}

function connectorPanel(c) {
  return h("section", { className: "panel" }, h("h2", {}, `${c.label} `, c.enabled ? status(c.state) : h("span", { className: "muted" }, "Turned off")),
    h("p", {}, c.about), c.state !== "on" && h("p", { className: "muted" }, c.setup), c.error && h("p", { className: "red" }, c.error),
    c.enabled && h("div", { className: "bar", style: "margin:0" }, c.actions.map((a) => action(a.label, () => callTool(c.id, a.tool, a.args || {}, a.label))),
      action("All tools", () => toolsDialog(c)), c.state === "on" && action("Disconnect", async () => { await api(`/connectors/${c.id}/stop`, {}); render(); })));
}

const connectorsPage = async () => [bar("Tool connections"), h("p", {}, "Each tool runs over MCP. Turn tools on, set their location or connect another one under Add a tool."), (await api("/connectors")).map(connectorPanel)];

function areaPage(title, area, issueAreas, intro) {
  return async () => {
    const [cs, issues] = await Promise.all([api("/connectors"), api("/items?kind=issue")]);
    const mine = issues.filter((i) => issueAreas.includes(i.data.area) && i.status !== "closed");
    return [bar(title), h("p", {}, intro), cs.filter((c) => c.area === area).map(connectorPanel),
      h("h2", {}, "Open issues"), table(["ID", "Issue", "Severity", "Status"], mine.map((i) => [refCell(i), i.title, status(i.data.severity || "low"), status(i.status)]), "None open.")];
  };
}

async function pcbPage() {
  const [boards, rest] = await Promise.all([api("/boards"), areaPage("PCB design", "pcb", ["esc", "flight-controller", "power"], "")()]);
  const check = (b) => action("Check design", async () => { toast("KiCad is checking the board. This can take a few minutes."); await api("/boards/check", { path: b.path }); render(); }, { disabled: !meta.kicad });
  const result = (b) => !b.check ? "Not checked yet" : h("div", {}, b.check_is_current ? "" : h("b", { className: "amber" }, "Out of date. "), b.check.blockers.length ? h("span", { className: "red" }, b.check.blockers.join(", ")) : h("span", { className: "green" }, "Clean"));
  return [rest[0], h("p", {}, "Fabrication files can only be made from a board whose latest check is clean and matches the current file."),
    !meta.kicad && h("div", { className: "note" }, "KiCad was not found on this computer, so checks and exports are off."),
    table(["Design", "Copper layers", "Parts", "Tracks", "Vias", "Last check", ""], boards.map((b) => b.has_board
      ? [b.name, num(b.summary.copper_layers), num(b.summary.footprints), num(b.summary.tracks), num(b.summary.vias), result(b),
        h("div", { className: "bar", style: "margin:0" }, check(b), action("Make fabrication files", async () => { const r = await api("/boards/fabricate", { path: b.path }); toast(`Saved to ${r.path}`); }, { disabled: !(meta.kicad && b.check_is_current && !b.check.blockers.length) }))]
      : [b.name, "", "", "", "", h("span", { className: "muted" }, "Schematic only, no board file"), ""]), "No KiCad designs in the hardware folder."),
    h("h2", {}, "KiCad connection"), rest.slice(2)];
}

async function gcsPage() {
  const [list, last] = await Promise.all([api("/repos"), api("/builds")]);
  return [bar("Code repositories", action("Refresh", render)), h("p", {}, "Ground station, certification and platform code. Pull requests and CI need the GitHub CLI (gh), signed in."),
    list.map((r) => h("section", { className: "panel" }, h("h2", {}, r.name), r.note && h("p", {}, r.note),
      r.cloned ? h("p", {}, `Branch ${r.branch || "none"}, ${r.uncommitted ?? "unknown"} uncommitted changes` + (r.ahead_behind ? `, ${r.ahead_behind[0]} ahead and ${r.ahead_behind[1]} behind` : "") + "." + (r.last ? ` Last commit ${r.last.commit}, ${when(r.last.date)}: ${r.last.subject}` : ""))
        : h("p", { className: "muted" }, `Not on this computer. Clone it to ${r.path}, next to this folder.`), buildButtons(r, last),
      r.ci?.[0] && h("p", {}, `Latest CI run: ${r.ci[0].name}, ${r.ci[0].conclusion || r.ci[0].status}.`),
      r.pull_requests && table(["Open pull request", "Title"], r.pull_requests.map((p) => [`#${p.number}`, h("a", { href: p.url, target: "_blank", rel: "noreferrer" }, p.title)]), "No open pull requests."),
      r.github && h("a", { href: `https://github.com/${r.github}`, target: "_blank", rel: "noreferrer" }, "Open on GitHub")))];
}

async function dgcaPage() {
  const d = await api("/dgca");
  const n = d.drafts;
  return [bar("DGCA certification", action("Draft all 14 documents", async () => { const r = await api("/dgca/documents", {}); toast(`Drafts are ready. ${r.gaps} gaps are marked.`); render(); }), action("Build evidence pack", async () => { const r = await api("/dgca/pack", {}); toast(`Saved to ${r.path}. ${r.groups_ready} of ${r.groups_total} groups are ready.`); }, { className: "primary" })),
    h("p", {}, "The group list comes from your certification repository. Confirm it with the testing agency before you apply."), h("p", { className: "muted" }, d.notice),
    n && [h("h2", {}, "Latest drafts"), h("p", {}, `Made ${when(n.at)}. ${n.gaps} gaps are marked as missing. `, fileLink(n.gaps_file)), table(["Group", "Document", "Gaps", "Files"], n.documents.map((x) => [x.group, x.name, num(x.gaps), files(x.files)]), ""),
      h("p", { className: "muted" }, "To fill a section, write its text in the group's document record under a line '## Section name', then draft again."), h("h2", {}, "Readiness")],
    table(["Group", "Document", "State", "Records"], d.groups.map((g) => [g.group, h("div", {}, g.name, g.problems.map((p) => h("div", { className: "red" }, p))), status(g.state),
      h("div", {}, g.documents.map((x) => h("div", {}, h("button", { type: "button", className: "text", onclick: () => openItem(x.ref) }, x.ref), ` ${words(x.status)}`)))]), "")];
}

async function auditPage() {
  const a = await api("/audit");
  return [bar("Audit log", action("Export records to Git folder", async () => { const r = await api("/export", {}); toast(`Saved ${r.count} records to ${r.path}. Commit the file to keep it in Git.`); })), h("p", { className: a.broken_at ? "red" : "" }, a.broken_at ? `Entry ${a.broken_at} was altered after it was written.` : "Every entry matches its checksum. This shows edits to old entries; keep a backup to protect against the whole file being replaced."),
    table(["When", "Who", "What", "Record", "Detail"], a.entries.map((e) => [when(e.ts), e.actor, words(e.action), e.ref, h("code", { style: "overflow-wrap:anywhere" }, JSON.stringify(e.detail).slice(0, 220))]), "Nothing yet.")];
}

async function weightPage() {
  const [w, items] = await Promise.all([api("/weight"), recordsPage("mass")]);
  return [bar("Weight and balance"), h("p", {}, `Limit ${w.limit_kg} kg. ${w.limit_source}`),
    table(["Configuration", "Mass (kg)", "Margin (kg)", "Worst case (kg)", "Centre of gravity x, y, z (mm)", "Result"], w.configurations.map((c) => [c.configuration, num(c.mass_kg), num(c.margin_kg), num(c.worst_case_kg), c.cg_mm ? c.cg_mm.join(", ") : "Not known",
      h("div", {}, status(c.verdict), c.problems.map((p) => h("div", { className: "amber" }, p)))]), ""),
    h("p", { className: "muted" }, "The worst case adds each item's tolerance. An item without one counts as 10%. In an item, write the configurations it belongs to, separated by commas, or 'all'."),
    w.unassigned.length > 0 && h("p", { className: "amber" }, `Not in any configuration: ${w.unassigned.join(", ")}.`), w.unknown_configurations.length > 0 && h("p", { className: "amber" }, `Unknown configurations: ${w.unknown_configurations.join(", ")}.`),
    items.flat()];
}

async function progressPage() {
  const p = await api("/progress"), rows = (list, last) => list.map((t) => [refCell(t), t.title, t.owner, t[last]]);
  return [bar("Weekly progress", action("Make the report now", async () => { await api("/progress", {}); render(); }, { className: "primary" })),
    p.last && h("p", {}, `Last report ${when(p.last.at)}: `, fileLink(p.last.files[0]), " ", fileLink(p.last.files[1])),
    h("h2", {}, "Blocked milestones"), table(["ID", "Milestone", "Why"], p.blocked_milestones.map((m) => [refCell(m), m.title, m.why.join(", ")]), "None that the records show. Link tasks, issues and decisions to a milestone to see what blocks it."),
    h("h2", {}, "Overdue tasks"), table(["ID", "Task", "Owner", "Due"], rows(p.overdue, "due"), "None."), p.no_due_date > 0 && h("p", { className: "amber" }, `${p.no_due_date} open tasks have no due date, so they can never show as overdue.`),
    h("h2", {}, "Blocked tasks"), table(["ID", "Task", "Owner", "Blocked by"], rows(p.blocked, "by"), "None."),
    h("h2", {}, "Finished this week"), table(["ID", "Record", "Status"], p.finished.map((t) => [refCell(t), t.title, status(t.status)]), "Nothing yet.")];
}

async function automationPage() {
  const [a, runs] = await Promise.all([api("/automation"), api("/runs")]), active = runs.filter((r) => r.connector === "aerora" && r.status === "running");
  if (active.length || a.autopilot.busy) refreshSoon();
  const flip = (key, on) => action(on ? "Turn off" : "Turn on", async () => { await api("/automation/switches", { [key]: !on }); render(); });
  const start = (label, tool, args, props) => action(label, () => callTool("aerora", tool, args, label), props), f = a.firmware, v = a.vision;
  const purpose = h("select", { "aria-label": "Purpose" }, ["smoke test", "create test set", "train"].map((x) => h("option", { value: x }, words(x))));
  const n = (label, value, min) => h("input", { type: "number", value, min, step: "any", "aria-label": label }), scenes = n("Scenes", 10, 1), seed = n("Seed", 1, 1), usd = n("Budget in US dollars", 5, 1), hours = n("Longest time in hours", 2, 0.5);
  return [bar("Automation", action("Refresh", render)), active.map(runPanel),
    h("section", { className: "panel" }, h("h2", {}, "Check autopilot ", h("span", { className: a.autopilot.on ? "green" : "muted" }, a.autopilot.on ? "On" : "Off")),
      h("p", {}, "Checks a board or the flight model after its file changes, compares the result and updates the issues. It never closes an issue."), !a.autopilot.kicad && h("p", { className: "amber" }, "KiCad was not found on this computer, so boards are not checked."),
      a.autopilot.busy && h("p", {}, `${a.autopilot.busy}…`), a.autopilot.error && h("p", { className: "red" }, a.autopilot.error), flip("autopilot", a.autopilot.on),
      a.autopilot.history.length > 0 && h("details", {}, h("summary", {}, "Recent checks"), table(["When", "What", "Result"], a.autopilot.history.map((x) => [when(x.at), x.what, x.text]), ""))),
    h("section", { className: "panel" }, h("h2", {}, "Board repairs"), h("p", {}, "Ask Claude: \"Repair the ESC board.\" It works on a copy. A better copy waits for your approval, and the original comes back if the final check is worse."),
      table(["Repair", "State", "Better", "Worse"], a.repairs.map((r) => [r.id, status(r.status), r.diff?.better.join(", ") || "", h("span", { className: "red" }, r.diff?.worse.join(", ") || "")]), "No repairs yet.")),
    h("section", { className: "panel" }, h("h2", {}, "Firmware regression"), !f.model && h("p", { className: "amber" }, "Set AERORA_MODEL_PATH to a copy of the flight model, then reopen Aerora."),
      table(["Scenario", "Last result", "Problem"], f.scenarios.map((s) => { const r = f.last?.results.find((x) => x.name === s.name); return [h("div", {}, s.name, h("div", { className: "muted" }, s.about)), status(s.missing ? "not set up" : r ? (f.current ? r.status : "out of date") : "not run"), s.missing ? words(s.missing) : r?.problems.join(", ") || ""]; }), ""),
      h("p", { className: "muted" }, "Set the fault inputs and limits in config/firmware_regression.json, as described in docs/AUTOMATION.md. Code can only be generated after every scenario has passed."),
      h("div", { className: "bar", style: "margin:0" }, start("Run the scenarios", "firmware_regression", {}, { disabled: !f.model }), start("Generate code", "generate_code", {}, { disabled: !(f.current && f.last.passed) }))),
    h("section", { className: "panel" }, h("h2", {}, "Vision pipeline"), v.gpu_on && h("p", { className: "red" }, `The GPU worker is on for run ${v.gpu_on.run}.`),
      h("p", {}, v.champion ? `Current model ${v.champion.model}, mIoU ${v.champion.miou}.` : "No model has been kept yet.", v.test_set ? ` Fixed test set ${v.test_set.dataset}.` : " Create the fixed test set before the first training."),
      h("p", { className: "muted" }, "Real data needs a passed Isaac Sim sensor check. Aerora looks for it before it starts the worker. A smoke test works without it."),
      v.last && h("p", {}, `Last run ${when(v.last.at)}: ${v.last.purpose}, about $${v.last.estimated_usd}. ${v.last.outcome?.why || ""} `, !v.last.worker_stopped && h("b", { className: "red" }, "The worker was not confirmed as stopped. Check AWS.")),
      h("div", { className: "fields" }, h("label", {}, "Purpose", purpose), h("label", {}, "Scenes", scenes), h("label", {}, "Seed", seed), h("label", {}, "Budget (US$)", usd), h("label", {}, "Longest time (hours)", hours)),
      action("Ask to start", () => callTool("aerora", "vision_pipeline", { purpose: purpose.value, scenes: Number(scenes.value), seed: Number(seed.value), budget_usd: Number(usd.value), max_hours: Number(hours.value) }, "Vision pipeline"), { className: "primary" }),
      h("p", { className: "muted" }, "The budget covers the GPU worker's running time, from its list price. AWS storage and data transfer come on top.")),
    h("section", { className: "panel" }, h("h2", {}, "Parametric CAD"), h("p", {}, `${Object.keys(a.cad.table).length} parameters are ready to send. `, h("a", { href: "#parameter" }, "Open the parameter table")),
      a.cad.last && h("p", {}, `Last update of ${a.cad.last.document}: ${a.cad.last.mass_kg.toFixed(3)} kg.`)),
    h("section", { className: "panel" }, h("h2", {}, "Weekly report ", h("span", { className: a.weekly_on ? "green" : "muted" }, a.weekly_on ? "On" : "Off")), h("p", {}, "Written every seven days while Aerora is open. ", h("a", { href: "#progress" }, "Open weekly progress")), flip("weekly", a.weekly_on))];
}

/* Builds a form whose fields keep their type, and saves it. */
function settingsForm(values, labels, save) {
  const inputs = Object.fromEntries(Object.entries(labels).map(([k]) => [k, typeof values[k] === "boolean" ? h("input", { type: "checkbox", checked: values[k] }) : h("input", { type: typeof values[k] === "number" ? "number" : "text", value: values[k] })]));
  return [Object.entries(labels).map(([k, label]) => typeof values[k] === "boolean" ? h("label", { className: "check" }, inputs[k], label) : h("label", {}, label, inputs[k])),
    action("Save", async () => { await save(Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.type === "checkbox" ? i.checked : i.type === "number" ? Number(i.value) : i.value.trim()]))); toast("Saved"); render(); }, { className: "primary" })];
}

async function alertsPage() {
  const a = await api("/alerts"), save = (v) => api("/alerts", v);
  return [bar("Alerts", action("Send a test alert", async () => { await api("/alerts/test", {}); toast("The test alert was sent."); }, { disabled: !(a.phone || a.email) })),
    h("p", {}, "Aerora sends an alert when an approval is waiting, a job fails or a board check gets worse. The message never contains design details."), a.last_error && h("div", { className: "note" }, `The last alert failed. ${a.last_error}`), a.last_sent && h("p", {}, `Last alert sent ${when(a.last_sent)}.`),
    h("section", { className: "panel" }, h("h2", {}, "Phone"), h("p", {}, "Install the free ntfy app, turn this on, save, then subscribe to the topic shown here. Treat the topic like a password: anyone who knows it can read the alerts."), settingsForm(a, { phone: "Send alerts to my phone", ntfy_topic: "Topic (leave empty for a random one)", ntfy_server: "ntfy server" }, save)),
    h("section", { className: "panel" }, h("h2", {}, "Email"), h("p", { className: a.password_set ? "" : "amber" }, a.password_set ? "The mail password is set." : "Put the mail password in the AERORA_SMTP_PASSWORD environment variable, then reopen Aerora. It is never stored here."),
      settingsForm(a, { email: "Send alerts by email", email_to: "Send to", smtp_host: "Mail server", smtp_port: "Port", smtp_user: "User name (also the sender)" }, save))];
}

async function teamPage() {
  const t = await api("/team"), user = h("input", { autocomplete: "off" }), pass = h("input", { type: "password", autocomplete: "new-password" }), role = h("select", {}, Object.entries(t.roles).map(([k, v]) => h("option", { value: k }, `${words(k)}: ${v.toLowerCase()}`)));
  return [bar("Team server"), h("p", {}, "Other people on your network can use this Aerora in their browser. Tools still run on this computer, so it must stay on with Aerora open."),
    t.error && h("div", { className: "note" }, `The server could not start. ${t.error}`),
    h("section", { className: "panel" }, h("h2", {}, "Network access"), t.running ? h("div", {}, h("p", {}, "Open one of these addresses on another computer:"), t.running.addresses.map((a) => h("p", {}, h("code", {}, a))),
      h("p", {}, "The browser warns once, because this certificate is not from a public authority. Before you go on, compare its SHA-256 fingerprint:"), h("pre", {}, t.running.fingerprint), h("p", { className: "muted" }, `Certificate file: ${t.running.certificate}`)) : h("p", {}, "Off."),
      settingsForm({ ...t.server, names: t.server.names.join(", ") }, { on: "Share on the network", port: "Port", names: "Extra computer names or addresses (optional)" }, async (v) => { await api("/server", { ...v, names: v.names.split(",") }); }), h("p", { className: "muted" }, "Close and reopen Aerora after a change. Do not forward this port on your internet router. Use a VPN for access from outside.")),
    h("section", { className: "panel" }, h("h2", {}, "People"), table(["Name", "Role", "Claude token", ""], t.people.map((p) => [p.name, words(p.role), p.agent ? "Set" : "None", h("div", { className: "bar", style: "margin:0" },
      action("New Claude token", async () => { const r = await api(`/team/${p.name}/token`, {}); show(h("h1", {}, `Claude token for ${p.name}`), h("p", {}, "It is shown only once. Set it as AERORA_TOKEN on that person's computer, as described in docs/SETUP.md. Claude can never approve with it."), h("pre", {}, r.token), closeButton()); render(); }),
      action("Remove", async () => { await api(`/team/${p.name}`, {}, "DELETE"); render(); }))]), "Nobody yet. Add yourself first."),
      h("h2", {}, "Add a person, or change a role or password"), h("div", { className: "fields" }, h("label", {}, "User name", user), h("label", {}, "Role", role), h("label", {}, "Password (12 or more characters)", pass)),
      action("Save", async () => { await api("/team", { name: user.value, role: role.value, password: pass.value }); render(); }, { className: "primary" }))];
}

function signIn() {
  if ($("sign-in")) return;
  const form = h("form", { id: "sign-in", className: "panel", onsubmit: async (e) => { e.preventDefault(); const f = new FormData(form); try { await api("/sign-in", { name: f.get("name"), password: f.get("password") }); location.reload(); } catch (err) { toast(err.message); } } },
    h("h1", {}, "Sign in to Aerora"), h("label", {}, "User name", h("input", { name: "name", autocomplete: "username", required: true })), h("label", {}, "Password", h("input", { name: "password", type: "password", autocomplete: "current-password", required: true })), h("button", { className: "primary" }, "Sign in"));
  turn++; $("nav").replaceChildren(h("strong", {}, "Aerora")); $("main").replaceChildren(form);
}

const PAGES = {
  overview: ["Overview", overviewPage], approvals: ["Approvals", approvalsPage], agents: ["AI agents", agentsPage],
  automation: ["Automation", automationPage],
  "#Plan": 0, progress: ["Weekly progress", progressPage], task: ["Tasks"], milestone: ["Milestones"], issue: ["Issues"], decision: ["Decisions"], change: ["Changes"],
  "#Engineering": 0, system: ["System design", designPage], pcb: ["PCB design", pcbPage],
  cad: ["3D modelling", areaPage("3D modelling", "cad", ["cad"], "Ask Claude to model a part, or run a tool here. Changes to the design wait for approval.")],
  parameter: ["CAD parameters"], mass: ["Weight and balance", weightPage],
  firmware: ["Firmware", areaPage("Firmware", "firmware", ["firmware"], "Work on a copy of the flight model. Changes to safety-critical blocks need a second confirmation.")],
  simulation: ["Simulation and vision", areaPage("Simulation and vision", "simulation", ["simulation"], "Scenes, synthetic data and model training on AWS. Nothing starts without approval. Stop the GPU worker when you finish.")],
  analyses: ["Analysis", analysisPage], bench: ["Test bench", benchPage],
  repos: ["Code repositories", gcsPage], load: ["Power loads"], interface: ["Wiring and interfaces"],
  "#Assurance": 0, requirement: ["Requirements"], test: ["Tests"], risk: ["Failure modes"], part: ["Bill of materials"], document: ["Documents"], dgca: ["DGCA certification", dgcaPage], evidence: ["Evidence"], release: ["Releases"], flight: ["Flight log"], security: ["Software security", securityPage],
  "#Production": 0, purchasing: ["Purchasing", purchasingPage], production: ["Production", productionPage], aircraft: ["Aircraft"], component: ["Serialised components"], work_instruction: ["Work instructions"], work_order: ["Work orders"], inspection: ["Inspections"], defect: ["Defects"], fleet: ["Fleet and maintenance", fleetPage], maintenance: ["Maintenance records"],
  "#System": 0, connectors: ["Tool connections", connectorsPage], addtool: ["Add a tool", addToolPage], audit: ["Audit log", auditPage], alerts: ["Alerts", alertsPage], team: ["Team server", teamPage],
};
const current = () => PAGES[location.hash.slice(1)] ? location.hash.slice(1) : "overview";

function drawNav() {
  $("nav").replaceChildren(h("strong", {}, "Aerora"), ...Object.entries(PAGES).filter(([id]) => meta?.admin || !["alerts", "team", "addtool"].includes(id)).map(([id, p]) => id.startsWith("#") ? h("h2", {}, id.slice(1))
    : h("a", { href: `#${id}`, ...(id === current() ? { "aria-current": "page" } : {}) }, p[0], id === "approvals" && pending > 0 && h("b", { "aria-label": `${pending} waiting` }, String(pending)))),
    meta?.network && h("button", { type: "button", className: "text", style: "padding:10px", onclick: async () => { await api("/sign-out", {}); location.reload(); } }, "Sign out"));
}
async function refreshPending() {
  try { const n = (await api("/runs?status=pending")).length; if (n !== pending) { pending = n; drawNav(); } } catch { /* the page itself reports a lost connection */ }
}
let turn = 0, soon;
/* Shows progress of running work, but never while the person is typing. */
function refreshSoon() { clearTimeout(soon); const at = turn; soon = setTimeout(() => { if (at !== turn) return; $("main").querySelector(":is(input, select, textarea):focus") || $("dialog").open ? refreshSoon() : render(); }, 4000); }
async function render() {
  if (!meta) return;
  const mine = ++turn, id = current(); drawNav();
  try {
    const kids = await (PAGES[id][1] || (() => recordsPage(id)))();
    if (mine === turn) $("main").replaceChildren(...kids.flat(3).filter((x) => x !== null && x !== undefined && x !== false && x !== 0));
  } catch (e) { if (mine === turn) $("main").replaceChildren(bar(PAGES[id][0], action("Try again", render)), h("div", { className: "note" }, e.message)); }
}
addEventListener("hashchange", () => { $("main").scrollTop = 0; render(); $("main").focus(); });
api("/meta").then((m) => { meta = m; refreshPending(); setInterval(refreshPending, 5000); return render(); }).catch((e) => $("sign-in") || $("main").replaceChildren(h("div", { className: "note" }, e.message)));
