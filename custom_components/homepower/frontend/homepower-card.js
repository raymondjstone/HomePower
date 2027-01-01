/* HomePower Lovelace card: all batteries as one. Add it with:  type: custom:homepower-card
   Optional:  entity: sensor.homepower_home_battery   (found automatically when omitted)
              title: Home battery   |   show_batteries: false   (these three also in the dashboard editor's form)
              battery: Garden X1   (one battery only, by its name or id: its charge, power, what it is doing and why) */
const esc = (v) => String(v == null ? "" : v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const fmtW = (w) => (w == null ? "–" : Math.abs(w) >= 1000 ? `${(w / 1000).toFixed(2)} kW` : `${Math.round(w)} W`);
const hours = (h) => (h == null ? "–" : h < 1 ? _t("card.min", { p0: Math.round(h * 60) }) : h >= 48 ? _t("card.days", { p0: Math.round(h / 24) }) : `${h.toFixed(1)} h`);

// Its texts come from the panel's translation files (i18n/en.js, and i18n/<language>.js for Home Assistant's language), loaded
// with this file's own ?v= tag. A text a translation lacks is shown in English.
const V = new URL(import.meta.url).search;
let BATTERIES = [];         // for the editor's list
let EN = null, LOCAL = {}, LANGS = [], LANG = null;
// One of HomePower's files. A request that fails, or says nothing for a while (a stalled connection), is made again under a
// new address (a browser may remember a failed one), and the first that arrives is used: one lost request must not leave the
// page blank until somebody refreshes it. Given up, with the reason, when every try failed or nothing came for a minute.
let retries = 0;
const loadFile = (path, get = (url) => import(url), quiet = 8000, giveUp = 60000) => new Promise((resolve, reject) => {
  let left = 3, open = 0, over = false;
  const timers = [];
  const end = (fn, v) => { over = true; timers.forEach(clearTimeout); fn(v); };
  const go = () => {
    if (over || !left) return;
    const again = left-- < 3;
    open++;
    const next = setTimeout(go, quiet);
    timers.push(next);
    get(path + V + (again ? (V ? "&" : "?") + "retry=" + ++retries : "")).then((m) => { if (!over) end(resolve, m); }, (e) => {
      if (over) return;
      open--;
      clearTimeout(next);
      if (left) timers.push(setTimeout(go, quiet / 8)); else if (!open) end(reject, e);      // (a second later)
    });
  };
  timers.push(setTimeout(() => end(reject, new Error(`no answer for ${path}`)), giveUp));
  go();
});
const _t = (key, vars) => {
  let s = LOCAL[key] ?? (EN || {})[key];
  if (s == null) return key;
  if (vars) s = s.replace(/\{([A-Za-z0-9_]+)\}/g, (m, k) => (Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : m));
  return s;
};
const TEXTS = loadFile("./i18n/en.js").then((m) => { EN = m.default; LANGS = m.LANGS || []; }, () => { EN = {}; });
// Text shown before the translations can have loaded: English.
const pre = (s) => s;

class HomePowerCard extends HTMLElement {
  setConfig(config) {
    this._config = { show_batteries: true, ...config };
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._useLang(hass);
    this._render();
  }

  // Home Assistant's language: its translation, when HomePower ships one ("de-CH" falls back to "de"), laid over English.
  async _useLang(hass) {
    const lang = String((hass && ((hass.locale && hass.locale.language) || hass.language)) || "en");
    if (lang === LANG) return;
    LANG = lang;
    await TEXTS;
    const code = LANGS.find((x) => x.toLowerCase() === lang.toLowerCase()) || LANGS.find((x) => x.toLowerCase() === lang.split("-")[0].toLowerCase());
    let local = {};
    try { if (code) local = (await import(`./i18n/${code}.js${V}`)).default; } catch (e) { local = {}; }
    if (LANG !== lang) return;
    LOCAL = local;
    this._drawn = null;
    this._render();
  }

  getCardSize() { return 4; }

  // Sections dashboards: half the width by default, never narrower than a third; the height follows the content (it grows
  // with the number of batteries shown).
  getGridOptions() { return { columns: 6, min_columns: 4 }; }

  static getStubConfig() { return {}; }

  // The form Home Assistant draws in the dashboard editor (#1087). The batteries come from the last card drawn: the editor asks
  // for the form with a card on show, and a name can be typed all the same.
  static async getConfigForm() {
    await TEXTS;
    const label = { title: _t("card.edit_title"), battery: _t("card.edit_battery"), show_batteries: _t("card.edit_show_batteries") };
    return {
      schema: [
        { name: "title", selector: { text: {} } },
        { name: "battery", selector: { select: { mode: "dropdown", custom_value: true, options: BATTERIES.map((b) => ({ value: String(b.id || b.name), label: String(b.name || b.id) })) } } },
        { name: "show_batteries", default: true, selector: { boolean: {} } },
      ],
      computeLabel: (x) => label[x.name],
      computeHelper: (x) => (x.name === "battery" ? _t("card.edit_battery_hint") : undefined),
    };
  }

  _entity() {
    const states = (this._hass && this._hass.states) || {};
    const id = this._config && this._config.entity;
    if (id) return states[id];
    const known = this._autoId && states[this._autoId];       // found once, then looked up directly (the scan covers every entity)
    if (known && (known.state === "unavailable" || known.attributes && known.attributes.homepower === true)) return known;
    const found = Object.values(states).find((s) => s.entity_id.startsWith("sensor.") && s.attributes && s.attributes.homepower === true && Array.isArray(s.attributes.batteries)) || this._silent(states);
    this._autoId = found ? found.entity_id : null;
    return found;
  }

  // Unavailable (no battery answers, HomePower is reloading), Home Assistant gives it no attributes to know it by: found by its
  // name in Home Assistant's list of entities, so the card shows no reading and not that there is no such sensor (#865).
  _silent(states) {
    const e = Object.values((this._hass || {}).entities || {}).find((x) => x.platform === "homepower" && x.translation_key === "home_battery");
    return e && states[e.entity_id];
  }

  _ring(soc) {
    const r = 42, c = 2 * Math.PI * r, v = soc == null ? 0 : Math.max(0, Math.min(100, soc));
    const color = soc == null ? "var(--disabled-text-color)" : soc < 20 ? "#dc2626" : soc < 40 ? "#d97706" : "#16a34a";
    return `<svg width="104" height="104" viewBox="0 0 100 100" role="img" aria-label="${_t("card.charge", { p0: soc == null ? _t("card.unknown") : _t("card.percent", { p0: Math.round(soc) }) })}">
      <circle cx="50" cy="50" r="${r}" fill="none" stroke="var(--divider-color)" stroke-width="9"/>
      <circle cx="50" cy="50" r="${r}" fill="none" stroke="${color}" stroke-width="9" stroke-linecap="round" stroke-dasharray="${(c * v) / 100} ${c}" transform="rotate(-90 50 50)"/>
      <text x="50" y="57" text-anchor="middle" font-size="24" font-weight="700" fill="var(--primary-text-color)">${soc == null ? "–" : Math.round(soc) + "%"}</text></svg>`;
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    if (EN === null) { TEXTS.then(() => this._render()); return; }      // drawn once its texts have arrived
    const st = this._entity();
    if (st && Array.isArray(st.attributes.batteries)) BATTERIES = st.attributes.batteries;
    const stamp = st ? `${st.last_updated}|${st.state}` : "";
    if (this._drawn && this._drawn.st === st && this._drawn.stamp === stamp && this._drawn.cfg === this._config && this._drawn.loc === LOCAL) return;   // Home Assistant calls hass for every state change anywhere: only redraw when ours changed
    this._drawn = { st, stamp, cfg: this._config, loc: LOCAL };   // (loc: a second card on the page redraws in the language another card loaded)
    const own = Object.keys(LOCAL).length > 0;
    this.lang = own ? LANG : "en";                    // English text is laid out as English, whatever Home Assistant's direction (#1031)
    if (own) this.removeAttribute("dir"); else this.dir = "ltr";
    let body;
    const want = this._config.battery, low = String(want || "").trim().toLowerCase();     // (any case, as a name typed in Settings)
    const one = st && want ? (st.attributes.batteries || []).find((b) => String(b.id || "").toLowerCase() === low || String(b.name || "").toLowerCase() === low) : null;
    const title = this._config.title || (one ? one.name : want) || _t("card.home_battery");
    if (!st) {
      body = `<div class="empty">${_t("card.no_homepower_battery_sensor_found_set")}</div>`;
    } else if (want && !one && st.state !== "unavailable") {
      body = `<div class="empty">${_t("card.no_battery_called", { p0: esc(want) })}</div>`;
    } else if (one) {
      const p = one.power_w || 0, kind = !one.online ? _t("card.offline") : Math.abs(p) < 20 ? _t("card.idle") : p > 0 ? _t("card.charging") : _t("card.discharging");
      const n = (v, l) => `<div><b>${v}</b><span>${l}</span></div>`;
      body = `<div class="top${one.online ? "" : " off"}">${this._ring(one.soc)}<div class="nums">
          ${one.online && one.power_w == null ? n("–", _t("card.now_no_power_reading")) : n(`${kind}${one.online && Math.abs(p) >= 20 ? " " + fmtW(Math.abs(p)) : ""}`, _t("card.now"))}
          ${one.capacity_kwh ? n(`${one.capacity_kwh.toFixed(1)} kWh`, _t("card.capacity")) : ""}
          ${one.mode ? n(esc(({ auto: _t("util.mode_auto"), charge: _t("util.mode_charge"), discharge: _t("util.mode_discharge"), hold: _t("util.mode_hold") })[one.mode] || one.mode), one.monitor_only ? _t("card.its_own_control_monitor_only") : _t("card.mode")) : ""}</div></div>
          ${one.online && one.stale ? `<p class="why">${_t("card.readings_stale_showing_the_last_good")}</p>` : ""}${one.reason ? `<p class="why">${esc(one.reason)}</p>` : ""}`;
    } else {
      const a = st.attributes, flow = a.flow_w || 0, kind = Math.abs(flow) < 20 ? _t("card.idle") : flow > 0 ? _t("card.charging") : _t("card.discharging");
      const n = (v, l) => `<div><b>${v}</b><span>${l}</span></div>`;
      const bats = this._config.show_batteries === false ? "" : `<div class="bats">${(a.batteries || []).map((b) => `<div class="bat${b.online ? "" : " off"}"${b.stale ? ` title="${_t("card.readings_stale_showing_the_last_good")}"` : ""}>
          <span>${esc(b.name)}</span><div class="bar"><i style="width:${b.soc == null ? 0 : Math.max(0, Math.min(100, b.soc))}%"></i></div>
          <span>${b.soc == null ? "–" : Math.round(b.soc) + "%"}${b.power_w == null ? "" : " · " + fmtW(b.power_w)}${b.stale ? _t("card.stale") : ""}</span></div>`).join("")}</div>`;
      body = `<div class="top">${this._ring(a.soc)}<div class="nums">
          ${a.stored_kwh == null ? n("–", _t("card.stored_no_battery_online")) : n(`${a.stored_kwh.toFixed(1)} kWh`, _t("card.stored_of", { p0: `${(a.capacity_kwh == null ? 0 : a.capacity_kwh).toFixed(1)} kWh` }))}
          ${a.flow_w == null ? n("–", _t("card.now_no_battery_reading")) : n(`${kind} ${fmtW(Math.abs(flow))}`, _t("card.now"))}
          ${a.runtime_h != null ? n(hours(a.runtime_h), _t("card.will_last")) : ""}
          ${a.full_in_h != null ? n(hours(a.full_in_h), _t("card.until_full")) : ""}</div></div>${bats}`;
    }
    this.shadowRoot.innerHTML = `<style>
      ha-card{padding:16px}h2{overflow-wrap:anywhere;margin:0 0 12px;font-size:16px;font-weight:500;color:var(--primary-text-color)}
      .top{display:flex;gap:16px;align-items:center;flex-wrap:wrap}.nums{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:8px 16px;flex:1;min-width:200px}
      .nums b{display:block;font-size:18px;color:var(--primary-text-color)}.nums span{font-size:12px;color:var(--secondary-text-color)}
      .bats{margin-top:14px;display:grid;gap:8px;grid-template-columns:fit-content(40%) minmax(36px,1fr) fit-content(45%)}.bat{grid-column:1/-1;display:grid;grid-template-columns:minmax(70px,1fr) 2fr auto;grid-template-columns:subgrid;gap:8px;align-items:center;font-size:13px;color:var(--primary-text-color)}
      .bat span:last-child{text-align:right}.bat.off{opacity:.5}.bar{height:8px;border-radius:4px;background:var(--divider-color);overflow:hidden}.bar i{display:block;height:100%;background:var(--primary-color)}@media (forced-colors:active){svg text{fill:CanvasText}.bar{border:1px solid CanvasText}.bar i{background:Highlight}}
      .why{margin:12px 0 0;font-size:13px;color:var(--secondary-text-color)}.top.off{opacity:.6}
      .empty{color:var(--secondary-text-color)}code{background:var(--divider-color);color:var(--primary-text-color);padding:1px 4px;border-radius:4px}</style>
      <ha-card><h2>${esc(title)}</h2>${body}</ha-card>`;
  }
}

HomePowerCard.ready = TEXTS;          // its texts have arrived (it draws itself then; tests wait for it)
if (!customElements.get("homepower-card")) customElements.define("homepower-card", HomePowerCard);

// The whole Home Power page as a card (#691). Home Assistant lets only a dashboard be the default one, never an integration's
// sidebar panel: a dashboard holding just this card (in a panel view) can be. The dashboard strategy below makes one:
//   strategy:
//     type: custom:homepower
class HomePowerPageCard extends HTMLElement {
  setConfig(config) { this._config = config || {}; }

  getCardSize() { return 12; }

  set hass(hass) {
    this._hass = hass;
    if (this._page) { this._page.hass = hass; return; }
    if (hass && hass.user && !hass.user.is_admin) { this._say("admin"); return; }      // the page is for administrators, as the panel is
    if (!this._loading) this._load();
  }

  async _load() {
    this._loading = true;
    // never a blank page while the file comes (what went wrong stays on show while it is tried again)
    if (!this.firstChild) this._show(pre("Loading HomePower…"));
    try {
      await HomePowerPageCard.load();
    } catch (e) {
      this._loading = false;            // the next update tries again
      this._say("failed", String((e && e.message) || e));
      return;
    }
    const page = document.createElement("homepower-panel");
    this.replaceChildren(page);         // attached first, then given hass: it starts once, in _init
    page.narrow = false;                // the dashboard's own toolbar has the sidebar button
    page.panel = { config: {} };
    page.hass = this._hass;
    this._page = page;
  }

  async _say(why, detail) {
    await TEXTS;
    if (this._page) return;             // it loaded meanwhile
    this._show(why === "admin" ? _t("card.page_admin_only") : _t("card.page_could_not_load", { p0: detail }));
  }

  _show(msg) {
    this.innerHTML = `<ha-card><div style="padding:16px;color:var(--secondary-text-color)">${esc(msg)}</div></ha-card>`;
  }
}
// (The dashboard itself is not admin-only: Home Assistant refuses an admin-only dashboard as the default.)
// The panel's own file, with the same ?v= tag as the panel loads it, so the page is the one module the sidebar uses (tests replace it).
HomePowerPageCard.load = () => loadFile("./homepower-panel.js");
HomePowerPageCard.loadFile = loadFile;      // (for the tests)
if (!customElements.get("homepower-page-card")) customElements.define("homepower-page-card", HomePowerPageCard);

// A dashboard of the Home Power page alone: "strategy: {type: custom:homepower}" in a new dashboard's raw configuration.
class HomePowerDashboardStrategy extends HTMLElement {
  static async generate() {
    return { views: [{ type: "panel", path: "home-power", icon: "mdi:home-battery", cards: [{ type: "custom:homepower-page-card" }] }] };
  }
}
if (!customElements.get("ll-strategy-dashboard-homepower")) customElements.define("ll-strategy-dashboard-homepower", HomePowerDashboardStrategy);

// Home Assistant's card picker, "by entity": the card for a HomePower sensor (#1113). A battery's own sensor gets that battery's
// card (its device is known by the battery's id), the home battery sensor the card of the whole home, any other sensor none.
function suggestCard(hass, entityId) {
  const home = Object.values(hass.states).find((s) => s.attributes && s.attributes.homepower === true && Array.isArray(s.attributes.batteries));
  if (!home) return null;
  if (home.entity_id === entityId) return { config: { type: "custom:homepower-card" } };
  const e = (hass.entities || {})[entityId], d = e && e.platform === "homepower" && (hass.devices || {})[e.device_id];
  const ids = ((d && d.identifiers) || []).filter((x) => x[0] === "homepower").map((x) => String(x[1]));
  const b = home.attributes.batteries.find((x) => ids.some((i) => i.slice(i.indexOf("_") + 1) === x.id));      // (its id: the entry's, "_", the battery's)
  return b ? { config: { type: "custom:homepower-card", battery: b.name } } : null;
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "homepower-page-card")) {
  window.customCards.push({ type: "homepower-page-card", name: pre("Home Power page"),
    description: pre("The whole Home Power page, for a dashboard of its own that can be the default dashboard. Best in a Panel view.") });
}
if (!window.customCards.some((c) => c.type === "homepower-card")) {
  // preview: the card picker draws it from the live sensor (a home with no HomePower sensor yet sees the card's own message)
  window.customCards.push({ type: "homepower-card", name: pre("HomePower battery"), preview: true, getEntitySuggestion: suggestCard, description: pre("All your batteries as one: charge, flow, and how long it will last.") });
}
