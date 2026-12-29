// Charge level over time: every battery on the Overview, one in its details sheet; live samples, then Home Assistant statistics.
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(process.argv[2] || path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event", "KeyboardEvent"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=h`); await customElements.get("homepower-panel").ready;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };
const clone = (x) => JSON.parse(JSON.stringify(x));
const get = clone(payload.get);
const one = get.devices[0];
get.devices = [one, { ...clone(one), device_id: "b2", name: "Second" }];
get.entity_ids = { devices: { [one.device_id]: { soc: "sensor.hp_a_soc" }, b2: { soc: "sensor.hp_b2_soc" } } };
const now = Date.now(), stats = [];
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    if (m.type === "homepower/get") return clone(get);
    if (m.type === "recorder/statistics_during_period") {
      stats.push(m);
      // six hours of history for the first battery only, 5-minute means, before the page opened
      return { "sensor.hp_a_soc": Array.from({ length: 72 }, (_, i) => ({ start: now - 6 * 3600e3 + i * 300e3, mean: 20 + i })) };
    }
    return {};
  } };
await wait(250);
// the page has been open ten minutes: live samples for both
el._hist = { [one.device_id]: Array.from({ length: 120 }, (_, i) => ({ t: now - 600e3 + i * 5000, p: 100, s: 92 + (i % 3) })),
             b2: Array.from({ length: 120 }, (_, i) => ({ t: now - 600e3 + i * 5000, p: 0, s: 40 })) };
el.tab = "overview"; el._render(); await wait(100); el._render();
const card = () => [...el.shadowRoot.querySelectorAll(".card")].find((c) => /Charge level, last/.test(c.textContent));
let c = card();
must("the Overview has a Charge level card, last 24 hours by default", !!c && /last 24 hours/.test(c.textContent), c && c.textContent.slice(0, 80));
const paths = () => [...card().querySelectorAll("svg path")];
must("a line for each battery, with a legend", paths().length === 2 && card().querySelectorAll(".legend .lg").length === 2);
must("on a 0-100 % scale", /0%/.test(c.textContent) && /100%/.test(c.textContent));
must("history before the page opened came from Home Assistant's statistics of the charge-level sensors",
  stats.length >= 1 && stats[0].statistic_ids.includes("sensor.hp_a_soc") && stats[0].statistic_ids.includes("sensor.hp_b2_soc"));
const moves = (p) => (p.getAttribute("d").match(/[ML]/g) || []).length;
must("the first battery's line includes that history (more points than the live samples alone)", moves(paths()[0]) > moves(paths()[1]), `${moves(paths()[0])} vs ${moves(paths()[1])}`);
// the period buttons
el.shadowRoot.querySelector('[data-act="socdur"][data-m="4320"]').click(); await wait(50);
must("3d shows the last 3 days, and is remembered", /last 3 days/.test(card().textContent) && localStorage.getItem("homepower.socMin") === "4320");
// a stale reading is no sample: no made-up level
const before = el._hist[one.device_id].length;
el._lastSample = 0; el._liveAt = 0; el._sample();
must("with no live update, the sample records no level", el._hist[one.device_id].length === before + 1 && el._hist[one.device_id].at(-1).s === null);
// an offline battery's last level is not recorded as a reading of now
el._liveAt = Date.now(); el._lastSample = 0;
el.live = { ...el.live, devices: { ...(el.live.devices || {}), [one.device_id]: { ...((el.live.devices || {})[one.device_id] || {}), online: false, soc: 77 } } };
el._sample();
must("an offline battery's held level is not sampled", el._hist[one.device_id].at(-1).s === null, JSON.stringify(el._hist[one.device_id].at(-1)));
// the details sheet: one battery's line, no legend
await el._batteryDetails(one.device_id); await wait(100);
const modal = el.shadowRoot.getElementById("modal");
must("the details sheet has the same chart for that battery alone", /Charge level, last 3 days/.test(modal.textContent) && modal.querySelectorAll("svg path").length >= 1 && !modal.querySelector('.legend [data-chart^="soc"]'));
modal.querySelector('[data-act="socdur"][data-m="60"]').click(); await wait(50);
must("its period buttons redraw the sheet, which stays open", el._modal && /Charge level, last hour/.test(el.shadowRoot.getElementById("modal").textContent));
// a battery with no samples yet and no sensor history
el._hist = {}; get.entity_ids = {}; el.data.entity_ids = {}; el._socBack = null; el._closeModal(); el.tab = "overview"; el._render();
must("no readings yet: says so instead of an empty chart", /Collecting readings/.test(card().textContent));
process.exit(failures || process.exitCode ? 1 : 0);
