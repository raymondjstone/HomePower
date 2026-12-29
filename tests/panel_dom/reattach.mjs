// The panel keeps working after Home Assistant detaches and re-attaches it, and typing in the port-scan box survives a refresh.
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(process.argv[2] || path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=1`);
let subs = 0, unsubs = 0;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, callWS: async (m) => (m.type === "homepower/get" ? payload.get : m.type === "homepower/diagnostics" ? payload.diag : {}),
  connection: { subscribeMessage: () => { subs++; return Promise.resolve(() => { unsubs++; }); } } };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
await wait(200);
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };
must("subscribed once at the start", subs === 1 && el._timer, `${subs}`);
el.remove(); await wait(20);
must("detached: unsubscribed and the timer stopped", unsubs === 1 && !el._timer, `${unsubs}`);
document.body.appendChild(el); await wait(100);
must("re-attached: subscribed again and the timer runs", subs === 2 && !!el._timer, `${subs}`);
el.remove(); document.body.appendChild(el); await wait(100);
must("detached and attached again keeps exactly one live feed", subs === 3 && unsubs === 2, `${subs}/${unsubs}`);

el.tab = "diagnostics"; await el._tabLoad(); el._render();
const box = el.shadowRoot.getElementById("ps-host");
box.value = "192.168.1.5"; box.dispatchEvent(new w.Event("input", { bubbles: true, composed: true }));
el._render();
must("typed scan address survives a re-render", el.shadowRoot.getElementById("ps-host").value === "192.168.1.5", el.shadowRoot.getElementById("ps-host").value);
// a header button redraws the page but keeps unsaved Settings edits
el.tab = "settings"; await el._tabLoad(); el._render();
const fld = [...el.shadowRoot.querySelectorAll('[id^="st-"]')].find((e) => e.type === "text" || e.type === "number");
if (fld) {
  const keep = fld.value; fld.value = "123456";
  el.live.backup = !el.live.backup; el._keepForm = true; el._render(); el._keepForm = false;
  const after = el.shadowRoot.getElementById(fld.id);
  must("an unsaved Settings edit survives a header-button redraw", after.value === "123456", `${fld.id}: ${after.value} (was ${keep})`);
} else must("a settings text field exists to test", false);
// ...and a look at another page of Home Assistant (detached, attached again: the data is reloaded and the page redrawn) too
if (fld) {
  const f2 = el.shadowRoot.getElementById(fld.id); f2.value = "654321";
  el.remove(); await wait(20);
  el._lastHtml = null;                                   // (so the reload really redraws the page)
  document.body.appendChild(el); await wait(150);
  must("an unsaved Settings edit survives the panel being detached and attached again", el.shadowRoot.getElementById(fld.id).value === "654321",
    el.shadowRoot.getElementById(fld.id).value);
}
// Detached and attached again while the first load is still running: one timer and one live feed afterwards, not two; and
// detached when the load finishes: nothing left running for a hidden panel
{
  const realSet = globalThis.setInterval, realClear = globalThis.clearInterval, live = new Set();
  globalThis.setInterval = (...a) => { const id = realSet(...a); live.add(id); return id; };
  globalThis.clearInterval = (id) => { live.delete(id); realClear(id); };
  const slow = (subsN) => ({ states: {}, callWS: async (m) => { if (m.type === "homepower/get") { await wait(150); return payload.get; } return {}; },
    connection: { subscribeMessage: () => { subsN.n++; return Promise.resolve(() => { subsN.n--; }); } } });
  const s1 = { n: 0 }, p1 = document.createElement("homepower-panel"); document.body.appendChild(p1); p1.hass = slow(s1);
  await wait(40); p1.remove(); await wait(10); document.body.appendChild(p1);
  await wait(400);
  const mine = [...live].filter((id) => id === p1._timer).length;
  must("attached again during the first load: one timer, one live feed", live.size === 1 && mine === 1 && s1.n === 1,
    `${live.size} timers started since (one is the panel's: ${mine}), feeds ${s1.n}`);
  p1.remove(); await wait(20);
  const s2 = { n: 0 }, p2 = document.createElement("homepower-panel"); document.body.appendChild(p2); p2.hass = slow(s2);
  const before = live.size;
  await wait(40); p2.remove(); await wait(400);
  must("detached when the first load ends: no timer and no live feed left", live.size === before && !p2._timer && s2.n === 0,
    `${live.size} vs ${before} timers, feeds ${s2.n}`);
  document.body.appendChild(p2); await wait(100);
  must("...and attached again it starts both", !!p2._timer && s2.n === 1, `${s2.n}`);
  p2.remove();
  globalThis.setInterval = realSet; globalThis.clearInterval = realClear;
}
// Live updates with only the parts that changed (#873): put together they are the whole view, whatever the page changed itself
// meanwhile; a HomePower that refuses them is asked for whole views
{
  const asked = [], cb = [];
  let refuse = false;
  const p = document.createElement("homepower-panel"); document.body.appendChild(p);
  p.hass = { states: {}, callWS: async (m) => (m.type === "homepower/get" ? payload.get : {}),
    connection: { subscribeMessage: (f, m) => { asked.push(m); cb.push(f); return refuse ? Promise.reject(new Error("extra keys not allowed")) : Promise.resolve(() => {}); } } };
  await wait(150);
  const whole = { ...payload.get.live, paused: false, grid_w: 100, extra: 1 };
  cb[0](whole);
  p.live = { ...p.live, paused: true }; p.live.backup = "typed here";            // as its own switches do before the server answers
  cb[0]({ changed: { grid_w: 250 }, gone: ["extra"] });
  must("a change goes onto what the server sent", p.live.grid_w === 250 && p.live.paused === false && p.live.backup === whole.backup
    && !("extra" in p.live) && Object.keys(p.live).length === Object.keys(whole).length - 1, JSON.stringify([p.live.grid_w, p.live.paused, p.live.backup]));
  cb[0]({ ...whole, grid_w: 7 });
  must("a whole view replaces everything", p.live.grid_w === 7 && p.live.extra === 1);
  must("changes are asked for", asked[0].changes === true, JSON.stringify(asked[0]));
  refuse = true; p._subscribe(); await wait(20);
  refuse = false; p._subscribe(); await wait(20);
  must("refused: whole views are asked for next", asked[1].changes === true && !("changes" in asked[2]), JSON.stringify(asked));
  p.remove();
}
// On a phone whose screen goes behind the status bar the page keeps clear of it itself (#1078): opened from the sidebar, not in
// a dashboard (whose toolbar is above it), nor where Home Assistant has already left the room around it
{
  const custom = { config: { _panel_custom: { name: "homepower-panel" } } }, box = document.createElement("div"); document.body.appendChild(box);
  const made = (panel) => { const p = document.createElement("homepower-panel"); p.panel = panel; box.appendChild(p); return p; };
  const own = made(custom), dash = made({ config: {} });
  must("from the sidebar: keeps clear itself", own.hasAttribute("safe") && !dash.hasAttribute("safe"));
  dash.panel = custom;
  must("told where it is only after it is attached", dash.hasAttribute("safe"));
  box.style.paddingTop = "20px"; own.remove(); box.appendChild(own);
  must("room already left around it: not twice", !own.hasAttribute("safe"));
  own.hass = { states: {}, callWS: async (m) => (m.type === "homepower/get" ? payload.get : {}), connection: { subscribeMessage: () => Promise.resolve(() => {}) } };
  must("the starting page has the rule too", own.shadowRoot.innerHTML.includes(":host([safe]) header{border-top"));
  await wait(150);
  must("and the page itself", own.shadowRoot.innerHTML.includes(":host([safe]) header{border-top"));
  box.remove();
}
// a label's explanation, which the mouse shows by resting on it, comes with a tap of a finger (#1080)
{
  const p = el, box = p.shadowRoot.getElementById("tip"), at = p.shadowRoot.getElementById("app");
  at.innerHTML = `<span class="chip" id="t1" title="Why: 1 < 2\nsecond line"><i id="in">Why idle</i></span><button id="t2" title="Move earlier">x</button><span id="t3">plain</span>`;
  const tapOn = (id, kind = "touch") => { const el = at.querySelector("#" + id);
    const d = new w.Event("pointerdown", { bubbles: true, composed: true }); d.pointerType = kind; el.dispatchEvent(d); el.dispatchEvent(new w.Event("click", { bubbles: true, composed: true })); };
  must("nothing shown at first", box.hidden);
  tapOn("in"); must("a tap shows the label's text", !box.hidden && box.textContent === "Why: 1 < 2\nsecond line", box.textContent);
  tapOn("in"); must("the same again hides it", box.hidden && box.textContent === "");
  tapOn("in"); tapOn("t2"); must("a button keeps its own tap", box.hidden);
  tapOn("in"); tapOn("t3"); must("a tap elsewhere hides it", box.hidden);
  tapOn("in", "mouse"); must("a mouse has the text already", box.hidden);
}
process.exit(failures || process.exitCode ? 1 : 0);
