// The Anker app's schedules (#554). Schedules tab: the offer to log in, the form (a refusal stays in it), today's timeline, a
// card for each slot, the schedule editor (#613), Refresh, errors, removal. Plan tab: one row for each battery on the 24-hour timeline (the app's schedule in place of HomePower's, or between its instructions while it controls the
// battery), and no buttons.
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
await import(`${PANEL}?v=anker`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const iso = (h) => new Date(Date.now() + h * 3600e3).toISOString();
const get = clone(payload.get), d0 = get.devices[0];
get.paused = false; get.settings = { ...get.settings, dry_run: false };
get.devices = [{ ...d0, name: "Watched", control_enabled: false }, { ...clone(d0), device_id: "ctl", name: "Controlled", control_enabled: true }];
const offer = { login: false, username: "", server: "com", error: "", auth_failed: false, read_at: null, batteries: {}, others: [] };
const slots = [{ start: "00:00", end: "07:30", mode: "charge", power_w: 2490, soc: 98 }, { start: "07:30", end: "24:00", mode: "idle", power_w: 0, soc: null }];
const plan = { site_name: "Home <b>", model: "X1", x1: true, mode: "custom", custom: true, week: [{ days: [0, 1, 2, 3, 4, 5, 6], slots }],
  segments: [{ start: iso(-3), end: iso(-1), mode: "hold", power_w: 0, soc: null }, { start: iso(-1), end: iso(10), mode: "idle", power_w: 0, soc: null }, { start: iso(10), end: iso(17), mode: "charge", power_w: 2490, soc: 98 }] };
const read = { ...offer, login: true, username: "me@example.com", server: "eu", read_at: iso(0), batteries: { [d0.device_id]: plan, ctl: { ...plan, x1: false } },
  others: [{ ...plan, model: "", custom: false, mode: "smart", week: [{ days: [5, 6], slots: slots.slice(0, 1) }], segments: [] }] };
get.live = { ...get.live, anker_app: null };
const sent = []; let refuse = null, answer = read;
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    sent.push(m);
    if (m.type === "homepower/get") return clone(get);
    if (m.type === "homepower/preview") return { conflicts: [], plan: [], prices: [], segments: Object.fromEntries([d0.device_id, "ctl"].map((id) => [id,
      [{ start: iso(12), end: iso(13), mode: "discharge", power_w: 700, source: "schedule Mine" }, { start: iso(2), end: iso(4), mode: "discharge", power_w: 500, source: "schedule Mine" }]])) };
    if (m.type.startsWith("homepower/anker/")) { if (refuse) throw new Error(refuse); return clone(answer); }
    return {};
  } };
await new Promise((r) => setTimeout(r, 200));
globalThis.confirm = w.confirm = () => true;
let alerted = ""; globalThis.alert = w.alert = (m) => { alerted = m; };
let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const $ = (s) => el.shadowRoot.querySelector(s), $$ = (s) => [...el.shadowRoot.querySelectorAll(s)], text = () => el.shadowRoot.textContent;
const click = async (s) => { const b = $(s); if (!b) throw new Error("no " + s); b.click(); await new Promise((r) => setTimeout(r, 30)); };
const rowOf = (n) => { const r = $$(".tl .row")[n]; return { html: r.innerHTML, segs: [...r.querySelectorAll(".seg2")], titles: [...r.querySelectorAll(".seg2")].map((s) => s.title), text: r.textContent }; };
const set = (a) => { el.live = { ...el.live, anker_app: clone(a) }; el._render(); };

const tab = (t) => { $(`[data-tab="${t}"]`).click(); return new Promise((r) => setTimeout(r, 30)); };
const today = (n) => [...$$(".tl .row")[n].querySelectorAll(".seg2")].map((s) => s.title);
get.schedules = el.data.schedules = [];
await tab("plan");
set(offer);
check(!/Add your Anker login/.test(text()) && rowOf(0).segs.length === 2, "the Plan tab has no login to offer: that is on the Schedules tab");
set(null);
await tab("schedules");
check(!/Anker app/.test(text()), "no Anker battery: nothing is offered");
set(offer);
check(/No schedules yet/.test(text()) && !$(".tl"), "no schedule of any kind: said");
await tab("plan"); check(rowOf(0).segs.length === 2 && /opacity/.test(rowOf(0).html), "no login: HomePower's plan, faded for a battery only watched");
await tab("schedules");
check(/Add your Anker login/.test(text()) && !$('[data-act="anker-refresh"]'), "an Anker battery and no login: offered");

// ---- the form
await click('[data-act="anker-login"]');
check($("#anker-pass").type === "password" && $("#anker-server").value === "com" && !$('[data-act="anker-remove"]'), "the form: a hidden password, the home's region picked");
await click('[data-act="anker-save"]');
check(/Enter the email address/.test($("#m-err").textContent) && !sent.some((m) => m.type === "homepower/anker/save"), "an email address is needed");
$("#anker-user").value = " me@example.com "; $("#anker-pass").value = " s p "; $("#anker-server").value = "eu";
refuse = "Anker refused the email address or password";
await click('[data-act="anker-save"]');
check($("#m-err").textContent === refuse && !!$("#anker-user") && !$('[data-act="anker-save"]').disabled, "refused: said in the form, which stays open");
refuse = null;
await click('[data-act="anker-save"]');
const save = sent.filter((m) => m.type === "homepower/anker/save").pop();
check(save.username === "me@example.com" && save.password === " s p " && save.server === "eu" && !$("#anker-user"), "saved as typed (the password untouched); the form closes");

// ---- the Schedules tab: today's timeline and every slot
check($('[data-act="anker-refresh"]').textContent.trim() === "Refresh Anker" && $('[data-act="anker-login"]').textContent.trim() === "Anker login", "the buttons name the maker");
check(!/No schedules yet/.test(text()) && today(0).length === 2 && today(0)[0] === "Anker app: Charge at 2490 W from the grid (plus any solar), up to 98%" && today(1).length === 2, "today's timeline has the app's schedule, also with none of HomePower's");
const cards = $$(".card.sch").map((c) => c.textContent.replace(/\s+/g, " "));
check(cards.length === 5 && /00:00 – 07:30 ?Charge at 2490 W from the grid/.test(cards[0]) && $$(".card.sch")[0].querySelectorAll(".dayrow .on").length === 7 && $$(".card.sch")[4].querySelectorAll(".dayrow .on").length === 2, "a card for each slot, with its days");
check(/Home <b>/.test(text()) && /in Smart \(AI\) mode, so this schedule is not in use/.test(text()) && /Mode in the app: Custom\./.test(text()), "a battery not in HomePower by its name; a mode that does not use the schedule says so");
el.data.schedules = [{ id: "Mine", device_ids: [], start: "01:00", end: "05:00", mode: "hold", days: [0, 1, 2, 3, 4, 5, 6], enabled: true, priority: 0 }]; el._render();
const own = (n) => $$(".tl .row")[n].querySelectorAll(".seg").length;
check(own(0) === 0 && today(0).length === 2 && own(1) === 1 && today(1).length === 2 && $$(".card.sch").length === 6, "a schedule of HomePower's: on the timeline only where HomePower controls the battery, over the app's");
// ---- the total of the charging planned (#620): as the rows show it, the controlled battery's hold over the app's charging
const tot = () => [...$(".tl .row[data-total]").querySelectorAll(".seg")].map((s) => s.title);
check(tot().join("|") === "00:00–01:00: 4.98 kW of charging in all|01:00–05:00: 2.49 kW of charging in all|05:00–07:30: 4.98 kW of charging in all"
  && $$(".tl .row").at(-1).hasAttribute("data-total"), "a total line under the batteries: the sum of the charging each row shows");
const cap = el.data.devices[1].max_charge_w;
el.data.devices[1].max_charge_w = 1000;
el.data.schedules = [{ id: "Grid", device_ids: ["ctl"], start: "01:00", end: "05:00", mode: "charge", days: [0, 1, 2, 3, 4, 5, 6], enabled: true, priority: 0, power_w: null },
  { id: "Over", device_ids: ["ctl"], start: "02:00", end: "03:00", mode: "charge", days: [0, 1, 2, 3, 4, 5, 6], enabled: true, priority: 5, power_w: 5000 },
  { id: "Sun", device_ids: ["ctl"], start: "03:00", end: "04:00", mode: "charge", source: "solar", days: [0, 1, 2, 3, 4, 5, 6], enabled: true, priority: 9, power_w: 800 },
  { id: "Shared", device_ids: [], start: "20:00", end: "22:00", mode: "charge", days: [0, 1, 2, 3, 4, 5, 6], enabled: true, priority: 0, total_power_w: 1500 }]; el._render();
check(tot().join("|") === "00:00–01:00: 4.98 kW of charging in all|01:00–03:00: 3.49 kW of charging in all|03:00–04:00: 2.49 kW of charging in all|04:00–05:00: 3.49 kW of charging in all|05:00–07:30: 4.98 kW of charging in all|20:00–22:00: 1.00 kW of charging in all",
  "no power set: the battery's most; more than its most: its most; the highest priority wins; solar-only left out; a shared total no more than its one battery can take (#936)");
el.data.devices[1].max_charge_w = cap;
el.data.devices[0].control_enabled = true; el._render();                     // (both batteries take the shared schedule now)
check(tot().at(-1) === "20:00–22:00: 1.50 kW of charging in all", "a total shared across the batteries counted once");
el.data.settings.total_charge_limit_w = 1200; el._render();
check(tot().at(-1) === "20:00–22:00: 1.20 kW of charging in all" && tot()[0].endsWith(": 4.98 kW of charging in all"), "never over the total charge limit; the app's own charging is not HomePower's to limit (#1151)", tot().join("|"));
delete el.data.settings.total_charge_limit_w;
el.data.devices[0].control_enabled = false;
const kept = el.data.schedules; el.data.schedules = [];
set({ ...read, batteries: { [d0.device_id]: { ...plan, week: [{ days: [0, 1, 2, 3, 4, 5, 6], slots: [{ start: "00:00", end: "05:00", mode: "discharge", power_w: 700, soc: null }, { start: "05:00", end: "06:00", mode: "charge", power_w: 300, soc: 90 }] }] } } });
check(tot().join("|") === "05:00–06:00: 300 W of charging in all", "the app's discharging slot adds nothing; its charging slot does");
set({ ...read, batteries: { [d0.device_id]: { ...plan, week: [{ days: [0, 1, 2, 3, 4, 5, 6], slots: [{ start: "05:00", end: "06:00", mode: "charge", power_w: 0, soc: 90 }] }] } } });
check(tot().join("|") === `05:00–06:00: ${d0.max_charge_w >= 1000 ? `${(d0.max_charge_w / 1000).toFixed(2)} kW` : `${d0.max_charge_w} W`} of charging in all` && d0.max_charge_w > 0, "an app charging slot with no limit: the battery's most (#626)");
el.data.schedules = kept; set(read);
const two = { device_ids: ["ctl"], start: "20:00", end: "21:00", mode: "charge", days: [0, 1, 2, 3, 4, 5, 6], enabled: true, priority: 0 }, ap0 = el.live.away;
el.data.schedules = [{ ...two, id: "First", power_w: 500 }, { ...two, id: "Second", power_w: 900 }]; el._render();
check(tot().at(-1) === "20:00–21:00: 500 W of charging in all" && [...$$(".tl .row")[1].querySelectorAll(".seg")].at(-1).title.startsWith("First"), "same priority: the first in the list wins, on top and in the total, as the engine picks it (#703)");
el.data.schedules = [{ ...two, id: "Out", power_w: 500, presence: "away" }, { ...two, id: "In", power_w: 900, presence: "home" }]; el.live = { ...el.live, away: false }; el._render();
const atHome = tot().at(-1); el.live = { ...el.live, away: true }; el._render();
check(atHome === "20:00–21:00: 900 W of charging in all" && tot().at(-1) === "20:00–21:00: 500 W of charging in all" && own(1) === 1, "a schedule for home or away only: shown and counted only while that is so (#703)");
// a card says when it applies and that its power is shared; one the battery cannot do is not drawn, nor what it is in the way of (#953)
const c953 = $$(".card.sch").slice(0, 2).map((c) => c.textContent).join("|");
check(/Away mode only/.test(c953) && /Home only/.test(c953), "a schedule for home or away only says so on its card", c953);
const live953 = el.live;
el.data.schedules = [{ ...two, id: "Low", start: "19:00", end: "22:00", power_w: 600 }, { ...two, id: "Cannot", priority: 5, power_w: 900, total_power_w: 1200 }];
el.live = { ...live953, devices: { ...live953.devices, ctl: { ...(live953.devices || {}).ctl, skips: ["Cannot"] } } }; el._render();
const rows953 = [...$$(".tl .row")[1].querySelectorAll(".seg")].map((s) => s.title.split(":")[0]).join();
check(rows953 === "Low,Low" && tot().slice(-2).join("|") === "19:00–20:00: 600 W of charging in all|21:00–22:00: 600 W of charging in all", "what a battery cannot do leaves a gap, in its row and in the total", rows953 + tot().join("|"));
check(/1\.20 kW shared between its batteries/.test($$(".card.sch").map((c) => c.textContent).join("|")), "a shared power is said as one on the card");
el.live = live953;
el.live = { ...el.live, away: ap0 }; el.data.schedules = [{ ...kept[0], mode: "discharge" }]; el._render();
check(tot().join("|") === "00:00–01:00: 4.98 kW of charging in all|01:00–05:00: 2.49 kW of charging in all|05:00–07:30: 4.98 kW of charging in all", "discharging adds nothing");
el.data.devices = [el.data.devices[0]]; el._render();
check(!$(".tl .row[data-total]"), "one battery: no total line");
el.data.devices = get.devices; el.data.schedules = []; el._render();

// ---- Edit on a slot (#613): where HomePower can save it; the X1's rates (#615)
check(!$('[data-act="anker-edit"]') && !$("[data-rates]"), "no Edit where the schedule can only be changed in the app, and no rate plan where there is none");
const per = (start, end, rate, buy = null, sell = null) => ({ start, end, rate, buy, sell });
const rates = [{ name: "Win <b>", from: 1, to: 12, now: true, groups: [{ days: [0, 1, 2, 3, 4], periods: [per("00:00", "07:00", "super_off_peak", 0.15), per("07:00", "24:00", "peak", 0.28, 0.1)] }, { days: [5, 6], periods: [per("00:00", "24:00", "off_peak")] }] },
  { name: "Other", from: 4, to: 9, now: false, groups: [{ days: [0, 1, 2, 3, 4, 5, 6], periods: [per("00:00", "24:00", "mid_peak")] }] }];
const weekdays = [{ days: [0, 1, 2, 3, 4], slots }];
set({ ...read, batteries: { [d0.device_id]: { ...plan, week: weekdays, rates }, ctl: { ...plan, x1: false, editable: true, key: "ctl", rates: [] } }, others: [{ ...plan, editable: true, key: "#1", week: weekdays }] });
const rc = $("[data-rates]").textContent.replace(/\s+/g, " ");
check($$("[data-rates]").length === 1 && /Win <b> all year/.test(rc) && /Other April – September \(not in use now\)/.test(rc) && /Monday to Friday ?00:00 – 07:00 Super off-peak, buy .?0.15 per kWh ?07:00 – 24:00 Peak, buy .?0.28 per kWh, sell .?0.10 per kWh/.test(rc)
  && /Saturday and Sunday ?00:00 – 24:00 Off-peak ?Other/.test(rc) && /Every day ?00:00 – 24:00 Mid-peak/.test(rc), "the X1's rate plan: seasons, days, types and prices");
check(/not with these/.test(rc), "the rate plan: not used for prices (the default)");
el.data.settings = { ...el.data.settings, anker_rate_prices: true }; el._render();
check(/left blank in Settings are taken from it/.test($("[data-rates]").textContent) && !/not with these/.test($("[data-rates]").textContent), "the rate plan: said to fill blank prices with Settings > Anker app's switch on (#636)");
el.data.settings = { ...el.data.settings, anker_rate_prices: false }; el._render();
const c2 = $$(".card.sch").map((c) => c.textContent.replace(/\s+/g, " "));
check(/rate: Super off-peak, Peak/.test(c2[0]) && /rate: Peak/.test(c2[1]) && !/Super/.test(c2[1]) && !/Off-peak|Mid-peak/.test(c2.join()) && !/rate:/.test(c2[2]), "each slot says the rates it runs in, on its days and in this season");
check(!$$(".card.sch div, .card.sch span").some((e) => /^\s*[·,]/.test(e.textContent)), "a slot whose mode is all there is to say has no stray dot before its rates (#966)");
check($$('[data-act="anker-edit"]:not([data-g])').length === 2 && $$('.card.sch [data-act="anker-edit"]').length === 4 && !$$(".card.sch")[0].querySelector('[data-act="anker-edit"]'), "Edit schedule on each schedule HomePower can save, and Edit on each of its slots; none on the X1's here");
check($('.card.sch [data-act="anker-edit"][data-key="ctl"][data-i="1"]').getAttribute("aria-label") === "Edit the 07:30–24:00 slot", "each slot's Edit says which slot it is");
await click('.card.sch [data-act="anker-edit"][data-key="ctl"][data-i="1"]');
check($("#aw-0-d0").getAttribute("aria-label") === "Mon", "a day's box is named (Mon, not Mo)");
const ring = (id) => $(id).closest(".aw-row").getAttribute("style").match(/outline:(\d)px/)[1];
check(ring("#aw-0-1-start") === "2" && ring("#aw-0-0-start") === "0" &&el.shadowRoot.activeElement === $("#aw-0-1-start") && !!$("#aw-mode"), "a slot's Edit: the whole schedule, that slot picked out");
el._closeModal();
const change = (sel, value) => { const x = $(sel); x.value = value; x.dispatchEvent(new Event("change", { bubbles: true, composed: true })); return new Promise((r) => setTimeout(r, 0)); };
const tick = (id, on) => { $(id).checked = on; };
await click('[data-act="anker-edit"][data-key="ctl"]:not([data-g])');
check($("#aw-mode").value === "custom" && $("#aw-0-0-start").value === "00:00" && $("#aw-0-0-end").value === "07:30" && $("#aw-0-0-power").value === "2490" && $("#aw-0-0-mode").value === "charge"
  && $("#aw-0-1-end").value === "00:00" && $("#aw-0-1-power").disabled && $("#aw-0-0-start").step === "1800" && $$("#aw-0-0-mode option").length === 5 && !$("#aw-0-0-soc")
  && [0, 1, 2, 3, 4, 5, 6].every((d) => $(`#aw-0-d${d}`).checked), "the editor has the schedule as it is: its mode, its slots, its days; 24:00 as 00:00");
$("#aw-0-1-end").value = "17:00";
await click('[data-act="anker-ed-add"][data-g="0"]');
check($$('[data-act="anker-ed-del"]').length === 3 && $("#aw-0-1-end").value === "17:00" && $("#aw-0-2-mode").value === "charge" && $("#aw-0-2-start").value === "17:00", "a slot added, starting where the last ends; what was typed is kept");
check(!$('[data-act="anker-ed-add"][data-g="0"]'), "3 slots, as many as the E5000 Pro takes in a day: no more offered");
$("#aw-0-2-start").value = "17:00"; $("#aw-0-2-end").value = "00:00";
await change("#aw-0-2-mode", "hold");
check($("#aw-0-2-power").disabled && $("#aw-0-2-end").value === "00:00", "a standby slot: no power to set");
await click('[data-act="anker-ed-addgroup"]');
for (const id of ["#aw-1-d5", "#aw-1-d6"]) { $(id).checked = true; $(id).dispatchEvent(new Event("change", { bubbles: true, composed: true })); }   // (they leave the first group by themselves)
await click('[data-act="anker-ed-add"][data-g="1"]');
check($("#aw-1-0-start").value === "00:00" && $$('[data-act="anker-ed-delgroup"]').length === 2 && !$("#aw-0-d5").checked && $("#aw-1-d6").checked, "other days with their own slots");
$("#aw-1-0-end").value = "05:00"; await change("#aw-1-0-mode", "discharge"); $("#aw-1-0-power").value = "600";
await click('[data-act="anker-ed-add"][data-g="1"]');
await click('[data-act="anker-ed-del"][data-g="1"][data-i="1"]');
check($$('[data-act="anker-ed-del"][data-g="1"]').length === 1, "a slot taken away");
$("#aw-mode").value = "self"; refuse = "slots must not overlap";
await click('[data-act="anker-week-save"]');
check($("#m-err").textContent === refuse && !!$("#aw-mode") && !$('[data-act="anker-week-save"]').disabled, "refused: said in the form, which stays open");
refuse = null;
await click('[data-act="anker-week-save"]');
const wk = sent.filter((m) => m.type === "homepower/anker/week").pop();
check(JSON.stringify(wk) === JSON.stringify({ type: "homepower/anker/week", key: "ctl", was: plan.week, week: [
  { days: [0, 1, 2, 3, 4], slots: [{ start: "00:00", end: "07:30", mode: "charge", power_w: 2490, soc: null }, { start: "07:30", end: "17:00", mode: "idle", power_w: 0, soc: null }, { start: "17:00", end: "00:00", mode: "hold", power_w: 0, soc: null }] },
  { days: [5, 6], slots: [{ start: "00:00", end: "05:00", mode: "discharge", power_w: 600, soc: null }] }], mode: "self" }) && !$("#aw-mode"), "sent: the week as it was shown, the new one, and the mode; the form closes");
set({ ...read, others: [{ ...plan, x1: false, editable: true, key: "#1", week: weekdays }] });
await click('[data-act="anker-edit"][data-key="#1"]:not([data-g])');
await click('[data-act="anker-ed-addgroup"]');
await click('[data-act="anker-ed-delgroup"][data-g="1"]');
check($$('[data-act="anker-ed-delgroup"]').length === 0 && $("#aw-0-d0").checked && !$("#aw-0-d5").checked, "a group of days taken away; the one left has no button to take it away");
el._closeModal();
set({ ...read, batteries: { [d0.device_id]: { ...plan, key: d0.device_id, editable: true } }, others: [] });
await click('[data-act="anker-edit"]:not([data-g])');
check(!$("#aw-mode") && $("#aw-0-d0").disabled && !$('[data-act="anker-ed-addgroup"]') && $("#aw-0-0-soc").value === "98" && $("#aw-0-1-soc").disabled && $("#aw-0-0-start").step === "60"
  && $$("#aw-0-0-mode option").length === 3 && /solar is charged on top/.test($(".modal").textContent), "the X1: every day, any minute, charging and self-consumption (and the idle slot it has), and the level it charges to");
$("#aw-0-0-soc").value = "90";
await click('[data-act="anker-week-save"]');
const x1w = sent.filter((m) => m.type === "homepower/anker/week").pop();
check(x1w.week[0].slots[0].soc === 90 && !("mode" in x1w), "the level is sent, and no mode");
set({ ...read, batteries: { [d0.device_id]: { ...plan, key: d0.device_id, editable: true, week: [{ days: [0, 1, 2, 3, 4], slots: [slots[0], { ...slots[1], mode: "discharge", power_w: 500 }] }, { days: [5, 6], slots: [slots[0]] }] } }, others: [] });
await click('[data-act="anker-edit"]:not([data-g])');
check($("#aw-0-1-mode").value === "discharge" && $$("#aw-0-1-mode option").length === 3 && $$('[data-act="anker-ed-delgroup"]').length === 2, "the X1: a slot it can only be given in the app shown as it is, and other days can be taken away");
await click('[data-act="anker-ed-delgroup"][data-g="1"]');
await click('[data-act="anker-week-save"]');
const x1d = sent.filter((m) => m.type === "homepower/anker/week").pop();
check(x1d.week.length === 1 && x1d.week[0].days.length === 7 && x1d.week[0].slots[1].mode === "discharge", "the slots left then run every day; the discharging slot sent as it is (and refused)");
el._closeModal();
el._ankerEdit("nope");
check(!$("#aw-0-0-start"), "a battery gone meanwhile: no form");
set({ ...read, batteries: { [d0.device_id]: { ...plan, key: d0.device_id, editable: true, week: [] } }, others: [] });
await click('[data-act="anker-edit"]:not([data-g])');
check($$('[data-act="anker-ed-del"]').length === 0 && [0, 1, 2, 3, 4, 5, 6].every((d) => $(`#aw-0-d${d}`).checked), "an empty schedule: every day, no slots yet");
await click('[data-act="anker-ed-add"][data-g="0"]');
const first = $("#aw-0-0-start").value; $("#aw-0-0-end").value = "00:00";
await click('[data-act="anker-ed-add"][data-g="0"]');
check(first === "00:00" && $("#aw-0-1-start").value === "", "the first slot starts at 00:00; one added after a slot to the end of the day has its start left to type");
el._closeModal();
set(read);

// ---- the Plan tab
await tab("plan");
check(!$('[data-act^="anker-"]') && !/Schedules set in the Anker app/.test(text()), "the Plan tab: no buttons and no list");
let r0 = rowOf(0), r1 = rowOf(1);
check($$(".tl .row").length === 2, "one row for each battery, not two");
check(r0.segs.length === 2 && !/Mine/.test(r0.html) && !/opacity/.test(r0.html), "only watched: the app's schedule in place of HomePower's, solid");
check(/Idle \(0 W to the home\)/.test(r0.text) && r0.titles[1] === "Anker app: Charge at 2490 W from the grid (plus any solar), up to 98%", "the rest of the day is idle, not Hold; the X1's power is on top of its solar");
check(r1.titles.length === 6 && r1.titles.map((t) => /Mine/.test(t) ? "H" : /Idle/.test(t) ? "i" : "c").join("") === "iHicHc" && r1.titles[3] === "Anker app: Charge at 2490 W, up to 98%", "controlled: HomePower's instructions, the app's schedule between them");
const bar = (s) => [".sg-n", ".sg-p", ".sg-l"].map((c) => (s.querySelector(c) || {}).textContent || "").join("|");
check(bar(r0.segs[1]) === "Charge|2490 W|" && bar(r0.segs[0]) === "||Idle (0 W to the home)" && r1.segs.map(bar).filter((x) => /Mine/.test(x)).join() === "schedule Mine|500 W|,schedule Mine|700 W|", "each bar says the power it is set to");
check(!r0.segs[1].querySelector(".sg-m") && /sg-m/.test(el._segText("Charge", "max 1000 W")), "a longer one needs a wider bar, or it would be cut off part way through the figure");
await tab("plan"); const goals0 = el.data.goals; el.data.goals = [{ id: "ready", device_ids: [], target_soc: 90, by: "07:00", days: [0], enabled: false }]; el._render();
check($$("[data-gtoggle]").length === 1 && $("[data-gtoggle]").getAttribute("aria-label") === "Enable / disable: ready", "every on/off switch says what it is for"); el.data.goals = goals0; el._render();
const words = $$("details").find((x) => x.querySelector("summary").textContent === "In words");
check((words.textContent.match(/set in the Anker app/g) || []).length === 6 && (words.textContent.match(/"Mine"/g) || []).length === 2 && !/nothing is sent/.test(words.textContent), "in words: the same one schedule for each");
el.data.paused = true; el._render();
check(rowOf(1).segs.length === 2 && !/Mine/.test(rowOf(1).html), "HomePower paused: the app's schedule for every battery");
el.data.paused = false; el._render();

// ---- Refresh
await tab("schedules");
answer = { ...read, batteries: { [d0.device_id]: { ...plan, mode: "other", custom: false, week: [], segments: [] } }, others: [] };
$('[data-act="anker-refresh"]').click();
check($('[data-act="anker-refresh"]').disabled && /Reading/.test($('[data-act="anker-refresh"]').textContent), "Refresh: busy while it reads");
await new Promise((r) => setTimeout(r, 30));
check(/in another mode/.test(text()) && /No schedule is set in the app/.test(text()) && !$('[data-act="anker-refresh"]').disabled, "Refresh: what is read now is shown");
await tab("plan"); check(/Mine/.test(rowOf(0).html), "the app in another mode: HomePower's plan"); await tab("schedules");
refuse = "no Anker login is kept";
await click('[data-act="anker-refresh"]');
check(alerted === refuse && !$('[data-act="anker-refresh"]').disabled, "a failed Refresh says why");
refuse = null;

// ---- waiting, nothing found, an error, a refused login
set({ ...read, read_at: null, batteries: {}, others: [] });
check(/Loading/.test(text()) && !/No schedule was found/.test(text()), "not read yet: loading");
set({ ...read, batteries: {}, others: [] });
check(/No schedule was found/.test(text()), "nothing found: said");
set({ ...read, read_at: null, batteries: {}, others: [], error: "no <answer>", auth_failed: true });
check(/no <answer>/.test(text()) && $('[data-act="anker-refresh"]').disabled, "a refused login: said, and Refresh waits for a new one");
check(el._ankerMode("new").label === "new", "a slot of an unknown kind is shown as it came");

set({ ...read, error: "could not reach it" });
check(/could not reach it. Showing what was read/.test(text()) && today(0).length === 2, "a failed read: the last schedules stay, and the page says when they were read");
set({ ...read, read_at: null, batteries: {}, others: [], error: "no <answer>", auth_failed: true });

// ---- removed
await click('[data-act="anker-login"]');
check($("#anker-user").value === "me@example.com" && $("#anker-pass").placeholder === "unchanged" && $("#anker-server").value === "eu", "editing: the password kept unless typed");
globalThis.confirm = w.confirm = () => false;
await click('[data-act="anker-remove"]');
check(!sent.some((m) => m.type === "homepower/anker/remove"), "removal is asked about first");
globalThis.confirm = w.confirm = () => true; answer = offer;
await click('[data-act="anker-remove"]');
check(sent.some((m) => m.type === "homepower/anker/remove") && !$("#anker-user") && /Add your Anker login/.test(text()), "removed: offered again");
process.exit(failures ? 1 : 0);
