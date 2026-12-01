// Plan tab: the next 24 hours in words, per battery.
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
await import(`${PANEL}?v=p`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const now = Date.now(), iso = (h) => new Date(now + h * 3600e3).toISOString();
const get = clone(payload.get), d0 = get.devices[0];
get.devices = [d0, { ...clone(d0), device_id: "m", name: "Monitor", control_enabled: false }];
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => m.type === "homepower/get" ? clone(get) : m.type === "homepower/preview"
    ? { segments: { [d0.device_id]: [{ start: iso(-2), end: iso(-1), mode: "hold", power_w: null, source: "schedule Old" },
                                     { start: iso(2), end: iso(6), mode: "charge", power_w: 2000, source: "schedule Night" },
                                     { start: iso(7), end: iso(8), mode: "charge", power_w: null, shared_w: 3000, source: "goal plan" }], m: [] },
        conflicts: [], plan: [], prices: [] } : {} };
await new Promise((r) => setTimeout(r, 200));
let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
el.tab = "plan"; await el._tabLoad();
el.live = { ...el.live, solar_room: { day: "2026-12-01", batteries: { [d0.device_id]: { ceiling: 62, solar_kwh: 9.1 } } } }; el._render();
const det = [...el.shadowRoot.querySelectorAll("details")].find((x) => x.querySelector("summary").textContent === "In words");
const t = det ? det.textContent : "";
check(!!det, "the timeline has an 'In words' part");
check(t.includes("Charge") && t.includes("at 2.00 kW") && t.includes('schedule "Night"') && !t.includes("Old"), "each instruction still to come, with its power and why (past ones left out)");
check(t.includes("3.00 kW shared") && t.includes("to reach a goal in the cheapest half-hours"), "a goal's shared charging says so");
check(t.includes("stops at 62%") && t.includes("9.1 kWh"), "the room left for solar is said");
check(t.includes("Monitor") && t.includes("monitor only, nothing is sent to it") && t.includes("All day"), "a monitor-only battery says nothing is sent");
// opened, it stays open when readings redraw the page
det.open = true;
el.live = { ...el.live, grid_w: 123 }; el._render();
const again = [...el.shadowRoot.querySelectorAll("details")].find((x) => x.querySelector("summary").textContent === "In words");
check(again && again !== det && again.open, "an opened section stays open through a redraw");
process.exit(failures ? 1 : 0);
