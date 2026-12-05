// The IHD tab's Octopus Home Mini: the offer to add an account, the form (an account number needed, a refusal shown in
// the form, the key unchanged when editing), a meter's card (live, today, registers; not sending; no readings yet), the
// key refused, gas not read, the figures at a glance from it, and removal.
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
await import(`${PANEL}?v=octo`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const sent = [];
const live = { device_id: "00-11-22", name: "Octopus Home Mini <b>", serial: "21L", live: true,
  reading: { power_w: 432, today_kwh: 5.678, import_kwh: 12345.6, export_kwh: 78.9, read_at: "2026-12-04T10:30:00+00:00" } };
const quiet = { ...live, device_id: "33-44", name: "Second", live: false };
const none = { ...live, device_id: "55", name: "Third", live: false, reading: null };
const account = { account: "A-1234ABCD", error: "", auth_failed: false, gas_meters: 1, meters: [live, quiet, none] };
let ihd = { glow: null, glow_integration: null, homewizard: [], octopus: null };
let refuse = null;
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    sent.push(m);
    if (m.type === "homepower/get") return clone(payload.get);
    if (m.type === "homepower/ihd") return clone(ihd);
    if (m.type === "homepower/ihd/octopus/save") { if (refuse) throw new Error(refuse); ihd = { ...ihd, octopus: account }; return clone(ihd); }
    if (m.type === "homepower/ihd/octopus/remove") { ihd = { ...ihd, octopus: null }; return clone(ihd); }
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

await click('[data-tab="ihd"]');
check(/Octopus Home Mini/.test(text()) && !!$('[data-act="add-octo"]') && !$('[data-act="remove-octo"]'), "offers to add an Octopus account");

// ---- the form
await click('[data-act="add-octo"]');
check(!!$("#octo-acc") && $("#octo-key").type === "password" && $("#octo-key").placeholder.startsWith("sk_live_"), "the form: account number and a hidden key");
await click('[data-act="save-octo"]');
check(/Enter your Octopus account number/.test($("#m-err").textContent) && !sent.some((m) => m.type === "homepower/ihd/octopus/save"), "an account number is needed");
$("#octo-acc").value = " a-1234abcd "; $("#octo-key").value = "sk_live_abcdefghijklmnop";
refuse = "Octopus refused the API key (KT-CT-1139)";
await click('[data-act="save-octo"]');
check(/refused the API key/.test($("#m-err").textContent) && !!$("#octo-acc"), "refused: said in the form, which stays open");
refuse = null;
await click('[data-act="save-octo"]');
const save = sent.filter((m) => m.type === "homepower/ihd/octopus/save").pop();
check(save.account === "a-1234abcd" && save.key === "sk_live_abcdefghijklmnop" && !$("#octo-acc"), "saved with what was typed; the form closes");

// ---- the cards
await new Promise((r) => setTimeout(r, 30)); el._render();
const t = text();
check(/A-1234ABCD/.test(t) && /Gas is not read/.test(t), "the account, and gas said not to be read");
check(/Octopus Home Mini <b>/.test(t) && !$(".card b b"), "a meter's name shown as text");
check(/432 W/.test(t) && /5\.68 kWh/.test(t) && /12345\.6 kWh/.test(t) && /78\.9 kWh/.test(t), "power now, today, registers");
check(/Home Mini not sending/.test(t) && /No readings today yet/.test(t), "a meter not sending, one with nothing today");
const tiles = [...el.shadowRoot.querySelectorAll(".g-over .tile")].map((x) => [...x.children].map((c) => c.textContent.trim()).join(" ").replace(/\s+/g, " "));
check(tiles.some((x) => /Power now 432 W importing · Octopus Home Mini <b>/.test(x)) && tiles.some((x) => /Electricity today 5\.68 kWh/.test(x)), "at a glance: the Home Mini's power and today");
el._ihd = { ...ihd, octopus: { ...account, gas_meters: 0, auth_failed: true, meters: [quiet] } }; el._render();
check(/API key refused/.test(text()) && !/Gas is not read/.test(text()) && !/Power now/.test(text()), "key refused; no gas; not sending: no power at a glance");
el._ihd = { ...ihd, octopus: { ...account, error: "no answer from Octopus" } }; el._render();
check(/no answer from Octopus/.test(text()), "an error is said");

// ---- edit: the key left unchanged
await click('[data-act="edit-octo"]');
check($("#octo-acc").value === "A-1234ABCD" && $("#octo-key").placeholder === "Unchanged" && /Edit Octopus account/.test(text()), "edit: filled in, key unchanged");
await click('[data-act="save-octo"]');
check(sent.filter((m) => m.type === "homepower/ihd/octopus/save").pop().key === "", "edit: an empty key sent (kept)");

// ---- remove
await click('[data-act="remove-octo"]');
check(sent.some((m) => m.type === "homepower/ihd/octopus/remove") && !!$('[data-act="add-octo"]'), "removed");

console.log(failures ? `${failures} FAILED` : "octopus tab OK");
process.exit(failures ? 1 : 0);
