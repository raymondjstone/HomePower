// Battery packs on the Batteries tab (an X1's modules: count, model, capacity, temperatures, each pack's charge) and in the
// details sheet (one row per pack), a Solarbank's reported capacity with its expansion batteries, and a word when what the
// battery reports is not the capacity HomePower is set to.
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
await import(`${PANEL}?v=p`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
el.hass = { states: {}, language: "en", callWS: async (m) => m.type === "homepower/get" ? clone(payload.get) : {}, connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
await new Promise((r) => setTimeout(r, 200));

let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const pack = (n, extra = {}) => ({ n, model: "X1-B5-H", serial: `SN-${n}`, software: "0.0.1.84", capacity_kwh: 5, status: "discharging",
  voltage_v: 52.0, power_w: -365, soc: 99, soh: 100, temp_min_c: 4, temp_max_c: 8, ...extra });
const id = payload.get.devices[0].device_id;
const base = payload.get.live.devices[id];
const show = (dev, capWh) => {
  el.data = clone(payload.get);
  el.data.devices[0].capacity_wh = capWh;
  el.live = { ...clone(payload.get.live), devices: { ...payload.get.live.devices, [id]: { ...base, online: true, ...dev } } };
  el.data.live = el.live;
  el.tab = "batteries"; el._lastHtml = null; el._render();
  return el.shadowRoot.getElementById("app");
};

// an X1 with three packs, one below freezing and charging, one with no reading of its own
let app = show({ packs: [pack(1), pack(2, { soc: 97, temp_min_c: -2, temp_max_c: 5, status: "charging", power_w: 120 }), pack(3, { model: null, soc: null, soh: null, temp_min_c: null, temp_max_c: null, status: "heating", power_w: 5 })], rated_kwh: 15 }, 15000);
let t = app.textContent;
check(t.includes("Battery packs") && t.includes("3 installed") && t.includes("X1-B5-H") && t.includes("-2 to 8 °C"), "the card sums the packs up: how many, model, coldest and hottest");
check(t.includes("Pack 1: 99%") && t.includes("Pack 2: 97%") && t.includes("Pack 3: –"), "each pack's charge, and a dash where it has none");
check(!t.includes("HomePower is set to"), "no word when the packs add up to the capacity HomePower is set to");
const chip = [...app.querySelectorAll(".chip")].find((c) => c.textContent.includes("Pack 2"));
check(chip && chip.title.includes("health 100%") && chip.title.includes("charging") && chip.title.includes("-2 to 5 °C"), "a pack's health, state and temperatures on hovering it");
const sheet = el._detailsHtml(el.data.devices[0], null, null);
const doc = new JSDOM(sheet).window.document;
const rows = [...doc.querySelectorAll("table.tbl tr")].filter((r) => r.querySelector("th") && /^\d$/.test(r.querySelector("th").textContent));
check(rows.length === 3, "the details sheet has one row per pack");
check(rows[0].textContent.includes("SN-1") && rows[0].textContent.includes("52.0 V") && rows[0].textContent.includes("discharging") && rows[0].textContent.includes("4 to 8 °C"),
  "a pack's serial, voltage, power and temperatures in its row");
check(rows[1].textContent.includes("charging") && rows[2].textContent.includes("heating itself") && rows[2].textContent.includes("Idle"), "charging, heating and idle in words");
check(!sheet.includes("raw, one per pack"), "the raw voltages line is gone");

// set to less than the packs hold (a pack added since): said
t = show({ packs: [pack(1), pack(2)], rated_kwh: 10 }, 5000).textContent;
check(t.includes("It reports 10.0 kWh, but HomePower is set to 5.0 kWh"), "a battery set to less than its packs hold is pointed out");

// a Solarbank: no packs of its own, the capacity it reports with its expansion batteries
t = show({ packs: [], rated_kwh: 10 }, 10000).textContent;
check(t.includes("It reports 10.0 kWh of storage, expansion batteries included") && !t.includes("Battery packs"), "a Solarbank's reported capacity, expansion batteries included");
check(!el._detailsHtml(el.data.devices[0], null, null).includes("Serial number</th>"), "no pack table without packs");
t = show({ packs: [], rated_kwh: 15 }, 10000).textContent;
check(t.includes("It reports 15.0 kWh, but HomePower is set to 10.0 kWh"), "and a word when it is not what HomePower is set to");
t = show({ packs: [], rated_kwh: 10 }, 9200).textContent;
check(!t.includes("HomePower is set to"), "set to its usable capacity, a little under the rated one: no word");
t = show({ packs: [], rated_kwh: null }, 10000).textContent;
check(!t.includes("It reports") && !t.includes("Battery packs"), "nothing at all for a battery that reports neither (EcoFlow)");
t = show({ packs: [pack(1, { capacity_kwh: null, model: null })], rated_kwh: 5 }, 5000).textContent;
check(t.includes("1 installed") && t.includes("5.0 kWh"), "packs without their own capacity: the battery's rated capacity");

console.log(failures ? `${failures} FAILED` : "BATTERY PACKS OK");
process.exit(failures ? 1 : 0);
