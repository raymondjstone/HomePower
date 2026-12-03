// The Flow tab opened at night, then the sun comes up: the Solar circle and the line from it into the battery with its own
// panels appear then, and move (a Solar circle with a reading and no moving line looked broken).
import fs from "fs"; import { JSDOM } from "jsdom"; import path from "path"; import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const payload = JSON.parse(fs.readFileSync(path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
await import(pathToFileURL(path.join(HERE, "../../custom_components/homepower/frontend/homepower-panel.js")).href); await customElements.get("homepower-panel").ready;
const get = JSON.parse(JSON.stringify(payload.get)), dev = get.devices[0];
get.devices = [{ ...dev, device_id: "a", name: "A" }]; get.live.devices = { a: { online: true, soc: 50, power_w: 0, pv_w: 0 } }; get.live.solar_ext_w = null;
get.sockets = []; get.live.socket_flow = null;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { language: "en", states: {}, connection: { subscribeMessage: () => Promise.resolve(() => {}) }, callWS: async (m) => (m.type === "homepower/get" ? JSON.parse(JSON.stringify(get)) : {}) };
await new Promise((r) => setTimeout(r, 200));
el.shadowRoot.querySelector('[data-tab="flow"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
await new Promise((r) => setTimeout(r, 20));
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };
must("at night with no solar seen yet: no Solar circle", !el.shadowRoot.getElementById("fn-solar") && !el.shadowRoot.querySelector('.fdots[data-k="pv:a"]'));
el.live = { ...el.live, devices: { a: { online: true, soc: 50, power_w: 400, pv_w: 400, ac_w: 0 } } };
el._tick(true); await new Promise((r) => setTimeout(r, 20));
must("the sun comes up: the Solar circle and its line into the battery appear, moving towards the battery", !!el.shadowRoot.getElementById("fn-solar") && !!el.shadowRoot.querySelector('.fdots[data-k="pv:a"]') && el._flowSpeed["pv:a"] > 0, JSON.stringify(el._flowSpeed));

// every layout (wide and phone, with sockets above and under a battery, 1 to 6 batteries, the panels on each in turn): the
// line from the Solar circle into the battery passes through no other circle (house, grid, another battery, a socket)
{
const el2 = document.createElement("homepower-panel"); document.body.appendChild(el2);
let width = 1000; Object.defineProperty(el2, "clientWidth", { get: () => width });
const dev = payload.get.devices[0], bad = []; let n_ok = 0;
for (const wd of [1000, 400]) for (const n of [1, 2, 3, 4, 5, 6]) for (const socks of [0, 3]) for (const pvIdx of [...Array(n).keys()]) {
  width = wd;
  el2.data = { ...JSON.parse(JSON.stringify(payload.get)), devices: Array.from({ length: n }, (_, i) => ({ ...dev, device_id: "d" + i, name: "B" + i })),
    sockets: Array.from({ length: socks }, (_, i) => ({ socket_id: "s" + i, name: "S" + i, parent: i === 0 ? "d0" : "" })) };
  el2.live = { devices: Object.fromEntries(el2.data.devices.map((d, i) => [d.device_id, { online: true, pv_w: i === pvIdx ? 500 : 0 }])) };
  el2._flowSolar = null; el2._flowPvSeen = null;
  const L = el2._flowLayout(), { HOUSE, R, GRID } = L.G;
  const pv = L.lines.find((l) => l.key === "pv:d" + pvIdx);
  if (!pv) { bad.push(`no line ${wd} ${n} ${socks} ${pvIdx}`); continue; }
  const p = pv.d.match(/-?[\d.]+/g).map(Number);
  const circles = [[HOUSE, R + 8, "house"], [GRID, R, "grid"], ...L.bats.filter((b) => b.i !== pvIdx).map((b) => [[b.x, b.y], b.r, "bat" + b.i]), ...L.sock.map((k) => [[k.x, k.y], k.r, "sock " + k.key])];
  for (let t = 0.02; t <= 0.98; t += 0.02) {
    const b = (i) => (1 - t) ** 3 * p[i] + 3 * (1 - t) ** 2 * t * p[i + 2] + 3 * (1 - t) * t * t * p[i + 4] + t ** 3 * p[i + 6];
    const hit = circles.find(([c, r]) => Math.hypot(b(0) - c[0], b(1) - c[1]) < r - 1);
    if (hit) { bad.push(`${hit[2]} at width ${wd}, ${n} batteries, ${socks} sockets, panels on ${pvIdx}`); break; }
  }
  n_ok++;
}
must(`the solar line into a battery crosses no other circle in any layout (${n_ok} layouts)`, n_ok === 84 && bad.length === 0, bad.slice(0, 5).join(" | "));
}
console.log(failures ? "FAIL" : "ok  ", "flow: solar appearing later");
process.exit(failures ? 1 : 0);
