// A panel page left open takes over what was changed elsewhere (another tab, a phone), so its next switch or save does not
// put the old version back (#780). Not while a form is open; what was changed in Settings here and not saved stays.
// usage: node config_follow.mjs [payload.json]
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(process.argv[2] || path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=1`);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const must = (name, ok, extra = "") => { console.log(ok ? "ok  " : "FAIL", name, ok ? "" : extra); if (!ok) failures++; };

const sched = { ...(payload.get.schedules[0] || {}), id: "night", start: "01:00", end: "02:00", enabled: true };
let server = { ...payload.get, config_tag: "one", schedules: [sched], settings: { ...payload.get.settings, warranty: "", bad_data: "" } }, gets = 0, fail = false, push = null;
const saved = [];
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, callWS: async (m) => {
  if (m.type === "homepower/get") { gets++; if (fail) throw new Error("gone"); return JSON.parse(JSON.stringify(server)); }
  if (m.type === "homepower/schedule/save") { saved.push(m.schedule); return { warnings: [] }; }
  return {};
}, connection: { subscribeMessage: (cb) => { push = cb; return Promise.resolve(() => {}); } } };
await wait(200);
const root = el.shadowRoot, field = (id) => root.getElementById("st-" + id);
const live = async (tag) => { push({ ...payload.get.live, config_tag: tag }); await wait(30); };
const change = (tag, patch) => { server = { ...server, config_tag: tag, ...patch }; };

const start = gets;
await live("one"); await live("one");
must("nothing changed: nothing is fetched", gets === start, `${gets - start}`);

// the schedule is edited on another device, then switched off here: the new times are kept
change("two", { schedules: [{ ...sched, start: "03:00", end: "04:30" }] });
await live("two");
must("a change made elsewhere is fetched once", gets === start + 1 && el.data.schedules[0].start === "03:00", `${gets - start}`);
await live("two");
must("...and not again", gets === start + 1);
el.tab = "schedules"; el._render();
const box = root.querySelector('[data-toggle="night"]');
box.checked = false; box.dispatchEvent(new w.Event("change", { bubbles: true, composed: true }));
await wait(30);
must("switching it off here keeps the times set there", saved.length === 1 && saved[0].start === "03:00" && saved[0].enabled === false, JSON.stringify(saved));

// the Schedules tab is open: a schedule changed elsewhere is drawn, not only fetched (#1062)
change("two-b", { schedules: [{ ...sched, start: "04:10", end: "05:20", enabled: false }] });
await live("two-b");
must("the open Schedules tab shows it", root.textContent.includes("04:10 – 05:20") && !root.querySelector('[data-toggle="night"]').checked);

// the switches at the top follow what was switched elsewhere (#1088)
for (const [flag, on, off] of [["safe", "Leave safe mode", "Safe mode"], ["paused", "Resume control", "Pause control"], ["backup", "Backup: ON", "Backup mode"], ["away", "Away: ON", "Away mode"]]) {
  const said = () => [...root.querySelectorAll("header button")].map((b) => b.textContent);
  push({ ...payload.get.live, config_tag: "two-b", [flag]: true }); await wait(30);
  must(`${flag} on elsewhere shows here`, said().includes(on) && !said().includes(off), said().join(" | "));
  push({ ...payload.get.live, config_tag: "two-b", [flag]: false }); await wait(30);
  must(`...and off`, said().includes(off) && !said().includes(on), said().join(" | "));
}

// a form is open: it waits, and the update after it closes brings the change
const before = gets;
change("three", { schedules: [{ ...sched, start: "05:00", end: "06:00" }] });
el._openModal('<div class="overlay"><div class="modal"><input id="typed" value="half written"></div></div>');
await live("three");
must("not while a form is open", gets === before && root.getElementById("typed").value === "half written");
el._closeModal(); await live("three");
must("...but once it is closed", el.data.schedules[0].start === "05:00");
// a form opened while it is being fetched: left for the next update
change("four", {});
push({ ...payload.get.live, config_tag: "four" }); el._modal = true; await wait(30);
must("a form opened meanwhile: not taken over yet", el.data.config_tag === "three", el.data.config_tag);
el._modal = null;
// Home Assistant not answering: the page stays as it is, and tries again
fail = true; await live("four");
must("no answer: the page stays", el.data.config_tag === "three" && !el._loadError);
fail = false; await live("four");
must("...and the next update brings it", el.data.config_tag === "four");

// Settings: a field changed here and not saved stays, the others show what was set elsewhere
el.tab = "settings"; await el._tabLoad(); el._render();
const typed = field("warranty"); typed.value = "mine"; typed.dispatchEvent(new w.Event("input", { bubbles: true, composed: true }));
change("five", { settings: { ...server.settings, warranty: "theirs", bad_data: "theirs too" } });
await live("five");
must("a setting typed here and not saved stays", field("warranty").value === "mine", field("warranty").value);
must("the settings not touched here show the new values", field("bad_data").value === "theirs too", field("bad_data").value);
const pane = field("warranty").closest(".setpane").dataset.sub;
const btn = [...root.querySelectorAll('[data-act="save-settings"]')].find((b) => b.dataset.id === pane) || root.querySelector('[data-act="save-settings"]');
btn.dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(50);
must("once saved it follows changes again", !el._touched.has("st-warranty"), [...el._touched].join());
el._touched.add("st-bad_data");
root.querySelector('[data-tab="overview"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(30);
must("leaving the tab forgets what was typed", el._touched.size === 0);

// a slow load that fails, or answers, after another tab or day was picked (#1069)
{
  const was = el._hass, wsWas = was.callWS, late = [];
  el._hass = { ...was, callWS: (m) => (/^homepower\/(preview|solar_forecast)$/.test(m.type) ? new Promise((res, rej) => late.push({ m, res, rej })) : wsWas(m)) };
  const tab = async (t) => { root.querySelector(`[data-tab="${t}"]`).dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(40); };
  await tab("plan"); await tab("insights");
  late.splice(late.findIndex((x) => x.m.type === "homepower/preview"), 1)[0].rej(new Error("no plan")); await wait(20);
  must("one tab's error is not shown on another", !el._tabError && !root.textContent.includes("no plan"), el._tabError);
  await tab("plan"); late.pop().rej(new Error("no plan")); await wait(20);
  must("a tab's own error is", el._tabError === "no plan" && root.textContent.includes("no plan"));
  late.length = 0; el.tab = "insights";
  el._solarDay = "2026-12-01"; el._tabLoad(); await wait(40); el._solarDay = "2026-12-02"; el._tabLoad(); await wait(40);
  late.find((x) => x.m.day === "2026-12-02").res({ which: 2 }); await wait(20); late.find((x) => x.m.day === "2026-12-01").res({ which: 1 }); await wait(20);
  must("the day picked last is the one shown", (el._solarCmp || {}).which === 2, JSON.stringify(el._solarCmp));
  el._solarCmp = null; el._solarDay = null; el._hass = was;
}

console.log(failures ? `FAILED: ${failures}` : "OK: a page left open follows the configuration");
process.exit(failures ? 1 : process.exitCode || 0);
