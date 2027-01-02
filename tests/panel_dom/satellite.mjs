// The satellite picture under the maps (#1459): off, no square is asked for; on, they are those in view, lie where the map's own km put
// them, stay as the map is moved, and a server that fails leaves the map as it was and is not asked again at once.
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
globalThis.window = w;
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
await import(`${PANEL}?v=sat`); await customElements.get("homepower-panel").ready;
const clone = (x) => JSON.parse(JSON.stringify(x)), sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0, AT = null;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const with_ = (m) => ({ ...clone(m), ...(AT ? { at: AT } : {}) });
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => (m.type === "homepower/get" ? clone(payload.get) : m.type === "homepower/lightning/map" ? with_(payload.lightning_map) : m.type === "homepower/powercuts/map" ? with_(payload.powercuts_shot) : {}) };
await sleep(200);
const R = el.shadowRoot, imgs = () => [...R.querySelectorAll(".msat img")];
const show = async (tab) => { el.tab = tab; el._lastHtml = null; el._render(); await sleep(20); };

await show("lightning");
check(R.getElementById("lt-svg") && !R.querySelector(".msat") && !/EOX/.test(R.querySelector("main").textContent), "off: the map alone, nothing asked of anyone");
AT = [55.95, -3.19];                                       // (the middle of Edinburgh: an example)
el.live.lightning = { ...el.live.lightning, rev: "on" }; await show("lightning");
const V = () => el._ltView();
const first = imgs();
check(first.length >= 4 && first.length <= 30 && first.every((i) => /^https:\/\/tiles\.maps\.eox\.at\/wmts\/1\.0\.0\/s2cloudless_3857\/default\/g\/\d+\/\d+\/\d+\.jpg$/.test(i.src)), `on: the ${first.length} squares in view, from EOX`);
check(first.every((i) => i.getAttribute("referrerpolicy") === "no-referrer" && i.alt === "") && R.querySelector(".msat").getAttribute("aria-hidden") === "true", "which is not told who asks, and a screen reader is not bothered");
check(/EOxCloudless https:\/\/cloudless\.eox\.at by EOX IT Services GmbH \(Contains modified Copernicus Sentinel data 2016 & 2017\)/.test(R.querySelector("main").textContent), "whose it is, in the words the licence asks for");

// Where a place on the earth is: by the map's km (core/localmap.py), and by the square it is in
const rad = Math.PI / 180, km = ([a, o], lat, lon) => [(lon - o) * 111.32 * Math.cos(((lat + a) / 2) * rad), (lat - a) * 111.2];
let worst = 0, missing = 0, most = 0, n = 0;
for (const at of [[55.95, -3.19], [-33.9, 151.2], [0, 0], [69.6, 18.9], [-17.7, 179.9]]) for (const R0 of [1.5, 4, 10, 40, 100, 300]) for (const [fx, fy] of [[0, 0], [0.6, -0.4], [-0.5, 0.5]]) {
  const view = { cx: fx * 150, cy: fy * 150, R: R0 }, tiles = el._mapTiles(at, view); most = Math.max(most, tiles.length);
  for (let k = 0; k < 40; k++) {
    const x = view.cx + (Math.random() * 2 - 1) * R0, y = view.cy + (Math.random() * 2 - 1) * R0, lat = at[0] + y / 111.2, lon = at[1] + x / (111.32 * Math.cos(((lat + at[0]) / 2) * rad));
    const z = tiles[0].z, N = 2 ** z, c = ((lon + 180) / 360) * N, r = ((1 - Math.asinh(Math.tan(lat * rad)) / Math.PI) / 2) * N, t = tiles.find((q) => q.i === Math.floor(c) && q.j === Math.floor(r));
    n++; if (!t) { missing++; continue; }
    const p = el._mapTile(at, view, t), u = c - t.i, v = r - t.j, [ex, ny] = km(at, lat, lon);
    const sx = p.left + u * p.width + v * p.height * Math.tan(p.lean * rad), sy = p.top + v * p.height;
    worst = Math.max(worst, Math.hypot(sx - ((ex - view.cx + R0) / R0) * 50, sy - ((view.cy + R0 - ny) / R0) * 50));
  }
}
check(!missing && worst < 0.7 && most <= 36, `${n} places on 90 maps: each in a square that is there, and within ${worst.toFixed(2)} % of where the map has it; at most ${most} squares`);
check(el._mapTiles([-17.7, 179.9], { cx: 0, cy: 0, R: 100 }).every((t) => { const x = +t.url.match(/(\d+)\.jpg/)[1]; return x >= 0 && x < 2 ** t.z; }), "also across the date line");

// Moved by hand: the same pictures, in other places
const svg = () => R.getElementById("lt-svg"), ev = (type, x, y, more = {}) => { const e = new w.Event(type, { bubbles: true, cancelable: true, composed: true }); Object.assign(e, { clientX: x, clientY: y, pointerId: 1, button: 0, ...more }); svg().dispatchEvent(e); };
svg().getBoundingClientRect = () => ({ left: 0, top: 0, width: 600, height: 600 });
const was = first[0].style.cssText, same = svg();
ev("pointerdown", 300, 300); ev("pointermove", 340, 320);
check(svg() === same && imgs().includes(first[0]) && first[0].style.cssText !== was, "dragged: the pictures go along");
ev("pointerup", 340, 320); await sleep(20);
check(first.filter((i) => imgs().includes(i)).length === first.length, "let go: the page is drawn again, the pictures are the same ones and are not asked for again");
svg().getBoundingClientRect = () => ({ left: 0, top: 0, width: 600, height: 600 });
const before = imgs().length;
ev("wheel", 300, 300, { deltaY: -250, deltaMode: 0 }); ev("wheel", 300, 300, { deltaY: -250, deltaMode: 0 });
check(imgs().length === before, "while the wheel turns no new ones are asked for");
await sleep(300);
const now = el._mapTiles(AT, V()), on = imgs().filter((i) => now.some((t) => t.url === i.src));
check(on.length === now.length && imgs().length <= Math.max(30, now.length) && on.every((i) => i.style.zIndex === "14") && imgs().filter((i) => !on.includes(i)).every((i) => +i.style.zIndex < 14), "once it stands still they are, and lie over the coarser ones");

const coast = (R0) => { el._ltAt = { cx: 0, cy: 0, R: R0 }; el._lastHtml = null; el._render(); return !!R.querySelector(".mcoast"); };
check(coast(100) && !coast(20), "close in the picture's own coast is shown, not the rougher drawn one");

// A server that does not answer
const note = () => R.getElementById("map-sat-failed");
check(note().hidden, "nothing said while all is well");
const bad = imgs().at(-1); bad.dispatchEvent(new w.Event("error")); await sleep(5);
check(!note().hidden && !imgs().includes(bad), "a square that fails: said, and no broken picture");
check(coast(20), "and the drawn coast is back");
const count = imgs().length; el._lastHtml = null; el._render(); await sleep(5);
check(imgs().length === count && !note().hidden, "and not asked for again at once");
el._sat.failed -= 31000; el._lastHtml = null; el._render(); await sleep(5);
check(imgs().length === count + 1, "but half a minute later");
imgs().at(-1).dispatchEvent(new w.Event("load")); check(note().hidden, "and when it comes nothing is said any more");

const old = imgs(); el._mapSat(svg(), [51.5, -0.12], V(), true);
check(imgs().length > 0 && !imgs().some((i) => old.includes(i)), "the home is somewhere else, also in the middle of a drag: none of the old place's pictures stay");

// The Power cuts map
await show("powercuts");
check(R.getElementById("pc-svg") && imgs().length > 0 && /EOxCloudless/.test(R.getElementById("pc-map").textContent), "the Power cuts map has it too");
el._pcMove({ ...el._pcView(), cx: el._pcView().cx + 1 }, false);
check(imgs().length > 0 && R.querySelectorAll("#pc-pins .pcpin").length > 0, "and when that is moved");
const near = () => { el._lastHtml = null; el._render(); return !!R.querySelector("#pc-svg .mcoast"); };
el._pcAt = { cx: 0, cy: 0, R: 10 }; check(!near(), "close in without the drawn coast here too");
imgs().at(-1).dispatchEvent(new w.Event("error")); check(near(), "which is back when the pictures fail");
AT = null; el.live.powercuts = { ...el.live.powercuts, satellite: !el.live.powercuts.satellite }; await show("powercuts"); await sleep(20);
check(!R.querySelector(".msat") && !/EOX/.test(R.getElementById("pc-map").textContent), "switched off again: gone at once");

await show("settings");
const hint = R.getElementById("st-map_satellite").closest(".card").textContent;
check(/can tell roughly where your home is/.test(hint) && /Off by default/.test(hint), "the setting says what the server gets to know");
console.log(failures ? `\n${failures} failed` : "\nall ok");
process.exit(failures ? 1 : 0);
