// The IHD tab's HomeWizard P1 meters: the offer to add one, a meter's card (power, registers, gas, phases, tariff, its
// address and API), one not answering and one whose token was refused, the form (saved over the Local API, paired with the
// button, refused shown in the form, an address needed), editing and removal.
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
await import(`${PANEL}?v=hw`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const sent = [];
const meter = { id: "3c39e7aabbcc", name: "Hall <b>", host: "192.168.1.50", api: "v1", product: "P1 Meter", firmware: "5.18", online: true,
  age_s: 1.2, error: "", auth_failed: false,
  reading: { power_w: -678, phases_w: { 1: -676, 2: 133, 3: 18 }, import_kwh: 13779.338, export_kwh: 1234.567, tariff: 2,
             gas_m3: 2569.646, gas_at: "2021-06-06T14:00:10", meter_model: "ISKRA 2M550T-101", wifi_strength: 90, voltage_v: { 1: 235.4 } } };
const silent = { ...meter, id: "5c2faf001122", name: "Cupboard", api: "v2", online: false, error: "no answer from 192.168.1.51", reading: null };
const refused = { ...silent, id: "5c2faf003344", name: "Garage", error: "", auth_failed: true };
const fresh = { ...silent, id: "5c2faf005566", name: "New one", error: "" };
let ihd = { glow: null, glow_integration: null, homewizard: [] };
let refuse = null;
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    sent.push(m);
    if (m.type === "homepower/get") return clone(payload.get);
    if (m.type === "homepower/ihd") return clone(ihd);
    if (m.type === "homepower/ihd/homewizard/save" || m.type === "homepower/ihd/homewizard/pair") {
      if (refuse) throw new Error(refuse);
      ihd = { ...ihd, homewizard: [meter, silent, refused, fresh] }; return clone(ihd);
    }
    if (m.type === "homepower/ihd/homewizard/remove") { ihd = { ...ihd, homewizard: ihd.homewizard.filter((x) => x.id !== m.meter_id) }; return clone(ihd); }
    return {};
  } };
await new Promise((r) => setTimeout(r, 200));
globalThis.confirm = w.confirm = () => true;
globalThis.alert = w.alert = () => {};

let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const text = () => el.shadowRoot.textContent;
const $ = (sel) => el.shadowRoot.querySelector(sel);
const click = async (sel) => { const b = $(sel); if (!b) throw new Error("no " + sel); b.click(); await new Promise((r) => setTimeout(r, 30)); };
const tabs = [...el.shadowRoot.querySelectorAll("[data-tab]")].map((t) => t.dataset.tab);
check(tabs.indexOf("ihd") === tabs.indexOf("meters") + 1 && tabs.indexOf("sockets") === tabs.indexOf("ihd") + 1, "the IHD tab sits between Meters and Sockets");

await click('[data-tab="ihd"]');
check(/HomeWizard P1 meters/.test(text()) && !!$('[data-act="add-hw"]'), "offers to add a HomeWizard P1 meter, with no Glow account too");
check(/Hildebrand Glow, the HomeWizard P1 meter, the Tibber Pulse, geo displays, the Octopus Home Mini and n3rgy are supported/.test(text()), "says what is supported and what is planned");

// ---- the form: an address needed; pairing says to press the button; a refusal shown in the form
await click('[data-act="add-hw"]');
check(!!$("#hw-host") && !!$('[data-act="pair-hw"]') && /Local API/.test(text()), "the form: address, name, Save (Local API) or Pair");
await click('[data-act="save-hw"]');
check(/Enter the P1 meter's address/.test($("#m-err").textContent) && !sent.some((m) => m.type === "homepower/ihd/homewizard/save"), "an address is needed");
$("#hw-host").value = " 192.168.1.50 "; $("#hw-name").value = "Hall";
refuse = "the meter's Local API is off: switch it on in the HomeWizard app";
await click('[data-act="save-hw"]');
check(/Local API is off/.test($("#m-err").textContent) && !!$("#hw-host"), "refused: said in the form, which stays open");
refuse = null;
await click('[data-act="pair-hw"]');
const pair = sent.find((m) => m.type === "homepower/ihd/homewizard/pair");
check(pair && pair.host === "192.168.1.50" && pair.name === "Hall" && !("meter_id" in pair), "pair: the address and name sent");
check(!$("#hw-host"), "paired: the form closes");

// ---- the meters' cards
await new Promise((r) => setTimeout(r, 30)); el._render();
const t = text();
check(/Hall <b>/.test(t) && !$(".card b b"), "a meter's name shown as text");
check(/-678 W/.test(t) && /13779\.3 kWh/.test(t) && /1234\.6 kWh/.test(t) && /2569\.646 m³/.test(t), "power now (exporting), registers and gas");
check(/L1 -676 W · L2 133 W · L3 18 W/.test(t) && /ISKRA/.test(t) && /Local API \(v1\)/.test(t) && /paired \(API v2\)/.test(t), "phases, smart meter, how each is read");
check(/no answer from 192\.168\.1\.51/.test(t), "a meter not answering says why");
check(/Token refused: remove it and pair it again/.test(t), "a refused token says to pair again");
check(/Waiting for its first reading/.test(t), "a meter with no reading yet says so");
const tiles = [...el.shadowRoot.querySelectorAll(".g-over .tile")].map((x) => [...x.children].map((c) => c.textContent.trim()).join(" ").replace(/\s+/g, " "));
check(tiles.some((x) => /Power now 678 W exporting · Hall <b>/.test(x)) && tiles.some((x) => /Gas meter 2569\.6 m³/.test(x)), "at a glance: the P1 meter's power and gas");
el._ihd = { ...ihd, homewizard: [{ ...meter, reading: { ...meter.reading, power_w: 5, gas_m3: null } }] }; el._render();
check([...el.shadowRoot.querySelectorAll(".g-over .tile")].some((x) => /Power now5 Wbalanced/.test(x.textContent)), "a few watts: balanced");
el._ihd = clone(ihd); el._render();

// ---- edit: the form filled in, saved with its id; no Pair button
await click('[data-act="edit-hw"][data-id="3c39e7aabbcc"]');
check($("#hw-host").value === "192.168.1.50" && !$('[data-act="pair-hw"]') && /Edit P1 meter/.test(text()), "edit: filled in, no Pair");
$("#hw-host").value = "p1meter.local";
await click('[data-act="save-hw"]');
const save = sent.filter((m) => m.type === "homepower/ihd/homewizard/save").pop();
check(save.host === "p1meter.local" && save.meter_id === "3c39e7aabbcc", "edit: saved under its id");

// ---- remove
await click('[data-act="remove-hw"][data-id="5c2faf003344"]');
check(sent.some((m) => m.type === "homepower/ihd/homewizard/remove" && m.meter_id === "5c2faf003344") && !/Garage/.test(text()), "removed");

console.log(failures ? `${failures} FAILED` : "homewizard tab OK");
process.exit(failures ? 1 : 0);
