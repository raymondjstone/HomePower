// The panel's translations (frontend/i18n/): every key used exists in English and every English text is used; a translation
// keeps the placeholders and markup of the English and is listed in LANGS; no English is written into the panel again (the
// extraction tool finds nothing left to move); and the whole panel works in another language: with every text replaced (a
// pseudo-language loaded the real way, from Home Assistant's language), every tab renders and every button can be pressed.
import fs from "fs";
import { execFileSync } from "child_process";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.join(HERE, "..", "..");
const FRONT = path.join(ROOT, "custom_components", "homepower", "frontend");
const I18N = path.join(FRONT, "i18n");
const PAYLOAD = process.argv[2] || path.join(HERE, "payload.json");
let failures = 0;
const must = (name, ok, extra = "") => { console.log(ok ? "ok  " : "FAIL", name, ok ? "" : extra); if (!ok) failures++; };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

// ------------------------------------------------------------------ the files
const enMod = await import(pathToFileURL(path.join(I18N, "en.js")).href);
const EN = enMod.default, LANGS = enMod.LANGS;
must("en.js has the texts and the list of translations", Object.keys(EN).length > 1000 && Array.isArray(LANGS));
{ // a key written twice: JavaScript keeps the last one without a word, so the first text (and whoever relied on it) is lost
  const keys = [...fs.readFileSync(path.join(I18N, "en.js"), "utf8").matchAll(/^\s*"([^"]+)":/gm)].map((m) => m[1]);
  const twice = keys.filter((k, i) => keys.indexOf(k) !== i);
  must("no key is written twice in en.js", twice.length === 0, twice.join(", "));
}
const sources = fs.readdirSync(FRONT).filter((f) => f.endsWith(".js")).map((f) => fs.readFileSync(path.join(FRONT, f), "utf8")).join("\n");
const used = new Set([...sources.matchAll(/_t\("([^"]+)"/g)].map((m) => m[1]));
const dynamic = (k) => /^util\.(mode|day)_/.test(k);                   // filled in by panel-util's setTexts
const missing = [...used].filter((k) => !(k in EN));
must("every text the panel looks up is in en.js", missing.length === 0, missing.slice(0, 10).join(", "));
const unused = Object.keys(EN).filter((k) => !used.has(k) && !dynamic(k));
must("every text in en.js is used (run tools/i18n_extract.mjs after removing text)", unused.length === 0, unused.slice(0, 10).join(", "));

{ // a lowercase word or two alone in a tag (a chip's "locked", "cheapest"): the extraction tool takes those for keys, so they
  // are looked for here; a unit (kWh, W, °C...) is the same in every language
  const UNITS = new Set(["kWh", "kW", "W", "Wh", "V", "A", "Hz", "h", "min", "s", "x"]);
  const shown = [];
  for (const f of fs.readdirSync(FRONT).filter((x) => x.endsWith(".js"))) {
    for (const m of fs.readFileSync(path.join(FRONT, f), "utf8").matchAll(/>([A-Za-z][A-Za-z ]*[A-Za-z]|[A-Za-z])</g)) {
      if (!UNITS.has(m[1]) && !/^(Home Power|Try again)$/.test(m[1])) shown.push(`${f}: ${m[1]}`);     // (the start-up shell: pre())
    }
    // ... or straight after a value, to the end of a text or attribute ("${name} meter", aria-label="${title} history")
    for (const m of fs.readFileSync(path.join(FRONT, f), "utf8").matchAll(/\}[ (]+([a-z]{3,}(?: [a-z]+)*)\)?["<`]/g)) {
      if (!/^(tbody|tr|td)$/.test(m[1])) shown.push(`${f}: \${...} ${m[1]}`);       // (a selector: "#reg-t-${id} tbody")
    }
    // ... or a lowercase word alone as a shown attribute (placeholder="unchanged"): the tool takes it for a key ("glow" is
    // an MQTT topic to type, the same in every language)
    for (const m of fs.readFileSync(path.join(FRONT, f), "utf8").matchAll(/\b(?:title|aria-label|placeholder|alt)="([a-z][a-z ]*)"/g)) {
      if (m[1] !== "glow") shown.push(`${f}: ="${m[1]}"`);
    }
    // ... or just before a value in an inline tag ("lowest <b>${n}</b>": the tag round the value hid the word from the tool)
    for (const m of fs.readFileSync(path.join(FRONT, f), "utf8").matchAll(/[`>]([a-z]{3,}(?: [a-z]+)*):? <(?:b|strong|i|em|span)>\$\{/g)) {
      shown.push(`${f}: ${m[1]} <b>\${...}`);
    }
  }
  must("no word is written into a tag untranslated", shown.length === 0, shown.join(", "));
}
const attrOnly = Object.entries(EN).filter(([, v]) => /[a-zA-Z-]+="/.test(v) && !/<[a-zA-Z]/.test(v)).map(([k]) => k);
must("no text is a bit of a tag (its attribute markup stays in the code, only the words are translated)", attrOnly.length === 0, attrOnly.join(", "));
const withId = Object.entries(EN).filter(([, v]) => /\bid="/.test(v)).map(([k]) => k);
must("no text holds an element the code looks up by id (a translation could break it)", withId.length === 0, withId.join(", "));
// a key the code builds (a lifetime counter's "bat:<id>_in", a Flow branch's "b:<id>:more", a file name) is never text: a
// translation of it would break the lookup
const keyLike = Object.entries(EN).filter(([, v]) => /^[a-z_]+:\{[a-z_0-9]+\}/.test(v) || /^\{?[a-z_0-9]+\}?[:_][a-z_0-9{}:]*$/.test(v)).map(([k]) => k);
must("no text is a key the code builds (a translation could break the lookup)", keyLike.length === 0, keyLike.join(", "));
// whole inline tags may be in a text; the end of a tag begun in the code (`title="...">`) may not: a translation would break it
const torn = Object.entries(EN).filter(([, v]) => /["']\s*\/?>|<[^>]*$/.test(v.replace(/<[a-zA-Z][^<>]*>|<\/[a-zA-Z]+>/g, ""))).map(([k]) => k);
must("no text holds a piece of a tag (the end of one begun in the code)", torn.length === 0, torn.join(", "));

{
  // every _t("key", {values}) gives exactly the values its English text uses (a missing one shows "{name}" on the page)
  const { createRequire } = await import("module");
  const req = createRequire(path.join(HERE, "package.json"));
  const acorn = req("acorn"), walk = req("acorn-walk");
  const want = (s) => new Set([...String(s).matchAll(/\{([A-Za-z0-9_]+)\}/g)].map((m) => m[1]));
  const off = [];
  for (const f of fs.readdirSync(FRONT).filter((x) => x.endsWith(".js"))) {
    const src = fs.readFileSync(path.join(FRONT, f), "utf8");
    walk.full(acorn.parse(src, { ecmaVersion: "latest", sourceType: "module" }), (n) => {
      if (n.type !== "CallExpression" || n.callee.name !== "_t" || n.arguments[0]?.type !== "Literal" || !(n.arguments[0].value in EN)) return;
      const obj = n.arguments[1];
      if (obj && obj.type !== "ObjectExpression") return;
      const given = new Set(obj ? obj.properties.map((p) => p.key.name ?? p.key.value) : []), need = want(EN[n.arguments[0].value]);
      if ([...need].some((x) => !given.has(x)) || [...given].some((x) => !need.has(x))) off.push(`${f}: ${n.arguments[0].value}`);
    });
  }
  must("every lookup gives exactly the values its text uses", off.length === 0, off.slice(0, 8).join(", "));
}

const holes = (s) => [...String(s).matchAll(/\{([A-Za-z0-9_]+)\}/g)].map((m) => m[1]).sort().join(",");
const tags = (s) => [...String(s).matchAll(/<\/?([a-zA-Z0-9]+)/g)].map((m) => m[0]).sort().join(",");
const files = fs.readdirSync(I18N).filter((f) => f.endsWith(".js") && f !== "en.js").map((f) => f.slice(0, -3));
must("every translation file is listed in LANGS, and every listed one exists", files.sort().join() === [...LANGS].sort().join(), `files ${files} LANGS ${LANGS}`);
for (const code of files) {
  const tr = (await import(pathToFileURL(path.join(I18N, `${code}.js`)).href)).default;
  const extra = Object.keys(tr).filter((k) => !(k in EN));
  must(`${code}: only keys that English has`, extra.length === 0, extra.slice(0, 10).join(", "));
  const broken = Object.entries(tr).filter(([k, v]) => k in EN && (typeof v !== "string" || !v.trim() || holes(v) !== holes(EN[k]) || tags(v) !== tags(EN[k])
    || (v.split('"').length !== EN[k].split('"').length)));
  must(`${code}: each text keeps the English one's {placeholders}, tags and quotes`, broken.length === 0, broken.slice(0, 5).map(([k]) => k).join(", "));
}
let left = "";
try { execFileSync(process.execPath, [path.join(ROOT, "tools", "i18n_extract.mjs"), "--check"], { encoding: "utf8" }); } catch (e) { left = String(e.stdout || e); }
must("no English written into the panel (node tools/i18n_extract.mjs moves it into en.js)", left === "", left.split("\n").slice(0, 8).join(" | "));

// ------------------------------------------------------------------ the panel in another language
const payload = JSON.parse(fs.readFileSync(PAYLOAD, "utf8"));
// a second battery, so the views drawn only for several batteries (the home battery card, its flow icon) are checked too
{
  const g = payload.get, d0 = g.devices[0], id2 = d0.device_id + "2";
  g.devices.push({ ...d0, device_id: id2, name: "Second" });
  g.live.devices[id2] = { ...g.live.devices[d0.device_id] };
  g.live.combined = { ...(g.live.combined || {}), total: 2, online: 2, soc: g.live.combined?.soc ?? 50, flow_w: 1500 };
}
const dom = new JSDOM("<!doctype html><body></body>", { url: "http://localhost/", pretendToBeVisual: true });
const w = dom.window;
for (const k of ["HTMLElement", "customElements", "document", "Node", "Event", "MouseEvent", "CustomEvent", "Blob", "FileReader"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "navigator", { value: { clipboard: { writeText: async () => {} } }, configurable: true });
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true; globalThis.prompt = () => null;
URL.createObjectURL = () => "blob:x"; URL.revokeObjectURL = () => {};
w.HTMLAnchorElement.prototype.click = function () {};
const rejections = [];
process.on("unhandledRejection", (e) => rejections.push(e));
let replyDetails = null;        // what the battery sheet is sent (set by sheet())
const replies = (m) => {        // as tests/panel_dom/panel_dom.mjs answers
  switch (m.type) {
    case "homepower/get": return payload.get;
    case "homepower/diagnostics": return payload.diag;
    case "homepower/preview": return payload.preview;
    case "homepower/tariffs/compare": return payload.tariffs;
    case "homepower/backups": return { backups: [] };
    case "homepower/debug": return { made_at: "now" };
    case "homepower/device/test": return { ok: true, steps: [{ name: "sent hold", ok: true, detail: "d" }] };
    case "homepower/device/scan": return { holding: { 10001: 5 }, input: { 10002: 7 }, order: "big", names: {} };
    case "homepower/device/read_registers": return { values: { 10001: 5 }, order: "big", names: {} };
    case "homepower/device/details": return replyDetails || { actual: {}, registers: [], settings: [] };
    case "homepower/device/setting": return { settings: [] };
    case "homepower/whatif": if (payload.whatif_error) throw new Error(payload.whatif_error); return payload.whatif;
    case "homepower/schedule/save": case "homepower/goal/save": return { ...(m.schedule || m.goal), warnings: ["a warning"] };
    default: return {};
  }
};
const hass = { states: {}, language: "en", locale: { language: "en" },
  callWS: async (m) => JSON.parse(JSON.stringify(m.type === "homepower/powercuts/refresh" ? payload.get.live.powercuts : m.type === "homepower/powercuts/map" ? payload.powercuts_map : m.type === "homepower/lightning/map" ? payload.lightning_map : m.type === "homepower/warnings/refresh" ? payload.get.live.warnings : replies(m) ?? {})),
  callService: async () => {},
  connection: { subscribeMessage: (cb) => { setTimeout(() => cb(payload.get.live), 10); return Promise.resolve(() => {}); } } };

const TAG = "?v=1.2.3-i18n";
const PANEL = pathToFileURL(path.join(FRONT, "homepower-panel.js")).href;
await import(`${PANEL}${TAG}`);
const U = await import(pathToFileURL(path.join(FRONT, "panel-util.js")).href + TAG);     // the same module the panel uses
const el = document.createElement("homepower-panel");
document.body.appendChild(el);
el.hass = hass;
await wait(300);
const root = el.shadowRoot, app = () => root.getElementById("app");
const TABS = ["overview", "flow", "plan", "schedules", "inverters", "meters", "sockets", "powercuts", "weather", "insights", "diagnostics", "settings"];
const prefixes = [...new Set(Object.keys(EN).map((k) => k.split(".")[0]))];
const rawKey = new RegExp(`\\b(${prefixes.join("|")})\\.[a-z0-9_]{3,}\\b`);
// The page's structure: what logic decides (rows, buttons, inputs, cards...), not the words. It must be the same in every
// language: a difference means some code went by the English wording (comparing a translated text with a value).
const SHAPE = ["tr", "td", "th", "button", "input", "select", "option", "textarea", "details", "li", "h2", "h3", "svg", "a", ".card", ".chip", "[data-act]"];
const shape = (node) => SHAPE.map((s) => `${s}:${node.querySelectorAll(s).length}`).join(" ")
  // and what the code picks by state: icons and classes (a choice made by comparing a translated text would differ)
  + " icons:" + [...node.querySelectorAll("ha-icon")].map((i) => i.getAttribute("icon")).sort().join(",")
  + " classes:" + [...node.querySelectorAll("[class]")].map((e) => e.getAttribute("class")).sort().join(",");
const shapes = {};
const DETAILS = { actual: { soc: 62 }, registers: [], settings: [
  { key: "work_mode", label: "Operating mode", kind: "select", group: "Controls", value: 0, unit: "", options: [{ value: 0, label: "Self-consumption" }, { value: 1, label: "Time-of-use" }], hint: "", locked: "" },
  { key: "charge_limit", label: "Charging limit", kind: "number", group: "Controls", value: 100, unit: "%", min: 80, max: 100, step: 1, options: [], hint: "", locked: "" },
  { key: "watchdog", label: "Comms watchdog", kind: "number", group: "Configuration", value: 600, unit: "s", min: 30, max: 3600, step: 1, options: [], hint: "", locked: "" }] };
async function sheet() {           // a battery's details sheet, with settings in both groups the backend sends
  replyDetails = DETAILS;
  await el._batteryDetails(el.data.devices[0].device_id);
  await wait(20);
  const m = root.getElementById("modal");
  const s = shape(m), text = m.textContent;
  el._closeModal();
  replyDetails = null;
  return { s, text };
}
for (const tab of TABS) {
  el.tab = tab; el._modal = null; await el._tabLoad(); el._render(); el._flowPatch(); await wait(10);      // (_flowPatch: the Flow chart's live figures, written after the drawing)
  const m = app().textContent.match(rawKey);
  must(`English: tab ${tab} shows its texts, no keys`, app().innerHTML.length > 300 && !m, m ? m[0] : "");
  shapes[tab] = shape(app());
}
const enSheet = await sheet();
must("English is marked and laid out as English, whatever Home Assistant's own direction (#1031)", el.lang === "en" && el.dir === "ltr", el.outerHTML.slice(0, 80));
// The same random states (values removed or nulled, as render_fuzz.mjs does), drawn in each language: their structure must match
// state by state. This reaches the code paths one payload does not (offline, missing figures, warnings...).
function fuzzShapes(n) {
  const clone = (x) => JSON.parse(JSON.stringify(x));
  let seed = 11; const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff);
  const mutate = (o, depth = 0) => {
    if (!o || typeof o !== "object" || depth > 4) return;
    for (const k of Object.keys(o)) { const r = rnd(); if (r < 0.06) o[k] = null; else if (r < 0.09) delete o[k]; else mutate(o[k], depth + 1); }
  };
  const keep = { data: el.data, live: el.live, tab: el.tab }, out = [];
  const err = console.error; console.error = () => {};
  for (let i = 0; i < n; i++) {
    const live = clone(payload.get.live); mutate(live);
    el.live = live; el.data = clone(payload.get); el.data.live = live;
    if (rnd() < 0.3) mutate(el.data.devices);
    el.tab = TABS[i % TABS.length]; el._lastHtml = null; el._modal = null;
    try { el._render(); out.push(shape(app())); } catch (e) { out.push("threw " + e.message); }
  }
  console.error = err;
  Object.assign(el, keep); el._lastHtml = null; el._render();
  return out;
}
const enFuzz = fuzzShapes(400);
// press one button on a tab: what it shows (its dialog's structure, or the page's), and any error
async function press(tab, act) {
  el.tab = tab; el._modal = null; el._render();
  const target = root.querySelector(`[data-act="${act}"]`);
  if (!target) return null;
  const before = rejections.length;
  try { target.dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); } catch (e) { rejections.push(e); }
  await wait(20);
  const err = rejections.length > before ? String(rejections.at(-1)?.stack || rejections.at(-1)).split("\n").slice(0, 3).join(" | ") : null;
  const m = el._modal ? root.getElementById("modal") : null;
  const out = { err, shape: m ? shape(m) : null, keys: m ? (m.textContent.match(rawKey) || [null])[0] : null };
  if (el._modal) el._closeModal();
  return out;
}
must("English: the battery sheet shows its settings in both groups", /Operating mode/.test(enSheet.text) && /Comms watchdog/.test(enSheet.text), enSheet.text.slice(0, 200));

// a pseudo-language: every text wrapped in ⟦ ⟧, its placeholders and markup kept; loaded as a real translation file would be
const PSEUDO = "zz";
const pseudo = Object.fromEntries(Object.entries(EN).map(([k, v]) => [k, `⟦${v}⟧`]));
const file = path.join(I18N, `${PSEUDO}.js`);
fs.writeFileSync(file, "export default " + JSON.stringify(pseudo) + ";\n");
try {
  U.setTexts(null, null, [PSEUDO]);
  el.hass = { ...hass, language: "zz-QQ", locale: { language: "zz-QQ" } };         // a regional variant: its base language is used
  await wait(200);
  must("Home Assistant's language is followed (zz-QQ uses zz)", el._lang === "zz-QQ" && U.MODES.charge.label === "⟦Charge⟧" && U.DAYS[0] === "⟦Mon⟧");
  must("a translation is marked with its language and follows Home Assistant's direction", el.lang === "zz-QQ" && !el.hasAttribute("dir"), el.outerHTML.slice(0, 80));
  const bad = (text) => /undefined|NaN|\[object Object\]/.test(text);
  const leftover = new Map();        // I18N_REPORT=1: text still in English in the translated panel (beside data: names, ids)
  for (const tab of TABS) {          // the same structure as in English (before any button is pressed)
    el.tab = tab; el._modal = null; await el._tabLoad(); el._render(); el._flowPatch(); await wait(10);      // (_flowPatch: the Flow chart's live figures, written after the drawing)
    must(`translated: tab ${tab} has the same structure as in English`, shape(app()) === shapes[tab], `${shapes[tab]}\n  vs ${shape(app())}`);
    if (process.env.I18N_REPORT) {
      let outside = app().textContent;
      while (/⟦[^⟦⟧]*⟧/.test(outside)) outside = outside.replace(/⟦[^⟦⟧]*⟧/g, " ");     // innermost first: texts nest
      for (const m of outside.matchAll(/[A-Za-z][A-Za-z' -]{2,}[A-Za-z]/g)) leftover.set(m[0].trim(), tab);
    }
  }
  if (process.env.I18N_REPORT) for (const [s, tab] of [...leftover].sort()) console.log(`  left in English (${tab}): ${s}`);
  const zzFuzz = fuzzShapes(400);
  const differ = zzFuzz.map((x, i) => (x === enFuzz[i] ? null : i)).filter((i) => i !== null);
  must("translated: 400 random states have the same structure as in English", differ.length === 0,
    differ.slice(0, 3).map((i) => `state ${i} (${TABS[i % TABS.length]}):\n    ${enFuzz[i]}\n vs ${zzFuzz[i]}`).join("\n"));
  const zzSheet = await sheet();
  must("translated: the battery sheet has the same structure, its settings in both groups", zzSheet.s === enSheet.s && /Operating mode/.test(zzSheet.text) && /Comms watchdog/.test(zzSheet.text),
    `${enSheet.s}\n  vs ${zzSheet.s}`);
  { // the question before a battery's switch is changed: "on" / "off" in the language too
    replyDetails = { ...DETAILS, settings: [{ key: "eps", label: "Backup output", kind: "switch", group: "Controls", value: false, unit: "", options: [], hint: "", locked: "" }] };
    await el._batteryDetails(el.data.devices[0].device_id); await wait(20);
    let asked = "";
    globalThis.confirm = (q) => { asked = q; return false; };
    await el._applySetting(el.data.devices[0].device_id, "eps", 1);
    globalThis.confirm = () => true; el._closeModal(); replyDetails = null;
    must("translated: the question before a switch is changed says on / off in the language", asked.includes("⟦on⟧"), asked);
    // the name a schedule template starts with, and how the battery's Home Assistant device was found, in the language too
    must("translated: a schedule template's name", ["cheap", "hold", "evening"].every((t) => /^⟦.+⟧$/.test(el._blankSchedule(t).id)),
      ["cheap", "hold", "evening"].map((t) => el._blankSchedule(t).id).join(", "));
    const keep = el._hass.devices;
    el._hass.devices = { dv1: { id: "dv1", serial_number: "SN1", name: "Box" } };
    const why = el._haDevicesFor({ ...el.data.devices[0], entities: {} }, "SN1").map((f) => f.why);
    el._hass.devices = keep;
    must("translated: how the Home Assistant device was found", why.length === 1 && /^⟦.+⟧$/.test(why[0]), why.join(", "));
  }
  for (const tab of TABS) {
    el.tab = tab; el._modal = null; await el._tabLoad();
    try { el._render(); } catch (e) { must(`translated: tab ${tab} renders`, false, String(e.stack).split("\n").slice(0, 3).join(" | ")); continue; }
    await wait(10);
    const text = app().textContent, marks = (text.match(/⟦/g) || []).length;
    must(`translated: tab ${tab} renders in the language, no keys, no undefined`, marks >= 3 && !rawKey.test(text) && !bad(text), `${marks} translated texts; ${(text.match(/.{0,30}(undefined|NaN).{0,30}/) || [""])[0]}`);
  }
  // every button, pressed in English and then in the translation from the same state: it works, and what it opens has
  // the same structure and shows no keys
  let pressed = 0, dialogs = 0;
  const dlgDiff = [];
  for (const tab of TABS) {
    el.tab = tab; el._modal = null; await el._tabLoad(); el._render(); el._flowPatch(); await wait(10);      // (_flowPatch: the Flow chart's live figures, written after the drawing)
    for (const act of [...new Set([...root.querySelectorAll("[data-act]")].map((b) => b.dataset.act))]) {
      U.setTexts(null, null);
      const a = await press(tab, act);
      U.setTexts(null, pseudo);
      const b = await press(tab, act);
      if (!a || !b) continue;
      pressed++;
      if (b.err) must(`translated: ${tab}/${act} works`, false, b.err);
      if (b.keys) must(`translated: dialog ${tab}/${act} shows no keys`, false, b.keys);
      if (a.shape || b.shape) dialogs++;
      if (a.shape !== b.shape) dlgDiff.push(`${tab}/${act}:\n    ${a.shape}\n vs ${b.shape}`);
    }
  }
  must(`translated: ${pressed} buttons work, the ${dialogs} dialogs they open have the same structure as in English`, dlgDiff.length === 0,
    dlgDiff.slice(0, 3).join("\n"));
  // back to English when the user switches back
  el.hass = { ...hass };
  await wait(100);
  el.tab = "overview"; el._render();
  must("back in English when Home Assistant's language changes back", !/⟦/.test(app().textContent) && U.MODES.charge.label === "Charge");
} finally {
  fs.rmSync(file, { force: true });
}
must("no unhandled errors", rejections.length === 0, rejections.map((e) => String(e && e.stack || e).split("\n")[0]).join(" || "));
process.exit(failures ? 1 : 0);
