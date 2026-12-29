// Settings > System > Add Home Power as a dashboard (#691): Home Assistant offers only dashboards as the default, so the page
// makes one through Home Assistant's own dashboard calls, once, with the strategy that shows the page.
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
globalThis.alert = () => {}; globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=1`);
let failures = 0;
const must = (n, ok, x = "") => { console.log(ok ? "ok  " : "FAIL", n, ok ? "" : x); if (!ok) failures++; };
const calls = [];
let dashboards = [{ url_path: "lovelace-house" }], refuse = null, configs = {};
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    if (m.type === "homepower/get") return payload.get;
    if (m.type.startsWith("lovelace/")) {
      calls.push(m);
      if (refuse === m.type) throw new Error("Unauthorized <x>");
      if (m.type === "lovelace/dashboards/list") return dashboards;
      if (m.type === "lovelace/config") { if (configs[m.url_path]) return configs[m.url_path]; throw Object.assign(new Error("No config found."), { code: "config_not_found" }); }
      if (m.type === "lovelace/config/save") { configs[m.url_path] = m.config; return null; }
      if (m.type === "lovelace/dashboards/create") { dashboards = [...dashboards, { id: "home_power", url_path: m.url_path, require_admin: m.require_admin }]; return { id: "home_power", ...m }; }
      if (m.type === "lovelace/dashboards/update") { dashboards = dashboards.map((d) => (d.id === m.dashboard_id ? { ...d, require_admin: m.require_admin } : d)); return {}; }
    }
    return {};
  } };
await new Promise((r) => setTimeout(r, 200));
el.tab = "settings"; el._render(); await el._tabLoad(); await new Promise((r) => setTimeout(r, 50));
const click = async () => {
  el.shadowRoot.querySelector('[data-act="add-dashboard"]').dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true }));
  await new Promise((r) => setTimeout(r, 50));
};
const msg = () => el.shadowRoot.getElementById("db-msg").textContent;
must("the button is in Settings > System", !!el.shadowRoot.querySelector('.setpane[data-sub="system"] [data-act="add-dashboard"]'));
await click();
const create = calls.find((c) => c.type === "lovelace/dashboards/create"), save = calls.find((c) => c.type === "lovelace/config/save");
must("makes a dashboard that can be the default (not admin-only), not in the sidebar (the panel already is)", !!create && create.url_path === "home-power" &&
  create.mode === "storage" && create.require_admin === false && create.show_in_sidebar === false && create.title === "Home Power", JSON.stringify(create));
must("whose configuration is one panel view of the page card, not the strategy (which times out when its file loads late)", !!save && save.url_path === "home-power" &&
  !save.config.strategy && save.config.views.length === 1 && save.config.views[0].type === "panel" &&
  JSON.stringify(save.config.views[0].cards) === JSON.stringify([{ type: "custom:homepower-page-card" }]), JSON.stringify(save));
must("and says how to make it the default", /Set as default/.test(msg()), msg());
calls.length = 0;
await click();
must("pressed again: not made twice, nothing written over", !calls.some((c) => /create|save/.test(c.type)) && /Set as default/.test(msg()), JSON.stringify(calls));
must("pressed again: nothing to update", !calls.some((c) => c.type === "lovelace/dashboards/update"), JSON.stringify(calls));
// one made admin-only by beta 438: Home Assistant refuses that as the default, so it is opened up
dashboards = [{ id: "home_power", url_path: "home-power", require_admin: true }]; calls.length = 0;
await click();
const upd = calls.find((c) => c.type === "lovelace/dashboards/update");
must("an admin-only one from beta 438 is made not admin-only, not made again", !!upd && upd.dashboard_id === "home_power" && upd.require_admin === false &&
  !calls.some((c) => c.type === "lovelace/dashboards/create") && /Set as default/.test(msg()), JSON.stringify(calls));
must("one whose configuration was never saved gets it", (configs = {}, calls.length = 0, await click(), !!configs["home-power"]), JSON.stringify(calls));
configs = { "home-power": { strategy: { type: "custom:homepower" } } };
await click();
must("the strategy beta 437 made is replaced by the page card", !configs["home-power"].strategy && /homepower-page-card/.test(JSON.stringify(configs)), JSON.stringify(configs));
// the user's own dashboard, called Home Power too: Home Assistant gives it the same address. Never written over (#692)
const own = { views: [{ title: "Mine", cards: [{ type: "entities" }] }] };
dashboards = [{ id: "home_power", url_path: "home-power", require_admin: true }]; configs = { "home-power": own }; calls.length = 0;
await click();
must("a dashboard of the user's own at that address is left alone, and the page gets the next one", configs["home-power"] === own &&
  !calls.some((c) => c.type === "lovelace/dashboards/update") && /homepower-page-card/.test(JSON.stringify(configs["home-power-2"])) &&
  dashboards.some((d) => d.url_path === "home-power-2") && /Set as default/.test(msg()), JSON.stringify(calls));
calls.length = 0;
await click();
must("pressed again: found there, not made a third time", !calls.some((c) => /create|save/.test(c.type)), JSON.stringify(calls));
dashboards = [{ id: "home_power", url_path: "home-power" }]; refuse = "lovelace/config"; calls.length = 0;
await click();
must("one that cannot be read is not written over", /Unauthorized <x>/.test(msg()) && !calls.some((c) => /create|save/.test(c.type)), JSON.stringify(calls));
configs = {};
for (const step of ["lovelace/dashboards/list", "lovelace/dashboards/create", "lovelace/dashboards/update", "lovelace/config/save"]) {
  dashboards = step === "lovelace/dashboards/update" ? [{ id: "home_power", url_path: "home-power", require_admin: true }] : []; refuse = step; calls.length = 0;
  await click();
  must(`a refused ${step} is shown and stops there`, /Unauthorized <x>/.test(msg()) && !/Set as default/.test(msg()) &&
    calls[calls.length - 1].type === step, msg());
}
process.exit(failures || process.exitCode ? 1 : 0);
