// A battery's own outlet switched on (#312): a small green socket icon by its name on Overview and Batteries, the tooltip
// naming the outlets; none when they are all off or the battery reports no outlet switch.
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
await import(`${PANEL}?v=sock`); await customElements.get("homepower-panel").ready;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };

const el = document.createElement("homepower-panel");
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => (m.type === "homepower/get" ? JSON.parse(JSON.stringify(payload.get)) : {}) };
document.body.appendChild(el);
await sleep(200);
const icon = () => el.shadowRoot.querySelector("ha-icon.sock-on");
const show = (on) => { el.live = { ...el.live, devices: { ...el.live.devices, a: { ...el.live.devices.a, sockets_on: on } } }; el._lastHtml = ""; el._render(); };

show([]);
check(!icon(), "all its outlets off: no icon");
show(undefined);
check(!icon(), "no outlet switch reported: no icon");
show(["AC 1", "AC 2"]);
const i = icon();
check(i && i.getAttribute("icon") === "mdi:power-socket-uk" && /--hp-ok/.test(i.getAttribute("style")), "an outlet on: the green socket icon on Overview");
check(i && i.getAttribute("title") === "Its own socket is switched on: AC 1, AC 2", "its tooltip names the outlets that are on");
show(["<b>x</b>"]);
check(!el.shadowRoot.querySelector("ha-icon.sock-on b") && /&lt;b&gt;/.test(el.shadowRoot.innerHTML), "an outlet's name is escaped");
el.tab = "batteries"; show(["AC socket"]);
check(icon() && icon().getAttribute("title").endsWith("AC socket"), "and on the Batteries tab");
show([]);
check(!icon(), "Batteries tab, all off: no icon");

console.log(failures ? "FAIL" : "ok  ", "battery socket icon");
process.exit(failures ? 1 : 0);
