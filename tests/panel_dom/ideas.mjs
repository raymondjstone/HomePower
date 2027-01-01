// The December 2026 features in the panel: the tariff guess and comparison lines (Settings), what control of a monitor-only
// battery would have done (Insights), and the ones that followed (each check says what it shows).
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
await import(`${PANEL}?v=ideas`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const sent = [];
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => { sent.push(m); return m.type === "homepower/get" ? clone(payload.get) : m.type === "homepower/diagnostics" ? clone(payload.diag)
    : m.type === "homepower/preview" ? { segments: {}, conflicts: [], plan: [], notes: [], prices: [], events: [], day_plan: null } : {}; } };
await new Promise((r) => setTimeout(r, 200));
let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const $ = (s) => el.shadowRoot.querySelector(s);
const card = (t) => [...el.shadowRoot.querySelectorAll(".card")].find((c) => ((c.querySelector("h2") || {}).textContent || "").startsWith(t));
const click = (node) => node.dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
const tick = () => new Promise((r) => setTimeout(r, 20));
const dev = payload.get.devices[0];

// ---- Overview: the scene in use is marked by the limits it sets too (#954)
const was954 = { data: el.data, live: el.live };
el.tab = "overview";
el.live = { ...el.live, backup: false, away: false };
el.data = { ...el.data, paused: false, settings: { ...el.data.settings, import_limit_w: 6000, peak_shaving: false }, scenes: [
  { name: "Plain", settings: {} }, { name: "Limit 6", settings: { import_limit_w: 6000, peak_shaving: false } }, { name: "Limit 9", settings: { import_limit_w: 9000 } },
  { name: "Shave", settings: { peak_shaving: true } }, { name: "Away", away: true, settings: {} }] }; el._render();
const marked = [...el.shadowRoot.querySelectorAll('[data-act="apply-scene"].pri')].map((b) => b.dataset.id).join();
check(marked === "Plain,Limit 6", `the scenes in use are marked, not one whose limits are not set (${marked})`);
el.data = was954.data; el.live = was954.live;

// ---- Settings: the tariff the import points to, filled in with one click
el.tab = "settings"; await el._tabLoad();
el.live = { ...el.live, tariff_guess: { name: "Cosy Octopus", windows: [["04:00", "07:00"], ["13:00", "16:00"], ["22:00", "00:00"]], share: 81, days: 9 } };
el._render();
check(el.shadowRoot.textContent.includes("looks like Cosy Octopus") && el.shadowRoot.textContent.includes("81%"), "Settings: the guessed tariff is named with its share of the import");
const use = [...el.shadowRoot.querySelectorAll("[data-act=tariff-preset]")].find((b) => b.textContent === "Use these hours");
click(use); await tick();
check($("#st-offpeak_start").value === "04:00" && $("#st-offpeak_end").value === "07:00" && $("#st-offpeak_extra").value === "13:00-16:00, 22:00-00:00", "Use these hours fills all three periods");
el.live = { ...el.live, tariff_guess: { name: "", windows: [["10:00", "14:00"]], share: 70, days: 4 } }; el._render();
check(el.shadowRoot.textContent.includes("Most of your grid import falls in 10:00-14:00"), "an unnamed window is offered as plain hours");
const savedSt = el.data.settings;
el.data = { ...el.data, settings: { ...savedSt, offpeak_start: "10:00", offpeak_end: "14:00", offpeak_extra: " " } }; el._render();
check(!el.shadowRoot.textContent.includes("falls in 10:00-14:00"), "the guess is not offered when those are already the cheap-rate hours set (#405)");
el.data = { ...el.data, settings: { ...savedSt, offpeak_start: "10:00:00", offpeak_end: "14:00:00", offpeak_extra: "" } }; el._render();
check(!el.shadowRoot.textContent.includes("falls in 10:00-14:00"), "... nor when they were saved with seconds");
el.data = { ...el.data, settings: { ...savedSt, offpeak_start: "10:00", offpeak_end: "15:00" } }; el._render();
check(el.shadowRoot.textContent.includes("falls in 10:00-14:00"), "... but is when they differ");
el.data = { ...el.data, settings: savedSt };
const noBands = el.live.band_prices;
el.live = { ...el.live, tariff_guess: { name: "Intelligent Octopus Go", windows: [["23:30", "05:30"]], share: 90, days: 28 }, band_prices: null }; el._render();
const guessed = el.shadowRoot.textContent.includes("looks like Intelligent Octopus Go");
el.live = { ...el.live, band_prices: { peak: 0.2886, offpeak: 0.1358, cheap_windows: [["23:30", "07:30"]], dear: null, dear_windows: [] } }; el._render();
check(guessed && !el.shadowRoot.textContent.includes("looks like Intelligent Octopus Go"), "no guess once the meter's own prices show the cheap hours (#870)");
el.live = { ...el.live, tariff_guess: null, band_prices: noBands }; el._render();
check(!el.shadowRoot.textContent.includes("Use these hours"), "no guess: no line");
// the comparison lines: added after what is there, never twice, 8 at most
el.live = { ...el.live, tariff_lines: "My tariff; peak=0.28\nOctopus Go; peak=0.27; cheap=0.085; window=00:30-05:30\nFlux; peak=0.3" };
$("#st-compare_tariffs").value = "Octopus Go; peak=0.25; cheap=0.08; window=00:30-05:30";
click($("[data-act=tariff-lines]")); await tick();
check($("#st-compare_tariffs").value.split("\n").length === 3 && $("#st-compare_tariffs").value.startsWith("Octopus Go; peak=0.25"), "Add common UK tariffs keeps your lines and adds the others once");
$("#st-compare_tariffs").value = Array.from({ length: 8 }, (_, i) => `T${i}; peak=0.1`).join("\n");
click($("[data-act=tariff-lines]")); await tick();
check($("#st-compare_tariffs").value.split("\n").length === 8, "never more than 8 tariffs");

const linesButton = () => $("[data-act=tariff-lines]").textContent.trim(), ukText = linesButton();
el.live = { ...el.live, uk_tariffs: false }; el._render();
check(ukText === "Add common UK tariffs" && linesButton() === "Add my tariff", "not in pounds: the button offers your own tariff only (#1312)");
el.live = { ...el.live, uk_tariffs: true }; el._render();

// ---- Insights: what control of a monitor-only battery would have done
el.tab = "insights"; await el._tabLoad();
el.live = { ...el.live, shadow: {} }; el._render();
check(!card("If HomePower had controlled them"), "nothing recorded: no card");
el.live = { ...el.live, currency: "£", shadow: { [dev.device_id]: { days: [["2026-12-02", -0.41, 3.2], ["2026-12-03", 0.05, 0.4]], cost: -0.36, kwh: 3.6, hours: 30.5, held_kwh: 1.2 } } };
el._render();
let sc = card("If HomePower had controlled them");
check(!!sc && sc.textContent.includes(dev.name) && sc.textContent.includes("would have saved about £0.36") && sc.querySelector(".ok"), "a saving is shown in money, in green");
check(sc.textContent.includes("3.6 kWh moved differently") && sc.textContent.includes("more now") && sc.textContent.includes("02-12: −£0.41") && !sc.textContent.includes("12-02:"), "with the energy, what it would hold now and each day");
el.live = { ...el.live, shadow: { [dev.device_id]: { days: [["2026-12-03", 0.2, 1]], cost: 0.2, kwh: 1, hours: 2, held_kwh: -0.5 } } }; el._render();
sc = card("If HomePower had controlled them");
check(sc.textContent.includes("would have cost about £0.20 more") && sc.querySelector(".bad") && sc.textContent.includes("less now"), "a cost is shown as one, in red");
el.live = { ...el.live, shadow: { [dev.device_id]: { days: [["2026-12-03", 0, 0]], cost: 0, kwh: 0, hours: 1, held_kwh: 0 } } }; el._render();
check(card("If HomePower had controlled them").textContent.includes("No difference"), "no difference says so");

// ---- Plan: a goal's likely finish, and appliance runs
el.tab = "plan"; await el._tabLoad();
el.data = { ...el.data, goals: [{ id: "Morning", device_ids: [], target_soc: 90, by: "07:00", days: [0, 1, 2, 3, 4, 5, 6], enabled: true, source: "grid" },
  { id: "Later", device_ids: [], target_soc: 80, by: "08:00", days: [0], enabled: true, source: "grid" }, { id: "Off", device_ids: [], target_soc: 80, by: "08:00", days: [0], enabled: false, source: "grid" }] };
el.live = { ...el.live, goal_ranges: { Morning: { low: 81, mid: 88, high: 90, target: 90, slots: 40, short: true }, Later: null }, appliances: [] };
el._render();
check(el.shadowRoot.textContent.includes("between 81% and 90% (most likely 88%)") && el.shadowRoot.textContent.includes("short of the 90% target"), "a goal shows its likely finish, and says when it falls short");
check(el.shadowRoot.textContent.includes("still learning"), "a goal with too little history says it is learning");
el.live = { ...el.live, goal_ranges: { Morning: { low: 90, mid: 90, high: 90, target: 90, slots: 40, short: false } } }; el._render();
check(el.shadowRoot.textContent.includes("Likely to finish at 90%"), "one figure when the range is narrow");
const realHass = el._hass;
el._hass = { ...el._hass, states: { "switch.dishwasher": { state: "off", attributes: {} }, "light.x": { state: "on", attributes: {} } } };
el.live = { ...el.live, currency: "£", appliances: [{ id: "r1", entity_id: "switch.dishwasher", name: "Dishwasher", minutes: 120, start: "2026-12-04T02:00:00+00:00", price: 0.08, state: "waiting", note: "" },
  { id: "r2", entity_id: "switch.dryer", name: "Dryer", minutes: 60, start: "2026-12-03T10:00:00+00:00", price: null, state: "failed", note: "could not switch on" },
  { id: "r3", entity_id: "switch.immersion", name: "Immersion", minutes: 60, start: "2026-12-03T09:00:00+00:00", price: null, state: "stopping", note: "could not switch off: no answer; trying again" }] };
el._render();
const apc = card("Run an appliance at the cheapest time");
check(!!apc && apc.textContent.includes("Dishwasher") && apc.textContent.includes("£0.080") && apc.textContent.includes("could not switch on") && apc.querySelectorAll("[data-act=appliance-cancel]").length === 2, "the runs are listed, with a cancel button on the waiting one");
check(/switching off/.test(apc.textContent) && /trying again/.test(apc.textContent), "a run whose switch would not go off: shown as switching off, still cancellable");
apc.querySelector("#ap-entity").focus();      // (its list is filled when the field is entered, #796)
check(!!apc.querySelector('option[value="switch.dishwasher"]') && !apc.querySelector('option[value="light.x"]'), "the switch list offers switches only");
$("#ap-entity").value = "switch.dish"; $("#ap-minutes").value = "45";
el.live = { ...el.live, goal_ranges: { Morning: { low: 80, mid: 85, high: 88, target: 90, slots: 41, short: true } } }; el._render();
check($("#ap-entity").value === "switch.dish" && $("#ap-minutes").value === "45", "what was typed in the appliance form survives a redraw from new readings");
sent.length = 0;
$("#ap-entity").value = "switch.dishwasher"; $("#ap-minutes").value = "90"; $("#ap-by").value = "06:30"; $("#ap-off").checked = false;
click(card("Run an appliance at the cheapest time").querySelector("[data-act=appliance-plan]")); await tick();
check(sent.some((m) => m.type === "homepower/appliance/plan" && m.minutes === 90 && m.by === "06:30" && m.switch_off === false), "Plan it sends the switch, run time, deadline and whether to switch off");
el.live = { ...el.live, appliances: [{ id: "r1", entity_id: "switch.dishwasher", name: "Dishwasher", minutes: 120, start: "2026-12-04T02:00:00+00:00", price: 0.08, state: "waiting", note: "" }] }; el._render();
sent.length = 0; click(card("Run an appliance at the cheapest time").querySelector("[data-act=appliance-cancel]")); await tick();
check(sent.some((m) => m.type === "homepower/appliance/cancel" && m.run_id === "r1" && m.id === undefined), "Cancel sends the run");
let alerted = ""; w.alert = globalThis.alert = (m) => { alerted = m; };
$("#ap-entity").value = ""; sent.length = 0; click(card("Run an appliance at the cheapest time").querySelector("[data-act=appliance-plan]")); await tick();
check(!sent.length && /Pick the switch/.test(alerted), "no switch picked: nothing sent, and it says why");

// ---- Insights: month by month
el.tab = "insights"; await el._tabLoad();
el.live = { ...el.live, monthly: [{ month: "2026-12", days: 3, saved: 1.2, value: 2, bought: 0.8, charged_kwh: 10, discharged_kwh: 9, cycles: 0.9, pv_kwh: 2, import_kwh: 30, export_kwh: 1, self_use_pct: 95, cheap_pct: 80 },
  { month: "2026-11", days: 30, saved: 21.5, value: 30, bought: 8.5, charged_kwh: 200, discharged_kwh: 180, cycles: null, pv_kwh: 20, import_kwh: 400, export_kwh: 10, self_use_pct: null, cheap_pct: null }] };
el._render();
const mc = card("Month by month");
check(!!mc && mc.textContent.includes("11-2026") && !mc.textContent.includes("2026-11 ") && mc.textContent.includes("£21.50") && mc.textContent.includes("(3 days)") && mc.querySelector("a[download]"), "Insights: month by month with a CSV, a month so far marked by its days");
el.live = { ...el.live, monthly: [{ ...el.live.monthly[0], days: 1 }, el.live.monthly[1]] }; el._lastHtml = null; el._render();
check(card("Month by month").textContent.includes("(1 day)"), "a month on its first day: '(1 day)'");
// ---- a number that cannot be, said in words with the box's name and limits, and not sent (#1125)
{
  el._render(); $("#wi-ar").value = "120"; sent.length = 0;
  click($("[data-act=whatif-run]")); await tick();
  const said = card("What if").textContent;
  check(!sent.some((m) => m.type === "homepower/whatif") && /: enter a number from 0 to 100/.test(said) && $("#wi-ar").value === "120", "What if: a reserve of 120 % is refused in words");
  el._whatif = null; el._overrideModal(el.data.devices[0].device_id);
  const go = async (mode, pw, soc) => { $(`input[name=o-mode][value=${mode}]`).checked = true; $("#o-pw").value = pw; $("#o-soc").value = soc; $("#m-err").textContent = ""; sent.length = 0;
    click($("[data-act=save-override]")); await tick(); return [$("#m-err") ? $("#m-err").textContent : "", sent.some((m) => m.type === "homepower/override")]; };
  const a = await go("charge", "-1", "100"), b = await go("discharge", "60000", "100"), c = await go("charge", "3000", "101"), d = await go("discharge", "3000", "101");
  check(/enter a number from 0 to 50000/.test(a[0]) && !a[1] && /50000/.test(b[0]) && !b[1] && /from 0 to 100$/.test(c[0]) && !c[1], "override: an impossible power or level is refused in words: " + JSON.stringify([a, b, c]));
  check(d[1], "override: a box its mode does not use is not in the way");
  el._closeModal(); el.tab = "insights"; el._lastHtml = null; el._render();
}
// ---- the what-if with more battery and solar (#363): the boxes go in the request; an emptied solar box is no change
el._render();
$("#wi-ak").value = "5"; $("#wi-as").value = "";
sent.length = 0;
const realWS = el._hass.callWS, res = { cost: 10, import_kwh: 50, export_kwh: 1 };
el._hass.callWS = async (m) => { sent.push(m); return m.type === "homepower/whatif" ? { days: 30, base: res, alt: { ...res, cost: 8 }, tariff: "Go", capacity_kwh: 10, max_kw: 3 } : realWS(m); };
click($("[data-act=whatif-run]")); await tick();
el._hass.callWS = realWS;
check(card("What if").textContent.includes("+5 kWh"), "What-if: the result names the battery added");
const wi = sent.find((m) => m.type === "homepower/whatif");
const adv = el.live.advice, base = { nights: 1, house_w: 294, house_year: 500, sockets: [], unmetered_w: 294, unmetered_year: 500 };
el.live = { ...el.live, advice: { ...adv, base_load: base } }; el._lastHtml = null; el._render();
check(card("Always-on load").textContent.includes("last night, priced"), "Always-on load from one night: said as one (#913)");
el.live = { ...el.live, advice: { ...adv, base_load: { ...base, nights: 4 } } }; el._lastHtml = null; el._render();
check(card("Always-on load").textContent.includes("the last 4 nights"), "Always-on load from four nights");
el.live = { ...el.live, advice: adv };
el._whatif.result.days = 1; el._lastHtml = null; el._render();
check(card("What if").textContent.includes("over that day, on Go") && !card("What if").textContent.includes("1 days"), "What-if: one day recorded, said as one (#913)");
$("#wi-ak").value = "9"; $("#wi-ak").dispatchEvent(new w.Event("input", { bubbles: true })); $("#wi-br").value = ""; $("#wi-br").dispatchEvent(new w.Event("input", { bubbles: true })); el._render();
check(card("What if").textContent.includes("+5 kWh") && $("#wi-ak").value === "9" && $("#wi-br").value === "", "What-if: typing after a run does not relabel its result, and an emptied box stays empty (#706)");
check(wi && wi.alt.add_kwh === 5 && wi.alt.solar_pct === 100 && wi.base.add_kwh === undefined, "What-if: battery added and an emptied solar box sent as no change");
el.live = { ...el.live, monthly: [{ ...el.live.monthly[1], co2_kg: 14.2 }] }; el._render();
check(card("Month by month").textContent.includes("14.2 kg CO2 avoided"), "Insights: CO2 avoided per month (#364)");
el.live = { ...el.live, monthly: [{ ...el.live.monthly[0], pv_kwh: null, import_kwh: null, export_kwh: null, self_use_pct: null, cheap_pct: null }] }; el._render();
check(!/null|undefined|NaN/.test(card("Month by month").textContent) && card("Month by month").textContent.includes("180–––––"), "a month whose grid and solar figures were never kept: a dash each (#743)");
el.live = { ...el.live, monthly: [] }; el._render();
check(!card("Month by month"), "no months recorded: no card");

// ---- the battery's details: why it did that, and its firmware changes
el._hass = { ...el._hass, callWS: async (m) => m.type === "homepower/device/details" ? { actual: {}, timeline: [
  { t: "2026-12-03T01:00:00+00:00", kind: "decision", text: "charge 2000 W: goal plan", inputs: { charge_pct: 40, cheap_rate: true } },
  { t: "2026-12-03T01:00:05+00:00", kind: "event", text: "applied charge 2000 W", inputs: {} }], firmware: [["2026-12-01", "1.0", "1.1"]] } : {} };
await el._batteryDetails(dev.device_id); await tick();
const sheet = el.shadowRoot.querySelector(`#bd-${dev.device_id}`) || el.shadowRoot;
check(sheet.textContent.includes("Why it did that") && sheet.textContent.includes("charge 2000 W: goal plan") && sheet.textContent.includes("charge pct 40") && sheet.textContent.includes("cheap rate yes") && sheet.textContent.includes("applied charge 2000 W"), "the details sheet lists what it was told, with the inputs, and what happened");
check(sheet.textContent.includes("1.0 → 1.1"), "and its firmware changes");
el._hass = { ...el._hass, callWS: async (m) => m.type === "homepower/device/details" ? { actual: {}, timeline: [], firmware: [] } : {} };
await el._batteryDetails(dev.device_id); await tick();
check((el.shadowRoot.querySelector(`#bd-${dev.device_id}`) || el.shadowRoot).textContent.includes("Nothing recorded yet"), "an empty timeline says so");
click(el.shadowRoot.querySelector("[data-act=close]")); await tick();
el._hass = realHass;

// ---- Settings: the new fields
el.tab = "settings"; await el._tabLoad();
el.live = { ...el.live, big_loads: ["sensor.zappi_power"] }; el._render();
check(!!$("#st-away_rest_pct") && !!$("#st-ev_protect") && !!$("#st-monthly_report") && el.shadowRoot.textContent.includes("Found: sensor.zappi_power"), "Settings: the rest level, EV protection (with what it found) and the monthly report");
const got = el._collectSettings();
check("away_rest_pct" in got && "ev_protect" in got && "monthly_report" in got && !("compare_tariffs_lines" in got), "they are saved; the comparison button is not a setting");

// ---- Batteries: guided first control
el.tab = "inverters"; await el._tabLoad();
el.data = { ...el.data, devices: el.data.devices.map((d, i) => (i === 0 ? { ...d, control_enabled: false, supported_modes: ["auto", "charge", "discharge", "hold"] } : d)) };
el.live = { ...el.live, trials: {} }; el._render();
const startBtn = el.shadowRoot.querySelector(`[data-act=trial-start][data-id="${dev.device_id}"][data-days="7"]`);
check(!!startBtn && el.shadowRoot.textContent.includes("Try control in steps"), "a monitor-only battery is offered a trial of 1 or 7 days");
globalThis.confirm = () => true; w.confirm = () => true;
sent.length = 0; click(startBtn); await tick();
check(sent.some((m) => m.type === "homepower/trial/start" && m.device_id === dev.device_id && m.days === 7), "starting sends the battery and the days");
el.live = { ...el.live, trials: { [dev.device_id]: { stage: "charge", mode: "charge", power_w: 500, days: 7, progress: 0.4, ends: "2026-12-03T12:00:00+00:00", followed_pct: 92, steps: [{ name: "Hold for an hour", ok: true, detail: "followed in 98% of the readings" }], reason: "" } } };
el._render();
const tb = el.shadowRoot.querySelector(".trial");
check(!!tb && tb.textContent.includes("step 2, an hour charging at 500 W") && tb.textContent.includes("followed 92% so far") && tb.textContent.includes("✓ Hold for an hour"), "a running trial shows its step, how it is going and the steps passed");
check(!!el.shadowRoot.querySelector(`[data-act=trial-start][data-id="${dev.device_id}"]`) === false, "no second start while one runs");
sent.length = 0; click(tb.querySelector("[data-act=trial-stop][data-keep='0']")); await tick();
check(sent.some((m) => m.type === "homepower/trial/stop" && m.keep === false), "End trial and hand back sends keep: false");
el.data = { ...el.data, devices: el.data.devices.map((d, i) => (i === 0 ? { ...d, control_enabled: false, supported_modes: ["auto", "charge", "discharge", "hold"] } : d)) };   // (the stop reloaded them)
el.live = { ...el.live, trials: { [dev.device_id]: { stage: "failed", mode: "charge", power_w: 500, days: 7, progress: 1, ends: null, followed_pct: null, steps: [{ name: "Hold for an hour", ok: false, detail: "followed in 10% of the readings (it kept discharging)" }], reason: "followed in 10%" } } };
el._render();
check(el.shadowRoot.querySelector(".trial").textContent.includes("ended: handed back") && el.shadowRoot.textContent.includes("✗ Hold for an hour") && !!el.shadowRoot.querySelector(`[data-act=trial-start][data-id="${dev.device_id}"]`), "a failed trial says why and can be tried again");
for (const stage of ["hold", "watch", "passed", "stopped"]) {
  el.live = { ...el.live, trials: { [dev.device_id]: { stage, mode: "discharge", power_w: 500, days: 1, progress: 0.1, ends: null, followed_pct: null, steps: [], reason: "" } } };
  el._render();
  check(!!el.shadowRoot.querySelector(".trial"), `a trial at '${stage}' renders`);
}
el.live = { ...el.live, trials: { [dev.device_id]: { stage: "charge", mode: "discharge", power_w: 500, days: 1, progress: 0.1, ends: null, followed_pct: null, steps: [], reason: "" } } };
el._render();
check(el.shadowRoot.querySelector(".trial").textContent.includes("discharging at 500 W"), "the discharge step is named as one");
el.data = { ...el.data, devices: el.data.devices.map((d, i) => (i === 0 ? { ...d, power_control: false } : d)) };
el.live = { ...el.live, trials: { [dev.device_id]: { stage: "charge", mode: "charge", power_w: 500, days: 1, progress: 0.1, ends: null, followed_pct: null, steps: [], reason: "" } } };
el._render();
check(el.shadowRoot.querySelector(".trial").textContent.includes("at its own rate"), "a battery that picks its own rate is not said to charge at 500 W");

// ---- a CSV download: text that starts like a formula is not run by a spreadsheet; numbers (negative too) stay numbers
const realUrl = URL.createObjectURL; let blob = null;
URL.createObjectURL = (b) => { blob = b; return "blob:x"; };
el._csvLink("t.csv", [["=HYPERLINK(\"x\")", "-0.41", "@a", "+1", "Go", -2]]);
URL.createObjectURL = realUrl;
check((await blob.text()) === `"'=HYPERLINK(""x"")","-0.41","'@a","+1","Go","-2"`, "CSV: formula-like text is prefixed, numbers are left as they are");

// ...and the Diagnostics tab's register listing: a note typed like a formula is not run either
{
  const ws = el._hass.callWS; let regBlob = null;
  el._hass.callWS = async (m) => m.type === "homepower/device/scan" ? { holding: { 10001: 5 }, input: {}, order: "big", names: {} }
    : m.type === "homepower/device/register_notes" ? { notes: { 10001: "=cmd|' /C calc'!A0" } } : ws(m);
  URL.createObjectURL = (b) => { regBlob = b; return "blob:r"; };
  await el._showRegisters(dev.device_id);
  URL.createObjectURL = realUrl; el._hass.callWS = ws;
  check([...new Uint8Array(await regBlob.arrayBuffer())].slice(0, 3).join() === "239,187,191", "a CSV says it is UTF-8, so Excel shows accents and the pound sign (#845)");
  const line = (await regBlob.text()).split("\n")[1];
  // the list's filter still works once the tab has been left and drawn again (#705)
  el.tab = "diagnostics"; el._diag = { devices: { [dev.device_id]: { name: "A", driver: "anker_modbus" } } }; el._render(); el.tab = "help"; el._render(); el.tab = "diagnostics"; el._render();
  const rowsNow = () => $(`#reg-t-${dev.device_id} tbody`).querySelectorAll("tr").length, had = rowsNow(), qb = $(`#reg-q-${dev.device_id}`), nb = $(`#reg-named-${dev.device_id}`);
  qb.value = "nothing"; qb.dispatchEvent(new w.Event("input", { bubbles: true })); const none = rowsNow();
  qb.value = "cmd"; qb.dispatchEvent(new w.Event("input", { bubbles: true })); const one = rowsNow();
  nb.checked = true; nb.dispatchEvent(new w.Event("change", { bubbles: true }));
  check(had === 1 && none === 0 && one === 1 && rowsNow() === 0, "Registers: the filter works after a look at another tab");
  check(line.endsWith(`"'=cmd|' /C calc'!A0"`) && line.startsWith(`"10001"`), "register CSV: a note like a formula is prefixed: " + line);
}

process.exit(failures ? 1 : 0);
