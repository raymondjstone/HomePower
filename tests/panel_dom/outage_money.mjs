// The money settings check (#1441), and the settings and words of the features beside it (#1439, #1440, #1442-#1445): nothing new on the
// tabs until switched on; each answer said in words; the state of each shown in Settings.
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
await import(`${PANEL}?v=om`); await customElements.get("homepower-panel").ready;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0, answer = null;
const asked = [];
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    if (m.type === "homepower/get") return JSON.parse(JSON.stringify(payload.get));
    if (m.type === "homepower/savings") { asked.push(m); await sleep(5); if (answer instanceof Error) throw answer; return answer; }
    return {};
  } };
await sleep(200);
const R = el.shadowRoot, draw = () => { el._lastHtml = null; el._render(); };
const card = (title) => [...R.querySelectorAll(".card")].find((c) => (c.querySelector("h2") || {}).textContent?.includes(title));
const show = (tab) => { el.tab = tab; draw(); };
const words = (c) => c.textContent.replace(/\s+/g, " ");
const run = async () => { R.querySelector("[data-act=savings-run]").dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); const busy = R.querySelector("[data-act=savings-run]").disabled; await sleep(30); return busy; };

el.data.settings.savings_check = false; show("insights");
check(!card("Which settings would save"), "off: no card");
el.data.settings.savings_check = true; draw();
check(card("Which settings would save") && !asked.length, "on: the card, and nothing asked until the button");

answer = { now: 80, days: 30, tariff: "Go <b>", cheap_pct: 50, rows: [{ key: "cheap_pct", on: false, pct: 100, month: 12.5 }, { key: "export_discharge", on: false, pct: null, month: -3.2 },
  { key: "hold_for_dearer", on: true, pct: null, month: 4 }, { key: "save_for_peak", on: true, pct: null, month: -1.5 }], best: { cheap_pct: 100, save_for_peak: false, hold_for_dearer: true, export_discharge: false, month: 14, same: false } };
check(await run(), "the button waits while it is worked out");
let t = words(card("Which settings would save"));
check(/Charge to 100% in the cheap hours \(a goal\)to 50%would save about £12\.50/.test(t) && /Paid export[^£]*offwould cost about £3\.20 more/.test(t), "what is off: what it would save, or cost: " + t.slice(0, 400));
check(/dearer hoursonsaves about £4\.00 already/.test(t) && /peak hoursoncosts about £1\.50/.test(t), "what is on: what it saves already, or costs");
check(/about £14\.00 a month less: Charge to 100% in the cheap hours \(a goal\); switch off: Save the battery for peak hours\./.test(t), "the best together: only what changes");
check(/last 30 days recorded, on Go <b>\./.test(t) && !card("Which settings would save").querySelector("table + p b b"), "the tariff's name is text");

answer = { now: 80, days: 20, tariff: "Flat", cheap_pct: 0, rows: [{ key: "cheap_pct", on: true, pct: 0, month: 0 }], best: { cheap_pct: 0, month: 0, same: true } };
await run(); t = words(card("Which settings would save"));
check(/No charging from the grid in the cheap hoursonmakes no real difference/.test(t) && /about the best these settings can do/.test(t), "nothing to change is said");
answer = { now: 80, days: 20, tariff: "Go", cheap_pct: 80, rows: [], best: { cheap_pct: 0, save_for_peak: true, month: 3, same: false } };
await run(); t = words(card("Which settings would save"));
check(/No charging from the grid in the cheap hours; Save the battery for peak hours\./.test(t), "the best may be to buy nothing");
answer = { now: 80, days: 20, tariff: "Go", cheap_pct: 80, rows: [{ key: "cheap_pct", on: false, pct: 100, month: 5 }], best: { cheap_pct: 100, month: 0.1, same: false } };
el.live = { ...el.live, currency: "€" };
await run(); t = words(card("Which settings would save"));
check(/would save about €5\.00/.test(t) && /about the best these settings can do/.test(t) && !/a month less/.test(t), "another currency; a best that is next to nothing is none");
el.live = { ...el.live, currency: "£" };
answer = new Error("needs at least 14 days");
await run();
check(/at least 14 days/.test(card("Which settings would save").querySelector("[role=alert]").textContent) && !R.querySelector("[data-act=savings-run]").disabled, "a refusal in words, and the button works again");
// pressed by keyboard: greyed out while it works, and the keyboard's place is there again after it, unless it went elsewhere (#1456)
const button = () => R.querySelector("[data-act=savings-run]"), press = () => button().dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
button().focus(); press();
check(button().disabled && !R.activeElement, "greyed out, it cannot hold the focus");
draw(); await sleep(30);
check(!button().disabled && R.activeElement === button(), "done: the focus is on it again");
press(); R.querySelector("nav [data-tab]").focus(); await sleep(30);
check(R.activeElement?.dataset.tab, "moved on meanwhile: left where it is");
button().focus(); press(); globalThis.window = w; R.dispatchEvent(new w.Event("pointerdown")); w.dispatchEvent(new w.Event("pointerup")); await sleep(100); delete globalThis.window;
check(!R.activeElement, "a click elsewhere: not taken back");

show("settings");
check(["dno_notify", "dno_prepare", "warn_prepare", "free_entity", "shed_entities", "outage_claim", "forecast_learn", "savings_check"].every((k) => R.getElementById("st-" + k)), "every setting is there");
const free = (f) => { el.live = { ...el.live, free: f }; draw(); return words(card("Free electricity sessions")); };
check(/Off/.test(free(null)) && /does not have that entity/.test(free({ on: false, known: false })) && /No session is listed/.test(free({ on: false, known: true, start: null })), "free sessions: off, unknown, none");
check(/A session is running now/.test(free({ on: true, known: true })) && /Next session: .*13.* to .*14/.test(free({ on: false, known: true, start: "2027-01-05T13:00:00+00:00", end: "2027-01-05T14:00:00+00:00" })), "free sessions: on, and the next");
{   // the Overview says where the percentage comes from (#1448)
  const tip = (l) => { el.live = { ...el.live, solar_forecast: { today_kwh: 9, use_pct: 84, source: "forecast_solar", learnt: l } }; el.tab = "overview"; el._lastHtml = null; el._render(); return R.innerHTML; };
  check(/84% of its figures, as learnt from your panels/.test(tip({ pct: 84, days: 30, need: 10 })) && /84% of its figures, as set in Settings/.test(tip({ pct: null, days: 3, need: 10 })), "where the forecast's percentage comes from");
  el.tab = "settings"; el._lastHtml = null; el._render();
}
const learnt = (l) => { el.live = { ...el.live, solar_forecast: { ...(el.live.solar_forecast || {}), learnt: l } }; draw(); return words(R.getElementById("st-forecast_learn").closest(".card")); };
check(!/In use now|days needed/.test(learnt(null)) && /4 of the 10 days needed/.test(learnt({ pct: null, days: 4, need: 10 })) && /In use now: 83%, from 30 days/.test(learnt({ pct: 83, days: 30, need: 10 })), "the forecast's percentage: off, waiting, learnt");

const banner = (by) => { el.live = { ...el.live, backup: true, backup_by: by }; return el._alertsBanner(); };
check(/official weather warning for your home/.test(banner("warning")) && /listed by your network operator/.test(banner("outage")), "why backup mode is on");
check(/free electricity session/.test(el._planWords({ segments: { [el.data.devices[0].device_id]: [{ start: new Date(Date.now() - 6e4).toISOString(), end: new Date(Date.now() + 36e5).toISOString(), mode: "charge", power_w: 3000, source: "free electricity" }] } })), "a free session in the plan's words");
process.exit(failures ? 1 : 0);
