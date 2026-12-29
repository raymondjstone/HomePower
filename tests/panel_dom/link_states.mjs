// A battery whose reads are failing is shown as "Readings stale" (with its last values) or "Waiting for readings" until the
// offline-after time, and only then "Offline": on the Overview and Batteries tabs, in its details sheet and in Diagnostics.
// The random-render test never produces these states (it only removes values), so they are drawn here on purpose.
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
globalThis.alert = () => {}; globalThis.confirm = () => true;
await import(`${PANEL}?v=l`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
el.hass = { states: {}, language: "en", callWS: async (m) => m.type === "homepower/get" ? clone(payload.get) : {}, connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
await new Promise((r) => setTimeout(r, 200));

const id = payload.get.devices[0].device_id;
const base = payload.get.live.devices[id];
const STATES = {
  stale: { ...base, online: true, stale: true, link: "stale", stale_reason: "connected, but the battery did not answer in time", last_read_ok: "2026-11-19T10:42:00+00:00" },
  waiting: { ...base, online: false, stale: false, link: "stale", soc: null, power_w: null, offline_hint: null, offline_reason: "the battery refused the connection" },
  offline: { ...base, online: false, stale: false, link: "offline", soc: null, power_w: null, offline_reason: "the network reports the battery is not there" },
  online: { ...base, online: true, stale: false, link: "online" },
};
const EXPECT = { stale: "Readings stale", waiting: "Waiting for readings", offline: "Offline", online: "Online" };
let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const text = () => el.shadowRoot.getElementById("app").textContent;

for (const [state, dev] of Object.entries(STATES)) {
  el.data = clone(payload.get);
  el.live = { ...clone(payload.get.live), devices: { ...payload.get.live.devices, [id]: dev } };
  el.data.live = el.live;
  for (const tab of ["overview", "inverters"]) {
    el.tab = tab; el._lastHtml = null; el._render();
    const t = text();
    // (the Overview card of an online battery shows Charging / Idle / Discharging rather than an "Online" chip)
    const want = state === "online" && tab === "overview" ? null : EXPECT[state];
    check(!t.includes("could not be shown") && (!want || t.includes(want)), `${tab} tab, ${state}: ${want ? `shows "${want}"` : "drawn"}`);
    if (state !== "offline") check(!/\bOffline\b/.test(t.replace(/offline after/gi, "")), `${tab} tab, ${state}: not called Offline`);
  }
  const r = el._reading(el.data.devices[0]);
  const sheet = el._detailsHtml(el.data.devices[0], null, null);
  check(sheet.includes(EXPECT[state]), `details sheet, ${state}: shows "${EXPECT[state]}"`);
  if (state === "stale") check(sheet.includes("did not answer in time") && r.soc != null, "details sheet, stale: last failure and the last charge level shown");
  el._diag = { devices: { [id]: { ...(payload.diag?.devices?.[id] || {}), name: "A", online: state === "online" || state === "stale" ? state === "online" : false,
                                  link: state === "stale" ? "stale" : dev.link, driver: "anker_modbus", control_enabled: true } } };
  el.tab = "diagnostics"; el._lastHtml = null; el._render();
  check(!text().includes("could not be shown"), `diagnostics tab, ${state}: drawn`);
}
// Diagnostics shows this cycle's raw read: a failed read that is not yet offline says so
el._diag = { devices: { [id]: { name: "A", online: false, link: "stale", driver: "anker_modbus", control_enabled: true } } };
el.tab = "diagnostics"; el._lastHtml = null; el._render();
check(text().includes("Read failed (not offline yet)"), 'diagnostics: a failed read before the offline-after time is "Read failed (not offline yet)"');
const tile_now = (el, name) => ([...el.shadowRoot.querySelectorAll(".tile")].map((t) => t.textContent.replace(/\s+/g, " ").trim()).find((t) => t.toLowerCase().includes(name)) || "");
// every battery not answering: the tiles say there is no reading, never an empty battery at 0 W / 0% (#536)
{
  el.data = clone(payload.get);
  const devs = Object.fromEntries(Object.entries(payload.get.live.devices).map(([k, d]) => [k, { ...d, online: false, link: "offline", soc: null, power_w: null }]));
  el.live = { ...clone(payload.get.live), devices: devs, grid_w: null, grid_silent: ["Garage X1 meter"] };
  el.data.live = el.live;
  el.tab = "overview"; el._lastHtml = null; el._render();
  const tiles = [...el.shadowRoot.querySelectorAll(".tile")].map((t) => t.textContent.replace(/\s+/g, " ").trim());
  const tile = (name) => tiles.find((t) => t.toLowerCase().includes(name)) || "";
  check(tile("stored energy").includes("No reading from the batteries") && !/0\.0 kWh|0%/.test(tile("stored energy")), `all offline: stored energy says no reading (${tile("stored energy")})`);
  check(tile("battery flow").includes("No reading from the batteries") && !tile("battery flow").includes("Idle"), `all offline: battery flow says no reading (${tile("battery flow")})`);
  check(tile("grid").includes("Nothing from Garage X1 meter just now") && !tile("grid").includes("Settings > Grid meter"), `grid set up but silent: named (${tile("grid")})`);
  el.live = { ...el.live, grid_silent: ["Meter <b>1</b> & co"] }; el.data.live = el.live; el._lastHtml = null; el._render();
  check(tile_now(el, "grid").includes("Nothing from Meter <b>1</b> & co just now"), "grid: a silent source's name is shown as typed, not as HTML (#537)");
  el.live = { ...el.live, grid_silent: [] }; el.data.live = el.live; el._lastHtml = null; el._render();
  check(el.shadowRoot.getElementById("app").textContent.includes("No grid reading (Settings > Grid meter)"), "no grid source set up: where to pick one");
  // one of several not answering: the level is of the ones that read, and says how many do not
  const d0 = payload.get.devices[0], id0 = d0.device_id;
  el.data = clone(payload.get);
  el.data.devices = [...el.data.devices, { ...clone(d0), device_id: "second", name: "Second", capacity_wh: 5000 }];
  el.live = { ...clone(payload.get.live), devices: { [id0]: devs[id0], second: { ...payload.get.live.devices[id0], online: true, link: "online", soc: 40, power_w: 0 } } };
  el.data.live = el.live; el._lastHtml = null; el._render();
  const t = ([...el.shadowRoot.querySelectorAll(".tile")].map((x) => x.textContent).find((x) => /stored energy/i.test(x)) || "").replace(/\s+/g, " ").trim();
  check(t.includes("2.0 kWh") && t.includes("40% of 5.0 kWh") && t.includes("1 not reading"), `one of two offline: the level of the one that reads, "1 not reading" (${t})`);
  check(tile_now(el, "battery flow").includes("1 not reading"), `one of two offline: battery flow says one is not reading (#541) (${tile_now(el, "battery flow")})`);
  el.live = { ...el.live, devices: { ...el.live.devices, [id0]: { ...el.live.devices.second } } }; el.data.live = el.live; el._lastHtml = null; el._render();
  check(!tile_now(el, "battery flow").includes("not reading"), "both reading: no 'not reading' on battery flow");
}
// a battery read through another integration's entities: its own power sensor, else the power HomePower works out (#943)
{
  const st = (state, unit) => ({ state, attributes: { unit_of_measurement: unit } });
  const ent = (entities, states, lv, more = {}) => {
    el._hass = { ...el._hass, states }; el.live = { ...el.live, devices: { ...el.live.devices, [id]: { ...STATES.online, ...lv } } };
    const r = el._reading({ ...payload.get.devices[0], driver: "entities", entities, ...more }); return `${r.soc}|${r.power}|${r.online}`;
  };
  const delta = { soc: "sensor.d_level", total_in: "sensor.d_in", total_out: "sensor.d_out" };
  const states = { "sensor.d_level": st("61", "%"), "sensor.d_in": st("0", "W"), "sensor.d_out": st("340", "W"), "sensor.p": st("0.34", "kW"), "sensor.gone": st("unavailable") };
  const got = [ent(delta, states, { power_w: -340 }), ent(delta, states, { power_w: null }), ent(delta, states, { power_w: -340, stale: true }),
    ent({ soc: "sensor.d_level", power: "sensor.p" }, states, { power_w: 1 }), ent({ soc: "sensor.d_level", power: "sensor.p" }, states, { power_w: 1 }, { invert_power: true }),
    ent({ ...delta, power: "sensor.gone" }, states, { power_w: -340 }), ent({ ...delta, soc: "sensor.gone" }, states, { power_w: -340 })];
  const want = ["61|-340|true", "61|null|true", "61|null|true", "61|340|true", "61|-340|true", "61|-340|true", "null|null|false"];
  check(JSON.stringify(got) === JSON.stringify(want), `a battery read through entities: its power (${got.join(" ")})`);
}
// a home with no battery yet (#982): what is read already is shown over the button; the Plan tab says why it has no chart
{
  const none = { ...clone(payload.get), devices: [], schedules: [], goals: [] };
  const draw = (live, tab = "overview") => { el.data = none; el.live = live; none.live = live; el.tab = tab; el._lastHtml = null; el._render(); return text().replace(/\s+/g, " "); };
  const some = draw({ devices: {}, grid_w: -640, solar_ext_w: 1234, solar_ext_source: "EZ1 <b>", house_w: 594, price_now: 0.2795, currency: "£" });
  check(/Grid ?640 W ?Exporting/i.test(some) && /Solar now ?1\.23 kW ?EZ1 <b>/i.test(some) && /House use now ?594 W/i.test(some) && some.includes("0.28") && some.includes("Add battery"),
    `no batteries: grid, solar, house and price shown (${some.slice(0, 160)})`);
  const night = draw({ devices: {}, solar_ext_w: -3 });
  check(/Solar now ?0 W/i.test(night) && !/House use now|Price now/.test(night), "no batteries: panels' own draw at night is no solar");
  draw({ devices: {} });
  check(!el.shadowRoot.querySelector(".tile") && text().includes("No batteries yet"), "no batteries, nothing read: only the invitation");
  el._preview = { devices: {}, conflicts: [], plan: [] };
  check(draw({ devices: {} }, "plan").includes("Add a battery to see what it will do.") && !el.shadowRoot.querySelector(".tl"), "no batteries: the Plan tab has no empty chart");
}
console.log(failures ? "FAIL" : "ok  ", "link states drawn everywhere");
process.exit(failures ? 1 : 0);
