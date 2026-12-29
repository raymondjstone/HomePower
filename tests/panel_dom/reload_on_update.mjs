// After HomePower is updated and Home Assistant restarted, a page left open keeps running the old panel files (a custom
// element cannot be redefined). The server tells the page which files it serves; a page whose files are older reloads
// itself once, not in the middle of a form, and shows a banner if reloading did not help.
// usage: node reload_on_update.mjs [payload.json]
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
Object.defineProperty(globalThis, "sessionStorage", { value: w.sessionStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=0.3.15-aaaaaaaa`);              // this page runs these files
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const must = (name, ok, extra = "") => { console.log(ok ? "ok  " : "FAIL", name, ok ? "" : extra); if (!ok) failures++; };

let serverTag = "0.3.15-aaaaaaaa", push = null;
const get = () => ({ ...payload.get, versions: { ...(payload.get.versions || {}), asset_tag: serverTag } });
const el = document.createElement("homepower-panel");
let reloads = 0;
el._reloadPage = () => { reloads++; };
document.body.appendChild(el);
el.hass = { states: {}, callWS: async (m) => (m.type === "homepower/get" ? get() : {}),
  connection: { subscribeMessage: (cb) => { push = cb; return Promise.resolve(() => {}); } } };
await wait(200);
const root = el.shadowRoot;
must("the same files as the server: nothing happens", reloads === 0 && !/has been updated/.test(root.textContent));

// Home Assistant restarts with an update: it subscribes the page again, and the first push carries the new tag
serverTag = "0.3.15-bbbbbbbb";
push({ ...payload.get.live, asset_tag: serverTag });
await wait(20);
must("older files than the server: the page reloads itself", reloads === 1, String(reloads));
must("...once per version (it is remembered)", w.sessionStorage.getItem("homepower.reloadedFor") === serverTag);

// reloading did not help (the browser handed back the old files): a banner, not a reload loop
push({ ...payload.get.live, asset_tag: serverTag });
await wait(20); el._lastRender = 0; el._render();
must("no second reload for the same version", reloads === 1, String(reloads));
must("a banner with a Reload button instead", /has been updated/.test(root.textContent) && !!root.querySelector('[data-act="reload-page"]'));
root.querySelector('[data-act="reload-page"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
await wait(20);
must("the button reloads", reloads === 2, String(reloads));

// a newer version still while a form is open: nothing is lost, the reload waits until the form is closed
serverTag = "0.3.15-cccccccc";
el._openModal(`<div class="overlay"><div class="modal"><input id="typed" value="half written"><button data-act="close">Cancel</button></div></div>`);
push({ ...payload.get.live, asset_tag: serverTag });
await wait(20);
must("not in the middle of a form", reloads === 2 && root.getElementById("typed").value === "half written", String(reloads));
el._closeModal();
await wait(20);
must("...but as soon as it is closed", reloads === 3, String(reloads));

// the restart's own resubscription was refused (HomePower still starting): no live update comes, so the page subscribes
// again by itself (not on every tick), and once updates come it hears of the new version and reloads
let subs = 0;
el.hass = { ...el._hass, connection: { subscribeMessage: (cb) => { subs++; push = cb; return Promise.resolve(() => {}); } } };
el._liveAt = Date.now() - 120e3; el._resubAt = 0;
el._tick(false);
must("a dead live feed is subscribed again", subs === 1, String(subs));
el._tick(false);
must("...not on every tick", subs === 1, String(subs));
el._resubAt = Date.now() - 31e3; el._tick(false);
must("...but again 30 s later while still nothing comes", subs === 2, String(subs));
serverTag = "0.3.15-dddddddd";
push({ ...payload.get.live, asset_tag: serverTag });
await wait(20);
must("updates come again: the new version is heard and the page reloads", reloads === 4 && Date.now() - el._liveAt < 1000, String(reloads));
el._resubAt = 0; el._tick(false);
must("a live feed that works is left alone", subs === 2, String(subs));

// the same files under another version label (a beta made a release): nothing to reload for (#746)
el._checkVersion("0.3.16b9-aaaaaaaa");
must("the same files under a new version: no reload, no banner", reloads === 4 && !el._staleTag, String(reloads));

// Home Assistant still starting: a reload would leave the user on its launch screen, so it waits until it is running
serverTag = "0.3.15-eeeeeeee";
el.hass = { ...el._hass, config: { state: "STARTING" } };
push({ ...payload.get.live, asset_tag: serverTag });
await wait(20);
must("not while Home Assistant is starting", reloads === 4 && el._staleTag === serverTag, String(reloads));
el.hass = { ...el._hass, config: { state: "RUNNING" } };
push({ ...payload.get.live, asset_tag: serverTag });
await wait(20);
must("...but once it is running", reloads === 5, String(reloads));

// a server that does not say (an older HomePower): nothing happens
el._checkVersion(undefined);
must("no tag from the server: nothing happens", reloads === 5 && !el._staleTag);

console.log(failures ? `${failures} FAILED` : "all reload-on-update checks passed");
process.exit(failures || process.exitCode ? 1 : 0);
