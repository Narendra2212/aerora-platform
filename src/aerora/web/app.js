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
  el.append(...kids.flat().filter((x) => x !== null && x !== undefined && x !== false));
  return el;
}

async function api(path, body, method) {
  const res = await fetch("/api" + path, body ? { method: method || "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  const data = await res.json();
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

const words = (s) => String(s).replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
const NAMES = { mpn: "Part number", unit_cost_inr: "Unit cost (INR)", unit_mass_g: "Unit mass (g)", takeoff_mass_kg: "Take-off mass (kg)", duration_min: "Duration (min)", sha256: "SHA-256" };
const name = (k) => NAMES[k] || words(k);
const TONE = { critical: "red", failed: "red", unknown: "red", problem: "red", incident: "red", error: "red", missing: "red", high: "amber", blocked: "amber", pending: "amber", review: "amber", running: "amber", "in progress": "amber", open: "amber",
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
  test: ["area", "type", "criteria"], part: ["mpn", "supplier", "quantity", "unit_cost_inr", "unit_mass_g"], document: ["group", "revision", "reviewed_by"],
  release: ["area", "version"], flight: ["date", "location", "configuration", "takeoff_mass_kg", "outcome"], evidence: ["path", "size"],
};
const numeric = new Set(["rpn", "quantity", "unit_cost_inr", "unit_mass_g", "takeoff_mass_kg", "size", "duration_min"]);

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
  const extra = [];
  if (kind === "part") {
    const sum = (k) => all.reduce((t, i) => t + (i.data[k] || 0) * (i.data.quantity || 0), 0);
    const gaps = all.filter((i) => !i.data.quantity || i.data.unit_cost_inr === undefined || i.data.unit_mass_g === undefined).length;
    if (all.length) extra.push(h("p", {}, `Total cost ₹${sum("unit_cost_inr").toLocaleString()}, total mass ${sum("unit_mass_g").toLocaleString()} g.` + (gaps ? ` ${gaps} parts are missing a quantity, cost or mass, so the totals are too low.` : "")));
  }
  if (kind === "risk") extra.push(h("p", { className: "muted" }, "RPN is severity × occurrence × detection, each scored from 1 to 10. Records without all three scores have no RPN yet."));
  return [bar(spec.label, search, pick, h("button", { className: "primary", type: "button", onclick: () => kind === "evidence" ? evidenceForm() : editItem(kind) }, "Add")), extra, list];
}

function show(...kids) {
  const d = $("dialog"); d.replaceChildren(...kids.flat().filter(Boolean)); if (!d.open) d.showModal(); d.scrollTop = 0;
}
const closeButton = () => h("button", { type: "button", onclick: () => $("dialog").close() }, "Close");

function field(key, spec, value = "") {
  let input;
  if (Array.isArray(spec)) input = h("select", { name: key }, h("option", { value: "" }, "Not set"), spec.map((s) => h("option", { value: s, selected: s === value }, words(s))));
  else if (spec === "score") input = h("input", { name: key, type: "number", min: 1, max: 10, value });
  else input = h("input", { name: key, type: spec, step: spec === "number" ? "any" : "", value });
  return h("label", {}, name(key), input);
}

function editItem(kind, item) {
  const fields = meta.kinds[kind].fields;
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
  const again = async () => { await openItem(ref); render(); };
  const linkTo = h("input", { placeholder: "ID to link, e.g. TST-001", "aria-label": "ID to link" });
  const next = h("select", { "aria-label": "New status" }, spec.statuses.map((s) => h("option", { value: s, selected: s === i.status }, words(s))));
  const note = h("input", { placeholder: "Note (optional)", "aria-label": "Note" });
  show(h("div", { className: "bar" }, h("h1", {}, `${i.ref} ${i.title}`), status(i.status)),
    i.body && h("p", { style: "white-space:pre-wrap" }, i.body),
    table(["Field", "Value"], [...Object.entries(i.data).map(([k, v]) => [name(k), String(v)]), ...(i.rpn ? [["RPN", String(i.rpn)]] : [])], "No fields filled in yet."),
    i.kind !== "evidence" && [h("h2", {}, "Status"), h("div", { className: "bar" }, next, note, action("Change status", async () => { await api(`/items/${ref}/status`, { status: next.value, note: note.value }); await again(); }))],
    h("h2", {}, "Linked records"),
    table(["ID", "Title", "Status", ""], i.links.map((l) => [refCell(l), l.title, status(l.status), action("Unlink", async () => { await api(`/items/${ref}/link`, { to: l.ref, remove: true }); await again(); })]), "No links yet."),
    h("div", { className: "bar" }, linkTo, action("Link", async () => { await api(`/items/${ref}/link`, { to: linkTo.value.trim().toUpperCase() }); await again(); }),
      i.kind !== "evidence" && h("button", { type: "button", onclick: () => evidenceForm(ref) }, "Add evidence")),
    h("h2", {}, "History"),
    table(["When", "Who", "What"], i.history.map((x) => [when(x.ts), x.actor, x.action === "status" ? `${words(x.detail.from)} to ${x.detail.to.replaceAll("_", " ")}${x.detail.note ? `: ${x.detail.note}` : ""}` : words(x.action)]), ""),
    h("div", { className: "bar", style: "margin:16px 0 0" }, !locked && h("button", { type: "button", className: "primary", onclick: () => editItem(i.kind, i) }, "Edit"),
      locked && i.kind !== "evidence" && h("span", { className: "muted" }, "Locked. Change the status to reopen it."), closeButton()));
}

/* ---- pages ---- */
async function overviewPage() {
  const o = await api("/overview"), ready = o.dgca.filter((g) => g.state === "ready").length;
  return [bar("Overview", action("Refresh", render)),
    o.audit_broken_at && h("div", { className: "note" }, h("b", { className: "red" }, "The audit log was altered. "), `The first entry that does not match is number ${o.audit_broken_at}.`),
    o.unknown_runs > 0 && h("div", { className: "note" }, h("b", { className: "red" }, "Check these tools. "), `${o.unknown_runs} calls ended without an answer and may have taken effect. `, h("a", { href: "#approvals" }, "See the calls")),
    h("div", { className: "facts" }, [[o.pending, "waiting for approval"], [o.open_issues, "open issues"], [`${o.verified} of ${o.requirements}`, "requirements verified"], [`${o.tasks_done} of ${o.tasks}`, "tasks done"], [`${ready} of ${o.dgca.length}`, "DGCA groups ready"]].map(([n, t]) => h("span", {}, h("b", {}, String(n)), ` ${t}`))),
    h("h2", {}, "Serious open issues"),
    table(["ID", "Issue", "Area", "Severity", "Status"], o.issues.map((i) => [refCell(i), i.title, i.data.area, status(i.data.severity), status(i.status)]), "None open."),
    h("div", { className: "cols" },
      h("section", {}, h("h2", {}, "Decisions waiting for you"), table(["ID", "Decision"], o.decisions.map((d) => [refCell(d), d.title]), "None waiting.")),
      h("section", {}, h("h2", {}, "Work in progress"), table(["ID", "Task", "Status"], o.doing.map((t) => [refCell(t), t.title, status(t.status)]), "No task has been started. Open Tasks to start one."),
        h("h2", {}, "Milestones"), table(["ID", "Milestone", "Due", "Status"], o.milestones.map((m) => [refCell(m), m.title, m.data.due || "No date", status(m.status)]), "None yet.")))];
}

function runPanel(r) {
  const confirm = h("input", { placeholder: `Type ${r.tool} to confirm`, "aria-label": `Type ${r.tool} to confirm` });
  const decide = async (approve) => { await api(`/runs/${r.id}/decide`, { approve, confirm: confirm.value.trim() }); render(); };
  return h("section", { className: "panel" }, h("h2", {}, `${r.connector}: ${r.tool} `, status(r.status)),
    h("p", {}, `Asked by ${r.requested_by}, ${when(r.created_at)}.`, r.risk === "critical" && h("b", { className: "red" }, " Critical action.")), r.reason && h("p", {}, r.reason),
    h("pre", {}, JSON.stringify(r.args, null, 2)), r.result && h("details", {}, h("summary", {}, "Result"), h("pre", {}, r.result)),
    r.status === "pending" && h("div", { className: "bar" }, r.risk === "critical" && confirm, action("Approve and run", () => decide(true), { className: "primary" }), action("Reject", () => decide(false))));
}

async function approvalsPage() {
  const runs = await api("/runs"), wait = runs.filter((r) => r.status === "pending"), rest = runs.filter((r) => r.status !== "pending");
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

const connectorsPage = async () => [bar("Tool connections"), h("p", {}, "Each tool runs over MCP. Paths for this computer go in connectors.local.json in the app's data folder."), (await api("/connectors")).map(connectorPanel)];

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
  const list = await api("/repos");
  return [bar("Code repositories", action("Refresh", render)), h("p", {}, "Ground station, certification and platform code. Pull requests and CI need the GitHub CLI (gh), signed in."),
    list.map((r) => h("section", { className: "panel" }, h("h2", {}, r.name), r.note && h("p", {}, r.note),
      r.cloned ? h("p", {}, `Branch ${r.branch || "none"}, ${r.uncommitted ?? "unknown"} uncommitted changes` + (r.ahead_behind ? `, ${r.ahead_behind[0]} ahead and ${r.ahead_behind[1]} behind` : "") + "." + (r.last ? ` Last commit ${r.last.commit}, ${when(r.last.date)}: ${r.last.subject}` : ""))
        : h("p", { className: "muted" }, `Not on this computer. Clone it to ${r.path}, next to this folder.`),
      r.ci?.[0] && h("p", {}, `Latest CI run: ${r.ci[0].name}, ${r.ci[0].conclusion || r.ci[0].status}.`),
      r.pull_requests && table(["Open pull request", "Title"], r.pull_requests.map((p) => [`#${p.number}`, h("a", { href: p.url, target: "_blank", rel: "noreferrer" }, p.title)]), "No open pull requests."),
      r.github && h("a", { href: `https://github.com/${r.github}`, target: "_blank", rel: "noreferrer" }, "Open on GitHub")))];
}

async function dgcaPage() {
  const d = await api("/dgca");
  return [bar("DGCA certification", action("Build evidence pack", async () => { const r = await api("/dgca/pack", {}); toast(`Saved to ${r.path}. ${r.groups_ready} of ${r.groups_total} groups are ready.`); }, { className: "primary" })),
    h("p", {}, "The group list comes from your certification repository. Confirm it with the testing agency before you apply."), h("p", { className: "muted" }, d.notice),
    table(["Group", "Document", "State", "Records"], d.groups.map((g) => [g.group, h("div", {}, g.name, g.problems.map((p) => h("div", { className: "red" }, p))), status(g.state),
      h("div", {}, g.documents.map((x) => h("div", {}, h("button", { type: "button", className: "text", onclick: () => openItem(x.ref) }, x.ref), ` ${words(x.status)}`)))]), "")];
}

async function auditPage() {
  const a = await api("/audit");
  return [bar("Audit log", action("Export records to Git folder", async () => { const r = await api("/export", {}); toast(`Saved ${r.count} records to ${r.path}. Commit the file to keep it in Git.`); })), h("p", { className: a.broken_at ? "red" : "" }, a.broken_at ? `Entry ${a.broken_at} was altered after it was written.` : "Every entry matches its checksum. This shows edits to old entries; keep a backup to protect against the whole file being replaced."),
    table(["When", "Who", "What", "Record", "Detail"], a.entries.map((e) => [when(e.ts), e.actor, words(e.action), e.ref, h("code", { style: "overflow-wrap:anywhere" }, JSON.stringify(e.detail).slice(0, 220))]), "Nothing yet.")];
}

const PAGES = {
  overview: ["Overview", overviewPage], approvals: ["Approvals", approvalsPage],
  "#Plan": 0, task: ["Tasks"], milestone: ["Milestones"], issue: ["Issues"], decision: ["Decisions"], change: ["Changes"],
  "#Engineering": 0, pcb: ["PCB design", pcbPage],
  cad: ["3D modelling", areaPage("3D modelling", "cad", ["cad"], "Ask Claude to model a part, or run a tool here. Changes to the design wait for approval.")],
  firmware: ["Firmware", areaPage("Firmware", "firmware", ["firmware"], "Work on a copy of the flight model. Changes to safety-critical blocks need a second confirmation.")],
  simulation: ["Simulation and vision", areaPage("Simulation and vision", "simulation", ["simulation"], "Scenes, synthetic data and model training on AWS. Nothing starts without approval. Stop the GPU worker when you finish.")],
  repos: ["Code repositories", gcsPage],
  "#Assurance": 0, requirement: ["Requirements"], test: ["Tests"], risk: ["Failure modes"], part: ["Bill of materials"], document: ["Documents"], dgca: ["DGCA certification", dgcaPage], evidence: ["Evidence"], release: ["Releases"], flight: ["Flight log"],
  "#System": 0, connectors: ["Tool connections", connectorsPage], audit: ["Audit log", auditPage],
};
const current = () => PAGES[location.hash.slice(1)] ? location.hash.slice(1) : "overview";

function drawNav() {
  $("nav").replaceChildren(h("strong", {}, "Aerora"), ...Object.entries(PAGES).map(([id, p]) => id.startsWith("#") ? h("h2", {}, id.slice(1))
    : h("a", { href: `#${id}`, ...(id === current() ? { "aria-current": "page" } : {}) }, p[0], id === "approvals" && pending > 0 && h("b", { "aria-label": `${pending} waiting` }, String(pending)))));
}
async function refreshPending() {
  try { const n = (await api("/runs?status=pending")).length; if (n !== pending) { pending = n; drawNav(); } } catch { /* the page itself reports a lost connection */ }
}
let turn = 0;
async function render() {
  const mine = ++turn, id = current(); drawNav();
  try {
    const kids = await (PAGES[id][1] || (() => recordsPage(id)))();
    if (mine === turn) $("main").replaceChildren(...kids.flat(3).filter((x) => x !== null && x !== undefined && x !== false && x !== 0));
  } catch (e) { if (mine === turn) $("main").replaceChildren(bar(PAGES[id][0], action("Try again", render)), h("div", { className: "note" }, e.message)); }
}
addEventListener("hashchange", () => { $("main").scrollTop = 0; render(); $("main").focus(); });
api("/meta").then((m) => { meta = m; refreshPending(); setInterval(refreshPending, 5000); return render(); }).catch((e) => $("main").replaceChildren(h("div", { className: "note" }, e.message)));
