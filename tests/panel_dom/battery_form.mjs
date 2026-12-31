// The add-battery form for the local EcoFlow profile: it shows the IP/port/reverse-sign fields, the values typed are collected into the
// connection, and editing a saved battery shows its saved values again.
// usage: node battery_form.mjs [payload.json] [catalogue.json]   (a fresh catalogue: python dumping core.profiles.catalogue())
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PAYLOAD = process.argv[2] || path.join(HERE, "payload.json");
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(PAYLOAD, "utf8"));
if (process.argv[3]) payload.get.catalogue = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=1`);
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, callWS: async (m) => (m.type === "homepower/get" ? payload.get : {}), connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
await wait(200);
let failures = 0;
const must = (name, ok, extra = "") => { console.log(ok ? "ok  " : "FAIL", name, ok ? "" : extra); if (!ok) failures++; };
const root = el.shadowRoot;
must("the catalogue has the local EcoFlow profile", payload.get.catalogue.profiles.some((p) => p.id === "ecoflow_stream_5000_local"));

el.tab = "inverters"; el._render();
root.querySelector('[data-act="add-battery"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
await wait(50);
const kind = root.getElementById("b-kind");
kind.value = "ecoflow_stream_5000_local";
kind.dispatchEvent(new w.Event("change", { bubbles: true, composed: true }));
await wait(50);
must("form shows host, port and reverse-sign fields", ["c-host", "c-port", "c-reverse_sign"].every((i) => root.getElementById(i)), [...root.querySelectorAll("#b-conn [id]")].map((e) => e.id).join(","));
must("a fixed address in the router is suggested under the address (#536)", root.getElementById("c-host").parentElement.querySelector(".fixed-ip") && /fixed IP address in your router/.test(root.getElementById("c-host").parentElement.textContent));
must("only under the address box", root.querySelectorAll("#b-conn .fixed-ip").length === 1);
must("setup help mentions where the switch is", /Third-party control/.test(root.getElementById("b-conn").textContent));
root.getElementById("b-name").value = "Cellar ES5000";
root.getElementById("c-host").value = "10.0.0.213";
root.getElementById("c-reverse_sign").checked = true;
const out = el._collectBattery(null);
must("collected connection has host, port, unit and the reverse flag", out.connection.host === "10.0.0.213" && out.connection.port === 502 && out.connection.unit_id === 1 && out.connection.reverse_sign === true, JSON.stringify(out.connection));
must("kind is carried", out.kind === "ecoflow_stream_5000_local", out.kind);

// editing a saved battery shows its saved values
el._modal = null; el._render();
el._batteryModal({ device_id: "es", name: "ES", kind: "ecoflow_stream_5000_local", capacity_wh: 5000, max_charge_w: 3000, max_discharge_w: 2300, min_soc: 10, priority: 0,
  entities: {}, mode_map: {}, connection: { host: "10.0.0.9", port: 5020, unit_id: 1, reverse_sign: true }, control_enabled: true }, false);
await wait(50);
must("editing shows the saved host, port and flag", root.getElementById("c-host").value === "10.0.0.9" && root.getElementById("c-port").value === "5020" && root.getElementById("c-reverse_sign").checked === true);
const out2 = el._collectBattery("es");
must("saving the edit keeps them", out2.connection.host === "10.0.0.9" && out2.connection.port === 5020 && out2.connection.reverse_sign === true, JSON.stringify(out2.connection));

// "heats itself when cold" (#689): offered for an Anker only, off unless ticked, and saved
must("a battery that is no Anker is not offered 'heats itself'", root.getElementById("b-heatbox").hidden && out2.self_heats === false);
el._modal = null; el._render();
el._batteryModal({ device_id: "sb", name: "SB", kind: "anker_e5000_pro", capacity_wh: 10000, max_charge_w: 2500, max_discharge_w: 2500, min_soc: 10, priority: 0,
  entities: {}, mode_map: {}, connection: { host: "10.0.0.8", port: 502, unit_id: 1 }, control_enabled: true }, false);
await wait(50);
must("an Anker is, and it is off", !root.getElementById("b-heatbox").hidden && el._collectBattery("sb").self_heats === false);
root.getElementById("b-selfheats").checked = true;
must("ticked, it is saved", el._collectBattery("sb").self_heats === true);

// a battery reached at an address and port only (APsystems EZHI, #466): the plain local form, its own default port
el._modal = null; el.tab = "inverters"; el._render();
root.querySelector('[data-act="add-battery"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
await wait(50);
const k2 = root.getElementById("b-kind");
k2.value = "apsystems_ezhi";
k2.dispatchEvent(new w.Event("change", { bubbles: true, composed: true }));
await wait(50);
must("EZHI: host and port, no Modbus fields", root.getElementById("c-host") && root.getElementById("c-port") && !root.getElementById("c-unit_id") && !root.getElementById("c-reverse_sign"),
  [...root.querySelectorAll("#b-conn [id]")].map((e) => e.id).join(","));
must("EZHI: port 80 by default, and its setup help", root.getElementById("c-port").value === "80" && /Local Mode/.test(root.getElementById("b-conn").textContent));
root.getElementById("b-name").value = "Shed EZHI";
root.getElementById("c-host").value = "10.0.0.70";
root.getElementById("c-port").value = "";
const ez = el._collectBattery(null);
must("EZHI: collected host and default port", ez.kind === "apsystems_ezhi" && ez.connection.host === "10.0.0.70" && ez.connection.port === 80, JSON.stringify(ez.connection));

// the fields form (#450-#468): a select with the profile's own default, a number with its own, a password never shown back
const pick = async (kind) => {
  el._modal = null; el.tab = "inverters"; el._render();
  root.querySelector('[data-act="add-battery"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
  await wait(50);
  const k = root.getElementById("b-kind");
  k.value = kind;
  k.dispatchEvent(new w.Event("change", { bubbles: true, composed: true }));
  await wait(50);
};
await pick("foxess_h3");
must("FoxESS H3: unit id 247 and the H3 map chosen", root.getElementById("c-unit_id").value === "247" && root.getElementById("c-model").value === "h3");
root.getElementById("b-name").value = "Fox";
root.getElementById("c-host").value = "10.0.0.71";
root.getElementById("c-unit_id").value = "0";
const fx = el._collectBattery(null);
must("FoxESS: unit id 0 kept, port defaulted, model sent", fx.connection.unit_id === 0 && fx.connection.port === 502 && fx.connection.model === "h3", JSON.stringify(fx.connection));
await pick("sessy");
must("Sessy: username and a password field", root.getElementById("c-username") && root.getElementById("c-password").type === "password");
root.getElementById("b-name").value = "Sessy";
root.getElementById("c-host").value = "10.0.0.72";
root.getElementById("c-username").value = "abc";
root.getElementById("c-password").value = "pw";
const se = el._collectBattery(null);
must("Sessy: login collected", se.connection.username === "abc" && se.connection.password === "pw" && se.connection.port === 80, JSON.stringify(se.connection));
el._renderProfile("sessy", { connection: { host: "10.0.0.72", username: "abc", password: "", secret_saved: true } }, true);
must("Sessy edit: the saved password is not shown, only that one is saved", root.getElementById("c-password").value === "" && root.getElementById("c-password").placeholder !== "");
el._cat.drivers.sessy.connection.push({ k: "fast", label: "Fast", type: "bool", req: false });
el._renderProfile("sessy", { connection: { host: "h", fast: true } }, true);
must("a flag field is a checkbox", root.getElementById("c-fast").checked === true && el._collectConnection(el._profile("sessy"), el._spec("sessy")).fast === true);
el._cat.drivers.sessy.connection.pop();
await pick("tesla_powerwall");
must("Powerwall: its own entities, no sign flip, no mode names", root.getElementById("e-reserve") && !root.getElementById("b-invchk") && !root.querySelector("#b-conn h3"));
root.getElementById("b-name").value = "PW";
root.getElementById("e-soc").value = "sensor.pw_charge";
const pwc = el._collectBattery(null);
must("Powerwall: entities collected, no connection", pwc.entities.soc === "sensor.pw_charge" && !pwc.connection && JSON.stringify(pwc.mode_map) === "{}", JSON.stringify(pwc));
await pick("goodwe");
must("GoodWe: its mode names", root.getElementById("mm-hold") && root.getElementById("b-invchk"));
must("GoodWe: its power is + discharging, so the box for that starts ticked (#763)", root.getElementById("b-invchk").checked);

// a field's list of entities is filled when the field is entered (#935); only devices that have entities are offered (#934)
{
  const was = el._hass, name = (n) => ({ state: "1", attributes: { friendly_name: n } });
  el._hass = { ...was, states: { "sensor.gw_soc": name("SoC"), "sensor.other": name("Other"), "select.gw_mode": name("Mode") },
    entities: { "sensor.gw_soc": { entity_id: "sensor.gw_soc", device_id: "gw" } }, devices: { gw: { id: "gw", name: "GoodWe" }, bare: { id: "bare", name: "Bare" } } };
  await pick("goodwe");
  const opts = (id) => [...root.getElementById(id).querySelectorAll("option")].map((o) => o.value).filter(Boolean).join();
  must("only a device with entities can be auto-filled from", opts("b-devsel") === "gw", opts("b-devsel"));
  must("no list of entities is drawn before its field is entered", ["dl-soc", "dl-power", "dl-mode"].every((id) => opts(id) === ""));
  root.getElementById("e-soc").focus();
  must("entering the field lists the entities of its kind", opts("dl-soc") === "sensor.gw_soc,sensor.other" && opts("dl-power") === "", opts("dl-soc"));
  el._hass = was;
}

// another device picked: the mode names of the one before do not stay (#1041); a saved battery's do, also one its entity lacks now
{
  const was = el._hass, mode = (options) => ({ state: options[0], attributes: { options } });
  el._hass = { ...was, states: { "select.a_mode": mode(["general", "eco_charge", "eco_discharge"]), "select.b_mode": mode(["General mode", "Eco charge mode"]) }, entities: {}, devices: {} };
  await pick("goodwe");
  const modeKey = el._spec("goodwe").mode_map[0].entity, box = root.getElementById("e-" + modeKey), names = () => el._collectBattery(null).mode_map;
  const choose = (v) => { box.value = v; box.dispatchEvent(new w.Event("change", { bubbles: true, composed: true })); };
  choose("select.a_mode"); const first = names();
  choose("select.b_mode"); const second = names();
  must("the first entity's mode names are found", Object.values(first).includes("eco_charge"), JSON.stringify(first));
  must("the next entity's are found in their place, none of the first's left", Object.values(second).every((x) => !x || ["General mode", "Eco charge mode"].includes(x)) && Object.values(second).some(Boolean), JSON.stringify(second));
  const saved = Object.fromEntries(Object.keys(second).map((k) => [k, "Old name"]));
  el._modal = null; el._render();
  el._batteryModal({ device_id: "gw", name: "GW", kind: "goodwe", capacity_wh: 5000, max_charge_w: 1000, max_discharge_w: 1000, min_soc: 10, priority: 0, entities: { [modeKey]: "select.b_mode" }, mode_map: saved, connection: {}, control_enabled: true }, false);
  await wait(20);
  must("a saved battery keeps the names it was saved with", Object.values(names()).every((x) => x === "Old name"), JSON.stringify(names()));
  el._modal = null; el._render(); el._hass = was;
}

// auto-fill picks the best match, not the first listed, and by its unit (#1043): Tesla's own names, the misleading ones first
{
  const was = el._hass, list = [["sensor.site_battery_charged", "Battery charged", "kWh"], ["sensor.site_battery_discharged", "Battery discharged", "kWh"], ["sensor.site_max_charge_power", "Max charge power", "W"],
    ["sensor.site_percentage_charged", "Percentage charged", "%"], ["sensor.site_battery_power", "Battery power", "kW"], ["sensor.site_grid_power", "Grid power", "kW"], ["sensor.site_solar_power", "Solar power", "kW"],
    ["number.site_off_grid_reserve", "Off-grid reserve", "%"], ["number.site_backup_reserve", "Backup reserve", "%"], ["select.site_operation_mode", "Operation mode"], ["switch.site_allow_charging_from_grid", "Allow charging from grid"]];
  const fill = async (kind, rows) => {
    el._hass = { ...was, states: Object.fromEntries(rows.map(([e, n, u]) => [e, { state: "1", attributes: { friendly_name: "My Home " + n, ...(u ? { unit_of_measurement: u } : {}) } }])),
      entities: Object.fromEntries(rows.map(([e]) => [e, { entity_id: e, device_id: "site" }])), devices: { site: { id: "site", name: "My Home" } } };
    await pick(kind); el._autofill("site"); return el._collectBattery(null).entities;
  };
  const got = await fill("tesla_powerwall", list);
  must("Tesla: each field gets its own entity, whatever the order", JSON.stringify([got.soc, got.power, got.reserve, got.mode, got.grid_charge, got.grid, got.solar]) === JSON.stringify(["sensor.site_percentage_charged",
    "sensor.site_battery_power", "number.site_backup_reserve", "select.site_operation_mode", "switch.site_allow_charging_from_grid", "sensor.site_grid_power", "sensor.site_solar_power"]), JSON.stringify(got));
  const local = await fill("tesla_powerwall", [["sensor.pw_max_charge_power", "Max charge power", "kW"], ["sensor.pw_charge", "Charge", "%"]]);
  must("Powerwall: the charge, not the most it charges at", local.soc === "sensor.pw_charge", JSON.stringify(local));
  el._hass = was;
}

// Diagnostics > Watch registers (#1042): Stop holds, whatever was on its way, and only one watch runs
{
  const was = el._hass, id = payload.get.devices[0].device_id, wsWas = was.callWS; let reads = 0, notes = [], answers = [];
  el._hass = { ...was, callWS: (m) => (m.type === "homepower/device/register_notes" ? new Promise((r) => notes.push(() => r({ notes: {} })))
    : m.type === "homepower/device/registers" ? (reads++, new Promise((r) => answers.push(() => r({ values: { 10000: reads }, names: { 10000: ["Status", "", ""] } })))) : wsWas(m)) };
  el.tab = "diagnostics"; el._render();
  const box = document.createElement("div"); box.id = "scan-" + id; if (!root.getElementById("scan-" + id)) root.appendChild(box);
  el._watchRegisters(id);
  const state = () => root.getElementById("watch-state-" + id).textContent, timers = new Set(), si = globalThis.setInterval, ci = globalThis.clearInterval;
  globalThis.setInterval = (f, t) => { const h = si(f, t); timers.add(h); return h; }; globalThis.clearInterval = (h) => { timers.delete(h); ci(h); };
  const flush = async (l) => { l.splice(0).forEach((f) => f()); await wait(5); };
  el._watchStart(id); await wait(5); el._watchStop(); await flush(notes);
  must("Stop right after Start: nothing is read", reads === 0 && !timers.size, `${reads} ${timers.size}`);
  el._watchStart(id); el._watchStart(id); await wait(5); await flush(notes);
  must("Start pressed twice: one watch", reads === 1 && timers.size === 1, `${reads} ${timers.size}`);
  await flush(answers); must("it watches", /updated/.test(state()) && el._watch.last[10000] === 1, state());
  el._watchStop(); const stopped = state(); el._watchStart(id); await wait(5); await flush(notes); el._watchStop(); await flush(answers);
  must("Stop with a reading on its way still says stopped", state() === stopped && !timers.size, state());
  globalThis.setInterval = si; globalThis.clearInterval = ci; el._hass = was; el.tab = "inverters"; el._render();
}

// a power entity in kW is shown in W, and the grid figure only ever comes from the server (the meter may be a kWh counter)
el.hass = { ...el._hass, states: { "sensor.p": { state: "-1.25", attributes: { unit_of_measurement: "kW" } }, "sensor.kwh": { state: "8123", attributes: { unit_of_measurement: "kWh" } } } };
const kw = el._reading({ device_id: "x", entities: { power: "sensor.p" } });
must("a kW power entity is read as W", kw.power === -1250, String(kw.power));
el.data.settings = { ...el.data.settings, grid_import_entity: "sensor.kwh" };
el.live = { ...el.live, grid_w: null };
must("no server grid reading shows none, not the meter's counter", el._gridW() === null, String(el._gridW()));

// unit id 0 is kept for a register-map device
el._closeModal();
el._batteryModal({ device_id: "m", name: "M", kind: "modbus_map", entities: {}, mode_map: {}, connection: { host: "10.0.0.9", port: 502, unit_id: 0 }, control_enabled: false }, false);
await wait(50);
const out3 = el._collectBattery("m");
must("unit id 0 survives an edit", root.getElementById("c-unit_id").value === "0" && out3.connection.unit_id === 0, JSON.stringify(out3.connection.unit_id));

// legends: clicking hides a series, clicking again shows it; the scale follows and the choice is remembered
el._modal = null; el.tab = "inverters"; el._render();
const pts = (v) => [{ t: 1000, v }, { t: 2000, v }];
const draw = () => el._lineChart([{ key: "a", name: "A", color: "#111", pts: pts(400) }, { key: "b", name: "B", color: "#222", pts: pts(9000) }], "W", "power");
const host = () => { let h = root.getElementById("lg-host"); if (!h) { h = document.createElement("div"); h.id = "lg-host"; root.getElementById("app").appendChild(h); } h.innerHTML = draw(); return h; };
const btn = () => host().querySelector('[data-act="legend"][data-key="b"]');
const click = () => btn().dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
const lines = () => host().querySelectorAll(".plot-main svg path").length;
const top = () => host().querySelector(".plot-y span:last-child").textContent;
must("legend items are buttons, shown to start with", btn().getAttribute("aria-pressed") === "true" && lines() === 2);
const full = top();
click();
must("a click on the legend hides that series only", lines() === 1 && btn().getAttribute("aria-pressed") === "false");
must("the scale fits what is left", top() !== full, `${full} -> ${top()}`);
must("the choice is remembered", localStorage.getItem("homepower.hidden").includes("power"));
click();
must("a second click shows it again", lines() === 2 && top() === full);
// a battery that can only be read: nothing to allow or test (#944)
{
  const cat = el._cat, one = cat.profiles.find((p) => el._spec(p.id).modes.length === 1), many = cat.profiles.find((p) => el._spec(p.id).modes.length > 1);
  const open = (p) => el._batteryModal({ device_id: "x", name: "X", kind: p.id, capacity_wh: 4000, max_charge_w: 2000, max_discharge_w: 2000, min_soc: 10, priority: 0, control_enabled: true, connection: {}, entities: {}, mode_map: {} });
  open(many); must("control can be allowed where there is any", !root.getElementById("b-ctlbox").hidden && el._collectBattery("x").control_enabled === true);
  open(one); must("not for one that is read only, and it is saved so", root.getElementById("b-ctlbox").hidden && el._collectBattery("x").control_enabled === false);
  el._closeModal();
  const d = el.data.devices[0], was = { ...d };
  const has = (tab, act) => { el.tab = tab; el._lastHtml = null; el._render(); return !!root.querySelector(`[data-act="${act}"][data-id="${d.device_id}"]`); };
  el._diag = { devices: { [d.device_id]: { name: "X", online: true, link: "online", driver: "entities", control_enabled: false } } };
  const seen = [];
  for (const [modes, on] of [[["auto", "hold"], false], [["auto"], false], [["auto"], true]]) {
    Object.assign(d, { supported_modes: modes, control_enabled: on });
    seen.push(`${has("inverters", "toggle-control")} ${has("diagnostics", "test-control")}`);
  }
  Object.assign(d, was);
  must("no Allow control or Test control for it; one already allowed can be stopped", seen.join() === "true true,false false,true false", seen.join());
}
// a battery's details say its settings in words, as the form does, not as they are stored (#960)
{
  const d = el.data.devices[0], was = { ...d };
  const row = (html, name) => (new RegExp(`<th>${name}</th><td>([^<]*)</td>`).exec(html) || [])[1];
  const said = [undefined, "auto", "yes", "no"].map((v) => { Object.assign(d, { solar: v, grid_meter: v }); const h = el._detailsHtml(d, null, null); return `${row(h, "Solar panels attached")}/${row(h, "Meter measures whole house")}`; });
  for (const k of ["solar", "grid_meter"]) if (k in was) d[k] = was[k]; else delete d[k];
  must("details say yes, no and automatic in words", said.join() === "Detect automatically/Detect automatically,Detect automatically/Detect automatically,Yes/Yes,No/No", said.join());
}
// with no battery yet: no other integration is needed, as the form says too (#962)
{
  const was = el.data.devices; el.data.devices = []; el.tab = "inverters"; el._lastHtml = null; el._render();
  const t = root.querySelector(".card.empty").textContent; el.data.devices = was;
  const lead = (el._batteryModal(was[0], false), root.querySelector(".lead").textContent);
  must("the form says most batteries need no other integration, not all", /most batteries directly/.test(lead), lead);
  must("the empty Inverters tab says HomePower needs no other integration", /directly/.test(t) && /needs no other integration/.test(t), t);
}
// a long name stays beside its dot, with the settings button on the same row; the buttons wrap rather than squeeze (#964)
{
  el.tab = "overview"; el._lastHtml = null; el._render();
  const nm = root.querySelector(".bat .nm");
  must("the Overview card's heading is one row: dot and name together, then the button", nm.style.flexWrap === "nowrap" && nm.querySelector(".who > .dot + span").textContent === el.data.devices[0].name && !!nm.querySelector(".who ~ button"), nm.outerHTML.slice(0, 300));
  el.tab = "inverters"; el._lastHtml = null; el._render();
  must("the Inverters card's buttons wrap", root.querySelector('[data-act="edit-battery"]').parentElement.style.flexWrap === "wrap");
}
// a slow answer to Test, or to an account's list, comes when another battery's form is open: it stays out of it (#1067)
{
  const was = el._hass, wsWas = was.callWS, late = [];
  el._hass = { ...was, callWS: (m) => (/^homepower\/(probe|discover\/ecoflow)$/.test(m.type) ? new Promise((res, rej) => late.push({ res, rej })) : wsWas(m)) };
  const click = (sel) => root.querySelector(sel).dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
  const pick = async (id) => { const k = root.getElementById("b-kind"); k.value = id; k.dispatchEvent(new w.Event("change", { bubbles: true, composed: true })); await wait(20); };
  const open = async (id) => { el._closeModal(); el.tab = "inverters"; el._render(); click('[data-act="add-battery"]'); await wait(20); await pick(id); };
  const val = (id) => root.getElementById(id).value, info = { capacity_wh: 9990, max_charge_w: 2500, max_discharge_w: 2400, min_soc: 7, model: "First" };
  const test = async (host) => { root.getElementById("c-host").value = host; el._testBattery(""); await wait(5); };
  const answer = async (how, x) => { late.shift()[how](x); await wait(10); };
  await open("anker_e5000_pro"); await test("10.0.0.1"); await answer("res", info);
  must("the battery tested fills its own form", val("b-cap") === "9990" && val("b-name") === "First", val("b-cap"));
  await open("anker_e5000_pro"); await test("10.0.0.1");
  await open("anker_x1"); await answer("res", info);
  must("another form opened meanwhile: not filled", val("b-cap") === "" && val("b-name") === "" && root.getElementById("b-test").innerHTML === "", val("b-cap"));
  await test("10.0.0.2"); root.getElementById("c-host").value = "10.0.0.3"; await answer("res", info);
  must("another address typed meanwhile: not filled, and no longer connecting", val("b-cap") === "" && root.getElementById("b-test").innerHTML === "", val("b-cap"));
  await test("10.0.0.3"); root.getElementById("c-host").value = "10.0.0.4"; await answer("rej", new Error("no"));
  must("nor its error shown", root.getElementById("b-test").innerHTML === "");
  await test("10.0.0.4"); await answer("rej", new Error("no answer"));
  must("the error of what is typed is", root.getElementById("b-test").textContent.includes("no answer"));
  for (const how of ["res", "rej"]) {
    await open("ecoflow_stream_ac"); root.getElementById("c-access_key").value = "k"; root.getElementById("c-secret_key").value = "s"; el._findEco(); await wait(5);
    await open("ecoflow_stream_pro"); const list = root.getElementById("c-sn").innerHTML;
    await answer(how, how === "res" ? { devices: [{ sn: "OTHER1", name: "x", online: true }] } : new Error("bad key"));
    must(`an account's list for a form since closed (${how})`, root.getElementById("c-sn").innerHTML === list && !root.textContent.includes("bad key"));
  }
  el._closeModal(); el._hass = was;
}
// a slow save whose form was cancelled meanwhile: the form opened since stays, with what was typed; an error is told on its own (#1068)
{
  const was = el._hass, wsWas = was.callWS, late = [], told = [], alertWas = globalThis.alert;
  globalThis.alert = (m) => told.push(m);
  el._hass = { ...was, callWS: (m) => (/\/(save|delete|override)$/.test(m.type) ? new Promise((res, rej) => late.push({ res, rej })) : wsWas(m)) };
  const click = async (sel) => { root.querySelector(sel).dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(20); };
  const forms = {
    schedule: ["schedules", '[data-act="add-schedule"]', () => { root.getElementById("s-name").value = "Mine"; }, "save-schedule"],
    battery: ["inverters", '[data-act="add-battery"]', () => { root.getElementById("b-name").value = "Mine"; }, "save-battery"],
  };
  for (const [name, [tab, add, fill, save]] of Object.entries(forms)) for (const how of ["res", "rej"]) {
    el._closeModal(); el.tab = tab; el._lastHtml = null; el._render();
    await click(add); fill(); await click(`#modal [data-act="${save}"]`);
    must(`${name}: the save is on its way`, late.length === 1, late.length);
    await click('#modal [data-act="close"]');
    el.tab = "inverters"; el._render(); await click('[data-act="add-battery"]'); root.getElementById("b-name").value = "Second";
    told.length = 0; late.shift()[how](how === "res" ? {} : new Error("not saved")); await wait(30);
    must(`${name} saved (${how}): the form opened since stays`, (root.getElementById("b-name") || {}).value === "Second");
    must(`${name} (${how}): an error is not put in it`, !root.getElementById("m-err").textContent && told.join() === (how === "rej" ? "not saved" : ""), told.join());
    el._closeModal(); el.tab = tab; el._render(); await click(add); fill(); await click(`#modal [data-act="${save}"]`);
    late.shift()[how](how === "res" ? {} : new Error("not saved")); await wait(30);
    must(`${name} (${how}): its own form closes when saved, else says why`, how === "res" ? !root.querySelector("#modal .modal") : root.getElementById("m-err").textContent === "not saved");
  }
  el._closeModal(); el._hass = was; globalThis.alert = alertWas;
}
process.exit(failures || process.exitCode ? 1 : 0);
