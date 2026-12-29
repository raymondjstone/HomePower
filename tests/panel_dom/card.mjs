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
must("the batteries' bars share one set of columns, so they line up (#958)", /\.bats\{[^}]*grid-template-columns:/.test(html) && /\.bat\{[^}]*grid-column:1\/-1[^}]*grid-template-columns:subgrid/.test(html));
const marker = el.shadowRoot.querySelector("ha-card, .top"); marker.setAttribute("data-mark", "1");
el.hass = { states: { ...states, "light.x": { entity_id: "light.x", state: "off", last_updated: "b", attributes: {} } } };   // an unrelated entity changed
must("an unrelated state change does not redraw", el.shadowRoot.querySelector("[data-mark]") !== null);
el.hass = { states: { ...states, "sensor.homepower_home_battery": { ...sensor, last_updated: "t2", attributes: { ...sensor.attributes, soc: 40 } } } };
must("its own change redraws", el.shadowRoot.innerHTML.includes("40%") && el.shadowRoot.querySelector("[data-mark]") === null);
// the form in the dashboard editor (#1087): the batteries to choose from are those on show
{
  const f = await customElements.get("homepower-card").getConfigForm(), by = Object.fromEntries(f.schema.map((x) => [x.name, x]));
  must("editor: title, battery and the list", Object.keys(by).join() === "title,battery,show_batteries" && by.show_batteries.default === true);
  must("editor: the batteries by name", JSON.stringify(by.battery.selector.select.options) === JSON.stringify([{ value: "<b>Garage</b>", label: "<b>Garage</b>" }, { value: "Shed", label: "Shed" }]), JSON.stringify(by.battery));
  must("editor: every field has its label", f.schema.every((x) => f.computeLabel(x) && !f.computeLabel(x).startsWith("card.")) && f.computeHelper(by.battery) && !f.computeHelper(by.title));
}
// the card picker, by entity (#1113)
{
  const ask = window.customCards.find((c) => c.type === "homepower-card").getEntitySuggestion;
  const home = { ...sensor, attributes: { ...sensor.attributes, batteries: [{ id: "x1", name: "Garden X1" }, { id: "big_x1", name: "Big" }] } };
  const hass = { states: { "sensor.homepower_home_battery": home }, entities: { "sensor.a": { platform: "homepower", device_id: "d1" }, "sensor.b": { platform: "homepower", device_id: "d2" },
    "sensor.c": { platform: "homepower", device_id: "d0" }, "sensor.other": { platform: "demo", device_id: "d1" } },
    devices: { d0: { identifiers: [["homepower", "ENTRY"]] }, d1: { identifiers: [["homepower", "ENTRY_x1"]] }, d2: { identifiers: [["homepower", "ENTRY_big_x1"]] } } };
  const got = (id, h = hass) => { const r = ask(h, id); return r && (r.config.battery || "all") + r.config.type; };
  must("suggested for the home battery sensor", got("sensor.homepower_home_battery") === "allcustom:homepower-card");
  must("suggested with its battery", got("sensor.a") === "Garden X1custom:homepower-card" && got("sensor.b") === "Bigcustom:homepower-card", got("sensor.a") + got("sensor.b"));
  must("not suggested for anything else", [got("sensor.c"), got("sensor.other"), got("light.x"), got("sensor.a", { states: {} }), got("sensor.a", { states: hass.states })].every((x) => x === null));
}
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
two.setConfig({ battery: " garden x1 " });
must("found by name in any case", /<h2>Garden X1<\/h2>/.test(two.shadowRoot.innerHTML), two.shadowRoot.innerHTML.slice(0, 300));
two.setConfig({ battery: "Nope" });
must("an unknown battery is named in the message", /No HomePower battery called “Nope”/.test(two.shadowRoot.innerHTML));
two.setConfig({ battery: "x1" });
two.hass = { states: { "sensor.homepower_home_battery": { ...one, last_updated: "t4", attributes: { ...one.attributes, batteries: [{ ...one.attributes.batteries[0], power_w: 5, mode: null, reason: "", capacity_kwh: null }] } } } };
must("idle, with nothing else known", /Idle/.test(two.shadowRoot.innerHTML) && !/class="why"/.test(two.shadowRoot.innerHTML));
two.hass = { states: { "sensor.homepower_home_battery": { ...one, last_updated: "t5", attributes: { ...one.attributes, batteries: [{ ...one.attributes.batteries[0], power_w: null }] } } } };
must("one battery online with no power figure: a dash, not Idle (#551)", /<b>–<\/b><span>now \(no power reading\)<\/span>/.test(two.shadowRoot.innerHTML) && !/Idle/.test(two.shadowRoot.innerHTML), two.shadowRoot.innerHTML.slice(0, 800));
el.hass = { states: { "sensor.homepower_home_battery": { ...sensor, last_updated: "t9", attributes: { ...sensor.attributes, batteries: [{ name: "Old", soc: 50, power_w: 0, online: true, stale: true }] } } } };
must("all batteries: the flow is labelled now; a stale battery says so (through the translations)", /<span>now<\/span>/.test(el.shadowRoot.innerHTML) && /50% · 0 W \(stale\)/.test(el.shadowRoot.innerHTML), el.shadowRoot.innerHTML.slice(0, 1500));
// one battery's card: stale readings are said so too, not shown as if live
el.setConfig({ battery: "Old" });
must("one battery: stale readings are said so", /Readings stale: showing the last good read/.test(el.shadowRoot.textContent), el.shadowRoot.textContent);
el.hass = { states: { "sensor.homepower_home_battery": { ...sensor, last_updated: "t10", attributes: { ...sensor.attributes, batteries: [{ name: "Old", soc: 50, power_w: 0, online: true, stale: false }] } } } };
must("and not when they are fresh", !/Readings stale/.test(el.shadowRoot.textContent));
el.setConfig({});
// no battery reading: no flow, never "Idle 0 W" (#544)
el.hass = { states: { "sensor.homepower_home_battery": { ...sensor, last_updated: "t10", attributes: { ...sensor.attributes, soc: null, stored_kwh: null, flow_w: null,
  batteries: [{ name: "Shed", soc: null, power_w: null, online: false }] } } } };
must("no battery reading: the flow is a dash, not Idle 0 W", /<b>–<\/b><span>now \(no battery reading\)<\/span>/.test(el.shadowRoot.innerHTML) && !/Idle/.test(el.shadowRoot.innerHTML), el.shadowRoot.innerHTML.slice(0, 1500));
// unavailable (every battery offline, or HomePower reloading) Home Assistant gives the sensor no attributes: no reading, not no sensor (#865)
const silent = { entity_id: "sensor.homepower_home_battery", state: "unavailable", last_updated: "t11", attributes: { friendly_name: "Home battery" } };
el.hass = { states: { "sensor.homepower_home_battery": silent } };
must("the sensor known goes unavailable: no reading, not 'no sensor found'", /no battery online/.test(el.shadowRoot.textContent) && !/sensor found/.test(el.shadowRoot.textContent), el.shadowRoot.textContent);
two.hass = { states: { "sensor.homepower_home_battery": silent } };
must("one battery's card then: not 'no battery called'", /no battery online/.test(two.shadowRoot.textContent) && !/battery called/.test(two.shadowRoot.textContent), two.shadowRoot.textContent);
must("the card's English is marked and laid out as English, whatever Home Assistant's direction (#1031)", el.lang === "en" && el.dir === "ltr" && two.dir === "ltr", el.outerHTML.slice(0, 80));
const late = document.createElement("homepower-card"); document.body.appendChild(late); late.setConfig({});
const entities = { "light.x": { entity_id: "light.x", platform: "hue" }, "sensor.renamed": { entity_id: "sensor.renamed", platform: "homepower", translation_key: "home_battery" } };
late.hass = { entities, states: { "sensor.renamed": { ...silent, entity_id: "sensor.renamed" } } };
must("a dashboard opened while it is unavailable finds it by Home Assistant's list of entities", /no battery online/.test(late.shadowRoot.textContent), late.shadowRoot.textContent);
late.hass = { entities, states: { "sensor.renamed": { ...sensor, entity_id: "sensor.renamed", last_updated: "t12" } } };
must("and draws it once it is back", /62%/.test(late.shadowRoot.textContent), late.shadowRoot.textContent);
late.hass = { entities: {}, states: {} };
must("gone altogether: says there is no such sensor", /No HomePower battery sensor found/.test(late.shadowRoot.textContent), late.shadowRoot.textContent);
const entry = (w.customCards || []).find((c) => c.type === "homepower-card");
must("listed in the card picker, with a preview", !!entry && entry.preview === true && !!entry.name, JSON.stringify(entry));
// The whole page as a card (#691): Home Assistant offers only dashboards as the default, so a dashboard of this card can be one.
const PageCard = customElements.get("homepower-page-card");
const made = [];
class FakePanel extends w.HTMLElement { set hass(h) { made.push([this, h, this.isConnected, this.narrow]); } }
customElements.define("homepower-panel", FakePanel);
let loads = 0, failNext = true;
PageCard.load = async () => { loads++; if (failNext) { failNext = false; throw new Error("<offline>"); } };
const page = document.createElement("homepower-page-card"); document.body.appendChild(page);
page.setConfig({});
must("the page card is a big card", page.getCardSize() >= 10);
const admin = { user: { is_admin: true }, states: {} };
page.hass = admin;
must("never blank: it says it is loading while the page's file comes", /Loading HomePower/.test(page.textContent), page.innerHTML);
await new Promise((r) => setTimeout(r, 0));
must("a page that could not load says why, escaped", /could not load: &lt;offline&gt;/.test(page.innerHTML) && made.length === 0, page.innerHTML);
page.hass = admin;
await new Promise((r) => setTimeout(r, 0));
must("tried again on the next update; the page is attached, then given hass, with narrow off",
  loads === 2 && made.length === 1 && made[0][1] === admin && made[0][2] === true && made[0][3] === false && page.querySelector("homepower-panel") === made[0][0], JSON.stringify(made.map((m) => m.slice(2))));
const admin2 = { ...admin };
page.hass = admin2;
must("later updates go straight to the page", loads === 2 && made.length === 2 && made[1][1] === admin2 && made[1][0] === made[0][0]);
const guest = document.createElement("homepower-page-card"); document.body.appendChild(guest);
guest.hass = { user: { is_admin: false }, states: {} };
await new Promise((r) => setTimeout(r, 0));
must("not an administrator: told so, the page is not loaded", /for Home Assistant administrators/.test(guest.innerHTML) && loads === 2, guest.innerHTML);
const strat = await customElements.get("ll-strategy-dashboard-homepower").generate({}, admin);
must("the dashboard strategy: one panel view holding the page card", strat.views.length === 1 && strat.views[0].type === "panel" &&
  strat.views[0].cards.length === 1 && strat.views[0].cards[0].type === "custom:homepower-page-card", JSON.stringify(strat));
// a file that fails or stalls is asked for again, under a new address (#746)
const file = PageCard.loadFile, urls = [];
const never = () => new Promise(() => {});
let got = await file("./a.js", (u) => { urls.push(u); return urls.length === 1 ? Promise.reject(new Error("lost")) : Promise.resolve("second"); }, 20, 500);
must("a failed file is asked for again, under a new address", got === "second" && urls.length === 2 && urls[0] === "./a.js" && /^\.\/a\.js\?retry=\d+$/.test(urls[1]), urls.join(" "));
let asked = 0;
got = await file("./b.js", () => (++asked === 1 ? never() : Promise.resolve("again")), 20, 500);
must("a stalled file is asked for again", got === "again" && asked === 2, String(asked));
asked = 0;
got = await file("./c.js", () => (++asked === 1 ? new Promise((r) => setTimeout(() => r("slow one"), 60)) : never()), 20, 500);
must("a slow first answer still counts", got === "slow one", got);
asked = 0;
let why = await file("./d.js", () => { asked++; return Promise.reject(new Error("gone")); }, 20, 500).catch((e) => e.message);
must("given up after three failures, with the reason", why === "gone" && asked === 3, `${why} ${asked}`);
asked = 0;
why = await file("./e.js", () => { asked++; return never(); }, 10, 80).catch((e) => e.message);
must("given up when nothing ever comes", /no answer for \.\/e\.js/.test(why) && asked === 3, `${why} ${asked}`);
const pageEntry = (w.customCards || []).find((c) => c.type === "homepower-page-card");
must("the page card is in the card picker", !!pageEntry && !!pageEntry.name && !!pageEntry.description, JSON.stringify(pageEntry));
process.exit(failures ? 1 : 0);
