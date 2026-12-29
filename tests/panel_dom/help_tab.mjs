// (Also: the setup check's Fix opening the Settings sub-tab that holds its setting, #591.)
// The Help tab: common questions that open to their answers, a search box that hides what does not match (without a
// redraw), each answer's button leading to its tab (and Settings sub-tab), and the "?" links on other tabs (an offline
// battery, the paused banner, Why idle, the fixed-address tip in a form) opening their entry.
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
await import(`${PANEL}?v=h`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => m.type === "homepower/get" ? clone(payload.get) : m.type === "homepower/diagnostics" ? clone(payload.diag) : {} };
await new Promise((r) => setTimeout(r, 200));

let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const R = el.shadowRoot;
const shown = () => [...R.querySelectorAll("[data-faq]")].filter((c) => !c.hidden).map((c) => c.dataset.faq);

// the tab is there, last, and lists every question closed
const tabs = [...R.querySelectorAll("nav [data-tab]")].map((b) => b.dataset.tab);
const hb = R.querySelector('nav [data-tab="help"]');
check(tabs[tabs.length - 1] === "help" && hb.title === "Help" && hb.getAttribute("aria-label") === "Help" && !hb.textContent.trim(), "a Help tab, last: its icon, named Help");
R.querySelector('nav [data-tab="help"]').click(); await new Promise((r) => setTimeout(r, 60));
// what has changed since the last main release (#808): first, each issue's title with a link to it, found by the search too
const real = el._changes;
check(!!real && /^\d+\.\d+/.test(real.since) && Array.isArray(real.items), "the list of changes that ships is read");
el._changes = { since: "0.3.35", items: [[12, "A new <b>thing</b>", "new"], [7, "Something wrong", "fixed"]] };
el._helpOpen = new Set(["changes"]); el._render();
const ch = R.querySelector('[data-faq="changes"]');
check(/since version 0\.3\.35/.test(ch.textContent) && /New and improved[\s\S]*A new <b>thing<\/b> #12[\s\S]*Fixed[\s\S]*Something wrong #7/.test(ch.textContent), "new things and fixes, titles as they were typed");
check([...ch.querySelectorAll("a")].map((a) => a.href).join() === "https://github.com/raymondjstone/HomePower/issues/12,https://github.com/raymondjstone/HomePower/issues/7", "each with its issue's link");
check(el._helpEntries()[0][0] === "changes" && el._helpMatch(...el._helpEntries()[0].slice(2, 4), "something wrong"), "first, and searched");
el._changes = { since: "0.3.36", items: [] };
check(el._helpEntries()[0][0] !== "changes", "nothing changed yet: no such entry");
el._changes = { since: "0.3.35", items: [[7, "Something wrong", "fixed"]] };
check(!/New and improved/.test(el._helpEntries()[0][3]), "no heading without entries under it");
el._changes = real; el._helpOpen = new Set(); el._render();
const all = el._helpEntries().map((e) => e[0]);
check(all.length >= 12 && JSON.stringify(shown()) === JSON.stringify(all), `every question listed (${all.length})`);
check(!R.querySelector(".faq-a") && /Why isn't my battery charging/.test(R.textContent), "questions shown closed");

// opening one shows its answer and its button; opening it again closes it
R.querySelector('[data-act="faq"][data-id="fixed-ip"]').click();
check(/DHCP reservation/.test(R.querySelector('[data-faq="fixed-ip"]').textContent) && R.querySelectorAll(".faq-a").length === 1, "an entry opens to its answer");
check(R.querySelector('[data-act="faq"][data-id="fixed-ip"]').getAttribute("aria-expanded") === "true", "and says it is open");
R.querySelector('[data-act="faq"][data-id="fixed-ip"]').click();
check(!R.querySelector(".faq-a"), "and closes again");

// search: every word must be in the question or answer, case ignored; nothing matching says so; no redraw while typing
const box = R.getElementById("help-q");
box.value = "MODBUS connection"; box.dispatchEvent(new w.Event("input", { bubbles: true }));
check(shown().includes("offline") && shown().includes("other-integration") && !shown().includes("dismiss-fix"), `search finds by words in the answers: ${shown()}`);
check(R.getElementById("help-q") === box && R.getElementById("help-none").hidden, "the box is not redrawn while typing; no 'nothing matches'");
box.value = "zebra crossing"; box.dispatchEvent(new w.Event("input", { bubbles: true }));
check(shown().length === 0 && !R.getElementById("help-none").hidden, "nothing matching: said so");
box.value = "tariff & prices"; box.dispatchEvent(new w.Event("input", { bubbles: true }));
check(shown().includes("tariffs"), `the search reads "&amp;" as the & it shows: ${shown()}`);
box.value = "amp gt"; box.dispatchEvent(new w.Event("input", { bubbles: true }));
check(shown().length === 0, `nor finds the entities' own letters: ${shown()}`);
box.value = "dismiss"; box.dispatchEvent(new w.Event("input", { bubbles: true }));
el._lastHtml = null; el._render();
check(JSON.stringify(shown()) === JSON.stringify(["dismiss-fix"]) && R.getElementById("help-q").value === "dismiss", "a redraw keeps the search and what it hides");
R.getElementById("help-q").value = ""; R.getElementById("help-q").dispatchEvent(new w.Event("input", { bubbles: true }));
check(shown().length === all.length, "clearing the search shows them all");

// each answer's button goes to a tab that exists (and a Settings sub-tab that exists)
for (const [id, , , , go] of el._helpEntries()) {
  if (!go) continue;
  el.tab = "help"; el._helpOpen = new Set([id]); el._render();
  R.querySelector(`[data-faq="${id}"] [data-act="help-go"]`).click(); await new Promise((r) => setTimeout(r, 20));
  const ok = el.tab === go[0] && tabs.includes(go[0]) && (!go[1] || (R.querySelector(`.setpane[data-sub="${go[1]}"]`) && !R.querySelector(`.setpane[data-sub="${go[1]}"]`).hidden));
  check(ok, `${id}: its button opens ${go[0]}${go[1] ? " > " + go[1] : ""}`);
}
// with "Open on the last tab" on, the sub-tab an answer opens is kept, as a click on it would be
el.data = { ...el.data, settings: { ...el.data.settings, remember_tab: true } }; localStorage.removeItem("homepower.settingsSub");
el.tab = "help"; el._helpOpen = new Set(["tariffs"]); el._render();
R.querySelector('[data-faq="tariffs"] [data-act="help-go"]').click(); await new Promise((r) => setTimeout(r, 20));
check(localStorage.getItem("homepower.settingsSub") === "prices", "the sub-tab an answer opens is remembered");
el.data = { ...el.data, settings: { ...el.data.settings, remember_tab: false } };
el.tab = "help"; el._helpOpen = new Set(); el._render();
R.querySelector('#help-none ~ .card [data-act="help-go"]').click(); await new Promise((r) => setTimeout(r, 20));
check(el.tab === "diagnostics", "Not answered here: opens Diagnostics");

// the "?" links: an offline battery, the paused banner, Why idle, and the fixed-address tip in a form
const bid = payload.get.devices[0].device_id;
el.data = { ...clone(payload.get), paused: true };
el.live = { ...clone(el.live || payload.get.live), devices: { ...((el.live || {}).devices || {}), [bid]: { online: false, waiting: false, stale: false } } };
el.tab = "inverters"; el._lastHtml = null; el._render();
const off = R.querySelector('[data-act="help"][data-id="offline"]');
check(!!off && !!R.querySelector('[data-act="help"][data-id="pause"]'), "an offline battery and the paused banner have a ? link");
off.click(); await new Promise((r) => setTimeout(r, 20));
check(el.tab === "help" && JSON.stringify([...el._helpOpen]) === '["offline"]' && /only one Modbus connection/.test(R.querySelector('[data-faq="offline"]').textContent), "the ? opens Help at that entry");
el.data = { ...el.data, paused: false };
check(!el._linkChip({ online: true }).includes('data-act="help"'), "an online battery has no ? link");
el.live = { ...el.live, devices: { ...el.live.devices, [bid]: { online: true, why: "No cheap rate known", last_error: null } } };
el.data = { ...el.data, devices: el.data.devices.map((d) => d.device_id === bid ? { ...d, control_enabled: true } : d) };
el.tab = "overview"; el._lastHtml = null; el._render();
check(!!R.querySelector('[data-act="help"][data-id="not-charging"]'), "Why idle has a ? link to 'not charging'");
el.tab = "inverters"; el._render();
R.querySelector('[data-act="add-battery"]').click(); await new Promise((r) => setTimeout(r, 50));
// in a form the tip's answer opens in place: going to Help would close the form and lose what was typed
R.getElementById("c-host").value = "10.0.0.9";
const more = R.querySelector("#modal details.fixed-ip-more");
check(!!more && !R.querySelector('#modal [data-act="help"]') && /DHCP reservation/.test(more.textContent), "the Add battery form's tip opens its answer in place, no link away");
more.querySelector("summary").click(); await new Promise((r) => setTimeout(r, 20));
check(!!el._modal && R.getElementById("c-host").value === "10.0.0.9", "the form stays open, with what was typed");
el._closeModal();
el._helpShow("fixed-ip");
check(el.tab === "help" && !!R.querySelector('[data-faq="fixed-ip"] .faq-a'), "help at an entry from code");
// Fix on a Settings item opens the sub-tab holding the setting it names, scrolled to it and marked (#591); one naming no
// setting opens Settings as it was; one for another tab goes there
const fixFor = async (setting, target = "settings") => {
  el.tab = "overview"; el._setSub = "grid";
  el.live = { ...el.live, setup: [{ key: "x", ok: false, title: "Something to fix", detail: "", action: "tab", target, setting, dismissed: false }] };
  el._lastHtml = null; el._render();
  el.shadowRoot.querySelector('.chk .btn:not([data-act="setup-dismiss"])').click(); await new Promise((r) => setTimeout(r, 80));
  const pane = el.shadowRoot.querySelector(".setpane:not([hidden])");
  return { tab: el.tab, sub: pane && pane.dataset.sub, flash: !!el.shadowRoot.querySelector(`.card.flash #st-${setting}`) };
};
for (const [k, sub] of [["offpeak_start", "prices"], ["forecast_entity", "solar"], ["ev_protect", "backup"], ["notify_service", "alerts"], ["losses_report", "extras"], ["grid_import_entity", "grid"]]) {
  const r = await fixFor(k);
  check(r.tab === "settings" && r.sub === sub && r.flash, `Fix for ${k}: Settings > ${sub}, marked (${JSON.stringify(r)})`);
}
const none = await fixFor("");
check(none.tab === "settings" && none.sub === "grid", "Fix naming no setting: Settings as it was");
const other = await fixFor("", "inverters");
check(other.tab === "inverters", "Fix for another tab goes there");
el.tab = "overview";
// how control is allowed: by the button on the battery's card, which is there under that name (#963)
{
  const en = (await import(pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "i18n", "en.js")).href)).default;
  const said = ["help.a_monitor_only", "help.a_not_charging"].map((k) => en[k]);
  check(said.every((t) => t.includes(`press <b>${en["batteries.allow_control"]}</b> on`)), "Help names the button that allows control");
}
process.exit(failures ? 1 : 0);
