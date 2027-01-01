// The alert banners for grid readings that disagree (apart, or mirror images) and a meter reading the wrong way round.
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
await import(`${PANEL}?v=r`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => (m.type === "homepower/get" ? clone(payload.get) : m.type === "homepower/diagnostics" ? clone(payload.diag) : {}) };
await new Promise((r) => setTimeout(r, 200));

let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
// two whole-house grid readings that disagree: "does not measure the whole house", unless they are mirror images (one reversed)
const meters = [{ ...(payload.get.meters || [])[0], meter_id: "m1", name: "Main meter" }];
const show = (alerts, mirror) => {
  el.data = { ...clone(payload.get), meters };
  el.live = { ...clone(el.live || {}), alerts, grid_mirror: mirror }; el.tab = "overview"; el._render();
  return el.shadowRoot.textContent;
};
const key = "griddisagree:meter.m1|sensor";
let t = show([key], []);
check(t.includes("Main meter") && t.includes("does not measure the whole house") && !t.includes("mirror"), "apart: the one that does not measure the house");
t = show([key], [key]);
check(t.includes("mirror images") && t.includes("Reverse") && !t.includes("does not measure the whole house"), "mirror images: one reads the wrong way round");
// three readings, one of them the others turned round (the user's Anker smart meter): it is named as reversed on its own
t = show(["griddisagree:meter.m1"], ["griddisagree:meter.m1"]);
check(t.includes("Main meter reads the opposite way") && t.includes("Tick Reverse on its grid part") && !t.includes("does not measure the whole house"), "the odd one out, turned round: named as reversed");
t = show(["griddisagree:meter.m1"], []);
check(t.includes("Main meter disagrees") && t.includes("does not measure the whole house"), "the odd one out, not turned round: does not measure the house");
check(t.includes("set that part to House use or A circuit"), "...and a smart meter may be on the house's supply or a circuit (#167)");
t = show(["griddisagree:bat.x|sensor"], []);
check(!t.includes("House use or A circuit"), "no meter among them: nothing said of meters");
t = show([key], []);
check(t.includes("set that part to House use or A circuit"), "a pair with a meter in it: the meter may be the house's or a circuit");
t = show(["meterreversed:m1"], []);
check(t.includes("Smart meter Main meter") && /tick Reverse/i.test(t) && !/untick/i.test(t), "a meter reading the wrong way round is named");
// Reverse already ticked on its grid part (the user's Anker meter): the fix is to untick it
const ticked = [{ ...meters[0], channels: [{ key: "sensor.g", role: "grid", invert: true }] }];
const showT = (alerts, mirror) => { el.data = { ...clone(payload.get), meters: ticked }; el.live = { ...clone(el.live || {}), alerts, grid_mirror: mirror }; el._render(); return el.shadowRoot.textContent; };
check(/Untick Reverse on its grid part/.test(showT(["meterreversed:m1"], [])), "night alert, Reverse already ticked: untick it");
check(/Untick Reverse on its grid part/.test(showT(["griddisagree:meter.m1"], ["griddisagree:meter.m1"])), "odd one out turned round, Reverse already ticked: untick it");
check(/Main meter: Untick Reverse/.test(showT([key], [key])), "mirror pair: the meter's own fix named");
// a solar string and a battery whose settings cannot be used: their own words, never the bare alert kind
t = show([`pv:${payload.get.devices[0].device_id}:2`], []);
check(t.includes(`${payload.get.devices[0].name}: solar string PV2 is giving nothing`) && !/: pv/.test(t), "a solar string's alert names the string");
t = show(["unusable:gone1"], []);
check(t.includes("gone1: its saved settings cannot be used") && !/: unusable/.test(t), "an unusable battery's alert says what is wrong");
el.live = { ...el.live, alert_text: { "unusable:gone1": "Garage battery cannot be used: capacity must be more than 0." } }; el._render();
t = el.shadowRoot.textContent;
check(t.includes("Garage battery cannot be used: capacity must be more than 0.") && !t.includes("gone1:"), "...by its name and why, when the alert says");
el.live = { ...el.live, alert_text: {} };
// Suppress: a button on each banner, for that alert only; the Settings list brings it back
const sent = [];
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => { sent.push(m); return m.type === "homepower/get" ? clone(payload.get) : {}; } };
globalThis.confirm = w.confirm = () => true;
const x1 = payload.get.devices[0].device_id, k = `alarm:${x1}:Meter communication failure`;
show([k, "meteroffline:m1"], []);
const btn = [...el.shadowRoot.querySelectorAll('[data-act="alert-suppress"]:not([data-h])')];
check(btn.length === 2 && btn[0].dataset.key === k && btn[1].dataset.key === "meteroffline:m1", "each banner has its own Suppress button");
btn[0].click(); await new Promise((r) => setTimeout(r, 50));
const call = sent.find((m) => m.type === "homepower/alert/suppress");
check(call && call.key === k && call.suppressed === true, "Suppress sends that alert's key");
check(![...el.shadowRoot.querySelectorAll('[data-act="alert-suppress"]')].some((b) => b.dataset.key === k) && /1 suppressed alert is active/.test(el.shadowRoot.textContent), "its banner goes, and a note says one is suppressed");
// Snooze: a day or 7 days, sent with its hours and no question asked
show(["meteroffline:m1"], []);
el.shadowRoot.querySelector('[data-act="alert-suppress"][data-h="168"]').click(); await new Promise((r) => setTimeout(r, 50));
const sn = sent.filter((m) => m.type === "homepower/alert/suppress").pop();
check(sn.key === "meteroffline:m1" && sn.hours === 168 && sn.suppressed === true, "Snooze 7 days sends the alert with 168 hours");
el.live = { ...el.live, suppressed: [{ key: k, label: "X1 - battery alarm - Meter communication failure", at: "2026-11-30T10:00", active: true },
                                     { key: "meteroffline:m1", label: "Smart meter Main meter - smart meter offline", at: "2026-11-30T10:00", until: "2026-12-07T10:00:00Z", active: true }] };
el.tab = "settings"; el._render();
const un = el.shadowRoot.querySelector('[data-act="alert-unsuppress"]');
check(!!un && /X1 - battery alarm - Meter communication failure/.test(el.shadowRoot.textContent) && /active now/.test(el.shadowRoot.textContent), "Settings lists it, with Unsuppress");
check(/snoozed until/.test(el.shadowRoot.textContent), "a snoozed one says until when");
check(/30-11-2026 10:00/.test(el.shadowRoot.textContent) && !/2026-11-30/.test(el.shadowRoot.textContent), "when it was suppressed, day first");
un.click(); await new Promise((r) => setTimeout(r, 50));
const back = sent.filter((m) => m.type === "homepower/alert/suppress").pop();
check(back.key === k && back.suppressed === false && el.shadowRoot.querySelectorAll('[data-act="alert-unsuppress"]').length === 1, "Unsuppress sends it back, and it leaves the list");
// Copy: the alert in full (as in the notification) when there is one, else the words on its banner (not the buttons)
let copied = null;
Object.defineProperty(globalThis, "navigator", { value: { clipboard: { writeText: async (s) => { copied = s; } } }, configurable: true });
const full = "Smart meter Main meter has said the house is exporting (now 650 W, over 200 W throughout the last 30 minutes) at night.";
el.tab = "overview"; show(["meterreversed:m1", "meteroffline:m1"], []);
el.live = { ...el.live, alert_text: { "meterreversed:m1": full } }; el._render();
const cps = [...el.shadowRoot.querySelectorAll('[data-act="alert-copy"]')];
check(cps.length === 2 && cps[0].dataset.key === "meterreversed:m1", "each banner has a Copy button");
cps[0].click(); await new Promise((r) => setTimeout(r, 50));
check(copied === full, "Copy puts the alert's full text on the clipboard");
el.shadowRoot.querySelector('[data-act="alert-copy"][data-key="meteroffline:m1"]').click(); await new Promise((r) => setTimeout(r, 50));
check(/^Smart meter Main meter has no reading/.test(copied) && !/Snooze|Suppress|Copy/.test(copied), `without one, the banner's words: ${copied}`);
// The setup check: Dismiss takes an item off Overview for good; on Diagnostics it is marked and can be shown again (#243)
el.tab = "overview";
el.live = { ...el.live, alerts: [], setup: [{ key: "solar_forecast", ok: false, title: "Solar forecast available", detail: "Add one.", action: "tab", target: "settings", dismissed: false },
                                         { key: "prices", ok: true, title: "Electricity prices known", detail: "", action: "tab", target: "settings", dismissed: false }] };
el._render();
el.shadowRoot.querySelector('[data-act="setup-dismiss"][data-id="solar_forecast"]').click(); await new Promise((r) => setTimeout(r, 50));
const dm = sent.filter((m) => m.type === "homepower/setup/dismiss").pop();
check(dm && dm.key === "solar_forecast" && dm.dismissed === true && !/Solar forecast available/.test(el.shadowRoot.textContent), "Dismiss: sent, and off Overview at once");
el.tab = "diagnostics"; el._diag = clone(payload.diag); el._render();
const sa = el.shadowRoot.querySelector('[data-act="setup-undismiss"][data-id="solar_forecast"]');
check(!!sa, "Diagnostics: the dismissed item is listed, with Show again");
sa.click(); await new Promise((r) => setTimeout(r, 50));
const ud = sent.filter((m) => m.type === "homepower/setup/dismiss").pop();
el.tab = "overview"; el._render();
check(ud.dismissed === false && /Solar forecast available/.test(el.shadowRoot.textContent), "Show again: sent, and back on Overview");
const told = []; globalThis.alert = (m) => told.push(m);
el.hass = { ...el.hass, callWS: async (m) => { if (m.type === "homepower/setup/dismiss") throw new Error("no"); return {}; } };
el.shadowRoot.querySelector('[data-act="setup-dismiss"]').click(); await new Promise((r) => setTimeout(r, 50));
check(/Solar forecast available/.test(el.shadowRoot.textContent) && told.join() === "no", "a refused dismissal leaves it shown, and says why");
// the activity log: a line about HomePower itself, the grid, the diverter or an appliance says so in words, not its id
el.live = { ...el.live, events: [["2026-12-17T06:39:50+00:00", "events", "Started."], ["2026-12-17T06:40:00+00:00", "grid", "ALERT: x"],
  ["2026-12-17T06:41:00+00:00", "divert", "on"], ["2026-12-17T06:42:00+00:00", "appliance", "planned"], ["2026-12-17T06:43:00+00:00", "meter_9", "m"]] };
el.tab = "overview"; el._lastHtml = null; el._render();
const logTxt = (el.shadowRoot.querySelector(".log") || {}).textContent || "";
check(/HomePower Started\./.test(logTxt) && /Grid ALERT/.test(logTxt) && /Diverter on/.test(logTxt) && /Appliance planned/.test(logTxt) && /meter_9 m/.test(logTxt) && !/events Started/.test(logTxt), "activity log: who in words " + logTxt.slice(0, 200));
const did0 = el.data.devices[0].device_id, nm0 = el.data.devices[0].name;
el.tab = "diagnostics"; el._diag = { ...clone(payload.diag), events: [["2026-12-17T06:39:50+00:00", "events", "Started."], ["2026-12-17T06:40:50+00:00", did0, "zzq"]] }; el._lastHtml = null; el._render();
check(/HomePower Started\./.test(el.shadowRoot.textContent) && el.shadowRoot.textContent.includes(`${nm0} zzq`), "Diagnostics' events: HomePower in words, a battery by its name");
process.exit(failures ? 1 : 0);
