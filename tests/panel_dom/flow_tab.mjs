// The Flow tab: house, grid, solar and each battery, with the live figures and the direction each line's dots move.
// Updates change the figures in place (the page is not redrawn), so the moving dots carry on from where they are.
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
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=f`); await customElements.get("homepower-panel").ready;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };
const clone = (x) => JSON.parse(JSON.stringify(x));

const get = clone(payload.get);
const dev = get.devices[0];
get.devices = [{ ...dev, device_id: "a", name: "Garage", driver: "anker" }, { ...clone(dev), device_id: "b:2", name: "Utility <b>", driver: "anker" }];
get.live.devices = { a: { online: true, soc: 64, power_w: -820, pv_w: 1350, has_solar: true }, "b:2": { online: true, soc: 38, power_w: 450, pv_w: 0 } };
get.live.grid_w = 240; get.live.house_w = 1960; get.live.solar_ext_w = 600;     // (and 600 W from another inverter)
get.sockets = []; get.live.socket_flow = null; get.live.sockets = {};       // the batteries, grid and solar alone (sockets: sockets_tab.mjs)
get.entity_ids = { grid_power: "sensor.gp", battery_power: "sensor.bp", devices: { a: { power: "sensor.a_p" } } };
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { language: "en", states: {}, connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => (m.type === "homepower/get" ? clone(get) : {}) };
await wait(200);
const sr = el.shadowRoot;
must("there is a Flow tab", !!sr.querySelector('[data-tab="flow"]'));
sr.querySelector('[data-tab="flow"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
await wait(20);
const txt = (id) => (sr.getElementById(id) || { textContent: "" }).textContent.replace(/\s+/g, " ").trim();
must("the chart is no single picture to a screen reader: its circles can be reached (#723)", sr.querySelectorAll('.flow [role="button"], .flow button').length > 0 && !sr.querySelector('[role="img"] [role="button"], [role="img"] button'));
must("the house shows what it is using", /1\.96 kW/.test(txt("fn-house")), txt("fn-house"));
must("the grid shows importing", /240 W/.test(txt("fn-grid")) && /Importing/.test(txt("fn-grid")), txt("fn-grid"));
must("the Solar circle is all the solar: other inverters' 600 W and the battery's own 1.35 kW", /1\.95 kW/.test(txt("fn-solar")) && /1\.35 kW in the batteries/.test(txt("fn-solar")), txt("fn-solar"));
must("a battery's own panels are part of that battery: shown in its circle", /solar 1\.35 kW/.test(txt("fn-bat-a")), txt("fn-bat-a"));
must("each battery has its own circle with its charge level and state", /64%/.test(txt("fn-bat-a")) && /discharging/.test(txt("fn-bat-a")) && /38%/.test(txt("fn-bat-b_3a2")) && /charging/.test(txt("fn-bat-b_3a2")), txt("fn-bat-a") + " | " + txt("fn-bat-b_3a2"));
must("a battery name is escaped", !sr.querySelector(".flow b:not(.fv)") && /Utility <b>/.test(txt("fn-bat-b_3a2")));
const sp = el._flowSpeed;
must("dots move towards the house for import, other solar and a discharging battery", sp.grid > 0 && sp.solar > 0 && sp["bat:a"] > 0, JSON.stringify(sp));
must("and away from it for a charging battery", sp["bat:b:2"] < 0, JSON.stringify(sp));
must("more power moves faster", sp["bat:a"] > sp.solar && sp.solar > sp.grid, JSON.stringify(sp));
const lbl = (k) => [...sr.querySelectorAll(".flbl")].find((x) => x.dataset.k === k);
// a battery's own panels: their own line from the Solar circle into that battery, moving with what they make (solar charging a
// battery, its AC side at 0, once moved nothing on the chart at all)
const pvPath = sr.querySelector('.fdots[data-k="pv:a"]');
must("a battery with its own panels has a line from the Solar circle into it, its dots moving that way", pvPath && sp["pv:a"] > 0 && !sr.querySelector('.fdots[data-k="pv:b:2"]'), JSON.stringify(sp));
{ // it starts at the bottom of the Solar circle and stays below the house (never through it)
  const L = el._flowLayoutNow, nums = pvPath.getAttribute("d").match(/-?[\d.]+/g).map(Number), { SOLAR, HOUSE, R } = L.G;
  must("the solar line runs from the Solar circle's bottom, clear of the house", Math.abs(nums[0] - SOLAR[0]) < 0.1 && Math.abs(nums[1] - SOLAR[1] - R) < 0.1
    && Array.from({ length: 41 }, (_, k) => k / 40).every((t) => {         // every point of the curve outside the house's circle
      const b = (i) => (1 - t) ** 3 * nums[i] + 3 * (1 - t) ** 2 * t * nums[i + 2] + 3 * (1 - t) * t * t * nums[i + 4] + t ** 3 * nums[i + 6];
      return Math.hypot(b(0) - HOUSE[0], b(1) - HOUSE[1]) > R + 8;
    }), pvPath.getAttribute("d"));
  must("no label on it (its figure is in the battery's circle)", !lbl("pv:a"));
}
must("each line carries its live value", lbl("grid").textContent === "240 W" && lbl("bat:b:2").textContent === "450 W", lbl("grid").textContent);
must("a battery's line into the house carries its own solar too (820 W from the battery + 1.35 kW from its panels)", lbl("bat:a").textContent === "2.17 kW", lbl("bat:a").textContent);
must("the summary says where the power comes from", /Grid 240 W/.test(txt("fsum")) && /Batteries 2\.17 kW/.test(txt("fsum")) && /Solar 600 W/.test(txt("fsum")) && /charging batteries 450 W/.test(txt("fsum")), txt("fsum"));

el._liveAt = Date.now(); el._flowPatch();
must("fresh figures: 'live'", txt("fage") === "live", txt("fage"));
el._liveAt = Date.now() - 95000; el._flowPatch();
must("no update for a while: says how long, so old figures are not taken for live ones", txt("fage") === "last update 95 s ago", txt("fage"));
el._liveAt = Date.now();
const svgBefore = sr.querySelector(".flow > svg");
el.live = { ...el.live, grid_w: -900, devices: { ...el.live.devices, a: { ...el.live.devices.a, power_w: 5, pv_w: 0 } } };
el._tick(true); await wait(10);
must("an update changes the figures in place, without redrawing the lines", sr.querySelector(".flow > svg") === svgBefore);
must("exporting reverses the grid line", el._flowSpeed.grid < 0 && /Exporting/.test(txt("fn-grid")), JSON.stringify(el._flowSpeed));
must("no solar from its panels: its solar line stops, but stays drawn", el._flowSpeed["pv:a"] === 0 && !!sr.querySelector('.fdots[data-k="pv:a"]'), JSON.stringify(el._flowSpeed));
must("an idle battery's line stops and loses its label", el._flowSpeed["bat:a"] === 0 && lbl("bat:a").textContent === "" && /idle/.test(txt("fn-bat-a")));
// weak solar its inverter cannot start on: the panels read 100 W but nothing comes out on the AC side (the battery says 0)
el.live = { ...el.live, devices: { ...el.live.devices, a: { ...el.live.devices.a, power_w: 0, pv_w: 100, ac_w: 0 } } };
el._flowPatch();
must("clipped solar is not drawn going into the house", el._flowSpeed["bat:a"] === 0 && /solar 100 W/.test(txt("fn-bat-a")), JSON.stringify(el._flowSpeed) + " " + txt("fn-bat-a"));
el.live = { ...el.live, devices: { ...el.live.devices, a: { ...el.live.devices.a, pv_used_w: 0 } } }; el._flowPatch();
must("both: what its panels give and how much of it is used", /solar 100 W \(0 W used\)/.test(txt("fn-bat-a")), txt("fn-bat-a"));
el.live = { ...el.live, devices: { ...el.live.devices, a: { ...el.live.devices.a, pv_used_w: 95 } } }; el._flowPatch();
must("nearly all of it used: one figure", /solar 100 W/.test(txt("fn-bat-a")) && !/used/.test(txt("fn-bat-a")), txt("fn-bat-a"));
// a battery putting out 185 W while the socket on its backup port draws 260 W (the user's Ultra X and Desk): the 75 W from
// the house passes through it to that socket, it is not charging
const live0 = el.live;
el.live = { ...el.live, socket_flow: { branches: [{ key: "s:desk", parent: "a", w: 260 }], other_w: 0, measured_w: 260 },
  devices: { ...el.live.devices, a: { online: true, soc: 60, power_w: -185, pv_w: 0 }, "b:2": { online: true, soc: 40, power_w: -400, pv_w: 0 } } };
el._flowPatch();
must("passing through to backup sockets is not called charging", !/charging batteries/.test(txt("fsum")) && /backup sockets 75 W/.test(txt("fsum")), txt("fsum"));
el.live = { ...el.live, devices: { ...el.live.devices, a: { online: true, soc: 60, power_w: 500, pv_w: 0 } } }; el._flowPatch();
must("charging and feeding its backup sockets: each named", /charging batteries 500 W/.test(txt("fsum")) && /backup sockets 260 W/.test(txt("fsum")), txt("fsum"));
// #318: a STREAM 5000 or a Solarbank reports its grid side only (its port not in it): 0 W on that side, discharging 157 W into
// the 142 W of sockets on its port. Its line to the house is 0, never the house feeding it the sockets' 142 W.
el.live = { ...el.live, socket_flow: { branches: [{ key: "s:freezer", parent: "a", w: 142 }], other_w: 0, measured_w: 142 },
  devices: { ...el.live.devices, a: { online: true, soc: 60, power_w: -157, pv_w: 0, ac_w: 0, ac_port_apart: true } } };
el._flowPatch();
must("grid side only: its port's sockets are not taken off it again", !(el._flowSpeed["bat:a"] < 0) && !/backup sockets/.test(txt("fsum")), JSON.stringify(el._flowSpeed) + " " + txt("fsum"));
el.live = { ...el.live, devices: { ...el.live.devices, a: { online: true, soc: 60, power_w: -157, pv_w: 0, ac_w: 0, ac_port_apart: false } } };
el._flowPatch();
must("(an AC figure that includes the port: they are)", el._flowSpeed["bat:a"] < 0, JSON.stringify(el._flowSpeed));
el.live = live0; el._flowPatch();

globalThis.matchMedia = (q) => ({ matches: /reduce/.test(q) });
el.live = { ...el.live, grid_w: 3000 }; el._tick(true); await wait(10);
must("with reduced motion asked for, the dots still move, calmly and the right way", el._flowSpeed.grid > 0 && el._flowSpeed.grid < 28 && el._flowSpeed["bat:b:2"] < 0, JSON.stringify(el._flowSpeed));
delete globalThis.matchMedia;

el.live = { ...el.live, grid_w: null, house_w: null, devices: { ...el.live.devices, a: { online: false } } };
el._tick(true); await wait(10);
must("no grid reading and an offline battery are shown as such", /No reading/.test(txt("fn-grid")) && /Offline/.test(txt("fn-bat-a")) && sr.getElementById("fn-bat-a").classList.contains("off"));

sr.querySelector('#fn-grid[data-act="hist"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
await wait(20);
must("clicking the grid opens its history", !!sr.querySelector(".modal.hist"));

{ // any number of batteries and sockets, on a phone, a tablet and a wide screen: no circles overlap, nor two labels (#787)
  const was = [el.data.devices, el.data.sockets], bad = [];
  for (const [width, wide, lw, lh] of [[340, false, 66, 21], [412, false, 58, 18], [768, true, 64, 21], [1400, true, 42, 13]]) {     // (a label's size in the drawing's units)
    Object.defineProperty(el, "clientWidth", { value: width, configurable: true });
    for (let n = 1; n <= 8; n++) for (const m of [0, 1, 5, 12]) for (const port of [false, true]) {
      el.data.devices = Array.from({ length: n }, (_, i) => ({ device_id: "g" + i, name: "Battery " + i }));
      el.data.sockets = Array.from({ length: m }, (_, i) => ({ socket_id: "k" + i, name: "Socket " + i, parent: port ? "g" + (i % n) : "" }));
      const L = el._flowLayout(), at = `${width}px, ${n} batteries, ${m} sockets${port ? " on them" : ""}`;
      const c = [...L.bats, ...L.sock, { x: L.G.HOUSE[0], y: L.G.HOUSE[1], r: L.G.R + 8 }, { x: L.G.GRID[0], y: L.G.GRID[1], r: L.G.R }];
      if (c.some((a, i) => c.slice(i + 1).some((b) => Math.hypot(a.x - b.x, a.y - b.y) < a.r + b.r - 3))) bad.push("circles: " + at);
      if (c.some((a) => a.x - a.r < 0 || a.x + a.r > L.G.W || a.y + a.r > L.G.H)) bad.push("outside: " + at);
      const l = L.lines.filter((x) => x.key.startsWith("bat:")).map((x) => x.mid);
      if (l.some((a, i) => l.slice(i + 1).some((b) => Math.abs(a[0] - b[0]) < lw - 6 && Math.abs(a[1] - b[1]) < lh - 6))) bad.push("labels: " + at);
      if ((L.G.W > 500) !== wide) bad.push("shape: " + at);
    }
  }
  must("any number of batteries and sockets fits without overlapping", !bad.length, bad.slice(0, 8).join("; "));
  delete el.clientWidth; [el.data.devices, el.data.sockets] = was;
}
el.data.devices = []; el._closeModal(); el._lastHtml = null; el._render();
must("with no batteries it says so", /No batteries yet/.test(sr.getElementById("app").textContent));
process.exit(failures || process.exitCode ? 1 : 0);
