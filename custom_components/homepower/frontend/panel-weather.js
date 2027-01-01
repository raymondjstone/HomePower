/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   Weather warnings (#1358): the official ones for the home, as the country's weather service publishes them through MeteoAlarm,
   and all of the country's with that option on. The tab is there once a country is saved in Settings > Backup & loads, where the
   Refresh button and the time a list last arrived are too. MeteoAlarm asks for the service that issued each warning, its time of
   issue, the link to its site and the note about delays to be shown. */
export default (U) => {
  const { esc, fmtDay, _t } = U;
  const at = (v) => esc(fmtDay(String(v || "").replace(/^(\d{4}-\d\d-\d\dT\d\d:\d\d).*$/, "$1")));      // the home's clock, to the minute
  const hint = (t, warn) => `<p class="hint" style="margin:6px 0 0${warn ? ";color:var(--hp-warn)" : ""}">${t}</p>`;
  const COLOR = { 2: "#e0b000", 3: "#f57c00", 4: "#d32f2f" };
  const ICON = { 1: "mdi:weather-windy", 2: "mdi:snowflake-alert", 3: "mdi:weather-lightning", 4: "mdi:weather-fog", 5: "mdi:thermometer-high", 6: "mdi:thermometer-low", 7: "mdi:waves",
    8: "mdi:pine-tree-fire", 9: "mdi:image-filter-hdr", 10: "mdi:weather-pouring", 12: "mdi:home-flood", 13: "mdi:weather-pouring" };
  const KIND = { 1: () => _t("weather.type_wind"), 2: () => _t("weather.type_snow_ice"), 3: () => _t("weather.type_thunder"), 4: () => _t("weather.type_fog"), 5: () => _t("weather.type_heat"),
    6: () => _t("weather.type_cold"), 7: () => _t("weather.type_coast"), 8: () => _t("weather.type_fire"), 9: () => _t("weather.type_avalanche"), 10: () => _t("weather.type_rain"),
    12: () => _t("weather.type_flood"), 13: () => _t("weather.type_rain_flood") };
  return {
  _wxOn() { return !!(this.data.settings || {}).warn_country; },

  // (the Met Office calls MeteoAlarm's orange amber)
  _wxLevel(v, n) { return n === 4 ? _t("weather.red") : n !== 3 ? _t("weather.yellow") : v.country === "UK" ? _t("weather.amber") : _t("weather.orange"); },

  // When a list last arrived, and why the last look failed: on the tab and in Settings
  _wxReceived(v) {
    const name = esc(v.name);
    return hint(v.received ? _t("weather.received", { name, when: `<b style="white-space:nowrap">${at(v.received)}</b>` }) : _t("weather.never", { name }))
      + (v.error ? hint(_t("weather.failed", { when: at(v.asked), error: esc(v.error) }), true) : "")
      + (v.day_before ? hint(_t("weather.day_before", { name })) : "")
      + (v.unread ? hint(_t("weather.unread", { n: v.unread }), true) : "");
  },

  // Where the warnings are looked for
  _wxPlace(v) {
    if (v.outside) return hint(v.typed ? _t("weather.outside_typed", { name: esc(v.name) }) : _t("weather.outside_home", { name: esc(v.name) }), true);
    const regions = v.regions.length ? ` ${_t("weather.regions", { regions: esc(v.regions.join(", ")) })}` : "";
    return hint((v.typed ? _t("weather.for_typed") : _t("weather.for_home")) + regions);
  },

  // The Refresh button, on the tab and in Settings: it waits until a minute after the last look (the backend refuses too)
  _wxButton(v) {
    const now = Math.max(Date.now(), Date.parse(this.live.now) || 0);      // (this device's clock may be behind)
    const wait = v.busy || (v.manual_from && now < Date.parse(v.manual_from));
    return `<button class="btn sm" data-act="warnings-refresh" ${wait ? "disabled" : ""}><ha-icon icon="mdi:refresh"></ha-icon>${_t("weather.refresh")}</button>`;
  },

  // Settings: the last list, the home's place and the button
  _wxBox() {
    const v = this.live.warnings;
    if (!v) return hint(_t("weather.save_first"));
    return `${this._wxReceived(v)}${v.received || v.outside ? this._wxPlace(v) : ""}<div class="presets" style="margin-top:8px">${this._wxButton(v)}</div>
      ${v.next ? hint(_t("weather.refresh_hint", { next: at(v.next) })) : ""}`;
  },

  // Settings is not redrawn as readings come (it is typed into): this one part of it is
  _wxPatch() {
    const box = this.shadowRoot.getElementById("warn-box"), html = this._wxBox();
    if (box && this._wxHtml !== html) { this._wxHtml = html; box.innerHTML = html; }
  },

  async _wxRefresh(btn) {
    let err = "";
    btn.disabled = true;
    try {
      this.live.warnings = await this._hass.callWS({ type: "homepower/warnings/refresh" });
    } catch (e) { err = U.errText(e); }
    this._wxHtml = null;                 // (the button was changed by hand: drawn again even when it would be the same)
    if (this.tab === "weather") { this._lastHtml = null; this._render(); } else this._wxPatch();
    const msg = this.shadowRoot.getElementById("warn-msg");
    if (msg) msg.textContent = err;
  },

  _wxCard(v, w) {
    const chips = [`<span class="chip"><ha-icon icon="mdi:alert" style="--mdc-icon-size:14px;color:${COLOR[w.level] || COLOR[2]}"></ha-icon> ${this._wxLevel(v, w.level)}</span>`];
    if (KIND[w.type]) chips.push(`<span class="chip">${KIND[w.type]()}</span>`);
    chips.push(`<span class="chip ${w.begun ? "warn" : ""}">${w.begun ? _t("weather.in_force") : _t("weather.to_come")}</span>`);
    if (w.updated) chips.push(`<span class="chip">${_t("weather.updated")}</span>`);
    const where = w.where.join(", ") + (w.where_more ? ` ${_t("weather.where_more", { n: w.where_more })}` : "");
    const rows = [[_t("weather.from"), w.onset && at(w.onset)], [_t("weather.until"), w.expires && at(w.expires)], [_t("weather.where"), esc(where)],
      [w.updated ? _t("weather.updated_at") : _t("weather.issued"), w.sent && at(w.sent)], [_t("weather.by"), esc(w.sender)]].filter(([, x]) => x);
    const para = (head, text) => text ? `<p style="margin:8px 0 0;white-space:pre-line">${head ? `<b>${head}</b>\n` : ""}${esc(text)}</p>` : "";
    return `<div class="card" data-warning="${esc(w.id)}" style="overflow-wrap:anywhere;border-left:4px solid ${COLOR[w.level] || COLOR[2]}"><div style="display:flex;gap:8px;align-items:center"><ha-icon icon="${ICON[w.type] || "mdi:alert"}"></ha-icon><b style="min-width:0">${esc(w.event || w.headline)}</b></div>
      <div class="chips">${chips.join("")}</div>${w.headline && w.headline !== w.event ? para("", w.headline) : ""}
      <table class="tbl" style="margin-top:8px">${rows.map(([k, x]) => `<tr><th scope="row" style="overflow-wrap:normal">${k}</th><td>${x}</td></tr>`).join("")}</table>
      ${w.height ? hint(_t("weather.height")) : ""}${para("", w.description)}
      ${w.impacts && w.impacts.length ? `<p style="margin:8px 0 0"><b>${_t("weather.impacts")}</b></p><ul style="margin:4px 0 0;padding-left:20px">${w.impacts.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
      ${para(_t("weather.instruction"), w.instruction)}
      ${/^https?:\/\//.test(w.web || "") ? `<p style="margin:8px 0 0"><a href="${esc(w.web)}" target="_blank" rel="noopener noreferrer">${_t("weather.web")}</a></p>` : ""}</div>`;
  },

  // The Weather tab
  _weatherView() {
    const v = this.live.warnings, go = `<button class="btn sm" data-act="open-setting" data-k="warn_country"><ha-icon icon="mdi:cog"></ha-icon>${_t("weather.settings")}</button>`;
    const head = `<div class="bar-actions"><h2>${_t("weather.title")}</h2><div style="display:flex;gap:8px">${v ? this._wxButton(v) : ""}${go}</div></div>${v ? `<div class="err" id="warn-msg" role="status" style="min-height:0;margin:0"></div>` : ""}`;
    if (!v) return `${head}<div class="card empty"><ha-icon icon="mdi:weather-lightning-rainy"></ha-icon><h3>${_t("weather.save_first")}</h3>${_t("weather.countries")}</div>`;
    const level = this._wxLevel(v, v.level);
    const [icon, color, text] = v.outside ? ["mdi:map-marker-question-outline", "var(--hp-warn)", _t("weather.status_outside", { name: esc(v.name) })]
      : v.status === "now" ? ["mdi:alert", COLOR[v.level], _t("weather.status_now", { level })]
      : v.status === "ahead" ? ["mdi:calendar-alert", COLOR[v.level], _t("weather.status_ahead", { level })]
      : v.status === "clear" && !v.old ? ["mdi:check-circle-outline", "var(--hp-ok)", _t("weather.status_clear")]
      : ["mdi:help-circle-outline", "var(--hp-warn)", v.status === "clear" ? _t("weather.status_old") : _t("weather.status_none")];
    const grid = (l) => `<div class="grid g-cards" style="margin-top:12px">${l.map((w) => this._wxCard(v, w)).join("")}</div>`;
    return `${head}<div class="card" id="wx-status" style="overflow-wrap:anywhere"><h3 style="margin:0;display:flex;gap:8px;align-items:center"><ha-icon icon="${icon}" style="color:${color}"></ha-icon><span style="min-width:0">${text}</span></h3>
        ${v.received || v.outside ? this._wxPlace(v) : ""}${v.old ? hint(_t("weather.old"), true) : ""}${this._wxReceived(v)}${v.received ? hint(_t("weather.total", { name: esc(v.name), n: v.total })) : ""}</div>
      ${v.warnings.length ? grid(v.warnings) : ""}
      ${v.all ? `<h3 style="margin:16px 0 0" data-all>${_t("weather.all", { name: esc(v.name), n: v.total })}</h3>${v.all.length ? grid(v.all) : hint(_t("weather.all_none"))}${v.all_more ? hint(_t("weather.all_more", { n: v.all_more })) : ""}` : ""}
      <div class="card" style="margin-top:12px"><p style="margin:0">${_t("weather.source")}</p>${hint(_t("weather.delays"))}
        <p style="margin:8px 0 0"><a href="${esc(v.site)}" target="_blank" rel="noopener noreferrer">www.meteoalarm.org</a></p></div>`;
  },
  };
};
