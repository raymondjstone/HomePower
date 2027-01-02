// No date is shown year first (2026-12-01) or as a bare month number first: every tab, with a full set of data, is drawn and its
// visible text searched. Dates stay year first only where machines read them: CSV files, form values, data attributes.
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(process.argv[2] || path.join(HERE, "payload.json"), "utf8"));
const clone = (x) => JSON.parse(JSON.stringify(x));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event", "NodeFilter"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=noiso`);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };

const get = clone(payload.get);
// dates in every place the panel shows one (as the integration sends them: year first)
const did = (get.devices[0] || {}).device_id, L = get.live;
L.advice = { ...(L.advice || {}),
  payback: { cost: 6000, saved: 1500, pct: 25, left: 4500, rate_day: 2, paid_back: false, date: "2033-02-03" },
  warranty: { batteries: { [did]: { limits: [{ kind: "years", limit: 10, used_pct: 9.5, reached: "2036-01-15" }, { kind: "cycles", limit: 100, used_pct: 124.1, passed: true, reached: "2026-12-28" }], own_counter: true, out_kwh: 1, rate_kwh_day: 1 } }, unmatched: [] },
  losses: { [did]: { days: [{ day: "2026-12-01", in_kwh: 5, out_kwh: 4, loss_kwh: 0.8, cost: 0.11, idle_kwh: 0.1 }] } },
  peak_import: [{ day: "2026-12-01", kwh: 0.8, cost: 0.23, stored_kwh: 25, price: 0.289, from: "22:00", causes: {} }],
  soiling: { weeks: [{ week: "2026-W49", ratio: 0.9 }, { week: "2026-W50", ratio: 0.8 }], recent: 0.8, usual: 0.9, drop_pct: 11, flagged: false } };
L.shadow = { [did]: { days: [["2026-12-02", -0.41, 3.2]], cost: -0.41, kwh: 3.2, hours: 3, held_kwh: 0 } };
L.suppressed = [{ key: "k", label: "An alert", at: "2026-11-30T10:00+00:00", active: true }];     // (as the integration writes it)
const lvd = (L.devices || {})[did];
if (lvd) Object.assign(lvd, { setting_changes: [{ at: "2026-12-15 10:00:00", key: "mode", from: "a", to: "b" }],
  traces: [{ at: "2026-12-15T10:00:00+00:00", mode: "charge", ok: true, reaction_s: 4, peak_w: 1000 }] });
const DETAILS = { changes: [{ at: "2026-12-15 10:00:00", key: "mode", from: "a", to: "b" }], settings: [], registers: [] };
const DIAG = clone(payload.diag);
for (const v of Object.values(DIAG.devices || {})) v.recent_outages = [{ at: "2026-12-15 10:00:00", seconds: 30 }];
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el._reloadPage = () => {};        // (data from another version asks for a reload: there is no page to reload here)
el.hass = { states: {}, config: { time_zone: "Europe/London" }, locale: { language: "en" },
  callWS: async (m) => (m.type === "homepower/get" ? clone(get) : m.type === "homepower/diagnostics" ? clone(DIAG) : m.type === "homepower/device/details" ? clone(DETAILS)
    : m.type === "homepower/powercuts/map" ? clone(payload.powercuts_map) : m.type === "homepower/preview" ? clone(payload.preview) : m.type === "homepower/tariffs/compare" ? clone(payload.tariffs)
    : m.type === "homepower/backups" ? { backups: [{ name: "homepower-2026-12-15.json", size: 100 }] } : {}),
  connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
await wait(300);

// year first (2026-12-01, 2026-12), an ISO week (2026-W50, W50:), a stamp's month-day cut (12-01T10:00), or a US day (12/25/2026)
const BAD = /\b(19|20)\d\d-[01]\d(-[0-3]\d)?\b|\b(19|20)\d\d-W\d\d\b|\bW\d\d:|\b[01]\d-[0-3]\dT\d\d:\d\d|\b(1[0-2]|0?[1-9])\/(1[3-9]|2\d|3[01])\/(19|20)\d\d\b/;
const shown = (root) => {
  const out = [], walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const p = n.parentElement;
    if (p && (p.closest("style, script, textarea, a[download], option, title") || p.tagName === "STYLE")) continue;
    if (n.textContent.trim()) out.push(n.textContent);
  }
  return out.join(" | ");
};
// ...nor a value that went missing on the way (undefined, NaN, an object) or a figure with its float tail (0.30000000000000004)
const JUNK = /\bundefined\b|\bNaN\b|\[object |\d\.\d{5,}/;
const clean = (what, text) => { const j = text.match(JUNK); must(`${what}: no missing value or long decimal`, !j, j ? text.slice(Math.max(0, j.index - 80), j.index + 40) : ""); };
const TABS = ["overview", "flow", "plan", "schedules", "inverters", "meters", "sockets", "powercuts", "weather", "insights", "diagnostics", "settings"];
for (const tab of TABS) {
  el.tab = tab; el._lastHtml = null;
  await el._tabLoad(); el._lastHtml = null; el._render(); await wait(30);
  const text = shown(el.shadowRoot);
  const m = text.match(BAD);
  must(`${tab}: no date year first or month first`, !m, m ? text.slice(Math.max(0, m.index - 80), m.index + 40) : "");
  clean(tab, text);
}
{ // a limit already passed: when is not known, so not today's date (#1032)
  el.tab = "insights"; el._lastHtml = null; el._render();
  const row = [...el.shadowRoot.querySelectorAll("tr")].find((r) => /124\.1%/.test(r.textContent));
  must("a warranty limit already passed says so, with no date", !!row && /already/.test(row.textContent) && !/28-12-2026/.test(row.textContent), row ? row.textContent : "no row");
}
// each settings sub-tab
for (const sub of ["grid", "prices", "solar", "backup", "alerts", "extras", "system"]) {
  el.tab = "settings"; el._settingsSub(sub); el._lastHtml = null; el._render(); await wait(10);
  const text = shown(el.shadowRoot), m = text.match(BAD);
  must(`settings/${sub}: no date year first`, !m, m ? text.slice(Math.max(0, m.index - 80), m.index + 40) : "");
  clean(`settings/${sub}`, text);
}
// every battery's details sheet
for (const d of get.devices || []) {
  el.tab = "inverters"; el._render();
  await el._batteryDetails(d.device_id); await wait(30);
  const text = shown(el.shadowRoot.getElementById("modal")), m = text.match(BAD);
  must(`details of ${d.name}: no date year first`, !m, m ? text.slice(Math.max(0, m.index - 80), m.index + 40) : "");
  clean(`details of ${d.name}`, text);
  el._closeModal && el._closeModal();
}
process.exit(failures || process.exitCode ? 1 : 0);
