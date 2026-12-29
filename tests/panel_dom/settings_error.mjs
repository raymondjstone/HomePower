// A refused Settings save names the field by its label, not by its internal key.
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
el.hass = { states: {}, connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => { if (m.type === "homepower/get") return payload.get;
    if (m.type === "homepower/settings/save") throw new Error("offline_after_min must be 1-1440 minutes"); return {}; } };
await new Promise((r) => setTimeout(r, 200));
el.tab = "settings"; el._render(); await el._tabLoad(); await new Promise((r) => setTimeout(r, 50));
el.shadowRoot.querySelector('[data-act="save-settings"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
await new Promise((r) => setTimeout(r, 100));
const shown = el.shadowRoot.getElementById("g-msg-grid").textContent;
const ok = shown.startsWith('"Show a battery offline after (minutes)" must be 1-1440') && !shown.includes("offline_after_min");
console.log(ok ? "ok   a refused save names the field by its label" : "FAIL message: " + shown);
// Home Assistant away: its client answers with the whole reply, or a bare number, not an Error (#1093)
{ const was = el._hass.callWS; const got = [];
  for (const bad of [{ type: "result", success: false, error: { code: 3, message: "Connection lost" } }, 3]) {
    el._hass.callWS = () => Promise.reject(bad); await el._call({ type: "x" }, (m) => got.push(m)); }
  el._hass.callWS = was; const okc = got.length === 2 && got.every((m) => m.startsWith("The connection to Home Assistant is lost"));
  console.log(okc ? "ok   a lost connection is said in words" : "FAIL lost connection: " + got.join(" | ")); if (!okc) process.exitCode = 1; }
el._hass.config = { time_zone: "America/Los_Angeles" };
const day = el._today();
const ok2 = /^\d{4}-\d\d-\d\d$/.test(day);
console.log(ok2 ? "ok   file names use the home's date (" + day + ")" : "FAIL date for file names: " + day);
// Settings > Pushover: a saved sound is offered once, whether it is a built-in one or one loaded from Pushover
const soundOpts = () => [...el.shadowRoot.querySelectorAll("#st-pushover_sound option")].map((o) => o.value);
el.data.settings.pushover_sound = "bike"; el.live.pushover_sounds = ["pushover", "bike", "siren"]; el._poSounds = null; el._render();
const once1 = soundOpts().filter((v) => v === "bike").length === 1;
el._poSounds = { pushover: "Pushover", mine: "My own" }; el._render();
const once2 = soundOpts().filter((v) => v === "bike").length === 1 && soundOpts().includes("mine");
el.data.settings.pushover_sound = "mine"; el._render();
const once3 = soundOpts().filter((v) => v === "mine").length === 1;
const ok3 = once1 && once2 && once3;
console.log(ok3 ? "ok   a saved Pushover sound is offered once" : `FAIL Pushover sounds offered: ${once1} ${once2} ${once3} ${soundOpts()}`);
// Settings in sub-tabs (one shown at a time), each with its own Save that sends only its own settings, and what was typed in
// another sub-tab kept: switching does not redraw, and a save's redraw keeps it (the load rules' rows included)
const R = el.shadowRoot, clickEl = (x) => x.dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
const saves = [];
el.hass = { ...el._hass, callWS: async (m) => { if (m.type === "homepower/get") return payload.get; if (m.type === "homepower/settings/save") saves.push(m.settings); return {}; } };
el._setSub = null; el._render();
const panes = [...R.querySelectorAll(".setpane")], shownPanes = panes.filter((p) => !p.hidden);
const ok4 = panes.length === 7 && shownPanes.length === 1 && shownPanes[0].dataset.sub === "grid" && R.querySelectorAll('[data-act="save-settings"]').length === 7
  && panes.every((p) => p.querySelector(".card"));
R.getElementById("st-export_price").value = "0.15";                     // typed on Prices, not saved
clickEl(R.querySelector('[data-act="settings-sub"][data-id="backup"]'));
const onBackup = !R.querySelector('.setpane[data-sub="backup"]').hidden && R.querySelector('.setpane[data-sub="grid"]').hidden && el._setSub === "backup";
clickEl(R.querySelector('[data-act="add-rule"]'));
R.querySelector("#st-load_rules .rule:last-child .r-ent").value = "sensor.ev_power";   // a rule added, not saved
clickEl(R.querySelector('[data-act="settings-sub"][data-id="grid"]'));
R.getElementById("st-offline_after_min").value = "7";
clickEl(R.querySelector('[data-act="save-settings"][data-id="grid"]'));
await new Promise((r) => setTimeout(r, 150));
const sent = saves[0] || {};
// a number the browser cannot read: nothing is saved and the box is pointed at (#812); one on another sub-tab does not matter
const unreadable = (x, bad) => { Object.defineProperty(x, "validity", { value: { badInput: bad }, configurable: true }); x.reportValidity = () => { x.told = true; return false; }; };
const box = R.getElementById("st-offline_after_min"), other = R.querySelector('.setpane[data-sub="prices"] input[type="number"]') || R.getElementById("st-export_price");
const before = saves.length, save = () => clickEl(R.querySelector('[data-act="save-settings"][data-id="grid"]'));
unreadable(box, true); save(); await new Promise((r) => setTimeout(r, 50));
const held = saves.length === before && box.told === true;
unreadable(box, false); if (!box.closest(".setpane").contains(other)) unreadable(other, true);
save(); await new Promise((r) => setTimeout(r, 100));
const ok812 = held && saves.length === before + 1;
console.log(ok812 ? "ok   a number the browser cannot read is not saved as empty" : `FAIL unreadable number: ${held} ${saves.length - before}`);
if (!ok812) process.exitCode = 1;
saves.length = before; unreadable(other, false);
const ok5 = saves.length === 1 && sent.offline_after_min === "7" && "grid_order" in sent && !("export_price" in sent) && !("load_rules" in sent);
const kept = R.getElementById("st-export_price").value === "0.15" && [...R.querySelectorAll("#st-load_rules .r-ent")].some((x) => x.value === "sensor.ev_power")
  && !R.querySelector('.setpane[data-sub="grid"]').hidden && R.getElementById("g-msg-grid").textContent !== ""
  && R.getElementById("st-offline_after_min").value === String(payload.get.settings.offline_after_min ?? "");     // (the saved sub-tab shows what was stored)
const all = el._collectSettings();
const ok6 = "export_price" in all && "load_rules" in all && "offline_after_min" in all
  && Object.values(el._settingGroups).reduce((n, fs) => n + fs.length, 0) === el._settingKeys.length;
el.tab = "overview"; el._setSub = "grid"; el._render();
const go = document.createElement("button"); go.dataset.act = "goto-tariff";
await el._click({ target: go });
const ok7 = el.tab === "settings" && !R.querySelector('.setpane[data-sub="prices"]').hidden;
console.log(ok7 ? "ok   'Set my tariff' opens Settings on its Prices sub-tab" : "FAIL goto-tariff: " + el.tab + " " + el._setSub);
// a load rule added with no entity yet, and typing anywhere, survive another sub-tab's save, the Pushover sounds and a backup
el.hass = { ...el._hass, callWS: async (m) => {
  if (m.type === "homepower/get") return payload.get; if (m.type === "homepower/settings/save") saves.push(m.settings);
  if (m.type === "homepower/pushover/sounds") return { sounds: { a: "A" } }; if (m.type === "homepower/backups/now") return { backups: [] }; return {}; } };
el._render();
clickEl(R.querySelector('[data-act="add-rule"]'));
const nRules = R.querySelectorAll("#st-load_rules .rule").length;
R.querySelector("#st-load_rules .rule:last-child .r-above").value = "1500";            // a threshold typed before the entity
R.getElementById("st-export_price").value = "0.21";
clickEl(R.querySelector('[data-act="save-settings"][data-id="solar"]'));
await new Promise((r) => setTimeout(r, 150));
const blankKept = R.querySelectorAll("#st-load_rules .rule").length === nRules && R.querySelector("#st-load_rules .rule:last-child .r-above").value === "1500";
console.log(blankKept ? "ok   a load rule with no entity yet stays after another sub-tab's save" : "FAIL blank load rule lost: " + R.querySelectorAll("#st-load_rules .rule").length + "/" + nRules);
let redrawKeeps = true;
for (const act of ["pushover-sounds", "backup-now"]) {
  R.getElementById("st-export_price").value = "0.3" + act.length;
  const b = document.createElement("button"); b.dataset.act = act;
  await el._click({ target: b });
  if (R.getElementById("st-export_price").value !== "0.3" + act.length || R.querySelectorAll("#st-load_rules .rule").length !== nRules) { redrawKeeps = false; console.log("FAIL lost after " + act); }
}
if (redrawKeeps) console.log("ok   Pushover sounds and Back up now keep what was typed");
// every sub-tab saves on its own without an error, each sending only its own settings
saves.length = 0; let eachOk = true;
for (const g of Object.keys(el._settingGroups)) {
  clickEl(R.querySelector('[data-act="settings-sub"][data-id="' + g + '"]'));
  clickEl(R.querySelector('[data-act="save-settings"][data-id="' + g + '"]'));
  await new Promise((r) => setTimeout(r, 120));
  const got = saves[saves.length - 1] || {}, mine = new Set(el._settingGroups[g].map((f) => f.k));
  if (!Object.keys(got).length || Object.keys(got).some((k) => !mine.has(k)) || R.getElementById("g-msg-" + g).textContent !== "Saved.") { eachOk = false; console.log("FAIL saving " + g + ": " + JSON.stringify(got).slice(0, 120) + " / " + R.getElementById("g-msg-" + g).textContent); }
}
if (eachOk) console.log("ok   every sub-tab saves on its own");
console.log(ok4 ? "ok   settings in 7 sub-tabs, one shown, each with its own Save" : "FAIL sub-tabs: " + panes.map((p) => p.dataset.sub + (p.hidden ? "" : "*")));
console.log(onBackup ? "ok   a sub-tab is shown without a redraw" : "FAIL switching sub-tabs");
console.log(ok5 ? "ok   a sub-tab's Save sends only its own settings" : "FAIL saved: " + JSON.stringify(saves));
console.log(kept ? "ok   what is typed in the other sub-tabs stays after a save (a new load rule too)" : "FAIL typed values lost after a save");
console.log(ok6 ? "ok   every setting is in exactly one sub-tab" : "FAIL settings missing from the sub-tabs");
// the daily backups are listed by their day, day first (the file names stay year first)
el._backups = [{ name: "homepower-2026-12-15.json", size: 1000 }]; el._lastHtml = null; el._render();
const bkText = el.shadowRoot.textContent;
el._backups = undefined; el._lastHtml = null; el._render();
const bkWait = !el.shadowRoot.textContent.includes("None yet");
el._backups = []; el._lastHtml = null; el._render();
console.log(bkWait && el.shadowRoot.textContent.includes("None yet: one is written at each start and once a day") ? "ok   no backups is only said once the list is in (#870)" : "FAIL backups: none yet said too early, or not at all");
const bkOk = bkText.includes("15-12-2026") && !bkText.includes("2026-12-15");
console.log(bkOk ? "ok   backups listed day first" : "FAIL backups list: " + bkText.slice(bkText.indexOf("2026") - 20, bkText.indexOf("2026") + 20));
// prices left blank, filled from the meter's price history (#612): said under the standard rate; not once both are typed
const bandHint = (peak, off) => { el.data.settings.price_peak = peak; el.data.settings.price_offpeak = off; el.live.currency = "£";
  el.live.band_prices = { peak: 0.2886, offpeak: 0.1358 }; el._lastHtml = null; el._render(); return el.shadowRoot.textContent; };
const bandOk = bandHint(null, null).includes("£0.2886 standard and £0.1358 cheap are used")
  && bandHint(null, 9).includes("The standard rate, left blank: £0.2886 is used") && !bandHint(null, 9).includes("£0.1358")
  && bandHint(30, null).includes("The cheap rate, left blank: £0.1358 is used") && !bandHint(30, null).includes("£0.2886")      // (only the blank one, #628)
  && !/is used, from your meter|are used, from your meter/.test(bandHint(30, 9));
el.live.band_prices = null; bandHint(null, null);
console.log(bandOk ? "ok   blank prices say they come from the meter's price history" : "FAIL band prices hint");
// after a restore, the settings left out are named by their labels too (#1102)
{ let said = ""; const was = globalThis.alert; globalThis.alert = w.alert = (m) => { said = m; };
  el._restored({ added: { devices: 1 }, skipped: ["battery my_house: no", "settings: load_rules for sensor.ev left out (not in this Home Assistant)", "settings: offline_after_min must be 1-1440 minutes"] });
  globalThis.alert = was;
  const okr = said.includes("battery my_house: no") && !said.includes("load_rules") && said.includes('"Show a battery offline after (minutes)" must be') && said.includes("sensor.ev");
  console.log(okr ? "ok   a restore names the settings it left out by their labels" : "FAIL restore message: " + said); if (!okr) process.exitCode = 1; }
process.exit(!process.exitCode && ok && ok2 && ok3 && ok4 && onBackup && ok5 && kept && ok6 && ok7 && blankKept && redrawKeeps && eachOk && bkOk && bandOk ? 0 : 1);
