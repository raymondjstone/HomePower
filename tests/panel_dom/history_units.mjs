// History for the charts is asked for in watts: otherwise Home Assistant answers in whatever unit the sensor is set to show.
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
await import(`${PANEL}?v=u`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const asked = [];
const get = { ...clone(payload.get), entity_ids: { battery_power: "sensor.bp", grid_power: "sensor.gp", devices: { a: { power: "sensor.a_power", soc: "sensor.a_soc" } } } };
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => { if (m.type === "recorder/statistics_during_period") { asked.push(m); return {}; } return m.type === "homepower/get" ? clone(get) : {}; } };
await new Promise((r) => setTimeout(r, 200));
el._flowMinV = 180; el._backfillFlow();
await el._loadHistory();
await new Promise((r) => setTimeout(r, 50));
const power = asked.filter((m) => !m.statistic_ids.every((i) => i.endsWith("_soc")));   // charge level (%) has no unit to convert
const ok = power.length >= 2 && power.every((m) => m.units && m.units.power === "W") && asked.filter((m) => !power.includes(m)).every((m) => !m.units);
console.log(ok ? "ok  " : "FAIL", "both history requests ask for watts", ok ? "" : JSON.stringify(asked.map((m) => [m.statistic_ids, m.units])));
let bad = ok ? 0 : 1;
const must = (n, good, x = "") => { console.log(good ? "ok  " : "FAIL", n, good ? "" : x); if (!good) bad++; };
// Insights asks for its history again only when Home Assistant can have added to it (every 5 minutes), or for another range
const real = Date.now, slot = Math.ceil(real() / 300e3) * 300e3;
let clock = slot + 60e3;
class At extends Date { constructor(...a) { super(...(a.length ? a : [clock])); } static now() { return clock; } }
const D = globalThis.Date; globalThis.Date = At;
const waiting = [];
el._hass.callWS = (m) => new Promise((yes, no) => waiting.push({ m, yes, no }));
const load = () => el._loadHistory();
let job = load(); waiting[0].yes({ n: 1 }); await job;
clock += 30e3; await load(); clock += 180e3; await load();
must("not again within the same five minutes", waiting.length === 1 && el._hist2.n === 1, waiting.length);
clock = slot + 330e3; job = load(); waiting[1].yes({ n: 2 }); await job;
must("again once there is more", waiting.length === 2 && el._hist2.n === 2);
el._range = "30d"; const slow = load(); el._range = "6h"; const quick = load();
waiting[3].yes({ n: "6h" }); await quick; waiting[2].yes({ n: "30d" }); await slow;
must("a slow answer for the range picked before is not drawn under the new one", el._hist2.n === "6h", JSON.stringify(el._hist2));
el._range = "7d"; job = load(); waiting[4].no(new Error("busy")); const told = await job.then(() => "", (e) => e.message);
job = load(); must("one that failed is told, and asked for again at the next look", told === "busy" && waiting.length === 6); waiting[5].yes({}); await job;
globalThis.Date = D;
// the value now is put on the end of the chart in the same unit, whatever the sensor is set to show (#940)
const end = (unit, state, u) => { el._hass.states = { "sensor.x": { state, attributes: { unit_of_measurement: u } } }; return el._histPts({ unit }, "sensor.x", {}, 0).at(-1).v; };
const near = (a, b) => Math.abs(a - b) < 1e-9;
must("the last point is in W / kWh too", near(end("power", "1.5", "kW"), 1500) && near(end("power", "0.0015", "MW"), 1500) && near(end("power", "1500", "W"), 1500)
  && near(end("energy", "7200", "Wh"), 7.2) && near(end("energy", "25.92", "MJ"), 7.2) && near(end("energy", "0.0072", "MWh"), 7.2) && near(end("energy", "7.2", "kWh"), 7.2) && near(end("", "5", "%"), 5));
process.exit(bad ? 1 : 0);
