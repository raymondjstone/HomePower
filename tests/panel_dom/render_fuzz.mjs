// Every tab, drawn 3000 times from the real payload with values nulled or removed at random (Home Assistant sends a NaN as
// null): the page must never come out blank. A drawing error shows a message instead (see _render). Half the draws null only
// single values (a number or text, as Home Assistant sends them): those must draw with no error at all, the tab's message
// included (a tab replaced by "could not be shown" is broken for the user even though the page is not blank).
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(process.argv[2] || path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true;
let drawErr = null;
console.error = (...a) => { drawErr = a.find((x) => x instanceof Error) || drawErr; };   // _render's report of a drawing error
await import(`${PANEL}?v=f`); await customElements.get("homepower-panel").ready;
// what a real home sends that the generated payload may not have (#629): the makers' apps' schedules and the battery's own
// counters check, shaped as the backend sends them, on the first battery, so the fuzz reaches those parts of the panel too
{
  const g = payload.get, d0 = (g.devices[0] || {}).device_id || "b0", L = g.live = g.live || {};
  const slots = [{ start: "00:00", end: "07:30", mode: "charge", power_w: 2000, soc: 99 }, { start: "07:30", end: "24:00", mode: "auto", power_w: 0, soc: null }];
  const seg = [{ start: "2026-12-18T07:30:00+00:00", end: "2026-12-18T23:30:00+00:00", mode: "auto", power_w: 0, soc: null }];
  const rates = [{ name: "Season1", from: 1, to: 12, now: true, groups: [{ days: [0, 1, 2, 3, 4], periods: [{ start: "00:00", end: "07:00", rate: "super_off_peak", buy: 0.15, sell: null }, { start: "07:00", end: "24:00", rate: "peak", buy: 0.28, sell: 0.1 }] }] }];
  const anker = { site_name: "Home", model: "X1", x1: true, mode: "custom", custom: true, week: [{ days: [0, 1, 2, 3, 4, 5, 6], slots }], segments: seg, key: d0, editable: true, rates };
  if (!(L.anker_app && Object.keys(L.anker_app.batteries || {}).length)) L.anker_app = { login: true, username: "me@example.com", server: "eu", error: "", auth_failed: false, read_at: "2026-12-18T16:20:07+00:00",
    batteries: { [d0]: anker }, others: [{ ...anker, key: "#1", x1: false, model: "Solarbank 4 E5000 Pro", rates: [] }] };
  if (!(L.ecoflow_app && Object.keys(L.ecoflow_app.batteries || {}).length)) L.ecoflow_app = { login: true, username: "me@example.com", error: "", auth_failed: false, read_at: "2026-12-18T16:20:40+00:00", batteries: {},
    others: [{ key: "#0", device_name: "STREAM", family: "bkw", online: true, scheduled: true, mode: "scheduled", custom: true, week: [{ days: [0, 1, 2, 3, 4, 5, 6], slots }], segments: seg,
      tasks: [{ index: 4, enabled: true, running: false, kind: "charge", days: [0, 1, 2, 3, 4, 5, 6], once: null, start: "00:00", end: "01:00", soc: 100, limit_w: 1000, home_w: 0 }] }] };
  if (!(L.own_check && Object.keys(L.own_check).length)) L.own_check = { [d0]: { round_trip: 85, days: [{ day: "2026-12-12", own_in: 6.3, own_out: 9.67, hp_in: 6.9, hp_out: 8.32, counted_pct: 95, in_pct: 109, out_pct: 86 }] } };
}
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
el.hass = { states: {}, language: "en", callWS: async (m) => m.type === "homepower/get" ? clone(payload.get) : {}, connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
await new Promise((r) => setTimeout(r, 200));
let seed = 7; const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff);
const junk = [null];
function mutate(o, depth = 0) {
  if (!o || typeof o !== "object" || depth > 4) return;
  for (const k of Object.keys(o)) {
    const r = rnd();
    if (r < 0.06) o[k] = junk[Math.floor(rnd() * junk.length)];
    else if (r < 0.09) delete o[k];
    else mutate(o[k], depth + 1);
  }
}
function nullValues(o, depth = 0) {          // only single values: never a whole list entry or object
  if (!o || typeof o !== "object" || depth > 7) return;
  for (const k of Object.keys(o)) {
    if (o[k] !== null && typeof o[k] === "object") nullValues(o[k], depth + 1);
    else if (typeof o[k] !== "boolean" && rnd() < 0.15) o[k] = null;
  }
}
const found = new Map();
const tabs = ["overview", "flow", "plan", "schedules", "inverters", "meters", "ihd", "sockets", "powercuts", "weather", "insights", "diagnostics", "settings"];
for (let i = 0; i < 3000; i++) {
  const values = i % 2 === 1, change = values ? nullValues : mutate;
  const live = clone(payload.get.live); change(live);
  el.live = live; el.data = clone(payload.get); el.data.live = live;
  if (rnd() < 0.3) change(el.data.devices);
  el.tab = tabs[i % tabs.length]; el._lastHtml = null; el._lastDrawError = null; drawErr = null;
  let key = null;
  try { el._render(); } catch (e) { key = "escaped _render: " + String(e) + " " + ((e.stack || "").split("\n").slice(1, 3).join(" ")); }
  if (!key && values && drawErr) key = `${el.tab}: a null value broke the tab: ${drawErr} ${((drawErr.stack || "").split("\n")[1] || "").trim()}`;
  const app = el.shadowRoot.getElementById("app");
  if (!key && !(app && app.textContent.trim() && app.querySelector("nav"))) key = `blank ${el.tab} page`;
  if (key) found.set(key, (found.get(key) || 0) + 1);
}
for (const [k, n] of found) console.log("FAIL", n, k);
console.log(found.size ? "FAIL" : "ok  ", "3000 random renders: never blank, never an escaped error");
process.exit(found.size ? 1 : 0);
