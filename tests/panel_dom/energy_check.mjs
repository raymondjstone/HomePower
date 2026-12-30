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
// dropouts all shorter than a minute: not "0 min" (#966)
{
  const was = el.live, days = (longest, n) => ({ [id]: [{ day: "2026-11-30", online_pct: 99.9, dropouts: n, longest_min: longest }] });
  const last = () => [...card("Readings").querySelectorAll("tr")][1].lastElementChild.textContent;
  el.live = { ...was, availability: days(0.3, 4) }; el._render();
  check(last() === "under 1 min", `short dropouts are said to be under a minute: ${last()}`);
  el.live = { ...was, availability: days(0, 0) }; el._render();
  check(last() === "0 min", `no dropouts: ${last()}`);
  el.live = was; el._render();
}
// a battery that reports no totals of its own is listed, not left out (#861)
const kept = { data: el.data, live: el.live }, lone = { ...payload.get.devices[0], device_id: "no_totals", name: "No totals <b>" };
const loneRow = () => [...card("Energy check").querySelectorAll("tr")].filter((r) => r.textContent.includes("No totals <b>")).map((r) => [...r.children].map((c) => c.textContent));
el.data = { ...el.data, devices: [payload.get.devices[0], lone] };
el.live = { ...el.live, energy: { ...el.live.energy, "bat:no_totals_in": 41.26, "bat:no_totals_out": 13.5 } }; el._render();
check(JSON.stringify(loneRow()) === JSON.stringify([["No totals <b>", "in all", "not reported", "41.3 / 13.5 kWh", "nothing to compare with", ""]]), "a battery with no totals of its own: one row, HomePower's count and nothing to compare with");
check(card("Energy check").textContent.includes("77%") && card("Energy check").querySelectorAll("td.bad").length === 1, "the other battery's days are still there, and only its short day is flagged");
el.live = { ...el.live, energy: undefined }; el._render();
check(loneRow()[0][3] === "– / – kWh", "nothing counted for it yet: dashes");
el.live = { ...el.live, own_check: {} }; el._render();
check(!card("Energy check"), "no battery reports totals of its own: no card");
el.data = kept.data; el.live = kept.live; el._render();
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
// the dashboard's power sensors (#1073): which to pick, and which way round each is to be read
{
  const was = el.data;
  el.data = { ...el.data, entity_ids: { ...el.data.entity_ids, grid_power: "sensor.hp_grid_power", devices: { [id]: { power: "sensor.hp_a_power", soc: "sensor.hp_a_soc" }, solar_only: {} } } };
  const shown = (bat, grid = {}) => { el._energyPrefs = { energy_sources: [{ type: "grid", stat_energy_from: "sensor.hp_grid_in", ...grid }, { type: "battery", stat_energy_from: "sensor.hp_a_out", ...bat }] }; el._render(); return card("Energy dashboard"); };
  const back = (c) => [/shows charging as discharging/.test(c.textContent), /shows buying as selling/.test(c.textContent)].join();
  const c = shown({});
  check(/sensor\.hp_a_power/.test(c.textContent) && /choose Inverted/.test(c.textContent) && /sensor\.hp_a_soc/.test(c.textContent) && /sensor\.hp_grid_power/.test(c.textContent), "the power and charge level sensors are listed");
  check(back(c) === "false,false", "neither in it: no warning");
  check(back(shown({ stat_rate: "sensor.hp_a_power" })) === "true,false", "the battery's power as it is: backwards");
  check(back(shown({ stat_rate: "sensor.hp_a_power", power_config: { stat_rate: "sensor.hp_a_power" } })) === "true,false", "chosen as Standard: backwards");
  const ok = shown({ stat_rate: "sensor.energy_battery_made", power_config: { stat_rate_inverted: "sensor.hp_a_power" } }, { stat_rate: "sensor.hp_grid_power" });
  check(back(ok) === "false,false" && [...ok.querySelectorAll("tr")].filter((r) => /hp_a_power|hp_grid_power/.test(r.textContent)).every((r) => r.querySelector(".chip.ok")), "Inverted, and the grid's as it is: right, and shown as in it");
  check(back(shown({}, { stat_rate: "sensor.made", power_config: { stat_rate_inverted: "sensor.hp_grid_power" } })) === "false,true", "the grid's as Inverted: backwards");
  el.data = { ...el.data, entity_ids: { ...el.data.entity_ids, grid_power: undefined } };
  check(back(shown({}, { stat_rate: "sensor.my_grid" })) === "false,false", "no grid power sensor of HomePower's: nothing to be backwards");
  el.data = was;
}
// one of HomePower's sensors in another's place (#1126): in and out swapped, import and return, or a battery's as solar
{
  const e = el.data.entity_ids.energy, b = Object.values(e.batteries)[0];
  const said = (...src) => { el._energyPrefs = { energy_sources: src }; el._lastHtml = null; el._render(); return [...card("Energy dashboard").querySelectorAll(".banner")].map((x) => x.textContent).filter((x) => /wrong place/.test(x)); };
  const grid = (from, to) => ({ type: "grid", stat_energy_from: from, stat_energy_to: to }), bat = (from, to) => ({ type: "battery", stat_energy_from: from, stat_energy_to: to });
  check(!!b.in && !!b.out && said(grid(e.grid_in, e.grid_out), bat(b.out, b.in), { type: "solar", stat_energy_from: e.solar }).length === 0, "every sensor in its place: no warning");
  const sw = said(bat(b.in, b.out));
  check(sw.length === 2 && sw.some((x) => x.includes(b.in) && /energy going in/.test(x)) && sw.some((x) => x.includes(b.out) && /energy coming out/.test(x)), "a battery's in and out swapped: both named, with where they belong: " + sw);
  const g = said({ type: "grid", flow_from: [{ stat_energy_from: e.grid_out }], flow_to: [{ stat_energy_to: e.grid_in }] });
  check(g.length === 2 && g.some((x) => /Grid consumption/.test(x)) && g.some((x) => /Return to grid/.test(x)), "import and return swapped: " + g);
  // the same set-up in the form of Home Assistant 2027.1 (#1218)
  const NEW = { grid: "meter", solar: "production", battery: "storage" }, power = "sensor.hp_a_power", before = el.data;
  el.data = { ...el.data, entity_ids: { ...el.data.entity_ids, devices: { [id]: { power } } } };
  const as = (form, src) => { el._energyPrefs = form(src); el._lastHtml = null; el._render(); return card("Energy dashboard").innerHTML; };
  const set = [{ type: "grid", stat_energy_from: e.grid_out, stat_energy_to: "sensor.other_out" }, { type: "solar", stat_energy_from: e.solar }, { type: "solar", stat_energy_from: "sensor.x1_pv" },
    { type: "battery", stat_energy_from: b.out, stat_energy_to: b.in, stat_rate: "sensor.made", power_config: { stat_rate: power } }];
  const was = as((src) => ({ energy_sources: src }), set);
  check(was === as((src) => ({ sources: [{ resource: "gas", type: "meter", stat_energy_from: e.grid_in }, ...src.map(({ power_config, ...s }) => ({ ...s, resource: "electricity", type: NEW[s.type], ...(power_config ? { rate_config: power_config } : {}) }))] }), set)
    && (was.match(/banner warn/g) || []).length === 3, "Home Assistant 2027.1's form of it reads the same: " + (was.match(/banner warn/g) || []).length);
  el.data = before;
  check(said({ type: "solar", stat_energy_from: b.out }).length === 1 && said(grid(e.solar)).length === 1, "a battery's as solar, the solar as grid");
}
// the font of the theme in use, by the name the frontend gives it now (#1077)
check([...el.shadowRoot.querySelectorAll("style")].some((s) => /font-family:var\(--ha-font-family-body,/.test(s.textContent)), "the page uses the theme's font");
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
