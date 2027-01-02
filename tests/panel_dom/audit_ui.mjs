// Second-audit panel checks: a hostile currency symbol is not injected, a refused delete stays on screen, a failed first load recovers.
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(process.argv[2] || path.join(HERE, "payload.json"), "utf8"));
const clone = (x) => JSON.parse(JSON.stringify(x));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
const alerts = []; globalThis.alert = (m) => alerts.push(m); globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=1`);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };
const evil = '<img src=x id=pwn onerror="window.PWN=1">';
const get = clone(payload.get); get.live.currency = evil; get.settings.currency = evil; get.live.savings = { today: 1.5, month: 3 };
const subs = [];
let fail = true, deleteError = "could not be handed back";
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, callWS: async (m) => {
  if (m.type === "homepower/get") { if (fail) throw new Error("still starting"); return clone(get); }
  if (m.type === "homepower/device/delete") throw new Error(deleteError);
  return {}; }, connection: { subscribeMessage: () => { subs.push(fail ? "refused" : "ok"); return fail ? Promise.reject(new Error("unknown command")) : Promise.resolve(() => {}); } } };
await wait(150);
must("the first load failed and says so", /Couldn't load/.test(el.shadowRoot.textContent));
fail = false; el._lastTry = 0; el._tick(true); await wait(150);
must("it retries by itself and recovers", el._loaded === true && !/Couldn't load/.test(el.shadowRoot.textContent), String(el._loadError));
{   // one read lost later on (#1452): the page stays, with what was typed on it, says so, and the next one clears that
  el.tab = "settings"; el._lastHtml = null; el._render();
  const box = () => el.shadowRoot.getElementById("st-backup_reserve_pct"); box().value = "37"; box().dispatchEvent(new w.Event("input", { bubbles: true }));
  fail = true; el._keepForm = true; await el._reload(); el._keepForm = false;
  must("a read lost on a loaded page: it stays and says so", box() && box().value === "37" && /Couldn't load HomePower: still starting/.test(el.shadowRoot.textContent), box() && box().value);
  fail = false; el._lastTry = 0; el._tick(true); await wait(150);
  must("... and the next read clears that, what was typed still there", box().value === "37" && !el._loadError && !/Couldn't load/.test(el.shadowRoot.textContent), box().value);
  el.tab = "overview"; el._lastHtml = null; el._render();
}
must("after recovering it subscribes to the live feed", subs.at(-1) === "ok" && !!el._unsub, JSON.stringify(subs));
{   // while the first data is on its way the page shows the sidebar button and 'Loading', never a blank page
  const slow = document.createElement("homepower-panel"); document.body.appendChild(slow);
  slow.hass = { states: {}, callWS: () => new Promise(() => {}), connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
  const shell = slow.shadowRoot.textContent;
  must("before anything has loaded it shows a loading page at once", /Loading HomePower/.test(shell) && !!slow.shadowRoot.querySelector("ha-menu-button"), shell);
  await wait(100);
  must("with the panel's code loaded and the data still coming it still says Loading", /Loading HomePower/.test(slow.shadowRoot.textContent) && !!slow.shadowRoot.querySelector("ha-menu-button"));
  slow.remove();
}
{   // a tab that throws while drawing shows what went wrong instead of a blank page, and the tabs stay usable
  const orig = el._insightsView; el._insightsView = () => { throw new Error("boom in insights"); };
  const errs = []; const ce = console.error; console.error = (...a) => errs.push(a.join(" "));
  el.tab = "insights"; el._lastHtml = null; el._render(); el._lastHtml = null; el._render();
  console.error = ce;
  const t = el.shadowRoot.getElementById("app").textContent;
  must("a drawing error shows a message, not a blank page", /could not be shown/.test(t) && /boom in insights/.test(t) && !!el.shadowRoot.querySelector('[data-tab="overview"]'), t.slice(0, 200));
  must("and it is logged once, not on every refresh", errs.length === 1, String(errs.length));
  el._insightsView = orig;
}
el.tab = "overview"; el._render();
must("a hostile currency symbol is not injected into the overview", el.shadowRoot.querySelectorAll("#pwn").length === 0);
{   // keys and tokens are not logins: a browser must not fill a saved username and password into them (Edge put them into the
    // Pushover user key and the grid-event entity before it): every password field says new-password, a login's too: the one saved for this address is Home Assistant's own (#1124)
  el.tab = "settings"; el._render();
  const pw = [...el.shadowRoot.querySelectorAll('input[type="password"]')];
  must("Settings' secret fields are kept out of the browser's saved logins", pw.length >= 2 && pw.every((i) => i.getAttribute("autocomplete") === "new-password"),
    pw.map((i) => `${i.id}:${i.getAttribute("autocomplete")}`).join(" "));
  const FRONT = path.join(HERE, "..", "..", "custom_components", "homepower", "frontend");
  const bad = fs.readdirSync(FRONT).filter((f) => f.endsWith(".js")).flatMap((f) =>
    (fs.readFileSync(path.join(FRONT, f), "utf8").match(/<input type="password"[^>]*>/g) || [])
      .filter((tag) => !/autocomplete="new-password"/.test(tag)).map((tag) => `${f}: ${tag.slice(0, 60)}`));
  must("every password field in the panel is kept out of saved logins (#1124)", bad.length === 0, bad.join(" | "));
}
el.tab = "inverters"; el._render();
const id = (get.devices[0] || {}).device_id;
if (id) {
  el._batteryModal(get.devices[0], false); await wait(30);
  el.shadowRoot.querySelector('[data-act="del-battery"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
  await wait(80);
  must("a refused delete keeps the dialog open and shows why", !!el._modal && /handed back/.test(el.shadowRoot.getElementById("modal").textContent), el.shadowRoot.getElementById("modal").textContent.slice(-120));
} else must("a battery exists to test delete", false);
// the timeline's "now" is Home Assistant's time, not the browser's
{   // a log line from another day says which day; one of today only its time (#773)
  const at = (h) => new Date(Date.now() - h * 3600e3).toISOString(), was = el._hass, Real = Date;
  globalThis.Date = class extends Real { constructor(...a) { super(...(a.length ? a : ["2026-12-24T12:00:00Z"])); } static now() { return Real.parse("2026-12-24T12:00:00Z"); } };
  try {
    el._hass = { ...el._hass, config: { time_zone: "Pacific/Auckland" } };       // 25 December, 01:00 there
    const [now, before] = [el._logTime(at(0.5)), el._logTime(at(2))];
    must("a log line of today is only a time", /^\d\d:\d\d:\d\d$/.test(now) || /^\d\d:\d\d:\d\d\s?[AP]M$/i.test(now), now);
    must("one of the day before on the home's clock names the day", /Thu/.test(before) && /24/.test(before), before);
    must("a line with no time shows none", el._logTime("junk") === "");
    // yesterday is the calendar's day before, also 00:30 after the clocks went forward (24 hours earlier is the day before that, #774)
    const haNow = el._haNow, back = Real.prototype.getTime;
    el._haNow = () => { const d = new Real(2026, 2, 30, 0, 30); d.getTime = () => back.call(d) - 3600e3; return d; };      // a 23-hour Sunday, wherever this runs
    const segs = el._segmentsToday({ start: "23:00", end: "06:00", days: [6], all_day: false });
    must("Sunday's overnight schedule shows its Monday morning", JSON.stringify(segs) === "[[0,6]]", JSON.stringify(segs));
    el._haNow = haNow;
  } finally { globalThis.Date = Real; el._hass = was; }
}
const probe = (tz) => { el._hass = { ...el._hass, config: { time_zone: tz } }; const n = el._haNow(); return n.getHours(); };
const hourIn = (tz) => +new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "2-digit", hourCycle: "h23" }).format(new Date());
must("the clock follows Home Assistant's time zone", probe("Pacific/Auckland") === hourIn("Pacific/Auckland") && probe("America/Los_Angeles") === hourIn("America/Los_Angeles"));
must("an unknown time zone falls back instead of failing", typeof probe("Not/AZone") === "number");
process.exit(failures || process.exitCode ? 1 : 0);
