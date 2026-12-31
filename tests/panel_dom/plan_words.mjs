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
                                     { start: iso(7), end: iso(8), mode: "charge", power_w: null, shared_w: 3000, source: "goal plan" },
                                     { start: iso(8), end: iso(9), mode: "hold", power_w: null, source: "manual override" },
                                     { start: iso(9), end: iso(10), mode: "discharge", power_w: 2500, source: "grid event" },
                                     { start: iso(10), end: iso(11), mode: "charge", power_w: 2400, source: "paid to import" }], m: [] },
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
check(/Hold<\/b>, a manual override|Hold, a manual override/.test(t), "a manual override is said as one (#949)");
check(t.includes("Grid event (saving session)"), "and a grid event as one (#950)");
check(t.includes("you are paid to import"), "and why it charges while importing pays (#951)");
check(t.includes("3.00 kW shared") && t.includes("to reach a goal in the cheapest half-hours"), "a goal's shared charging says so");
check(t.includes("stops at 62%") && t.includes("9.1 kWh") && t.includes("of Tuesday's solar"), "the room left for solar is said, its day as a weekday");
check(t.includes("Monitor") && t.includes("monitor only, nothing is sent to it") && t.includes("All day"), "a monitor-only battery says nothing is sent");
// opened, it stays open when readings redraw the page
det.open = true;
el.live = { ...el.live, grid_w: 123 }; el._render();
const again = [...el.shadowRoot.querySelectorAll("details")].find((x) => x.querySelector("summary").textContent === "In words");
check(again && again !== det && again.open, "an opened section stays open through a redraw");
const dayIn = (day) => { el.live = { ...el.live, solar_room: { day, batteries: { [d0.device_id]: { ceiling: 62, solar_kwh: 9.1 } } } }; el._render();
  return [...el.shadowRoot.querySelectorAll("details")].find((x) => x.querySelector("summary").textContent === "In words").textContent; };
const ymd = (ms) => new Intl.DateTimeFormat("en-CA", el._tzOpt({ year: "numeric", month: "2-digit", day: "2-digit" })).format(new Date(ms));
check(dayIn(el._today()).includes("of today's solar") && dayIn(ymd(Date.now() + 86400000)).includes("of tomorrow's solar") && dayIn("").includes("of the next day's solar"),
  "today's and tomorrow's solar said so (not the bare date)");
check(dayIn("not a day").includes("of not a day's solar"), "an unreadable day is shown as it came");
// backup mode does nothing where nothing is sent: said, and why (#1244)
const banner = (live, devs, settings = {}) => { el.live = { ...el.live, backup: true, backup_by: null, paused: false, ...live };
  const keep = el.data; el.data = { ...keep, devices: devs, settings: { ...keep.settings, dry_run: false, ...settings } };
  const b = el._alertsBanner(); el.data = keep; return b.slice(b.indexOf("Backup mode is on")); };
const on = { ...clone(d0), control_enabled: true }, off = { ...clone(d0), device_id: "m", name: "Monitor", control_enabled: false };
check(banner({}, [on, off]).includes("topped up to the backup reserve"), "backup mode says what it does while a battery is controlled");
for (const [what, live, devs, st, why] of [["monitor-only", {}, [off], {}, "monitor-only"], ["paused", { paused: true }, [on], {}, "paused"], ["a test run", {}, [on], { dry_run: true }, "test run"]]) {
  const b = banner(live, devs, st);
  check(!b.includes("are topped up to") && b.includes("sends the batteries nothing") && b.includes(why), `backup mode with ${what}: said to do nothing, and why`);
}
check(!banner({}, []).includes("monitor-only"), "with no battery at all, not that every one is monitor-only");
check(banner({ paused: true, backup_by: "storm" }, [on]).includes("storm warning"), "and still what switched it on");
process.exit(failures ? 1 : 0);
