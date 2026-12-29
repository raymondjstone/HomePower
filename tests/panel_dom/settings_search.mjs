// Settings can be searched (#718): the matches say which sub-tab and section they are in, and choosing one goes there.
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PAYLOAD = process.argv[2] || path.join(HERE, "payload.json");
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(PAYLOAD, "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=1`);
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, connection: { subscribeMessage: () => Promise.resolve(() => {}) }, callWS: async (m) => ({ "homepower/get": payload.get, "homepower/preview": payload.preview })[m.type] || {} };
await new Promise((r) => setTimeout(r, 200));
el.tab = "settings"; el._render(); await el._tabLoad(); await new Promise((r) => setTimeout(r, 50));
const R = el.shadowRoot;
let bad = 0;
const check = (ok, what, got) => { console.log(ok ? `ok   ${what}` : `FAIL ${what}: ${JSON.stringify(got)}`); if (!ok) bad++; };
const scrolled = []; w.HTMLElement.prototype.scrollIntoView = function () { scrolled.push(this); };
const type = (q) => { const i = R.getElementById("set-q"); i.value = q; i.dispatchEvent(new w.Event("input", { bubbles: true, composed: true })); };
const rows = () => [...R.querySelectorAll("#set-found button")].map((b) => ({ k: b.dataset.k, name: b.querySelector("b").textContent, where: b.querySelector(".where").textContent, why: (b.querySelector(".why") || {}).textContent, b }));
const press = (b) => b.dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
const pane = () => [...R.querySelectorAll(".setpane")].filter((p) => !p.hidden).map((p) => p.dataset.sub).join();

check(rows().length === 0 && R.getElementById("set-found").textContent === "", "nothing is listed before a word is typed");
type("  OFFLINE minutes ");
let r = rows();
check(r[0] && r[0].k === "offline_after_min" && r[0].where === "Grid & limits › Limits", "every word, any case; the match says its sub-tab and section", r.slice(0, 3));
R.getElementById("st-offline_after_min").value = "9";                    // typed, not saved
type("export price");
r = rows();
const price = r.find((x) => x.k === "export_price");
check(price && price.where.startsWith("Prices & tariffs › "), "a setting on another sub-tab is found from this one", r.map((x) => x.k));
check(r.findIndex((x) => /export.*price/i.test(x.name)) === 0, "a match by name comes first", r.map((x) => x.name));
press(price.b); await new Promise((x) => setTimeout(x, 20));
check(pane() === "prices" && el._setSub === "prices", "choosing it opens its sub-tab", pane());
check(scrolled.at(-1) && scrolled.at(-1).querySelector("#st-export_price") && R.querySelector(".card.flash #st-export_price") && R.activeElement === R.getElementById("st-export_price"),
  "the setting itself is in view, marked and focused");
check(R.getElementById("st-offline_after_min").value === "9", "what was typed and not saved yet stays");
type("cooldown");
R.getElementById("set-q").dispatchEvent(new w.KeyboardEvent("keydown", { key: "Enter", bubbles: true, composed: true })); await new Promise((x) => setTimeout(x, 20));
check(pane() === "grid" && R.activeElement === R.getElementById("st-cooldown_s"), "Enter goes to the first match", pane());
// a word only in a hint, and in a section made of buttons, stands for its place
type("download setup");
r = rows();
check(r.length === 1 && r[0].k === "" && r[0].where === "System", "a section of buttons is found by what it says", r.map((x) => [x.name, x.where]));
press(r[0].b); await new Promise((x) => setTimeout(x, 20));
check(pane() === "system" && scrolled.at(-1).querySelector('[data-act="do-export"]'), "and choosing it goes to that section", pane());
type("G98");
r = rows();
check(r.some((x) => x.k === "export_limit_w" && /G98/.test(x.why)), "a match in a hint shows the hint", r.map((x) => [x.k, x.why]));
type("zzzz<b>");
check(rows().length === 0 && /No setting matches/.test(R.getElementById("set-found").textContent), "no match says so");
el._lastHtml = null; el._render();
check(R.getElementById("set-q").value === "zzzz<b>" && /No setting matches/.test(R.getElementById("set-found").textContent), "the search stays over a redraw");
type("");
check(R.getElementById("set-found").textContent === "", "an empty box lists nothing");
type("price"); press(R.querySelector('[data-tab="help"]')); await new Promise((x) => setTimeout(x, 50));
press(R.querySelector('[data-tab="settings"]')); await new Promise((x) => setTimeout(x, 50));
check(R.getElementById("set-q").value === "" && rows().length === 0, "the search starts afresh when the tab is opened again");
// every setting of every sub-tab can be found by its own name and reached
let lost = [];
for (const [g, fs_] of Object.entries(el._settingGroups)) for (const f of fs_) {
  if (!R.getElementById(`st-${f.k}`) || !f.label) continue;
  type(f.label);
  const hit = rows().find((x) => x.k === f.k);
  if (!hit) { lost.push(f.k); continue; }
  press(hit.b);
  if (pane() !== g || !R.querySelector(`.card.flash #st-${f.k}`)) lost.push(f.k);
}
check(!lost.length, "every setting is found by its name and reached", lost);
// a field's list of entities is filled when the field is entered, not before (#796), and is there again after a redraw
el._hass.states = Object.fromEntries(["sensor.grid", "sensor.other", "switch.pump", "binary_sensor.car"].map((e) => [e, { state: "1", attributes: { friendly_name: `The ${e}` } }]));
el._lastHtml = null; el._render();
const opts = (id) => [...R.getElementById(id).querySelectorAll("option")].map((o) => o.value).join();
const lists = [...R.querySelectorAll("datalist")];
check(lists.length > 15 && lists.every((d) => d.dataset.dom && !d.childElementCount), "no list of entities is drawn before its field is entered", lists.length);
R.getElementById("st-grid_import_entity").focus();
check(opts("dl-st-grid_import_entity") === "sensor.grid,sensor.other", "entering the field lists the entities of its kind", opts("dl-st-grid_import_entity"));
check(R.querySelectorAll("option[value='sensor.grid']").length === 1, "the other fields' lists stay empty");
el._lastHtml = null; el._render();
check(R.activeElement && R.activeElement.id === "st-grid_import_entity" && opts("dl-st-grid_import_entity") === "sensor.grid,sensor.other", "a redraw keeps the field and its list");
press(R.querySelector('[data-act="add-rule"]')); R.querySelector(".r-ent").focus();
check(opts("dl-rule") === "binary_sensor.car,sensor.grid,sensor.other,switch.pump", "a load rule's list too", opts("dl-rule"));
el.tab = "plan"; el._render(); await el._tabLoad(); R.getElementById("ap-entity").focus();
check(opts("ap-switches").split(",")[0] === "switch.pump", "the appliance form's list too", opts("ap-switches"));

// the README's table has each section, and a server message that names a setting names the section it is in (#957)
el.tab = "settings"; el._lastHtml = null; el._render();
const REPO = path.join(HERE, "..", ".."), readme = fs.readFileSync(path.join(REPO, "README.md"), "utf8");
const cards = [...R.querySelectorAll(".setpane .card[data-sec]")].map((c) => ({ name: c.querySelector("h2").textContent.trim(), keys: [...c.querySelectorAll('[id^="st-"]')].map((x) => x.id.slice(3)) }));
const noRow = cards.filter((c) => !readme.includes(`| ${c.name} |`)).map((c) => c.name);
check(cards.length > 25 && !noRow.length, "the README's settings table has every section", noRow);
const idle = fs.readFileSync(path.join(REPO, "custom_components", "homepower", "core", "idle.py"), "utf8").replace(/"\s*\r?\n\s*"/g, "");
const notes = [...idle.matchAll(/"([^"]*Settings > [^"]*)",\s*"(\w+)"/g)];
const astray = notes.filter(([, text, key]) => { const c = cards.find((x) => x.keys.includes(key)); return !c || !(text.includes(`Settings > ${c.name}`) || c.name.startsWith("Alerts") && text.includes("Settings > Alerts")); }).map((m) => m[2]);
check(notes.length > 10 && !astray.length, "a note's setting is in the section it names", astray);

// how the dull-day reserve stands is said below its own two boxes, not under the backup reserve, and plainly (#969)
{
  const said = () => { el._lastHtml = null; el._render(); const n = [...R.querySelectorAll('.setpane[data-sub="backup"] .card')][0]; return n.textContent.replace(/\s+/g, " "); };
  const was = { data: el.data, live: el.live, tab: el.tab };
  el.tab = "settings";
  el.live = { ...el.live, forecast_reserve: {} };
  el.data = { ...el.data, settings: { ...el.data.settings, forecast_reserve_kwh: 0 } };
  const off = said();
  check(/on those days \(%\) ?Off\./.test(off) && !/found yet/.test(off), "the dull-day reserve is off, said after its boxes", off.slice(0, 500));
  el.data = { ...el.data, settings: { ...el.data.settings, forecast_reserve_kwh: 3 } };
  check(/on those days \(%\) ?No solar forecast found yet\./.test(said()), "on, with no forecast to go by", said().slice(0, 500));
  Object.assign(el, was);
}

process.exit(bad || process.exitCode ? 1 : 0);
