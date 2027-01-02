"use strict";
/* The pages added in version 0.3. They use the helpers in app.js, which loads after this file. */

const section = (title, ...kids) => h("section", { className: "panel" }, h("h2", {}, title), kids);
const SUFFIX = [["_g_s", "g/s"], ["_n_per_kw", "N/kW"], ["_mpa", "MPa"], ["_mohm", "mΩ"], ["_deg", "°"], ["_pct", "%"], ["_ah", "Ah"], ["_wh", "Wh"], ["_hz", "Hz"], ["_mm", "mm"], ["_c", "°C"], ["_g", "g"], ["_n", "N"], ["_w", "W"], ["_a", "A"], ["_v", "V"], ["_s", "s"]];
/* "max_thrust_n" becomes "Max thrust (N)". */
const measure = (k) => { const s = SUFFIX.find(([end]) => k.endsWith(end)); return s ? `${words(k.slice(0, -s[0].length))} (${s[1]})` : words(k); };
const flat = (x) => Array.isArray(x) ? x.join(", ") : x;
const refs = (list) => list.map((r, i) => [i > 0 && ", ", h("button", { type: "button", className: "text", onclick: () => openItem(r) }, r)]);
const labelled = (text, input) => h("label", {}, text, input);
const tick = (text, input) => h("label", { className: "check" }, input, text);
const choose = (options, label) => h("select", { "aria-label": label }, options.map((o) => Array.isArray(o) ? h("option", { value: o[0] }, o[1]) : h("option", { value: o }, words(o))));
const typed = (type, label, props = {}) => h("input", { type, "aria-label": label, ...(type === "number" ? { step: "any" } : {}), ...props });
const addButton = (kind, label) => h("button", { type: "button", onclick: () => editItem(kind) }, label);
const itemsOf = (kind) => api(`/items?kind=${kind}`);
const named = (i) => [i.ref, `${i.ref} ${i.title}`];
const chosen = (box) => [...box.querySelectorAll("input:checked")].map((i) => i.value);
const units = { hover_thrust_per_rotor_n: "N", propulsion_w: "W", electronics_w: "W", hover_power_w: "W", battery_v: "V", usable_energy_wh: "Wh", hover_current_a: "A", hover_voltage_v: "V", endurance_min: "min", battery_only_min: "min", full_thrust_w: "W", full_thrust_current_a: "A", mass_kg: "kg", air_density: "kg/m³", thrust_ratio: "", thrust_ratio_one_motor_out: "" };

/* ---- system design ---- */
async function designPage() {
  const d = await api("/design");
  return [bar("System design", addButton("load", "Add a power load"), addButton("interface", "Add a wire or interface"), h("button", { type: "button", className: "primary", onclick: () => editItem("design") }, "Add a design")),
    h("p", {}, "First sums for thrust, power, battery and flight time. A motor test from the Test bench page replaces the estimate."),
    d.designs.length ? d.designs.map((x) => section([refs([x.ref]), ` ${x.title} `, status(x.verdict)],
      h("div", { className: "facts" }, Object.entries(units).filter(([k]) => x[k] !== null && x[k] !== undefined).map(([k, u]) => h("span", {}, h("b", {}, Number(x[k]).toLocaleString()), ` ${u} `, h("span", { className: "muted" }, name(k).replace(/ \(.*\)$/, "").replace(/ (n|w|v|wh|a|min|kg)$/, "").toLowerCase())))),
      x.missing.length > 0 && h("div", { className: "amber" }, "Still needed: ", x.missing.join("; "), "."),
      table(["Check", "Value", "Limit", "Result"], x.checks.map((c) => [h("div", {}, c.check, c.why && h("div", { className: "red" }, c.why)), num(c.value), c.limit === null || c.limit === undefined ? "Not set" : `${c.at_least ? "At least" : "At most"} ${c.limit} ${c.unit}`, status(c.result)]), ""),
      h("details", {}, h("summary", {}, "How this was worked out"), h("ul", {}, x.notes.map((n) => h("li", {}, n)))))) : h("p", { className: "muted" }, "No designs yet. Add one with the rotors, propeller, battery and limits."),
    h("h2", {}, "Power rails"), table(["Rail", "Voltage", "Mean load (W)", "Peak load (W)", "Supply (W)", "Records", "Problem"], (d.designs[0]?.rails || []).map((r) => [r.rail, r.voltage_v ? `${r.voltage_v} V` : "", num(r.mean_w), num(r.peak_w), num(r.supply_w), h("div", {}, refs(r.items)), h("span", { className: "red" }, r.problems.join(", "))]),
      d.loads ? "Add a design to see its rails." : "No power loads yet."),
    h("h2", {}, "Wires and connectors"), h("p", { className: "muted" }, `Limits: ${d.interfaces.limits.max_drop_pct}% voltage drop and ${d.interfaces.limits.max_current_density_a_mm2} A/mm², from config/aircraft.json.`),
    table(["ID", "Interface", "Voltage drop (%)", "Loss (W)", "A/mm²", "Problem"], d.interfaces.rows.map((r) => [refCell(r), r.title, num(r.drop_pct), num(r.loss_w), num(r.density_a_mm2), h("span", { className: "red" }, r.problems.join("; "))]), "No interfaces yet.")];
}

/* ---- analysis ---- */
async function analysisPage() {
  const a = await api("/analysis"), list = await recordsPage("analysis"), out = h("div"), body = h("div");
  const which = choose(Object.entries(a.methods).map(([k, m]) => [k, m.label]), "Calculation"), title = typed("text", "Title"), area = typed("text", "Area");
  which.addEventListener("change", draw);
  function draw() {
    const m = a.methods[which.value], inputs = {};
    const material = m.material && choose(Object.keys(a.materials.materials).map((x) => [x, x]), "Material");
    for (const [k, s] of Object.entries(m.inputs)) inputs[k] = typed("number", words(k), { value: s.default ?? "" });
    const send = (keep) => async () => {
      const r = await api("/analysis", { calculation: which.value, material: material ? material.value : "", inputs: Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value])), ...(keep ? { title: title.value.trim(), area: area.value.trim() } : {}) });
      out.replaceChildren(h("p", {}, status(r.result.ok ? "meets the limit" : "not met")), table(["Result", "Value"], Object.entries(r.result).filter(([k]) => k !== "ok").map(([k, v]) => [measure(k), String(flat(v) || (v === 0 ? 0 : "None"))]), ""));
      if (r.record) { toast(`Saved as ${r.record}`); render(); }
    };
    out.replaceChildren();
    body.replaceChildren(h("div", { className: "fields" }, material && labelled("Material", material), Object.entries(m.inputs).map(([k, s]) => labelled(`${words(k).replace(/ (mm|g|n|w|kg|c|m2|m s|pct|deg)$/, "")}${s.unit ? ` (${s.unit})` : ""}`, inputs[k]))),
      h("p", { className: "muted" }, m.assumptions), h("div", { className: "bar" }, action("Calculate", send(false), { className: "primary" })), out,
      h("div", { className: "bar" }, h("label", {}, "Title", title), h("label", {}, "Area", area), action("Calculate and keep as a record", async () => { if (!title.value.trim()) throw new Error("Give the record a title"); await send(true)(); })));
  }
  draw();
  return [bar("Analysis"), h("p", {}, "Quick sums for strength, vibration, heat and wind. For full simulations, connect Ansys or OpenFOAM under ", h("a", { href: "#connectors" }, "Tool connections"), "."), section("Quick calculation", labelled("Calculation", which), body), h("p", { className: "muted" }, a.materials.about), h("h2", {}, "Analysis records"), list.slice(1)];
}

/* ---- test bench ---- */
function curve(points) {
  const W = 520, H = 170, L = 46, B = 26, x1 = Math.max(...points.map((p) => p.thrust_n)), y1 = Math.max(...points.map((p) => p.power_w));
  const svg = (t, p, ...k) => { const e = document.createElementNS("http://www.w3.org/2000/svg", t); for (const [a, v] of Object.entries(p)) e.setAttribute(a, v); e.append(...k); return e; };
  const x = (v) => L + v / x1 * (W - L - 12), y = (v) => H - B - v / y1 * (H - B - 14);
  return svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "curve", role: "img", "aria-label": "Electrical power against thrust" },
    svg("line", { x1: L, y1: H - B, x2: W - 12, y2: H - B, class: "axis" }), svg("text", { x: L, y: 10 }, `${Math.round(y1)} W`), svg("text", { x: W - 12, y: H - 8, "text-anchor": "end" }, `${x1.toFixed(1)} N thrust`),
    svg("polyline", { points: points.map((p) => `${x(p.thrust_n)},${y(p.power_w)}`).join(" "), class: "line" }),
    ...points.map((p) => svg("circle", { cx: x(p.thrust_n), cy: y(p.power_w), r: 4, class: "dot" }, svg("title", {}, `${p.throttle_pct}% throttle: ${p.thrust_n} N, ${p.power_w} W, ${p.n_per_kw} N/kW`))));
}

async function benchPage() {
  const [b, evidence, instruments, components, releases, batteries] = await Promise.all([api("/bench"), itemsOf("evidence"), itemsOf("instrument"), itemsOf("component"), itemsOf("release"), itemsOf("battery")]);
  const images = evidence.filter((e) => /\.(elf|hex)$/i.test(e.data.path || ""));
  const type = choose(["motor", "battery", "esc"], "Test type"), file = typed("file", "Bench file", { accept: ".csv" }), subject = typed("text", "Subject", { placeholder: "Serial number or BAT-001" });
  const names = h("datalist", { id: "packs" }, batteries.map((x) => h("option", { value: x.ref }, x.title))); subject.setAttribute("list", "packs");
  const tools = h("div", {}, instruments.filter((i) => i.status === "in_use").map((i) => tick(`${i.ref} ${i.title}`, typed("checkbox", i.ref, { value: i.ref }))));
  const board = choose(Object.entries(b.flash.targets).map(([k, t]) => [k, `${words(k)} (${t.chip})`]), "Board"), image = choose(images.map(named), "Image"), probe = typed("text", "Probe serial number"), purpose = choose([["bench", "Bench test"], ["release", "Signed release"]], "Purpose");
  const release = choose([["", "None"], ...releases.filter((r) => r.status === "released").map(named)], "Release"), part = choose([["", "Not recorded"], ...components.map(named)], "Component");
  const off = typed("checkbox", "Propellers"), power = typed("checkbox", "Power"), off2 = typed("checkbox", "Propellers"), power2 = typed("checkbox", "Power");
  const link = typed("text", "Connection", { placeholder: "COM5" }), baud = typed("number", "Baud rate", { value: 115200 }), scenario = choose([["", "All board checks"], ...b.hil.scenarios.map((s) => [s.name, s.name])], "Scenario"), tested = choose([["", "Not recorded"], ...images.map(named)], "Image on the board");
  const fw = typed("file", "Firmware file", { accept: ".elf,.hex" });
  return [bar("Test bench", action("Refresh", render)), h("p", {}, "Bench results, flashing and tests on real hardware. docs/BENCH.md describes the setup."),
    section("Import a bench test", h("div", { className: "fields" }, labelled("Test type", type), labelled("CSV file", file), labelled("Belongs to", subject)), names, instruments.length > 0 && [h("p", {}, "Instruments used"), tools],
      action("Import and check", async () => {
        const r = await api("/bench", { type: type.value, path: await upload(file), subject: subject.value.trim(), instruments: chosen(tools) });
        show(h("h1", {}, `Result ${r.evidence}`), h("p", {}, r.outside_limits.length ? h("span", { className: "red" }, `Outside its limit: ${r.outside_limits.join("; ")}.`) : r.limits_set ? "Nothing is outside the limits that are set." : h("span", { className: "amber" }, "No limits are set in config/bench.json, so this was only recorded.")),
          r.not_measured.length > 0 && h("p", { className: "amber" }, `Not measured: ${r.not_measured.map(measure).join(", ")}.`), r.warnings.map((w) => h("p", { className: "amber" }, w)), r.result.curve && curve(r.result.curve),
          table(["Measure", "Value"], Object.entries(r.result).filter(([k]) => k !== "curve").map(([k, v]) => [measure(k), v === null ? "Not measured" : String(v)]), ""), closeButton()); render();
      }, { className: "primary" })),
    h("h2", {}, "Bench results"), table(["ID", "Test", "Date", "Main result", "Limits"], b.results.map((r) => [refCell(r), r.title, when(r.at), r.kind === "motor" ? `${r.max_thrust_n} N at ${r.max_power_w} W` : r.kind === "battery" ? `${r.capacity_ah} Ah, ${r.resistance_mohm ?? "unknown"} mΩ` : `${r.max_temperature_c} °C${r.efficiency_pct ? `, ${r.efficiency_pct}% efficient` : ""}`,
      r.outside_limits.length ? h("span", { className: "red" }, r.outside_limits.join("; ")) : r.limits_set ? h("span", { className: "green" }, "Nothing outside") : h("span", { className: "amber" }, "None set")]), "No bench tests yet."),
    section("Flash a board", h("p", {}, "Writes one image to one board over ST-Link or J-Link, reads it back and records it. You approve the exact image first."),
      h("div", { className: "bar" }, fw, action("Add firmware file", async () => { const r = await api("/evidence", { path: await upload(fw), title: `Firmware ${fw.files[0].name}` }); toast(`Added as ${r.ref}`); render(); })),
      images.length === 0 && h("p", { className: "amber" }, "Add an .elf or .hex file first."),
      h("div", { className: "fields" }, labelled("Board", board), labelled("Image", image), labelled("Probe serial number", probe), labelled("Purpose", purpose), labelled("Release", release), labelled("Serialised component", part)),
      tick("The propellers are removed", off), tick("The motor power is disconnected", power),
      action("Ask to flash", () => callTool("aerora", "flash_board", { target: board.value, image: image.value, probe: probe.value.trim(), purpose: purpose.value, propellers_removed: off.checked, power_stage_off: power.checked, ...(release.value ? { release: release.value } : {}), ...(part.value ? { component: part.value } : {}) }, `Flash ${board.value}`), { className: "primary", disabled: !images.length }),
      b.flash.history.length > 0 && table(["When", "Board", "Image", "Purpose", "Result"], b.flash.history.map((x) => [when(x.at), words(x.target), h("div", {}, refs([x.image])), words(x.purpose), status(x.result)]), "")),
    section("Hardware-in-the-loop test", h("p", {}, "Talks to a flight controller over MAVLink and checks its answers against the limits in config/hil.json. In a simulated flight, the board gets simulated sensor values and its motor commands fly a model of the aircraft. Restart the board before each flight."),
      table(["Scenario", "Type", "Last result", "Problem"], b.hil.scenarios.map((s) => { const r = s.result; return [h("div", {}, s.name, h("div", { className: "muted" }, s.about)), s.simulated ? "Simulated flight" : "Board check", status(s.missing ? "not set up" : r ? (s.current ? r.status : "out of date") : "not run"), s.missing ? words(s.missing) : r?.problems.join(", ") || ""]; }), ""),
      h("div", { className: "fields" }, labelled("Connection", link), labelled("Baud rate", baud), labelled("Scenario", scenario), labelled("Image on the board", tested)), tick("The propellers are removed", off2), tick("The motor power is disconnected", power2),
      action("Ask to run", () => callTool("aerora", "hil_test", { connection: link.value.trim(), baud: Number(baud.value), propellers_removed: off2.checked, motor_power_off: power2.checked, ...(scenario.value ? { scenario: scenario.value } : {}), ...(tested.value ? { image: tested.value } : {}) }, "Hardware-in-the-loop test"), { className: "primary" }))];
}

/* ---- purchasing ---- */
let aircraftToBuild = 1;
async function purchasingPage() {
  const p = await api(`/purchasing?aircraft=${aircraftToBuild}`), count = typed("number", "Aircraft to build", { value: aircraftToBuild, min: 1, step: 1, style: "width:90px;margin:0" });
  const supplier = choose([["", "Choose a supplier"], ...p.suppliers.filter((s) => s.status !== "blocked").map((s) => [s.ref, `${s.title}${s.status === "approved" ? "" : " (not approved yet)"}`])], "Supplier");
  const source = choose([["digikey and mouser", "DigiKey and Mouser"], ["mouser", "Mouser only"]], "Price source"), box = h("div");
  const quantity = Object.fromEntries(p.shortages.map((s) => [s.ref, typed("number", `Quantity of ${s.ref}`, { value: s.buy, min: 1, step: 1, style: "width:90px" })]));
  box.append(table(["", "ID", "Part", "Need", "Have", "On order", "Buy", "Cost each (INR)", "Live offer"], p.shortages.map((s) => [typed("checkbox", `Order ${s.ref}`, { value: s.ref }), refCell(s), s.title, num(s.need), num(s.have), num(s.on_order), quantity[s.ref], num(s.unit_cost_inr),
    s.offer ? h("div", {}, `${s.offer.distributor}: ${s.offer.unit_price ?? "no price"} ${s.offer.currency}, ${s.offer.stock ?? "unknown"} in stock`, h("div", { className: "muted" }, when(s.offer.at))) : ""]), "Nothing is short."));
  return [bar("Purchasing", addButton("supplier", "Add a supplier")), p.rates.warning && h("p", { className: "amber" }, `${p.rates.warning}. Set them in config/purchasing.json.`),
    !p.rates.rates_to_inr.USD && h("p", { className: "amber" }, "The US dollar rate is not set in config/purchasing.json, so live prices in dollars are not turned into rupees."),
    section("Live prices", h("p", {}, "Looks up price, stock and lifecycle for every part with a part number. Part numbers and quantities go to the distributors."), h("div", { className: "bar", style: "margin:0" }, source, action("Update prices", () => callTool("aerora", "update_live_prices", { source: source.value, aircraft: aircraftToBuild }, "Update live prices"), { className: "primary" }))),
    h("div", { className: "bar", style: "margin-top:22px" }, h("h2", { style: "margin:0 auto 0 0" }, "Parts to buy"), h("label", { style: "margin:0;display:flex;gap:8px;align-items:center;white-space:nowrap" }, "Aircraft to build", count), action("Show", async () => { aircraftToBuild = Math.max(1, Math.round(Number(count.value)) || 1); render(); })), box,
    p.shortages.length > 0 && h("div", { className: "bar", style: "margin-top:10px" }, supplier, action("Draft an order for the ticked parts", async () => {
      const lines = chosen(box).map((r) => ({ part: r, quantity: Number(quantity[r].value) })); if (!lines.length || !supplier.value) throw new Error("Tick the parts and choose a supplier");
      const po = await api("/orders", { supplier: supplier.value, lines }); await openItem(po.ref); render();
    }, { className: "primary" })),
    h("h2", {}, "Purchase orders"), table(["ID", "Order", "Total (INR)", "Expected", "Status"], p.orders.map((o) => [refCell(o), o.title, num(o.data.total_inr), h("span", { className: o.late ? "red" : "" }, o.data.expected ? `${o.data.expected}${o.late ? " (late)" : ""}` : ""), status(o.status)]), "No orders yet."),
    h("h2", {}, "Suppliers"), table(["ID", "Supplier", "Lead time (days)", "Status"], p.suppliers.map((s) => [refCell(s), s.title, num(s.data.lead_time_days), status(s.status)]), "No suppliers yet.")];
}

/* ---- production ---- */
async function productionPage() {
  const p = await api("/production"), craft = await itemsOf("aircraft"), win = choose(p.instructions.map(named), "Instruction"), ac = choose([["", "No aircraft"], ...craft.map(named)], "Aircraft"), due = typed("date", "Due");
  const open = p.work_orders.filter((w) => !["complete", "cancelled"].includes(w.status));
  return [bar("Production", addButton("work_instruction", "Write an instruction"), addButton("inspection", "Plan an inspection"), addButton("defect", "Report a defect")),
    section("Start a work order", p.instructions.length ? [h("div", { className: "fields" }, labelled("Work instruction", win), labelled("Aircraft", ac), labelled("Due", due)), action("Start", async () => { const w = await api("/work", { instruction: win.value, aircraft: ac.value, due: due.value }); await openItem(w.ref); render(); }, { className: "primary" })]
      : h("p", { className: "muted" }, "Write a work instruction and approve it first. Number each step, one per line. Add [second person] to a step that someone else must check, and [measure] to one that needs a value and an instrument.")),
    h("h2", {}, "Open work orders"), table(["ID", "Work", "Aircraft", "Due", "Steps signed", "Status"], open.map((w) => [refCell(w), w.title, w.data.aircraft, w.data.due, `${(w.data.steps || []).filter((s) => s.by).length} of ${(w.data.steps || []).length}`, status(w.status)]), "None open."),
    h("h2", {}, "Inspections to do"), table(["ID", "Inspection", "Type", "Quantity"], p.inspections.map((i) => [refCell(i), i.title, words(i.data.type || ""), num(i.data.quantity)]), "None planned."),
    p.inspected > 0 && h("p", {}, `${p.accepted} of ${p.inspected} inspected pieces were accepted (${Math.round(1000 * p.accepted / p.inspected) / 10}%).`),
    h("h2", {}, "Open defects"), table(["ID", "Defect", "Severity", "Cause", "Status"], p.open_defects.map((d) => [refCell(d), d.title, status(d.data.severity || "low"), d.data.cause || "Not found yet", status(d.status)]), "None open."),
    p.defects_by_cause.length > 0 && table(["Most common cause", "Defects"], p.defects_by_cause.map(([k, n]) => [k, num(n)]), ""),
    h("div", { className: "bar", style: "margin-top:22px" }, h("h2", { style: "margin:0 auto 0 0" }, "Measuring instruments"), addButton("instrument", "Add an instrument")), table(["ID", "Instrument", "Calibration due", "Problem"], p.instruments.map((i) => [refCell(i), i.title, i.due, h("span", { className: "red" }, i.problem || "")]), "None yet.")];
}

/* ---- fleet ---- */
async function fleetPage() {
  const f = await api("/fleet"), left = (s) => Object.entries(s.left).map(([k, v]) => `${v} ${k}`).join(", ");
  return [bar("Fleet and maintenance", action("Open the work that is due", async () => { const r = await api("/fleet", {}); toast(r.opened.length ? `Opened ${r.opened.join(", ")}` : "Nothing new is due"); render(); }, { className: "primary" })),
    h("p", {}, "Hours and cycles come from the flight log. Aerora opens due maintenance once a day while it runs. Set the intervals in config/maintenance.json."),
    f.flights_without_aircraft.length > 0 && h("p", { className: "amber" }, "These flights name no aircraft, so they are not counted: ", refs(f.flights_without_aircraft)),
    f.aircraft.length ? f.aircraft.map((a) => section([refs([a.ref]), ` ${a.title} `, status(a.status)], h("p", {}, `${a.hours} hours in ${a.flights} flights.`, a.without_time.length > 0 && h("span", { className: "amber" }, ` ${a.without_time.length} flights have no duration.`)),
      a.grounded_by.length > 0 && h("p", { className: "red" }, `Do not fly before this is done: ${a.grounded_by.join(", ")}.`),
      a.open_work.length > 0 && table(["ID", "Open maintenance", "Due"], a.open_work.map((w) => [refCell(w), w.title, w.due]), ""),
      a.schedule.length > 0 && table(["Item", "Left", "Last done", "State"], a.schedule.map((s) => [s.name, left(s), s.last_done || "Never", status(s.state)]), ""))) : h("p", { className: "muted" }, "No aircraft yet. Add one under Aircraft."),
    h("div", { className: "bar", style: "margin-top:22px" }, h("h2", { style: "margin:0 auto 0 0" }, "Batteries"), addButton("battery", "Add a battery")),
    table(["ID", "Battery", "Cycles", "Limit", "Health (%)", "Measured", "Problem", "Status"], f.batteries.map((b) => [refCell(b), b.title, num(b.cycles), num(b.max_cycles), num(b.health_pct), b.measured_on, h("div", {}, h("div", { className: "red" }, b.problems.join("; ")), h("div", { className: "amber" }, b.gaps.join("; "))), status(b.status)]), "No batteries yet.")];
}

/* ---- software security ---- */
async function securityPage() {
  const s = await api("/security"), rel = choose(s.releases.map(named), "Release"), short = (list) => list.length ? h("details", {}, h("summary", {}, String(list.length)), list.map((x) => typeof x === "string" ? x : `${x.name} (${x.licence})`).join(", ")) : "0";
  const vulns = Object.entries(s.osv?.found || {}).flatMap(([p, list]) => list.map((v) => [p, `${v.name} ${v.version}`, h("div", {}, v.ids.map((id) => h("a", { href: `https://osv.dev/vulnerability/${encodeURIComponent(id)}`, target: "_blank", rel: "noreferrer", style: "margin-right:8px" }, id)))]));
  return [bar("Software security", action("Make component lists", () => callTool("aerora", "make_component_lists", {}, "Make component lists")), action("Check for vulnerabilities", () => callTool("aerora", "check_vulnerabilities", {}, "Check for known vulnerabilities"), { disabled: !s.sbom })),
    h("p", {}, "What third-party software is inside each product, under which licence, and what is known to be unsafe. Add copied code by hand in config/third_party.json."),
    s.sbom ? [h("p", { className: "muted" }, `Made ${when(s.sbom.at)}.`), table(["Product", "Components", "Licences to review", "No licence found", "Version not fixed", "List"], s.sbom.products.map((p) => [p.product, num(p.components), short(p.review), short(p.no_licence), short(p.not_pinned), fileLink(p.file)]), ""),
      s.sbom.skipped.map((x) => h("p", { className: "amber" }, `${x.product} is not in the list: ${x.why}.`))] : h("p", { className: "muted" }, "No component lists yet."),
    h("h2", {}, "Known vulnerabilities"), s.osv ? [table(["Product", "Component", "Entries"], vulns, `None found on ${when(s.osv.at)}.`), s.osv.not_checked.map((x) => h("p", { className: "amber" }, `${x}.`))] : h("p", { className: "muted" }, "Not checked yet. Package names and versions are sent to osv.dev; your own packages are left out."),
    h("h2", {}, "Signed releases"), h("p", {}, "Signing records the checksum of each file linked to a release. Flashing for release accepts only signed files."),
    table(["ID", "Release", "Signed", "Approved by", "State"], s.signed.map((r) => [refCell(r), r.title, when(r.signed_at), r.approved_by, h("div", {}, status(r.valid ? "valid" : "not valid"), r.problem && h("div", { className: "red" }, r.problem))]), "None signed yet."),
    s.releases.length > 0 && h("div", { className: "bar", style: "margin-top:10px" }, rel, action("Ask to sign", () => callTool("aerora", "sign_release", { release: rel.value }, `Sign ${rel.value}`), { className: "primary" }))];
}

/* ---- AI agents ---- */
const dollars = (n) => `$${Number(n).toFixed(2)}`;
function engineeringGraph(tasks) {
  if (!tasks.length) return h("p", { className: "muted" }, "Create a workflow plan to see its dependency graph.");
  const byId = new Map(tasks.map((task) => [task.id, task])), depths = new Map();
  const depthOf = (task, path = new Set()) => {
    if (depths.has(task.id)) return depths.get(task.id);
    if (path.has(task.id)) return 0;
    const next = new Set(path).add(task.id);
    const depth = task.dependencies.reduce((value, id) => byId.has(id) ? Math.max(value, depthOf(byId.get(id), next) + 1) : value, 0);
    depths.set(task.id, depth); return depth;
  };
  const levels = new Map();
  for (const task of tasks) { const depth = depthOf(task); if (!levels.has(depth)) levels.set(depth, []); levels.get(depth).push(task); }
  const positions = new Map(), gapX = 280, gapY = 118, nodeW = 236, nodeH = 84, maxDepth = Math.max(...levels.keys()), maxRows = Math.max(...[...levels.values()].map((items) => items.length));
  for (const [depth, level] of levels) level.forEach((task, index) => positions.set(task.id, { x: 24 + depth * gapX, y: 24 + index * gapY }));
  const width = 48 + (maxDepth + 1) * gapX, height = 48 + maxRows * gapY;
  const make = (tag, attrs = {}, ...children) => { const el = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value); el.append(...children); return el; };
  const svg = make("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "img", "aria-label": "Engineering task dependency graph" },
    make("defs", {}, make("marker", { id: "engineering-arrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 6, markerHeight: 6, orient: "auto-start-reverse" }, make("path", { d: "M 0 0 L 10 5 L 0 10 z", class: "engineering-edge-arrow" }))));
  for (const task of tasks) for (const dependency of task.dependencies) {
    const from = positions.get(dependency), to = positions.get(task.id); if (!from || !to) continue;
    const x1 = from.x + nodeW, y1 = from.y + nodeH / 2, x2 = to.x, y2 = to.y + nodeH / 2, bend = Math.max(28, (x2 - x1) / 2);
    svg.append(make("path", { d: `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`, class: "engineering-edge", "marker-end": "url(#engineering-arrow)" }));
  }
  for (const task of tasks) {
    const { x, y } = positions.get(task.id), node = make("g", { class: `engineering-node engineering-node-${task.status}`, role: "button", tabindex: "0", "aria-label": `${task.id}: ${task.objective}; ${words(task.status)}`, "data-task-id": task.id });
    node.append(make("title", {}, document.createTextNode(`${task.id}: ${task.objective} (${words(task.status)})`)),
      make("rect", { x, y, width: nodeW, height: nodeH, rx: 8 }),
      make("text", { x: x + 12, y: y + 23, class: "engineering-node-title" }, document.createTextNode(`${task.id} · ${words(task.status)}`)),
      make("text", { x: x + 12, y: y + 48, class: "engineering-node-objective" }, document.createTextNode(task.objective.length > 29 ? `${task.objective.slice(0, 28)}…` : task.objective)),
      make("text", { x: x + 12, y: y + 68, class: "engineering-node-owner" }, document.createTextNode(task.accountable_agent)));
    const openTask = () => { const details = document.getElementById(`engineering-task-${task.id}`); if (details) { details.open = true; details.scrollIntoView({ behavior: "smooth", block: "center" }); } };
    node.addEventListener("click", openTask); node.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); openTask(); } }); svg.append(node);
  }
  return h("div", { className: "engineering-graph-scroll" }, svg);
}
async function agentsPage() {
  const a = await api("/agents"), s = a.settings, role = choose(Object.entries(a.roles).map(([k, r]) => [k, r.label]), "Agent"), task = h("textarea", { "aria-label": "Job" }), about = h("div");
  const eos = await api("/engineeringos");
  const tokens = meta.admin ? await api("/engineeringos/agents/tokens") : [];
  const workflow = choose(eos.workflow_templates.map((w) => [w.id, w.name]), "Workflow template"), owner = typed("text", "Human owner", { value: meta.actor?.startsWith("human:") ? meta.actor : "" }), baseline = h("textarea", { "aria-label": "Exact source baseline JSON", placeholder: '{"fusion_design_revision":"..."}' }), inputs = h("textarea", { "aria-label": "Supplied workflow inputs JSON", placeholder: '{"fusion_design_revision":"..."}' });
  const tokenAgent = choose(eos.registry.agents.map((agent) => [agent.name, agent.name]), "Specialist agent");
  const draw = () => { const r = a.roles[role.value]; about.replaceChildren(h("p", {}, r.about), h("p", { className: "muted" }, "For example: ", r.examples.map((x, i) => [i > 0 && " ", h("button", { type: "button", className: "text", onclick: () => { task.value = x; task.focus(); } }, x)]))); };
  role.addEventListener("change", draw); draw();
  if (a.runs.some((r) => r.status === "running")) refreshSoon();
  return [bar("AI agents and EngineeringOS", action("Refresh", render)), h("p", {}, "Each agent reads records and tools, works a problem through and prepares the next step. Anything that changes a design, a board or a file outside the records waits for you under ", h("a", { href: "#approvals" }, "Approvals"), "."),
    section("EngineeringOS task and review queue", h("p", { className: "muted" }, `Supervisor monitor: ${words(eos.supervisor.state)}. Registry: ${eos.registry.agent_count || 0} Claude Code definitions; runtime execution remains separately verified.`),
      h("div", { className: "facts" }, ...Object.entries(eos.counts).filter(([, n]) => n).map(([k, n]) => h("span", {}, h("b", {}, String(n)), ` ${words(k)}`))),
      h("h3", {}, "Connector health"), h("p", { className: "muted" }, "These are the current Aerora Hub states. Off means no live session is connected; enabled configuration alone does not verify availability."),
      table(["Connector", "Area", "Enabled", "Connection", "Tools", "Status"], eos.connectors.map((c) => [c.label, c.area || "—", c.enabled ? "Yes" : "No", status(c.state), c.tools, c.error || c.about || ""]), "No connectors are configured."),
      h("details", {}, h("summary", {}, "Agent registry and runtime roles"), table(["Agent", "Domain", "Definition", "Runtime verified"], eos.registry.agents.map((x) => [x.name, x.department, x.definition_available ? x.execution_backend : "Definition missing", x.runtime_verified ? "Yes" : "No"]), "Registry unavailable."),
        h("p", { className: "muted" }, `Existing in-app roles: ${eos.registry.in_app_roles.map((x) => x.name).join(", ")}.`)),
      meta.admin && section("Specialist identity tokens", h("p", { className: "muted" }, "Issue a token only for a specialist runtime you intend to start. The token is shown once, is bound to one registry identity, and can claim only that agent's assigned tasks."),
        h("div", { className: "bar" }, tokenAgent, action("Issue specialist token", async () => { try { const issued = await api(`/engineeringos/agents/${encodeURIComponent(tokenAgent.value)}/token`, {}, "POST"); show(h("h2", {}, `Token for ${issued.agent_name}`), h("p", {}, "Copy this token now. It cannot be retrieved later; revoke it here if it is lost."), h("pre", { style: "white-space:pre-wrap;overflow-wrap:anywhere" }, issued.token), closeButton()); render(); } catch (err) { toast(err.message); } }, { className: "primary" })),
        table(["Agent", "Created", "State", ""], tokens.map((token) => [token.agent_name, when(token.created_at), token.revoked_at ? status("revoked") : status("active"), !token.revoked_at && action("Revoke", async () => { if (!window.confirm(`Revoke the token for ${token.agent_name}?`)) return; await api(`/engineeringos/agents/tokens/${token.token_id}`, {}, "DELETE"); toast("Specialist token revoked"); render(); })]), "No specialist tokens have been issued.")),
      section("Create a workflow task plan", h("p", { className: "muted" }, "Supply exact revisions and the template's required inputs. This records a dependency plan; it does not start connectors or physical operations."),
        h("div", { className: "fields" }, labelled("Template", workflow), labelled("Human owner", owner), labelled("Exact source baseline (JSON)", baseline), labelled("Required inputs (JSON)", inputs)),
        action("Create workflow plan", async () => { try { const r = await api("/engineeringos/workflows", { template_id: workflow.value, human_owner: owner.value.trim(), baseline: JSON.parse(baseline.value || "{}"), inputs: JSON.parse(inputs.value || "{}") }); toast(`Created ${r.id} with ${r.task_ids.length} task records`); render(); } catch (err) { toast(err.message); } }, { className: "primary" })),
      h("h3", {}, "Workflow dependency graph"), h("p", { className: "muted" }, "Select a task to open its baseline, contract, evidence and event history."), engineeringGraph(eos.tasks),
      h("h3", {}, "Task dependency map and evidence"), table(["Task", "Accountable agent", "State", "Owner", "Blocked by", "Details"], eos.tasks.map((t) => {
        const dependencies = t.dependencies.map((id) => { const dep = eos.tasks.find((item) => item.id === id); return dep ? `${id} (${words(dep.status)})` : id; });
        const events = eos.events.filter((event) => event.task_id === t.id);
        return [h("div", {}, h("b", {}, t.id), h("div", {}, t.objective)), t.accountable_agent, status(t.status), t.human_owner, dependencies.join(", ") || "None",
          h("details", { id: `engineering-task-${t.id}` }, h("summary", {}, "Inspect"), h("p", { className: "muted" }, `Revision ${t.revision}; lease ${t.lease_owner || "none"}; heartbeat ${when(t.heartbeat_at) || "not recorded"}.`),
            h("h4", {}, "Exact baseline"), h("pre", {}, JSON.stringify(t.baseline, null, 2)), h("h4", {}, "Task contract"), h("pre", {}, JSON.stringify(t.contract, null, 2)),
            h("h4", {}, "Attached evidence"), table(["Reference", "Role", "SHA-256", "Attached"], t.evidence.map((item) => [item.evidence_ref, item.role, item.sha256, when(item.attached_at)]), "No evidence attached."),
            h("h4", {}, "Event history"), table(["Time", "Event", "Actor", "Payload"], events.map((event) => [when(event.occurred_at), event.event_type, event.actor, JSON.stringify(event.payload)]), "No events recorded."))];
      }), "No EngineeringOS tasks yet."),
      h("h3", {}, "Workflow runs"), table(["Workflow", "Template revision", "State", "Tasks", "Action"], eos.workflows.map((w) => [w.id, `${w.template_id} @ ${w.template_revision}`, status(w.status), w.task_ids.length,
        meta.admin && action("Run ready read-only tasks", async () => { try { const result = await api(`/engineeringos/workflows/${encodeURIComponent(w.id)}/execute`, {}, "POST"); toast(`${result.started.length} task(s) started; ${result.skipped.length} skipped`); render(); } catch (err) { toast(err.message); } }, { className: "primary" })]), "No workflow runs yet."),
      eos.conflicts.length > 0 && h("p", { className: "amber" }, `Possible duplicate tasks: ${eos.conflicts.map((x) => x.tasks.join(" / ")).join(", ")}.`),
      h("h3", {}, "Independent review queue"), table(["Task", "Reviewer", "Evidence", "State"], eos.reviews.map((r) => [r.task_id, r.reviewer, r.evidence.length ? r.evidence.join(", ") : "Required", status(r.status)]), "No reviews waiting.")),
    h("div", { className: "facts" }, h("span", {}, h("b", {}, dollars(a.month_spent)), ` of ${dollars(s.month_usd)} spent this month`)),
    s.on ? section("Give an agent a job", labelled("Agent", role), about, labelled("Job", task), action("Start", async () => { const r = await api("/agents/start", { role: role.value, task: task.value }); await agentJob(r.id); render(); }, { className: "primary" })) : h("p", { className: "amber" }, meta.admin ? "The agents are off. Set the limits below and turn them on." : "The agents are off. An administrator can turn them on."),
    h("h2", {}, "Jobs"), table(["Job", "Agent", "Started", "Cost", "State", ""], a.runs.map((r) => [h("div", {}, r.task.slice(0, 160), r.note && h("div", { className: "muted" }, r.note)), a.roles[r.role]?.label || r.role, when(r.created_at), dollars(r.spent), status(r.status), action("Open", () => agentJob(r.id))]), "No jobs yet."),
    meta.admin && section("Limits", h("p", {}, "The agents use your own Claude account. The records, files and tool results that they read are sent to Anthropic. Sign in with 'ant auth login', or set ANTHROPIC_API_KEY, then reopen Aerora. docs/SETUP.md has the steps."),
      settingsForm(s, { on: "Agents are on", run_usd: "Limit for one job (US$)", month_usd: "Limit for one month (US$)", model: "Claude model", effort: "Effort (low, medium, high, xhigh or max)" }, (v) => api("/agents/settings", v)))];
}

async function agentJob(id) {
  const r = await api(`/agents/${id}`), text = h("textarea", { "aria-label": "Message to the agent", placeholder: "Add a question or a correction (optional)" });
  const WHO = { you: "You", agent: "Agent", tool: "Used", error: "Tool error" };
  show(h("div", { className: "bar" }, h("h1", {}, `Job ${r.id}`), status(r.status), h("span", { className: "muted" }, dollars(r.spent))), r.note && h("p", { className: "amber" }, r.note),
    r.steps.map((s) => s.who === "tool" ? h("details", { className: "muted" }, h("summary", {}, `Used ${words(s.text).toLowerCase()}${s.input.tool ? `: ${s.input.tool}` : s.input.name ? `: ${s.input.name}` : s.input.ref ? `: ${s.input.ref}` : ""}`), h("pre", {}, JSON.stringify(s.input, null, 2))) : h("div", { className: s.who === "agent" ? "panel" : "muted", style: "white-space:pre-wrap;margin:8px 0" }, h("b", {}, `${WHO[s.who]}: `), s.text)),
    r.calls.length > 0 && [h("h2", {}, "Calls it asked for"), table(["Run", "Tool", "State"], r.calls.map((c) => [String(c.id), `${c.connector}: ${c.tool}`, status(c.status)]), "")],
    h("p", {}, "Read the result before you use it. An agent can be wrong."),
    r.status === "running" ? h("div", { className: "bar" }, action("Refresh", () => agentJob(id)), action("Stop", async () => { await api(`/agents/${id}/stop`, {}); toast("Stopping"); render(); }), closeButton())
      : [text, h("div", { className: "bar", style: "margin-top:10px" }, action("Continue", async () => { await api(`/agents/${id}/continue`, { text: text.value }); await agentJob(id); render(); }, { className: "primary" }), closeButton())]);
}

/* ---- adding tools ---- */
async function addToolPage() {
  const list = await api("/tools"), kind = choose([["program", "A program on this computer"], ["address", "A web address"]], "Type");
  const id = typed("text", "Short name", { placeholder: "torque-tester" }), label = typed("text", "Name"), about = typed("text", "What it does"), command = typed("text", "Program", { placeholder: "uvx" }), args = h("textarea", { "aria-label": "Arguments", placeholder: "One per line" }), env = typed("text", "Environment variables", { placeholder: "SUPPLIER_KEY" }), url = typed("url", "Address", { placeholder: "https://" }), token = typed("text", "Token variable"), minutes = typed("number", "Time limit", { value: 5 }), where = h("div", { className: "fields" });
  const lines = (t) => t.value.split("\n").map((x) => x.trim()).filter(Boolean);
  const draw = () => where.replaceChildren(...(kind.value === "program" ? [labelled("Program", command), labelled("Arguments, one per line", args), labelled("Environment variables it may see (names only)", env)] : [labelled("Address", url), labelled("Variable that holds its access token (name only)", token)]));
  kind.addEventListener("change", draw); draw();
  return [bar("Add a tool"), h("p", {}, "Connect any program that has an MCP server. Every tool in it needs your approval until you mark it as a read. A server runs with your rights on this computer, so add only one that you trust."),
    section("New tool", h("div", { className: "fields" }, labelled("Name", label), labelled("Short name", id), labelled("What it does", about), labelled("Type", kind), labelled("Time limit for one call (minutes)", minutes)), where, h("p", { className: "muted" }, "Never enter a key or password here. Set it as an environment variable in Windows, and enter only the variable's name."),
      action("Add", async () => { await api("/tools/add", { id: id.value, label: label.value, about: about.value, timeout_min: Number(minutes.value), ...(kind.value === "program" ? { command: command.value, args: lines(args), env_from: env.value.split(",") } : { url: url.value, token_env: token.value }) }); toast("Added. Open its rules to test the connection."); render(); }, { className: "primary" })),
    h("h2", {}, "All tools"), table(["Tool", "Runs", "State", ""], list.map((c) => [h("div", {}, c.label, h("div", { className: "muted" }, c.custom ? "Added here" : c.changed_here ? "Changed on this computer" : "Comes with Aerora")), h("code", { style: "overflow-wrap:anywhere" }, c.url || [c.command, ...c.args].join(" ").slice(0, 140)), status(c.enabled ? "on" : "off"),
      h("div", { className: "bar", style: "margin:0" }, action(c.enabled ? "Turn off" : "Turn on", async () => { await api(`/tools/${c.id}/configure`, { enabled: !c.enabled }); render(); }), h("button", { type: "button", onclick: () => toolWhere(c) }, "Change location"),
        c.custom && action("Rules", () => toolRules(c)), c.custom && h("button", { type: "button", onclick: () => show(h("h1", {}, `Remove ${c.label}?`), h("p", {}, "Its connection and rules are removed from this computer. The record of its earlier calls stays."), h("div", { className: "bar" }, action("Remove", async () => { await api(`/tools/${c.id}/remove`, {}); $("dialog").close(); render(); }, { className: "primary" }), closeButton())) }, "Remove"))]), "")];
}

function toolWhere(c) {
  const at = typed("text", c.url ? "Address" : "Program", { value: c.url || c.command }), args = h("textarea", { value: c.args.join("\n") });
  show(h("h1", {}, c.label), h("p", {}, "Where this tool is on this computer. Its approval rules stay the same."), labelled(c.url ? "Address" : "Program", at), !c.url && labelled("Arguments, one per line", args),
    h("div", { className: "bar" }, action("Save", async () => { await api(`/tools/${c.id}/configure`, c.url ? { url: at.value } : { command: at.value, args: args.value.split("\n").map((x) => x.trim()).filter(Boolean) }); $("dialog").close(); render(); }, { className: "primary" }), closeButton()));
}

async function toolRules(c) {
  show(h("h1", {}, `Rules for ${c.label}`), h("p", {}, "Connecting…"), closeButton());
  const tools = await api(`/connectors/${c.id}/tools`).catch((e) => { show(h("h1", {}, c.label), h("div", { className: "note" }, e.message), closeButton()); });
  if (!tools) return;
  const pick = Object.fromEntries(tools.map((t) => { const s = choose([["write", "Needs approval"], ["read", "Read: runs at once"], ["critical", "Critical: type its name"], ["deny", "Never allowed"]], t.name); s.value = t.risk; return [t.name, s]; }));
  show(h("h1", {}, `Rules for ${c.label}`), h("p", {}, "Mark a tool as a read only if it can never change anything, cost money or send data out. Then Claude and the agents may use it without asking."),
    table(["Tool", "What it does", "Rule"], tools.map((t) => [h("code", {}, t.name), t.description.slice(0, 220), pick[t.name]]), "This server has no tools."),
    h("div", { className: "bar", style: "margin-top:14px" }, action("Save", async () => { await api(`/tools/${c.id}/rules`, { rules: Object.fromEntries(Object.entries(pick).map(([k, s]) => [k, s.value])) }); $("dialog").close(); toast("Saved"); render(); }, { className: "primary" }), closeButton()));
}

/* ---- what a record's own window shows for some types ---- */
const ITEM = {
  async purchase_order(i, again) {
    const lines = i.data.lines || [], open = lines.filter((x) => x.received < x.quantity), lot = typed("text", "Lot"), arrived = Object.fromEntries(open.map((x) => [x.part, typed("number", `Arrived ${x.part}`, { min: 0, step: 1, max: x.quantity - x.received })])), price = {};
    const drafting = i.status === "draft", field = (x, k) => { const n = typed("number", `${words(k)} of ${x.part}`, { value: x[k] ?? "", min: 0, style: "width:110px" }); (price[x.part] ||= {})[k] = n; return n; };
    return [table(["Part", "Description", "Quantity", "Price each (INR)", "Received", ...(["ordered", "part_received"].includes(i.status) ? ["Arrived now"] : [])], lines.map((x) => [h("div", {}, refs([x.part])), x.title, drafting ? field(x, "quantity") : num(x.quantity), drafting ? field(x, "unit_cost_inr") : num(x.unit_cost_inr), num(x.received), ...(["ordered", "part_received"].includes(i.status) ? [arrived[x.part] || "Complete"] : [])]), "No lines."),
      h("p", {}, `Total ${Number(i.data.total_inr || 0).toLocaleString()} INR before tax.`),
      h("div", { className: "bar" }, drafting && action("Save lines", async () => { await api(`/orders/${i.ref}/lines`, { lines: lines.map((x) => ({ part: x.part, quantity: price[x.part].quantity.value, unit_cost_inr: price[x.part].unit_cost_inr.value })).filter((x) => Number(x.quantity) > 0) }); await again(); }),
        action("Make the order document", async () => { const r = await api(`/orders/${i.ref}/document`, {}); show(h("h1", {}, `Order ${i.ref}`), h("p", {}, "Aerora does not send it. Check it, then send it to the supplier yourself."), files(r.files), closeButton()); }),
        open.length > 0 && ["ordered", "part_received"].includes(i.status) && [lot, action("Receive goods", async () => { await api(`/orders/${i.ref}/receive`, { received: Object.fromEntries(Object.entries(arrived).map(([k, n]) => [k, n.value])), lot: lot.value }); toast("Booked in. Pass the incoming inspection to add the pieces to stock."); await again(); }, { className: "primary" })],
        i.status === "part_received" && action("The rest will not come", async () => { await api(`/orders/${i.ref}/close-short`, {}); await again(); }))];
  },
  async work_order(i, again) {
    const steps = i.data.steps || [], next = steps.findIndex((s) => !s.by), result = typed("text", "Result or measured value"), tool = typed("text", "Instrument", { placeholder: "INM-001" }), serial = typed("text", "Serial number fitted"), open = ["open", "in_progress"].includes(i.status);
    return [h("p", {}, `From ${i.data.instruction}, revision ${i.data.revision}.`), table(["Step", "What to do", "Signed"], steps.map((s, n) => [String(n + 1), s.text, s.by ? h("div", {}, h("span", { className: "green" }, s.by.split(":").pop()), `, ${when(s.at)}`, [s.result, s.instrument, s.serial].filter(Boolean).length > 0 && h("div", { className: "muted" }, [s.result, s.instrument, s.serial].filter(Boolean).join(", "))) : n === next && open ? h("b", {}, "Next") : ""]), "No steps."),
      open && next >= 0 && [h("div", { className: "fields" }, labelled("Result or value", result), labelled("Instrument", tool), labelled("Serial number fitted", serial)), action(`Sign step ${next + 1}`, async () => { await api(`/work/${i.ref}/sign`, { step: next + 1, result: result.value.trim(), instrument: tool.value.trim(), serial: serial.value.trim() }); await again(); }, { className: "primary" })]];
  },
  async maintenance(i, again) {
    if (i.status === "done") return [];
    const f = Object.fromEntries(["work_done", "parts_replaced", "cause"].map((k) => [k, typed("text", words(k), { value: i.data[k] || "" })])), by = typed("text", "Done by"), on = typed("date", "Done on");
    return [h("h2", {}, "Sign off"), h("div", { className: "fields" }, Object.entries(f).map(([k, n]) => labelled(words(k), n)), labelled("Done by", by), labelled("Done on (empty for today)", on)), action("Sign off", async () => { await api(`/fleet/${i.ref}/done`, { ...Object.fromEntries(Object.entries(f).map(([k, n]) => [k, n.value.trim()])), done_by: by.value.trim(), done_on: on.value }); await again(); }, { className: "primary" })];
  },
  async part(i, again) {
    const change = typed("number", "Change", { step: 1, placeholder: "-4", style: "width:110px" }), why = typed("text", "Reason", { placeholder: "Used in AC-001" }), o = i.data.offer;
    return [o && h("p", {}, `Live offer: ${o.distributor} ${o.sku}, ${o.unit_price ?? "no price"} ${o.currency}, ${o.stock ?? "unknown"} in stock, ${o.lifecycle || "lifecycle unknown"}. ${when(o.at)}.`),
      h("h2", {}, `In stock: ${Number(i.data.on_hand ?? i.data.stock ?? 0).toLocaleString()}`), h("div", { className: "bar" }, change, why, action("Change stock", async () => { await api(`/parts/${i.ref}/stock`, { change: Number(change.value), reason: why.value }); await again(); }))];
  },
};
const HIDDEN = new Set(["lines", "steps", "offer"]);
const plain = (v) => v && typeof v === "object" ? Object.entries(v).map(([k, x]) => `${words(k).toLowerCase()}: ${x}`).join(", ") : String(v);

const buildButtons = (r, last) => Object.entries(r.commands || {}).map(([k, c]) => {
  const l = last[`${r.name}|${k}`];
  return h("div", { className: "bar", style: "margin:6px 0" }, action(c.label, () => callTool("aerora", "build_code", { repository: r.name, command: k }, `${c.label}: ${r.name}`), { disabled: !r.cloned }), l && [status(l.passed ? "passed" : "failed"), h("span", { className: "muted" }, `${when(l.at)}, commit ${(l.commit || "").slice(0, 7)}${l.local_changes ? " with local changes" : ""}, ${l.minutes} min `), fileLink(l.log)]);
});
