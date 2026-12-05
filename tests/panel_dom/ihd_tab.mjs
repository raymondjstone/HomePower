// The IHD tab: empty (an offer to add a Glow account, and to take over from the Hildebrand Glow integration), an account's
// meters, meter points and displays, its login form (saved; refused shown in the form), the actions and removal.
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
await import(`${PANEL}?v=ihd`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const sent = [];
const account = { kind: "glow", status: "ok", error: "", username: "me@example.com", mqtt: false, prefix: "", mqtt_messages: 0,
  meters: [{ id: "e", name: "Smart electricity meter", supply: "electricity", available: true, usage_kwh: 7.75, cost: 3.12, export_kwh: 1.2,
             rate: 0.245, standing: 0.601, tariff: "Fixed <b>", power_w: 951, register: { value: 6613.405, unit: "kWh" },
             last_reading: "2026-12-04T10:30:00+00:00", first_reading: "2020-09-13T12:26:40+00:00", mqtt_at: null, supplier: null, has_cost: true, has_export: true },
           { id: "g", name: "Smart gas meter", supply: "gas", available: false, usage_kwh: null, cost: null, export_kwh: null, rate: null, standing: null,
             tariff: null, power_w: null, register: null, last_reading: null, first_reading: null, mqtt_at: "2026-12-04T10:31:00+00:00", supplier: "ABC", has_cost: false, has_export: false }],
  meter_points: [{ kind: "MPAN", verified: true, valid_until: "2027-01-01T00:00:00+00:00", meter: "Smart electricity meter", devices: 2 },
                 { kind: "MPRN", verified: false, valid_until: null, meter: null, devices: 0 }],
  displays: [{ name: "Glow Display", online: true, last_seen: "2026-12-04T10:31:00+00:00" }, { name: "Old one", online: false, last_seen: null },
             { name: "Never", online: null, last_seen: null }] };
let ihd = { glow: null, glow_integration: { title: "Hildebrand Glow (DCC)", entities: 9 } };
let refuse = null;
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    sent.push(m);
    if (m.type === "homepower/get") return clone(payload.get);
    if (m.type === "homepower/ihd") return clone(ihd);
    if (m.type === "homepower/ihd/glow/save") { if (refuse) throw new Error(refuse); ihd = { glow: { ...account, status: "starting" }, glow_integration: null }; return clone(ihd); }
    if (m.type === "homepower/ihd/glow/remove") { ihd = { glow: null, glow_integration: null }; return clone(ihd); }
    if (m.type === "homepower/ihd/glow/action") return { failed: m.action === "clear_cache" ? 2 : 0 };
    if (m.type === "homepower/ihd/glow/takeover") { ihd = { ...ihd, glow_integration: null }; return { moved: 9 }; }
    return {};
  } };
await new Promise((r) => setTimeout(r, 200));
const alerts = [];
globalThis.confirm = w.confirm = () => true;
globalThis.alert = w.alert = (m) => alerts.push(m);

let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const text = () => el.shadowRoot.textContent;
const click = async (sel) => { const b = el.shadowRoot.querySelector(sel); if (!b) throw new Error("no " + sel); b.click(); await new Promise((r) => setTimeout(r, 30)); };

check([...el.shadowRoot.querySelectorAll("[data-tab]")].some((t) => t.dataset.tab === "ihd"), "an IHD tab");
el._ihd = null; el.tab = "ihd"; el._render();
check(/Loading/.test(text()), "loading until the account is read");
await click('[data-tab="ihd"]');
check(sent.some((m) => m.type === "homepower/ihd"), "opening the tab reads the account");
check(/No in-home display yet/.test(text()) && !!el.shadowRoot.querySelector('[data-act="add-ihd"]'), "empty: explains and offers Add");
check(/Hildebrand Glow \(DCC\) integration is set up/.test(text()) && /9/.test(text()), "offers to take over, saying how many sensors move");
check(/Other in-home displays/.test(text()), "says which other displays are planned");
await click('[data-act="takeover-ihd"]');
check(sent.some((m) => m.type === "homepower/ihd/glow/takeover") && /9 sensors moved/.test(alerts.pop() || ""), "take over: done, and says so");
check(!el.shadowRoot.querySelector('[data-act="takeover-ihd"]'), "take over: the offer is gone once done");

// the form: refused, then saved
await click('[data-act="add-ihd"]');
check(!!el.shadowRoot.getElementById("ihd-user") && /Add Glow account/.test(text()), "the login form");
await click('[data-act="save-ihd"]');
check(/Enter the email address/.test(el.shadowRoot.getElementById("m-err").textContent), "no email address: said in the form");
el.shadowRoot.getElementById("ihd-user").value = "me@example.com";
el.shadowRoot.getElementById("ihd-pass").value = "wrong";
refuse = "Hildebrand refused that email address and password";
await click('[data-act="save-ihd"]');
check(/refused/.test(el.shadowRoot.getElementById("m-err").textContent) && !!el.shadowRoot.getElementById("ihd-user"), "a refused login: said, the form stays");
refuse = null;
el.shadowRoot.getElementById("ihd-mqtt").checked = true;
el.shadowRoot.getElementById("ihd-prefix").value = " glow ";
await click('[data-act="save-ihd"]');
const saved = sent.filter((m) => m.type === "homepower/ihd/glow/save").pop();
check(saved.username === "me@example.com" && saved.mqtt === true && saved.prefix === "glow" && saved.password === "wrong", "saved with what was typed");
check(!el.shadowRoot.getElementById("ihd-user") && /Reading the account/.test(text()), "form closed; the account is being read");

// an account
ihd = { glow: account, glow_integration: null };
el._ihd = clone(ihd); el._render();
const t = text();
check(/Connected/.test(t) && /me@example\.com/.test(t) && /servers/.test(t), "connected, its login and where live data comes from");
check(/7\.75 kWh/.test(t) && /£3\.12/.test(t) && /1\.20 kWh/.test(t) && /951 W/.test(t) && /£0\.2450\/kWh/.test(t) && /£0\.6010\/day/.test(t), "a meter's figures today");
check(/6613\.405 kWh/.test(t) && /No data yet/.test(t) && /ABC/.test(t), "the register, a meter with no data yet, the supplier");
check(!el.shadowRoot.innerHTML.includes("Fixed <b>") && el.shadowRoot.innerHTML.includes("Fixed &lt;b&gt;"), "names are escaped");
check(/MPAN/.test(t) && /Verified/.test(t) && /Not verified/.test(t) && !/1100/.test(t), "meter points without their numbers");
check(/Glow Display/.test(t) && /Online/.test(t) && /Offline/.test(t), "displays online and offline");
// the figures at a glance: power now, electricity and its cost, the total cost, export, the rate
const tiles = () => [...el.shadowRoot.querySelectorAll(".g-over .tile")].map((x) => [...x.children].map((c) => c.textContent.trim()).join(" ").replace(/\s+/g, " "));
let tl = tiles();
check(tl.some((x) => /Power now 951 W importing · Smart electricity meter/.test(x)), "at a glance: power now, importing, from which meter");
check(tl.some((x) => /Electricity today 7\.75 kWh costing £3\.12 so far/.test(x)) && tl.some((x) => /Cost today £3\.12 so far today/.test(x)), "electricity today and the cost so far");
check(tl.some((x) => /Exported today 1\.20 kWh/.test(x)) && tl.some((x) => /Unit rate £0\.245\/kWh standing charge £0\.60 a day/.test(x)), "export and the rate");
check(!tl.some((x) => /Gas today/.test(x)), "no gas tile while the gas meter has no data");
const gasOn = { ...account.meters[1], available: true, usage_kwh: 20.5, cost: 1.5, has_cost: true };
el._ihd = { glow: { ...account, meters: [{ ...account.meters[0], power_w: -400, standing: null }, gasOn] } }; el._render();
tl = tiles();
check(tl.some((x) => /Cost today £4\.62 electricity £3\.12 · gas £1\.50/.test(x)) && tl.some((x) => /Gas today 20\.50 kWh costing £1\.50/.test(x)), "with gas: the total split, and gas today");
check(tl.some((x) => /Power now 400 W exporting/.test(x)) && tl.some((x) => /Unit rate £0\.245\/kWh Fixed/.test(x)), "exporting; with no standing charge, the tariff");
el._ihd = { glow: { ...account, status: "starting" } }; el._render();
check(!el.shadowRoot.querySelector(".g-over"), "nothing at a glance while the account is being read");
for (const [status, re] of [["auth_failed", /Login refused/], ["error", /Could not read the account: down/], ["starting", /Reading the account/]]) {
  el._ihd = { glow: { ...account, status, error: status === "error" ? "down" : "", meters: [], meter_points: [], displays: [] } }; el._render();
  check(re.test(text()), `status ${status}`);
}
el._ihd = { glow: { ...account, meters: [], meter_points: [], displays: [] } }; el._render();
check(/No smart meters on this account/.test(text()), "an account with no meters says so");
el._ihd = { glow: { ...account, mqtt: true, mqtt_messages: 12 } }; el._render();
check(/MQTT feed/.test(text()) && /12/.test(text()), "with the display's feed: says so, and how many messages");
check(!/feed has been quiet/.test(text()), "the feed sending: nothing said about falling back");
el._ihd = { glow: { ...account, mqtt: true, meters: [{ ...account.meters[0], source: "api" }, account.meters[1]] } }; el._render();
check(/Hildebrand's servers: the display's MQTT feed has been quiet/.test(text()), "the feed quiet: the figures said to come from Hildebrand");

await click('[data-act="edit-ihd"]');
check(/Edit Glow account/.test(text()) && el.shadowRoot.getElementById("ihd-pass").placeholder === "Unchanged" && el.shadowRoot.getElementById("ihd-mqtt").checked, "edit: the kept password unchanged unless typed");
await click('[data-act="close"]');
await click('[data-act="catchup-ihd"]');
check(sent.some((m) => m.type === "homepower/ihd/glow/action" && m.action === "catchup") && !alerts.length, "catch up");
await click('[data-act="cache-ihd"]');
check(sent.some((m) => m.action === "clear_cache") && /2 of the meters/.test(alerts.pop() || ""), "clear cache: a part that failed is said");
el._ihd = clone({ glow: account }); el._render();
await click('[data-act="remove-ihd"]');
check(sent.some((m) => m.type === "homepower/ihd/glow/remove") && /No in-home display yet/.test(text()), "removed");
check(!(await el._ihdAct("nothing-ihd", {})), "an unknown action is not one of the tab's");

// the tariff the price data shows (#280): each level with its times and price, on the tab with or without a Glow account
const tb = { entity: "sensor.dcc_rate", last_change: "2026-12-05T07:30:00+00:00", known_slots: 48, varies: false, levels: [
  { price: 0.1358, windows: [["23:30", "07:30"]], hours: 8, last_began: "2026-12-04T23:30:00+00:00" },
  { price: 0.2886, windows: [["07:30", "23:30"]], hours: 16, last_began: "2026-12-05T07:30:00+00:00" }] };
el.live = { ...el.live, currency: "£", tariff_bands: tb }; el._render();
let tt = text();
check(/Tariff/.test(tt) && /Cheap\s*23:30–07:30\s*£0\.1358\/kWh\s*8 h/.test(tt) && /Peak\s*07:30–23:30\s*£0\.2886\/kWh\s*16 h/.test(tt) && /sensor\.dcc_rate/.test(tt), "tariff: cheap and peak with times and prices");
check(/last began/.test(tt) && !/not been seen yet/.test(tt), "when each last began; the whole day seen");
el.live.tariff_bands = { ...tb, known_slots: 40, levels: [{ ...tb.levels[0], price: 0.1, windows: [["00:00", "05:00"]], last_began: null }, { ...tb.levels[1], price: 0.2, windows: [["05:00", "16:00"], ["19:00", "00:00"]] }, { ...tb.levels[1], price: 0.4, windows: [["16:00", "19:00"]] }] };
el._render(); tt = text();
check(/Standard\s*05:00–16:00, 19:00–00:00/.test(tt) && /Peak\s*16:00–19:00/.test(tt) && /4 hours of the day have not been seen yet/.test(tt), "three levels: a standard rate; hours not seen yet said");
el.live.tariff_bands = { ...tb, levels: [1, 2, 3, 4].map((i) => ({ ...tb.levels[0], price: i / 10 })) }; el._render();
check(/Mid rate 1/.test(text()) && /Mid rate 2/.test(text()), "four levels: the middle ones numbered");
el.live.tariff_bands = { ...tb, levels: [{ ...tb.levels[0], windows: [["00:00", "00:00"]], hours: 24 }] }; el._render();
check(/Single rate\s*All day/.test(text()), "one price all day");
el.live.tariff_bands = { ...tb, varies: true, levels: [] }; el._render();
check(/changes through the day with the market/.test(text()) && !/Cheap/.test(text()), "a market price: no set times");
el.live.tariff_bands = null; el._render();
check(!/From the price history/.test(text()), "nothing known: no tariff card");

console.log(failures ? `${failures} FAILED` : "all ok");
process.exit(failures ? 1 : 0);
