// A monitor-only battery (sent nothing): the override dialog shows it and it cannot be picked; the plan shows its row faded.
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PAYLOAD = process.argv[2] || path.join(HERE, "payload.json");
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(PAYLOAD, "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=1`);
const get = JSON.parse(JSON.stringify(payload.get));
get.devices.push({ ...get.devices[0], device_id: "watch_only", name: "Watched", control_enabled: false });   // a second, monitor-only battery
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, callWS: async (m) => (m.type === "homepower/get" ? get : m.type === "homepower/preview" ? (payload.preview || { segments: {}, conflicts: [], plan: [] }) : {}), connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
await new Promise((r) => setTimeout(r, 200));
el._overrideModal(get.devices[0].device_id);
const boxes = [...el.shadowRoot.getElementById("modal").querySelectorAll('input[name="o-dev"]')];
const watched = boxes.find((b) => b.value === get.devices[1].device_id), ctl = boxes.find((b) => b.value === get.devices[0].device_id);
const ok = watched && watched.disabled && watched.parentElement.textContent.includes("(monitor only)") && ctl && !ctl.disabled && ctl.checked;
console.log(ok ? "ok   a monitor-only battery is shown and cannot be picked" : "FAIL monitor-only battery in the override dialog");
if (!ok) process.exitCode = 1;
el._closeModal && el._closeModal();
el.tab = "plan"; el._render(); await el._tabLoad(); await new Promise((r) => setTimeout(r, 50));
const rowTxt = [...el.shadowRoot.querySelectorAll(".tl .row .nm")].map((n) => n.textContent);
const ok2 = rowTxt.some((t) => t === "Watched (monitor only)") && !rowTxt.some((t) => t.startsWith(get.devices[0].name + " (monitor"));
console.log(ok2 ? "ok   the plan marks a monitor-only battery" : "FAIL plan rows: " + JSON.stringify(rowTxt));
if (!ok2) process.exitCode = 1;
const watchedDev = get.devices.find((x) => x.device_id === "watch_only");
el.live = { ...(el.live || {}), devices: { ...((el.live || {}).devices || {}), watch_only: { desired_mode: "charge", desired_power_w: 1500, online: true } } };
let html = ""; try { html = el._detailsHtml(watchedDev, {}, {}); } catch (e) { html = "ERR " + e.message; }
const ok3 = html.includes("Nothing: monitor only") && html.includes("the plan would say");
console.log(ok3 ? "ok   its details say nothing is sent (and what the plan would want)" : "FAIL details: " + html.slice(0, 300));
if (!ok3) process.exitCode = 1;
let card = ""; try { card = el._batCard(watchedDev, el._reading(watchedDev), 1); } catch (e) { card = "ERR " + e.message; }
const ok4 = !card.includes("Target:") && card.includes("Monitor only");
console.log(ok4 ? "ok   its Overview card shows no Target chip (nothing is sent)" : "FAIL card: " + card.slice(0, 300));
if (!ok4) process.exitCode = 1;
// nor the plan's reason as why it does what it does; a controlled battery's card has it (#1246)
el.live.devices.watch_only.reason = "schedule 'Night'";
const d0 = get.devices[0]; el.live.devices[d0.device_id] = { online: true, mode: "charge", desired_mode: "charge", reason: "schedule 'Night'" };
const cardOf = (d) => el._batCard(d, el._reading(d), 0);
const ok5 = !cardOf(watchedDev).includes("schedule &#39;Night") && !cardOf(watchedDev).includes("schedule 'Night") && /schedule (&#39;|')Night/.test(cardOf({ ...d0, control_enabled: true }));
console.log(ok5 ? "ok   nor the plan's reason" : "FAIL reason chip");
el._diag = { ...(payload.diag || {}), devices: {}, events: [], decisions: [{ t: "2026-12-31T10:00:00+00:00", did: "w", name: "Watched", mode: "charge", power_w: 2000, reason: "schedule 'Night'", unsent: "monitor_only", inputs: {} },
  { t: "2026-12-31T09:00:00+00:00", did: "w", name: "Watched", mode: "hold", reason: "goal", unsent: "", inputs: {} }, { t: "2026-12-31T08:00:00+00:00", did: "w", name: "Watched", mode: "hold", reason: "older entry", inputs: {} }] };
const sums = (el._diagView().match(/<summary>.*?<\/summary>/gs) || []).filter((s) => s.includes("Watched"));
const ok6 = sums.length === 3 && sums[0].includes("(planned, not sent: monitor only)") && !sums[1].includes("not sent") && !sums[2].includes("not sent");
console.log(ok6 ? "ok   the decision log marks what was not sent" : "FAIL decisions: " + JSON.stringify(sums));
// nor the room for solar and the dull-day reserve, which HomePower does not keep on it (#1247)
const rooms = { ceiling: 62, solar_kwh: 9.1 }, keepLive = el.live;
el.live = { ...el.live, paused: false, forecast_reserve: { active: true, pct: 40 }, forecast_saves: false, solar_room: { day: "2027-01-01", batteries: { watch_only: rooms, [d0.device_id]: rooms } } };
const on0 = { ...d0, control_enabled: true }, says = (h) => [h.includes("Room for solar: up to 62%"), h.includes("40%")];
const words = (devs) => { const k = el.data; el.data = { ...k, devices: devs }; const h = el._planWords({ segments: {}, prices: [] }), c = el._roomCosts(); el.data = k; return [h.includes("Overnight charging stops at"), c]; };
const got7 = JSON.stringify([says(cardOf(watchedDev)), says(cardOf(on0)), words([watchedDev]), words([on0])]);
const ok7 = got7 === "[[false,false],[true,true],[false,false],[true,true]]";
console.log(ok7 ? "ok   nor the room for solar or the dull-day reserve (#1247)" : "FAIL solar room: " + got7); el.live = keepLive;
// nor what only a battery under control is: held at a limit, the zero-import one, running a schedule
const zero = el.data.settings.zero_import_device, marks = (d) => { el.data.settings.zero_import_device = d.device_id;
  Object.assign(el.live.devices[d.device_id], { guard_held: true, active_schedules: ["Night-rate"], online: true });
  const h = cardOf(d), t = el._detailsHtml(d, {}, {}); return [h.includes("SOC limit reached"), h.includes("Zero-import"), h.includes("Night-rate"), /SOC limit reached<\/t[hd]>/.test(t), t.includes("Night-rate")]; };
const got8 = JSON.stringify([marks(watchedDev), marks(on0)]); el.data.settings.zero_import_device = zero;
const ok8 = got8 === "[[false,false,false,false,false],[true,true,true,true,true]]";
console.log(ok8 ? "ok   nor a limit, zero import or a running schedule" : "FAIL marks: " + got8);
if (!ok5 || !ok6 || !ok7 || !ok8) process.exitCode = 1;
process.exit(process.exitCode || 0);
