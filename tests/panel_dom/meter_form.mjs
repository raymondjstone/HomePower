// The Meters tab and its form (and the Inverters tab's solar-only part, #499): an Anker Smart Meter Gen 2 (address and what each clamp set
// measures), a Shelly found in Home Assistant (its channels with their usual roles), any other meter's sensors (and an output limit),
// and plug-in solar read at an address (an APsystems EZ1, an OpenDTU) with the card's "Output limited" chip.
// usage: node meter_form.mjs [payload.json]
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
const sent = [];
const found = [{ kind: "entities", name: "Garage Anker meter", source: "Anker SOLIX integration", ha_device: "d1", channels: [
  { entity: "sensor.inverter_power", label: "CT1", role: "grid", invert: false }] }];
const netMeter = { kind: "anker_smart_meter_gen2", name: "A17X8", source: "found on your network at 10.0.0.7", connection: { host: "10.0.0.7", port: 502, serial: "AZVDNSL1234567890" },
  channels: [{ key: "ct1", label: "Clamp set 1 (CT1)", role: "grid" }, { key: "ct2", label: "Clamp set 2 (CT2)", role: "solar" }] };
const shelly = { devices: [{ device_id: "dev1", name: "Shelly Pro EM", model: "SPEM-002CEBEU50", channels: [
  { entity: "sensor.pro_em_ch1", label: "Channel 1 power", role: "grid", invert: false },
  { entity: "sensor.pro_em_ch2", label: "Channel 2 power", role: "solar", invert: false }] }] };
el.hass = { states: { "sensor.inverter_power": { state: "1200", attributes: { friendly_name: "Inverter power", unit_of_measurement: "W" } } },
  callWS: async (m) => { sent.push(m); return m.type === "homepower/get" ? payload.get : m.type === "homepower/meter/shelly" ? shelly : m.type === "homepower/meter/found" ? { found: m.scan ? [...found, netMeter] : found } : m.type === "homepower/meter/probe" ? { online: true, grid_w: -300, solar_w: 1500, channels: { ct1: -300, ct2: -1500 }, info: { model: "A17X8", serial: "AZV8" } } : {}; },
  connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
await wait(200);
let failures = 0;
const must = (name, ok, extra = "") => { console.log(ok ? "ok  " : "FAIL", name, ok ? "" : extra); if (!ok) failures++; };
const root = el.shadowRoot;
const click = (sel) => root.querySelector(sel).dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
const change = (id, v) => { const e = root.getElementById(id); e.value = v; e.dispatchEvent(new w.Event("change", { bubbles: true, composed: true })); };
must("the backend sends the meter kinds", !!(payload.get.meter_catalogue && payload.get.meter_catalogue.kinds.anker_smart_meter_gen2 && payload.get.meter_catalogue.kinds.shelly));

el.tab = "inverters"; el._render();
must("the Inverters tab has no smart meters (they have their own tab)", !/Smart meters/.test(root.textContent) && !root.querySelector('[data-act="add-meter"]'));
must("...it is called Inverters: with a battery, and solar only", /Inverters/.test(root.querySelector('[data-tab="inverters"]').textContent) && /With a battery/.test(root.textContent)
  && /Solar only \(no battery\)/.test(root.textContent) && !!root.querySelector('[data-act="add-solar-meter"]') && !!root.querySelector('[data-act="add-battery"]'));
must("there is a Meters tab", !!root.querySelector('[data-tab="meters"]'));
el.tab = "meters"; el._render();
must("the Meters tab has the smart meters", /Smart meters/.test(root.textContent) && !!root.querySelector('[data-act="add-meter"]') && !!root.querySelector('[data-act="find-meter"]'));

// Anker Smart Meter Gen 2
click('[data-act="add-meter"]'); await wait(50);
change("mt-kind", "anker_smart_meter_gen2"); await wait(50);
must("Anker: address, port and unit fields", ["mc-host", "mc-port", "mc-unit_id"].every((i) => root.getElementById(i)));
must("Anker: a fixed address in the router is suggested under the address, not the port (#536)", root.getElementById("mc-host").parentElement.querySelector(".fixed-ip") && !root.getElementById("mc-port").parentElement.querySelector(".fixed-ip"));
must("Anker: CT1 is the grid and CT2 the solar to start with", root.getElementById("mt-role-0").value === "grid" && root.getElementById("mt-role-1").value === "solar");
root.getElementById("mc-host").value = "192.168.1.40";
root.getElementById("mt-role-1").value = "none";
root.getElementById("mt-name").value = "House meter";
let m = el._collectMeter();
must("Anker: collected", m.kind === "anker_smart_meter_gen2" && m.meter_id === "house_meter" && m.connection.host === "192.168.1.40" && m.connection.port === 502
  && m.channels.map((c) => c.key + ":" + c.role).join() === "ct1:grid,ct2:none", JSON.stringify(m));
click('[data-act="test-meter"]'); await wait(50);
must("Test shows the readings", /Reading/.test(root.getElementById("mt-test").textContent) && /Solar/.test(root.getElementById("mt-test").textContent), root.getElementById("mt-test").textContent);
must("...and asks to check the grid figure", /says import/.test(root.getElementById("mt-test").textContent));
click('[data-act="save-meter"]'); await wait(50);
const save = sent.find((x) => x.type === "homepower/meter/save");
must("Save sends a new meter", save && save.new === true && save.meter.connection.host === "192.168.1.40", JSON.stringify(save));

// Shelly: its channels are listed with their usual roles
click('[data-act="add-meter"]'); await wait(50);
change("mt-kind", "shelly"); await wait(80);
must("Shelly: the Shelly found is offered", root.getElementById("mt-shelly") && root.getElementById("mt-shelly").value === "dev1");
must("Shelly: its two clamps, grid then solar", root.getElementById("mt-role-0").value === "grid" && root.getElementById("mt-role-1").value === "solar");
must("Shelly: named after the device", root.getElementById("mt-name").value === "Shelly Pro EM");
root.getElementById("mt-inv-0").checked = true;
m = el._collectMeter();
must("Shelly: collected with entities, reverse and the device", m.ha_device === "dev1" && m.channels[0].entity === "sensor.pro_em_ch1" && m.channels[0].invert === true && m.channels[1].role === "solar", JSON.stringify(m));

// editing a saved Shelly meter keeps its own choices
el._closeModal();
el._meterModal({ meter_id: "pv", name: "PV", kind: "shelly", ha_device: "dev1", channels: [{ key: "sensor.pro_em_ch1", entity: "sensor.pro_em_ch1", role: "none" }, { key: "sensor.pro_em_ch2", entity: "sensor.pro_em_ch2", role: "solar", invert: false }] }, false);
await wait(80);
must("Shelly edit: the saved roles, not the usual ones", root.getElementById("mt-role-0").value === "none" && root.getElementById("mt-role-1").value === "solar");
el._closeModal();
el._meterModal({ meter_id: "pv", name: "PV", kind: "shelly", ha_device: "dev1", channels: [{ key: "sensor.pro_em_ch1", entity: "sensor.pro_em_ch1", role: "circuit", label: "Oven" }, { key: "sensor.pro_em_ch2", entity: "sensor.pro_em_ch2", role: "solar", invert: false }] }, false);
await wait(80);
must("Shelly edit: a circuit keeps its own name", root.getElementById("mt-lbl-0").value === "Oven" && el._collectMeter().channels[0].label === "Oven" && root.getElementById("mt-lbl-1").value === "Channel 2 power");
el._closeModal();
el._meterModal({ meter_id: "am", name: "AM", kind: "anker_smart_meter_gen2", connection: { host: "1.2.3.4" }, channels: [{ key: "ct1", label: "Clamp set 1 (CT1)", role: "grid" }, { key: "ct2", label: "Garage", role: "circuit" }] }, false);
await wait(50);
must("Anker edit: a clamp set keeps its own name", root.getElementById("mt-lbl-1").value === "Garage" && el._collectMeter().channels[1].label === "Garage");

// any other meter: a solar sensor alone is enough
el._closeModal();
click('[data-act="add-meter"]'); await wait(50);
change("mt-kind", "entities"); await wait(50);
root.getElementById("mt-solar").value = "sensor.inverter_power";
root.getElementById("mt-name").value = "Inverter";
m = el._collectMeter();
must("Other: a solar sensor alone", m.channels.length === 1 && m.channels[0].role === "solar" && m.channels[0].entity === "sensor.inverter_power", JSON.stringify(m));
el._closeModal();

// meters found by themselves: listed on the tab, one click opens the form filled in; "Look for meters" also scans the network
el._closeModal();
el.tab = "meters"; await el._tabLoad(); await wait(20);
must("found meters are listed", /Found/.test(root.textContent) && /Garage Anker meter/.test(root.textContent) && /Anker SOLIX integration/.test(root.textContent));
click('[data-act="find-meter"]'); await wait(80);
must("Look for meters scans the network too", sent.some((x) => x.type === "homepower/meter/found" && x.scan === true) && /10\.0\.0\.7/.test(root.textContent));
const netBtn = [...root.querySelectorAll('[data-act="pick-meter"]')].find((b) => /10\.0\.0\.7/.test(b.textContent));
netBtn.dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(80);
must("a found Anker meter opens with its address and name", root.getElementById("mt-kind").value === "anker_smart_meter_gen2" && root.getElementById("mc-host").value === "10.0.0.7" && root.getElementById("mt-name").value === "A17X8");
m = el._collectMeter();
must("...and saving keeps its serial", m.connection.serial === "AZVDNSL1234567890" && m.meter_id === "a17x8", JSON.stringify(m));
el._closeModal();
const intBtn = [...root.querySelectorAll('[data-act="pick-meter"]')].find((b) => /Garage/.test(b.textContent));
intBtn.dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(80);
must("a meter from another integration opens with its sensor", root.getElementById("mt-kind").value === "entities" && root.getElementById("mt-grid").value === "sensor.inverter_power");
el._closeModal();

// editing a meter whose sensor Home Assistant does not show right now keeps it (it is not dropped on save)
el._meterModal({ meter_id: "inv", name: "Inv", kind: "entities", channels: [{ key: "sensor.gone_power", entity: "sensor.gone_power", role: "grid", invert: true }] }, false);
await wait(50);
must("a sensor not found now is still picked", root.getElementById("mt-grid").value === "sensor.gone_power" && /not found now/.test(root.getElementById("mt-grid").textContent));
m = el._collectMeter();
must("...and saving keeps it, reversed", m.channels.length === 1 && m.channels[0].entity === "sensor.gone_power" && m.channels[0].invert === true, JSON.stringify(m));
el._closeModal();

// the section shows each meter's readings, and the solar from another inverter
el.data.meters = [{ meter_id: "house", name: "House meter", kind: "anker_smart_meter_gen2", connection: { host: "x" }, channels: [{ key: "ct1", label: "Clamp set 1 (CT1)", role: "grid" }, { key: "ct2", label: "Clamp set 2 (CT2)", role: "solar" }] }];
el.live = { ...el.live, solar_ext_w: 2300, solar_ext_source: "House meter", meters: { house: { online: true, grid_w: -700, solar_w: 2300, channels: { ct1: -700, ct2: -2300 }, info: { model: "A17X8", firmware: "1.2.3.4" } } } };
el.tab = "meters"; el._render();
const txt = root.textContent;
must("card: name, model, grid export and solar", /House meter/.test(txt) && /A17X8/.test(txt) && /export/.test(txt) && /Solar 2\.30? kW/.test(txt), txt.slice(txt.indexOf("Smart meters"), txt.indexOf("Smart meters") + 400));
must("other solar now is shown", /Solar from another inverter now/.test(txt));
el.live = { ...el.live, meters: { house: { online: true, grid_w: -700, error: "last reading kept: no reply", channels: {}, info: {} } } }; el._render();
must("a held reading says so", /Missed a reading: showing the last one/.test(root.textContent));
el.live = { ...el.live, meters: { house: { online: false, error: "no reply", channels: {} } } }; el._render();
must("an offline meter says why", /No reading: no reply/.test(root.textContent));

// the search fails: the reason is said, what was found before stays, and the button works again
{
  const was = el._hass.callWS, says = [], quiet = globalThis.alert;
  globalThis.alert = (m) => says.push(m);
  el._hass.callWS = async (q) => { if (q.type === "homepower/meter/found") throw { message: "the search failed" }; return was(q); };
  click('[data-act="find-meter"]'); await wait(40);
  must("a failed search for meters says why and keeps what was found", says.join() === "the search failed" && /10\.0\.0\.7/.test(root.textContent) && !root.querySelector('[data-act="find-meter"]').disabled, says.join());
  globalThis.alert = quiet; el._hass.callWS = was;
}

// an offline meter's alert names the meter, not "meteroffline"
el.live = { ...el.live, alerts: ["meteroffline:house"] };
const ban = el._alertsBanner();
must("the meter alert banner names the meter", /Smart meter House meter has no reading/.test(ban) && !/meteroffline/.test(ban.replace(/<[^>]*>/g, "")), ban);    // (the Suppress button carries the key, unseen)
// a solar-only inverter's (#499): named an inverter, its card on the Inverters tab; silencing it is for this inverter only
el.live = { ...el.live, alerts: ["solaroffline:house"] };
const sban = el._alertsBanner();
must("a solar inverter's alert banner names an inverter", /Solar inverter House meter has no reading/.test(sban) && /Inverters tab/.test(sban) && /for this inverter only/.test(sban), sban);
let silenceAsk = "";
globalThis.confirm = (q) => { silenceAsk = q; return false; };
el.tab = "overview"; el._render();
const supBtn = [...root.querySelectorAll('[data-act="alert-suppress"]')].find((b) => b.dataset.key === "solaroffline:house" && !b.dataset.h);
supBtn.dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(20);
globalThis.confirm = () => true;
must("...and silencing it asks about this inverter only", /for this inverter only/.test(silenceAsk), silenceAsk);
el.live = { ...el.live, alerts: [] };

// the solar history includes the other inverter's line (the Flow tab's solar figure includes it too)
el.data.entity_ids = { ...(el.data.entity_ids || {}), external_solar_power: "sensor.homepower_solar_power_other_inverter", devices: {} };
el.live = { ...el.live, solar_ext_w: 900 };
const hs = el._histSpec("solar");
must("solar history has the other inverter", !!hs && hs.series.some((x) => x.eid === "sensor.homepower_solar_power_other_inverter"), JSON.stringify(hs && hs.series));
const metersWas = el.data.meters, extWas = el.live.solar_ext_w;
el.data.meters = [{ meter_id: "sub", name: "Sub", kind: "entities", channels: [{ key: "sensor.h", entity: "sensor.h", role: "house" }] }]; el.live = { ...el.live, solar_ext_w: null };
const hs2 = el._histSpec("solar");
must("a meter of the house alone brings no other inverter's line", !(hs2 && hs2.series.some((x) => x.eid === "sensor.homepower_solar_power_other_inverter")), JSON.stringify(hs2 && hs2.series));
el.data.meters = [{ ...el.data.meters[0], channels: [{ key: "sensor.s", entity: "sensor.s", role: "solar" }] }];
const hs3 = el._histSpec("solar");
must("...a meter of solar does", !!hs3 && hs3.series.some((x) => x.eid === "sensor.homepower_solar_power_other_inverter"));
el.data.meters = metersWas; el.live = { ...el.live, solar_ext_w: extWas };

// two whole-house readings that disagree: the banner names both (a battery and a meter), not the alert's key
el.data.devices = [...(el.data.devices || []), { device_id: "x1", name: "Garden X1", kind: "anker_x1" }];
el.live = { ...el.live, alerts: ["griddisagree:bat.x1|meter.house"] };
const gb = el._alertsBanner();
must("the disagreement banner names both", /Garden X1 and House meter give different readings/.test(gb) && !/griddisagree/.test(gb.replace(/<[^>]*>/g, "")), gb);
el.live = { ...el.live, alerts: [] };

// the Meters tab follows the live readings (a push redraws it), as the Overview does
el._closeModal();
el.tab = "meters"; el.live = { ...el.live, meters: { house: { online: true, grid_w: 100, solar_w: 0, channels: {}, info: {} } } }; el._render();
el.live = { ...el.live, meters: { house: { online: false, error: "gone quiet", channels: {} } } };
el._lastRender = 0; el._tick(true);
must("a live update redraws the Meters tab", /No reading: gone quiet/.test(root.textContent), root.textContent.slice(0, 300));
// ...and keyboard focus stays on the control it was on
root.querySelector('[data-act="edit-meter"][data-id="house"]').focus();
el.live = { ...el.live, meters: { house: { online: true, grid_w: 250, solar_w: 0, channels: {}, info: {} } } };
el._lastRender = 0; el._tick(true);
const fa = root.activeElement;
must("focus survives the redraw", /Grid 250 W import/.test(root.textContent) && fa && fa.dataset.act === "edit-meter" && fa.dataset.id === "house", fa && fa.outerHTML);

// the Flow tab counts the other solar
el.live = { ...el.live, solar_ext_w: 1200 };
el._flowSolar = false;
must("Flow: solar shown and counted", el._flowHasSolar() && el._flowNow().pv >= 1200, JSON.stringify(el._flowNow().pv));

// an Anker X1's own meter: pick the X1 (no address), the grid part with Reverse; its own figures on its card
const x1dev = { ...payload.get.devices[0], device_id: "gx1", name: "Garage X1", kind: "anker_x1" };
el.data = { ...el.data, devices: [x1dev, ...el.data.devices.filter((d) => d.kind !== "anker_x1")], meter_catalogue: payload.get.meter_catalogue, meters: [] };
el.tab = "meters"; el._render();

el._meterModal({ kind: "anker_x1_meter", name: "", channels: [], connection: {} }, true); await wait(30);
must("X1 meter: the X1s to pick from, and no address", [...root.querySelectorAll("#mc-battery option")].map((o) => o.value).join() === "gx1" && !root.getElementById("mc-host"),
  root.getElementById("mt-form").innerHTML.slice(0, 200));
must("X1 meter: named after its X1", root.getElementById("mt-name").value === "Garage X1 meter");
root.getElementById("mt-inv-0").checked = true;
const xm = el._collectMeter();
must("X1 meter: sends the X1 and its grid part", xm.kind === "anker_x1_meter" && xm.connection.battery === "gx1" && xm.channels.length === 1
  && xm.channels[0].key === "ct1" && xm.channels[0].role === "grid" && xm.channels[0].invert === true, JSON.stringify(xm));
el._closeModal();
el.data = { ...el.data, devices: el.data.devices.filter((d) => d.kind !== "anker_x1") };
el._meterModal({ kind: "anker_x1_meter", name: "", channels: [], connection: {} }, true); await wait(30);
must("X1 meter with no X1: says to add one first", /no Anker X1 in HomePower yet/.test(root.getElementById("mt-form").textContent));
el._closeModal();
el.data = { ...el.data, devices: [x1dev, ...el.data.devices], meters: [{ meter_id: "xm", name: "Garage X1 meter", kind: "anker_x1_meter", connection: { battery: "gx1" }, channels: [{ key: "ct1", label: "The X1's meter", role: "grid" }] }] };
el.live = { ...el.live, meters: { xm: { online: true, grid_w: 900, channels: { ct1: 900 }, info: { phases: "three phase", ct1_phase_w: [300, 350, 250], voltage: [239.8, 241, 0], ct1_pf: 0.973, ct1_import_kwh: 500.25, ct1_export_kwh: 7.89 } } } };
el._render();
const det = (root.querySelector(".mt-details") || {}).textContent || "";
must("X1 meter card: read through its X1, with its own figures", /read through Garage X1/.test(root.textContent)
  && /Phases 300 W \/ 350 W \/ 250 W/.test(det) && /Voltage 240 V \/ 241 V/.test(det) && /Power factor 0\.97/.test(det) && /500\.3 kWh imported, 7\.9 kWh exported/.test(det), det);

el.live = { ...el.live, meters: { xm: { online: true, grid_w: 900, channels: { ct1: 900 }, info: { phases: "single phase", ct1_phase_w: [900, 0, 0], voltage: [239.8, 0, 0] } } } };
el._render();
const det1 = (root.querySelector(".mt-details") || {}).textContent || "";
must("a single-phase meter: no row of phases (its other two read 0)", !/Phases/.test(det1) && /Voltage 240 V$/.test(det1), det1);

// a meter of the house and its circuits (#167): any other meter's house sensor and circuits; a Shelly clamp named as a circuit
el._closeModal();
el.data = { ...el.data, meter_catalogue: payload.get.meter_catalogue };
el._hass.states["sensor.oven_power"] = { state: "800", attributes: { friendly_name: "Oven power", unit_of_measurement: "W" } };
el._meterModal({ kind: "entities", name: "", channels: [], connection: {} }, true); await wait(30);
must("Other: a house sensor and no circuits to start with", !!root.getElementById("mt-house") && !root.getElementById("mt-circ-0"));
click('[data-act="add-circuit-meter"]'); await wait(20);
root.getElementById("mt-circ-0").value = "sensor.oven_power";
root.getElementById("mt-circ-name-0").value = "Oven";
click('[data-act="add-circuit-meter"]'); await wait(20);
must("adding a circuit keeps what was typed in the others", root.getElementById("mt-circ-0").value === "sensor.oven_power" && root.getElementById("mt-circ-name-0").value === "Oven" && !!root.getElementById("mt-circ-1"));
root.getElementById("mt-circ-1").value = "sensor.inverter_power";
root.getElementById("mt-circ-inv-1").checked = true;
root.getElementById("mt-house").value = "";
root.getElementById("mt-name").value = "Sub";
m = el._collectMeter();
must("Other: the circuits (an unnamed one named after its sensor)",
  JSON.stringify(m.channels) === JSON.stringify([{ entity: "sensor.oven_power", label: "Oven", role: "circuit", invert: false },
    { entity: "sensor.inverter_power", label: "Inverter power", role: "circuit", invert: true }]), JSON.stringify(m.channels));
el._closeModal();
el._meterModal({ meter_id: "sub", name: "Sub", kind: "entities", channels: [{ key: "sensor.oven_power", entity: "sensor.oven_power", label: "Oven", role: "circuit", invert: false },
  { key: "sensor.inverter_power", entity: "sensor.inverter_power", label: "House", role: "house", invert: true }] }, false); await wait(30);
must("Other edit: its house sensor and circuits come back", root.getElementById("mt-house").value === "sensor.inverter_power" && root.getElementById("mt-house-inv").checked
  && root.getElementById("mt-circ-0").value === "sensor.oven_power" && root.getElementById("mt-circ-name-0").value === "Oven");
el._closeModal();
click('[data-act="add-meter"]'); await wait(50);
change("mt-kind", "shelly"); await wait(80);
must("a channel can measure the house or a circuit", [...root.querySelectorAll("#mt-role-0 option")].map((o) => o.value).join() === "grid,solar,house,circuit,none");
root.getElementById("mt-role-1").value = "circuit";
root.getElementById("mt-lbl-1").value = "Garage";
m = el._collectMeter();
must("Shelly: a clamp as a circuit, by the name given", m.channels[1].role === "circuit" && m.channels[1].label === "Garage" && m.channels[0].label === "Channel 1 power", JSON.stringify(m.channels));
el._closeModal();
el.data = { ...el.data, meters: [{ meter_id: "sub", name: "Sub", kind: "entities", channels: [{ key: "sensor.oven_power", entity: "sensor.oven_power", label: "House", role: "house" }] }] };
el.live = { ...el.live, meters: { sub: { online: true, house_w: 2100, channels: { "sensor.oven_power": 2100 }, info: {} } } };
el.tab = "meters"; el._render();
must("a meter's card shows the house's use", /House 2\.10 kW/.test(root.textContent), root.textContent.slice(0, 600));

// Test on a meter with no grid part: no word about the grid figure
const callWas = el._hass.callWS;
el._hass.callWS = async (m) => m.type === "homepower/meter/probe" ? { online: true, house_w: 900, channels: { "sensor.oven_power": 900 }, info: {} } : callWas(m);
el._meterModal({ meter_id: "sub", name: "Sub", kind: "entities", channels: [{ key: "sensor.oven_power", entity: "sensor.oven_power", label: "House", role: "house" }] }, false); await wait(30);
click('[data-act="test-meter"]'); await wait(50);
must("Test of a house meter: its house figure, no grid check", /House 900 W/.test(root.getElementById("mt-test").textContent) && !/says import/.test(root.getElementById("mt-test").textContent), root.getElementById("mt-test").textContent);
el._hass.callWS = callWas; el._closeModal();
el.live = { ...el.live, meters: { sub: { online: true, missing: ["house", "circuit"], channels: {}, info: {} } } }; el.tab = "meters"; el._render();
must("a part with no reading is named in words", /No house use or circuit reading/.test(root.textContent), root.textContent.slice(0, 600));
// plug-in solar (#496-#498): an EZ1 and an OpenDTU read at an address; the OpenDTU password never comes back to the panel
el._closeModal();
el.data = { ...el.data, meter_catalogue: payload.get.meter_catalogue };
must("the backend sends the EZ1 and OpenDTU kinds", payload.get.meter_catalogue.kinds.apsystems_ez1?.driver === "ez1" && payload.get.meter_catalogue.kinds.opendtu?.driver === "opendtu");
el._meterModal({ kind: "apsystems_ez1", name: "", channels: [], connection: {} }, true); await wait(30);
must("EZ1: address and port 8050, no password, no clamp hint", !!root.getElementById("mc-host") && root.getElementById("mc-port").value === "8050" && !root.getElementById("mc-password")
  && !/CT1 is normally/.test(root.getElementById("mt-form").textContent), root.getElementById("mt-form").innerHTML.slice(0, 300));
must("EZ1: its part is solar or not used, nothing else", [...root.querySelectorAll("#mt-role-0 option")].map((o) => o.value).join() === "solar,none");
root.getElementById("mc-host").value = "192.168.1.60"; root.getElementById("mc-port").value = ""; root.getElementById("mt-name").value = "Balcony";
m = el._collectMeter();
must("EZ1: collected with its port when left empty, and its solar part", m.kind === "apsystems_ez1" && m.connection.host === "192.168.1.60" && m.connection.port === 8050
  && !("password" in m.connection) && m.channels.length === 1 && m.channels[0].key === "pv" && m.channels[0].role === "solar", JSON.stringify(m));
el._closeModal();
// a SolarFlow keeps what it is known by when edited (#503), and not when its address is changed by hand
el._meterModal({ meter_id: "sf", kind: "zendure_solarflow_solar", name: "Balcony", channels: [{ key: "pv", role: "solar" }],
  connection: { host: "10.0.0.9", port: 80, serial: "SF1", mac: "A1B2C3D4E5F6" } }, false); await wait(30);
m = el._collectMeter();
must("SolarFlow edit: its serial and MAC kept", m.connection.serial === "SF1" && m.connection.mac === "A1B2C3D4E5F6", JSON.stringify(m.connection));
root.getElementById("mc-host").value = "10.0.0.10";
m = el._collectMeter();
must("SolarFlow edit: another address is another device", !("mac" in m.connection) && !("serial" in m.connection), JSON.stringify(m.connection));
el._closeModal();
el._meterModal({ kind: "opendtu", name: "", channels: [], connection: {} }, true); await wait(30);
const pw = root.getElementById("mc-password");
must("OpenDTU: port 80 and a password box, empty with no 'saved' hint", root.getElementById("mc-port").value === "80" && pw && pw.type === "password" && pw.value === "" && !pw.placeholder);
root.getElementById("mc-host").value = "10.0.0.9"; pw.value = "s3cret";
m = el._collectMeter();
must("OpenDTU: the password typed is sent", m.connection.host === "10.0.0.9" && m.connection.port === 80 && m.connection.password === "s3cret", JSON.stringify(m));
el._closeModal();
el._meterModal({ meter_id: "dtu", name: "DTU", kind: "opendtu", connection: { host: "10.0.0.9", port: 80, secret_saved: true, password: "should-not-show" }, channels: [{ key: "pv", label: "Solar output (all its inverters)", role: "solar" }] }, false); await wait(30);
must("OpenDTU edit: the box stays empty and says one is saved", root.getElementById("mc-password").value === "" && /Saved/.test(root.getElementById("mc-password").placeholder)
  && !root.getElementById("mt-form").innerHTML.includes("should-not-show"));
m = el._collectMeter();
must("...and saving with it empty sends empty (the server keeps the saved one)", m.connection.password === "" && m.connection.host === "10.0.0.9", JSON.stringify(m));
el._closeModal();

// a meter of Home Assistant sensors with an output limit, and its most output
el._hass.states["number.inverter_limit"] = { state: "800", attributes: { friendly_name: "Inverter limit", unit_of_measurement: "W" } };
el._meterModal({ kind: "entities", name: "", channels: [], connection: {} }, true); await wait(30);
must("Other: a limit picker of number entities, none picked", root.getElementById("mt-limit")?.value === "" && [...root.querySelectorAll("#mt-limit option")].some((o) => o.value === "number.inverter_limit")
  && ![...root.querySelectorAll("#mt-limit option")].some((o) => o.value === "sensor.inverter_power"));
root.getElementById("mt-solar").value = "sensor.inverter_power"; root.getElementById("mt-rated").value = "800"; root.getElementById("mt-name").value = "Balcony";
m = el._collectMeter();
must("Other: no limit picked sends no limit and no most output", !("limit_entity" in m) && !("rated_w" in m), JSON.stringify(m));
root.getElementById("mt-limit").value = "number.inverter_limit";
m = el._collectMeter();
must("Other: the limit and its most output are sent", m.limit_entity === "number.inverter_limit" && m.rated_w === 800, JSON.stringify(m));
el._closeModal();
el._meterModal({ meter_id: "bal", name: "Balcony", kind: "entities", limit_entity: "number.gone_limit", rated_w: 600, channels: [{ key: "sensor.inverter_power", entity: "sensor.inverter_power", role: "solar" }] }, false); await wait(30);
must("Other edit: a saved limit Home Assistant does not show now is kept, with its most output",
  root.getElementById("mt-limit").value === "number.gone_limit" && /not found now/.test(root.getElementById("mt-limit").textContent) && root.getElementById("mt-rated").value === "600");
m = el._collectMeter();
must("...and saved again", m.limit_entity === "number.gone_limit" && m.rated_w === 600, JSON.stringify(m));
el._closeModal();

// the card: the limit HomePower set, and an inverter's own energy counts
el.data = { ...el.data, meters: [{ meter_id: "bal", name: "Balcony", kind: "apsystems_ez1", connection: { host: "x" }, channels: [{ key: "pv", label: "Solar output (both panels)", role: "solar" }] }] };
el.live = { ...el.live, meters: { bal: { online: true, solar_w: 640, channels: { pv: 640 }, info: { today_kwh: 1.234, lifetime_kwh: 456.78 } } }, curtail: { bal: { limit_w: 300, why: "price", export_limit_w: null } } };
el.tab = "meters"; el._render();
must("a solar-only inverter is not on the Meters tab", !/Balcony/.test(root.textContent) && /No smart meters yet/.test(root.textContent));
el.tab = "inverters"; el._render();
must("...it is on the Inverters tab, under Solar only", /Balcony/.test(root.textContent.slice(root.textContent.indexOf("Solar only"))) && !!root.querySelector('[data-act="edit-meter"][data-id="bal"]'));
const chip = root.querySelector(".chip.warn");
must("card: an 'Output limited to' chip with why", chip && /Output limited to 300 W: exporting costs money now/.test(chip.textContent), chip && chip.outerHTML);
el.live = { ...el.live, curtail: { bal: { limit_w: 300, why: "limit", export_limit_w: 600 } } }; el._render();
must("card: over the export limit, with the limit", /Output limited to 300 W: over the export limit \(600 W\)/.test(root.textContent));
must("card: the inverter's energy today and in all", /1\.23 kWh today, 456\.8 kWh in all/.test((root.querySelector(".mt-details") || {}).textContent || ""), (root.querySelector(".mt-details") || {}).textContent);
el.live = { ...el.live, meters: { bal: { online: true, solar_w: 380, channels: { pv: 380 }, info: { panels_w: 412 } } } }; el._render();
must("card: a SolarFlow's panels now (#502)", /Its panels now: 412 W/.test((root.querySelector(".mt-details") || {}).textContent || ""), (root.querySelector(".mt-details") || {}).textContent);
el.live = { ...el.live, meters: { bal: { online: true, solar_w: 0, channels: { pv: 0 }, info: { asleep: true } } } }; el._render();
must("card: an inverter asleep says so", /Asleep \(it runs on its panels\)/.test((root.querySelector(".mt-details") || {}).textContent || ""));
el.live = { ...el.live, curtail: {} }; el._render();
must("card: no chip once the limit is put back", !/Output limited/.test(root.textContent));
el.live = { ...el.live, curtail: undefined }; el._render();
must("card: no chip from a backend that sends no curtail", !/Output limited/.test(root.textContent));

// the Inverters tab's solar-only part (#499): add plug-in solar offers only the kinds that read one; found microinverters listed
el._closeModal();
el.live = { ...el.live, curtail: {}, meters: {} };
el.data = { ...el.data, meters: [] };
el.tab = "inverters"; el._render();
must("Inverters: no plug-in solar yet says what goes there", /Plug-in solar \(a microinverter with no battery/.test(root.textContent));
click('[data-act="add-solar-meter"]'); await wait(40);
const solarKinds = [...root.querySelectorAll("#mt-kind option")].map((o) => o.value);
must("Add plug-in solar: the EZ1 first, then OpenDTU and Home Assistant sensors, no grid meters", solarKinds[0] === "apsystems_ez1" && solarKinds.includes("opendtu") && solarKinds.includes("entities")
  && !solarKinds.includes("anker_smart_meter_gen2") && !solarKinds.includes("shelly") && /Add plug-in solar/.test(root.querySelector(".modal h2").textContent), solarKinds.join());
must("Add plug-in solar: a Zendure SolarFlow with no battery pack (#502)", solarKinds.includes("zendure_solarflow_solar"), solarKinds.join());
change("mt-kind", "zendure_solarflow_solar"); await wait(30);
must("SolarFlow: its address and port 80, its solar part only", root.getElementById("mc-host") && root.getElementById("mc-port").value === "80"
  && [...root.querySelectorAll("#mt-role-0 option")].map((o) => o.value).join() === "solar,none", root.getElementById("mt-form").innerHTML.slice(0, 300));
change("mt-kind", "entities"); await wait(30);
must("...Home Assistant sensors: its output sensor and limit only, no grid, house or circuits", !!root.getElementById("mt-solar") && !!root.getElementById("mt-limit")
  && !root.getElementById("mt-grid") && !root.getElementById("mt-house") && !root.querySelector('[data-act="add-circuit-meter"]') && /smart plug/.test(root.getElementById("mt-help").textContent));
root.getElementById("mt-name").value = "Shed";
const savesBefore = sent.filter((x) => x.type === "homepower/meter/save").length;
click('[data-act="save-meter"]'); await wait(30);
must("...saving with no output sensor says so and sends nothing", /needs its solar output/.test(root.getElementById("m-err").textContent) && sent.filter((x) => x.type === "homepower/meter/save").length === savesBefore, root.getElementById("m-err").textContent);
root.getElementById("mt-solar").value = "sensor.inverter_power";
m = el._collectMeter();
must("...collected as a solar part alone", m.channels.length === 1 && m.channels[0].role === "solar" && m.channels[0].entity === "sensor.inverter_power", JSON.stringify(m));
root.getElementById("mt-name").value = "";
click('[data-act="save-meter"]'); await wait(20);
must("...no name: asks for the inverter's", /Give the inverter a name/.test(root.getElementById("m-err").textContent), root.getElementById("m-err").textContent);
const metersWas2 = el.data.meters;
el.data = { ...el.data, meters: [{ meter_id: "shed", name: "Shed", kind: "entities", channels: [{ key: "sensor.x", entity: "sensor.x", role: "grid" }] }] };
root.getElementById("mt-name").value = "Shed";
click('[data-act="save-meter"]'); await wait(20);
must("...a name taken by a meter says so", /A meter or solar inverter with that name already exists/.test(root.getElementById("m-err").textContent), root.getElementById("m-err").textContent);
el.data = { ...el.data, meters: metersWas2 };
const callWas3 = el._hass.callWS;
el._hass.callWS = async (q) => q.type === "homepower/meter/probe" ? { online: false } : callWas3(q);
click('[data-act="test-meter"]'); await wait(30);
must("...Test with no answer: the inverter did not answer", /No reading: the inverter did not answer/.test(root.getElementById("mt-test").textContent), root.getElementById("mt-test").textContent);
el._hass.callWS = async (q) => { if (q.type === "homepower/meter/probe") throw new Error("boom"); return callWas3(q); };
click('[data-act="test-meter"]'); await wait(30);
must("...Test failing: could not read the inverter", /Could not read the inverter: boom/.test(root.getElementById("mt-test").textContent), root.getElementById("mt-test").textContent);
// its answer comes when another address, kind or form is there: it stays out of it (#1075)
{
  const late = [], box = () => root.getElementById("mt-test"), name = () => root.getElementById("mt-name");
  el._hass.callWS = (q) => (q.type === "homepower/meter/probe" ? new Promise((res, rej) => late.push({ res, rej })) : callWas3(q));
  const test = async (host) => { root.getElementById("mc-host").value = host; click('[data-act="test-meter"]'); await wait(5); };
  const ok = { online: true, solar_w: 300, channels: {}, info: { model: "EZ1-M" } };
  el._closeModal(); el._meterModal({ kind: "apsystems_ez1", name: "", channels: [], connection: {} }, true); await wait(30);
  await test("192.168.1.61"); late.shift().res(ok); await wait(10);
  must("Test names the inverter tested", name().value === "EZ1-M" && box().textContent.includes("Reading"), box().textContent);
  name().value = "";
  await test("192.168.1.61"); root.getElementById("mc-host").value = "192.168.1.62"; late.shift().res(ok); await wait(10);
  must("another address typed meanwhile: not shown, not named", name().value === "" && box().innerHTML === "", box().innerHTML);
  await test("192.168.1.62"); root.getElementById("mc-host").value = "192.168.1.63"; late.shift().rej(new Error("late")); await wait(10);
  must("nor its error", box().innerHTML === "", box().innerHTML);
  await test("192.168.1.63"); name().value = "Shed roof"; late.shift().res(ok); await wait(10);
  must("a name typed meanwhile changes nothing: still its own answer", name().value === "Shed roof" && box().textContent.includes("EZ1-M"), box().textContent);
  const kind = root.getElementById("mt-kind"); kind.value = [...kind.options].map((x) => x.value).find((x) => (el._meterCat.kinds[x] || {}).driver === "anker_meter"); kind.dispatchEvent(new w.Event("change", { bubbles: true, composed: true })); await wait(20);
  must("another kind picked: the result before goes", box().innerHTML === "", box().innerHTML);
  await test("192.168.1.64"); el._closeModal(); late.shift().rej(new Error("late")); await wait(10);
  must("a form since closed: nothing thrown", true);
}
el._hass.callWS = callWas3;
el._closeModal();
el.tab = "meters"; el._render(); click('[data-act="add-meter"]'); await wait(40);
const meterKinds = [...root.querySelectorAll("#mt-kind option")].map((o) => o.value);
must("Add smart meter: no plug-in solar kinds", !meterKinds.includes("apsystems_ez1") && !meterKinds.includes("opendtu") && !meterKinds.includes("zendure_solarflow_solar") && meterKinds.includes("entities") && meterKinds.includes("shelly"), meterKinds.join());
el._closeModal();
// a meter of solar alone saved from the Meters tab is an inverter: the panel goes to the Inverters tab, where its card is
el.tab = "meters"; el._render(); click('[data-act="add-meter"]'); await wait(40);
change("mt-kind", "entities"); await wait(30);
root.getElementById("mt-solar").value = "sensor.inverter_power"; root.getElementById("mt-name").value = "Garden panels";
click('[data-act="save-meter"]'); await wait(60);
must("...saved from Meters, shown on Inverters", el.tab === "inverters" && sent.some((x) => x.type === "homepower/meter/save" && x.meter.name === "Garden panels"), el.tab);
el._closeModal();
el.tab = "meters"; el._render(); click('[data-act="add-meter"]'); await wait(40);
change("mt-kind", "entities"); await wait(30);
root.getElementById("mt-grid").value = "sensor.inverter_power"; root.getElementById("mt-name").value = "Grid two";
click('[data-act="save-meter"]'); await wait(60);
must("...a grid meter stays on Meters", el.tab === "meters", el.tab);
el._closeModal();
const micro = { kind: "entities", name: "HM-800", source: "OpenDTU (MQTT)", channels: [{ entity: "sensor.hm_800_power", label: "AC power", role: "solar", invert: false }] };
const callWas2 = el._hass.callWS;
el._hass.callWS = async (q) => q.type === "homepower/meter/found" ? { found: [...found, micro] } : callWas2(q);
el.tab = "inverters"; await el._tabLoad(); await wait(20);
const solarPart = root.textContent.slice(root.textContent.indexOf("Solar only"));
must("Inverters: a found microinverter is offered under Solar only, the grid meter is not", /HM-800/.test(solarPart) && !/Garage Anker meter/.test(root.textContent), solarPart.slice(0, 300));
[...root.querySelectorAll('[data-act="pick-meter"]')].find((b) => /HM-800/.test(b.textContent)).dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(40);
must("...one click opens the plug-in solar form with its sensor", /Add plug-in solar/.test(root.querySelector(".modal h2").textContent) && root.getElementById("mt-solar").value === "sensor.hm_800_power" && !root.getElementById("mt-grid"));
el._closeModal();
el.tab = "meters"; await el._tabLoad(); await wait(20);
must("Meters: the grid meter is offered, the microinverter is not", /Garage Anker meter/.test(root.textContent) && !/HM-800/.test(root.textContent));
el._hass.callWS = callWas2;
el.data = { ...el.data, meters: [{ meter_id: "bal", name: "Balcony", kind: "apsystems_ez1", connection: { host: "x" }, channels: [{ key: "pv", label: "Solar output (both panels)", role: "solar" }] }] };
el.tab = "inverters"; el._render();
click('[data-act="edit-meter"][data-id="bal"]'); await wait(30);
must("Inverters: Edit opens the plug-in solar form", /Edit plug-in solar/.test(root.querySelector(".modal h2").textContent) && root.getElementById("mt-kind").value === "apsystems_ez1");
let asked = "";
globalThis.confirm = (q) => { asked = q; return false; };
click('[data-act="del-meter"]'); await wait(10);
must("...Remove asks about the solar inverter", /Remove this solar inverter/.test(asked), asked);
globalThis.confirm = () => true;
el._closeModal();

// a saved meter whose Shelly or X1 is not found just now keeps it: saving a new name must not make it read another one (#973)
el.data = { ...el.data, meters: [{ meter_id: "pv", name: "PV", kind: "shelly", ha_device: "gone1", channels: [{ key: "sensor.old_ch1", entity: "sensor.old_ch1", label: "Panels", role: "solar", invert: true }] },
  { meter_id: "xm", name: "X1 meter", kind: "anker_x1_meter", connection: { battery: "gone_x1" }, channels: [{ key: "ct1", label: "Mains", role: "grid", invert: false }] }],
  devices: [x1dev, ...el.data.devices.filter((d) => d.device_id !== x1dev.device_id)] };
for (const [id, box, want] of [["pv", "mt-shelly", "gone1"], ["xm", "mc-battery", "gone_x1"]]) {
  const was = el.data.meters.find((m) => m.meter_id === id);
  el._meterModal(was, false, false); await wait(60);
  const pick = root.getElementById(box);
  must(`${id}: the one it reads stays picked, said to be not found, the others offered`, pick.value === want && /not found now/.test(pick.selectedOptions[0].textContent) && pick.options.length >= 2, pick.outerHTML);
  const m = el._collectMeter();
  must(`${id}: saved as it was`, (m.ha_device || m.connection.battery) === want && JSON.stringify(m.channels.map((c) => [c.entity || c.key, c.label, c.role, c.invert])) === JSON.stringify(was.channels.map((c) => [c.entity || c.key, c.label, c.role, c.invert])), JSON.stringify(m));
  el._closeModal();
}

// ...and one that is there is listed once, as itself
el._meterModal({ meter_id: "xm", name: "X1 meter", kind: "anker_x1_meter", connection: { battery: "gx1" }, channels: [] }, false, false); await wait(30);
must("an X1 that is there is not said to be missing", root.getElementById("mc-battery").value === "gx1" && !/not found now/.test(root.getElementById("mc-battery").textContent)
  && new Set([...root.getElementById("mc-battery").options].map((o) => o.value)).size === root.getElementById("mc-battery").options.length);
el._closeModal();

// a sensor chosen for two things goes to the server, which refuses it: it was left out without a word (#1141)
el._meterModal({ kind: "entities", name: "Two", channels: [], connection: {} }, true, false); await wait(40);
root.getElementById("mt-grid").value = root.getElementById("mt-solar").value = root.getElementById("mt-house").value = "sensor.inverter_power";
el._meterCircuits = [{ entity: "sensor.inverter_power", label: "", invert: false }]; el._renderCircuitRows();
must("a sensor chosen twice is sent twice, not dropped", el._collectMeter().channels.map((c) => c.role + c.entity).join() === ["grid", "solar", "house", "circuit"].map((x) => x + "sensor.inverter_power").join());
el._closeModal();

// a circuit named but with no sensor yet goes too, for the server to say so; an empty row does not (#1142)
el._meterModal({ kind: "entities", name: "Three", channels: [], connection: {} }, true, false); await wait(40);
el._meterCircuits = [{ entity: "", label: "Oven", invert: false }, { entity: "", label: "", invert: false }]; el._renderCircuitRows();
must("a circuit with a name and no sensor is not dropped", el._collectMeter().channels.map((c) => `${c.label}:${c.entity}`).join() === "Oven:");
el._closeModal();

// Settings: the switch, off by default, sent with the rest
el.tab = "settings"; el._render(); await wait(30);
const sw = root.getElementById("st-solar_curtail");
root.getElementById("st-load_rules").innerHTML = el._ruleRow({ entity: "", above_w: 1500 }) + el._ruleRow({});
must("a load rule with watts and no sensor is not dropped, an empty one is", JSON.stringify(el._collectSettings().load_rules.map((x) => x.above_w)) === '["1500"]');
must("Settings: a 'Limit plug-in solar output' switch, off by default", sw && sw.type === "checkbox" && sw.checked === !!(payload.get.settings || {}).solar_curtail && !(payload.get.settings || {}).solar_curtail
  && /Limit plug-in solar output/.test(sw.parentElement.textContent));
console.log(failures ? `${failures} FAILED` : "all meter form checks passed");
process.exit(failures || process.exitCode ? 1 : 0);
