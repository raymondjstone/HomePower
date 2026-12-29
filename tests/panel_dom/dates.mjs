// Dates are shown day first: a day "2026-12-01" as 01-12-2026, a month as 12-2026, a day and month as 01-12; the dates and
// times the browser writes in English the British way, month first only when the user chose that in Home Assistant (MDY);
// another language its own way. The data and CSV files stay year first.
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONT = path.join(HERE, "..", "..", "custom_components", "homepower", "frontend");
const payload = JSON.parse(fs.readFileSync(path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true;
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };

const TAG = "?v=dates";
const U = await import(pathToFileURL(path.join(FRONT, "panel-util.js")).href + TAG);
must("a day is shown day first", U.fmtDay("2026-12-01") === "01-12-2026");
must("a month is shown month then year", U.fmtDay("2026-12") === "12-2026");
must("a day and month only", U.fmtDM("2026-12-01") === "01-12");
must("a stamp with its zone (as the integration writes them) keeps its time as written",
  U.fmtDay("2026-11-30T10:00+00:00") === "30-11-2026 10:00" && U.fmtDay("2026-11-30T10:00:05.123456-05:00") === "30-11-2026 10:00:05"
  && U.fmtDay("2026-11-30T10:00Z") === "30-11-2026 10:00");
must("a stamp keeps its time", U.fmtDay("2026-12-01 13:05:00") === "01-12-2026 13:05:00" && U.fmtDay("2026-12-01T13:05") === "01-12-2026 13:05");
must("day, month and time of a stamp", U.fmtDMT("2026-12-01T13:05:00+00:00") === "01-12 13:05" && U.fmtDMT("") === "" && U.fmtDMT(null) === "");
must("a week by its Monday, day first", U.fmtWeek("2026-W50") === "07-12" && U.fmtWeek("2027-W01") === "04-01" && U.fmtWeek("2026-W01") === "29-12"
  && U.fmtWeek("junk") === "junk" && U.fmtWeek(null) === "");
must("anything else is left as it is", U.fmtDay("today") === "today" && U.fmtDay(null) === "" && U.fmtDM("2026-12") === "2026-12" && U.fmtDM(undefined) === "");

const at = new Date(Date.UTC(2026, 11, 25, 12, 0));
const opt = { day: "numeric", month: "numeric", year: "numeric", timeZone: "UTC" };
U.setLocale({ locale: { language: "en", date_format: "language" } });
must("English: day first (not the browser's US order)", at.toLocaleDateString(U.loc(), opt) === "25/12/2026", at.toLocaleDateString(U.loc(), opt));
U.setLocale({ language: "en-US" });
must("English (US) without a chosen format: still day first", U.loc() === "en-GB");
U.setLocale({ locale: { language: "en", date_format: "MDY" } });
must("month first only when chosen (MDY)", at.toLocaleDateString(U.loc(), opt) === "12/25/2026");
U.setLocale({ locale: { language: "de" } });
must("another language: its own way", U.loc() === "de" && at.toLocaleDateString(U.loc(), opt) === "25.12.2026", at.toLocaleDateString(U.loc(), opt));
U.setLocale({ locale: { language: "not a language!" } });
must("a language the browser cannot write: day first", U.loc() === "en-GB");
// the clock chosen in the profile, whatever the language's own (#1085)
for (const [locale, want] of [[{ language: "en", time_format: "language" }, "16:05"], [{ language: "en", time_format: "12" }, "04:05 pm"],
  [{ language: "en", date_format: "MDY" }, "04:05 PM"], [{ language: "en", date_format: "MDY", time_format: "24" }, "16:05"],
  [{ language: "de", time_format: "24" }, "16:05"], [{ language: "not a language!", time_format: "12" }, "04:05 pm"], [{ language: "en", time_format: "system" }, "16:05"]]) {
  U.setLocale({ locale });
  const got = new Date(2026, 11, 28, 16, 5).toLocaleTimeString(U.loc(), { hour: "2-digit", minute: "2-digit" }).replace(/\s/g, " ");
  must(`clock ${JSON.stringify(locale)}`, got === want, got);
}
U.setLocale({ locale: { language: "en", date_format: "MDY", time_format: "24" } });
must("midnight on the 24-hour clock", new Date(2026, 11, 28, 0, 5).toLocaleTimeString(U.loc(), { hour: "2-digit", minute: "2-digit" }) === "00:05");
U.setLocale(null);
must("no Home Assistant yet: day first", U.loc() === "en-GB");

// the panel sets it from Home Assistant, also when the hass arrives before the panel's parts have loaded
await import(pathToFileURL(path.join(FRONT, "homepower-panel.js")).href + TAG);
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, locale: { language: "en", date_format: "MDY" }, callWS: async (m) => (m.type === "homepower/get" ? payload.get : {}),
  connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
await new Promise((r) => setTimeout(r, 300));
must("the panel takes the user's date format from Home Assistant", U.loc() === "en-US", U.loc());
el.hass = { ...el._hass, locale: { language: "en", date_format: "DMY" } };
must("...and follows a change", U.loc() === "en-GB", U.loc());
// money: the minus before the currency, and a loss of under half a penny is no loss
must("money is written with its sign first", U.fmtMoney("£", -0.25) === "−£0.25" && U.fmtMoney("£", 1.5) === "£1.50" && U.fmtMoney("€", -1234.567) === "−€1234.57");
must("a tiny loss is £0.00, not £-0.00", U.fmtMoney("£", -0.004) === "£0.00" && U.fmtMoney("£", null) === "£0.00" && U.fmtMoney("£", "x") === "£0.00");
el.live = { ...el.live, savings: { today: -0.31, month: -2 }, currency: "£" }; el.tab = "overview"; el._lastHtml = null; el._render();
must("Overview's saving today below zero: −£0.31", el.shadowRoot.textContent.includes("−£0.31") && el.shadowRoot.textContent.includes("This month −£2.00") && !el.shadowRoot.textContent.includes("£-"),
  (el.shadowRoot.textContent.match(/.{20}£.{20}/g) || []).join(" | "));
el.live = { ...el.live, savings: { today: -0.004, month: 1 } }; el._lastHtml = null; el._render();
const pig = [...el.shadowRoot.querySelectorAll(".tile")].find((t) => t.textContent.includes("£0.00"));
must("a loss under half a penny: £0.00, not in the colour of a loss", pig && !pig.innerHTML.includes(U.INK.err), pig && pig.innerHTML.slice(0, 300));
process.exit(failures ? 1 : 0);
