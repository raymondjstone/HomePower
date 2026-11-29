// The alert banners for grid readings that disagree (apart, or mirror images) and a meter reading the wrong way round.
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
await import(`${PANEL}?v=r`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => (m.type === "homepower/get" ? clone(payload.get) : m.type === "homepower/diagnostics" ? clone(payload.diag) : {}) };
await new Promise((r) => setTimeout(r, 200));

let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
// two whole-house grid readings that disagree: "does not measure the whole house", unless they are mirror images (one reversed)
const meters = [{ ...(payload.get.meters || [])[0], meter_id: "m1", name: "Main meter" }];
const show = (alerts, mirror) => {
  el.data = { ...clone(payload.get), meters };
  el.live = { ...clone(el.live || {}), alerts, grid_mirror: mirror }; el.tab = "overview"; el._render();
  return el.shadowRoot.textContent;
};
const key = "griddisagree:meter.m1|sensor";
let t = show([key], []);
check(t.includes("Main meter") && t.includes("does not measure the whole house") && !t.includes("mirror"), "apart: the one that does not measure the house");
t = show([key], [key]);
check(t.includes("mirror images") && t.includes("Reverse") && !t.includes("does not measure the whole house"), "mirror images: one reads the wrong way round");
t = show(["meterreversed:m1"], []);
check(t.includes("Smart meter Main meter") && t.includes("tick Reverse"), "a meter reading the wrong way round is named");
process.exit(failures ? 1 : 0);
