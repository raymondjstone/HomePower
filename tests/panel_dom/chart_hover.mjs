// Hovering a line chart shows the time and each line's value there, and keeps it through a redraw (#279).
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event", "KeyboardEvent", "MutationObserver"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=hover`); await customElements.get("homepower-panel").ready;
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };
const tick = () => new Promise((r) => setTimeout(r, 0));

const p = document.createElement("homepower-panel");
document.body.appendChild(p);
const root = p.shadowRoot || p.attachShadow({ mode: "open" });
root.innerHTML = `<div id="app"></div>`;
const app = root.getElementById("app");
for (const k of ["pointermove", "pointerdown"]) root.addEventListener(k, (e) => p._plotHover(e));
root.addEventListener("pointerout", (e) => p._plotOut(e));
const obs = new MutationObserver(() => p._plotRehover()); obs.observe(root, { childList: true, subtree: true });

const t0 = Date.UTC(2026, 11, 5, 10, 0), t1 = t0 + 3600e3;
const pts = (f) => Array.from({ length: 61 }, (_, i) => ({ t: t0 + i * 60e3, v: f(i) }));
const draw = () => {
  app.innerHTML = p._plot([{ name: "Ultra <X>", color: "#f00", pts: pts((i) => i * 100) }, { name: "Grid", color: "#00f", pts: pts(() => -250) },
    { name: "Empty", color: "#0f0", pts: [] }], { lo: -500, hi: 6000, ticks: [0, 3000, 6000], tmin: t0, tmax: t1, fmtY: (v) => `${v} W`, ariaLabel: "Power" })
    + p._plot([{ name: "Far", color: "#000", pts: [{ t: t0, v: 1 }, { t: t0 + 60e3, v: 2 }] }], { lo: 0, hi: 2, ticks: [0, 2], tmin: t0, tmax: t1, fmtY: (v) => `${v}`, ariaLabel: "Sparse" });
  for (const svg of app.querySelectorAll("svg")) svg.getBoundingClientRect = () => ({ left: 100, top: 0, width: 600, height: 200, right: 700, bottom: 200 });
};
draw();
const [main, sparse] = app.querySelectorAll(".plot-main[data-plot]");
const tip = () => app.querySelector(".plot-main .plot-tip"), cur = () => app.querySelector(".plot-main .plot-cur");
must("hidden at first", tip().hidden && cur().hidden);
const move = (el, x, type = "pointermove") => { const e = new w.Event(type, { bubbles: true, composed: true }); e.clientX = x; e.clientY = 50; el.querySelector("svg").dispatchEvent(e); };
move(main, 400);                                 // half way: 10:30
must("shows on hover", !tip().hidden && !cur().hidden);
must("each line's value, formatted", tip().textContent.includes("Ultra <X>: 3000 W") && tip().textContent.includes("Grid: -250 W"), tip().textContent);
must("names escaped", tip().innerHTML.includes("Ultra &lt;X&gt;"), tip().innerHTML);
must("a line with no readings left out", !tip().textContent.includes("Empty"));
must("the time", /:[03]0/.test(tip().querySelector("b").textContent), tip().textContent);
must("cursor at the pointer", cur().style.left === "50%" && tip().style.left === "50%" && !tip().classList.contains("lft"), cur().getAttribute("style") + " / " + tip().getAttribute("style"));
move(main, 650);                                 // near the right: the box is on the cursor's left
must("box flips to the left near the right edge", tip().classList.contains("lft") && tip().style.right === "8.33%" && tip().style.left === "", tip().getAttribute("style"));
move(main, 50);                                  // left of the chart: its start
must("clamped to the start", tip().textContent.includes("Ultra <X>: 0 W"), tip().textContent);

draw();                                          // readings arrive: the page is redrawn
await tick();
must("stays through a redraw", !tip().hidden && tip().textContent.includes("Ultra <X>: 0 W"), tip().textContent);

const sp = app.querySelectorAll(".plot-main[data-plot]")[1];
move(sp, 600);                                   // no reading anywhere near that time
must("nothing near: nothing shown", sp.querySelector(".plot-tip").hidden);
move(sp, 100);
must("a sparse chart's first reading", !sp.querySelector(".plot-tip").hidden && sp.querySelector(".plot-tip").textContent.includes("Far: 1"));

const out = new w.Event("pointerout", { bubbles: true, composed: true }); out.relatedTarget = null;
sp.querySelector("svg").dispatchEvent(out);
must("hidden when the pointer leaves", [...app.querySelectorAll(".plot-tip")].every((x) => x.hidden) && p._hoverAt === null);
// a finger lifted: the values stay to be read, and go at the next tap elsewhere (#1079)
move(sp, 100);
const lift = new w.Event("pointerout", { bubbles: true, composed: true }); lift.pointerType = "touch"; lift.relatedTarget = null;
sp.querySelector("svg").dispatchEvent(lift);
must("a finger lifted: the values stay", !sp.querySelector(".plot-tip").hidden);
const tap = new w.Event("pointerdown", { bubbles: true, composed: true }); tap.pointerType = "touch"; tap.clientX = 0; app.dispatchEvent(tap);
must("a tap elsewhere hides them", sp.querySelector(".plot-tip").hidden);
const inside = new w.Event("pointerout", { bubbles: true, composed: true }); inside.relatedTarget = sp.querySelector(".plot-cur");
move(sp, 100); sp.querySelector("svg").dispatchEvent(inside);
must("moving within the chart keeps it", !sp.querySelector(".plot-tip").hidden);
const off = new w.Event("pointermove", { bubbles: true, composed: true }); off.clientX = 0; app.dispatchEvent(off);
must("pointer elsewhere on the page hides it", sp.querySelector(".plot-tip").hidden);
app.dispatchEvent(off);
must("and stays hidden", sp.querySelector(".plot-tip").hidden);
p._hoverAt = { key: "gone", f: 0.5 }; p._plotRehover();
must("a chart no longer drawn: nothing", [...app.querySelectorAll(".plot-tip")].every((x) => x.hidden));
p._hoverAt = null;

// the real charts are keyed apart (two charge-level charts can be on a page: the Overview's and a battery's sheet)
p.data = { devices: [{ device_id: "a", name: "A" }], entity_ids: { devices: {} }, settings: {} };
p._hist = { a: Array.from({ length: 30 }, (_, i) => ({ t: Date.now() - (30 - i) * 60e3, s: 50 + i, p: 100 * i })) };
p._hass = { callWS: async () => ({}) };
const a = p._socChart(p.data.devices, "overview"), b = p._socChart(p.data.devices, "details");
must("charge charts keyed apart", a.includes('data-plot="soc:overview"') && b.includes('data-plot="soc:details"'));
const fl = p._flowChart();
must("the power chart can be hovered", fl.includes('class="plot-main" data-plot='));

const css = fs.readFileSync(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "panel-util.js"), "utf8");
must("a sideways drag is the chart's, up and down the page's", /\.plot-main\{[^}]*touch-action:pan-y pinch-zoom/.test(css));

console.log(failures ? `${failures} FAILED` : "chart hover OK");
process.exitCode = failures ? 1 : 0;
