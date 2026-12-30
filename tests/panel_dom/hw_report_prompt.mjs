// The hardware-report prompt on the Overview: shown for the types the backend names, Share downloads the report and opens a
// prefilled GitHub issue (model names only), and every answer is sent back and hides the prompt.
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
const opened = [];
globalThis.window = w; w.open = (u) => { opened.push(u); return null; };
w.URL.createObjectURL = () => "blob:x"; w.URL.revokeObjectURL = () => {};
globalThis.URL.createObjectURL = () => "blob:x"; globalThis.URL.revokeObjectURL = () => {};
w.HTMLAnchorElement.prototype.click = function () { opened.push("download:" + this.download); };
await import(`${PANEL}?v=h`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const sent = [];
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => { sent.push(m); return m.type === "homepower/get" ? clone(payload.get) : m.type === "homepower/hardware_report" ? { kind: "homepower hardware report", batteries: [
    { kind: payload.get.devices[0].kind, control_test: { passed: false, steps: [{ name: "Hold", ok: true }, { name: "Charge", ok: false }] }, followed_plan_pct: 91, last_error: "no answer" },
    { kind: payload.get.devices[0].kind, control_test: null, followed_plan_pct: null, last_error: null },
    { kind: payload.get.devices[0].kind, control_test: { passed: true, steps: [] }, followed_plan_pct: 0 }, { kind: "another", followed_plan_pct: 5 }] } : {}; } };
await new Promise((r) => setTimeout(r, 200));

let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const kind = payload.get.devices[0].kind, label = payload.get.catalogue.profiles.find((p) => p.id === kind).label;
const show = (ask) => { el.tab = "overview"; el.live = { ...clone(el.live || {}), hw_report_ask: ask }; el._render(); };
const btn = (act) => el.shadowRoot.querySelector(`[data-act="${act}"]`);

show([]);
check(!btn("hw-share"), "nothing to ask: no prompt");
show([kind]);
check(!!btn("hw-share") && el.shadowRoot.innerHTML.includes(label), "the prompt names the battery type");
btn("hw-share").click(); await new Promise((r) => setTimeout(r, 50));
const url = opened.find((u) => u.startsWith("https://")), file = opened.find((u) => u.startsWith("download:"));
check(!!file && file.includes("hardware-report"), "Share downloads the report");
const u = new URL(url);
check(u.pathname === "/raymondjstone/HomePower/issues/new" && u.searchParams.get("title").includes(label), "and opens a GitHub issue titled with the model");
check(!/192\.168|serial|SN\d/.test(u.searchParams.get("body")), "with no addresses or serial numbers");
const said = u.searchParams.get("body");
check(said.includes(`- ${label}: Test control failed (not: Charge); followed the plan 91%; last error: no answer`) && said.includes(`- ${label}: Test control not run; followed the plan unknown`)
  && said.includes(`- ${label}: Test control passed; followed the plan 0%`) && !said.includes("another"), "the main results are in the text, for the types asked about (#1193)");
const ans = sent.filter((m) => m.type === "homepower/hardware_report/answer");
check(ans.length === 1 && ans[0].kinds[0] === kind && ans[0].never === false, "the answer is sent back");
check(!btn("hw-share"), "and the prompt goes");
show([kind]); btn("hw-never").click(); await new Promise((r) => setTimeout(r, 50));
check(sent.filter((m) => m.type === "homepower/hardware_report/answer").pop().never === true, "Don't ask again says never");
// "If the grid went down now" says what it assumes while a plug-in battery is counted (#609)
const ready = (assumes) => { el.tab = "overview"; el.live = { ...clone(el.live || {}), hw_report_ask: [], readiness: { hours: 3, capped: false, basis: "usual use", usable_kwh: 4, assumes_house: assumes } }; el._render(); return el.shadowRoot.innerHTML; };
check(ready(true).includes("This assumes the batteries can power the house in a power cut"), "the cover figure states its assumption");
check(!ready(false).includes("This assumes the batteries") && ready(false).includes("could run the house"), "and not once every battery powers the house");
process.exit(failures ? 1 : 0);
