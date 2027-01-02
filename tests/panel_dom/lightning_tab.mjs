// Lightning (#1429): the tab is there, after Weather warnings, only once it is switched on; what it says for each answer; the map from
// what the backend really sends, asked for when there is something new, each source drawn on its own; Settings' part, without a redraw.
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
await import(`${PANEL}?v=lt`); await customElements.get("homepower-panel").ready;
const clone = (x) => JSON.parse(JSON.stringify(x)), sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const real = payload.get.live.lightning, full = payload.lightning_map;                       // as the backend really sends them
payload.get.live.lightning = null; Object.assign(payload.get.settings, { lightning: false, lightning_notify: false, lightning_km: 30 });      // off to begin with
let failures = 0, answer = full;
const asked = [];
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    if (m.type === "homepower/get") return clone(payload.get);
    if (m.type === "homepower/lightning/map") { asked.push(m.outline); if (answer instanceof Error) throw answer; const a = clone(answer); if (!m.outline) delete a.outline; return a; }
    return {};
  } };
await sleep(200);
const R = el.shadowRoot, text = () => R.querySelector("main").textContent.replace(/\s+/g, " ");
const show = async (tab) => { el.tab = tab; el._lastHtml = null; el._render(); await sleep(10); };
const click = async (q) => { R.querySelector(q).dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await sleep(10); };

check(!R.querySelector('[data-tab="lightning"]'), "off: no tab");
await show("lightning");
check(/Switch on the Lightning tab and save/.test(text()) && !asked.length, "drawn all the same (kept as the last tab): how to start, nothing asked");
await show("settings");
const box = () => R.getElementById("lightning-box"), sec = box().closest(".card");
check(/Switch on the Lightning tab/.test(box().textContent) && ["lightning", "lightning_notify", "lightning_km"].every((k) => R.getElementById("st-" + k)), "Settings, off: the three settings, and how to start");
check(/Blitzortung does not allow/.test(sec.textContent) && /location is not sent/.test(sec.textContent) && /do not rely on this for your safety/.test(sec.textContent), "where messages come from, what is sent, and that it is no safety warning");

const near = { km: 21, wind: 5, from: "2027-01-01T11:20:00+00:00", to: "2027-01-01T11:25:00+00:00" }, strike = { km: 18, wind: 7, at: "2027-01-01T11:31:12+00:00" };
const base = { km: 30, notify: true, map_km: 300, site: "https://view.eumetsat.int", blitz_site: "https://www.blitzortung.org", seen: true, until: "2027-01-01T11:25:00+00:00", error: "", asked: "2027-01-01T11:33:00+00:00", old: false,
  near, blitz: true, strikes: 4, strike, place: 1, rev: "a" };
check(real && JSON.stringify(Object.keys(real).sort()) === JSON.stringify(Object.keys(base).sort()) && JSON.stringify(Object.keys(real.near)) === JSON.stringify(Object.keys(near)) && JSON.stringify(Object.keys(real.strike)) === JSON.stringify(Object.keys(strike)),
  "the made-up answers below have what the backend really sends");
const view = (o) => { el.live.lightning = { ...base, ...o }; };
el.data.settings = { ...el.data.settings, lightning: true };
view({}); el._ltPatch();
check(/Satellite pictures received up to 01-01-2027 11:25(?!:)/.test(box().textContent), "Settings: where it stands, put in without a redraw");
const was = box().firstChild; el._ltPatch(); check(box().firstChild === was, "and left alone while it is the same");

await show("lightning");
const tabs = [...R.querySelectorAll("[data-tab]")].map((b) => b.dataset.tab);
check(tabs.indexOf("lightning") === tabs.indexOf("weather") + 1 && tabs.includes("weather"), "on: the tab, just after Weather");
check(/Lightning in the last hour/.test(text()) && /\(Blitzortung\)about 18 km to the north-west, at 01-01-2027 11:31\. Strikes in the last hour: 4/.test(text()) && /\(satellite\)about 21 km to the south-west, between 01-01-2027 11:20 and 01-01-2027 11:25/.test(text()), "the nearest from each source, apart");
check(JSON.stringify(asked) === "[true]" && R.querySelectorAll("#lt-strikes path").length === full.strikes.length && full.strikes.length === 1 && R.querySelectorAll("#lt-flashes rect").length === full.flashes.length && full.flashes.length === 2, "the map: asked for once, each strike and each flash on it");
check(R.querySelector(".mcoast").getAttribute("d").length > 500 && R.querySelector(".mtowns"), "with the coast");
const num = (q, a) => +R.querySelector(q).getAttribute(a), ring = () => num("#lt-within", "r");
check(Math.abs(ring() - 30 * 6) < 0.1, "the distance for messages as a ring, to scale: 30 of the 50 km shown");
const [fx, fy] = full.flashes[0], rect = R.querySelector("#lt-flashes rect");
check([...R.querySelectorAll("#lt-flashes rect")].some((r) => Math.abs(+r.getAttribute("x") + +r.getAttribute("width") / 2 - (300 + fx * 6)) < 0.3 && Math.abs(+r.getAttribute("y") + +r.getAttribute("height") / 2 - (300 - fy * 6)) < 0.3), "a flash where it was: east to the right, north up");
check(/Lightning strikes by Blitzortung\.org and contributors \(CC BY-SA 4\.0\)/.test(text()) && [...R.querySelectorAll("main a")].map((a) => a.href).join() === "https://www.blitzortung.org/,https://view.eumetsat.int/" && /not a safety warning/.test(text()), "both sources credited, and that it is no safety warning");
await show("lightning"); check(asked.length === 1, "drawn again with nothing new: not asked again");
await click('[data-act="lightning-zoom"][data-km="200"]');
check(Math.abs(ring() - 45) < 0.1 && R.querySelector('[data-km="200"]').getAttribute("aria-pressed") === "true" && asked.length === 1 && [...R.querySelectorAll(".mtowns text")].some((t) => t.textContent === "Glasgow"), "another zoom: drawn from what is here, with its towns");
await click('[data-act="lightning-satellite"]');
check(!R.querySelector("#lt-flashes rect") && R.querySelectorAll("#lt-strikes path").length === 1 && /Show satellite flashes/.test(text()), "the satellite's flashes hidden, the strikes left");
await click('[data-act="lightning-satellite"]'); check(R.querySelectorAll("#lt-flashes rect").length === 2, "and back");

answer = { ...full, flashes: [[10, 0, 3], [20, 0, 40], [30, 0, 100], [299, 299, 5]], strikes: [[0, 10, 14], [0, 20, 15], [0, 30, 60]] };
view({ rev: "b" }); await show("lightning");
check(JSON.stringify(asked) === "[true,false]" && R.querySelector(".mcoast").getAttribute("d").length > 500, "something new: asked for, the coast kept");
check([...R.querySelectorAll("#lt-flashes rect")].map((r) => r.getAttribute("fill")).join() === "#7e8a97,#f57c00,#d32f2f" && [...R.querySelectorAll("#lt-strikes path")].map((r) => r.getAttribute("fill")).join() === "#7e8a97,#f57c00,#d32f2f", "coloured by age, the newest on top, none outside the map");
view({ rev: "b", place: 2 }); await show("lightning"); check(asked[2] === true && asked.length === 3, "the home moved: another coast");
answer = new Error("no <b>luck</b>"); view({ rev: "c", place: 2 }); await show("lightning");
check(/no <b>luck<\/b>/.test(text()) && R.querySelector(".mcoast"), "a failure is said, over the map as it was");
await show("lightning"); check(asked.length === 4, "and not asked again at once");
answer = full; el._ltFailed = 0; await show("lightning"); check(asked.length === 5 && !/luck/.test(text()), "then it is well again");
answer = { ...full, outline: { coast: [], borders: [], places: [["<img src=x>", 60, 60, 1], ["Hidden", 61, 60, 2], ["Edge", 190, 50, 3], ["Far", 400, 0, 0]] } };
view({ place: 3, rev: "d" }); await show("lightning");
const names = [...R.querySelectorAll(".mtowns text")];
check(names.map((t) => t.textContent).join() === "<img src=x>,Edge" && !R.querySelector("main img") && names[1].getAttribute("text-anchor") === "end", "town names: escaped, none over another, none outside, turned inwards at the edge");

view({ near: null, strike: null, strikes: 0 }); await show("lightning");
check(/No lightning seen in the last hour within 300 km/.test(text()) && (text().match(/None in the last hour/g) || []).length === 2, "none");
view({ near: null, strike: null, strikes: 0, blitz: false, old: true, error: "no answer", notify: false }); await show("lightning");
check(/It is not known whether/.test(text()) && /integration is not set up/.test(text()) && /more than half an hour old/.test(text()) && /failed: no answer/.test(text()) && /Messages are off/.test(text()) && !R.getElementById("lt-within"), "nothing recent from anyone: not said to be none");
view({ near: null, strike: null, strikes: 0, blitz: false, until: null, old: true }); await show("lightning"); check(/No satellite picture received yet/.test(text()) && !R.querySelector("#lt-status table"), "nothing yet");
view({ near: null, seen: false, until: null, old: true }); await show("lightning"); check(/does not see your home/.test(text()) && /Lightning in the last hour/.test(text()) && !/Nearest flash/.test(text()), "beyond the satellite's sight: strikes only");
view({ near: { ...near, km: 2 }, km: 180 }); el._ltKm = null; await show("lightning"); check(/over or beside your home, between/.test(text()) && /Blitzortung/.test(text()) && R.querySelector('[data-km="300"]').getAttribute("aria-pressed") === "true", "overhead; a long distance starts with the whole map");
// moved by hand, like the Power cuts map (#1432)
view({ km: 30 }); el._ltKm = 50; el._ltAt = null; await show("lightning");
const svg = () => R.getElementById("lt-svg"), send = (type, x, y, o) => { const e = new w.MouseEvent(type, { bubbles: true, composed: true, cancelable: true, clientX: x, clientY: y, ...o }); for (const [k, v] of Object.entries({ pointerId: 1, deltaY: 0, deltaMode: 0, ...o })) if (!(k in e)) Object.defineProperty(e, k, { value: v }); svg().dispatchEvent(e); };
globalThis.window = w; const held = svg(); send("pointerdown", 300, 300); send("pointermove", 360, 300);
check(el._ltView().cx === -10 && num("#lt-within", "cx") === 360 && svg() === held && R.querySelector(".mhome").getAttribute("d").startsWith("M360 "), "dragged: the home, the rings and the lightning go with it");
send("pointerup", 360, 300); await sleep(80); check(![...R.querySelectorAll('[data-act="lightning-zoom"]')].some((b) => b.getAttribute("aria-pressed") === "true"), "none of the distances is on then");
send("wheel", 300, 300, { deltaY: -50, ctrlKey: true }); check(el._ltView().R === 25, "two fingers on a touch pad: small steps count for more"); await sleep(280);
for (let i = 0; i < 12; i++) { send("wheel", 300, 300, { deltaY: 250 }); } check(el._ltView().R === 300, "out to all there is"); for (let i = 0; i < 9; i++) { send("pointerdown", 300, 300); send("pointermove", 0, 300); send("pointerup", 0, 300); }
check(el._ltView().cx === 150 && !/NaN/.test(svg().innerHTML), "and no further than there is a coast"); send("wheel", 300, 300, { deltaY: -9e3 }); send("wheel", 300, 300, { deltaY: -9e3 }); await sleep(280); check(!R.querySelector(".mhome"), "the home out of sight: not drawn at the edge");
await click('[data-act="lightning-zoom"][data-km="100"]'); check(el._ltView().cx === 0 && el._ltView().R === 100, "a button: the home in the middle again");
console.log(failures ? `${failures} failed` : "all passed"); process.exit(failures ? 1 : 0);
