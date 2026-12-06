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

// the Flow chart: a badge on the battery's circle, shown and hidden as the live figures come in (the chart is not redrawn)
el.tab = "flow"; show(["AC 1", "AC 2"]);
await sleep(50);
const badge = () => el.shadowRoot.querySelector("#fn-bat-a .fsock");
const node = () => el.shadowRoot.getElementById("fn-bat-a");
check(badge() && !badge().hidden && badge().title === "Its own socket is switched on: AC 1, AC 2", "Flow: the socket badge on the battery, naming its outlets");
check(/Its own socket is switched on: AC 1, AC 2$/.test(node().title), "Flow: and in the battery's hover text");
const drawn = badge();
el.live = { ...el.live, devices: { ...el.live.devices, a: { ...el.live.devices.a, sockets_on: [] } } };
el._flowPatch();
check(badge() === drawn && badge().hidden && !/socket/.test(node().title), "Flow: hidden again when its outlets are off (patched, not redrawn)");
el.live = { ...el.live, devices: { ...el.live.devices, a: { ...el.live.devices.a, sockets_on: ["AC 1"], online: false } } };
el._flowPatch();
check(badge().hidden, "Flow: an offline battery shows no badge");

// an Anker Solarbank: its backup port giving power (it reports the power, not a switch: in use from 10 W, #316)
const port = (w, extra = {}) => { el.live = { ...el.live, devices: { ...el.live.devices, a: { ...el.live.devices.a, sockets_on: [], backup_w: w, online: true, ...extra } } }; el._flowPatch(); };
port(287);
check(!badge().hidden && badge().title === "Its backup port is in use: 287 W", "Solarbank: the backup port in use shows the badge, with its power");
port(4);
check(badge().hidden, "Solarbank: a few watts (its own draw) is not in use");
port(null);
check(badge().hidden, "Solarbank: no reading, no badge");
port(287, { sockets_on: ["AC 1"] });
check(badge().title === "Its own socket is switched on: AC 1 · Its backup port is in use: 287 W", "both said together");
el.tab = "overview"; el._lastHtml = ""; el._render();
check(icon() && icon().getAttribute("title").endsWith("287 W"), "Solarbank: the icon on Overview too");

console.log(failures ? "FAIL" : "ok  ", "battery socket icon");
process.exit(failures ? 1 : 0);
