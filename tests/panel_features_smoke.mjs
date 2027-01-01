// Renders the newer panel pieces with fake data and checks they produce sensible HTML (run: node tests/panel_features_smoke.mjs)
const els = {};
globalThis.HTMLElement = class { attachShadow(){ this.shadowRoot = { innerHTML:"", addEventListener(){}, getElementById:(i)=>(els[i] ||= { toggleAttribute(){}, contains:()=>false, querySelector:()=>null, innerHTML:"", style:{}, value:"", checked:false, textContent:"" }), querySelector(){return {value:"charge"}}, querySelectorAll(){return []} }; } };
globalThis.localStorage = { getItem:()=>null, setItem(){} };
let cls; globalThis.customElements = { define:(n,c)=>cls=c, get:()=>undefined };
await import("../custom_components/homepower/frontend/homepower-panel.js"); await cls.ready;
const p = new cls();
const dev = (id, n) => ({ device_id: id, name: n, supported_modes: ["auto", "hold"], max_charge_w: 3000, max_discharge_w: 3000, capacity_wh: 10000, min_soc: 10, entities: {} });
p.data = { devices: [dev("a", "A"), dev("b", "B")], schedules: [], goals: [], settings: {}, scenes: [{ name: "Holiday", backup: false, away: true, paused: false, settings: {} }, { name: "Normal", backup: false, away: false, paused: false, settings: {} }],
  catalogue: { profiles: [], strategies: {}, vendors: {} }, entity_ids: {} };
p.live = { devices: { a: { online: true, soc: 60, power_w: -500 }, b: { online: true, soc: 40, power_w: 0 } }, events: [], backup: false, away: true,
  combined: { online: 2, total: 2, soc: 52, stored_kwh: 10.4, usable_kwh: 8.4, capacity_kwh: 20, flow_w: -500, load_w: 800, runtime_h: 16.8, full_in_h: null },
  daily: { self_consumption: 82.5, cheap_share: 64 }, health: { a: { efficiency: [["w1", 90], ["w2", 88], ["w3", 71]], warning: "round-trip efficiency fell to 71%" }, b: { efficiency: [], warning: null } },
  energy: {}, tariff_inferred: { start: "00:00", end: "08:00", days: 5 } };
p.ownerDocument = { defaultView: { history: { state: null, pushState() {} } } };
p._hass = { states: {} };
const must = (name, ok) => { console.log(ok ? "ok  " : "FAIL", name); if (!ok) process.exitCode = 1; };
const hb = p._homeBattery();
must("home battery card", hb.includes("Home battery") && hb.includes("52%") && hb.includes("16.8 h"));
{ // what the backup sockets draw counts in how long the batteries last, and is said (#784)
  const was = p.live.combined;
  p.live.combined = { ...was, flow_w: 0, load_w: 800, draw_w: 1500, runtime_h: 5.6 };
  must("lasts at: with the backup sockets", p._homeBattery().includes("lasts at 1.50 kW (house and backup sockets)"));
  p.live.combined = { ...was, flow_w: 0, load_w: 800, draw_w: 800, runtime_h: 10.5 };
  must("lasts at: the house alone", p._homeBattery().includes("lasts at 800 W") && !p._homeBattery().includes("backup sockets"));
  p.live.combined = was;
}
must("tariff banner (estimated)", p._tariffBanner().includes("estimated") && p._tariffBanner().includes("goto-tariff"));
p.data.settings = {}; const keep = p.live.tariff_inferred; p.live.tariff_inferred = null; p.live.price_now = 0.2;
must("no banner for per-slot prices", p._tariffBanner() === "");
p.live.tariff_inferred = keep; p.live.price_now = null;
p.data.settings = { offpeak_start: "23:30", offpeak_end: "07:30" };
must("tariff banner hidden once set", p._tariffBanner() === "");
const sc = p._scenesCard();
must("scenes card", sc.includes("Holiday") && sc.includes('data-act="add-scene"') && sc.includes("btn sm pri"));
p._sceneModal({ name: "", backup: false, away: false, paused: false, settings: {} }, true);
must("scene modal", els.modal.innerHTML.includes("sc-import_limit_w") && els.modal.innerHTML.includes("save-scene"));
els["sc-name"] = { value: " X " }; for (const k of ["backup", "away", "paused"]) els["sc-" + k] = { checked: k === "away" };
for (const k of ["import_limit_w", "export_limit_w", "total_charge_limit_w", "total_discharge_limit_w"]) els["sc-" + k] = { value: k === "import_limit_w" ? "5000" : "" };
const c = p._collectScene(); must("scene collect", c.name === "X" && c.away && c.settings.import_limit_w === 5000 && Object.keys(c.settings).length === 1);
const st = p._settingsView();
must("settings: presets, notifications, backup", st.includes("tariff-preset") && st.includes("notify_cheap_soon") && st.includes("do-export") && st.includes("do-import"));
// a preset known only by its hours says them once (it read "23:30 - 07:30 23:30-07:30"); a named one gives its name and hours
must("settings: each cheap-rate preset says its hours once", />23:30-07:30<\/button>/.test(st) && !/23:30 - 07:30/.test(st) && /Octopus Go 00:30-05:30<\/button>/.test(st));
const ins = p._insightsView();
must("insights: health + daily", ins.includes("71%") && ins.includes("fell to 71%") && ins.includes("82.5%") && ins.includes("64%"));
p._goalModal({ id: "", device_ids: [], target_soc: 90, by: "07:30", days: [0,1,2,3,4,5,6], use_forecast: false, auto_target: true, max_power_w: null, enabled: true }, true);
must("goal modal has auto target", els.modal.innerHTML.includes('id="gl-auto" checked'));
const ov = p._overview();
must("overview assembles", ov.includes("Home battery") && ov.includes("Scenes") && ov.includes("Power, last"));

// ---- setup check, price chart, battery role, new settings
p.live.setup = [{ key: "batteries", ok: true, title: "At least one battery added", detail: "", action: "tab", target: "inverters" },
  { key: "tested:a", ok: false, title: "A: control tested", detail: "Run Test control once.", action: "test", target: "a" },
  { key: "tariff", ok: false, title: "Cheap-rate hours confirmed", detail: "Enter them.", action: "tab", target: "settings", setting: "offpeak_start" }];
const su = p._setupCard(false);
must("setup card lists only what is missing", su.includes("1 of 3 done") && su.includes("setup-test") && su.includes('data-act="open-setting" data-k="offpeak_start"') && !su.includes("At least one battery"));
must("setup card (full) lists everything", p._setupCard(true).includes("At least one battery"));
must("setup card: each missing item can be dismissed", (su.match(/data-act="setup-dismiss"/g) || []).length === 2 && su.includes('data-id="tariff"'));
p.live.setup[2].dismissed = true;                                    // (#243)
const sd = p._setupCard(false);
must("setup card: a dismissed item is off Overview, counted", !sd.includes("Cheap-rate hours") && sd.includes("1 dismissed") && sd.includes("A: control tested"));
const sf = p._setupCard(true);
must("setup card (full): a dismissed item marked, to be shown again", sf.includes("Cheap-rate hours") && sf.includes('data-act="setup-undismiss" data-id="tariff"') && sf.includes("Dismissed") && !sf.includes("dismissed: see Diagnostics"));
p.live.setup[1].dismissed = true;
must("setup card: hidden on Overview when all left are dismissed", p._setupCard(false) === "" && p._setupCard(true) !== "");
p.live.setup[1].dismissed = p.live.setup[2].dismissed = false;
p.live.setup = p.live.setup.map((i) => ({ ...i, ok: true }));
must("setup card hides when all done", p._setupCard(false) === "" && p._setupCard(true) !== "");
const t0 = Date.now() - 600e3, slot = (i, price, cheap) => ({ start: new Date(t0 + i * 1800e3).toISOString(), end: new Date(t0 + (i + 1) * 1800e3).toISOString(), price, cheap });
p._preview = { segments: { a: [] }, conflicts: [], notes: [], plan: [{ device_id: "a", start: new Date(t0 + 2 * 1800e3).toISOString(), end: new Date(t0 + 3 * 1800e3).toISOString(), power_w: 2000, price: 0.07 }],
  prices: Array.from({ length: 48 }, (_, i) => slot(i, i < 16 ? 0.07 : 0.29, i < 16)) };
const pc = p._priceChart();
must("price chart: 48 bars, 1 planned, axes", (pc.match(/<rect/g) || []).length === 48 && (pc.match(/charging planned<\/title>/g) || []).length === 1 && pc.includes("£0.30") && pc.includes("plot-x"));
p._preview.prices = []; must("price chart hidden without prices", p._priceChart() === "");
const st2 = p._settingsView();
must("settings: more windows, save for peak, summary, diverter, Cosy", ["st-offpeak_extra", "st-save_for_peak", "st-daily_summary_time", "st-divert_entity", "Cosy Octopus"].every((k) => st2.includes(k)));

// ---- charge source on schedules
p._scheduleModal({ ...p._blankSchedule("night"), source: "solar" }, true);
must("schedule modal offers the charge source", els.modal.innerHTML.includes('id="s-source"') && els.modal.innerHTML.includes('value="solar" selected'));
p.data.schedules = [{ id: "Sun", device_ids: [], start: "10:00", end: "15:00", mode: "charge", power_w: 2000, source: "solar", days: [0,1,2,3,4,5,6], enabled: true, priority: 0 }];
must("schedule card says solar only", p._schedules().includes("solar only"));

// a battery it names that is not here stays ticked: with none ticked, saving would make it for every battery (#876)
for (const [form, box] of [["_scheduleModal", "s-dev"], ["_goalModal", "gl-dev"]]) {
  p[form]({ id: "x", device_ids: ["go<ne"], start: "10:00", end: "15:00", by: "07:00", target_soc: 90, mode: "charge", power_w: 2000, days: [0], enabled: true }, false);
  const boxes = els.modal.innerHTML.match(new RegExp(`<label><input type="checkbox" name="${box}".*?</label>`, "g")) || [];
  must(`${form}: a missing battery stays ticked`, boxes.length === 3 && boxes.filter((b) => b.includes("checked")).length === 1 && boxes[2].includes('value="go&lt;ne" checked>go&lt;ne (not in HomePower)'));
}

// ---- solar-aware goals, panels on a battery, export price
p._goalModal({ id: "g", device_ids: [], target_soc: 90, by: "16:00", days: [0,1,2,3,4,5,6], use_forecast: false, auto_target: false, source: "both", max_power_w: null, enabled: true }, false);
must("goal modal offers the charge source", els.modal.innerHTML.includes('id="gl-source"') && els.modal.innerHTML.includes('value="both" selected'));
p.data.goals = [{ id: "g", device_ids: [], target_soc: 90, by: "16:00", days: [0], use_forecast: false, source: "solar", enabled: true }];
must("goal card says solar only", p._planView().includes("solar only"));
p.live.devices.a = { online: true, soc: 60, power_w: 500, pv_w: 820, has_solar: true };
must("battery card shows its solar", p._overview().includes("Solar 820 W"));
must("settings has the export price", p._settingsView().includes("st-export_price"));

// ---- configurable grid reading order
p.data.settings = { grid_order: "glow,sensor" }; p.live.grid_source = "sensor.glow_power";
const go = p._settingsView();
must("grid order list: saved order first, unused ones unticked", go.indexOf('data-key="glow"') < go.indexOf('data-key="sensor"') && go.indexOf('data-key="sensor"') < go.indexOf('data-key="battery"')
  && /data-key="glow"><input type="checkbox" class="o-on" checked/.test(go) && /data-key="battery"><input type="checkbox" class="o-on" {2}aria/.test(go) && go.includes("Using now: sensor.glow_power"));
const mkRow = (k, on) => ({ dataset: { key: k }, querySelector: () => ({ checked: on }) });
els["st-grid_order"] = { querySelectorAll: () => [mkRow("battery", true), mkRow("glow", false), mkRow("sensor", true)] };
must("grid order collects the rows in order, unticked ones as switched off", p._collectSettings().grid_order === "battery,-glow,sensor", p._collectSettings().grid_order);
p.data.settings = { grid_order: "sensor,battery,glow,cloud" };          // saved before smart meters existed: the meter goes in after the sensor, ticked
const go2 = p._settingsView();
must("an order saved before the smart meter source shows it ticked after the sensor", go2.indexOf('data-key="sensor"') < go2.indexOf('data-key="meter"') && go2.indexOf('data-key="meter"') < go2.indexOf('data-key="battery"')
  && /data-key="meter"><input type="checkbox" class="o-on" checked/.test(go2));
p.data.settings = { grid_order: "sensor,battery,-meter" };
must("a switched-off meter stays unticked", /data-key="meter"><input type="checkbox" class="o-on" {2}aria/.test(p._settingsView()));
// each smart meter with a grid part is a row of its own (#634): new ones where "any smart meter" is, in the Meters tab's order
const wasMeters = p.data.meters;
p.data.meters = [{ meter_id: "anker", name: "Anker meter", channels: [{ role: "grid" }] }, { meter_id: "x1m", name: "X1 meter", channels: [{ role: "grid" }] },
  { meter_id: "shelly", name: "Shelly", channels: [{ role: "house" }] }];
p.data.settings = { grid_order: "sensor,glow,ihd,meter,battery,cloud" };
const go3 = p._settingsView(), at = (k) => go3.indexOf(`data-key="${k}"`);
must("each grid meter is its own row, before any other smart meter, the house-only one not listed",
  at("ihd") < at("meter:anker") && at("meter:anker") < at("meter:x1m") && at("meter:x1m") < at("meter") && at("meter") < at("battery") && at("meter:shelly") < 0
  && go3.includes("Smart meter: X1 meter") && go3.includes("Any other smart meter"), go3.slice(at("sensor"), at("cloud")));
p.data.settings = { grid_order: "sensor,meter:x1m,glow,ihd,-meter:anker,meter,battery,cloud" };
const go4 = p._settingsView(), at4 = (k) => go4.indexOf(`data-key="${k}"`);
must("the saved place of each meter kept, one left out unticked", at4("meter:x1m") < at4("glow") && /data-key="meter:anker"><input type="checkbox" class="o-on" {2}aria/.test(go4)
  && /data-key="meter:x1m"><input type="checkbox" class="o-on" checked/.test(go4));
els["st-grid_order"] = { querySelectorAll: () => [mkRow("meter:x1m", true), mkRow("glow", true), mkRow("meter:anker", false), mkRow("meter", true)] };
must("collected with each meter by name", p._collectSettings().grid_order === "meter:x1m,glow,-meter:anker,meter", p._collectSettings().grid_order);
p.data.meters = wasMeters;

// ---- EcoFlow report, plan versus actual, weather, why-idle chips, safe mode
p.live.devices.a = { online: true, soc: 40, power_w: 1200, mode: "charge", desired_mode: "charge", why: "Held by the software charge limit.", awaiting_confirm: true,
  charge_verdict: "unreliable", measured_charge_w: 2700, traces: [{ at: "2026-03-01T10:00:00", mode: "charge", ok: false, peak_w: 0 }], setting_changes: [{ at: "t", key: "workMode", from: "A", to: "B" }],
  report: { sent: 6, worked: 5, avg_reaction_s: 40, charge_rate_w: 2700, follows_plan_pct: 88, verdict: "works", advice: "Control looks reliable." }, cycling: null };
const rows = [];
for (let i = 0; i < 48; i++) rows.push([new Date(Date.UTC(2026, 2, 1, 0, 30 * i)).toISOString(), i % 3 ? 1500 : null, i % 2 ? 1400 : -200]);
p.live.plan_actual = { a: { rows, match_pct: 87 }, b: { rows: [], match_pct: null } };
p.live.health = { a: { efficiency: [["w1", 90]], warning: null, cycling: { net_per_kwh: 0.12, worth_it: true, efficiency_pct: 85, measured: false } } };
p.live.weather = { status: "raising the overnight target", tomorrow_c: -2, source: "weather entity (daily)", lately_c: 6, k_wh_per_degree: 800, days_learned: 14, extra_wh: 2100 };
p.live.startup = "Started. Restored 2 learned charge rates.";
p.data.safe = true; p.data.paused = true;
const card = p._controlReportCard();
must("control report: not named after one make (#862)", card.includes("Battery control report") && !card.includes("EcoFlow control report"));
must("control report: says which batteries it leaves out (#862)", card.includes("Batteries that take an exact power in watts, such as Anker, are not listed"));
must("ecoflow report card", card.includes("5 of 6") && card.includes("40 s") && card.includes("Control looks reliable") && card.includes("88%"));
const plan = p._planCard();
must("plan versus actual card", plan.includes("Plan versus actual") && plan.includes("Followed the plan 87%") && plan.includes("stroke-dasharray") && !plan.includes("NaN"));
must("weather text", p._weatherText().includes("-2 °C") && p._weatherText().includes("0.80 kWh") && p._weatherText().includes("raising"));
const ovw = p._overview();
p.live.devices.a.limits = [100, 5, null, false];
const lim = p._overview();
p.live.devices.a.limits = null;
must("a battery's own limits: set in its maker's app, not in Anker's (#864)", lim.includes("set in its maker's app: it charges to 100% at most") && !lim.includes("set in the Anker app: it charges"));
const EN = (await import("../custom_components/homepower/frontend/i18n/en.js")).default;
must("help for every battery that picks its own charge rate does not name one make (#864)", !EN["diag.this_can_take_up_to_two"].includes("EcoFlow") && !EN["schedules.follows_your_grid_meter_charges_with"].includes("(EcoFlow)"));
must("battery chips: why idle, measured rate, confirm button, charge not working, changes",
  ovw.includes("Why idle") && ovw.includes("measured") && ovw.includes('data-act="confirm-first"') && ovw.includes("Charge not working") && ovw.includes("Settings changed (1)"));
{ const was = p.live.health, id = p.data.devices[0].device_id, e = [["a", 73], ["b", 70], ["c", 29]];
  p.live.health = { [id]: { efficiency: e, warning: null, less_used: true } };
  must("a round trip lower only because less is used is not called steady", /Lower: less goes through it/.test(p._healthCard()) && !/Steady/.test(p._healthCard()));
  p.live.health = { [id]: { efficiency: e, warning: null, less_used: false } };
  must("else it is", /Steady/.test(p._healthCard()));
  p.live.health = was; }
must("health card shows cycling", p._healthCard().includes("Worth cycling") && p._healthCard().includes("Yes: about"));
p.live.health.a = { ...p.live.health.a, capacity_wh: 20250, set_wh: 25000, soh: 100 };      // (in Wh: shown in kWh, not divided twice)
must("health card shows the measured capacity in kWh", p._capacityText(p.live.health.a) === "20.3 kWh of 25.0 kWh (81%), health 100%");
must("settings has the cold weather group", p._settingsView().includes("weather_boost") && p._settingsView().includes("Open-Meteo"));
p._diag = { alerts: [], devices: {}, decisions: [], events: [] };
const dv = p._diagView();
must("diagnostics: download button and startup note", dv.includes('data-act="download-debug"') && dv.includes("Restored 2 learned charge rates"));

// ---- find local control ports
els["ps-host"] = { value: "192.168.1.50" };
const row = (port, service, state, banner = "") => ({ port, service, state, banner });
const scans = [
  { host: "192.168.1.50", address: "192.168.1.50", results: [row(502, "Modbus TCP", "closed"), row(1883, "MQTT", "closed"), row(80, "HTTP", "no answer")] },
  { host: "192.168.1.50", address: "192.168.1.50", results: [row(502, "Modbus TCP", "open"), row(1883, "MQTT", "closed"), row(80, "HTTP", "open", "nginx <b>x</b>")] },
];
let scanN = 0; const sent = []; p._render = () => {};      // this fake page cannot re-render; the card is built straight from the stored state
p._hass.callWS = async (m) => { sent.push(m); if (m.type === "homepower/scan_ports") return scans[scanN++]; return {}; };
must("port scan card is on the diagnostics tab", p._portScanCard().includes("Find local control ports") && p._portScanCard().includes('data-act="scan-ports"') && p._portScanCard().includes('id="ps-host"'));
await p._scanPorts();
must("first scan: nothing listening, one request with the typed address", p._portScanCard().includes("Nothing is listening") && sent.at(-1).host === "192.168.1.50" && !p._portScanCard().includes("Changed since"));
await p._scanPorts();
const after = p._portScanCard();
must("second scan: shows the open ports and what changed", after.includes("2 open: 502 (Modbus TCP), 80 (HTTP)") && after.includes("502 is now open") && after.includes("OPEN"));
must("a banner is escaped, never run as HTML", after.includes("nginx &lt;b&gt;x&lt;/b&gt;") && !after.includes("<b>x</b>"));
p._hass.callWS = async () => { throw new Error("this only scans devices on your own network"); };
await p._scanPorts();
must("a refused address shows the reason", p._portScanCard().includes("only scans devices on your own network"));
els["ps-host"] = { value: "   " };
await p._scanPorts();
must("an empty address asks for one and sends nothing", p._portScanCard().includes("Type the device&#39;s IP address") && sent.length === 2);

// ---- wide scan
els["ps-host"] = { value: "10.0.0.213" };
const wideReply = (open, counts, complete = true) => ({ host: "10.0.0.213", address: "10.0.0.213", wide: true, total: 10000, complete, counts: { open: open.length, closed: 9990, "no answer": 0, skipped: 0, ...counts }, results: open.map((x) => row(...x, "open")) });
const wides = [wideReply([]), wideReply([[8883, "MQTT over TLS"], [4321, ""]]), wideReply([[4321, ""]], { skipped: 300, closed: 9600 }, false)];
let widN = 0; sent.length = 0;
p._hass.callWS = async (m) => { sent.push(m); return wides[widN++]; };
must("wide scan button is on the card", p._portScanCard().includes('data-act="scan-ports-wide"') && p._portScanCard().includes("Wide scan (1-10,000)"));
await p._scanPorts(true);
must("wide scan sends wide=true and says no open port", sent[0].wide === true && p._portScanCard().includes("No open port found") && p._portScanCard().includes("Checked ports 1 to 10,000"));
await p._scanPorts(true);
const w2 = p._portScanCard();
must("second wide scan lists open ports and what changed", w2.includes("2 open") && w2.includes("4321 is now open") && w2.includes("8883 (MQTT over TLS)") && w2.includes("wide scan"));
await p._scanPorts(true);
const w3 = p._portScanCard();
must("an incomplete wide scan says so and shows a port that closed", w3.includes("Incomplete") && w3.includes("300 ports were not checked") && w3.includes("8883 is no longer open"));
p._hass.callWS = async (m) => ({ host: "10.0.0.213", address: "10.0.0.213", wide: false, results: [row(502, "Modbus TCP", "closed")] });
await p._scanPorts(false);
must("a normal scan after wide ones does not compare against a wide scan", !p._portScanCard().includes("Changed since") && !p._portScanCard().includes("No change since"));

// ---- alert banners: every kind the coordinator raises reads as a sentence
p.live.alerts = ["offline:a", "alarm:a:Meter 1 communication failure", "stuck:b", "tariffdrift", "gridsign:b"];
const ab = p._alertsBanner();
must("alert banners name the battery and say what is wrong", ab.includes("A: offline") && ab.includes("A: reports: Meter 1 communication failure")
  && ab.includes("B: was told to charge") && ab.includes("cheap-rate hours no longer match") && ab.includes("B: its grid reading") && !ab.includes(": tariffdrift") && !ab.includes("undefined"));
p.live.alerts = [];

// ---- a battery edit whose save fails keeps testing that battery (its saved secret and open connection), not a new one
{
  const btn = (act, ds = {}) => ({ target: { closest: (sel) => (sel === "[data-close-bg]" ? null : { dataset: { act, ...ds }, closest: () => null }) } });
  const saved = p._collectBattery; p._collectBattery = (id) => ({ device_id: id || "new", name: "A", kind: "custom", connection: {} });
  const calls = []; p._hass.callWS = async (m) => { calls.push(m); if (m.type === "homepower/device/save") throw new Error("capacity is required"); return {}; };
  p._batteryModal = () => {}; await p._click(btn("edit-battery", { id: "a" }));
  await p._click(btn("save-battery", { id: "a" }));
  const tb = p._testBattery; let tested = null; p._testBattery = (id) => { tested = id; };
  await p._click(btn("test-battery"));
  must("a failed battery save keeps the battery being edited", tested === "a");
  p._testBattery = tb; p._collectBattery = saved;
}

// ---- the month-by-month tariff chart keeps every grid line inside the chart
{
  const svg = p._monthChart({ months: ["2026-08", "2026-09", "2026-10"], totals: { A: [47, 40, 12], B: [30, 44, 9] }, cheaper_than_current: null }, "£");
  const ys = [...svg.matchAll(/<line [^>]*y1="([-\d.]+)"/g)].map((m) => +m[1]);
  must("month chart grid lines all sit inside the plot", ys.length >= 3 && ys.every((v) => v >= -0.01 && v <= 200.01) && svg.includes("£60"));
  // drawn like the other charts: a fixed height with the labels as text at the panel's size, not a picture that grows with the window
  must("month chart has a fixed height and its labels outside the picture", /preserveAspectRatio="none" style="height:\d+px"/.test(svg) && !/<text/.test(svg) && svg.includes(">26-08<") && svg.includes(">26-10*<"));
}

// ---- override: a cleared box is "not set" (full power / to full), not 0
{
  const btn = (act, ds = {}) => ({ target: { closest: (sel) => (sel === "[data-close-bg]" ? null : { dataset: { act, ...ds }, closest: () => null }) } });
  const root = p.shadowRoot, qs = root.querySelector, qsa = root.querySelectorAll;
  root.querySelector = (sel) => (sel.includes("o-mode") ? { value: "charge" } : qs(sel));
  root.querySelectorAll = (sel) => (sel.includes("o-dev") ? [{ value: "a" }] : qsa(sel));
  els["o-pw"] = { value: "" }; els["o-soc"] = { value: " " }; els["o-min"] = { value: "60" };
  const calls = []; p._hass.callWS = async (m) => { calls.push(m); return {}; };
  await p._click(btn("save-override"));
  must("a cleared override box is sent as not set", calls[0] && calls[0].power_w === null && calls[0].target_soc === null);
  root.querySelector = qs; root.querySelectorAll = qsa;
}

// ---- times on the plan are shown on the home's clock, not the browser's
{
  p._hass.config = { time_zone: "Pacific/Auckland" };
  const at = Date.UTC(2026, 0, 15, 0, 0);                         // 13:00 in Auckland (summer, UTC+13)
  // (compared in the panel's locale, British English with no Home Assistant locale given: never the machine's own, which
  // on a US-English machine wrote "01:00 PM")
  const fmt = (timeZone) => new Date(at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone });
  must("plan times use Home Assistant's time zone", p._fmtT(at, 3600e3) === fmt("Pacific/Auckland") && fmt("Pacific/Auckland") === "13:00",
    `${p._fmtT(at, 3600e3)} / ${fmt("Pacific/Auckland")}`);
  p._hass.config = { time_zone: "Not/AZone" };
  must("an unknown zone falls back to the browser's clock", typeof p._fmtT(at, 3600e3) === "string");
  p._hass.config = {};
}

// ---- a register watch stops when the panel is hidden
{
  let stopped = 0; const ws = p._watchStop; p._watchStop = () => { stopped++; };
  p.disconnectedCallback();
  must("hiding the panel stops a register watch", stopped === 1);
  p._watchStop = ws;
}

// ---- day plan, grid events and solar strings
{
  const t0 = Date.now() - 600e3, iso = (i) => new Date(t0 + i * 1800e3).toISOString();
  p._preview = { segments: {}, conflicts: [], notes: [], plan: [],
    prices: Array.from({ length: 12 }, (_, i) => ({ start: iso(i), end: iso(i + 1), price: i === 4 ? 0.35 : 0.2, cheap: false })),
    day_plan: { until: iso(8), budget_wh: 3000, used_wh: 1800, threshold: 0.082, export_now_w: 0, hold_now: true, holds: true,
      slots: Array.from({ length: 8 }, (_, i) => ({ start: iso(i), end: iso(i + 1), import: 0.2, export: 0.15, load_wh: 200, house_wh: i === 0 ? 0 : 200, export_wh: i === 4 ? 1500 : 0 })) },
    events: [{ start: iso(6), end: iso(8) }] };
  const ch = p._priceChart();
  must("price chart shows planned export, kept energy and the grid event", ch.includes("Exporting planned") && ch.includes("exporting about") && ch.includes("kept for dearer hours")
    && ch.includes("Grid event (saving session)") && ch.includes("Stored energy:"));
  p._preview.day_plan.holds = false;                    // export only: the half-hours left out are not held, so nothing says 'kept'
  const ch2 = p._priceChart();
  must("without 'keep for dearer hours' nothing is shown as kept", ch2.includes("Exporting planned") && !ch2.includes("kept for dearer hours") && !ch2.includes("Kept for dearer hours"));
  const pvh = p._pvHtml({ total_w: 3600, strings: [{ string: 1, state: "ok", volts: 360, amps: 5, watts: 1800, today_share: 50, usual_share: 50 },
    { string: 2, state: "dead", volts: 301, amps: 0, watts: 0, note: "PV2 has given almost nothing" }, { string: 3, state: "unused" }] });
  must("solar strings table (details sheet part)", pvh.includes("PV1") && pvh.includes("Not producing") && !pvh.includes("PV3") && pvh.includes("All strings"));
  // early in the day (too little solar yet for today's share): only the usual share, not "today - of the solar"
  const pvh2 = p._pvHtml({ total_w: 300, strings: [{ string: 1, state: "ok", volts: 360, amps: 0.4, watts: 150, today_share: null, usual_share: 50.9 }] });
  must("a string's share before today's is known: just the usual one", pvh2.includes("usually 50.9% of the solar") && !pvh2.includes("today -"), pvh2);
  must("details sheet methods come from panel-details.js", typeof p._detailsHtml === "function" && typeof p._haDeviceHtml === "function");
  const st3 = p._settingsView();
  must("settings: paid export, wear, grid events, charge before an event", ["st-export_rates_entity", "st-export_discharge", "st-wear_cost", "st-event_entity", "st-event_charge_pct"].every((k) => st3.includes(k)));
}

// ---- the EcoFlow live feed says whether it is working, and why not
{
  p.live = { ...p.live, ecoflow_live: { on: true, connected: true, messages: 42, problem: null } };
  must("settings: a connected live feed says so", p._settingsView().includes("connected, 42 updates received"));
  p.live = { ...p.live, ecoflow_live: { on: true, connected: false, messages: 0, problem: "aiomqtt is not installed: using polling only" } };
  must("settings: a live feed that is not working says why", p._settingsView().includes("not connected (aiomqtt is not installed: using polling only)"));
  p.live = { ...p.live, ecoflow_live: { on: false, connected: false, messages: 0, problem: null } };
  must("settings: nothing said while the live feed is off", !p._settingsView().includes("Right now:"));
}

// ---- the Overview's "Power, last ..." chart: the house's grid power as a line of its own (#52)
{
  const now = Date.now();
  p.data = { ...p.data, devices: [dev("a", "A")], entity_ids: { devices: { a: { power: "sensor.a_p" } }, grid_power: "sensor.hp_grid" } };
  p._hist = { a: Array.from({ length: 60 }, (_, i) => ({ t: now - (60 - i) * 5000, p: 1200 })),
              __grid: Array.from({ length: 60 }, (_, i) => ({ t: now - (60 - i) * 5000, p: i < 30 ? 2600 : -900 })) };
  p._flowMinV = 30; p._flowBack = null;
  const h = p._flowChart();
  must("power chart: a grid line", h.includes('data-key="__grid"') && h.includes(">Grid<") && h.includes('stroke-dasharray="7 5"'));
  must("power chart: the scale covers the grid's 2.6 kW", /2[.,]?\d* kW|3 kW|3[.,]0 kW/.test(h));
  must("power chart: the caption says what each sign means", h.includes("Grid: above 0 = importing, below = exporting"));
  // longer periods: the grid's history comes from Home Assistant's statistics, with the batteries'
  let asked = null;
  p._hass = { states: {}, callWS: async (m) => { asked = m; return { "sensor.hp_grid": [{ start: now - 3 * 3600e3, mean: 400 }, { start: now - 2 * 3600e3, mean: -300 }] }; } };
  p._flowMinV = 180; p._flowBack = null;
  await p._backfillFlow();
  must("power chart: the grid sensor's history is fetched", asked && asked.statistic_ids.includes("sensor.hp_grid") && asked.statistic_ids.includes("sensor.a_p"));
  const h2 = p._flowChart();
  const gridPath = (h2.match(/<path[^>]*stroke="var\(--primary-text-color, #3c4043\)"[^>]*>/) || [""])[0];
  must("power chart: and drawn before the page was open", (gridPath.match(/L/g) || []).length >= 3);
  // the legend hides it like any other line
  // a stretch with no grid reading (the source dropped out for 40 minutes) is a break in the line, not a made-up straight line
  p._hist.__grid = [...Array.from({ length: 20 }, (_, i) => ({ t: now - 3600e3 + i * 5000, p: 500 })),
                    ...Array.from({ length: 20 }, (_, i) => ({ t: now - 600e3 + i * 5000, p: -500 }))];
  p._flowMinV = 60; p._flowBack = null;
  const hg = p._flowChart();
  const gp = (hg.match(/<path[^>]*stroke="var\(--primary-text-color, #3c4043\)"[^>]*>/) || [""])[0];
  must("power chart: a gap in the readings breaks the line", (gp.match(/M/g) || []).length === 2);
  const bp = (hg.match(/<path d="[^"]*"[^>]*stroke="(?!var\(--primary-text-color, #3c4043\))[^"]*"/) || [""])[0];
  must("power chart: a battery read all along stays one line", (bp.match(/M/g) || []).length === 1);
  // thinned for drawing (thousands of readings), a 20-minute gap is still a break: no averaged point lands inside it
  p._hist.__grid = [...Array.from({ length: 2000 }, (_, i) => ({ t: now - 3 * 3600e3 + i * 2000, p: 800 })),
                    ...Array.from({ length: 2000 }, (_, i) => ({ t: now - 3 * 3600e3 + 4000e3 + 1200e3 + i * 2000, p: -800 }))];
  p._flowMinV = 180; p._flowBack = { key: "x", at: Date.now(), data: {} };
  const ht = p._flowChart();
  const tp = (ht.match(/<path[^>]*stroke="var\(--primary-text-color, #3c4043\)"[^>]*>/) || [""])[0];
  must("power chart: thinning the readings does not bridge a gap", (tp.match(/M/g) || []).length === 2);
  const pts = p._downsample(p._hist.__grid.map((x) => ({ t: x.t, v: x.p })), 300, 15 * 60e3);
  const gapStart = now - 3 * 3600e3 + 3998e3, gapEnd = now - 3 * 3600e3 + 5200e3;
  must("power chart: no thinned point inside the gap", !pts.some((x) => x.t > gapStart + 1 && x.t < gapEnd - 1) && pts.length <= 302);
  // while Home Assistant restarts (no live update), the page records no reading, not the last figures again
  {
    const keepHist = p._hist;
    p._hist = {}; p._loaded = true; p.live = { ...p.live, grid_w: 1500, devices: { a: { online: true, power_w: 700 } } };
    p.data.devices = [{ ...dev("a", "A"), driver: "anker_modbus" }];
    p._liveAt = Date.now(); p._lastSample = 0; p._sample();
    p._liveAt = Date.now() - 120e3; p._lastSample = 0; p._sample();          // two minutes without a live update
    must("samples: a live reading is recorded", p._hist.__grid[0].p === 1500 && p._hist.a[0].p === 700);
    must("samples: none while no live updates come (not the old figures again)", p._hist.__grid[1].p === null && p._hist.a[1].p === null);
    p._hist = keepHist; p.data.devices = [dev("a", "A")];
  }
  p._toggleSeries("flow", "__grid");                       // a click on its legend entry
  const h3 = p._flowChart();
  must("power chart: the grid line can be hidden from the legend", h3.includes('data-key="__grid"') && h3.includes('aria-pressed="false"') && !h3.includes('stroke="var(--primary-text-color, #3c4043)" stroke-width="1.8"'));
  p._toggleSeries("flow", "__grid");
}

// ---- optional advice and extras (#256-#263): off shows nothing; each card on its own
{
  const keepLive = p.live, keepSet = p.data.settings;
  p.live = { ...keepLive, advice: {}, currency: "£", setup: [] };
  must("advice: nothing shown when off", p._adviceCards() === "");
  const baseAdvice = {
    losses: { a: { days: [{ day: "2026-12-01", in_kwh: 5, out_kwh: 4, loss_kwh: 0.8, cost: 0.11, idle_kwh: 0.1 }, { day: "2026-12-02", in_kwh: 1, out_kwh: 1, loss_kwh: null, cost: null, idle_kwh: 0 }], loss_kwh_day: 0.8, cost_day: 0.11, idle_kwh_day: 0.05, share: 16 } },
    efficient_first: true,
    peak_import: [{ day: "2026-12-01", kwh: 0.8, cost: 0.23, stored_kwh: 25, price: 0.289, from: "22:00", causes: { a: "not_discharging", b: null } }],
    sized: { from: "2026-12-02T07:30:00+00:00", hours: 16, use_kwh: 9.2, solar_kwh: 3, share: 0.5, margin_pct: 15, floor_pct: 10, target_pct: 62, levels: { days: 7, top_pct: 96, low_pct: 57 }, held_kwh: 6.8, goal_follows: false, controlled: false },
    base_load: { nights: 7, house_w: 580, sockets: [{ name: "Server <b>", w: 120, year: 300.5 }], unmetered_w: 460, unmetered_year: 1150, house_year: 1450, price: 0.285, risen: { now_w: 650, before_w: 400 } },
    runs: { "sensor.wash": { name: "Washer", runs: [{ start: "2026-12-01T10:00:00+00:00", end: "2026-12-01T12:00:00+00:00", kwh: 0.9, cost: 0.12 }], now: { kwh: 0.2, cost: 0.03 } }, "sensor.p": { name: "Printer", runs: [], now: null } },
    frost: { night: "2026-12-01", low_c: -3, below_c: 0, reserve_kwh: 3, nights: 2, guess: false, active: true, pct: 35 },
    storm: { entity: "sensor.lightning", value: 12, on: true, below: 20, above: null } };
  p.live.advice = { ...baseAdvice };
  const ad = p._adviceCards();
  // the warranty: its dates day-month-year, as they are typed (never month first)
  p.live.advice = { warranty: { batteries: { a: { limits: [{ kind: "years", limit: 10, used_pct: 9.5, reached: "2036-01-15" }], own_counter: true, out_kwh: 1, rate_kwh_day: 1 } }, unmatched: [] } };
  const wa = p._adviceCards();
  p.live.advice.warranty.batteries.a.limits[0].limit = 1;
  must("advice: a warranty of 1 year, not 1 years (#866)", /<td>1 year<\/td>/.test(p._adviceCards()) && wa.includes("<td>10 years</td>"));
  must("advice: warranty dates are day-month-year", wa.includes("15-01-2036") && !wa.includes("2036-01-15") && !/Jan|01\/15/.test(wa), wa.slice(0, 300));
  p.live.advice = { ...baseAdvice };
  must("advice: losses card", ad.includes("Battery losses") && ad.includes("0.8 kWh") && ad.includes("£0.11") && ad.includes("16% of what went in") && ad.includes("The most efficient battery is used first"));
  must("advice: standard-rate import card", ad.includes("Standard-rate import with charge stored") && ad.includes("22:00") && ad.includes("A: not discharging (its own schedule or mode)"));
  must("advice: what is lost giving it back is said once measured (#877)", !ad.includes("lose giving it back") && (() => {
    p.live = { ...p.live, advice: { ...baseAdvice, sized: { ...baseAdvice.sized, given_pct: 80 } } };
    const h = p._adviceCards(); p.live = { ...p.live, advice: baseAdvice };
    return h.includes("plus 15% and the 20% the batteries lose giving it back: charging to about <b>62%</b>");
  })());
  must("advice: sized charge card", ad.includes("about <b>62%</b>") && ad.includes("reached about 96%") && ad.includes("6.8 kWh less") && ad.includes("monitor-only"));
  must("advice: always-on load card", ad.includes("580 W") && ad.includes("Server &lt;b&gt;") && ad.includes("460 W") && ad.includes("£1150.00 a year") && ad.includes("Risen to about 650 W"));
  must("advice: appliance runs card", ad.includes("Washer") && ad.includes("Running: 0.2 kWh so far") && ad.includes("No run recorded yet."));
  must("insights view carries the advice", p._insightsView().includes("Battery losses"));
  // more extras (#359-#366): each card only with its figures
  const keepAdvice = p.live.advice;
  p.live.advice = { ...keepAdvice, idle_year: { a: 36.5 },
    cross: { days: [{ day: "2026-12-01", kwh: 1.2, lost_kwh: 0.18, cost: 0.05 }], today_kwh: 0.3, loss_share: 0.15 },
    full_charge: { a: { name: "A", days: 9, last: "2026-11-28", overdue: true, phase: "charge" }, b: { name: "B", days: 2, last: null, overdue: false }, c: { name: "C", days: 9, last: null, overdue: true, phase: "empty" }, d: { name: "D", days: 9, last: null, overdue: true, stopped: 90 }, e: { name: "E", days: 9, last: null, overdue: true, stopped: 71, short: true } }, full_charge_days: 7, full_charge_lift: true, full_charge_now: true, full_charge_empty: true,
    payback: { cost: 6000, saved: 1500, pct: 25, left: 4500, rate_day: 2, paid_back: false, date: "2033-02-03" },
    carbon: { days: [{ day: "2026-12-01", kg: 1.4 }], month_kg: 9.2, year_kg: 120, source: true },
    voltage: { days: [{ day: "2026-12-01", max_v: 258.4, min_v: 236, mins_high: 42, trips: 2 }], high: 253 }, quiet_held: 2 };
  const ex = p._adviceCards();
  must("extras: idle drain a year (#361)", ex.includes("(£36.50 a year)"));
  must("extras: batteries charging from each other (#359)", ex.includes("Batteries charging from each other") && ex.includes("1.2 kWh") && ex.includes("About 15%"));
  must("extras: full charges (#360)", ex.includes("Full charges") && ex.includes("28-11-2026") && !ex.includes("2026-11-28") && ex.includes("overdue") && ex.includes("not since HomePower started watching") && ex.includes("no room kept for solar"));
  must("extras: a full charge by itself (#1250)", ex.includes("to be charged to 100% at its next charge") && ex.includes("being emptied into the house first") && ex.includes("took no more at 90%") && ex.includes("no further than 71% in three days") && ex.includes("Set to be emptied to 0%"));
  must("settings: emptying is warned against where it is ticked (#1250)", (() => { p.setTab = "extras"; const h = p._settingsForm ? p._settingsForm() : p._settingsView(); return h.includes("⚠ Best left off") && h.includes("nothing for a power cut"); })());
  must("extras: payback (#362)", ex.includes("Saved so far: £1500.00 of £6000.00 (25%)") && ex.includes("03-02-2033") && !ex.includes("2033-02-03"));
  must("extras: CO2 avoided (#364)", ex.includes("This month: about 9.2 kg") && ex.includes("01-12: 1.4 kg") && !ex.includes("12-01: 1.4 kg") && !ex.includes("CO2 added"));
  must("extras: grid voltage (#366)", ex.includes("258.4 V") && ex.includes("Minutes at 253 V or more") && ex.includes(">2<"));
  must("extras: quiet hours (#365)", ex.includes("2 phone message(s) held"));
  p.live.advice = { ...p.live.advice, cross: { days: [], today_kwh: 0, loss_share: 0.15 }, full_charge_lift: false, full_charge_empty: false, voltage: { days: [], high: 253 },
    payback: { cost: 6000, saved: 7000, pct: 116.7, left: 0, rate_day: 2, paid_back: true, date: null }, carbon: { days: [], month_kg: 0, year_kg: 0, source: false } };
  const ex2 = p._adviceCards();
  must("extras: nothing yet", !ex2.includes("Set to be emptied") && ex2.includes("None seen yet.") && ex2.includes("No reading yet.") && ex2.includes("Paid back.") && ex2.includes("Needs a carbon intensity forecast") && ex2.includes("A reminder after 7 days without reaching 100% (or the charge limit"));
  p.live.advice = { ...p.live.advice, payback: { cost: 6000, saved: 10, pct: 0.2, left: 5990, rate_day: null, paid_back: false, date: null }, idle_year: { a: null } };
  must("extras: payback with no rate yet", p._adviceCards().includes("needs a week of savings"));
  p.live.advice = { ...p.live.advice, carbon: { days: [{ day: "2026-12-01", kg: -0.6 }], month_kg: -0.6, year_kg: 3, source: true } };
  must("extras: CO2 below 0 is said to be added", p._adviceCards().includes("A figure below 0 is CO2 added"));
  p.live.advice = { ...p.live.advice, payback: { cost: 6000, saved: 10, pct: 0.2, left: 5990, rate_day: -0.4, paid_back: false, date: null } };
  p.live.advice = { ...p.live.advice, payback: { ...p.live.advice.payback, year: true } };
  must("extras: payback by a whole year, too slow", p._adviceCards().includes("The last twelve months saved"));
  p.live.advice = { ...p.live.advice, payback: { ...p.live.advice.payback, rate_day: 2, date: "2033-02-03" } };
  must("extras: payback by a whole year", p._adviceCards().includes("At the last twelve months' rate") && !p._adviceCards().includes("moves with the season"));
  p.live.advice = { ...p.live.advice, payback: { ...p.live.advice.payback, year: false } };
  must("extras: payback by 30 days moves with the season", p._adviceCards().includes("moves with the season"));
  p.live.advice = { ...p.live.advice, payback: { ...p.live.advice.payback, rate_day: -0.4, date: null } };
  must("extras: payback losing money: no 'needs a week'", p._adviceCards().includes("too little to project") && !p._adviceCards().includes("needs a week of savings"));
  // the extras of #410-#420: each card only with its figures
  p.live.advice = { ...keepAdvice,
    bill: { rows: [{ day: "2026-12-08", own_kwh: 12.5, sup_kwh: 10, own_cost: 2, sup_cost: 2.5, whole: true }, { day: "2026-12-09", own_kwh: 3, sup_kwh: 4, own_cost: 1, sup_cost: null, whole: false }],
      drift: { days: 7, own_kwh: 87.5, sup_kwh: 70, kwh_pct: 25, own_cost: 17.5, sup_cost: 17.5, cost_pct: 0 }, limit_pct: 10 },
    soiling: { recent: 0.7, usual: 0.9, drop_pct: 22.2, flagged: true, weeks: [{ week: "2026-11-01", ratio: 0.9, days: 5 }] },
    gauge: [{ did: "a", name: "Garage <b>", day: "2026-12-09", at: "10:01", kind: "jump", from: 31, to: 22 }, { did: "a", name: "Garage", day: "2026-12-09", at: "11:00", kind: "stuck", from: 5, to: 5, kwh: 1.2 }],
    year: { 2026: { text: "2026 (3 months recorded): saved", by_month: [{ month: "2026-01", saved: 3, pv_kwh: 5, import_kwh: 3 }, { month: "2026-02", saved: null }] } },
    heat: { entities: ["water_heater.tank"], held: { "water_heater.tank": { base: 50, set_to: 55, phase: "boost" } }, boost: 5, cut: 2 },
    octopus: { region: "C", region_name: "London", at: "2026-12-10T08:00:00+00:00", tariffs: ["Octopus Go"] } };
  const mx = p._adviceCards();
  must("more: bill check (#410)", mx.includes("Bill check") && mx.includes("12.5 / 10") && mx.includes("(+25%)") && mx.includes("Further apart than 10%") && mx.includes("(not counted whole)"));
  must("more: panels against the forecast (#415)", mx.includes("Panels against the forecast") && mx.includes("0.7 of the forecast") && mx.includes("worth a look") && mx.includes("11-01: 0.9"));
  must("more: charge readings (#416)", mx.includes("Charge readings") && mx.includes("jumped 31% to 22%") && mx.includes("sat at 5% while 1.2 kWh flowed") && mx.includes("Garage &lt;b&gt;"));
  must("more: year in review (#419)", mx.includes("Year in review") && mx.includes("2026 (3 months recorded)") && mx.includes("01-2026") && !mx.includes("null") && mx.includes("<td class=\"nw\">02-2026</td><td>–</td><td>–</td><td>–</td>"));
  const stx = p._settingsView();
  must("more: settings fields (#410-#419)", ["st-bill_kwh_entity", "st-heat_entities", "st-preview_time", "st-notify_routes", "st-octopus_region", "st-good_time_sensors", "do-export-setup"].every((k) => stx.includes(k)));
  must("more: heating now (#413)", stx.includes("water_heater.tank raised to 55 (your own 50)"));
  must("more: Octopus prices read (#411)", stx.includes("prices read") && stx.includes("Octopus Go"));
  p.live.advice = { ...p.live.advice, bill: { rows: [], drift: null, limit_pct: 10 }, soiling: { recent: null, usual: null, drop_pct: null, flagged: false, weeks: [] }, gauge: [], year: {},
    heat: { entities: ["climate.hall"], held: { "climate.hall": { base: 20, set_to: 18, phase: "cut" } } }, octopus: { region: "C", at: null, tariffs: [] } };
  const mx2 = p._adviceCards();
  must("more: nothing yet", mx2.includes("Needs at least 5 whole days") && mx2.includes("Needs a few weeks") && mx2.includes("No jump or stuck reading") && mx2.includes("Nothing recorded yet."));
  const stx2 = p._settingsView();
  must("more: heating lowered, Octopus waiting", stx2.includes("climate.hall lowered to 18") && stx2.includes("Reading today"));
  p.live.advice = { ...p.live.advice, soiling: { recent: 0.7, usual: 0.9, drop_pct: 22, flagged: false, chance: true, weeks: [] }, bill: { rows: [], drift: { days: 7, own_kwh: 70, sup_kwh: 70, kwh_pct: 0, cost_pct: null }, limit_pct: 10 }, heat: { entities: [], held: {} } };
  must("more: bill within the limit", p._adviceCards().includes("Within 10%."));
  must("more: a fall that may be chance (#883)", p._adviceCards().includes("may be chance") && !p._adviceCards().includes("worth a look at the panels"));
  p.live.advice = { ...p.live.advice, octopus: undefined, heat: undefined };
  must("more: Octopus off", p._settingsView().includes("public price list"));
  p.live.advice = keepAdvice;
  p.live.advice.sized = { ...p.live.advice.sized, controlled: true, goal_follows: true, held_kwh: null };
  must("advice: sized, a goal follows usual use", p._adviceCards().includes("A goal follows your usual use"));
  p.live.advice.sized = { ...p.live.advice.sized, goal_follows: false, solar_kwh: null };
  { const { default: EN } = await import("../custom_components/homepower/frontend/i18n/en.js"), said = p._adviceCards();      // by the names the goal form gives them (#975)
    must("advice: sized, tick the goal's options, by their names", ["plan.work_the_target_out_from_my", "plan.charge_less_when_the_coming_solar"].every((k) => EN[k] && said.includes(EN[k].split(" (")[0]))); }
  p.live.advice.sized = { needs: "cheap_hours", levels: null };
  must("advice: sized needs the cheap hours", p._adviceCards().includes("Needs the cheap-rate hours") && p._adviceCards().includes("still being recorded"));
  p.live.advice.sized = { target_pct: null, levels: null };
  must("advice: sized still learning", p._adviceCards().includes("Still learning your usual use"));
  p.live.advice = { losses: {}, peak_import: [], base_load: { nights: 1, house_w: 400, sockets: [], unmetered_w: 400, unmetered_year: null, house_year: null, price: null, risen: null } };
  const empty = p._adviceCards();
  must("advice: empty losses and imports say so", empty.includes("No whole day recorded yet.") && empty.includes("None in the last week.") && !empty.includes("a year"));
  p.live.advice = { frost: { low_c: null, reserve_kwh: null, active: false }, storm: { value: null } };
  must("settings: frost and storm notes", p._frostText().includes("No forecast low") && p._frostText().includes("Still learning") && p._stormText() === "");
  p.live.advice = { frost: { low_c: -2, reserve_kwh: 3, nights: 1, guess: false } };
  must("settings: a frost reserve from 1 night, not 1 nights (#866)", p._frostText().includes("on 1 night as cold"));
  p.live.advice = { frost: { low_c: -2, reserve_kwh: 12, guess: true, active: true, pct: 60 }, storm: { value: 30, on: false } };
  must("settings: frost guessed, storm reading", p._frostText().includes("for 6 hours") && p._frostText().includes("Keeping 60% now") && p._stormText().includes("Now 30."));
  p.live.advice = {};
  must("settings: frost off", p._frostText() === "Off.");
  p.data.settings = { ...keepSet, appliance_extras: true };
  const sv = p._settingsView();
  must("settings: the advice section and the new fields", sv.includes("st-losses_report") && sv.includes("st-frost_below_c") && sv.includes("st-storm_number_entity") && sv.includes("st-appliance_energy_entities"));
    const apc = p._applianceCard();
  must("appliances: a delay-start number may be picked with the extras on", apc.includes('data-dom="switch,input_boolean,number,input_number"') && apc.includes("its own delay start"));
  p.data.settings = keepSet;
  must("appliances: switches only with the extras off", p._applianceCard().includes('data-dom="switch,input_boolean"'));
  p.live.setup = [{ key: "hint:notify", ok: false, title: "Alerts are not sent to a phone", detail: "", action: "set", target: "settings", setting: "notify_service", value: "notify.mobile_app_x" }];
  must("setup hint: Use this sets the one setting", p._setupCard(false).includes('data-act="setup-set" data-k="notify_service" data-v="notify.mobile_app_x"'));
  p.live = keepLive;
}
