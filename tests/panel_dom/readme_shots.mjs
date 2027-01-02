// Takes the screenshots in the README (docs/images/): the real panel in headless Chromium, with a Home Assistant light theme and
// icons, fed a made-up home. Every name, number and address in them is invented.
//   python tests/ha_harness/dump_demo_payload.py tests/panel_dom/demo.json
//   npm install --no-save playwright @mdi/js && npx playwright install chromium      (in this folder)
//   node tests/panel_dom/readme_shots.mjs [weather.png ...]      (only these files; all of them with none named)
import fs from "fs";
import http from "http";
import path from "path";
import { fileURLToPath } from "url";
import { chromium } from "playwright";
import * as mdi from "@mdi/js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONT = path.join(HERE, "..", "..", "custom_components", "homepower", "frontend");
const OUT = path.join(HERE, "..", "..", "docs", "images");
fs.mkdirSync(OUT, { recursive: true });
const demo = JSON.parse(fs.readFileSync(path.join(HERE, "demo.json"), "utf8"));

const WIDE = 1720;      // the whole tab bar is in the picture, with every optional tab there
const NOW = Date.now(), H = 3600e3;
const ids = ["garage", "utility"];
const g = demo.get, lv = g.live;
g.devices.forEach((d, i) => { d.connection = { host: `192.168.1.${50 + i}`, port: 502, unit_id: 1 }; });
Object.values(demo.diag.devices || {}).forEach((d, i) => { d.connection = { host: `192.168.1.${50 + i}`, port: 502, unit_id: 1 }; });
// (the utility battery is an EcoFlow, read through its developer API)
const CLOUD = { driver: "ecoflow_stream", kind: "ecoflow_stream_ultra_x", connection: { sn: "BK61EXAMPLE0001", region: "eu" } };
Object.assign(demo.diag.devices.utility, CLOUD, { word_order: null, control_enabled: false });
g.entity_ids = { battery_power: "sensor.bp", grid_power: "sensor.gp", devices: Object.fromEntries(ids.map((i) => [i, { soc: `sensor.${i}_soc`, power: `sensor.${i}_power` }])) };
for (const [i, id] of ids.entries()) Object.assign(lv.devices[id], { load_w: 0, temp_c: 19 + 3 * i, last_read_ok: new Date(NOW).toISOString() });
lv.savings = { today: 1.42, month: 31.8 };
Object.assign(lv.energy ||= {}, { grid_in: 412.6, grid_out: 38.2, pv_in: 286.4, pv_used_in: 271.9, load_in: 1184.3 });   // (some months of figures)
lv.alerts = []; lv.notes = []; lv.setup = [];
lv.readiness = { usable_kwh: 10.2, hours: 14, capped: false, basis: "your usual use" };
lv.combined.load_w = 2025; lv.combined.usable_kwh = 7.2; lv.combined.runtime_h = 4.8;      // (above the reserves of RESERVES below)
lv.startup = "";
lv.events = [["events", "Schedule Cheap night charge finished"], ["garage", "Handed back to the battery's own control"], ["utility", "Handed back to the battery's own control"]]
  .map(([a, b], i) => [new Date(NOW - (3 - i) * 0.9 * H).toISOString(), a, b]);

// the schedules set in the makers' apps (#554, #558): the garage battery an Anker whose app schedule HomePower reads; the
// utility battery an EcoFlow STREAM Ultra X, only watched, so its app's tasks are its plan on the timelines
const hm = (h) => new Date(NOW + h * H).toISOString();
const MID = new Date(NOW); MID.setHours(0, 0, 0, 0);
const segsOf = (slots) => [-1, 0, 1].flatMap((day) => slots.filter((sl) => sl.mode !== "idle").map((sl) => {
  const at = (t) => { const [x, y] = t.split(":").map(Number); return MID.getTime() + day * 24 * H + (x + y / 60) * H; };
  return { start: new Date(at(sl.start)).toISOString(), end: new Date(at(sl.end)).toISOString(), mode: sl.mode, power_w: sl.power_w, soc: sl.soc, e: at(sl.end), s: at(sl.start) };
})).filter((x) => x.e > NOW - 2 * H && x.s < NOW + 26 * H).map(({ e, s, ...x }) => x);
const util = g.devices.find((d) => d.device_id === "utility");
Object.assign(util, CLOUD, { control_enabled: false, supported_modes: ["auto", "charge", "hold"], power_control: false });
Object.assign(lv.devices.utility, { control_enabled: false, rated_kwh: null });
const ankerSlots = [{ start: "00:00", end: "05:30", mode: "charge", power_w: 2400, soc: 95 }, { start: "05:30", end: "16:00", mode: "idle", power_w: 0, soc: null },
  { start: "16:00", end: "19:00", mode: "discharge", power_w: 1200, soc: null }, { start: "19:00", end: "24:00", mode: "idle", power_w: 0, soc: null }];
lv.anker_app = { login: true, username: "me@example.com", server: "eu", error: "", auth_failed: false, read_at: hm(-0.2), others: [],
  batteries: { garage: { key: "#0", editable: true, site_name: "Home", model: "E5000 Pro", x1: false, mode: "custom", custom: true, week: [{ days: [0, 1, 2, 3, 4, 5, 6], slots: ankerSlots }],
    segments: segsOf(ankerSlots) } } };
const task = (index, kind, start, end, extra = {}) => ({ index, enabled: true, running: false, kind, days: [0, 1, 2, 3, 4, 5, 6], start, end,
  soc: kind === "charge" ? 100 : null, limit_w: kind === "charge" ? 1500 : null, home_w: 0, ...extra });
lv.ecoflow_app = { login: true, username: "me@example.com", error: "", auth_failed: false, read_at: hm(-0.2), others: [],
  batteries: { utility: { key: "utility", device_name: "STREAM Ultra X", family: "bkw", online: true, scheduled: true, custom: true,
    tasks: [task(1, "charge", "00:30", "05:00"), task(2, "discharge", "16:00", "19:00"), task(3, "charge", "13:00", "15:00", { enabled: false, soc: 80, limit_w: 800, days: [5, 6] })],
    week: [{ days: [0, 1, 2, 3, 4, 5, 6], slots: [{ start: "00:30", end: "05:00", mode: "charge", power_w: 1500, soc: 100 }, { start: "16:00", end: "19:00", mode: "discharge", power_w: 0, soc: null }] }],
    segments: segsOf([{ start: "00:30", end: "05:00", mode: "charge", power_w: 1500, soc: 100 }, { start: "16:00", end: "19:00", mode: "discharge", power_w: 0, soc: null }]) } } };

// some weeks of battery health, a month on three made-up tariffs, and what the garage battery was last told
const isoWeek = (ago) => { const d = new Date(NOW - ago * 7 * 24 * H); d.setUTCDate(d.getUTCDate() + 4 - (d.getUTCDay() || 7));
  return `${d.getUTCFullYear()}-W${String(Math.ceil(((d - Date.UTC(d.getUTCFullYear(), 0, 1)) / 864e5 + 1) / 7)).padStart(2, "0")}`; };
const health = (pcts, wh, soh) => ({ efficiency: pcts.map((p, i) => [isoWeek(pcts.length - i), p]), capacity_wh: wh, capacity_runs: 9, soh,
  cycling: { net_per_kwh: +(0.285 - 7 / pcts.at(-1)).toFixed(4), worth_it: true, break_even_price: +(7 / pcts.at(-1)).toFixed(4), efficiency_pct: pcts.at(-1), wear_per_kwh: 0, measured: true } });
Object.assign(lv.health.garage, health([87.2, 86.8, 87.5, 87.1, 86.9, 87.3], 9870, 99));
Object.assign(lv.health.utility, health([82.4, 82.9, 81.8, 82.6, 82.2, 82.5], 9720, null));
const tariff = (name, imp, exp) => ({ name, import_cost: imp, export_earned: exp, standing: 13.5, total: +(imp - exp + 13.5).toFixed(2) });
demo.tariffs = { ...demo.tariffs, days: 30, import_kwh: 218.0, export_kwh: 22.0, tariffs: [tariff("Cheap nights (now)", 19.13, 3.3), tariff("Three rates", 31.4, 4.18), tariff("Flat rate", 53.41, 3.3)] };
const lastAt = (h, m) => { const t = new Date(NOW); t.setHours(h, m, 5, 0); return t.getTime() > NOW ? t.getTime() - 24 * H : t.getTime(); };
demo.diag.decisions = [[5, 30, "auto", null, "nothing manages it: the battery runs itself", 95, 0.285, false], [23, 30, "charge", 2000, "schedule Cheap night charge", 31, 0.07, true],
  [19, 0, "auto", null, "nothing manages it: the battery runs itself", 42, 0.285, false], [16, 0, "discharge", 1500, "schedule Evening peak", 88, 0.285, false]]
  .map(([h, m, mode, power_w, reason, charge_pct, price_now, cheap_rate]) => ({ at: lastAt(h, m), t: new Date(lastAt(h, m)).toISOString(), did: "garage", name: "Garage", mode, power_w, reason, inputs: { charge_pct, grid_w: 120, price_now, cheap_rate } }))
  .sort((a, b) => b.at - a.at);

// what the battery was told and what it did over the last 24 hours
const shape = (hoursAgo) => (hoursAgo > 9 && hoursAgo < 15 ? 1900 : hoursAgo > 15 && hoursAgo < 18 ? -1500 : null);
lv.plan_actual = Object.fromEntries(ids.map((id, d) => [id, { match_pct: 93 - d * 4, rows: Array.from({ length: 48 }, (_, i) => {
  const ago = (48 - i) / 2, want = shape(ago);
  return [new Date(NOW - ago * H).toISOString(), want, Math.round(want == null ? -350 - 180 * Math.sin(i / 3 + d) : want * (0.96 - d * 0.04) + 60 * Math.sin(i + d))];
}) }]));

const stats = (msg) => {
  const start = Date.parse(msg.start_time), end = Date.parse(msg.end_time), step = msg.period === "hour" ? H : 300e3;
  const out = {};
  for (const id of msg.statistic_ids) {
    out[id] = [];
    for (let t = start; t <= end; t += step) {
      const ago = (NOW - t) / H, d = id.includes("utility") ? 1 : 0, p = shape(ago % 24) ?? -420 - 260 * Math.sin(t / 2.1e6 + d);
      const soc = Math.max(15, Math.min(95, 55 + 30 * Math.cos(((ago - 9 - d) / 24) * 2 * Math.PI)));
      const mean = id.endsWith("_soc") ? soc : id === "sensor.gp" ? 380 + 300 * Math.sin(t / 1.4e6) : id === "sensor.bp" ? p * 1.8 : p * (1 - d * 0.2);
      out[id].push({ start: t, mean });
    }
  }
  return out;
};

// the IHD tab: a made-up Glow account (a display, an electricity and a gas meter)
const at = (minsAgo) => new Date(NOW - minsAgo * 60e3).toISOString();
const IHD = { glow_integration: null, glow: { kind: "glow", status: "ok", error: "", username: "me@example.com", mqtt: true, prefix: "", mqtt_messages: 412,
  meters: [{ id: "e", name: "Smart electricity meter", supply: "electricity", available: true, usage_kwh: 9.42, cost: 2.71, export_kwh: 0.8,
             rate: 0.245, standing: 0.601, tariff: "Flexible", power_w: 120, register: { value: 18342.61, unit: "kWh" },
             last_reading: at(25), first_reading: "2021-03-14T09:00:00+00:00", mqtt_at: at(0.2), supplier: "Example Energy", has_cost: true, has_export: true },
           { id: "g", name: "Smart gas meter", supply: "gas", available: true, usage_kwh: 21.3, cost: 1.62, export_kwh: null, rate: 0.061, standing: 0.318,
             tariff: "Flexible", power_w: null, register: { value: 4215.8, unit: "m³" }, last_reading: at(25), first_reading: "2021-03-14T09:00:00+00:00",
             mqtt_at: at(1), supplier: "Example Energy", has_cost: true, has_export: false }],
  meter_points: [{ kind: "MPAN", verified: true, valid_until: "2028-03-14T00:00:00+00:00", meter: "Smart electricity meter", devices: 2 },
                 { kind: "MPRN", verified: true, valid_until: "2028-03-14T00:00:00+00:00", meter: "Smart gas meter", devices: 1 }],
  displays: [{ name: "Glow Display", online: true, last_seen: at(0.2) }] } };

// the Power cuts tab: a made-up operator's list, with every cut shown (#886, #887)
const cut = (ref, where, areas, x) => ({ ref, planned: false, state: "fault", where, areas, customers: null, message: "", reported: null, start: null, fix: null, ...x });
const CUTS = [
  cut("INCD-100201", "Edinburgh", ["EH14"], { state: "on_site", customers: 46, reported: at(95), fix: at(-120), message: "An underground cable has faulted. Our engineers are on site and working to get your power back on." }),
  cut("INCD-100198", "Glasgow", ["G12", "G13"], { state: "on_way", customers: 112, reported: at(150), fix: at(-60), message: "We are aware of a power cut in this area. Our engineers are on their way." }),
  cut("INCD-100187", "Kilmarnock", ["KA1"], { customers: 8, reported: at(210), message: "We are looking into a power cut in this area." }),
  cut("PLAN-20455", "Dumfries", ["DG1"], { planned: true, state: "planned", customers: 23, start: at(-18 * 60), fix: at(-23 * 60), message: "Planned work on overhead lines. The power will be off while our engineers carry it out safely." })];
Object.assign(g.settings, { dno: "SP", dno_postcode: "EH14 2BN", dno_all: true, dno_part: "SPD" });
const { areas: _areas, ...mine } = CUTS[0];
lv.powercuts = { dno: "SP", name: "SP Energy Networks", site: "https://powercuts.spenergynetworks.co.uk/", postcode: "EH14 2BN", received: at(12), asked: at(12), next: at(-48), manual_from: at(11),
  error: "", busy: false, status: "cut", old: false, total: CUTS.length + 5, cuts: [mine], near: [], near_count: 0, all: CUTS, part: "central and southern Scotland" };

// its map: where those cuts are, and the real shapes of their postcode areas (#1430)
const SHOT = JSON.parse(fs.readFileSync(path.join(HERE, "payload.json"), "utf8")).powercuts_shot;
const PCMAP = { ...SHOT, cuts: SHOT.cuts.map((c) => ({ ...c, ...CUTS.find((x) => x.ref === c.ref) })) };

// the Weather tab: made-up warnings of a made-up service (#1358)
const wx = (id, level, type, event, begin, end, x) => ({ id, level, type, event, headline: "", sender: "Example Weather Service", updated: false, height: false, sent: at(200), onset: at(begin), expires: at(end), begun: begin > 0,
  where: ["Edinburgh", "East Lothian", "Fife"], where_more: 0, description: "", instruction: "", impacts: [], web: "https://www.meteoalarm.org/", ...x });
Object.assign(g.settings, { warn_country: "UK", warn_place: "", warn_all: false, warn_notify: true, warn_level: 2 });
lv.warnings = { country: "UK", name: "United Kingdom", site: "https://www.meteoalarm.org/", typed: false, regions: [], outside: false, received: at(9), asked: at(9), next: at(-21), manual_from: at(8), error: "", busy: false,
  status: "now", level: 3, old: false, total: 5, unread: 0, all: null, all_more: 0, warnings: [
    wx("a", 3, 1, "Amber wind warning", 90, -420, { updated: true, headline: "Very strong winds are likely to disrupt travel and power supplies", description: "Gusts of 60 to 70 mph are expected widely, and 80 mph on exposed coasts.",
      impacts: ["Road, rail, air and ferry services may be affected", "Power cuts may occur"], instruction: "Tie down anything loose outside, and check before you travel." }),
    wx("b", 2, 2, "Yellow snow and ice warning", -900, -1620, { headline: "Snow showers and icy surfaces may lead to some disruption", description: "2 to 5 cm of snow is possible, most of it above 150 metres.", instruction: "Allow more time for journeys." })] };

// the Lightning tab: a made-up storm on the real outline of the coast (#1429)
Object.assign(g.settings, { lightning: true, lightning_notify: true, lightning_km: 30 });
const storm = (n, far, x0, y0, old) => Array.from({ length: n }, (_, i) => { const a = i * 2.4, r = far * Math.sqrt((i + 0.5) / n); return [x0 + r * Math.cos(a), y0 + r * 0.7 * Math.sin(a), Math.max(1, Math.round(old + (i % 7) * 2))]; });
const LIGHTNING = { ...JSON.parse(fs.readFileSync(path.join(HERE, "payload.json"), "utf8")).lightning_map,
  strikes: [...storm(26, 16, -32, -22, 2), ...storm(20, 18, -58, -44, 22), ...storm(14, 16, -84, -62, 70)], flashes: [...storm(22, 14, -33, -20, 8), ...storm(18, 16, -58, -42, 25), ...storm(12, 15, -84, -60, 75)] };
lv.lightning = { km: 30, notify: true, map_km: 300, site: "https://view.eumetsat.int", blitz_site: "https://www.blitzortung.org", seen: true, until: at(9), error: "", asked: at(1), old: false,
  near: { km: 24, wind: 5, from: at(14), to: at(9) }, blitz: true, strikes: 46, strike: { km: 22, wind: 5, at: at(2) }, place: 1, rev: "a" };

// what the money settings would save (#1441), and the options for power cuts and for when the grid is down (#1439-#1444)
Object.assign(g.settings, { savings_check: true, dno_notify: true, dno_prepare: true, warn_prepare: true, outage_claim: true, shed_entities: "switch.tumble_dryer, switch.towel_rail" });
const SAVINGS = { now: 61.4, days: 30, tariff: "My tariff", cheap_pct: 50, rows: [{ key: "cheap_pct", on: false, pct: 100, month: 11.8 }, { key: "export_discharge", on: false, pct: null, month: -2.1 },
  { key: "save_for_peak", on: true, pct: null, month: 3.4 }], best: { cheap_pct: 100, save_for_peak: true, export_discharge: false, month: 11.8, same: false } };

// each battery's own backup reserve, on its card (#788)
const rsv = (level, x = {}) => ({ level, lo: 5, hi: 99, step: 1, on: true, can_switch: true, raised: null, locked: "", note: "", login: "", ...x });
const RESERVES = { reserves: { garage: rsv(20), utility: rsv(30, { lo: 3, hi: 95, on: null, can_switch: false }) } };

const icons = Object.fromEntries(Object.entries(mdi));
const camel = (n) => "mdi" + n.replace(/^mdi:/, "").split("-").map((w) => w[0].toUpperCase() + w.slice(1)).join("");
const used = new Set(["mdi:menu"]);
for (const f of fs.readdirSync(FRONT).filter((f) => f.endsWith(".js"))) for (const m of fs.readFileSync(path.join(FRONT, f), "utf8").matchAll(/mdi:[a-z0-9-]+/g)) used.add(m[0]);
for (const m of JSON.stringify(demo).matchAll(/mdi:[a-z0-9-]+/g)) used.add(m[0]);       // the icons the made-up home picked (its sockets')
const paths = Object.fromEntries([...used].map((n) => [n, icons[camel(n)] || ""]));

const THEME = `--primary-color:#03a9f4;--primary-background-color:#fafafa;--secondary-background-color:#e5e5e5;--card-background-color:#fff;
--primary-text-color:#212121;--secondary-text-color:#727272;--disabled-text-color:#bdbdbd;--divider-color:rgba(0,0,0,.12);
--text-primary-color:#fff;--app-header-background-color:#03a9f4;--app-header-text-color:#fff;--ha-card-box-shadow:0 1px 4px rgba(0,0,0,.16);--warning-color:#ffa600`;

const page_html = `<!doctype html><html style="${THEME}"><body style="margin:0;background:#fafafa;font-family:Roboto,Segoe UI,Arial,sans-serif"><script type="module">
  const ICONS = ${JSON.stringify(paths)};
  const svg = (p) => '<svg viewBox="0 0 24 24" style="width:var(--mdc-icon-size,24px);height:var(--mdc-icon-size,24px);fill:currentColor;vertical-align:middle"><path d="' + p + '"/></svg>';
  customElements.define("ha-icon", class extends HTMLElement { connectedCallback() { this.style.display = "inline-flex"; this.innerHTML = svg(ICONS[this.getAttribute("icon")] || ""); } });
  customElements.define("ha-menu-button", class extends HTMLElement { connectedCallback() { this.style.display = "inline-flex"; this.innerHTML = svg(ICONS["mdi:menu"]); } });
  const demo = ${JSON.stringify(demo)};
  const stats = ${stats.toString()};
  const H = 3600e3, NOW = ${NOW};
  const shape = ${shape.toString()};
  const IHD = ${JSON.stringify(IHD)};
  const RESERVES = ${JSON.stringify(RESERVES)};
  const LIGHTNING = ${JSON.stringify(LIGHTNING)};
  const PCMAP = ${JSON.stringify(PCMAP)};
  const SAVINGS = ${JSON.stringify(SAVINGS)};
  const reply = (m) => m.type === "recorder/statistics_during_period" ? stats(m)
    : ({ "homepower/get": demo.get, "homepower/diagnostics": demo.diag, "homepower/preview": demo.preview, "homepower/tariffs/compare": demo.tariffs, "homepower/backups": { backups: [] }, "homepower/ihd": IHD, "homepower/reserves": RESERVES, "homepower/savings": SAVINGS, "homepower/lightning/map": LIGHTNING, "homepower/powercuts/map": PCMAP }[m.type] ?? null);
  await import("/homepower-panel.js?v=shots");
  const el = document.createElement("homepower-panel"); document.body.appendChild(el);
  el.hass = { states: {}, language: "en-GB", config: { time_zone: "Europe/London" }, callWS: async (m) => JSON.parse(JSON.stringify(reply(m))),
    connection: { subscribeMessage: (cb) => { setTimeout(() => cb(demo.get.live), 20); return Promise.resolve(() => {}); } } };
  window.__panel = el;
</script></body></html>`;

const server = http.createServer((req, res) => {
  const url = new URL(req.url, "http://x");
  if (url.pathname === "/") { res.writeHead(200, { "content-type": "text/html; charset=utf-8" }); return res.end(page_html); }
  const file = path.join(FRONT, path.normalize(url.pathname).replace(/^([\\/]|\.\.)+/, ""));      // (i18n/ too; never outside)
  if (fs.existsSync(file) && fs.statSync(file).isFile()) { res.writeHead(200, { "content-type": "text/javascript; charset=utf-8" }); return res.end(fs.readFileSync(file)); }
  res.writeHead(404); res.end();
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: WIDE, height: 900 }, locale: "en-GB", timezoneId: "Europe/London" });
const only = process.argv.slice(2), takeShot = page.screenshot.bind(page);      // (named on the command line: only these are written)
page.screenshot = async (o) => { if (!only.length || only.includes(path.basename(o.path))) await takeShot(o); };
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
await page.goto(`http://127.0.0.1:${server.address().port}/`);
await page.waitForFunction(() => window.__panel && window.__panel._loaded === true, null, { timeout: 20000 });

// live samples for the sparklines and the power chart
await page.evaluate(() => {
  const p = window.__panel, now = Date.now();
  ["garage", "utility"].forEach((id, d) => { p._hist[id] = Array.from({ length: 180 }, (_, i) => ({ t: now - (180 - i) * 10e3, p: Math.round((d ? -600 : -900) + 160 * Math.sin(i / 11 + d * 2) + 60 * Math.sin(i / 3)) })); });
});

const shot = async (tab, file, height) => {
  await page.evaluate(async (t) => { const p = window.__panel; p.tab = t; await p._tabLoad(); p._render(); }, tab);
  await page.waitForTimeout(250);
  const full = await page.evaluate(() => Math.ceil(window.__panel.shadowRoot.getElementById("app").getBoundingClientRect().height));
  await page.setViewportSize({ width: WIDE, height: Math.min(height, full) });
  await page.screenshot({ path: path.join(OUT, file) });
};
const bar = await page.evaluate(() => { const n = window.__panel.shadowRoot.querySelector("nav"); return [n.scrollWidth, n.clientWidth]; });
if (bar[0] > bar[1]) errors.push(`the tab bar does not fit the pictures: ${bar[0]} px in ${bar[1]}`);
await shot("overview", "overview.png", 945);
await shot("plan", "plan.png", 1000);
await shot("schedules", "schedules.png", 800);
await shot("inverters", "inverters.png", 840);
await shot("insights", "insights.png", 1100);
await shot("flow", "flow.png", 1100);
await shot("meters", "meters.png", 800);
await shot("sockets", "sockets.png", 900);
await shot("ihd", "ihd.png", 1000);
await shot("powercuts", "powercuts.png", 2000);
await shot("weather", "weather.png", 1000);
await page.evaluate(() => { window.__panel._ltKm = 100; });
await shot("lightning", "lightning.png", 1300);
await shot("settings", "settings.png", 1100);
await shot("diagnostics", "diagnostics.png", 1180);

// the schedules read from the makers' apps: the part of the Schedules tab below HomePower's own
await page.evaluate(async () => { const p = window.__panel; p.tab = "schedules"; await p._tabLoad(); p._render(); });
await page.setViewportSize({ width: WIDE, height: 2400 }); await page.waitForTimeout(250);
const clip = await page.evaluate(() => {
  const R = window.__panel.shadowRoot, hs = [...R.querySelectorAll(".bar-actions h3")].filter((h) => /set in the (Anker|EcoFlow) app/.test(h.textContent));
  const top = hs[0].parentElement.getBoundingClientRect().top, main = R.querySelector("main").getBoundingClientRect();
  return { x: 0, y: Math.floor(top - 8), width: innerWidth, height: Math.ceil(main.bottom - top + 8) };
});
await page.screenshot({ path: path.join(OUT, "app-schedules.png"), clip });
// Settings: the Power cuts section
await page.evaluate(async () => { const p = window.__panel; await p._openSetting("dno_postcode"); });
await page.setViewportSize({ width: WIDE, height: 2400 }); await page.waitForTimeout(400);
await page.evaluate(() => { document.activeElement?.blur(); window.__panel.shadowRoot.activeElement?.blur(); window.scrollTo(0, 0); });
await page.waitForTimeout(2500);      // (the box it opened at is marked for a moment)
await page.screenshot({ path: path.join(OUT, "powercuts-settings.png"), clip: await page.evaluate(() => {
  const r = window.__panel.shadowRoot.getElementById("dno-box").closest(".card").getBoundingClientRect();
  return { x: Math.floor(r.left - 8), y: Math.floor(r.top - 8), width: Math.ceil(r.width + 16), height: Math.ceil(r.height + 16) };
}) });
// ... and the Weather warnings one
await page.evaluate(async () => { const p = window.__panel; await p._openSetting("warn_country"); });
await page.waitForTimeout(400);
await page.evaluate(() => { document.activeElement?.blur(); window.__panel.shadowRoot.activeElement?.blur(); window.scrollTo(0, 0); });
await page.waitForTimeout(2500);
await page.screenshot({ path: path.join(OUT, "weather-settings.png"), clip: await page.evaluate(() => {
  const r = window.__panel.shadowRoot.getElementById("warn-box").closest(".card").getBoundingClientRect();
  return { x: Math.floor(r.left - 8), y: Math.floor(r.top - 8), width: Math.ceil(r.width + 16), height: Math.ceil(r.height + 16) };
}) });
// ... and what happens when the grid is down
const card = async (file, find) => { await page.waitForTimeout(300); await page.screenshot({ path: path.join(OUT, file), clip: await page.evaluate((q) => {
  const e = window.__panel.shadowRoot.querySelector(q), r = (e.closest(".card") || e).getBoundingClientRect();
  return { x: Math.max(0, Math.floor(r.left - 8)), y: Math.floor(r.top + window.scrollY - 8), width: Math.ceil(r.width + 16), height: Math.ceil(r.height + 16) };
}, find) }); };
const still = async () => { await page.evaluate(() => { document.activeElement?.blur(); window.__panel.shadowRoot.activeElement?.blur(); window.scrollTo(0, 0); }); await page.waitForTimeout(2500); };
await page.evaluate(async () => { await window.__panel._openSetting("shed_entities"); });
await still();
await card("grid-down-settings.png", "#st-shed_entities");
// Insights: which settings would save money, worked out
await page.evaluate(async () => { const p = window.__panel; p.tab = "insights"; await p._tabLoad(); p._render(); p.shadowRoot.querySelector("[data-act='savings-run']").click(); });
await page.setViewportSize({ width: 1100, height: 4000 });
await card("money-check.png", "[data-act='savings-run']");
// the Power cuts map, close to one of its cuts, chosen with its pin
await page.evaluate(async () => { const p = window.__panel; p.tab = "powercuts"; await p._tabLoad(); p._render(); });
await page.waitForTimeout(400);
await page.evaluate(async () => { const R = window.__panel.shadowRoot, press = (q) => R.querySelector(q).dispatchEvent(new MouseEvent("click", { bubbles: true, composed: true }));
  press("[data-act='powercuts-pin'][data-i='0']"); window.__panel._pcMove({ cx: -3, cy: -1, R: 13 }, true); await new Promise((r) => setTimeout(r, 200)); });
await card("powercuts-map.png", "#pc-svg");
// the same with the satellite picture under it (#1459), and the Lightning map: EOX's own pictures, of the README's example place
await page.evaluate(async () => { const p = window.__panel; p._pcMap = { ...p._pcMap, at: p._pcMap.origin }; p._lastHtml = null; p._render(); await new Promise((r) => setTimeout(r, 6000)); });
await card("satellite-map.png", "#pc-svg");
await page.setViewportSize({ width: WIDE, height: 900 });
// Help: one question open
await page.evaluate(() => { const p = window.__panel; p._helpShow("offline"); window.scrollTo(0, 0); });
await shot("help", "help.png", 1000);

await browser.close(); server.close();
if (errors.length) { console.log(errors.join("\n")); process.exit(1); }
console.log("screenshots in", OUT);
