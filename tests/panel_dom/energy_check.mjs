// Insights: Energy check (a battery's own counters against HomePower's) and Readings (how much of the time it could be read).
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
await import(`${PANEL}?v=e`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => (m.type === "homepower/get" ? clone(payload.get) : m.type === "homepower/diagnostics" ? clone(payload.diag) : {}) };
await new Promise((r) => setTimeout(r, 200));
let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const id = payload.get.devices[0].device_id, name = payload.get.devices[0].name;
const card = (t) => [...el.shadowRoot.querySelectorAll(".card")].find((c) => (c.querySelector("h2") || {}).textContent === t);
el.tab = "insights"; await el._tabLoad();
el.live = { ...el.live, own_check: {}, availability: {} }; el._render();
check(!card("Energy check") && !card("Readings"), "nothing recorded: neither card");
el.live = { ...el.live,
  own_check: { [id]: { round_trip: 88.5, days: [{ day: "2026-11-29", own_in: 6, own_out: 5, hp_in: 6, hp_out: 2.5, counted_pct: 77 }, { day: "2026-11-30", own_in: 0.5, own_out: 0.2, hp_in: 0.5, hp_out: 0.2, counted_pct: null }] } },
  availability: { [id]: [{ day: "2026-11-29", online_pct: 100, dropouts: 0, longest_min: 0 }, { day: "2026-11-30", online_pct: 83.1, dropouts: 2, longest_min: 95 }] } };
el._render();
const ec = card("Energy check"), rd = card("Readings");
check(!!ec && ec.textContent.includes(name) && ec.textContent.includes("77%") && ec.querySelector("td.bad") && ec.textContent.includes("88.5%"), "Energy check: the day HomePower missed readings is flagged, with its own round trip");
check(ec.textContent.includes("too little to judge"), "a quiet day is not judged");
el.live = { ...el.live, own_check: { [id]: { round_trip: 90, days: [{ day: "2026-11-29", own_in: 10, own_out: 9, hp_in: 6.5, hp_out: 9, counted_pct: 82, in_pct: 65, out_pct: 100 }] } } };
el._render();
check(!!card("Energy check").querySelector("td.bad"), "a day HomePower counted most of, but only 65% of its charging, is flagged too");
el.live = { ...el.live, own_check: { [id]: { round_trip: 90, days: [{ day: "2026-11-29", own_in: 10, own_out: 9, hp_in: 11, hp_out: 8, counted_pct: 100, in_pct: 110, out_pct: 89 }] } } };
el._render();
check(!card("Energy check").querySelector("td.bad"), "a usual day (AC-side charging above the cells') is not flagged");
check(!!rd && rd.textContent.includes("83.1%") && rd.textContent.includes("1.6 h") && rd.querySelector("td.bad"), "Readings: today's share, dropouts and the longest in hours");
// Insights: the Energy dashboard guide, against what the dashboard has now
const E = { grid_in: "sensor.hp_grid_in", grid_out: "sensor.hp_grid_out", solar: "sensor.hp_solar", house: "sensor.hp_house",
  batteries: { [id]: { in: "sensor.hp_a_in", out: "sensor.hp_a_out" } }, meters: { m1: { grid_in: "sensor.m1_grid_in", grid_out: null, solar_in: "sensor.m1_solar" } } };
el.data = { ...el.data, entity_ids: { ...(el.data.entity_ids || {}), energy: E } };
el._energyPrefs = { energy_sources: [{ type: "grid", flow_from: [{ stat_energy_from: "sensor.hp_grid_in" }, { stat_energy_from: "sensor.m1_grid_in" }], flow_to: [] },
                                      { type: "solar", stat_energy_from: "sensor.hp_solar" }] };
el._render();
const eg = card("Energy dashboard");
check(!!eg && eg.textContent.includes("sensor.hp_grid_in") && eg.textContent.includes("sensor.hp_a_out") && eg.textContent.includes(name), "the guide lists each slot's HomePower sensor, batteries by name");
check(eg.querySelectorAll(".chip.ok").length === 2 && eg.textContent.includes("not in it"), "it says which are in the dashboard now");
check(/grid consumption has HomePower's grid energy and sensor.m1_grid_in/.test(eg.textContent) && !/solar production has/.test(eg.textContent), "the grid in it twice (HomePower's and a meter's) is warned about");
// another integration's sensors beside HomePower's (a Glow's own, the X1's PV): warned about too; the new grid layout as well
el._energyPrefs = { energy_sources: [{ type: "grid", stat_energy_from: "sensor.glow_import_today", stat_energy_to: "sensor.hp_grid_out" },
                                      { type: "grid", stat_energy_from: "sensor.hp_grid_in" },
                                      { type: "solar", stat_energy_from: "sensor.hp_solar" }, { type: "solar", stat_energy_from: "sensor.x1_pv_energy" }] };
el._render();
const eg2 = card("Energy dashboard").textContent;
check(/grid consumption has HomePower's grid energy and sensor.glow_import_today/.test(eg2) && /solar production has HomePower's solar energy and sensor.x1_pv_energy/.test(eg2) && !/return to grid has/.test(eg2), "another integration's grid or solar sensor beside HomePower's is warned about");
// HomePower's solar energy and its solar energy used both in it: the second is part of the first
el.data = { ...el.data, entity_ids: { ...el.data.entity_ids, energy: { ...E, solar_used: "sensor.hp_solar_used" } } };
el._energyPrefs = { energy_sources: [{ type: "grid", stat_energy_from: "sensor.hp_grid_in" },
                                      { type: "solar", stat_energy_from: "sensor.hp_solar" }, { type: "solar", stat_energy_from: "sensor.hp_solar_used" }] };
el._render();
const eg3 = card("Energy dashboard").textContent;
check(/or this instead/.test(eg3) && /sensor\.hp_solar_used/.test(eg3), "the guide lists solar energy used as the other choice for solar production");
check(/both HomePower's solar energy and its solar energy used/.test(eg3) && !/HomePower's solar energy and sensor\.hp_solar_used/.test(eg3), "both of HomePower's solar figures in it: one warning that says so");
el._energyPrefs = { energy_sources: [{ type: "solar", stat_energy_from: "sensor.hp_solar_used" }, { type: "solar", stat_energy_from: "sensor.x1_pv_energy" }] };
el._render();
check(/solar energy used and sensor\.x1_pv_energy/.test(card("Energy dashboard").textContent), "solar energy used beside another solar sensor: warned about too");
check(/using the other/.test(card("Energy dashboard").textContent), "solar energy used in it: the plain solar row is not shown as missing");
el._energyPrefs = { energy_sources: [{ type: "solar", stat_energy_from: "sensor.hp_solar" }] }; el._render();
check(/using the other/.test(card("Energy dashboard").textContent) && !/both HomePower's solar/.test(card("Energy dashboard").textContent), "solar energy in it: the solar-used row is not shown as missing either");
el._energyPrefs = null; el._render();
check(/could not read your Energy dashboard/.test(card("Energy dashboard").textContent), "without the dashboard's set-up it still lists the sensors");

// Diagnostics: which grid reading is right
el.tab = "diagnostics"; await el._tabLoad();
el.live = { ...el.live, grid_compare: { reference: "glow", reference_name: "Glow display", sources: [
  { key: "glow", name: "Glow display", now_w: 450, avg_w: 495, agree_pct: null, ok: true, verdict: "reference" },
  { key: "bat.x1", name: "Garden X1", now_w: -1405, avg_w: -1450, agree_pct: 0, ok: false, verdict: "does not measure the whole house: set ..." }] } };
el._render();
const gc = card("Which grid reading is right?");
check(!!gc && gc.textContent.includes("Glow display") && gc.textContent.includes("reference") && gc.querySelector("td.bad") && gc.textContent.includes("supplier's own meter"), "Diagnostics: the X1 is shown against the Glow, with what to do");
el.live = { ...el.live, grid_compare: { reference: null, sources: [] } }; el._render();
check(!card("Which grid reading is right?"), "only one reading: no card");
process.exit(failures ? 1 : 0);
