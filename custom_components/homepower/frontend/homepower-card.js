/* HomePower Lovelace card: all batteries as one. Add it with:  type: custom:homepower-card
   Optional:  entity: sensor.homepower_home_battery   (found automatically when omitted)
              title: Home battery   |   show_batteries: false
              battery: Garden X1   (one battery only, by its name or id: its charge, power, what it is doing and why) */
const esc = (v) => String(v == null ? "" : v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const fmtW = (w) => (w == null ? "–" : Math.abs(w) >= 1000 ? `${(w / 1000).toFixed(2)} kW` : `${Math.round(w)} W`);
const hours = (h) => (h == null ? "–" : h < 1 ? _t("card.min", { p0: Math.round(h * 60) }) : h >= 48 ? _t("card.days", { p0: Math.round(h / 24) }) : `${h.toFixed(1)} h`);

// Its texts come from the panel's translation files (i18n/en.js, and i18n/<language>.js for Home Assistant's language), loaded
// with this file's own ?v= tag. A text a translation lacks is shown in English.
const V = new URL(import.meta.url).search;
let EN = null, LOCAL = {}, LANGS = [], LANG = null;
const _t = (key, vars) => {
  let s = LOCAL[key] ?? (EN || {})[key];
  if (s == null) return key;
  if (vars) s = s.replace(/\{([A-Za-z0-9_]+)\}/g, (m, k) => (Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : m));
  return s;
};
const TEXTS = import(`./i18n/en.js${V}`).then((m) => { EN = m.default; LANGS = m.LANGS || []; }, () => { EN = {}; });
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

  _entity() {
    const states = (this._hass && this._hass.states) || {};
    const id = this._config && this._config.entity;
    if (id) return states[id];
    const known = this._autoId && states[this._autoId];       // found once, then looked up directly (the scan covers every entity)
    if (known && known.attributes && known.attributes.homepower === true) return known;
    const found = Object.values(states).find((s) => s.entity_id.startsWith("sensor.") && s.attributes && s.attributes.homepower === true && Array.isArray(s.attributes.batteries));
    this._autoId = found ? found.entity_id : null;
    return found;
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
    const stamp = st ? `${st.last_updated}|${st.state}` : "";
    if (this._drawn && this._drawn.st === st && this._drawn.stamp === stamp && this._drawn.cfg === this._config && this._drawn.loc === LOCAL) return;   // Home Assistant calls hass for every state change anywhere: only redraw when ours changed
    this._drawn = { st, stamp, cfg: this._config, loc: LOCAL };   // (loc: a second card on the page redraws in the language another card loaded)
    let body;
    const want = this._config.battery, one = st && want ? (st.attributes.batteries || []).find((b) => b.id === want || b.name === want) : null;
    const title = this._config.title || (one ? one.name : want) || _t("card.home_battery");
    if (!st) {
      body = `<div class="empty">${_t("card.no_homepower_battery_sensor_found_set")}</div>`;
    } else if (want && !one) {
      body = `<div class="empty">${_t("card.no_battery_called", { p0: esc(want) })}</div>`;
    } else if (one) {
      const p = one.power_w || 0, kind = !one.online ? _t("card.offline") : Math.abs(p) < 20 ? _t("card.idle") : p > 0 ? _t("card.charging") : _t("card.discharging");
      const n = (v, l) => `<div><b>${v}</b><span>${l}</span></div>`;
      body = `<div class="top${one.online ? "" : " off"}">${this._ring(one.soc)}<div class="nums">
          ${n(`${kind}${one.online && Math.abs(p) >= 20 ? " " + fmtW(Math.abs(p)) : ""}`, _t("card.now"))}
          ${one.capacity_kwh ? n(`${one.capacity_kwh.toFixed(1)} kWh`, _t("card.capacity")) : ""}
          ${one.mode ? n(esc(({ auto: _t("util.mode_auto"), charge: _t("util.mode_charge"), discharge: _t("util.mode_discharge"), hold: _t("util.mode_hold") })[one.mode] || one.mode), one.monitor_only ? _t("card.its_own_control_monitor_only") : _t("card.mode")) : ""}</div></div>
          ${one.reason ? `<p class="why">${esc(one.reason)}</p>` : ""}`;
    } else {
      const a = st.attributes, flow = a.flow_w || 0, kind = Math.abs(flow) < 20 ? _t("card.idle") : flow > 0 ? _t("card.charging") : _t("card.discharging");
      const n = (v, l) => `<div><b>${v}</b><span>${l}</span></div>`;
      const bats = this._config.show_batteries === false ? "" : `<div class="bats">${(a.batteries || []).map((b) => `<div class="bat${b.online ? "" : " off"}"${b.stale ? ` title="${_t("card.readings_stale_showing_the_last_good")}"` : ""}>
          <span>${esc(b.name)}</span><div class="bar"><i style="width:${b.soc == null ? 0 : Math.max(0, Math.min(100, b.soc))}%"></i></div>
          <span>${b.soc == null ? "–" : Math.round(b.soc) + "%"}${b.power_w == null ? "" : " · " + fmtW(b.power_w)}${b.stale ? _t("card.stale") : ""}</span></div>`).join("")}</div>`;
      body = `<div class="top">${this._ring(a.soc)}<div class="nums">
          ${a.stored_kwh == null ? n("–", _t("card.stored_no_battery_online")) : n(`${a.stored_kwh.toFixed(1)} kWh`, _t("card.stored_of", { p0: `${(a.capacity_kwh == null ? 0 : a.capacity_kwh).toFixed(1)} kWh` }))}
          ${n(`${kind} ${fmtW(Math.abs(flow))}`, _t("card.now"))}
          ${a.runtime_h != null ? n(hours(a.runtime_h), _t("card.will_last")) : ""}
          ${a.full_in_h != null ? n(hours(a.full_in_h), _t("card.until_full")) : ""}</div></div>${bats}`;
    }
    this.shadowRoot.innerHTML = `<style>
      ha-card{padding:16px}h2{margin:0 0 12px;font-size:16px;font-weight:500;color:var(--primary-text-color)}
      .top{display:flex;gap:16px;align-items:center;flex-wrap:wrap}.nums{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:8px 16px;flex:1;min-width:200px}
      .nums b{display:block;font-size:18px;color:var(--primary-text-color)}.nums span{font-size:12px;color:var(--secondary-text-color)}
      .bats{margin-top:14px;display:grid;gap:8px}.bat{display:grid;grid-template-columns:minmax(70px,1fr) 2fr auto;gap:8px;align-items:center;font-size:13px;color:var(--primary-text-color)}
      .bat.off{opacity:.5}.bar{height:8px;border-radius:4px;background:var(--divider-color);overflow:hidden}.bar i{display:block;height:100%;background:var(--primary-color)}
      .why{margin:12px 0 0;font-size:13px;color:var(--secondary-text-color)}.top.off{opacity:.6}
      .empty{color:var(--secondary-text-color)}code{background:var(--divider-color);padding:1px 4px;border-radius:4px}</style>
      <ha-card><h2>${esc(title)}</h2>${body}</ha-card>`;
  }
}

HomePowerCard.ready = TEXTS;          // its texts have arrived (it draws itself then; tests wait for it)
if (!customElements.get("homepower-card")) customElements.define("homepower-card", HomePowerCard);
window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "homepower-card")) {
  window.customCards.push({ type: "homepower-card", name: pre("HomePower battery"), description: pre("All your batteries as one: charge, flow, and how long it will last.") });
}
