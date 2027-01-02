"use strict";
/* EngineeringOS on the AI agents page. It loads after pages.js and before app.js, and uses the helpers of both. */

let eosTab = "operations", eosFilter = {};
const isBoss = () => Boolean(meta.actor?.startsWith("human:"));
const eos = (path, body, method) => api(`/engineeringos${path}`, body, method);
const taskButton = (id, text) => h("button", { type: "button", className: "text", onclick: () => openTask(id) }, text || id);
const perLine = (input) => input.value.split("\n").map((x) => x.trim()).filter(Boolean);
/* "fusion = v12" on each line, because people should not have to write JSON. */
const pairs = (input) => Object.fromEntries(perLine(input).map((line) => { const at = line.indexOf("="); if (at < 1 || !line.slice(at + 1).trim()) throw new Error(`Write "name = value" on each line. This line does not fit: ${line}`); return [line.slice(0, at).trim(), line.slice(at + 1).trim()]; }));
const area = (label, placeholder = "", value = "") => h("textarea", { "aria-label": label, placeholder, value });
const details = (title, ...kids) => h("details", {}, h("summary", {}, title), kids);
const NEEDS = { cg_limits: "Centre of gravity limits", hil_limits: "Bench test limits" }, need = (item) => NEEDS[item] || words(item);
const shortTime = (s) => s >= 3600 ? `${(s / 3600).toFixed(1)} h` : s >= 60 ? `${Math.round(s / 60)} min` : `${Math.round(s)} s`;
const again = (id) => async () => { await openTask(id); render(); };
/* A dialog with a form. `run` gets nothing and returns a promise; the page is drawn again after it. */
function ask(title, fields, label, run, after) {
  show(h("h1", {}, title), fields, h("div", { className: "bar", style: "margin-top:12px" }, action(label, async () => { await run(); $("dialog").close(); if (after) await after(); else render(); }, { className: "primary" }), closeButton()));
}

/* ---- dependency graph ---- */
function engineeringGraph(tasks) {
  if (!tasks.length) return h("p", { className: "muted" }, "No tasks to draw.");
  const byId = new Map(tasks.map((t) => [t.id, t])), depths = new Map(), at = new Map();
  const depth = (t, path = new Set()) => {
    if (depths.has(t.id)) return depths.get(t.id);
    if (path.has(t.id)) return 0;
    const next = new Set(path).add(t.id), d = t.dependencies.reduce((n, id) => byId.has(id) ? Math.max(n, depth(byId.get(id), next) + 1) : n, 0);
    depths.set(t.id, d); return d;
  };
  /* Tasks that hang together are drawn together, one group below the other. */
  const group = new Map(tasks.map((t) => [t.id, t.id])), root = (id) => { while (group.get(id) !== id) id = group.get(id); return id; };
  for (const t of tasks) for (const d of t.dependencies) if (byId.has(d)) group.set(root(t.id), root(d));
  const gapX = 268, gapY = 88, w = 228, high = 70; let top = 18;
  for (const id of new Set(tasks.map((t) => root(t.id)))) {
    const rows = new Map();
    for (const t of tasks.filter((x) => root(x.id) === id)) { const d = depth(t), row = rows.get(d) || 0; rows.set(d, row + 1); at.set(t.id, { x: 20 + d * gapX, y: top + row * gapY }); }
    top += Math.max(...rows.values()) * gapY;
  }
  const width = 32 + (Math.max(...depths.values()) + 1) * gapX, height = top;
  /* A line is left out when a longer path already shows the same order. The task itself lists every dependency. */
  const reaches = (from, to, seen = new Set()) => (byId.get(from)?.dependencies || []).some((d) => d === to || (!seen.has(d) && seen.add(d) && reaches(d, to, seen)));
  const make = (tag, attrs = {}, ...kids) => { const el = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); el.append(...kids); return el; };
  const text = (x, y, value, cls) => make("text", { x, y, class: cls }, document.createTextNode(value)), cut = (s, n) => s.length > n ? `${s.slice(0, n - 1)}…` : s;
  const svg = make("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "group", "aria-label": "Task dependency graph" },
    make("defs", {}, make("marker", { id: "engineering-arrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 6, markerHeight: 6, orient: "auto-start-reverse" }, make("path", { d: "M 0 0 L 10 5 L 0 10 z", class: "engineering-edge-arrow" }))));
  for (const t of tasks) for (const dep of t.dependencies) {
    const a = at.get(dep), b = at.get(t.id); if (!a || !b || t.dependencies.some((d) => d !== dep && reaches(d, dep))) continue;
    const x1 = a.x + w, y1 = a.y + high / 2, x2 = b.x, y2 = b.y + high / 2, bend = Math.max(20, (x2 - x1) / 2);
    svg.append(make("path", { d: `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`, class: "engineering-edge", "marker-end": "url(#engineering-arrow)" }));
  }
  for (const t of tasks) {
    const { x, y } = at.get(t.id), state = words(t.status) + (t.stale_reason ? ", out of date" : ""), node = make("g", { class: `engineering-node engineering-node-${t.status}${t.stale_reason ? " engineering-node-stale" : ""}`, role: "button", tabindex: "0", "aria-label": `${t.title}. ${state}. ${t.accountable_agent}`, "data-task-id": t.id });
    node.append(make("title", {}, document.createTextNode(`${t.id}: ${t.objective}`)), make("rect", { x, y, width: w, height: high, rx: 6 }),
      text(x + 12, y + 21, cut(t.title, 30), "engineering-node-title"), text(x + 12, y + 40, state, "engineering-node-state"), text(x + 12, y + 58, t.accountable_agent, "engineering-node-owner"));
    node.addEventListener("click", () => openTask(t.id)); node.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openTask(t.id); } }); svg.append(node);
  }
  return h("div", { className: "engineering-graph-scroll" }, svg);
}

/* ---- events ---- */
function eventText(e) {
  const p = e.payload || {};
  if (e.event_type === "state") return `${words(p.from)} to ${words(p.to).toLowerCase()}${p.reason ? `. ${p.reason}` : ""}`;
  if (p.connector) return `${p.connector}: ${p.tool}${p.run_id ? `, run ${p.run_id}` : ""}${p.decided_by ? `, decided by ${p.decided_by}` : ""}`;
  return p.note || p.reason || p.question || p.result_summary || (p.evidence && `${p.evidence} (${p.role})`) || (p.name && `${p.name} ${p.revision}`) || (p.reviewer && `Review ${p.review_id} by ${p.reviewer}`) || (p.result && words(p.result)) || "";
}
const eventRow = (e, withTask) => [when(e.occurred_at), ...(withTask ? [e.task_id ? taskButton(e.task_id, e.title || e.task_id) : e.agent] : []), h("span", { className: e.severity === "critical" ? "red" : e.severity === "warning" ? "amber" : "" }, words(e.event_type)), e.actor, eventText(e)];

/* ---- one task ---- */
async function openTask(id) {
  let t; try { t = await eos(`/tasks/${id}`); } catch (e) { return toast(e.message); }
  t.manual = Boolean(t.manual);
  const step = (name, body = {}) => eos(`/tasks/${id}/${name}`, body), back = again(id), c = t.contract, budget = c.budget || {}, boss = isBoss();
  const noteStep = (title, label, text, name, key = "note") => () => { const note = area(label); ask(title, [h("p", {}, text), labelled(label, note)], title, () => step(name, { [key]: note.value.trim() }), back); };
  const waiting = ["queued", "blocked", "waiting_for_input"].includes(t.status), held = ["leased", "running"].includes(t.status), unknown = ["unknown", "requires_reconciliation"].includes(t.status), done = ["review_required", "verified"].includes(t.status);
  const event = (type, payload) => eos(`/tasks/${id}/events`, { event_id: crypto.randomUUID(), event_type: type, payload });
  const buttons = boss && [
    waiting && !t.manual && !t.blockers.length && action("Start the agent", async () => { await step("start"); await back(); }, { className: "primary" }),
    waiting && t.manual && !t.blockers.length && action("Start by hand", async () => { await event("started", { note: "Done by hand" }); await back(); }, { className: "primary" }),
    held && t.manual && h("button", { type: "button", className: "primary", onclick: () => finishByHand(t, event, back) }, "Report as finished"),
    c.missing_information?.length > 0 && waiting && h("button", { type: "button", className: "primary", onclick: () => { const inputs = c.missing_information.map((q) => [q, typed("text", q)]); ask("Supply the missing information", [h("p", {}, "Your answer becomes an input of this task and is kept in the audit log."), inputs.map(([q, i]) => labelled(q, i))], "Save", () => step("input", { answers: Object.fromEntries(inputs.filter(([, i]) => i.value.trim()).map(([q, i]) => [q, i.value.trim()])) }), back); } }, "Supply information"),
    unknown && h("button", { type: "button", className: "primary", onclick: () => reconcileTask(t, step, back) }, "Record what happened"),
    t.status === "failed" && h("button", { type: "button", className: "primary", onclick: noteStep("Retry", "What is different this time", "The task failed cleanly, so it can run again. Its earlier events and evidence stay.", "retry") }, "Retry"),
    t.stale_reason && !["released", "cancelled"].includes(t.status) && h("button", { type: "button", className: "primary", onclick: () => { const b = area("New source revisions", "", Object.entries(t.baseline).map(([k, v]) => `${k} = ${v}`).join("\n")); ask("Set the new baseline", [h("p", {}, t.stale_reason), h("p", {}, "The task starts again on these revisions. Its old result stays in the history."), labelled("Source = exact revision, one per line", b)], "Set baseline", () => step("rebaseline", { baseline: pairs(b) }), back); } }, "Set new baseline"),
    t.status === "review_required" && h("button", { type: "button", onclick: () => assignReview(t, back) }, "Assign a reviewer"),
    done && h("button", { type: "button", onclick: noteStep("Send back", "What has to change", "The agent starts again with this note.", "revision") }, "Send back"),
    waiting && action("Pause", async () => { await step("pause"); await back(); }), t.status === "paused" && action("Resume", async () => { await step("resume"); await back(); }),
    waiting && !t.manual && h("button", { type: "button", onclick: noteStep("Take over by hand", "How the work will be done", "Use this when the program is not connected to Aerora. The same evidence and review are still needed.", "manual") }, "Take over by hand"),
    waiting && (t.hold_reason ? action("Lift the block", async () => { await step("hold", { reason: "" }); await back(); }) : h("button", { type: "button", onclick: noteStep("Block", "Reason", "The task cannot start until the block is lifted.", "hold", "reason") }, "Block")),
    !["released", "cancelled"].includes(t.status) && h("button", { type: "button", onclick: () => editTask(t, back) }, "Edit"),
    !["verified", "released", "cancelled", "cancel_requested"].includes(t.status) && !unknown && h("button", { type: "button", onclick: noteStep("Cancel task", "Reason", "A working agent is stopped first. A tool call that already runs is not undone.", "cancel") }, "Cancel task")];
  const evidence = typed("text", "Evidence ID", { placeholder: "EVD-001" });
  show(h("div", { className: "bar" }, h("h1", {}, t.title), status(t.status)), h("p", { className: "muted" }, `${t.id}. ${t.accountable_agent}, for ${t.human_owner}. Priority ${t.priority}. Attempt ${t.attempt}.${t.manual ? " Done by hand." : ""}`), h("p", {}, t.objective),
    t.blockers.length > 0 && h("div", { className: "note" }, h("b", {}, "What it waits for"), h("ul", {}, t.blockers.map((b) => h("li", {}, b.detail)))),
    t.stale_reason && !t.blockers.length && h("div", { className: "note" }, h("b", { className: "red" }, "Out of date. "), t.stale_reason), t.failure_reason && h("p", { className: "red" }, t.failure_reason),
    buttons && h("div", { className: "bar" }, buttons),
    h("h2", {}, "Acceptance criteria"), table(["Criterion", "Reported result"], c.acceptance.map((a) => { const r = t.completion?.acceptance_results?.find?.((x) => x.criterion === a); return [a, r ? status(r.result === "pass" ? "passed" : r.result === "fail" ? "failed" : "not shown") : "Not reported"]; }), ""),
    t.completion && h("p", { className: t.completion.completion_gate ? "amber" : "muted" }, t.completion.completion_gate ? `The completion report is not enough: ${words(t.completion.completion_gate).toLowerCase()}.` : "This is a report. Only an independent review verifies it."), t.completion?.result_summary && h("p", { style: "white-space:pre-wrap" }, t.completion.result_summary),
    h("h2", {}, "Reviews"), table(["Review", "Reviewer", "Result", "Note"], t.reviews.map((r) => [String(r.id), r.reviewer, status(r.status), h("span", { style: "white-space:pre-wrap" }, r.note)]), "No review yet."),
    h("h2", {}, "Evidence"), table(["ID", "Use", "SHA-256"], t.evidence.map((e) => [h("button", { type: "button", className: "text", onclick: () => openItem(e.evidence_ref) }, e.evidence_ref), words(e.role), h("code", {}, e.sha256.slice(0, 16))]), "No evidence yet."),
    boss && !["released", "cancelled"].includes(t.status) && h("div", { className: "bar", style: "margin-top:8px" }, evidence, action("Attach", async () => { await step("evidence", { evidence_ref: evidence.value.trim().toUpperCase() }); await back(); })),
    h("h2", {}, "Artifacts"), table(["Artifact", "Revision", "Type", "State"], t.artifacts.map((a) => [a.name, a.revision, words(a.type), h("div", {}, status(a.status), a.stale_reason && h("div", { className: "muted" }, a.stale_reason))]), "No artifacts yet."),
    h("h2", {}, "Depends on"), t.dependencies.length ? h("div", { className: "bar" }, t.dependencies.map((d) => taskButton(d))) : h("p", { className: "muted" }, "Nothing."), t.dependents.length > 0 && [h("h2", {}, "Needed by"), h("div", { className: "bar" }, t.dependents.map((d) => taskButton(d)))],
    h("h2", {}, "Tool calls and agent jobs"), table(["Call", "Tool", "Risk", "State"], t.runs.map((r) => [String(r.id), `${r.connector}: ${r.tool}`, words(r.risk), status(r.status)]), "No tool calls."),
    t.agent_runs.length > 0 && table(["Job", "Agent", "Cost", "State", ""], t.agent_runs.map((r) => [String(r.id), r.role, dollars(r.spent), status(r.status), action("Open", () => agentJob(r.id))]), ""),
    details("Contract", table(["Part", "Value"], [["Baseline", h("pre", {}, JSON.stringify(t.baseline, null, 2))], ["Allowed tools", c.tool_allowlist.join(", ") || "None"], ["Risk", words(c.risk)], ["Limits", Object.entries(budget).map(([k, v]) => `${v} ${{ usd: "US$", tool_calls: "tool calls", retries: "retries" }[k]}`).join(", ")], ["Used", `${dollars(t.spent_usd)}, ${t.tool_calls} tool calls`], ["Time limit", shortTime(c.timeout_seconds)], ["Verification", c.verification], ["Outputs", c.outputs.join(", ")], ["Rollback", c.rollback], ["Inputs", h("pre", {}, JSON.stringify(c.inputs, null, 2))], ["Assumptions", c.assumptions.join("; ") || "None stated"], ...(c.revision_notes ? [["Revision notes", c.revision_notes.join("\n")]] : [])], "")),
    details(`History (${t.events.length})`, table(["When", "Event", "Who", "What"], t.events.toReversed().map((e) => eventRow(e)), "")), h("div", { className: "bar", style: "margin-top:14px" }, closeButton()));
}

function editTask(t, back) {
  const b = t.contract.budget, title = typed("text", "Title", { value: t.title }), priority = choose([[1, "1 (first)"], [2, "2"], [3, "3"], [4, "4"], [5, "5 (last)"]], "Priority"), usd = typed("number", "US$", { value: b.usd ?? "", min: 0 }), calls = typed("number", "Tool calls", { value: b.tool_calls ?? "", min: 0 }), retries = typed("number", "Retries", { value: b.retries ?? "", min: 0 }), due = typed("datetime-local", "Deadline", {}), dep = typed("text", "Task ID", { placeholder: "ENG-..." }), drop = choose([["", "None"], ...t.dependencies], "Dependency"); priority.value = t.priority;
  ask("Edit task", h("div", { className: "fields" }, labelled("Title", title), labelled("Priority", priority), labelled("Model budget (US$)", usd), labelled("Tool call limit (empty for none)", calls), labelled("Retries", retries), labelled("Deadline", due), labelled("Add a dependency", dep), labelled("Remove a dependency", drop)), "Save", () => eos(`/tasks/${t.id}`, {
    title: title.value, priority: Number(priority.value), budget: Object.fromEntries([["usd", usd], ["tool_calls", calls], ["retries", retries]].filter(([, i]) => i.value !== "").map(([k, i]) => [k, Number(i.value)])), ...(due.value ? { deadline_at: new Date(due.value).toISOString() } : {}), ...(dep.value.trim() ? { add_dependency: dep.value.trim() } : {}), ...(drop.value ? { remove_dependency: drop.value } : {}) }, "PATCH"), back);
}

function finishByHand(t, event, back) {
  const text = area("What was done"), results = t.contract.acceptance.map((a) => [a, choose([["not_shown", "Not shown"], ["pass", "Passed"], ["fail", "Failed"]], a)]), use = t.evidence.filter((e) => e.role !== "input");
  ask("Report as finished", [h("p", {}, use.length ? `It rests on ${use.map((e) => e.evidence_ref).join(", ")}. Another person or agent then reviews it.` : "No evidence is attached yet, so this report will be marked as insufficient."), labelled("What was done", text), results.map(([a, i]) => labelled(a, i))], "Report", () => event("completed", { result_summary: text.value, acceptance_results: results.map(([criterion, i]) => ({ criterion, result: i.value })), evidence_ids: use.map((e) => e.evidence_ref), artifact_hashes: use.map((e) => e.sha256) }), back);
}

function reconcileTask(t, step, back) {
  const outcome = choose([["still_unknown", "I cannot tell yet"], ["no_effect", "It had no effect"], ["effect_confirmed", "It took effect"]], "What happened"), note = area("What you checked");
  ask("Record what happened", [h("p", {}, "Open the real program or file and compare it with the last known revision. Aerora never repeats the call by itself."), labelled("What happened", outcome), labelled("What you checked", note), h("p", { className: "muted" }, "\"No effect\" puts the task back in the queue. \"It took effect\" needs attached evidence of the present state, and goes to a review.")], "Save",
    () => { if (!note.value.trim()) throw new Error("Say what you checked"); return step("reconcile", { outcome: outcome.value, note: note.value, evidence_ids: t.evidence.map((e) => e.evidence_ref), artifact_hashes: t.evidence.map((e) => e.sha256) }); }, back);
}

async function assignReview(t, back) {
  const names = (await eos("/agents")).agents.filter((a) => a.role !== "supervisor" && a.name !== t.accountable_agent).map((a) => a.name), who = choose([[meta.actor, "Me"], "independent-verifier", ...names.filter((n) => n !== "independent-verifier")].map((x) => Array.isArray(x) ? x : [x, x]), "Reviewer"), note = area("Note");
  ask("Assign a reviewer", [h("p", {}, "The reviewer must not have done this work."), labelled("Reviewer", who), labelled("Note", note)], "Assign", () => eos("/reviews", { task_id: t.id, reviewer: who.value, note: note.value }), back);
}

async function newTask() {
  const reg = (await eos("/agents")).agents.filter((a) => a.role !== "supervisor"), agent = choose(reg.map((a) => [a.name, `${a.department} (${a.name})`]), "Specialist"), title = typed("text", "Title"), objective = area("Objective"), base = area("Source revisions", "fusion_design = v12"), accept = area("Acceptance criteria", "One per line. Each must be possible to check"), verify = typed("text", "Verification"), outputs = area("Outputs", "One per line"), deps = typed("text", "Depends on", { placeholder: "ENG-..., ENG-..." }), missing = area("Missing information", "One question per line"), risk = choose([["read", "Read only"], ["write", "May change things, with approval"], ["critical", "Critical"]], "Risk"), usd = typed("number", "Budget", { value: 1, min: 0 }), minutes = typed("number", "Minutes", { value: 30, min: 1 }), roll = typed("text", "Rollback"), tools = h("div", {});
  const draw = () => { const a = reg.find((x) => x.name === agent.value); tools.replaceChildren(h("p", { className: "muted" }, a.description), ...a.allowed_connectors.filter((c) => c !== "*").map((c) => tick(c, h("input", { type: "checkbox", value: c })))); }; agent.addEventListener("change", draw); draw();
  ask("New engineering task", [h("div", { className: "fields" }, labelled("Specialist", agent), labelled("Title", title)), tools, labelled("Objective", objective), labelled("Exact source revisions (name = revision, one per line)", base), labelled("Acceptance criteria", accept), labelled("Expected outputs", outputs), labelled("Missing information", missing),
    h("div", { className: "fields" }, labelled("How it is verified", verify), labelled("How it is undone", roll), labelled("Risk", risk), labelled("Model budget (US$)", usd), labelled("Time limit (minutes)", minutes), labelled("Depends on", deps))], "Create task", () => eos("/tasks", {
    title: title.value, objective: objective.value, accountable_agent: agent.value, human_owner: meta.actor, baseline: pairs(base), dependencies: deps.value.split(",").map((x) => x.trim()).filter(Boolean),
    contract: { inputs: {}, assumptions: [], acceptance: perLine(accept), verification: verify.value, outputs: perLine(outputs), tool_allowlist: chosen(tools), risk: risk.value, budget: { usd: Number(usd.value), retries: 1 }, timeout_seconds: Math.round(Number(minutes.value) * 60), approvals: risk.value === "read" ? [] : ["A person approves each change in Aerora"], rollback: roll.value, missing_information: perLine(missing) } }));
}

/* ---- tabs ---- */
const supervisorWord = { running: "The supervisor is running", paused: "Monitoring is paused", stopped: "The supervisor is stopped", not_running: "The supervisor is not running", error: "The supervisor is running, but one of its checks failed" };
function supervisorPanel(o) {
  const s = o.supervisor, control = (label, act, primary) => action(label, async () => { await eos("/supervisor/control", { action: act }); await new Promise((r) => setTimeout(r, 700)); render(); }, primary ? { className: "primary" } : {});
  const text = area("What the CTO should look at", "Look at the open findings and prepare a decision package."), cto = o.fleet.find((a) => a.role === "supervisor");
  return h("div", { className: "cols" }, section("Supervisor", h("p", {}, h("b", { className: s.state === "running" ? "green" : "amber" }, supervisorWord[s.state] || words(s.state)), s.heartbeat_at && `. Last check ${when(s.heartbeat_at)}, every ${s.poll_seconds} s, ${s.host === "daemon" ? "in the separate program" : "in this app"}.`), s.error && h("p", { className: "red" }, s.error), h("p", { className: "muted" }, s.coverage),
    h("div", { className: "bar" }, meta.admin && isBoss() && [s.wanted === "stopped" ? control("Start", "start", true) : control("Stop", "stop"), s.wanted === "running" && control("Pause monitoring", "pause"), s.wanted === "paused" && control("Resume monitoring", "resume", true)], isBoss() && s.this_process_monitors && ["running", "error"].includes(s.state) && action("Check now", async () => { await eos("/supervisor/check", {}); render(); }))),
  section("AI CTO", h("p", {}, h("b", { className: cto?.status === "working" ? "green" : "" }, cto ? words(cto.status) : "Not registered"), ". It plans, delegates and questions. It cannot approve or release anything."), !o.agents_on ? h("p", { className: "amber" }, "Aerora's agents are off, so it cannot be started here. Turn them on under Jobs and limits.")
    : isBoss() && cto?.status !== "working" && [text, h("div", { className: "bar", style: "margin-top:8px" }, action("Start the CTO", async () => { const r = await eos("/cto", { text: text.value || text.placeholder }); await agentJob(r.id); render(); }, { className: "primary" }))]));
}

const TABS = {
  operations: ["Operations", async (o) => {
    const count = (...k) => k.reduce((n, x) => n + (o.counts[x] || 0), 0), [events, report] = await Promise.all([eos("/timeline?limit=12"), eos("/report")]), open = o.requirements.filter((r) => !r.resolved);
    const facts = [[count("leased", "running"), "active"], [count("queued"), "queued"], [count("blocked"), "blocked"], [count("waiting_for_input"), "waiting for input"], [count("awaiting_approval"), "awaiting approval"], [count("review_required"), "awaiting verification"], [count("verified"), "verified"], [count("released"), "released"], [count("failed"), "failed"], [count("unknown"), "unknown"], [count("requires_reconciliation"), "to reconcile"]];
    const more = [[o.fleet.filter((a) => a.status === "working").length, "agents working"], [o.fleet.filter((a) => a.status === "ready").length, `of ${o.fleet.length} agents ready`], [o.connectors.filter((c) => ["disabled", "unreachable", "not ready"].includes(c.health)).length, "connectors off or not ready"], [o.findings.filter((f) => f.rule === "stale_heartbeat").length, "late heartbeats"], [o.workflows.filter((w) => !["released", "cancelled"].includes(w.status)).length, "open workflows"], [dollars(report.budget.spent_usd), "model cost"], [report.budget.tool_calls, "tool calls"], [shortTime(report.budget.work_seconds), "work time"]];
    const fact = ([n, t]) => h("span", {}, h("b", { className: n && ["failed", "unknown", "to reconcile", "late heartbeats"].includes(t) ? "red" : "" }, String(n)), ` ${t}`);
    return [supervisorPanel(o), h("h2", {}, "Tasks"), h("div", { className: "facts" }, facts.map(fact)), h("div", { className: "facts" }, more.map(fact)), h("div", { className: "bar", style: "margin-top:12px" }, h("button", { type: "button", onclick: () => showReport(report) }, "Operations report"), h("button", { type: "button", onclick: () => goTab("queue") }, "Approvals and reviews"), count("failed") > 0 && h("button", { type: "button", onclick: () => goTab("tasks", { state: "failed" }) }, "Failed tasks"), count("unknown", "requires_reconciliation") > 0 && h("button", { type: "button", onclick: () => goTab("tasks", { state: "unknown" }) }, "Unknown outcomes")),
      h("h2", {}, "Findings and risks"), table(["Severity", "Subject", "What was found", "What to do"], o.findings.map((f) => [status(f.severity), /^ENG-\w+$/.test(f.subject) ? taskButton(f.subject) : need(f.subject), f.detail, f.suggestion]), o.supervisor.alive ? "The supervisor found nothing." : "No findings are stored. The supervisor is not running, so this is not proof that all is well."),
      open.length > 0 && [h("h2", {}, "Requirements that a person has to settle"), table(["Requirement", "Problem", "Recorded values", ""], open.map((r) => [need(r.item), r.detail, r.values.map((v) => h("div", {}, `${v.value}: ${v.source}`)), isBoss() && r.problem === "conflict" && h("button", { type: "button", onclick: () => settle(r) }, "Settle")]), "")],
      h("h2", {}, "Latest events"), table(["When", "Task", "Event", "Who", "What"], events.map((e) => eventRow(e, true)), "No events yet.")];
  }],
  tasks: ["Tasks", async (o) => {
    const f = eosFilter, states = Object.keys(o.counts), pick = choose([["", "Any state"], ...states.map((s) => [s, words(s)])], "State"), agent = choose([["", "Any agent"], ...[...new Set(o.tasks.map((t) => t.accountable_agent))].map((a) => [a, a])], "Agent"), flow = choose([["", "All tasks"], ...o.workflows.map((w) => [w.id, `${w.name}, ${when(w.created_at)}`])], "Workflow"), body = h("div");
    pick.value = f.state || ""; agent.value = f.agent || ""; flow.value = f.flow || "";
    const draw = () => { Object.assign(f, { state: pick.value, agent: agent.value, flow: flow.value }); const ids = o.workflows.find((w) => w.id === flow.value)?.task_ids, shown = o.tasks.filter((t) => (!f.state || t.status === f.state || (f.state === "unknown" && t.status === "requires_reconciliation")) && (!f.agent || t.accountable_agent === f.agent) && (!ids || ids.includes(t.id)));
      body.replaceChildren(engineeringGraph(shown), table(["Task", "Agent", "State", "Waits for", "Priority", "Used"], shown.map((t) => [h("div", {}, taskButton(t.id, t.title), h("div", { className: "muted" }, t.id)), t.accountable_agent, h("div", {}, status(t.status), t.stale_reason && h("div", { className: "red" }, "Out of date")), t.blocked_reason ? words(t.blocked_reason) : "", String(t.priority), `${dollars(t.spent_usd)} of ${dollars(t.contract.budget.usd || 0)}`]), o.tasks.length ? "No task matches." : "No tasks yet. Create one, or start a workflow.")); };
    [pick, agent, flow].forEach((x) => x.addEventListener("change", draw)); draw();
    return [h("div", { className: "bar" }, flow, pick, agent, isBoss() && h("button", { type: "button", className: "primary", onclick: () => newTask().catch((e) => toast(e.message)) }, "New task")), body];
  }],
  queue: ["Approvals and reviews", async (o) => {
    const runs = await api("/runs?status=pending"), context = await Promise.all(runs.map((r) => r.task_id ? eos(`/tasks/${r.task_id}`) : null)), mine = (r) => r.reviewer === meta.actor;
    return [h("h2", {}, "Tool calls that wait for you"), runs.length ? runs.map((r, i) => { const t = context[i], p = runPanel(r); if (t) p.querySelector("pre").before(table(["About this call", ""], [["Task", taskButton(t.id, t.title)], ["Connector", r.connector], ["Risk", words(r.risk)], ["Source revision", Object.entries(t.baseline).map(([k, v]) => `${k} ${v}`).join(", ")], ["Target", t.contract.writes.join(", ") || `What is open in ${r.connector}`], ["Expected effect", r.reason || t.objective], ["Evidence so far", t.evidence.map((e) => e.evidence_ref).join(", ") || "None"], ["How to undo it", t.contract.rollback]], "")); if (!isBoss()) p.querySelectorAll("button, input").forEach((b) => { if (["Approve and run", "Reject"].includes(b.textContent) || b.tagName === "INPUT") b.remove(); }); return p; }) : h("p", { className: "muted" }, "Nothing is waiting."),
      h("h2", {}, "Independent reviews"), table(["Task", "Reviewer", "Asked", "State", ""], o.reviews.map((r) => { const t = o.tasks.find((x) => x.id === r.task_id); return [taskButton(r.task_id, t?.title), r.reviewer, when(r.created_at), status(r.status), isBoss() && (mine(r) ? h("button", { type: "button", className: "primary", onclick: () => decideReview(r, t) }, "Decide") : !r.reviewer.includes(":") && o.agents_on && action("Start the reviewer", async () => { await eos(`/reviews/${r.id}/start`, {}); render(); }))]; }), "No reviews are waiting."),
      h("h2", {}, "Releases"), h("p", { className: "muted" }, "A release needs every condition of its gate. The CTO can propose one; only you can decide it. No gate allows arming or flight."),
      o.releases.map((r) => releasePanel(r, o)), isBoss() && o.gates.length > 0 && h("button", { type: "button", onclick: () => proposeRelease(o) }, "Propose a release")];
  }],
  agents: ["Agents", async (o) => {
    const tokens = meta.admin ? await eos("/agents/tokens") : [], pick = choose(o.fleet.map((a) => a.name), "Agent"), search = h("input", { type: "search", placeholder: "Search agents", "aria-label": "Search agents" }), list = h("div"); [...pick.options].forEach((x) => { x.textContent = x.value; });
    const draw = () => list.replaceChildren(table(["Agent", "State", "Current task", "Connectors", "Verified", "Last success", "Cost", ""], o.fleet.filter((a) => `${a.name} ${a.department} ${a.description}`.toLowerCase().includes(search.value.toLowerCase())).map((a) => [h("div", {}, h("b", {}, a.department), h("div", { className: "muted" }, a.name)), status(a.status), a.task ? taskButton(a.task.id, a.task.title) : "", a.connectors.map((c) => h("div", { className: c.enabled ? "" : "muted" }, `${c.id}${c.enabled ? "" : " (off)"}`)), String(a.verified), when(a.last_success) || "Never", dollars(a.spent_usd), h("button", { type: "button", onclick: () => agentCard(a, o) }, "Open")]), "No agent matches.")); search.addEventListener("input", draw); draw();
    return [h("p", {}, `${o.fleet.length} agents are registered. A definition is not a running agent: "Ready" means that Aerora can start it, and "Never" means that it has not finished a job here.`), table(["Ways to run an agent", "State", "Details", "Last success"], o.backends.map((b) => [`${b.label}${b.version ? ` ${b.version}` : ""}`, status(b.available ? "ready" : "not available"), b.detail, when(b.last_success) || (b.id === "claude-code" ? "Not tracked" : "Never")]), ""),
      meta.admin && isBoss() && section("Automatic starts", h("p", { className: "muted" }, "Off means that you start each agent yourself. An automatic start still needs a task with a budget, and every change still waits for your approval."), settingsForm(o.execution, { auto_dispatch: "Start the agent of a task when nothing blocks it", auto_review: "Start the independent reviewer when work is finished", max_parallel: "Most agents at the same time" }, (v) => eos("/execution/settings", v))),
      h("div", { className: "bar", style: "margin-top:12px" }, search), list,
      meta.admin && section("Tokens for Claude Code sessions", h("p", { className: "muted" }, "A token makes one Claude Code session that agent. It is shown once. Put it in AERORA_TOKEN for that session only."), h("div", { className: "bar" }, pick, action("Issue a token", async () => { const t = await eos(`/agents/${encodeURIComponent(pick.value)}/token`, {}); render(); show(h("h1", {}, `Token for ${t.agent_name}`), h("p", {}, "Copy it now. It cannot be shown again."), h("pre", {}, t.token), closeButton()); })),
        table(["Agent", "Made", "State", ""], tokens.map((t) => [t.agent_name, when(t.created_at), status(t.revoked_at ? "revoked" : "active"), !t.revoked_at && action("Revoke", async () => { await eos(`/agents/tokens/${t.token_id}`, {}, "DELETE"); toast("The token no longer works."); render(); })]), "No tokens yet."))];
  }],
  timeline: ["Timeline", async (o) => {
    const q = eosFilter.time ||= {}, opts = (any, list) => [["", any], ...list.map((x) => Array.isArray(x) ? x : [x, words(x)])], body = h("div");
    const TYPES = ["created", "state", "started", "progress", "waiting_for_input", "input_provided", "completed", "failed", "timeout", "tool_started", "tool_completed", "tool_failed", "tool_unknown", "approval_requested", "approval_rejected", "approval_withdrawn", "artifact_created", "evidence_attached", "verification_requested", "verification_completed", "stale", "rebaselined", "reconciled", "stopped"];
    const inputs = { since: typed("date", "From"), until: typed("date", "To"), agent: choose(opts("Any agent", o.fleet.map((a) => [a.name, a.name])), "Agent"), domain: choose(opts("Any domain", [...new Set(o.tasks.map((t) => t.domain).filter(Boolean))].map((d) => [d, d])), "Domain"), task: choose(opts("Any task", o.tasks.map((t) => [t.id, t.title])), "Task"), connector: choose(opts("Any connector", o.connectors.map((c) => [c.id, c.label])), "Connector"), type: choose(opts("Any event", TYPES), "Event type"), severity: choose(opts("Any severity", ["info", "warning", "critical"]), "Severity"), approval: choose(opts("Any approval", [["approval_requested", "Asked for approval"], ["tool_started", "Approved or started"], ["approval_rejected", "Rejected"], ["approval_withdrawn", "Withdrawn"]]), "Approval status") };
    for (const [k, i] of Object.entries(inputs)) i.value = q[k] || "";
    const load = async () => { for (const [k, i] of Object.entries(inputs)) q[k] = i.value; const day = (d, end) => d && new Date(`${d}T${end ? "23:59:59" : "00:00:00"}`).toISOString().replace(/\.\d+Z$/, "+00:00"), p = { ...q, since: day(q.since), until: day(q.until, true), type: q.approval || q.type }; delete p.approval;
      const rows = await eos(`/timeline?${new URLSearchParams(Object.entries(p).filter(([, v]) => v))}`); body.replaceChildren(table(["When", "Task", "Event", "Who", "What"], rows.map((e) => eventRow(e, true)), "No event matches.")); };
    Object.values(inputs).forEach((i) => i.addEventListener("change", () => load().catch((e) => toast(e.message)))); await load();
    return [h("div", { className: "fields" }, Object.entries(inputs).map(([k, i]) => labelled({ since: "From", until: "To", type: "Event", approval: "Approval" }[k] || words(k), i))), h("p", { className: "muted" }, "The newest 200 events that match. Open a task to see all of its history."), body];
  }],
  workflows: ["Workflows", async (o) => {
    const pick = choose(o.workflow_templates.map((w) => [w.id, w.name]), "Workflow"), form = h("div"), fresh = {};
    const draw = () => { const w = o.workflow_templates.find((x) => x.id === pick.value); if (!w) return; fresh.base = area("Source revisions", "fusion_design = v12"); fresh.inputs = w.required_inputs.map((k) => [k, typed("text", words(k))]); fresh.usd = typed("number", "Budget", { value: 0, min: 0 });
      form.replaceChildren(h("p", {}, w.description), ...(w.connectors_off.length ? [h("p", { className: "amber" }, `Some steps will be blocked, because these tools are off or not ready on this computer: ${w.connectors_off.join(", ")}.`)] : []), table(["Step", "Agent", "Tools", "Risk", "Needs first"], w.steps.map((s) => [s.title, s.agent, s.tools.join(", "), words(s.risk), [...(s.depends_on || []).map((d) => w.steps.find((x) => x.id === d).title), ...(s.requires || []).map((r) => `${need(r)} settled`)].join(", ")]), ""),
        ...(isBoss() ? [labelled("Exact source revisions (name = revision, one per line)", fresh.base), h("div", { className: "fields" }, fresh.inputs.map(([k, i]) => labelled(words(k), i)), labelled("Model budget for each step (US$)", fresh.usd)), h("div", { className: "bar", style: "margin-top:10px" }, action("Create the tasks", async () => { const r = await eos("/workflows", { template_id: w.id, baseline: pairs(fresh.base), inputs: Object.fromEntries(fresh.inputs.map(([k, i]) => [k, i.value.trim()])), budget_usd: Number(fresh.usd.value) }); toast(`${r.task_ids.length} tasks were created.`); goTab("tasks", { flow: r.id }); }, { className: "primary" })), h("p", { className: "muted" }, "This makes the tasks and their order. No agent or program starts until you start it, or turn on automatic starts.")] : [])); };
    pick.addEventListener("change", draw); draw();
    return [h("h2", {}, "Runs"), table(["Workflow", "Started", "State", "Tasks", ""], o.workflows.map((w) => [h("div", {}, w.name, h("div", { className: "muted" }, `${w.id}, template revision ${w.template_revision}`)), when(w.created_at), status(w.status), String(w.task_ids.length), h("button", { type: "button", onclick: () => goTab("tasks", { flow: w.id }) }, "Show tasks")]), "No workflow has been started."), section("Start a workflow", labelled("Workflow", pick), form)];
  }],
  artifacts: ["Artifacts", async (o) => {
    const [list, sources] = await Promise.all([eos("/artifacts"), eos("/sources")]), name = typed("text", "Source name", { placeholder: "fusion_design" }), rev = typed("text", "New revision", { placeholder: "v13" }), look = typed("text", "Name", { placeholder: "fusion_design" }), out = h("div");
    return [h("p", {}, "An artifact is proposed until its task is verified. When a new revision becomes current, all work that used the old one is marked as out of date."),
      table(["Artifact", "Revision", "Type", "State", "Checksum", "Task"], list.map((a) => [h("div", {}, a.name, h("div", { className: "muted" }, a.storage)), a.revision, words(a.type), h("div", {}, status(a.status), a.stale_reason && h("div", { className: "muted" }, a.stale_reason)), h("div", {}, h("code", {}, a.sha256.slice(0, 16)), a.hash_source !== "computed" && h("div", { className: "amber" }, "Declared, not computed")), a.task_id ? taskButton(a.task_id) : ""]), "No artifacts yet."),
      isBoss() && h("div", { className: "bar", style: "margin-top:10px" }, h("button", { type: "button", onclick: registerArtifact }, "Record an artifact")),
      h("h2", {}, "Current source revisions"), table(["Source", "Revision", "Set by", "When"], sources.map((s) => [s.name, s.revision, s.updated_by, when(s.updated_at)]), "None recorded yet."),
      h("div", { className: "cols", style: "margin-top:12px" }, isBoss() && section("A source changed", h("p", { className: "muted" }, "Tasks that used another revision of this source are marked as out of date."), labelled("Source name, as in the task baseline", name), labelled("New revision", rev), action("Record the change", async () => { const r = await eos("/sources", { name: name.value, revision: rev.value }); toast(`${r.tasks.length} tasks rest on ${r.source}.`); render(); })),
        section("What rests on it", h("p", { className: "muted" }, "This only looks. It changes nothing."), labelled("Source or artifact name", look), action("Look", async () => { const r = await eos(`/impact?source=${encodeURIComponent(look.value.trim())}`); out.replaceChildren(table(["Task", "State", "How"], r.tasks.map((t) => [taskButton(t.id, t.title), status(t.status), t.direct ? "Uses it" : "Builds on a task that uses it"]), "No task rests on it."), table(["Artifact", "Revision", "State"], r.artifacts.map((a) => [a.name, a.revision, status(a.status)]), "No artifact was made from it.")); }), out))];
  }],
  connectors: ["Connectors", async (o) => [h("p", {}, "All engineering tools run behind Aerora's approvals. \"Reachable\" means that the server answered and listed its tools. It does not show that the program behind it gives right results."),
    table(["Connector", "State", "Tools", "Last successful call", "Version and licence", ""], o.connectors.map((c) => [h("div", {}, h("b", {}, c.label), h("div", { className: "muted" }, c.about)), h("div", {}, status(c.health), c.checked_at && h("div", { className: "muted" }, `Checked ${when(c.checked_at)}`), c.health_error && h("div", { className: "red" }, c.health_error), c.drift && h("div", { className: "red" }, `Its tools changed. ${c.drift}`), c.health === "disabled" && h("div", { className: "muted" }, c.setup)), c.discovered_tools.length ? String(c.discovered_tools.length) : "Not read", when(c.last_successful_run) || "Never", c.registry.source ? h("div", {}, `${c.registry.source}, ${c.registry.version}`, h("div", { className: "muted" }, `${c.registry.license}. Licence ${c.registry.license_review}.`)) : "Part of Aerora",
      h("div", { className: "bar", style: "margin:0" }, isBoss() && c.enabled && c.kind !== "built in" && action("Check", async () => { const r = await eos(`/connectors/${c.id}/check`, {}); toast(r.error || `${r.label} answered with ${r.tools.length} tools.`); render(); }), c.discovered_tools.length > 0 && h("button", { type: "button", onclick: () => show(h("h1", {}, c.label), h("p", {}, c.registry.workspace_policy), table(["Tool", "Risk"], c.discovered_tools.map((t) => [t.name, words(t.risk)]), ""), closeButton()) }, "Tools"))]), "No connectors are set up.")]],
};
const goTab = (tab, filter = {}) => { eosTab = tab; if (tab === "tasks") eosFilter = { time: eosFilter.time, ...filter }; $("main").scrollTop = 0; render(); };

/* ---- parts of the tabs ---- */
function agentCard(a, o) {
  const mine = o.tasks.filter((t) => t.accountable_agent === a.name);
  show(h("div", { className: "bar" }, h("h1", {}, a.department), status(a.status)), h("p", {}, a.description), a.why && h("p", { className: "amber" }, a.why),
    table(["", ""], [["Name", a.name], ["Skills", a.skills.join(", ") || "None"], ["Connectors", a.connectors.map((c) => `${c.id}${c.enabled ? "" : " (off)"}`).join(", ") || "All, through its specialists"], ["Not connected yet", a.connectors_not_available.join(", ") || "None"], ["Model in its definition", a.declared_model || "Not set"], ["Definition", a.prompt ? `${a.prompt.path}, SHA-256 ${a.prompt.sha256.slice(0, 16)}` : "Missing"], ["Last heartbeat", when(a.heartbeat_at) || "None"], ["Jobs in Aerora", `${a.jobs}, ${dollars(a.spent_usd)}`], ["Last success", when(a.last_success) || "Never"], ["Last problem", a.last_problem ? `${when(a.last_problem.at)}: ${a.last_problem.note}` : "None"], ["Claude Code", a.claude_code ? `${a.claude_code.starts} starts and ${a.claude_code.stops} stops seen, last ${when(a.claude_code.last_at)}` : "Never seen"]], ""),
    h("h2", {}, "Its tasks"), table(["Task", "State", "Evidence"], mine.map((t) => [taskButton(t.id, t.title), status(t.status), t.evidence.map((e) => e.evidence_ref).join(", ")]), "No tasks yet."), closeButton());
}

async function settle(r) {
  const decisions = (await itemsOf("decision")).filter((d) => d.status === "decided"), value = choose(r.values.map((v) => [v.value, `${v.value} (${v.source})`]), "Value"), why = choose(decisions.map(named), "Decision");
  if (!decisions.length) return show(h("h1", {}, `Settle: ${need(r.item)}`), h("p", {}, "First record the decision and its reason under Decisions, and set its status to decided. Then come back here."), closeButton());
  ask(`Settle: ${need(r.item)}`, [h("p", {}, "This is an engineering decision. Work that waited for it can go on with the value that you choose."), labelled("Value", value), labelled("Decision record", why)], "Settle", () => eos("/requirements/resolve", { item: r.item, value: value.value, decision_ref: why.value }));
}

function decideReview(r, t) {
  const result = choose([["verified", "Verified"], ["insufficient_evidence", "Not enough evidence"], ["rejected", "Rejected"]], "Result"), note = area("Reason"), use = (t?.evidence || []).map((e) => e.evidence_ref);
  ask(`Review: ${t?.title || r.task_id}`, [h("p", {}, use.length ? `Evidence: ${use.join(", ")}. Open each file before you decide. Aerora checks that the files are unchanged, and not that they are right.` : "No evidence is attached, so this cannot be verified."), labelled("Result", result), labelled("Reason", note)], "Save the review", () => eos(`/reviews/${r.id}/decide`, { result: result.value, evidence: use, note: note.value }));
}

function releasePanel(r, o) {
  const open = r.status === "awaiting_decision", confirm = typed("text", "Gate name", { placeholder: `Type ${r.gate} to release` }), note = typed("text", "Note", { placeholder: "Note" }), decide = (approve) => async () => { await eos(`/releases/${r.id}/decide`, { approve, confirm: confirm.value.trim(), note: note.value }); render(); };
  return h("section", { className: "panel" }, h("h2", {}, `${r.subject} `, status(r.status)), h("p", {}, `Proposed by ${r.recommended_by || r.created_by || "a person"}, ${when(r.created_at)}.`, r.decided_by && ` Decided by ${r.decided_by}.`), (r.note || r.decision_note) && h("p", {}, r.decision_note || r.note), h("div", { className: "bar" }, r.task_ids.map((id) => taskButton(id, o.tasks.find((t) => t.id === id)?.title))),
    table(["Condition", "Met", "Detail"], r.checks.map((c) => [c.check, status(c.met ? "ok" : "not met"), c.detail]), ""), open && isBoss() && h("div", { className: "bar", style: "margin-top:10px" }, note, confirm, action("Release", decide(true), { className: "primary" }), action("Reject", decide(false))));
}

function proposeRelease(o) {
  const gate = choose(o.gates.map((g) => [g.id, g.label]), "Gate"), about = h("p", {}), note = area("Note"), list = o.tasks.filter((t) => t.status === "verified"), box = h("div", {}, list.map((t) => tick(`${t.title} (${t.accountable_agent})`, h("input", { type: "checkbox", value: t.id })))), draw = () => { about.textContent = o.gates.find((g) => g.id === gate.value).about; }; gate.addEventListener("change", draw); draw();
  ask("Propose a release", [labelled("Gate", gate), about, h("h2", {}, "Verified tasks that it rests on"), list.length ? box : h("p", { className: "amber" }, "No task is verified yet."), labelled("Note", note)], "Propose", () => eos("/releases", { gate: gate.value, task_ids: chosen(box), note: note.value }));
}

function registerArtifact() {
  const name = typed("text", "Name"), rev = typed("text", "Revision"), type = choose(["cad_model", "drawing", "pcb_source", "gerber", "bom", "firmware_source", "firmware_binary", "matlab_script", "simulink_model", "simulation_input", "simulation_result", "test_report", "hil_log", "fmea", "manufacturing_instruction", "inspection_result", "specification", "certification_evidence", "report", "other"], "Type"), path = typed("text", "Path"), from = typed("text", "Made from", { placeholder: "ART-..., ART-..." }), task = typed("text", "Task", { placeholder: "ENG-... (optional)" });
  ask("Record an artifact", h("div", { className: "fields" }, labelled("Name", name), labelled("Exact revision", rev), labelled("Type", type), labelled("File in the workspace", path), labelled("Made from (artifact IDs)", from), labelled("Task", task)), "Record", () => eos("/artifacts", { name: name.value, revision: rev.value, type: type.value, path: path.value.trim(), inputs: from.value.split(",").map((x) => x.trim()).filter(Boolean), task_id: task.value.trim() || null }));
}

function showReport(r) {
  const tasks = (list) => table(["Task", "Agent", "Why"], list.map((t) => [taskButton(t.id, t.title), t.accountable_agent, t.blocked_reason || t.failure_reason || t.stale_reason || ""]), "None.");
  show(h("h1", {}, "Operations report"), h("p", { className: "muted" }, `Made ${when(r.made_at)} from the records. ${supervisorWord[r.supervisor.state] || words(r.supervisor.state)}.`), h("div", { className: "facts" }, Object.entries(r.counts).map(([k, n]) => h("span", {}, h("b", {}, String(n)), ` ${words(k).toLowerCase()}`))), h("p", {}, `${dollars(r.budget.spent_usd)} of model cost, ${r.budget.tool_calls} tool calls and ${shortTime(r.budget.work_seconds)} of work.`),
    h("h2", {}, "Decisions for you"), table(["Kind", "ID", "What"], r.decisions.map((d) => [words(d.kind), /^ENG-/.test(d.id) ? taskButton(d.id) : need(d.id), d.what]), "None."), h("h2", {}, "Next actions"), table(["Subject", "Action"], r.next_actions.map((a) => [/^ENG-\w+$/.test(a.subject) ? taskButton(a.subject) : need(a.subject), a.action]), "None."),
    h("h2", {}, "Unknown outcomes"), tasks(r.unknown), h("h2", {}, "Failed"), tasks(r.failed), h("h2", {}, "Blocked"), tasks(r.blocked), h("h2", {}, "Waiting for input"), tasks(r.waiting_for_input),
    h("h2", {}, "Waiting for approval"), table(["Run", "Call", "Risk", "Since"], r.awaiting_approval.map((x) => [String(x.id), `${x.connector}: ${x.tool}`, words(x.risk), when(x.created_at)]), "None."), h("h2", {}, "Waiting for verification"), table(["Task", "Reviewer", "Since"], r.reviews.map((x) => [taskButton(x.task_id), x.reviewer, when(x.created_at)]), "None."),
    h("h2", {}, "Out of date"), table(["ID", "Why"], [...r.stale_tasks.map((t) => [taskButton(t.id), t.reason]), ...r.stale_artifacts.map((a) => [`${a.name} ${a.revision}`, a.stale_reason])], "None."), h("h2", {}, "Workflows"), table(["Workflow", "State"], r.workflows.map((w) => [`${w.name} (${w.id})`, status(w.status)]), "None."),
    h("h2", {}, "Agents"), table(["Agent", "Tasks", "Verified", "Failed", "Cost", "Tool calls"], r.agents.map((a) => [a.agent, String(a.tasks), String(a.verified), String(a.failed), dollars(a.spent_usd), String(a.tool_calls)]), "No agent has a task."), h("h2", {}, "Connectors"), table(["Connector", "State", "Last successful call"], r.connectors.map((c) => [c.label, status(c.health), when(c.last_successful_run) || "Never"]), ""), closeButton());
}

async function agentsPage() {
  const tabs = { ...Object.fromEntries(Object.entries(TABS).map(([k, [label]]) => [k, label])), jobs: "Jobs and limits" };
  const nav = h("div", { className: "tabs", role: "tablist", "aria-label": "AI agents" }, Object.entries(tabs).map(([k, label]) => h("button", { type: "button", role: "tab", "aria-selected": String(k === eosTab), onclick: () => goTab(k) }, label)));
  const head = [bar("AI agents", action("Refresh", render)), nav];
  if (eosTab === "jobs") return [...head, await agentJobs()];
  const [o, fleet] = await Promise.all([eos(""), eos("/fleet")]); o.fleet = fleet;
  if (fleet.some((a) => a.status === "working")) refreshSoon();
  return [...head, await TABS[eosTab][1](o)];
}
