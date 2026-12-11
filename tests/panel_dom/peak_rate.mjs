// A third, peak rate and its hours (#421): the Settings fields and the Flux quick-fill, the peak hours on the price chart and
// the Overview price tile saying it is peak now (or when the next begins).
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
await import(`${PANEL}?v=peak`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const t0 = new Date(); t0.setMinutes(0, 0, 0);
const slot = (i, price, extra) => ({ start: new Date(+t0 + i * 1800e3).toISOString(), end: new Date(+t0 + (i + 1) * 1800e3).toISOString(), price, cheap: false, dear: false, ...extra });
let prices = [slot(0, 0.30), slot(1, 0.42, { dear: true }), slot(2, 0.18, { cheap: true }), slot(3, 0.30)];
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => (m.type === "homepower/get" ? clone(payload.get)
    : m.type === "homepower/preview" ? { segments: {}, conflicts: [], plan: [], notes: [], prices, events: [], day_plan: null } : {}) };
await new Promise((r) => setTimeout(r, 200));
let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const $ = (s) => el.shadowRoot.querySelector(s);
const click = (node) => node.dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
const tick = () => new Promise((r) => setTimeout(r, 20));
const text = () => el.shadowRoot.textContent;
const hm = (iso) => new Date(iso).toLocaleTimeString([], el._tzOpt({ hour: "2-digit", minute: "2-digit" }));
const until = new Date(+t0 + 2 * 3600e3).toISOString(), next = new Date(+t0 + 5 * 3600e3).toISOString();

// ---- Overview: the price tile
el.tab = "overview";
el.live = { ...el.live, price_now: 0.42, currency: "£", dear: null }; el._lastHtml = ""; el._render();
check(text().includes("From your rates"), "no peak hours set: the tile says where the price comes from, as before");
el.live = { ...el.live, dear: { now: true, until, hours: ["16:00-19:00"], price: 0.42 } }; el._lastHtml = ""; el._render();
check(text().includes(`Peak rate until ${hm(until)}: use the batteries, not the grid`), "in the peak hours: the tile says so, and until when");
el.live = { ...el.live, price_now: 0.30, dear: { now: false, next, hours: ["16:00-19:00"], price: 0.42 } }; el._lastHtml = ""; el._render();
check(text().includes(`peak rate from ${hm(next)}`), "outside them: when the next peak begins");

// ---- Settings: the fields, and the presets that fill (or clear) the peak hours
el.tab = "settings"; await el._tabLoad(); el._lastHtml = ""; el._render();
check(!!$("#st-price_dear") && !!$("#st-dear_windows") && !!$("#st-export_price_dear") && !!$("#st-export_price_cheap"), "Settings: the peak rate, its hours and the export prices for the peak and cheap hours");
check(text().includes(`The next peak begins at ${hm(next)}.`), "the peak hours' hint says when the next begins");
const preset = (name) => [...el.shadowRoot.querySelectorAll("[data-act=tariff-preset]")].find((b) => b.textContent.startsWith(name));
click(preset("Octopus Flux")); await tick();
check($("#st-offpeak_start").value === "02:00" && $("#st-offpeak_end").value === "05:00" && $("#st-dear_windows").value === "16:00-19:00", "the Flux preset fills its cheap hours and its peak hours");
click(preset("Octopus Go")); await tick();
check($("#st-dear_windows").value === "", "a tariff without a peak clears the peak hours");
el.live = { ...el.live, tariff_guess: { name: "", windows: [["10:00", "14:00"]], share: 70, days: 4 } }; el._render();
$("#st-dear_windows").value = "16:00-19:00";
click([...el.shadowRoot.querySelectorAll("[data-act=tariff-preset]")].find((b) => b.textContent === "Use these hours")); await tick();
check($("#st-offpeak_start").value === "10:00" && $("#st-dear_windows").value === "16:00-19:00", "the guess knows only cheap hours: peak hours typed in are kept");
el.live = { ...el.live, dear: { now: true, until, hours: ["16:00-19:00"], price: 0.42 } }; el._render();
check(text().includes(`Now: peak hours until ${hm(until)}.`), "... and in the peak hours, until when");

// ---- Plan: the peak half-hours on the price chart
el.tab = "plan"; await el._tabLoad(); el._lastHtml = ""; el._render();
const bars = [...el.shadowRoot.querySelectorAll("svg rect")].filter((r) => r.querySelector("title"));
check(bars.some((r) => r.getAttribute("fill") === "#f87171" && /Peak rate \(avoid\)/.test(r.querySelector("title").textContent)), "a peak half-hour is drawn red, its tooltip saying so");
check(text().includes("Peak rate (avoid)") && !!el.shadowRoot.querySelector('.legend i[style*="#f87171"]'), "and the legend explains it");
prices = [slot(0, 0.30), slot(1, 0.18, { cheap: true })];
await el._tabLoad(); el._lastHtml = ""; el._render();
check(!el.shadowRoot.querySelector('.legend i[style*="#f87171"]'), "no peak half-hours: no peak in the legend");

if (failures) { console.log(`\n${failures} FAILED`); process.exit(1); }
console.log("\nall peak-rate panel checks passed");
process.exit(0);
