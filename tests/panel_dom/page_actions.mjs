// The page's own actions, pressed as a user presses them and against a server that accepts, refuses or has moved on: schedules,
// goals, scenes, batteries, sockets and meters saved, switched and deleted, backups, the register watch (#1265-#1286, #1271).
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(process.argv[2] || path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event", "Node"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
URL.createObjectURL = () => "blob:x"; URL.revokeObjectURL = () => {};
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
const said = [], asked = []; let answer = true;
globalThis.alert = (m) => said.push(String(m)); globalThis.confirm = (m) => { asked.push(String(m)); return answer; }; globalThis.prompt = () => "My register";
await import(`${PANEL}?v=1`);
const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
const must = (what, ok, got = "") => { console.log(`${ok ? "ok  " : "FAIL"} ${what}${ok ? "" : ": " + got}`); if (!ok) process.exitCode = 1; };
const copy = (x) => JSON.parse(JSON.stringify(x));

// the server: what is saved now, what it was sent, and what it refuses
const base = copy(payload.get), dev = base.devices[0], id = dev.device_id;
const sched = { id: "Night", device_ids: [], all_day: false, condition_entity: null, start: "23:30", end: "05:30", mode: "charge", power_w: 3000, target_soc: 80, reserve_soc: null, days: [0, 1, 2, 3, 4, 5, 6],
  priority: 0, season_start: null, season_end: null, on_date: null, enabled: true, presence: "any", total_power_w: null, source: "grid" };
const goal = { id: "Full by 7", device_ids: [], target_soc: 90, by: "07:00", days: [0, 1, 2, 3, 4, 5, 6], use_forecast: false, auto_target: false, max_power_w: null, enabled: true, source: "grid" };
const scene = { name: "Party", backup: false, away: false, paused: false, settings: { peak_shaving: true, import_limit_w: 6000 } };
Object.assign(base, { schedules: [sched], goals: [goal], scenes: [scene], sockets: [{ socket_id: "k_che", name: "Küche", entity: "sensor.k", group: "", icon: "", parent: "", invert: false, feeds_battery: false }], meter_circuits: [] });
let saved = base, sent = [], refuse = () => false, down = false, failing = "";      // (down: what is saved now cannot be read)
const answers = { "homepower/preview": payload.preview || { segments: {}, conflicts: [], plan: [] }, "homepower/diagnostics": { devices: { [id]: { name: dev.name, driver: "anker_modbus", online: true, connection: {} } }, events: [], decisions: [] },
  "homepower/backups": { backups: [] }, "homepower/device/registers": { values: { 10000: 1 }, names: { 10000: ["Status", "RO", ""] } } };
const callWS = async (m) => {
  await null;
  if (m.type === "homepower/get") { if (down) throw new Error("gone"); return copy(saved); }
  sent.push(copy(m));
  if (failing) throw new Error(failing);
  if (refuse(m)) throw new Error("not now");
  return copy(answers[m.type] ?? {});
};
const states = { "sensor.g": { state: "40", attributes: { unit_of_measurement: "W" } }, "select.m": { state: "Off ", attributes: { options: ["General mode ", "Eco  charge", "Eco discharge", "Off "] } } };
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states, callWS, callService: async (...a) => { sent.push(a); }, connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
await wait(200);
const root = el.shadowRoot, $ = (q) => root.querySelector(q), byId = (x) => root.getElementById(x);
const press = async (x) => { (typeof x === "string" ? $(x) : x).dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(); };
const set = (x, v) => { const e = byId(x); if (e.type === "checkbox") e.checked = v; else e.value = v; e.dispatchEvent(new w.Event("input", { bubbles: true, composed: true })); e.dispatchEvent(new w.Event("change", { bubbles: true, composed: true })); };
const go = async (tab) => { if (el._modal) el._closeModal(); el.tab = tab; el._lastHtml = null; el._render(); await el._tabLoad(); await wait(); };
const last = (type) => sent.filter((m) => m.type === type).pop();
const reset = async () => { saved = copy(base); sent = []; said.length = asked.length = 0; answer = true; refuse = () => false; if (el._modal) el._closeModal(); await el._reload(); };
const edit = async (act, key) => { await press([...root.querySelectorAll(`[data-act="${act}"]`)].find((b) => b.dataset.id === key)); };

// ---- a switch that is refused goes back to what is saved (#1265)
for (const [tab, q, type] of [["schedules", "[data-toggle]", "homepower/schedule/save"], ["plan", "[data-gtoggle]", "homepower/goal/save"]]) {
  await reset(); await go(tab); refuse = (m) => m.type === type;
  $(q).checked = false; $(q).dispatchEvent(new w.Event("change", { bubbles: true, composed: true })); await wait(60);
  must(`${tab}: a refused switch goes back`, $(q).checked === true && said.length === 1, `${$(q).checked} ${said}`);
  refuse = () => false; $(q).checked = false; $(q).dispatchEvent(new w.Event("change", { bubbles: true, composed: true })); await wait(60);
  const got = last(type); must(`${tab}: an accepted one is sent`, (got.schedule || got.goal).enabled === false);
}

// ---- a page whose reload failed once shows itself again when the server answers
await reset(); await go("schedules");
{ const was = el._hass; el._hass = { ...was, callWS: async () => { throw new Error("Connection lost"); } }; await el._reload();
  must("a failed reload says so", /Connection lost/.test(byId("app").textContent));
  el._hass = was; el._lastTry = 0; el._tick(false); await wait();
  must("and the page comes back by itself", !!$("[data-toggle]"), byId("app").textContent.slice(-200)); }

// ---- hiding a setup hint that is refused says why (#1267)
await reset(); await go("overview");
{ const b = document.createElement("button"); b.dataset.act = "setup-dismiss"; b.dataset.id = "x"; byId("app").appendChild(b);
  refuse = () => true; await press(b); must("a refused setup hint says why", said.join() === "not now", said.join());
  refuse = () => false; el.live.setup = [{ key: "x", text: "t" }]; await press(b); must("an accepted one is hidden", el.live.setup[0].dismissed === true && last("homepower/setup/dismiss").dismissed); }

// ---- forms: saved unchanged, and changed elsewhere meanwhile (#1275, #1285)
await reset(); await go("schedules"); await edit("edit-schedule", "Night"); set("s-prio", "5"); await press('[data-act="save-schedule"]');
must("a schedule's change is saved", last("homepower/schedule/save").schedule.priority === 5 && !asked.length && !el._modal, JSON.stringify(asked));
for (const [yes, what] of [[false, "not saved when the answer is no"], [true, "saved when it is yes"]]) {
  await reset(); await go("schedules"); await edit("edit-schedule", "Night");
  Object.assign(saved.schedules[0], { start: "00:30", target_soc: 60, enabled: false }); answer = yes;
  set("s-prio", "5"); await press('[data-act="save-schedule"]');
  const got = last("homepower/schedule/save");
  must(`a schedule changed elsewhere is asked about, ${what}`, asked.length === 1 && /changed somewhere else/.test(asked[0]) && (yes ? got && got.schedule.enabled === false && got.schedule.start === "23:30" : !got && el._modal && /Not saved/.test(byId("m-err").textContent)), JSON.stringify([asked, got]));
}
await reset(); await go("schedules"); await edit("edit-schedule", "Night"); saved.schedules[0].enabled = false; await press('[data-act="save-schedule"]');
must("only switched off elsewhere: it stays off, nothing asked", !asked.length && last("homepower/schedule/save").schedule.enabled === false);
await reset(); await go("schedules"); await edit("edit-schedule", "Night"); saved.schedules = []; await press('[data-act="save-schedule"]');
must("one removed elsewhere is asked about", /removed or renamed/.test(asked[0]) && last("homepower/schedule/save").schedule.enabled === true, asked.join());
await reset(); await go("plan"); await edit("edit-goal", "Full by 7"); saved.goals[0].target_soc = 70; answer = false; await press('[data-act="save-goal"]');
must("a goal changed elsewhere is asked about", asked.length === 1 && !last("homepower/goal/save"));
answer = true; await press('[data-act="save-goal"]'); must("and saved when wanted", +last("homepower/goal/save").goal.target_soc === 90 && !el._modal, JSON.stringify([last("homepower/goal/save"), el._modal, said]));
await reset(); await go("plan"); await edit("edit-goal", "Full by 7"); saved.goals[0].enabled = false; await press('[data-act="save-goal"]');
must("a goal switched off elsewhere stays off, nothing asked", !asked.length && last("homepower/goal/save").goal.enabled === false);
await reset(); await go("plan"); await edit("edit-goal", "Full by 7"); await press('[data-act="save-goal"]'); must("and one that is on stays on", last("homepower/goal/save").goal.enabled === true);
await reset(); await go("schedules"); await edit("edit-schedule", "Night"); down = true; await press('[data-act="save-schedule"]'); down = false;
must("what is saved now cannot be read: nothing asked, the save itself decides", !asked.length && !!last("homepower/schedule/save"), asked.join());
await reset(); await go("schedules"); await edit("edit-schedule", "Night"); saved.schedules[0].target_soc = 60;
{ const b = $('[data-act="save-schedule"]'); press(b); press(b); await wait(60); } must("Save pressed twice: asked and saved once", asked.length === 1 && sent.filter((m) => m.type === "homepower/schedule/save").length === 1, JSON.stringify([asked, sent.map((m) => m.type)]));
await reset(); await go("inverters"); await edit("edit-battery", id); saved.devices[0].connection = { ...saved.devices[0].connection, serial: "LEARNED", mac: "aa" }; await press('[data-act="save-battery"]');
must("a serial number HomePower learned meanwhile is not a change", !asked.length && !!last("homepower/device/save"), asked.join());
await reset(); await go("overview"); await edit("edit-scene", "Party"); must("a scene shows its peak shaving", byId("sc-peak_shaving").value === "1");
await press('[data-act="save-scene"]'); must("a scene saved unchanged keeps all of it", JSON.stringify(last("homepower/scene/save").scene.settings) === JSON.stringify({ import_limit_w: 6000, peak_shaving: true }), JSON.stringify(last("homepower/scene/save")));
for (const [v, want] of [["0", '{"peak_shaving":false}'], ["", "{}"]]) { await edit("edit-scene", "Party"); set("sc-import_limit_w", ""); set("sc-peak_shaving", v); await press('[data-act="save-scene"]');
  must(`its peak shaving "${v}"`, JSON.stringify(last("homepower/scene/save").scene.settings) === want, JSON.stringify(last("homepower/scene/save").scene.settings)); }
await edit("edit-scene", "Party"); { const was = failing; failing = "import_limit_w cannot be negative"; await press('[data-act="save-scene"]'); failing = was; }
must("a scene's refused limit is named as its box is (#1291)", /^"House import limit.*" cannot be negative$/.test(byId("m-err").textContent), byId("m-err").textContent); el._closeModal(); asked.length = 0;
await edit("edit-scene", "Party"); saved.scenes[0].away = true; answer = false; await press('[data-act="save-scene"]'); must("a scene changed elsewhere is asked about", asked.length === 1 && el._modal);

// ---- names already used, and new names that make the same id (#1286)
await reset(); await go("schedules"); await press('[data-act="add-schedule"]:not([data-tpl])'); await press('[data-act="save-schedule"]'); must("a schedule needs a name", !!byId("m-err").textContent);
set("s-name", "Night"); await press('[data-act="save-schedule"]'); must("a schedule's name is used once", /already/.test(byId("m-err").textContent) && !last("homepower/schedule/save"));
await go("plan"); await press('[data-act="add-goal"]'); await press('[data-act="save-goal"]'); must("a goal needs a name", !!byId("m-err").textContent);
set("gl-name", "Full by 7"); await press('[data-act="save-goal"]'); must("a goal's name is used once", /already/.test(byId("m-err").textContent));
set("gl-name", "Other"); answers["homepower/goal/save"] = { warnings: ["mind"] }; await press('[data-act="save-goal"]'); must("a new goal is saved, its note told", last("homepower/goal/save").new === true && /mind/.test(said.join()), said.join()); delete answers["homepower/goal/save"];
await go("overview"); await press('[data-act="add-scene"]'); await press('[data-act="save-scene"]'); must("a scene needs a name", !!byId("m-err").textContent);
set("sc-name", "Party"); await press('[data-act="save-scene"]'); must("a scene's name is used once", /already/.test(byId("m-err").textContent));
await go("sockets");
const socket = async (name) => { sent = []; el._socketModal({ name, entity: "sensor.g" }, true); await press('[data-act="save-socket"]'); const m = last("homepower/socket/save"); return m ? m.socket.socket_id : byId("m-err").textContent; };
must("a socket called like another but for its accent is added", await socket("Köche") === "k_che_2", await socket("Köche"));
must("the same name is still refused", /already/.test(await socket(" küche ")));
el._closeModal(); saved.sockets[0].group = "Hall"; await el._reload(); await edit("edit-socket", "k_che"); saved.sockets[0].group = "Loft"; asked.length = 0; answer = false; sent = []; await press('[data-act="save-socket"]');
must("a socket changed elsewhere is asked about", asked.length === 1 && !last("homepower/socket/save"), JSON.stringify(sent));
await reset();
const meters = (saved.meters = [{ meter_id: "z_hler", name: "Zähler", kind: "entities", channels: [{ entity: "sensor.g", role: "grid", label: "Grid", invert: false }], connection: {} }]); base.meters = copy(meters); await el._reload(); await go("meters");
el._meterModal({ kind: "entities", name: "Zöhler", channels: [], connection: {} }, true, false); await wait(); await press('[data-act="save-meter"]');
must("a meter too", last("homepower/meter/save").meter.meter_id === "z_hler_2", JSON.stringify(last("homepower/meter/save")));
el._meterModal({ kind: "entities", name: "Zähler", channels: [], connection: {} }, true, false); await wait(); await press('[data-act="save-meter"]'); must("its own name only once", /already/.test(byId("m-err").textContent));
el._closeModal(); await edit("edit-meter", "z_hler"); saved.meters[0].name = "Elsewhere"; asked.length = 0; answer = false; await press('[data-act="save-meter"]'); must("a meter changed elsewhere is asked about", asked.length === 1 && !!el._modal);
sent = []; answer = true; await press('[data-act="save-meter"]'); must("and saved when wanted", last("homepower/meter/save").meter.meter_id === "z_hler" && !el._modal);
await reset(); await go("inverters");
const battery = async (name) => { sent = []; el._batteryModal({ ...copy(dev), name, device_id: undefined }, true); await wait(); await press('[data-act="save-battery"]'); const m = last("homepower/device/save"); return m ? m.device.device_id : byId("m-err").textContent; };
base.devices[0] = saved.devices[0] = { ...dev, name: "Büro", device_id: "b_ro" }; await el._reload();
must("a battery too", await battery("Bäro") === "b_ro_2", await battery("Bäro")); must("its own name only once there as well", /already/.test(await battery("Büro")));
el._closeModal(); await edit("edit-battery", "b_ro"); saved.devices[0].min_soc = 33; asked.length = 0; answer = false; sent = []; await press('[data-act="save-battery"]'); must("a battery changed elsewhere is asked about", asked.length === 1 && !last("homepower/device/save"), asked.join());
base.devices[0] = copy(dev);

// ---- choices with spaces at their ends (#1281)
await reset();
el._batteryModal({ device_id: "m", name: "M", kind: "custom", entities: { mode: "select.m" }, mode_map: { auto: "General mode ", charge: "Eco  charge", discharge: "Eco discharge", hold: "Off " }, connection: {}, control_enabled: false }, false); await wait();
must("a mode name keeps its spaces", JSON.stringify(el._collectBattery("m").mode_map) === JSON.stringify({ auto: "General mode ", charge: "Eco  charge", discharge: "Eco discharge", hold: "Off " }), JSON.stringify(el._collectBattery("m").mode_map));

// ---- Settings: prices as money, whole numbers from 0 (#1272, #1282)
await reset(); el.live = { ...el.live, currency: "£", export: { price_now: -0.05, buyback: 0.28 } }; await go("settings");
must("export prices are money", /exporting pays −£0\.050, buying back costs £0\.280/.test(byId("app").textContent));
must("a limit starts at 0, a temperature does not", byId("st-export_limit_w").min === "0" && byId("st-frost_below_c").min === "" && byId("st-price_offpeak").min === "");

// ---- the register watch keeps what it saw (#1266)
await reset(); await go("diagnostics"); await press('[data-act="scan-watch"]'); set("watch-regs-" + id, "10000"); el._lastHtml = null; await el._tabLoad();
must("typed registers stay", byId("watch-regs-" + id).value === "10000");
set("watch-regs-" + id, "x"); await press('[data-act="watch-start"]'); must("what is no register is said", /x/.test(byId("watch-state-" + id).textContent));
set("watch-regs-" + id, "1-99"); await press('[data-act="watch-start"]'); must("and too many", /64/.test(byId("watch-state-" + id).textContent));
set("watch-regs-" + id, "10000");
{ const ticks = [], si = globalThis.setInterval; globalThis.setInterval = (f) => { ticks.push(f); return si(() => {}, 1e6); };
  await press('[data-act="watch-start"]'); globalThis.setInterval = si;
  const tick = async () => { ticks[0](); await wait(); }, seen = () => byId("watch-res-" + id).textContent, state = () => byId("watch-state-" + id).textContent;
  answers["homepower/device/registers"].values = { 10000: 7 }; await tick(); must("a change is seen", /1 → 7/.test(seen()), seen());
  refuse = (m) => m.type === "homepower/device/registers"; await tick(); must("one missed reading is said, not the end", state() === "not now" && el._watch.on && /1 → 7/.test(seen()), state());
  refuse = () => false; await tick(); must("and it goes on", /updated/.test(state()), state());
  await press('[data-act="reg-label"]'); must("a register is named", last("homepower/device/register_notes").label === "My register");
  await press('[data-act="reg-share"]');
  await press('[data-act="watch-stop"]'); el._lastHtml = null; await el._tabLoad();
  must("stopped, the tab drawn again shows it still", /1 → 7/.test(seen()) && byId("watch-regs-" + id).value === "10000" && /topped/.test(state()), seen() + state());
  ticks.length = 0; globalThis.setInterval = (f) => { ticks.push(f); return si(() => {}, 1e6); }; await press('[data-act="watch-start"]'); globalThis.setInterval = si;
  refuse = (m) => m.type === "homepower/device/registers"; for (let i = 0; i < 10; i++) await tick(); must("ten missed in a row end it", !el._watch.on && state() === "not now");
  refuse = () => false; ticks.length = 0; globalThis.setInterval = (f) => { ticks.push(f); return si(() => {}, 1e6); }; await press('[data-act="watch-start"]'); globalThis.setInterval = si;
  answers["homepower/device/registers"].values = { 10000: 9 }; await tick(); must("seen again", /7 → 9/.test(seen()), seen());
  await go("help"); await tick(); must("another tab stops it", !el._watch.on); await go("diagnostics"); must("and coming back shows what was seen", /7 → 9/.test(seen())); await press('[data-act="scan-watch"]'); must("opened again it starts afresh", !/→/.test(seen()) && !state()); }
{ const live = (n) => Object.fromEntries(Array.from({ length: n }, (_, i) => [20000 + i, ["Power", "RO", "live"]]));
  for (const [n, want] of [[1, "1 live reading also moved"], [2, "2 live readings also moved"]]) { const regs = (v) => ({ holding: Object.fromEntries(Object.keys(live(n)).map((a) => [a, v])), input: {}, names: live(n) });
    answers["homepower/device/scan"] = regs(1); await press('[data-act="scan-save"]'); answers["homepower/device/scan"] = regs(2); await press('[data-act="scan-compare"]'); must(want, byId("scan-" + id).textContent.includes(want), byId("scan-" + id).textContent); } }

// ---- deleting, ordering, first command, backups, a file
for (const [tab, act, key, type, act0] of [["schedules", "del-schedule", "Night", "homepower/schedule/delete", "edit-schedule"], ["plan", "del-goal", "Full by 7", "homepower/goal/delete", "edit-goal"], ["overview", "del-scene", "Party", "homepower/scene/delete", "edit-scene"]]) {
  await reset(); await go(tab); await edit(act0, key); answer = false; await press(`#modal [data-act="${act}"]`); must(`${act}: not without a yes`, !last(type) && asked.length === 1);
  answer = true; refuse = (m) => m.type === type; await press(`#modal [data-act="${act}"]`); must(`${act}: refused, the form stays and says why`, el._modal && byId("m-err").textContent === "not now");
  refuse = () => false; await press(`#modal [data-act="${act}"]`); must(`${act}: done, the form closes`, !el._modal && !!last(type));
}
const button = async (act, data = {}) => { const b = document.createElement("button"); Object.assign(b.dataset, { act, ...data }); byId("app").appendChild(b); await press(b); };
await reset(); saved.devices.push({ ...copy(dev), device_id: "two", name: "Two" }); await el._reload(); await go("inverters");
await button("move-battery", { id, dir: "1" }); must("batteries change places", last("homepower/device/reorder").device_ids.slice(0, 1)[0] !== id); sent = []; await button("move-battery", { id, dir: "-1" }); must("the first goes no higher", !last("homepower/device/reorder"));
answer = false; await button("confirm-first", { id }); must("the first command is asked about", !last("homepower/device/confirm")); answer = true; await button("confirm-first", { id }); must("and allowed", last("homepower/device/confirm").device_id === id);
await button("clear-override", { id }); must("an override is cleared", last("homepower/override/clear").device_ids[0] === id);
await reset(); await go("settings"); el._settingsSub && el._settingsSub("backup");
answers["homepower/backups/restore"] = answers["homepower/import"] = { added: { devices: 1, schedules: 2 }, skipped: ["settings: export_limit_w is not valid"] };
await button("restore-backup", { id: "daily-1" }); must("a daily backup is restored, and what was left out named", last("homepower/backups/restore").name === "daily-1" && /Batteries: 1/.test(said.join()) && /is not valid/.test(said.join()), said.join());
await button("do-import"); must("no file chosen is said", /Choose a backup file/.test(byId("bk-msg").textContent));
const file = (text) => Object.defineProperty(byId("imp-file"), "files", { value: [{ text: async () => text }], configurable: true });
file("{"); await button("do-import"); must("a file that is no JSON too", /not valid JSON/.test(byId("bk-msg").textContent)); file('{"a":1}'); said.length = 0; await button("do-import"); must("a file is restored", last("homepower/import").data.a === 1 && said.length === 1);
refuse = () => true; for (const a of ["restore-backup", "do-import", "backup-now", "do-export", "do-export-setup"]) { if (a === "do-import") file("{}"); byId("bk-msg").textContent = ""; await button(a, { id: "daily-1" }); must(`${a} refused says why`, byId("bk-msg").textContent === "not now", byId("bk-msg").textContent); }

// ---- looking for a battery: on the network, and on an EcoFlow account (#1271)
const text = () => root.textContent, openNew = async (kind) => { await reset(); await go("inverters"); await press('[data-act="add-battery"]'); set("b-kind", kind); await wait(); };
await openNew("anker_e5000_pro");
answers["homepower/discover/anker"] = { found: [{ host: "10.0.0.7", port: 502, model: "E5000", soc: 40 }] }; await button("scan-anker");
await press('[data-act="pick-host"]'); must("a battery found is picked, and read", byId("c-host").value === "10.0.0.7" && last("homepower/probe").device.connection.host === "10.0.0.7", JSON.stringify(sent));
await openNew("ecoflow_stream_ultra_x");
await button("find-eco"); must("no keys: says so", byId("m-err").textContent.length > 5 && !last("homepower/discover/ecoflow"));
set("c-access_key", "a"); set("c-secret_key", "b"); answers["homepower/discover/ecoflow"] = { devices: [{ sn: "S1", name: "One", online: true }, { sn: "S2", name: "Two", online: false }] };
await button("find-eco"); must("the account's batteries are listed", [...byId("c-sn").options].map((o) => o.value).join() === "S1,S2" && /offline/i.test(byId("c-sn").options[1].text), byId("c-sn").innerHTML);
answers["homepower/discover/ecoflow"] = { devices: [] }; await button("find-eco"); must("none is said", byId("c-sn").value === "");
refuse = () => true; await button("find-eco"); must("refused keys too", byId("m-err").textContent === "not now");

// ---- a hint's one setting, its test, a rule taken away, the debug information
await reset(); await go("overview"); await button("setup-set", { k: "voice", v: "true" }); must("a hint's setting is saved", last("homepower/settings/save").settings.voice === "true");
answers["homepower/device/test"] = { ok: true, steps: [] }; await button("setup-test", { id }); must("a hint's test opens Diagnostics and runs", el.tab === "diagnostics" && Object.values(last("homepower/device/test") || {}).includes(id), JSON.stringify(sent));
{ const r = document.createElement("div"); r.className = "rule"; r.innerHTML = '<button data-act="del-rule"></button>'; byId("app").appendChild(r); await press(r.firstChild); must("a rule is taken away", !r.isConnected); }
{ let put = ""; answers["homepower/debug"] = { a: 1 }; globalThis.prompt = (_q, t) => { put = t; }; await button("copy-debug"); must("no clipboard: the text is shown to copy", /"a": 1/.test(put), put); }

// ---- registers that cannot be read, a meter taken away, Shelly meters that cannot be listed, sockets' sensors neither
await go("diagnostics"); refuse = (m) => m.type === "homepower/device/scan"; for (const a of ["scan-save", "scan-show"]) { await press(`[data-act="${a}"]`); must(`${a}: refused says why`, /not now/.test(byId("scan-" + id).textContent)); }
await reset(); saved.meters = [{ meter_id: "m1", name: "Main", kind: "anker_smart_meter_gen2", connection: { host: "10.0.0.8", port: 502 }, channels: [{ key: "ct1", role: "grid", label: "CT1" }] }]; await el._reload(); await go("meters");
await edit("edit-meter", "m1"); refuse = (m) => m.type === "homepower/meter/delete"; await press('#modal [data-act="del-meter"]'); must("a meter that cannot go stays", !!el._modal);
refuse = () => false; await press('#modal [data-act="del-meter"]'); must("and is removed", !el._modal && last("homepower/meter/delete").meter_id === "m1");
await press('[data-act="add-meter"]'); refuse = (m) => m.type === "homepower/meter/shelly"; set("mt-kind", "shelly"); await wait(); must("Shelly meters that cannot be listed: says why", /not now/.test(byId("modal").textContent), byId("modal").textContent.slice(0, 300));
await reset(); refuse = (m) => m.type === "homepower/socket/candidates"; await el._loadSocketCands(); must("no list of sensors: an empty one", Array.isArray(el._socketCands) && !el._socketCands.length);

// ---- an entity's own choices keep their spaces, with the one it is on chosen; a socket named like a meter circuit; one day, or more
await reset(); el._hass.entities = { a: { entity_id: "select.m", device_id: "d1" } };
{ const box = document.createElement("div"); box.innerHTML = el._haDeviceHtml({ id: "d1", name: "D" }, ""); const s = box.querySelector("select");
  must("a select shows its options as they are, on the present one", JSON.stringify([...s.options].map((o) => o.value)) === JSON.stringify(states["select.m"].attributes.options) && s.value === "Off " && s.querySelectorAll("[selected]").length === 1, s.outerHTML); }
delete el._hass.entities;
saved.meter_circuits = [{ socket_id: "l_ft", name: "Lüft" }]; await el._reload(); await go("sockets"); must("a socket's id is not a circuit's", await socket("Löft") === "l_ft_2", await socket("Löft"));
for (const [days, want] of [[1, /last day/i], [28, /28 days/]]) { el._tariffs = { days, tariffs: [{ name: "A", total: 1, import_cost: 1, standing: 0 }] }; must(`tariffs over ${days} day(s)`, want.test(el._tariffCard("£")), el._tariffCard("£").slice(0, 300)); }
el._tariffs = null;
el.data = { ...el.data, settings: { ...el.data.settings, price_offpeak: 0.08 } }; el._lastHtml = null; el.tab = "settings"; el._render();
must("a setting is filled in with its value and step", byId("st-price_offpeak").value === "0.08" && byId("st-price_offpeak").step === "any", byId("st-price_offpeak").outerHTML);

// ---- words and tables that only some homes have
await reset(); await go("settings");
const live = (x) => { el.live = { ...el.live, ...x }; }, setTo = (x) => { el.data = { ...el.data, settings: { ...el.data.settings, ...x } }; };
setTo({ temp_load: false }); const said3 = [el._tempLoadText()]; setTo({ temp_load: true });
for (const wx of [{}, { k_wh_per_degree: 50 }, { day_delta_wh: 1500 }, { day_delta_wh: -1500 }]) { live({ weather: wx }); said3.push(el._tempLoadText()); }
{ const was = el._reverseFix("inuse"); setTo({ grid_invert: !el.data.settings.grid_invert }); must("which way to turn the grid sensor in Settings", was !== el._reverseFix("inuse") && el._reverseFix("glow").length > 5); }
must("the temperature's effect: each case in its own words", new Set(said3).size === 5 && said3[3].includes("1.5") && said3[4].includes("1.5"), said3.join(" | "));
for (const [today, day, other] of [[true, "Today", "Tomorrow"], [false, "Tomorrow", "Today"]]) {        // (until midday the coming day is today, #1346)
  const told = [1500, -1500].map((day_delta_wh) => { live({ weather: { today, day_delta_wh, tomorrow_c: -3, source: "x", status: "s" } }); return el._tempLoadText(); }).concat(el._weatherText());
  must(`the temperature is ${day.toLowerCase()}'s`, new Set(told).size === 3 && told.every((x) => x.includes(day) && !x.includes(other)) && told[2].includes("-3"), told.join(" | ")); }
live({ advice: { ...(el.live.advice || {}), outage: { start: "2026-12-30T10:00:00Z", summary: "Works" } } }); must("a planned power cut by its day", /30/.test(el._outageText()), el._outageText());
live({ advice: { ...(el.live.advice || {}), power_eff: { [id]: { bands: ["0-500", "500+"], charge: [90, null], discharge: [80, 95] } }, power_eff_first: true } });
el.tab = "insights"; el._render(); must("efficiency by power level", /90% \/ 80%/.test(text()) && /– \/ 95%/.test(text()) && text().includes("0-500"), text().slice(-300));
live({ devices: { ...el.live.devices, [id]: { ...el.live.devices[id], pv: null } } }); must("no solar strings: no card", el._solarStringsCard() === "");
{ let n = null; const mk = URL.createObjectURL; URL.createObjectURL = (b) => { n = b; return "blob:y"; }; globalThis.Blob = globalThis.Blob || w.Blob;
  el._tariffCsv({ days: 28, tariffs: [], monthly: { months: ["2026-11", "2026-12"], totals: { Agile: [1, 2], Go: [3, 4] } } }); const csv = n ? await n.text() : ""; must("the months are in the file", /12","2","4"/.test(csv), csv); URL.createObjectURL = mk; }
{ const all = { ...sched, days: [0, 1, 2, 3, 4, 5, 6] }, md = (d) => `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`, day = (n) => { const d = el._haNow(); d.setDate(15); d.setMonth(d.getMonth() + n); return md(d); };
  const has = (a, b) => el._segmentsToday({ ...all, season_start: a, season_end: b }).length > 0;
  must("a season: today in it, and out of it", has(day(-2), day(2)) && !has(day(2), day(4)), `${day(-2)} ${day(2)}`); }
{ const frames = []; globalThis.requestAnimationFrame = (f) => { frames.push(f); return frames.length; }; el.tab = "flow"; el._render(); el._flowRaf = null; frames.length = 0;
  const dots = document.createElement("i"), still = document.createElement("i"); for (const [d, k] of [[dots, "g"], [still, "s"]]) { d.className = "fdots"; d.dataset.k = k; byId("app").appendChild(d); }
  el._flowSpeed = { g: 40 }; el._flowStart(); frames.shift()(performance.now() + 60); must("the dots move, and only where power flows", dots.style.strokeDashoffset !== "" && dots.style.strokeDashoffset !== undefined && !still.style.strokeDashoffset, String(dots.style.strokeDashoffset));
  el.tab = "help"; frames.shift()(performance.now() + 90); must("and stop on another tab", el._flowRaf === null && !frames.length); delete globalThis.requestAnimationFrame; }
process.exit(process.exitCode || 0);
