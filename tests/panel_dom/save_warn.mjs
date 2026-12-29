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
const alerts = [], calls = [];
globalThis.alert = (m) => alerts.push(m); globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=1`);
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, callWS: async (m) => { calls.push(m); if (m.type === "homepower/get") return payload.get;
  if (m.type === "homepower/schedule/save") return { ...m.schedule, warnings: ["The target (5%) is not above A's minimum charge (10%)."] };
  if (m.type === "homepower/goal/save") return { ...m.goal, warnings: [] }; return {}; },
  connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
await wait(200);
el.tab = "schedules"; el._render();
const root = el.shadowRoot;
root.querySelector('[data-act="add-schedule"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
await wait(50);
const modal = root.getElementById("modal");
const ids = [...modal.querySelectorAll("[id]")].map((e) => e.id).filter((i) => i.startsWith("sc-") || i.startsWith("s-") || i.startsWith("sch"));
console.log("modal ids:", ids.slice(0, 12).join(","));
const idEl = root.getElementById('s-name');
idEl.value = "My night";
root.getElementById("s-ss").value = "1/10"; root.getElementById("s-se").value = "31-03";      // typed day first
root.querySelector('[data-act="save-schedule"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
await wait(100);
const saved = calls.find((c) => c.type === "homepower/schedule/save");
console.log("saved call:", !!saved, "| alerts:", JSON.stringify(alerts));
// a season is typed and shown day first (DD-MM) and kept month first (MM-DD); a one-off date shown DD-MM-YYYY
const seasonOk = saved && saved.schedule.season_start === "10-01" && saved.schedule.season_end === "03-31";
console.log(seasonOk ? "ok   season typed day first is saved month first" : `FAIL season saved as ${saved && saved.schedule.season_start}/${saved && saved.schedule.season_end}`);
el.data.schedules = [{ id: "s1", device_ids: [], mode: "hold", start: "00:00", end: "06:00", days: [0, 1, 2, 3, 4, 5, 6], enabled: true,
  season_start: "10-01", season_end: "03-31", on_date: "2026-12-25", priority: 0, presence: "any", source: "grid" }];
el._lastHtml = null; el.tab = "schedules"; el._render();
const card = root.querySelector(".sch") ? root.querySelector(".sch").textContent : "";
const listOk = card.includes("01-10 → 31-03") && card.includes("25-12-2026") && !card.includes("2026-12-25");
console.log(listOk ? "ok   schedules list shows the season and date day first" : `FAIL list: ${card.slice(0, 200)}`);
// opened and saved again, a schedule keeps its power: 2450 W is not rounded; none set is the battery's most, not 3000 W (#704)
const big = Math.max(1000, ...el.data.devices.map((d) => Math.max(d.max_charge_w, d.max_discharge_w)));
const again = (power_w, mode = "charge") => { el._scheduleModal({ ...el.data.schedules[0], mode, power_w, on_date: null }, false); return el._collectSchedule().power_w; };
const kept = [again(2450), again(2455), again(big + 300), again(null), again(null, "hold")], sl = root.getElementById("s-pw");
el._closeModal();
const powerOk = kept[0] === 2450 && kept[1] === 2455 && kept[2] === big + 300 && kept[3] === big && kept[4] === null && +sl.value === Math.min(3000, big);
console.log(powerOk ? "ok   a schedule's power is kept as it was" : `FAIL power ${JSON.stringify(kept)} of ${big}`);
const ok = seasonOk && powerOk && listOk && !!saved && alerts.length === 1 && alerts[0].startsWith("Saved, but note:") && alerts[0].includes("minimum charge") && !el._modal;
console.log(ok ? "ok   warning shown after save, modal closed" : "FAIL warning path");
// renamed: one save that says its old name (it keeps its place in the list), never a second copy and a delete (#938)
calls.length = 0;
el._scheduleModal(el.data.schedules[0], false);
root.getElementById("s-name").value = "Renamed";
root.querySelector('[data-act="save-schedule"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
await wait(100);
const ren = calls.filter((c) => /schedule\/(save|delete)/.test(c.type));
const renOk = ren.length === 1 && ren[0].was === "s1" && ren[0].schedule.id === "Renamed" && ren[0].new === true && !("was" in saved);      // (only a rename says it: the server before a restart does not know it)
console.log(renOk ? "ok   a rename is one save with the old name" : `FAIL a rename sent ${JSON.stringify(ren)}`);
// a button clicked twice sends its command once: the second of a new battery's saves would be refused as already there (#1117)
const real = el._hass.callWS; let went = 0;
el._hass = { ...el._hass, callWS: async (m) => { went++; await wait(30); if (m.type === "homepower/pause") throw new Error("no"); return { n: went }; } };
const say = [], dev = { type: "homepower/device/save", device: { device_id: "x" }, new: true };
const twice = await Promise.all([el._call(dev, (m) => say.push(m)), el._call({ ...dev }, (m) => say.push(m)), el._call({ ...dev, new: false }, (m) => say.push(m))]);
const reads = await Promise.all([el._call({ type: "homepower/x" }, undefined, true), el._call({ type: "homepower/x" }, undefined, true)]);
const no = await Promise.all([el._call({ type: "homepower/pause" }, (m) => say.push(m)), el._call({ type: "homepower/pause" }, (m) => say.push(m))]);
const later = await el._call(dev, (m) => say.push(m)); el._hass.callWS = real;
const onceOk = JSON.stringify(twice) === "[true,false,true]" && reads[0].n === reads[1].n && JSON.stringify(no) === "[false,false]" && say.length === 1 && later === true && went === 5;
console.log(onceOk ? "ok   a double click sends once" : `FAIL a double click: ${JSON.stringify([twice, reads, no, say, later, went])}`);
process.exit(!process.exitCode && ok && renOk && onceOk ? 0 : 1);
