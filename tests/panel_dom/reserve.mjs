// The backup reserve on each battery's card (#788): shown, dragged or typed, sent only on Set, and kept through the page's redraws.
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(process.argv[2] || path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event", "window"]) globalThis[k] = k === "window" ? w : w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=r`); await customElements.get("homepower-panel").ready;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };
const clone = (x) => JSON.parse(JSON.stringify(x));

const R = (level, more = {}) => ({ level, lo: 0, hi: 100, step: 1, on: null, can_switch: false, raised: null, locked: "", note: "", ...more });
const have = { a: R(20, { lo: 5, hi: 90, note: "Goes in ones." }), sw: R(100, { on: false, can_switch: true }), held: R(10, { raised: 60, locked: "In use by HomePower" }), un: R(null, { locked: "Add your login", login: "anker" }), swl: R(30, { on: true, note: "Log in to switch it off", login: "anker" }) };
const get = clone(payload.get), dev = get.devices[0], ids = ["a", "sw", "held", "un", "swl", "none"];
get.devices = ids.map((id) => ({ ...clone(dev), device_id: id, name: "Battery <" + id + ">", driver: "anker" }));
get.live.anker_app = { login: false, username: "", server: "eu", error: "", auth_failed: false, read_at: null, batteries: {}, others: [] };
get.live.devices = Object.fromEntries(ids.map((id) => [id, { online: true, soc: 50, power_w: 0 }]));
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const sent = []; let refuse = null, slow = 0, reads = 0, gone = false;
el.hass = { language: "en", states: {}, connection: { subscribeMessage: () => Promise.resolve(() => {}) }, callWS: async (m) => {
  if (m.type === "homepower/get") return clone(get);
  if (m.type === "homepower/reserves") { reads++; if (gone) throw new Error("no"); return { reserves: clone(have) }; }
  if (m.type === "homepower/device/reserve") {
    sent.push(clone(m)); if (slow) await wait(slow); if (refuse) throw refuse;
    const r = have[m.device_id]; if (m.on === false) r.on = false; else { r.level = m.level; if (r.can_switch) r.on = true; }
    return { reserve: clone(r) };
  }
  if (m.type === "homepower/anker/save") { have.un = R(20); return { ...get.live.anker_app, login: true }; }
  return {};
} };
await wait(150);
const sr = el.shadowRoot, q = (s) => sr.querySelector(s), box = (id) => q(`[data-rsv="${id}"]`), txt = (id) => box(id).textContent.replace(/\s+/g, " ").trim();
const click = async (s) => { q(s).dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(20); };
const put = (s, v) => { const e = q(s); e.value = v; e.dispatchEvent(new w.Event("input", { bubbles: true, composed: true })); };
const again = () => { el._lastHtml = null; el._render(); };
const set = (id) => q(`[data-act="reserve-set"][data-id="${id}"]`);
await click('[data-tab="inverters"]'); await wait(50);

must("each battery with a reserve shows it, one with none does not", /20%/.test(txt("a")) && /Off/.test(txt("sw")) && /10%/.test(txt("held")) && !box("none"), txt("a"));
must("nothing to send until it is changed", set("a").disabled && q('[data-act="reserve-undo"][data-id="a"]').hidden);
must("one in use, or with no login, has no handle and says why", !q('[data-rsvr="held"]') && /In use by HomePower/.test(txt("held")) && /60%/.test(txt("held")) && /Add your login/.test(txt("un")));
must("a battery's name is escaped", !q(".rsv a") && q('[data-rsvr="a"]').getAttribute("aria-label").includes("<a>"));

q('[data-rsvr="a"]').dispatchEvent(new w.Event("pointerdown", { bubbles: true, composed: true }));
const held = q('[data-rsvr="a"]');
put('[data-rsvr="a"]', "40"); again();
must("while the handle is held the page is not redrawn, and the figure and bar follow it", q('[data-rsvr="a"]') === held && q('[data-rsvn="a"]').value === "40" && box("a").querySelector(".kp").style.width === "40%");
w.dispatchEvent(new w.Event("pointerup")); again(); await wait(90);      // (drawn a moment after the finger is up: #1116)
must("let go, it stays where it was put", q('[data-rsvr="a"]') !== held && q('[data-rsvr="a"]').value === "40" && !set("a").disabled && !sent.length);
put('[data-rsvn="a"]', "70");
must("typed, the handle follows, and a level above the charge is pointed out", q('[data-rsvr="a"]').value === "70" && !box("a").querySelector(".rsvup").hidden);
await click('[data-act="reserve-undo"][data-id="a"]');
must("undo puts it back", q('[data-rsvn="a"]').value === "20" && !sent.length);
for (const v of ["95", "", "7.5"]) { put('[data-rsvn="a"]', v); await el._reserveSet("a", false); }
must("a level the battery does not take is not sent", !sent.length && /from 5 to 90/.test(txt("a")), txt("a"));
put('[data-rsvn="a"]', "35");
q('[data-rsvn="a"]').dispatchEvent(Object.assign(new w.Event("keydown", { bubbles: true, composed: true, cancelable: true }), { key: "Enter" })); await wait(30);
must("Enter sends what was typed", JSON.stringify(sent) === JSON.stringify([{ type: "homepower/device/reserve", device_id: "a", level: 35 }]) && /Set to 35%/.test(txt("a")) && set("a").disabled, JSON.stringify(sent));

must("one that is off can be set as it is", !set("sw").disabled && /switched off in the battery/.test(txt("sw")));
put('[data-rsvr="sw"]', "30"); await click('[data-act="reserve-set"][data-id="sw"]');
must("a level switches it on", have.sw.on && have.sw.level === 30 && /30%/.test(txt("sw")));
await click('[data-act="reserve-off"][data-id="sw"]');
must("and it can be switched off", sent.at(-1).on === false && !("level" in sent.at(-1)) && /Switched off/.test(txt("sw")));
refuse = new Error("The battery said no"); put('[data-rsvn="a"]', "50"); await click('[data-act="reserve-set"][data-id="a"]');
must("a refusal is said, and what was typed stays", /The battery said no/.test(txt("a")) && q('[data-rsvn="a"]').value === "50");
await el._reserveSet("nope", false);
refuse = null; slow = 60; const before = sent.length;
put('[data-rsvn="a"]', "55"); el._reserveSet("a", false); await wait(5); el._reserveSet("a", false); again();
must("while it is being sent it is not sent twice", sent.length === before + 1 && set("a").disabled && /Sending/.test(txt("a")));
put('[data-rsvn="a"]', "60"); el._reserveUndo("a"); put('[data-rsvn="a"]', "60");
must("nor after moving it again", set("a").disabled && /Sending/.test(txt("a")));
await wait(90); slow = 0;
must("then that is kept, to be set", q('[data-rsvn="a"]').value === "60" && !set("a").disabled && /Set to 55%/.test(txt("a")), txt("a"));
await click('[data-act="reserve-undo"][data-id="a"]');

const n = reads; el._reservesDue(); await wait(10);
must("read again only after a minute", reads === n);
el._rsvAt = Date.now() - 61000; have.held.level = 15; Object.assign(have.sw, { on: false, level: 5, lo: 6 }); el._reservesDue(); el._loadReserves(); await wait(30);
must("then once, and shown", reads === n + 1 && /15%/.test(txt("held")), txt("held"));
must("one that is off starts at a level it can be switched on at", q('[data-rsvn="sw"]').value === "6" && q('[data-rsvr="sw"]').value === "6");
await click('[data-act="reserve-set"][data-id="sw"]');
must("and is sent that", sent.at(-1).level === 6 && have.sw.on === true, JSON.stringify(sent.at(-1)));
gone = true; await el._loadReserves(); again();
must("a read that fails leaves what was shown", /15%/.test(txt("held")));
gone = false; again();
const login = (id) => q(`[data-rsv="${id}"] [data-act="anker-login"]`);
must("where the login is missing the card offers it, and nowhere else", login("un") && login("swl") && !login("a") && !login("held") && /Add your Anker login/.test(txt("un")) && !set("swl").closest(".rsv").querySelector('[data-act="reserve-off"]'));
login("un").dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); await wait(20);
q("#anker-user").value = "me@example.com"; q("#anker-pass").value = "pw";
await click('[data-act="anker-save"]'); await wait(50);
must("logged in from the card, the reserve is read at once", !q(".modal") && /20%/.test(txt("un")) && !login("un"), txt("un"));
process.exit(failures || process.exitCode ? 1 : 0);
