// The IHD tab's n3rgy (the DCC's half hours by the display's MAC) and Tibber Pulse (its bridge on the home network):
// their forms (what is needed, a refusal shown in the form, kept values when editing), their cards in each state, the
// Pulse's power at a glance, and removal.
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
await import(`${PANEL}?v=n3tb`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const sent = [];
const n3 = { error: "", auth_failed: false, read: true, fuels: {
  electricity: { unit: "kWh", today: 1.5, yesterday: 24, yesterday_so_far: 24, newest: 0.5, newest_at: "2026-12-04T01:00:00+00:00" },
  gas: { unit: "m³", today: null, yesterday: null, yesterday_so_far: 3.2, newest: null, newest_at: null }, water: null } };
const pulse = { host: "tibber-bridge", node: 1, online: true, error: "", auth_failed: false,
  reading: { power_w: 812, import_kwh: 12345.678, export_kwh: 9, phases_w: { 1: 400, 2: 412 } } };
const geoAcc = { username: "me@example.com", system: "Home <b>", online: true, error: "", auth_failed: false,
  supplies: { electricity: { power_w: 640, today_kwh: 7.25, cost_today: 3.12, register: 12345.678, rate: 0.245 },
              gas: { power_w: 0, today_kwh: 20.5, cost_today: null, register: 2569.646, rate: null } } };
let ihd = { glow: null, glow_integration: null, homewizard: [], octopus: null, n3rgy: null, tibber: null, geo: null };
let refuse = null;
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    sent.push(m);
    if (m.type === "homepower/get") return clone(payload.get);
    if (m.type === "homepower/ihd") return clone(ihd);
    if (refuse && /save$/.test(m.type)) throw new Error(refuse);
    if (m.type === "homepower/ihd/n3rgy/save") { ihd = { ...ihd, n3rgy: n3 }; return clone(ihd); }
    if (m.type === "homepower/ihd/n3rgy/remove") { ihd = { ...ihd, n3rgy: null }; return clone(ihd); }
    if (m.type === "homepower/ihd/tibber/save") { ihd = { ...ihd, tibber: pulse }; return clone(ihd); }
    if (m.type === "homepower/ihd/tibber/remove") { ihd = { ...ihd, tibber: null }; return clone(ihd); }
    if (m.type === "homepower/ihd/geo/save") { ihd = { ...ihd, geo: geoAcc }; return clone(ihd); }
    if (m.type === "homepower/ihd/geo/remove") { ihd = { ...ihd, geo: null }; return clone(ihd); }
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
check(!!$('[data-act="add-n3"]') && !!$('[data-act="add-tb"]') && /n3rgy/.test(text()) && /Tibber Pulse/.test(text()), "offers n3rgy and the Tibber Pulse");

// ---- a Chameleon display: not readable itself; its meter through the Bright app or n3rgy, each opening its form (#212)
const cham = () => [...el.shadowRoot.querySelectorAll(".card")].find((c) => /Chameleon display \(IHD3 \/ IHD6\)/.test(c.textContent));
check(!!cham() && /only to Chameleon's own cloud/.test(cham().textContent) && !!cham().querySelector('[data-act="add-ihd"]')
  && !!cham().querySelector('[data-act="add-n3"]') && !/Your meter is read through/.test(cham().textContent), "Chameleon: both ways offered");
cham().querySelector('[data-act="add-ihd"]').click(); await new Promise((r) => setTimeout(r, 30));
check(!!$("#ihd-user"), "Chameleon: the Bright app opens the Glow form");
await click('[data-act="close"]');
cham().querySelector('[data-act="add-n3"]').click(); await new Promise((r) => setTimeout(r, 30));
check(!!$("#n3-mac"), "Chameleon: n3rgy opens its form");
await click('[data-act="close"]');
el._ihd = { ...clone(ihd), n3rgy: n3 }; el._render();
check(/Your meter is read through n3rgy/.test(cham().textContent) && !cham().querySelector('[data-act="add-n3"]') && !!cham().querySelector('[data-act="add-ihd"]'), "Chameleon: n3rgy in use, the Bright app still offered");
el._ihd = { ...clone(ihd), n3rgy: n3, glow: { status: "ok", meters: [], meter_points: [], displays: [], username: "u", mqtt: false } }; el._render();
check(/read through the Bright app \(Glow\) · n3rgy/.test(cham().textContent) && !cham().querySelector("button"), "Chameleon: both in use, no buttons");
el._ihd = clone(ihd); el._render();

// ---- n3rgy: the MAC needed; refused in the form; saved
await click('[data-act="add-n3"]');
await click('[data-act="save-n3"]');
check(/Enter the display's MAC address/.test($("#m-err").textContent) && !sent.some((m) => m.type === "homepower/ihd/n3rgy/save"), "a MAC is needed");
$("#n3-mac").value = " 01-23-45-67-89-ab-cd-ef ";
refuse = "n3rgy refused the display's MAC address";
await click('[data-act="save-n3"]');
check(/refused the display's MAC/.test($("#m-err").textContent), "refused: said in the form");
refuse = null;
await click('[data-act="save-n3"]');
check(sent.filter((m) => m.type === "homepower/ihd/n3rgy/save").pop().mac === "01-23-45-67-89-ab-cd-ef" && !$("#n3-mac"), "saved; the form closes");
await new Promise((r) => setTimeout(r, 30)); el._render();
let t = text();
check(/1\.50 kWh/.test(t) && /24\.00 kWh/.test(t) && /3\.20 m³ so far/.test(t) && /No data from n3rgy/.test(t), "today, yesterday, yesterday incomplete, a fuel with nothing");
for (const [state, re] of [[{ ...n3, auth_failed: true }, /MAC address refused/], [{ ...n3, error: "no answer from n3rgy" }, /no answer from n3rgy/], [{ ...n3, read: false, fuels: {} }, /Reading…/]]) {
  el._ihd = { ...ihd, n3rgy: state }; el._render();
  check(re.test(text()), `n3rgy state: ${re}`);
}
el._ihd = clone(ihd); el._render();
await click('[data-act="edit-n3"]');
check(!!$("#n3-mac"), "edit: the form again");
await click('[data-act="close"]');
await click('[data-act="remove-n3"]');
check(sent.some((m) => m.type === "homepower/ihd/n3rgy/remove") && !!$('[data-act="add-n3"]'), "n3rgy removed");

// ---- Tibber Pulse: the address needed; saved with the node; the card; at a glance
await click('[data-act="add-tb"]');
check($("#tb-pass").placeholder === "AD56-54BA" && $("#tb-node").value === "1", "the form: password like the label, node 1");
await click('[data-act="save-tb"]');
check(/Enter the bridge's address/.test($("#m-err").textContent), "an address is needed");
$("#tb-host").value = " tibber-bridge "; $("#tb-pass").value = "AD56-54BA"; $("#tb-node").value = "40";
await click('[data-act="save-tb"]');
const tbs = sent.filter((m) => m.type === "homepower/ihd/tibber/save").pop();
check(tbs.host === "tibber-bridge" && tbs.password === "AD56-54BA" && tbs.node === 25 && !$("#tb-host"), "saved (node kept to 1-25)");
await new Promise((r) => setTimeout(r, 30)); el._render();
t = text();
check(/812 W/.test(t) && /12345\.7 kWh/.test(t) && /9\.0 kWh/.test(t) && /L1 400 W · L2 412 W/.test(t) && /tibber-bridge · node 1/.test(t), "power, registers, phases, bridge");
const tiles = [...el.shadowRoot.querySelectorAll(".g-over .tile")].map((x) => [...x.children].map((c) => c.textContent.trim()).join(" ").replace(/\s+/g, " "));
check(tiles.some((x) => /Power now 812 W importing · Tibber Pulse/.test(x)), "at a glance: the Pulse's power");
for (const [state, re] of [[{ ...pulse, auth_failed: true }, /Password refused/], [{ ...pulse, online: false, error: "no answer from tibber-bridge" }, /no answer from tibber-bridge/],
                           [{ ...pulse, online: false, reading: null }, /Waiting for its first reading/]]) {
  el._ihd = { ...ihd, tibber: state }; el._render();
  check(re.test(text()), `tibber state: ${re}`);
}
el._ihd = clone(ihd); el._render();
await click('[data-act="edit-tb"]');
check($("#tb-host").value === "tibber-bridge" && $("#tb-pass").placeholder === "Unchanged", "edit: filled in, password unchanged");
$("#tb-node").value = "x";
await click('[data-act="save-tb"]');
check(sent.filter((m) => m.type === "homepower/ihd/tibber/save").pop().node === 1, "a node that is not a number: 1");
await click('[data-act="remove-tb"]');
check(sent.some((m) => m.type === "homepower/ihd/tibber/remove") && !!$('[data-act="add-tb"]'), "Pulse removed");

// ---- geo: the login needed; refused in the form; the supplies; at a glance (its power and today when nothing better)
await click('[data-act="add-geo"]');
await click('[data-act="save-geo"]');
check(/Enter the email address of your geo app login/.test($("#m-err").textContent), "a login is needed");
$("#geo-user").value = " me@example.com "; $("#geo-pass").value = "pw";
refuse = "geo refused the login";
await click('[data-act="save-geo"]');
check(/geo refused the login/.test($("#m-err").textContent), "refused: said in the form");
refuse = null;
await click('[data-act="save-geo"]');
const gs = sent.filter((m) => m.type === "homepower/ihd/geo/save").pop();
check(gs.username === "me@example.com" && gs.password === "pw" && !$("#geo-user"), "saved; the form closes");
await new Promise((r) => setTimeout(r, 30)); el._render();
t = text();
check(/Home <b>/.test(t) && /640 W/.test(t) && /7\.25 kWh/.test(t) && /£3\.12/.test(t) && /12345\.678 kWh/.test(t) && /2569\.646 m³/.test(t), "both supplies' figures");
const gtiles = [...el.shadowRoot.querySelectorAll(".g-over .tile")].map((x) => [...x.children].map((c) => c.textContent.trim()).join(" ").replace(/\s+/g, " "));
check(gtiles.some((x) => /Power now 640 W importing · geo display/.test(x)) && gtiles.some((x) => /Electricity today 7\.25 kWh costing £3\.12/.test(x)), "at a glance: geo's power and today");
check(gtiles.some((x) => /Cost today £3\.12 so far today/.test(x)) && gtiles.some((x) => /Gas today 20\.50 kWh so far today/.test(x))
  && gtiles.some((x) => /Unit rate .*0\.245.* geo display/.test(x)), "at a glance: geo's cost, gas today and rate too (#241)");
el._ihd = { ...ihd, geo: { ...geoAcc, supplies: { electricity: geoAcc.supplies.electricity, gas: { ...geoAcc.supplies.gas, cost_today: 1.5 } } } }; el._render();
const g2 = [...el.shadowRoot.querySelectorAll(".g-over .tile")].map((x) => x.textContent.replace(/\s+/g, " "));
check(g2.some((x) => /Cost today ?£4\.62 ?electricity £3\.12 · gas £1\.50/.test(x)) && g2.some((x) => /Gas today ?20\.50 kWh ?costing £1\.50/.test(x)), "geo: both costs added up");
for (const [state, re] of [[{ ...geoAcc, auth_failed: true }, /Login refused/], [{ ...geoAcc, online: false, error: "no answer from geo" }, /no answer from geo/],
                           [{ ...geoAcc, online: false, supplies: {} }, /Waiting for its first reading/]]) {
  el._ihd = { ...ihd, geo: state }; el._render();
  check(re.test(text()), `geo state: ${re}`);
}
el._ihd = { ...ihd, geo: { ...geoAcc, supplies: { electricity: { ...geoAcc.supplies.electricity, cost_today: null } } } }; el._render();
check([...el.shadowRoot.querySelectorAll(".g-over .tile")].some((x) => /so far today/.test(x.textContent)), "today with no cost: so far");
el._ihd = clone(ihd); el._render();
await click('[data-act="edit-geo"]');
check($("#geo-user").value === "me@example.com" && $("#geo-pass").placeholder === "Unchanged", "edit: login filled in, password unchanged");
await click('[data-act="close"]');
await click('[data-act="remove-geo"]');
check(sent.some((m) => m.type === "homepower/ihd/geo/remove") && !!$('[data-act="add-geo"]'), "geo removed");

console.log(failures ? `${failures} FAILED` : "n3rgy, tibber and geo tab OK");
process.exit(failures ? 1 : 0);
