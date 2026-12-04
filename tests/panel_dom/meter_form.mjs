// The Meters tab and its form: an Anker Smart Meter Gen 2 (address and what each clamp set
// measures), a Shelly found in Home Assistant (its channels with their usual roles), and any other meter's sensors.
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

el.tab = "batteries"; el._render();
must("the Batteries tab has no meters (they have their own tab)", !/Smart meters/.test(root.textContent) && !root.querySelector('[data-act="add-meter"]'));
must("there is a Meters tab", !!root.querySelector('[data-tab="meters"]'));
el.tab = "meters"; el._render();
must("the Meters tab has the smart meters", /Smart meters/.test(root.textContent) && !!root.querySelector('[data-act="add-meter"]') && !!root.querySelector('[data-act="find-meter"]'));

// Anker Smart Meter Gen 2
click('[data-act="add-meter"]'); await wait(50);
change("mt-kind", "anker_smart_meter_gen2"); await wait(50);
must("Anker: address, port and unit fields", ["mc-host", "mc-port", "mc-unit_id"].every((i) => root.getElementById(i)));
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

// an offline meter's alert names the meter, not "meteroffline"
el.live = { ...el.live, alerts: ["meteroffline:house"] };
const ban = el._alertsBanner();
must("the meter alert banner names the meter", /Smart meter House meter has no reading/.test(ban) && !/meteroffline/.test(ban.replace(/<[^>]*>/g, "")), ban);    // (the Suppress button carries the key, unseen)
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
root.getElementById("mt-house").value = "sensor.oven_power";
root.getElementById("mt-name").value = "Sub";
m = el._collectMeter();
must("Other: the house sensor, then the circuits (a sensor used already left out; an unnamed one named after its sensor)",
  JSON.stringify(m.channels) === JSON.stringify([{ entity: "sensor.oven_power", label: "House", role: "house", invert: false },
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
console.log(failures ? `${failures} FAILED` : "all meter form checks passed");
process.exit(failures ? 1 : 0);
