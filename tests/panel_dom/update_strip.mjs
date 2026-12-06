// HomePower's own update in the panel (#281): a strip on every tab when one is out (beta said), Install through HACS,
// the restart it needs, what is said without HACS, and the Settings note.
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
await import(`${PANEL}?v=upd`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const sent = [], services = [];
const offer = { installed: "v0.3.21-beta.203", latest: { version: "v0.3.21-beta.206", url: "https://example.invalid/b206", beta: true }, betas: true,
  hacs: true, can_install: true, installing: "", restart: "", error: "", checked: true };
let update = clone(offer), refuse = null;
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callService: async (d, s, data) => { services.push([d, s, data]); },
  callWS: async (m) => {
    sent.push(m);
    if (m.type === "homepower/get") { const g = clone(payload.get); g.live.update = clone(update); return g; }
    if (m.type === "homepower/update/install") { if (refuse) throw new Error(refuse); update = { ...update, latest: null, restart: m.version }; return clone(update); }
    return {};
  } };
await new Promise((r) => setTimeout(r, 200));
const alerts = [];
let yes = true;
globalThis.confirm = w.confirm = () => yes;
globalThis.alert = w.alert = (m) => alerts.push(m);
let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const text = () => el.shadowRoot.textContent;
const click = async (sel) => { const b = el.shadowRoot.querySelector(sel); if (!b) throw new Error("no " + sel); b.click(); await new Promise((r) => setTimeout(r, 30)); };
const show = (u) => { el.live = { ...el.live, update: u }; el._lastHtml = ""; el._render(); };

check(/HomePower v0\.3\.21-beta\.206 \(beta\) is available: you have v0\.3\.21-beta\.203/.test(text()) && el.shadowRoot.querySelector('a[href="https://example.invalid/b206"]'), "the strip: version, beta, what is installed, its notes");
for (const tab of ["plan", "settings", "overview"]) { el.tab = tab; el._lastHtml = ""; el._render(); check(/is available/.test(text()), `the strip on the ${tab} tab`); }
yes = false; await click('[data-act="update-install"]');
check(!sent.some((m) => m.type === "homepower/update/install"), "Install asks first: no, nothing installed");
yes = true; refuse = "the install failed: download failed";
await click('[data-act="update-install"]'); await new Promise((r) => setTimeout(r, 50));
check(alerts.pop() === "the install failed: download failed" && el._updBusy === "", "a failed install said");
refuse = null;
el._updBusy = "v0.3.21-beta.206"; show(clone(offer));
check(/Installing HomePower v0\.3\.21-beta\.206 through the Marketplace \(HACS\)/.test(text()) && !el.shadowRoot.querySelector('[data-act="update-install"]'), "while installing: said, no button");
el._updBusy = "";
show(clone(offer)); await click('[data-act="update-install"]'); await new Promise((r) => setTimeout(r, 100));
check(sent.some((m) => m.type === "homepower/update/install" && m.version === "v0.3.21-beta.206"), "Install asks for that exact version");
check(/v0\.3\.21-beta\.206 is installed: restart Home Assistant/.test(text()), "then the restart it needs is offered");
yes = false; await click('[data-act="update-restart"]');
check(!services.length, "Restart asks first");
yes = true; await click('[data-act="update-restart"]');
check(services.length === 1 && services[0][0] === "homeassistant" && services[0][1] === "restart", "Restart now restarts Home Assistant");
show({ ...offer, can_install: false });
check(/install it from the Marketplace \(HACS\)/.test(text()) && !el.shadowRoot.querySelector('[data-act="update-install"]'), "HACS cannot be asked for it: said");
show({ ...offer, hacs: false, can_install: false, latest: { ...offer.latest, beta: false, url: "" } });
check(/Neither the Marketplace nor HACS was found/.test(text()) && !/\(beta\)/.test(text()) && !el.shadowRoot.querySelector('a[href^="https://example"]'), "no HACS: said; a release, no notes link");
show({ ...offer, latest: null });
check(!/is available/.test(text()), "up to date: no strip");
show(null);
check(!/is available/.test(text()), "off: no strip");

// the Settings note
const note = (u) => { el.live = { ...el.live, update: u }; return el._updateText(); };
check(note(null) === "Off.", "note: off");
check(/failed \(403\)/.test(note({ ...offer, error: "403" })), "note: the last look failed");
check(/Looking at the releases/.test(note({ ...offer, checked: false })), "note: not looked yet");
check(/v0\.3\.21-beta\.206 is available/.test(note(offer)), "note: what is available");
check(/newest, betas included/.test(note({ ...offer, latest: null })) && /newest release\./.test(note({ ...offer, latest: null, betas: false })), "note: up to date, betas or not");
check(/Neither the Marketplace nor HACS was found/.test(note({ ...offer, latest: null, hacs: false })), "note: no Marketplace or HACS");
el.tab = "settings"; show(clone(offer));
check(/Offer HomePower's updates here/.test(text()) && /Include beta versions/.test(text()) && /Look for a new version every \(minutes\)/.test(text()), "Settings: the two switches and how often to look");

console.log(failures ? `${failures} FAILED` : "all ok");
process.exit(failures ? 1 : 0);
