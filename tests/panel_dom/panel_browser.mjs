// The panel in a real browser (headless Chromium): served over HTTP with a proper module MIME type, loaded with a ?v= tag the way
// Home Assistant loads it, fed the real backend payloads. Checks every part loads, there are no console errors, every tab renders,
// and takes a screenshot of each tab.
// Needs: npm install playwright && npx playwright install chromium; payload.json from tests/ha_harness/dump_panel_payload.py.
import fs from "fs";
import http from "http";
import path from "path";
import { fileURLToPath } from "url";
import { chromium } from "playwright";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONT = path.join(HERE, "..", "..", "custom_components", "homepower", "frontend");
const PAYLOAD = process.argv[2] || path.join(HERE, "payload.json");
const SHOTS = process.argv[3] || path.join(HERE, "shots");
fs.mkdirSync(SHOTS, { recursive: true });
const payload = JSON.parse(fs.readFileSync(PAYLOAD, "utf8"));

// make the one battery look like a managed EcoFlow one so the newer cards have something to show
const lv = payload.get.live;
const a = (lv.devices.a ||= {});
Object.assign(a, { why: null, measured_charge_w: 2700, charge_verdict: "works", awaiting_confirm: false,
  traces: [{ at: "2026-03-01T10:00:00", mode: "charge", ok: true, reaction_s: 40, peak_w: 2800 }],
  setting_changes: [{ at: "2026-03-01 10:00:00", key: "workMode", from: "TIMER_TASK", to: "SELF_CONSUMPTION" }],
  report: { sent: 6, worked: 5, avg_reaction_s: 40, charge_rate_w: 2700, follows_plan_pct: 88, verdict: "works", advice: "Control looks reliable: it reacts to commands and follows the plan." } });
const now = Date.now();
lv.plan_actual = { a: { match_pct: 88, rows: Array.from({ length: 48 }, (_, i) => [new Date(now - (48 - i) * 1800e3).toISOString(), i > 20 && i < 36 ? 2000 : null, i > 22 && i < 38 ? 1900 + (i % 5) * 40 : -150]) } };
lv.weather = { status: "raising the overnight target", tomorrow_c: -2, source: "weather entity (daily)", lately_c: 6, k_wh_per_degree: 800, days_learned: 14, extra_wh: 2100 };
lv.startup = "Started. Restored 2 learned charge rates, 3 command results.";

const types = { ".js": "text/javascript; charset=utf-8", ".json": "application/json", ".html": "text/html; charset=utf-8" };
const requests = [];
const server = http.createServer((req, res) => {
  const url = new URL(req.url, "http://x");
  requests.push({ path: url.pathname, query: url.search });
  if (url.pathname === "/") {
    res.writeHead(200, { "content-type": types[".html"] });
    return res.end(`<!doctype html><html><head><style>/* Home Assistant's default light theme, as the panel finds it there (without it a dialog has no background in the screenshots) */
      :root{--card-background-color:#fff;--primary-background-color:#fafafa;--secondary-background-color:#e5e5e5;--primary-text-color:#212121;--secondary-text-color:#727272;--primary-color:#03a9f4;--divider-color:rgba(0,0,0,.12)}</style></head><body style="margin:0;background:#fff"><script type="module">
      window.__calls = [];
      const get = ${JSON.stringify(payload.get)}, diag = ${JSON.stringify(payload.diag)}, preview = ${JSON.stringify(payload.preview)}, tariffs = ${JSON.stringify(payload.tariffs)}, cutsMap = ${JSON.stringify(payload.powercuts_map)};
      const reply = (m) => ({ "homepower/get": get, "homepower/diagnostics": diag, "homepower/preview": preview, "homepower/tariffs/compare": tariffs, "homepower/backups": { backups: [] }, "homepower/powercuts/map": cutsMap }[m.type] ?? {});
      await import("/homepower-panel.js?v=1.2.3-browser");
      const el = document.createElement("homepower-panel"); document.body.appendChild(el);
      el.hass = { states: {}, language: "en", callWS: async (m) => { window.__calls.push(m.type); window.__scanHosts = window.__scanHosts || [];
        if (m.type === "homepower/scan_ports" && m.wide) {
          return { host: m.host, address: m.host, wide: true, total: 10000, complete: true, counts: { open: 2, closed: 9998, "no answer": 0, skipped: 0 },
                   results: [{ port: 502, service: "Modbus TCP", state: "open", banner: "" }, { port: 4321, service: "", state: "open", banner: "EF" }] };
        }
        if (m.type === "homepower/scan_ports") {                      // first scan: all closed; the second: Modbus and a web page are open
          window.__scanHosts.push(m.host); const n = window.__scanHosts.length, st = (p, on) => (n > 1 && on ? "open" : "closed");
          return { host: m.host, address: m.host, results: [[22, "SSH", 0], [80, "HTTP", 1], [502, "Modbus TCP", 1], [1883, "MQTT", 0], [8883, "MQTT over TLS", 0]].map(([port, service, on]) => ({ port, service, state: st(port, on), banner: on && n > 1 && port === 80 ? "nginx" : "" })) };
        }
        return JSON.parse(JSON.stringify(reply(m))); },
                  connection: { subscribeMessage: (cb) => { setTimeout(() => cb(get.live), 20); return Promise.resolve(() => {}); } } };
      window.__panel = el; window.__ready = true;
    </script></body></html>`);
  }
  const file = path.join(FRONT, path.normalize(decodeURIComponent(url.pathname)).replace(/^[\\/]+/, ""));   // i18n/ too
  if (file.startsWith(FRONT + path.sep) && fs.existsSync(file) && fs.statSync(file).isFile()) {
    const send = () => { res.writeHead(200, { "content-type": types[path.extname(file)] || "application/octet-stream" }); res.end(fs.readFileSync(file)); };
    if (/^\/panel-/.test(url.pathname)) return void setTimeout(send, 700);     // a slow connection: the parts arrive late
    return send();
  }
  res.writeHead(404); res.end("not found");
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = `http://127.0.0.1:${server.address().port}/`;

let failures = 0;
const must = (name, ok, extra = "") => { console.log(ok ? "ok  " : "FAIL", name, ok ? "" : extra); if (!ok) failures++; };
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
const errors = [], dialogs = [];
page.on("dialog", (d) => { dialogs.push(d.message()); d.accept(); });      // the panel asks before Safe mode, Pause and similar
page.on("console", (m) => { if (["error", "warning"].includes(m.type())) errors.push(`${m.type()}: ${m.text()}`); });
page.on("pageerror", (e) => errors.push("pageerror: " + e.message));
page.on("requestfailed", (r) => errors.push("requestfailed: " + r.url()));
page.on("response", (r) => { if (r.status() >= 400) errors.push(`http ${r.status()}: ${r.url()}`); });

await page.goto(base);
await page.waitForFunction(() => window.__ready === true, null, { timeout: 15000 });
const early = await page.evaluate(() => { const r = window.__panel.shadowRoot; return { text: r.textContent, menu: !!r.querySelector("ha-menu-button") }; });
must("while the parts are still arriving the panel shows 'Loading' and the sidebar button, not a blank page", /Loading HomePower/.test(early.text) && early.menu, JSON.stringify(early));
await page.waitForFunction(() => window.__panel._loaded === true, null, { timeout: 15000 });

const parts = ["homepower-panel.js", "panel-util.js", "i18n/en.js", ...["overview", "charts", "schedules", "inverters", "details", "plan", "insights", "diag", "settings", "history", "flow", "meters", "sockets"].map((f) => `panel-${f}.js`)];
const fetched = new Set(requests.map((r) => r.path.slice(1)));
must("every part of the panel was fetched by the browser", parts.every((p) => fetched.has(p)), parts.filter((p) => !fetched.has(p)).join(", "));
must("every part was fetched with the version tag", requests.filter((r) => /^\/(panel-.*|homepower-panel|i18n\/[A-Za-z-]+)\.js$/.test(r.path)).every((r) => r.query === "?v=1.2.3-browser"), JSON.stringify(requests.filter((r) => r.query !== "?v=1.2.3-browser")));

const tabs = ["overview", "flow", "plan", "schedules", "inverters", "meters", "sockets", "powercuts", "weather", "insights", "diagnostics", "settings"];
for (const tab of tabs) {
  await page.evaluate(async (t) => { const p = window.__panel; p.tab = t; await p._tabLoad(); p._render(); }, tab);
  await page.waitForTimeout(150);
  const info = await page.evaluate(() => {
    const root = window.__panel.shadowRoot, app = root.getElementById("app");
    return { text: app.innerText, h: app.scrollHeight, cards: root.querySelectorAll(".card").length, svgs: root.querySelectorAll("svg").length,
             overflowX: document.documentElement.scrollWidth > document.documentElement.clientWidth + 2 };
  });
  must(`tab ${tab}: renders (${info.cards} cards, ${info.svgs} charts)`, info.cards > 0 && !/undefined|NaN|\[object Object\]/.test(info.text), (info.text.match(/.{0,40}(undefined|NaN|\[object Object\]).{0,40}/) || [""])[0]);
  await page.screenshot({ path: path.join(SHOTS, `${tab}.png`), fullPage: true });
  if (tab === "settings") {                                   // a close-up of the newer settings groups
    for (const [title, file, sub] of [["Cold weather", "settings-weather.png", "solar"]]) {
      await page.locator(`[data-act="settings-sub"][data-id="${sub}"]`).click();      // (its sub-tab shown first)
      const card = page.locator(".card", { has: page.locator("h2", { hasText: title }) }).first();
      if (await card.count()) await card.screenshot({ path: path.join(SHOTS, file) });
    }
    // the search (#718): typed as a person would, then a match on another sub-tab chosen: the setting is on the screen
    await page.locator("#set-q").pressSequentially("export price");
    await page.screenshot({ path: path.join(SHOTS, "settings-search.png") });
    await page.locator('#set-found button[data-k="export_price"]').click();
    await page.waitForTimeout(300);
    const at = await page.locator("#st-export_price").boundingBox();
    must("settings search: the match chosen is on the screen", at && at.y > 0 && at.y + at.height < 900, JSON.stringify(at));
    await page.screenshot({ path: path.join(SHOTS, "settings-found.png") });
    await page.locator("#set-q").fill("");
  }
}

// real clicks through the browser's own event system
// the Overview's power chart with an hour of readings: a battery, and the grid (dashed) with 20 minutes of no reading
await page.evaluate(() => {
  const p = window.__panel, now = Date.now(), id = p.data.devices[0].device_id;
  p._hist = { [id]: Array.from({ length: 720 }, (_, i) => ({ t: now - 3600e3 + i * 5000, p: 1500 * Math.sin(i / 90) })),
              __grid: Array.from({ length: 720 }, (_, i) => ({ t: now - 3600e3 + i * 5000, p: i > 300 && i < 540 ? null : 900 - 1800 * Math.cos(i / 60) })) };
  p._flowMinV = 60; p._flowBack = { key: "x", at: Date.now(), data: {} }; p.tab = "overview"; p._lastHtml = null; p._render();
});
const chart = page.locator(".card", { has: page.locator("h2", { hasText: "Power, last" }) }).first();
await chart.screenshot({ path: path.join(SHOTS, "overview-power-chart.png") });
const chartInfo = await page.evaluate(() => {
  const card = [...window.__panel.shadowRoot.querySelectorAll(".card")].find((c) => /Power, last/.test(c.textContent));
  const paths = [...card.querySelectorAll("svg path")].map((e) => ({ dash: e.getAttribute("stroke-dasharray"), moves: (e.getAttribute("d").match(/M/g) || []).length }));
  return { paths, legend: [...card.querySelectorAll(".legend .lg")].map((b) => b.textContent.trim()) };
});
must("power chart: a battery line and a dashed grid line broken at its gap, both in the legend",
  chartInfo.paths.length === 2 && chartInfo.paths.some((x) => x.dash && x.moves === 2) && chartInfo.paths.some((x) => !x.dash && x.moves === 1)
  && chartInfo.legend.includes("Grid"), JSON.stringify(chartInfo));
// the charge-level chart: a day of readings, charging overnight and running down in the evening
await page.evaluate(() => {
  const p = window.__panel, now = Date.now(), id = p.data.devices[0].device_id;
  p._hist[id] = Array.from({ length: 1440 }, (_, i) => ({ t: now - 86400e3 + i * 60e3, p: 0, s: Math.round(55 + 40 * Math.sin(i / 230)) }));
  p._socMinV = 1440; p._socBack = { key: "x", at: Date.now(), data: {} }; p.tab = "overview"; p._lastHtml = null; p._render();
});
const soc = page.locator(".card", { has: page.locator("h2", { hasText: "Charge level" }) }).first();
await soc.screenshot({ path: path.join(SHOTS, "overview-charge-level.png") });
must("charge-level chart: a line on a 0-100 % scale", await soc.evaluate((c) => c.querySelectorAll("svg path").length === 1 && /100%/.test(c.textContent)));
await page.evaluate(async () => { const p = window.__panel; await p._batteryDetails(p.data.devices[0].device_id); });
await page.waitForTimeout(300);
const sheetSoc = await page.evaluate(() => { const m = window.__panel.shadowRoot.getElementById("modal"); return { text: m.textContent, paths: m.querySelectorAll("svg path").length }; });
must("details sheet: a charge-level chart for the battery", /Charge level, last 24 hours/.test(sheetSoc.text) && sheetSoc.paths >= 1, JSON.stringify(sheetSoc).slice(0, 200));
await page.locator(".modal").first().screenshot({ path: path.join(SHOTS, "details-charge-level.png") });
await page.evaluate(() => window.__panel._closeModal());
await page.evaluate(() => { window.__panel.tab = "overview"; window.__panel._render(); });
await page.locator('[data-act="safe"]').first().click();
await page.waitForTimeout(100);
await page.locator('[data-tab="insights"]').first().click();
await page.waitForTimeout(300);
const onInsights = await page.evaluate(() => window.__panel.tab);
must("a real click on a tab switches to it", onInsights === "insights", onInsights);
const calls = await page.evaluate(() => window.__calls);
must("a real click on Safe mode asked for confirmation and reached the backend call", calls.includes("homepower/safe") && dialogs.some((d) => d.includes("Safe mode")), calls.join(",") + " | " + dialogs.join(" / "));

// the port-scan card, with real typing and real clicks
await page.evaluate(async () => { const p = window.__panel; p.tab = "diagnostics"; await p._tabLoad(); p._render(); });
await page.locator("#ps-host").fill("192.168.1.50");
await page.locator('[data-act="scan-ports"]').click();
await page.waitForFunction(() => window.__panel.shadowRoot.textContent.includes("Nothing is listening"), null, { timeout: 5000 });
await page.locator("#ps-host").fill("192.168.1.50");
await page.locator('[data-act="scan-ports"]').click();
await page.waitForFunction(() => window.__panel.shadowRoot.textContent.includes("Changed since"), null, { timeout: 5000 });
const portText = await page.evaluate(() => window.__panel.shadowRoot.textContent);
must("port scan: the second scan shows 502 and 80 open and what changed", portText.includes("2 open: 80 (HTTP), 502 (Modbus TCP)") && portText.includes("502 is now open") && portText.includes("nginx"));
await page.locator(".card", { has: page.locator("h2", { hasText: "Find local control ports" }) }).first().screenshot({ path: path.join(SHOTS, "diagnostics-ports.png") });
await page.locator("#ps-host").fill("192.168.1.50");
await page.locator('[data-act="scan-ports-wide"]').click();
await page.waitForFunction(() => window.__panel.shadowRoot.textContent.includes("Checked ports 1 to 10,000"), null, { timeout: 5000 });
const wideText = await page.evaluate(() => window.__panel.shadowRoot.textContent);
must("wide scan: real click, shows the open ports and the counts", wideText.includes("2 open: 502 (Modbus TCP), 4321") && wideText.includes("9,998 closed") && wideText.includes("wide scan"));
await page.locator(".card", { has: page.locator("h2", { hasText: "Find local control ports" }) }).first().screenshot({ path: path.join(SHOTS, "diagnostics-ports-wide.png") });

// a phone: every tab at 390 px wide renders and does not scroll sideways (the page itself; wide tables scroll inside their card)
await page.setViewportSize({ width: 390, height: 844 });
await page.evaluate(() => {        // a banner with its buttons, and every newer card with data in it
  const p = window.__panel, id = p.data.devices[0].device_id, day = (n) => new Date(Date.now() - n * 864e5).toISOString().slice(0, 10);
  p.live = { ...p.live, alerts: [`offline:${id}`, `griddisagree:bat.${id}|glow`],
    own_check: { [id]: { round_trip: 88.5, days: [0, 1, 2].map((n) => ({ day: day(n), own_in: 6.25, own_out: 5.5, hp_in: 4.5, hp_out: 5.4, counted_pct: 84, in_pct: 72, out_pct: 98 })) } },
    availability: { [id]: [0, 1].map((n) => ({ day: day(n), online_pct: 93.4, dropouts: 4, longest_min: 95, in_kwh: 6, out_kwh: 5 })) },
    grid_compare: { reference: "glow", reference_name: "Glow display", sources: [
      { key: "glow", name: "Glow display", now_w: 1234, avg_w: 987, agree_pct: null, ok: true, verdict: "reference" },
      { key: `bat.${id}`, name: "Garden X1 on the other building", now_w: -2345, avg_w: -2100, agree_pct: 3, ok: false,
        verdict: "does not measure the whole house: set Inverters > a battery > Edit > Limits > \"Does this battery's meter measure the whole house?\" to No" }] },
    suppressed: [{ key: `alarm:${id}:Meter communication failure`, label: "Garden X1 - battery alarm - Meter communication failure", at: "2026-11-30T10:00", until: "", active: true },
                 { key: "meteroffline:house", label: "smart meter House - smart meter offline", at: "2026-11-30T10:00", until: new Date(Date.now() + 864e5).toISOString(), active: false }],
    solar_room: { ...(p.live.solar_room || {}), base_load_learnt_w: 432, base_load_typed_w: 300, base_load_used: "typed" },
    // power coming in from all three (grid, a battery, solar): the Flow summary's longest line
    solar_ext_w: 450, grid_w: 1234, devices: Object.fromEntries(Object.entries(p.live.devices).map(([k, d]) => [k, { ...d, online: true, power_w: -1500 }])) };
  p.data = { ...p.data, entity_ids: { ...(p.data.entity_ids || {}), energy: { grid_in: "sensor.homepower_grid_energy_imported", grid_out: "sensor.homepower_grid_energy_exported",
    solar: "sensor.homepower_solar_energy", house: "sensor.homepower_house_energy_used",
    batteries: { [id]: { in: "sensor.homepower_garden_x1_energy_charged", out: "sensor.homepower_garden_x1_energy_discharged" } }, meters: {} } } };
  p._energyPrefs = { energy_sources: [{ type: "grid", flow_from: [{ stat_energy_from: "sensor.homepower_grid_energy_imported" }, { stat_energy_from: "sensor.glow_electricity_import_today_long_name" }], flow_to: [] }] };
});
for (const tab of tabs) {
  await page.evaluate(async (t) => { const p = window.__panel; p.tab = t; await p._tabLoad(); p._lastHtml = null; p._render(); }, tab);
  await page.waitForTimeout(150);
  const info = await page.evaluate(() => {
    const root = window.__panel.shadowRoot, app = root.getElementById("app");
    const wide = [...root.querySelectorAll(".card")].filter((c) => c.getBoundingClientRect().right > window.innerWidth + 2)
      .map((c) => (c.querySelector("h2, h3") || {}).textContent || c.className).slice(0, 3);
    return { text: app.innerText, cards: root.querySelectorAll(".card").length, wide,
             overflowX: document.documentElement.scrollWidth > document.documentElement.clientWidth + 2 };
  });
  if (info.overflowX) console.log("  too wide:", await page.evaluate(() => [...window.__panel.shadowRoot.querySelectorAll("*")]
    .filter((e) => e.getBoundingClientRect().right > window.innerWidth + 2 && !e.closest("nav"))
    .map((e) => `${e.tagName} [${(e.textContent || "").trim().slice(0, 30)}]`).slice(0, 6).join(" | ")));
  const cut = await page.evaluate(() => [...window.__panel.shadowRoot.querySelectorAll(".tl .nm, [data-act=range]")]
    .filter((e) => e.scrollWidth > e.clientWidth + 3 || e.getBoundingClientRect().right > window.innerWidth + 2).map((e) => e.textContent.trim()));
  must(`phone, tab ${tab}: names on the day chart and the history buttons are whole (#782)`, !cut.length, cut.join(", "));
  must(`phone, tab ${tab}: renders and fits the width`, info.cards > 0 && !info.overflowX && !info.wide.length, JSON.stringify({ overflowX: info.overflowX, wide: info.wide }));
  await page.screenshot({ path: path.join(SHOTS, `phone-${tab}.png`), fullPage: true });
  await page.setViewportSize({ width: 320, height: 640 });       // a small phone, or one with larger text (#858)
  must(`narrow phone, tab ${tab}: fits the width`, await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 2));
  if (tab === "overview") must("narrow phone: the sidebar button is before the title, on its row (#1289)", await page.evaluate(() => {
    const h = window.__panel.shadowRoot.querySelector("header"), mb = h.querySelector("ha-menu-button"), t = h.querySelector("h1"), was = mb.style.cssText;
    mb.style.cssText = "display:block;width:48px;height:48px"; const a = mb.getBoundingClientRect(), b = t.getBoundingClientRect(), c = h.querySelector(".btn").getBoundingClientRect(); mb.style.cssText = was;
    const d = t.getBoundingClientRect(), e = h.querySelector(".btn").getBoundingClientRect();      // (and with none, the sidebar being open)
    return a.right <= b.left && b.top < a.bottom && b.bottom > a.top && c.top >= b.bottom && e.top >= d.bottom; }));
  if (tab === "settings") must("narrow phone: every group of settings fits the width (#1261)", !(await page.evaluate(() => { const p = window.__panel, was = p._setSub;
    const wide = [...p.shadowRoot.querySelectorAll(".setpane")].map((e) => e.dataset.sub).filter((s) => { p._setSub = s; p._render(); return document.documentElement.scrollWidth > document.documentElement.clientWidth + 2; });
    p._setSub = was; p._render(); return wide.join(", "); })));
  must(`narrow phone, tab ${tab}: a long name without spaces fits too (#1103)`, await page.evaluate(() => {      // (put in place of the names in headings and rows)
    const put = [...window.__panel.shadowRoot.querySelectorAll(".chk .it > div, .card h2, .legend button.lg")].map((e) => { const n = document.createTextNode("Solarbatterie_Dachgeschosswohnung"); e.prepend(n); return n; });
    const fits = document.documentElement.scrollWidth <= document.documentElement.clientWidth + 2;
    put.forEach((n) => n.remove()); return fits; }));
  if (["powercuts", "weather"].includes(tab)) must(`narrow phone, tab ${tab}: the rows' labels are not broken up beside a long text (#1363)`, await page.evaluate(() => {
    const rows = [...window.__panel.shadowRoot.querySelectorAll(".card > .tbl tr")], put = rows.map((r) => { const n = document.createTextNode("a long list of places, ".repeat(12)); r.cells[1].append(n); return n; });
    const words = (th) => { const t = th.firstChild, r = document.createRange(); return [...t.data.matchAll(/\S+/g)].every((m) => { r.setStart(t, m.index); r.setEnd(t, m.index + m[0].length); return r.getClientRects().length === 1; }); };
    const ok = rows.length > 0 && rows.every((r) => words(r.cells[0])) && document.documentElement.scrollWidth <= document.documentElement.clientWidth + 2;
    put.forEach((n) => n.remove()); return ok; }));
  must(`narrow phone, tab ${tab}: dates in tables stay on one line (#1119)`, await page.evaluate(() => [...window.__panel.shadowRoot.querySelectorAll(".tbl td")]
    .filter((e) => /^\d\d-\d\d-\d{4}$/.test(e.textContent.trim())).every((e) => { const r = document.createRange(); r.selectNodeContents(e); return r.getClientRects().length === 1; })));
  await page.setViewportSize({ width: 390, height: 844 });
}

// what was scrolled stays where it is when readings draw the page again, and the chosen tab is in view (#1115)
await page.setViewportSize({ width: 390, height: 844 });
const kept = await page.evaluate(async () => {
  const p = window.__panel, R = p.shadowRoot, nav = () => R.querySelector("nav"), log = () => R.querySelector(".log"), out = {};
  const wait = () => new Promise((r) => setTimeout(r, 60)), again = () => { p._lastHtml = null; p._render(); };
  p.tab = "overview"; p.live = { ...p.live, events: Array.from({ length: 60 }, (_, i) => ["2026-12-29T05:20:00+00:00", "events", `line ${i}`]) }; again();
  nav().scrollLeft = 120; log().scrollTop = 40; await wait(); again(); await wait();
  out.same = [nav().scrollLeft, log().scrollTop];
  p.tab = "diagnostics"; again(); await wait();
  const seen = () => { const n = nav().getBoundingClientRect(), b = nav().querySelector(".on").getBoundingClientRect(); return b.left >= n.left - 1 && b.right <= n.right + 1; };
  out.far = seen(); p.tab = "overview"; again(); await wait(); out.back = seen(); out.fresh = log().scrollTop;
  return out;
});
must("scrolled boxes keep their place when the page is drawn again (#1115)", kept.same[0] === 120 && kept.same[1] === 40, JSON.stringify(kept));
must("the chosen tab is in view, near or far; another tab's lists start at the top (#1115)", kept.far && kept.back && kept.fresh === 0, JSON.stringify(kept));

// a press that readings come in the middle of still counts, and selected text stays selected (#1116)
await page.evaluate(() => { const p = window.__panel; p.tab = "overview"; p._lastHtml = null; p._render(); p.shadowRoot.querySelector("nav").scrollLeft = 0; });
const spot = await page.evaluate(() => { const r = window.__panel.shadowRoot.querySelector('[data-tab="flow"]').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; });
await page.mouse.move(...spot); await page.mouse.down();
await page.evaluate(() => { const p = window.__panel; p._lastHtml = null; p._render(); });
await page.mouse.up(); await page.waitForTimeout(150);
must("a press with a redraw in its middle counts (#1116)", await page.evaluate(() => window.__panel.tab === "flow" && !window.__panel._press && !window.__panel._late));
await page.mouse.move(5, 500); await page.mouse.down();
await page.evaluate(() => { window.__mark = window.__panel.shadowRoot.querySelector("main"); window.__panel._lastHtml = null; window.__panel._render(); });
const waited = await page.evaluate(() => window.__mark.isConnected);
await page.mouse.up(); await page.waitForTimeout(150);
must("what waited for the press is drawn after it (#1116)", waited && await page.evaluate(() => !window.__mark.isConnected));
const sel = await page.evaluate(() => {
  const p = window.__panel, R = p.shadowRoot, now = Date.now(); getSelection().selectAllChildren(R.querySelector("main h2, main .card"));
  const out = [p._selecting(now), p._selecting(now + 29000), p._selecting(now + 31000)]; getSelection().removeAllRanges(); return [...out, p._selecting(now + 40000)];
});
must("selected text holds the readings back for half a minute (#1116)", JSON.stringify(sel) === "[true,true,false,false]", JSON.stringify(sel));

const typing = await page.evaluate(() => {
  const p = window.__panel, now = Date.now(); p.tab = "plan"; p._lastHtml = null; p._render();
  const f = p.shadowRoot.querySelector("main input:not([type=checkbox])"), none = p._typing(now); f.focus(); const on = p._typing(Date.now()), later = p._typing(Date.now() + 16000); f.blur();
  return [none, on, later, p._typing(Date.now())];
});
must("a field on the page being typed in holds the readings back (#1116)", JSON.stringify(typing) === "[false,true,false,false]", JSON.stringify(typing));

// the wheel over a number field being edited scrolls, and leaves the number alone (#1122)
const wheelAt = await page.evaluate(() => { const p = window.__panel; p.tab = "settings"; p._lastHtml = null; p._render();
  const e = [...p.shadowRoot.querySelectorAll("main input[type=number]")].find((x) => x.getBoundingClientRect().width > 0); e.scrollIntoView({ block: "center" }); e.focus(); const q = e.getBoundingClientRect(); window.__num = e;
  e.addEventListener("wheel", () => {});      // (Chromium counts only where something listens for the wheel, as Home Assistant does)
  return [e.value, q.x + 20, q.y + 8]; });
await page.mouse.move(wheelAt[1], wheelAt[2]);
await page.mouse.wheel(0, 200);
await page.waitForTimeout(200);
const wheelNow = await page.evaluate(() => window.__num.value);
must("the wheel over a number field leaves the number alone (#1122)", wheelAt[1] > 20 && wheelNow === wheelAt[0], `${wheelAt[0]} -> ${wheelNow}`);

// an icon has its room before its picture is there (here it never comes), so that nothing moves when it does (#1120)
const icons = await page.evaluate(() => { const p = window.__panel; p.tab = "overview"; p._lastHtml = null; p._render();
  return [...p.shadowRoot.querySelectorAll("nav ha-icon, main ha-icon")].filter((e) => e.closest("[hidden]") === null).map((e) => [e.getBoundingClientRect().width, parseFloat(getComputedStyle(e).getPropertyValue("--mdc-icon-size")) || 24]); });
must("icons have their room from the start (#1120)", icons.length > 5 && icons.every(([w, s]) => w >= s - 0.5), JSON.stringify(icons.slice(0, 6)));

// printed, the plan's bars and the charts' keys keep their colours, which browsers otherwise leave out (#1110)
await page.emulateMedia({ media: "print" });
const ink = await page.evaluate(() => { const p = window.__panel; p.tab = "overview"; p._lastHtml = null; p._render();
  return [...p.shadowRoot.querySelectorAll(".seg, .sw, .dot")].map((e) => getComputedStyle(e).printColorAdjust); });
must("printed with its colours (#1110)", ink.length > 0 && ink.every((x) => x === "exact"), ink.slice(0, 5).join(" "));
await page.emulateMedia({ media: null });

// a time or date field is as tall as the text field beside it, whatever button the browser puts in it (#1109)
const tall = await page.evaluate(() => {
  const p = window.__panel, box = document.createElement("div"); p.shadowRoot.appendChild(box);
  box.innerHTML = ["text", "number", "time", "date", "month"].map((t) => `<input type="${t}">`).join("");
  const h = [...box.children].map((e) => e.getBoundingClientRect().height); box.remove(); return h;
});
must("time and date fields are as tall as text fields (#1109)", Math.max(...tall) - Math.min(...tall) < 0.6, tall.join(" "));

// long sensor names, with nowhere to break, on the narrowest phone: the Sockets tab and the meter form still fit (#977)
await page.setViewportSize({ width: 320, height: 640 });
const narrow = await page.evaluate(async () => {
  const p = window.__panel, root = document.documentElement, long = "sensor.a_very_long_sensor_name_with_nowhere_to_break_a_line", keep = p.data, out = [];
  p.data = { ...keep, sockets: [{ socket_id: "s", name: "Washer", entity: long }] }; p.tab = "sockets"; p._lastHtml = null; p._render();
  if (root.scrollWidth > root.clientWidth + 2) out.push(`sockets ${root.scrollWidth}`);
  // ...and long names, on every tab (a German compound, say)
  const N = "Wohnzimmerbalkonspeichersystemnummer";
  p.data = { ...keep, devices: keep.devices.map((d, i) => ({ ...d, name: N + i })), sockets: [{ socket_id: "s", name: N, entity: long }],
    meters: [{ meter_id: "m", name: N, kind: "entities", channels: [{ key: long, entity: long, label: N, role: "grid" }] }] };
  for (const t of ["overview", "flow", "plan", "schedules", "inverters", "meters", "sockets", "insights", "settings", "diagnostics"]) {
    p.tab = t; p._lastHtml = null; p._render();
    if (root.scrollWidth > root.clientWidth + 2) out.push(`${t} ${root.scrollWidth}`);
  }
  await p._meterModal({ meter_id: "m", name: "M", kind: "shelly", ha_device: "gone", channels: [{ key: long, entity: long, label: long, role: "grid" }] }, false, false);
  await new Promise((r) => setTimeout(r, 200));
  const m = p.shadowRoot.querySelector(".modal"), edge = m.getBoundingClientRect().right;
  if (!m.textContent.includes(long)) out.push("the channel is not shown");
  out.push(...[...m.querySelectorAll("*")].filter((e) => e.getBoundingClientRect().right > edge + 1).map((e) => e.tagName + " " + (e.id || e.className)).slice(0, 4));
  p._closeModal(); p.data = keep; p._lastHtml = null; p._render();
  return out;
});
const widths = await page.evaluate(() => {
  const p = window.__panel; p._batteryModal(p.data.devices.find((d) => d.kind.startsWith("anker")) || p.data.devices[0], false);
  const w = ["c-host", "c-port"].map((id) => Math.round(p.shadowRoot.getElementById(id).getBoundingClientRect().width)); p._closeModal(); return w;
});
must("narrow phone: the address and port boxes are the same width (#977)", widths[0] === widths[1] && widths[0] > 100, widths.join());
must("narrow phone: long sensor names wrap (#977)", !narrow.length, narrow.join(", "));
await page.setViewportSize({ width: 390, height: 844 });

// the Anker app's schedule editor (#618) on a phone: every slot's fields fit the width, for an E5000 Pro and an X1
for (const x1 of [false, true]) {
  const fit = await page.evaluate((x1) => {
    const p = window.__panel, slots = [{ start: "00:00", end: "07:30", mode: "charge", power_w: 2490, soc: x1 ? 98 : null }, { start: "07:30", end: "24:00", mode: "auto", power_w: 0, soc: null }];
    p.live = { ...p.live, anker_app: { login: true, batteries: { [p.data.devices[0].device_id]: { key: "k", x1, mode: "custom", custom: true, editable: true, week: [{ days: [0, 1, 2, 3, 4, 5, 6], slots }], segments: [] } }, others: [] } };
    p._ankerEdit(p.data.devices[0].device_id);
    const m = p.shadowRoot.querySelector(".modal"), over = [...m.querySelectorAll("input, select, button")].filter((e) => e.getBoundingClientRect().right > Math.min(window.innerWidth, m.getBoundingClientRect().right) + 2);
    return { n: m.querySelectorAll('input[type="time"]').length, over: over.map((e) => e.id || e.textContent.trim()).slice(0, 4) };
  }, x1);
  await page.locator(".modal").first().screenshot({ path: path.join(SHOTS, `phone-anker-editor${x1 ? "-x1" : ""}.png`) });
  must(`phone, the Anker schedule editor${x1 ? " (X1)" : ""}: every field fits`, fit.n === 4 && !fit.over.length, JSON.stringify(fit));
  // a slot's kind changed far down the form: drawn again where it was, the same field focused (#625)
  const kept = await page.evaluate(() => {
    const p = window.__panel, r = p.shadowRoot, box = r.querySelector("#modal .overlay"), sel = r.getElementById("aw-0-1-mode");
    box.scrollTop = box.scrollHeight; const top = box.scrollTop;
    sel.focus(); sel.value = "charge"; sel.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
    const now = r.querySelector("#modal .overlay");
    return { top, after: now.scrollTop, fresh: now !== box, focus: r.activeElement && r.activeElement.id, power: !r.getElementById("aw-0-1-power").disabled };
  });
  must(`phone, the Anker schedule editor${x1 ? " (X1)" : ""}: drawn again in place`, kept.fresh && kept.power && kept.top > 0 && Math.abs(kept.after - kept.top) < 2 && kept.focus === "aw-0-1-mode", JSON.stringify(kept));
  await page.evaluate(() => window.__panel._closeModal());
}
await page.setViewportSize({ width: 1280, height: 900 });                      // on a computer a slot's fields share one line
for (const x1 of [false, true]) {
  const tops = await page.evaluate((x1) => {
    const p = window.__panel, k = p.data.devices[0].device_id, b = p.live.anker_app.batteries[k];
    p.live = { ...p.live, anker_app: { ...p.live.anker_app, batteries: { [k]: { ...b, x1 } } } };
    p._ankerEdit(k);
    return [...p.shadowRoot.querySelector(".aw-row").querySelectorAll("input, select, button")].map((e) => Math.round(e.getBoundingClientRect().bottom));
  }, x1);
  await page.locator(".modal").first().screenshot({ path: path.join(SHOTS, `anker-editor${x1 ? "-x1" : ""}.png`) });
  must(`the Anker schedule editor${x1 ? " (X1)" : ""} on a computer: a slot on one line`, tops.length === (x1 ? 6 : 5) && Math.max(...tops) - Math.min(...tops) < 30, JSON.stringify(tops));
  await page.evaluate(() => window.__panel._closeModal());
}

// readings redraw the page every few seconds: the keyboard stays on the control it was on, whichever it is
const foc = await page.evaluate(async () => {
  const p = window.__panel, R = p.shadowRoot, lost = []; let n = 0;
  for (const t of ["overview", "plan", "insights", "diagnostics"]) {
    p.tab = t; p._lastHtml = null; await p._tabLoad(); p._render();
    const all = () => [...R.querySelectorAll("main button, main a[href], main input, main select, main summary, main [tabindex='0']")];
    for (let i = 0; i < all().length; i++) {
      const e = all()[i]; e.focus();
      if (R.activeElement !== e) continue;                  // (not shown, or disabled)
      n++; p._lastHtml = null; p._render();
      if (all().indexOf(R.activeElement) !== i) lost.push(`${t}: ${e.outerHTML.slice(0, 80)}`);
    }
  }
  return { n, lost };
});
must("a redraw leaves the keyboard on the same control", foc.n > 60 && !foc.lost.length, JSON.stringify(foc));

// Windows' high contrast: what only its colour tells (legends, schedule bars, the on/off switches) keeps its colour, and one tab is marked
await page.emulateMedia({ forcedColors: "active" });
const hc = await page.evaluate(async () => {
  const p = window.__panel, R = p.shadowRoot, lost = [], sw = {}, bg = (e, pseudo) => getComputedStyle(e, pseudo).backgroundColor;
  for (const t of ["overview", "flow", "plan", "schedules", "settings"]) {
    p.tab = t; p._lastHtml = null; await p._tabLoad(); p._render();
    for (const e of R.querySelectorAll(".dot, .sw, .seg, .seg2, .switch i")) if (getComputedStyle(e).forcedColorAdjust !== "none") lost.push(t + " " + e.className);
    const one = R.querySelector(".switch input"), i = one && one.nextElementSibling;
    if (i) { i.style.transition = "none"; one.checked = true; sw.on = bg(i); sw.knob = bg(i, ":before"); one.checked = false; sw.off = bg(i); }
  }
  const nav = [...R.querySelectorAll("nav button")].map((b) => getComputedStyle(b).borderBottomColor);
  return { lost, ...sw, tabs: nav.filter((c) => c !== nav[0]).length };
});
must("high contrast: colours that say something stay, a switch shows on from off, only the open tab is underlined", !hc.lost.length && hc.on && hc.off && hc.on !== hc.off && hc.on !== hc.knob && hc.tabs === 1, JSON.stringify(hc));
// ... and so do the chosen days, the line for now, the chosen group in Settings, and what is picked in the form (#1293)
const hcDays = await page.evaluate(async () => {
  const p = window.__panel, R = p.shadowRoot, bg = (e) => e && getComputedStyle(e).backgroundColor, go = async (t) => { p.tab = t; p._lastHtml = null; await p._tabLoad(); p._render(); }, o = {}, diff = (a, b) => !!a && !!b && a !== b;
  const s = p.data.schedules[0], g = p.data.goals[0], were = [s.days, g.days]; s.days = [0, 2]; g.days = [5];
  await go("plan"); o.goal = diff(bg(R.querySelector(".dayrow span.on")), bg(R.querySelector(".dayrow span:not(.on)")));
  await go("settings"); o.group = diff(bg(R.querySelector(".subtabs button.on")), bg(R.querySelector(".subtabs button:not(.on)")));
  await go("schedules"); o.schedule = diff(bg(R.querySelector(".dayrow span.on")), bg(R.querySelector(".dayrow span:not(.on)"))); o.now = diff(bg(R.querySelector(".bar .now")), bg(R.querySelector(".bar")));
  const said = () => R.querySelector('.dayrow[role="img"]').getAttribute("aria-label"), six = []; o.said = said();
  for (const days of [[0, 1, 2, 3, 4, 5], [0, 1, 2, 3, 4, 5, 6]]) { s.days = days; p._lastHtml = null; p._render(); six.push(said()); } o.six = six.join(" / "); s.days = [0, 2]; p._lastHtml = null; p._render();
  R.querySelector('[data-act="edit-schedule"]').click(); await new Promise((r) => setTimeout(r, 50));
  const mark = R.appendChild(document.createElement("i")); mark.style.cssText = "forced-color-adjust:none;background:Highlight"; o.day = bg(R.querySelector(".daypick input:checked+span")) === bg(mark); mark.remove();
  const line = (sel) => getComputedStyle(R.querySelector(sel)).outlineStyle; o.mode = line(".seg-pick label:has(input:checked)") !== "none" && line(".seg-pick label:has(input:not(:checked))") === "none";
  [s.days, g.days] = were;
  return o;
});
must("high contrast: chosen days, now, the group in Settings and the form's picks can be told; the days are said in words (#1294)",
  ["goal", "group", "schedule", "now", "day", "mode"].every((k) => hcDays[k]) && hcDays.said === "Mon, Wed" && hcDays.six === "Mon, Tue, Wed, Thu, Fri, Sat / Every day", JSON.stringify(hcDays));
// the number in a ring takes the scheme's text colour, not the theme's, on the page and on the dashboard card (#1298)
const hcText = await page.evaluate(async () => {
  const p = window.__panel, R = p.shadowRoot, probe = document.body.appendChild(document.createElement("i")); probe.style.color = "CanvasText"; const want = getComputedStyle(probe).color; probe.remove();
  document.documentElement.style.setProperty("--primary-text-color", "rgb(1, 2, 3)"); p._modal = null; p.tab = "overview"; p._lastHtml = null; p._render();
  await import("/homepower-card.js"); const c = document.body.appendChild(document.createElement("homepower-card")); c.setConfig({ type: "custom:homepower-card" });
  c.hass = { language: "en", states: { "sensor.b": { entity_id: "sensor.b", state: "75", attributes: { homepower: true, soc: 75, batteries: [] } } } }; for (let i = 0; i < 50 && !c.shadowRoot.querySelector("svg text"); i++) await new Promise((r) => setTimeout(r, 20));
  const o = { want, page: getComputedStyle(R.querySelector(".ring text")).fill, card: getComputedStyle(c.shadowRoot.querySelector("svg text")).fill };
  c.remove(); document.documentElement.style.removeProperty("--primary-text-color"); p.tab = "schedules"; p._lastHtml = null; p._render(); R.querySelector('[data-act="edit-schedule"]').click();
  return o;
});
must("high contrast: the number in a ring has the scheme's text colour", hcText.page === hcText.want && hcText.card === hcText.want, JSON.stringify(hcText));
// the form's mode and days with the keyboard alone (#1295)
const at = () => page.evaluate(() => { const e = window.__panel.shadowRoot.activeElement; return e ? { name: e.name, value: e.value, on: e.checked, ring: getComputedStyle(e.name === "s-day" ? e.nextElementSibling : e.closest("label") || e).outlineStyle } : {}; });
const tabTo = async (name) => { for (let i = 0; i < 60; i++) { const x = await at(); if (x.name === name) return x; await page.keyboard.press("Tab"); } return {}; };
await page.emulateMedia({ forcedColors: "none" });
await page.evaluate(() => window.__panel.shadowRoot.querySelector(".modal").focus());
const kMode = await tabTo("s-mode"); await page.keyboard.press("ArrowRight"); const kNext = await at();
const kDay = await tabTo("s-day"); await page.keyboard.press("Space"); const kDay2 = await at();
must("the keyboard reaches a schedule's mode and days, shows where it is and changes them", kMode.ring === "solid" && kNext.name === "s-mode" && kNext.value !== kMode.value && kNext.on && kDay.ring === "solid" && kDay2.on !== kDay.on,
  JSON.stringify([kMode, kNext, kDay, kDay2]));
await page.evaluate(() => { const p = window.__panel; p._modal = null; p._formChanged = false; p.shadowRoot.querySelector('.modal [data-act="close"], .modal [data-act="cancel"]')?.click(); p._lastHtml = null; p._render(); });
await page.emulateMedia({ forcedColors: "active" });
await page.screenshot({ path: path.join(SHOTS, "high-contrast.png") });
await page.emulateMedia({ forcedColors: "none" });

// the Power cuts map moved with a real mouse and real fingers (#1431)
await page.setViewportSize({ width: 1000, height: 900 });
await page.evaluate(async () => { const p = window.__panel; p.tab = "powercuts"; p._pcAt = null; p._lastHtml = null; p._render(); await new Promise((r) => setTimeout(r, 300)); p.shadowRoot.getElementById("pc-svg").scrollIntoView({ block: "center" }); await new Promise((r) => setTimeout(r, 100)); });
const mapNow = () => page.evaluate(() => { const p = window.__panel, b = p.shadowRoot.getElementById("pc-svg").getBoundingClientRect(), v = p._pcView(), pins = [...p.shadowRoot.querySelectorAll(".pcpin circle, .pcpin rect")].map((e) => { const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }); return { ...v, x: b.x, y: b.y, w: b.width, pins, sel: p._pcSel, top: b.top }; });
const m0 = await mapNow(), cx = m0.x + m0.w / 2, cy = m0.y + m0.w / 2, perKm = m0.w / 2 / m0.R;
await page.mouse.move(m0.x + 20, m0.y + 20); await page.mouse.down(); await page.mouse.move(m0.x + 70, m0.y + 50, { steps: 5 }); await page.mouse.move(m0.x - 30, m0.y + 50, { steps: 5 }); await page.mouse.up(); await page.waitForTimeout(120);
const m1 = await mapNow();
must("map: dragged with the mouse, also past its edge", Math.abs((m1.cx - m0.cx) * perKm - 50) < 1 && Math.abs((m1.cy - m0.cy) * perKm - 30) < 1 && m1.R === m0.R, JSON.stringify([m0, m1]));
await page.evaluate(() => window.__panel._pcZoomBy(0));
await page.mouse.move(cx + 100, cy); await page.mouse.wheel(0, -250); await page.waitForTimeout(350);
const m2 = await mapNow();
must("map: the wheel zooms where the pointer is, and the page does not scroll", Math.abs(m2.R - m0.R / 2) < 0.01 && Math.abs((m2.cx - m0.cx) * perKm - 50) < 1 && Math.abs(m2.top - m0.top) < 1, JSON.stringify([m0, m2]));
await page.evaluate(() => window.__panel._pcZoomBy(0)); const m3 = await mapNow(), top = m3.pins[m3.pins.length - 1];
await page.mouse.click(...top); await page.waitForTimeout(120); const m4 = await mapNow();
must("map: a click on a pin still chooses it", m4.sel >= 0 && Math.abs(m4.R - m3.R) < 1e-9, JSON.stringify([m3, m4]));
await page.mouse.move(...m4.pins[m4.pins.length - 1]); await page.mouse.down(); await page.mouse.move(top[0] + 60, top[1] + 60, { steps: 4 }); await page.mouse.up(); await page.waitForTimeout(120); const m5 = await mapNow();
must("map: a drag that begins on a pin moves the map and chooses nothing", m5.sel === m4.sel && m5.cx < m4.cx, JSON.stringify([m4, m5]));
await page.evaluate(() => window.__panel._pcZoomBy(0)); await page.waitForTimeout(60);
const cdp = await page.context().newCDPSession(page), touch = (type, ...pts) => cdp.send("Input.dispatchTouchEvent", { type, touchPoints: pts.map(([x, y], id) => ({ x, y, id })) });
const m6 = await mapNow(), ty = m6.y + m6.w / 2;
await touch("touchStart", [cx - 50, ty], [cx + 50, ty]); for (const d of [60, 75, 100]) await touch("touchMove", [cx - d, ty], [cx + d, ty]); await touch("touchEnd"); await page.waitForTimeout(150); const m7 = await mapNow();
must("map: two fingers apart zoom it", Math.abs(m7.R - m6.R / 2) < 0.05 * m6.R && Math.abs(m7.top - m6.top) < 1, JSON.stringify([m6, m7]));
await touch("touchStart", [cx, ty]); for (const d of [10, 40, 80]) await touch("touchMove", [cx, ty - d]); await touch("touchEnd"); await page.waitForTimeout(150); const m8 = await mapNow();
must("map: one finger moves it", Math.abs((m7.cy - m8.cy) * m7.w / 2 / m7.R - 80) < 2 && m8.R === m7.R && Math.abs(m8.top - m7.top) < 1, JSON.stringify([m7, m8]));

// an update while the page is open: Home Assistant loads the panel again under its new ?v= tag; nothing may throw
const again = await page.evaluate(() => import("/homepower-panel.js?v=9.9.9-update").then(() => "ok", (e) => String(e)));
must("the panel loaded again under a new version tag throws nothing", again === "ok", again);
must("no console errors, warnings or failed requests", errors.length === 0, errors.slice(0, 5).join(" | "));
await browser.close(); server.close();
console.log("screenshots in", SHOTS);
process.exit(failures ? 1 : 0);
