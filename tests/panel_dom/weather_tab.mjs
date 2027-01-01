// Weather warnings (#1358): the tab is there, after Power cuts, only once a country is saved; what it says for each answer, texts from
// the weather services escaped, what MeteoAlarm asks to be shown; and Settings > Backup's part, updated without a redraw.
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
await import(`${PANEL}?v=wx`); await customElements.get("homepower-panel").ready;
const clone = (x) => JSON.parse(JSON.stringify(x)), sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const real = payload.get.live.warnings;                                                                      // as the backend really sends it
payload.get.live.warnings = null; Object.assign(payload.get.settings, { warn_country: "", warn_place: "", warn_all: false, warn_notify: false, warn_level: 2 });      // off to begin with
let failures = 0, answer = null;
const sent = [];
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    sent.push(m.type);
    if (m.type === "homepower/get") return clone(payload.get);
    if (m.type === "homepower/warnings/refresh") { if (answer instanceof Error) throw answer; return clone(answer); }
    return {};
  } };
await sleep(200);
const R = el.shadowRoot, text = () => R.querySelector("main").textContent.replace(/\s+/g, " ");
const show = (tab) => { el.tab = tab; el._lastHtml = null; el._render(); };

check(!R.querySelector('[data-tab="weather"]'), "off: no tab");
show("weather");
check(/Pick and save your country/.test(text()) && /39 countries/.test(text()) && !R.querySelector('[data-act="warnings-refresh"]'), "drawn all the same (kept as the last tab): how to start, no Refresh");
show("settings");
const sec = R.getElementById("warn-box").closest(".card");
check(/Pick and save your country/.test(R.getElementById("warn-box").textContent) && !R.querySelector('[data-act="warnings-refresh"]'), "Settings, off: no Refresh button");
const opts = [...R.querySelectorAll("#st-warn_country option")];
check(opts.length === 40 && opts[0].value === "" && opts.some((o) => o.value === "UK" && o.textContent === "United Kingdom"), "every country to pick from, and off");
check(["warn_place", "warn_all", "warn_notify", "warn_level"].every((k) => R.getElementById("st-" + k)) && /not sent/.test(sec.textContent) && /Pushover/.test(sec.textContent), "the place, every warning, messages and their level; what is sent where");
check([...sec.parentElement.querySelectorAll(".card h2, .card h3")].map((h) => h.textContent.trim()).join("|").match(/Power cuts[^|]*\|Weather warnings/), "the section comes just after Power cuts");

const at = (s) => new Date(Date.now() + s * 1000).toISOString();
const warn = { id: "W<1>", level: 3, type: 1, event: "Amber wind warning", headline: "Very <b>windy</b>", sender: "UK Met Office", updated: false, height: false, sent: "2026-12-31T09:15:42+00:00", onset: "2027-01-01T15:00:00+00:00",
  expires: "2027-01-01T23:00:00+00:00", begun: true, where: ["Fife", "<img src=x>"], where_more: 0, description: "Gusts <script>\nof 60 mph", instruction: "Stay in", impacts: ["Some <i>delays</i>"], web: "https://www.metoffice.gov.uk/" };
const base = { country: "UK", name: "United Kingdom", site: "https://www.meteoalarm.org/", typed: false, day_before: false, regions: [], outside: false, received: "2027-01-01T11:22:33+00:00", asked: "2027-01-01T11:22:33+00:00", error: "", busy: false,
  next: "2027-01-01T12:22:33+00:00", manual_from: at(-5), status: "now", level: 3, old: false, total: 7, unread: 0, warnings: [warn], all: null, all_more: 0 };
check(real && JSON.stringify(Object.keys(real).sort()) === JSON.stringify(Object.keys(base).sort()) && Object.keys(warn).every((k) => k in real.warnings[0]), "the made-up answers below have what the backend really sends");
el.data.settings = { ...el.data.settings, warn_country: "UK", dno: "SP", dno_postcode: "EH14 2BN" };
const view = (o) => { el.live.warnings = { ...base, ...o }; };

view({}); show("weather");
const tabs = [...R.querySelectorAll("[data-tab]")].map((b) => b.dataset.tab);
check(tabs.indexOf("weather") === tabs.indexOf("powercuts") + 1 && tabs.includes("powercuts") && R.querySelector('[data-tab="weather"]').textContent.includes("Weather"), "on: the tab, just after Power cuts");
check(/A weather warning is in force for your home: Amber/.test(text()) && /01-01-2027 11:22(?!:)/.test(text()) && /From01-01-2027 15:00/.test(text()) && /Until01-01-2027 23:00/.test(text()) && /Issued31-12-2026 09:15(?!:)/.test(text())
  && /Issued byUK Met Office/.test(text()) && /In force now/.test(text()) && /whole list for United Kingdom: 7/.test(text()), "one in force: its level as the Met Office says it, its times, who issued it and when");
check(!R.querySelector("main img, main script, main [data-warning] b b, main li i") && text().includes("Very <b>windy</b>") && text().includes("<img src=x>") && text().includes("Some <i>delays</i>"), "the weather service's words are escaped");
check(/Time delays between this website and the www\.meteoalarm\.org website are possible\./.test(text()) && [...R.querySelectorAll("main a")].some((a) => a.href === "https://www.meteoalarm.org/"), "what MeteoAlarm asks to be shown: the note about delays and the link");
check([...R.querySelectorAll("main .tbl tr")].every((r) => r.querySelector("th[scope=row]")), "each figure's label is its row's heading");
view({ country: "FR", name: "France", status: "ahead", warnings: [{ ...warn, begun: false, updated: true, height: true, where_more: 4, onset: null, expires: null }], regions: ["Paris"] }); show("weather");
check(/A weather warning is coming for your home: Orange/.test(text()) && /To come/.test(text()) && /Updated31-12-2026/.test(text()) && [...R.querySelectorAll("[data-warning] .chip")].map((x) => x.textContent.trim()).join() === "Orange,Wind,To come,Updated" && /and 4 more/.test(text()) && /some heights only/.test(text()) && /Region: Paris/.test(text()) && !/From\d/.test(text()) && !/Until\d/.test(text()),
  "one to come elsewhere: orange, updated, at some heights, no time given");
for (const [level, word] of [[2, "Yellow"], [4, "Red"]]) { view({ level, warnings: [{ ...warn, level }] }); show("weather"); check(new RegExp(`your home: ${word}`).test(text()), word); }
view({ warnings: [{ ...warn, type: 99, web: "javascript:alert(1)", headline: warn.event, description: "", instruction: "", impacts: [] }] }); show("weather");
check(!R.querySelector('main a[href^="javascript"]') && !/More from the weather service/.test(text()) && !/What to/.test(text()) && (text().match(/Amber wind warning/g) || []).length === 1, "an address that is no web page is no link, and nothing is said twice or left empty");
const KINDS = { 1: ["Wind", "weather-windy"], 2: ["Snow and ice", "snowflake-alert"], 3: ["Thunderstorms", "weather-lightning"], 4: ["Fog", "weather-fog"], 5: ["High temperatures", "thermometer-high"], 6: ["Low temperatures", "thermometer-low"],
  7: ["Coast", "waves"], 8: ["Forest fire", "pine-tree-fire"], 9: ["Avalanches", "image-filter-hdr"], 10: ["Rain", "weather-pouring"], 12: ["Flooding", "home-flood"], 13: ["Rain and flooding", "weather-pouring"], 99: [null, "alert"] };
view({ warnings: Object.keys(KINDS).map((k) => ({ ...warn, id: `K${k}`, type: +k })) }); show("weather");
const drawn = Object.keys(KINDS).map((k) => { const c = R.querySelector(`[data-warning="K${k}"]`), chips = [...c.querySelectorAll(".chip")].map((x) => x.textContent.trim()); return [chips.length === 3 ? chips[1] : null, c.querySelector("ha-icon").getAttribute("icon").slice(4)]; });
check(JSON.stringify(drawn) === JSON.stringify(Object.values(KINDS)), "each kind of weather by its own name and sign " + JSON.stringify(drawn));
view({}); show("weather");
check(/Area\s?Fife, <img src=x>(?! and)/.test(text()) && /What to expect ?Some <i>delays/.test(text()) && /What to do\s?Stay in/.test(text()) && [...R.querySelectorAll("[data-warning] a")].map((a) => `${a.textContent} ${a.href}`).join() === `More from the weather service ${warn.web}`,
  "where it is for, what to expect and to do, and the service's own page");
check(/Source: EUMETNET/.test(text()) && /MeteoAlarm/.test(text()), "the credit MeteoAlarm's terms ask for");
check(/Home Assistant/.test(R.getElementById("wx-status").textContent) && !/typed/.test(R.getElementById("wx-status").textContent), "for the home's place as Home Assistant has it");
view({ typed: true }); show("weather"); check(/typed in Settings/.test(R.getElementById("wx-status").textContent), "or for the place typed");
view({ warnings: [2, 3, 4, 9].map((l) => ({ ...warn, id: `L${l}`, level: l, event: "", headline: `Only a headline ${l}` })) }); show("weather");
const hex = (c) => "#" + c.match(/\d+/g).slice(0, 3).map((n) => (+n).toString(16).padStart(2, "0")).join("");
check([2, 3, 4, 9].map((l) => { const c = R.querySelector(`[data-warning="L${l}"]`); return hex(c.style.borderLeftColor) + hex(c.querySelector(".chip ha-icon").style.color); }).join() === ["#e0b000", "#f57c00", "#d32f2f", "#e0b000"].map((c) => c + c).join()
  && [2, 3, 4, 9].every((l) => R.querySelector(`[data-warning="L${l}"] b`).textContent === `Only a headline ${l}`), "the colour of each level, and the headline where there is no event");
check(R.querySelector('[data-act="warnings-refresh"]').textContent === "Refresh now", "the button says what it does");
check(R.querySelector("main h2").textContent === "Weather warnings" && R.querySelector('main [data-act="open-setting"]').textContent === "Settings", "the title, and the way to the settings");
const evil = "<i class=evil>x</i>";
view({ name: evil, site: `https://x/"><i class=evil>`, regions: [evil], error: evil, asked: evil, received: evil, all: [{ ...warn, id: `"><i class=evil>`, event: evil }],
  warnings: [{ ...warn, id: `"><i class=evil>`, event: evil, headline: evil, sender: evil, sent: evil, onset: evil, expires: evil, where: [evil], description: evil, instruction: evil, impacts: [evil], web: `https://x/"><i class=evil>` }] }); show("weather");
check(!R.querySelector("i.evil") && (text().match(/<i class=evil>/g) || []).length >= 12, "every word of theirs is escaped");
view({ status: "clear", level: 0, warnings: [], total: 0 }); show("weather");
check(/No weather warnings for your home/.test(text()) && !R.querySelector("[data-warning]"), "none for the home");
view({ status: "clear", level: 0, warnings: [], old: true, error: "it <b>answered</b> 503", unread: 3 }); show("weather");
check(/not known whether/.test(text()) && !/No weather warnings for/.test(text()) && /failed: it <b>answered<\/b> 503/.test(text()) && /out of date/.test(text()) && /could not be read: 3/.test(text()), "an old list never says all is well; the failure and what could not be read are said");
check(!/day before it starts/.test(text()), "a full list: nothing about the day before");
view({ day_before: true, name: "Netherlands" }); show("weather");
check(/For Netherlands a warning is listed from the day before it starts/.test(text()), "a short list says that later ones are not in it yet");
view({ status: null, level: 0, received: null, next: null, warnings: [], total: 0 }); show("weather");
check(/No list received yet/.test(text()) && /Nothing received from MeteoAlarm for United Kingdom yet/.test(text()) && !/whole list/.test(text()), "nothing received yet");
view({ status: null, level: 0, outside: true, warnings: [] }); show("weather");
check(/Your home is not in United Kingdom/.test(text()) && /set in Home Assistant/.test(text()) && !/No weather warnings/.test(text()), "a home outside the country: said, never \"none\"");
view({ status: null, level: 0, outside: true, typed: true, warnings: [] }); show("weather");
check(/location typed in Settings is not in/.test(text()), "and where to correct a typed one");
view({ all: [warn, { ...warn, id: "FAR", level: 2, event: "Yellow fog warning" }], all_more: 12 }); show("weather");
check(/Every warning for United Kingdom \(7\)/.test(text()) && R.querySelectorAll('[data-warning="FAR"]').length === 1 && /And 12 more/.test(text()), "every warning in the country, the home's at the top");
view({ status: "clear", warnings: [], all: [], total: 0 }); show("weather");
check(/None in the list/.test(text()), "none in the whole country");
view({}); show("weather"); R.querySelector('[data-act="open-setting"][data-k="warn_country"]').click(); await sleep(60);
check(el.tab === "settings" && !R.querySelector('.setpane[data-sub="backup"]').hidden, "its button opens the settings");

// Settings: the button waits for its minute; pressed, the time changes in place and what is typed stays
view({}); show("settings");
const box = () => R.getElementById("warn-box"), btn = () => R.querySelector('[data-act="warnings-refresh"]');
check(/Last received from MeteoAlarm for United Kingdom: 01-01-2027 11:22/.test(box().textContent) && !btn().disabled && /at most once a minute/.test(box().textContent), "when a list was last received, and Refresh");
view({ manual_from: at(40) }); el._wxPatch(); check(btn().disabled, "within a minute of the last look: the button waits");
view({ busy: true }); el._wxPatch(); check(btn().disabled, "and while the list is read");
view({}); el._wxPatch();
R.getElementById("st-warn_place").value = "typed";
answer = { ...base, received: "2027-01-01T11:59:00+00:00", manual_from: at(60) };
btn().click(); await sleep(30);
check(sent.includes("homepower/warnings/refresh") && /11:59/.test(box().textContent) && btn().disabled && R.getElementById("st-warn_place").value === "typed", "pressed: the new time, the button waiting, the form as it was");
view({}); el._wxPatch(); answer = new Error("less than a minute ago"); btn().click(); await sleep(30);
check(R.getElementById("warn-msg").textContent === "less than a minute ago" && !btn().disabled, "refused: the reason, and the button back");
const same = btn(); el._wxPatch(); check(btn() === same, "nothing changed: not drawn again");
// the same button on the tab
view({}); show("weather"); answer = new Error("less than a minute ago"); btn().click(); check(btn().disabled, "on the tab, pressed: it waits"); await sleep(30);
check(R.getElementById("warn-msg").textContent === "less than a minute ago" && !btn().disabled, "refused on the tab: the reason, and the button back");
answer = { ...base, status: "clear", warnings: [], received: "2027-01-01T12:34:00+00:00", manual_from: at(60) }; btn().click(); await sleep(30);
check(/No weather warnings for your home/.test(text()) && /12:34/.test(text()) && btn().disabled && !R.getElementById("warn-msg").textContent, "read: the new list on the tab, the button waiting its minute");
el.remove();
console.log(failures ? `${failures} FAILED` : "all ok"); process.exit(failures ? 1 : 0);
