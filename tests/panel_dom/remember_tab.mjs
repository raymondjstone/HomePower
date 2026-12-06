// Settings > the panel opens on the tab it was last on (#311, off by default): kept in this browser, opened on the next time
// the panel is opened; off, it always opens on Overview and the kept tab is forgotten.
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
globalThis.alert = () => {}; globalThis.confirm = () => true;
await import(`${PANEL}?v=tab`); await customElements.get("homepower-panel").ready;
const clone = (x) => JSON.parse(JSON.stringify(x));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };

// opening the panel: a new element, as Home Assistant makes one each time the dashboard is entered
async function open(remember) {
  const sent = [];
  const el = document.createElement("homepower-panel");
  el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
    callWS: async (m) => {
      sent.push(m.type);
      if (m.type === "homepower/get") { const g = clone(payload.get); g.settings = { ...g.settings, remember_tab: remember }; return g; }
      return {};
    } };
  document.body.appendChild(el);
  await sleep(200);
  return { el, sent, shown: () => (el.shadowRoot.querySelector("button.on[data-tab]") || {}).dataset?.tab };
}
const goTo = async (el, tab) => { el.shadowRoot.querySelector(`[data-tab="${tab}"]`).click(); await sleep(50); };

// off (the default): Overview every time, and a tab kept before is forgotten
localStorage.setItem("homepower.tab", "insights");
let p = await open(false);
check(p.el.tab === "overview" && p.shown() === "overview", "off: opens on Overview");
await goTo(p.el, "settings");
check(localStorage.getItem("homepower.tab") === null, "off: nothing is kept (and the old tab is forgotten)");
p.el.remove();

// on: the tab is kept, and the panel opens on it the next time (its data loaded as when it is clicked)
p = await open(true);
check(p.el.tab === "overview", "on, nothing kept yet: Overview");
await goTo(p.el, "settings");
check(localStorage.getItem("homepower.tab") === "settings", "on: the tab is kept in this browser");
p.el.remove();
p = await open(true);
check(p.el.tab === "settings" && p.sent.includes("homepower/backups"), "on: opens on the tab it was last on, with that tab's data");
check(p.shown() === "settings", "the tab bar shows it");
await goTo(p.el, "overview");
check(localStorage.getItem("homepower.tab") === "overview", "going back to Overview is kept too");
p.el.remove();

// a kept tab that is not a tab (an older version's, typed in by hand): Overview
localStorage.setItem("homepower.tab", "nope");
p = await open(true);
check(p.el.tab === "overview", "a kept tab that is no tab: Overview");
p.el.remove();

// storage refused (private browsing): no error, Overview
const real = globalThis.localStorage;
Object.defineProperty(globalThis, "localStorage", { value: { getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); }, removeItem() { throw new Error("denied"); } }, configurable: true });
p = await open(true);
check(p.el.tab === "overview" && p.el.shadowRoot.querySelector("nav"), "storage refused: Overview, the page drawn");
Object.defineProperty(globalThis, "localStorage", { value: real, configurable: true });
p.el.remove();

console.log(failures ? "FAIL" : "ok  ", "remember the last tab");
process.exit(failures ? 1 : 0);
