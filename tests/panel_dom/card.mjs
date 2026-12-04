// The Lovelace card: finds the sensor, draws it, escapes names, and only redraws when its own sensor changed.
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document"]) globalThis[k] = w[k];
globalThis.window = w;
await import(pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-card.js")).href);
await customElements.get("homepower-card").ready;      // its texts (i18n/en.js) have loaded
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };
const el = document.createElement("homepower-card"); document.body.appendChild(el);
el.setConfig({});
const sensor = { entity_id: "sensor.homepower_home_battery", state: "62", last_updated: "t1",
  attributes: { homepower: true, soc: 62, stored_kwh: 6.2, capacity_kwh: 10, flow_w: -400, runtime_h: 15.5, full_in_h: null,
    batteries: [{ name: "<b>Garage</b>", soc: 62, power_w: -400, online: true }, { name: "Shed", soc: null, power_w: null, online: false }] } };
const states = { "sensor.homepower_home_battery": sensor, "light.x": { entity_id: "light.x", state: "on", last_updated: "a", attributes: {} } };
el.hass = { states };
const html = el.shadowRoot.innerHTML;
must("shows charge, flow and runtime", /62%/.test(html) && /Discharging 400 W/.test(html) && /15\.5 h/.test(html), html.slice(0, 200));
must("the capacity has its unit", /stored of 10\.0 kWh/.test(html), html.slice(0, 300));
must("battery names are escaped", html.includes("&lt;b&gt;Garage") && !html.includes("<b>Garage"));
must("an offline battery with no charge draws a dash", /–/.test(html));
const marker = el.shadowRoot.querySelector("ha-card, .top"); marker.setAttribute("data-mark", "1");
el.hass = { states: { ...states, "light.x": { entity_id: "light.x", state: "off", last_updated: "b", attributes: {} } } };   // an unrelated entity changed
must("an unrelated state change does not redraw", el.shadowRoot.querySelector("[data-mark]") !== null);
el.hass = { states: { ...states, "sensor.homepower_home_battery": { ...sensor, last_updated: "t2", attributes: { ...sensor.attributes, soc: 40 } } } };
must("its own change redraws", el.shadowRoot.innerHTML.includes("40%") && el.shadowRoot.querySelector("[data-mark]") === null);
// one battery only (battery: name or id)
const one = { ...sensor, last_updated: "t3", attributes: { ...sensor.attributes, batteries: [
  { id: "x1", name: "Garden X1", soc: 71, power_w: 1500, online: true, mode: "charge", reason: "goal 'Morning': cheapest slots", capacity_kwh: 10, monitor_only: false },
  { id: "eco", name: "Shed", soc: 30, power_w: 0, online: false, mode: "auto", reason: "", capacity_kwh: null, monitor_only: true }] } };
const two = document.createElement("homepower-card"); document.body.appendChild(two);
two.setConfig({ battery: "x1" }); two.hass = { states: { "sensor.homepower_home_battery": one } };
let h1 = two.shadowRoot.innerHTML;
must("one battery: its charge, power, mode and why", /71%/.test(h1) && /Charging 1\.50 kW/.test(h1) && /Charge/.test(h1) && /cheapest slots/.test(h1) && /10\.0 kWh/.test(h1) && /<h2>Garden X1<\/h2>/.test(h1), h1.slice(0, 400));
two.setConfig({ battery: "Shed", title: "Shed battery" });
h1 = two.shadowRoot.innerHTML;
must("found by name; offline and monitor-only say so", /Shed battery/.test(h1) && /Offline/.test(h1) && /monitor-only/.test(h1) && /class="top off"/.test(h1), h1.slice(0, 400));
two.setConfig({ battery: "Nope" });
must("an unknown battery is named in the message", /No HomePower battery called “Nope”/.test(two.shadowRoot.innerHTML));
two.setConfig({ battery: "x1" });
two.hass = { states: { "sensor.homepower_home_battery": { ...one, last_updated: "t4", attributes: { ...one.attributes, batteries: [{ ...one.attributes.batteries[0], power_w: 5, mode: null, reason: "", capacity_kwh: null }] } } } };
must("idle, with nothing else known", /Idle/.test(two.shadowRoot.innerHTML) && !/class="why"/.test(two.shadowRoot.innerHTML));
el.hass = { states: { "sensor.homepower_home_battery": { ...sensor, last_updated: "t9", attributes: { ...sensor.attributes, batteries: [{ name: "Old", soc: 50, power_w: 0, online: true, stale: true }] } } } };
must("all batteries: the flow is labelled now; a stale battery says so (through the translations)", /<span>now<\/span>/.test(el.shadowRoot.innerHTML) && /50% · 0 W \(stale\)/.test(el.shadowRoot.innerHTML), el.shadowRoot.innerHTML.slice(0, 1500));
process.exit(failures ? 1 : 0);
