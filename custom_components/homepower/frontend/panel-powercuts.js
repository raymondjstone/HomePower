/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   Power cuts (#886): what the home's network operator (DNO) lists for its postcode, planned or not, and others in the same
   district. The tab is there once an operator, with a postcode or the option to show every cut (#887), is saved in Settings > Backup & loads, where the Refresh button and
   the time a list last arrived are too. UK only, the six regional operators. */
export default (U) => {
  const { esc, fmtDay, _t } = U;
  const at = (v) => esc(fmtDay(String(v || "").replace(/^(\d{4}-\d\d-\d\dT\d\d:\d\d).*$/, "$1")));      // the home's clock, to the minute
  const hint = (t, warn) => `<p class="hint" style="margin:6px 0 0${warn ? ";color:var(--hp-warn)" : ""}">${t}</p>`;
  return {
  _pcOn() {
    const s = this.data.settings || {};
    return !!(s.dno && (s.dno_postcode || s.dno_all));
  },

  // When a list last arrived, and why the last look failed: on the tab and in Settings
  _pcReceived(v) {
    const name = esc(v.name);
    return hint(v.received ? _t("powercuts.received", { name, when: `<b style="white-space:nowrap">${at(v.received)}</b>` }) : _t("powercuts.never", { name }))
      + (v.error ? hint(_t("powercuts.failed", { when: at(v.asked), error: esc(v.error) }), true) : "");
  },

  // The Refresh button, on the tab (#888) and in Settings: it waits until a minute after the last look (the backend refuses too)
  _pcButton(v) {
    const now = Math.max(Date.now(), Date.parse(this.live.now) || 0);      // (this device's clock may be behind)
    const wait = v.busy || (v.manual_from && now < Date.parse(v.manual_from));
    return `<button class="btn sm" data-act="powercuts-refresh" ${wait ? "disabled" : ""}><ha-icon icon="mdi:refresh"></ha-icon>${_t("powercuts.refresh")}</button>`;
  },

  // Settings: the last list and the button
  _pcBox() {
    const v = this.live.powercuts;
    if (!v) return hint(_t("powercuts.save_first"));
    return `${this._pcReceived(v)}<div class="presets" style="margin-top:8px">${this._pcButton(v)}</div>
      ${v.next ? hint(_t("powercuts.refresh_hint", { next: at(v.next) })) : ""}`;
  },

  // Settings is not redrawn as readings come (it is typed into): this one part of it is
  _pcPatch() {
    const box = this.shadowRoot.getElementById("dno-box"), html = this._pcBox();
    if (box && this._pcHtml !== html) { this._pcHtml = html; box.innerHTML = html; }
  },

  async _pcRefresh(btn) {
    let err = "";
    btn.disabled = true;
    try {
      this.live.powercuts = await this._hass.callWS({ type: "homepower/powercuts/refresh" });
    } catch (e) { err = U.errText(e); }
    // (the button was changed by hand: drawn again even when it would be the same. In Settings only its own part is: a page drawn
    // again loses what is typed)
    this._pcHtml = null;
    if (this.tab === "powercuts") { this._lastHtml = null; this._render(); } else this._pcPatch();
    const msg = this.shadowRoot.getElementById("dno-msg");
    if (msg) msg.textContent = err;
  },

  _pcCut(c) {
    const chips = [`<span class="chip ${c.planned ? "" : "warn"}">${c.planned ? _t("powercuts.planned") : _t("powercuts.unplanned")}</span>`];
    if (c.state === "on_way") chips.push(`<span class="chip">${_t("powercuts.on_way")}</span>`);
    if (c.state === "on_site") chips.push(`<span class="chip">${_t("powercuts.on_site")}</span>`);
    const rows = [[_t("powercuts.start"), c.start && at(c.start)], [_t("powercuts.reported"), c.reported && at(c.reported)], [_t("powercuts.fix"), c.fix && at(c.fix)],
      [_t("powercuts.customers"), c.customers], [_t("powercuts.areas"), c.areas && esc(c.areas.join(", "))], [_t("powercuts.ref"), esc(c.ref)]].filter(([, x]) => x);
    return `<div class="card" data-cut="${esc(c.ref)}" style="overflow-wrap:anywhere">${c.where ? `<b>${esc(c.where)}</b>` : ""}<div class="chips">${chips.join("")}</div>
      <table class="tbl" style="margin-top:8px">${rows.map(([k, x]) => `<tr><th scope="row" style="overflow-wrap:normal">${k}</th><td>${x}</td></tr>`).join("")}</table>
      ${c.message ? `<p style="margin:8px 0 0">${esc(c.message)}</p>` : ""}</div>`;
  },

  // The author's own phone app for power cuts (#889): links to the stores, opened only when clicked; nothing is asked of it
  _pcApp() {
    const link = (url, icon, text) => `<a class="btn sm" style="text-decoration:none" href="${url}" target="_blank" rel="noopener noreferrer"><ha-icon icon="${icon}"></ha-icon>${text}</a>`;
    return `<div class="card" id="pc-naepower" style="margin-top:12px"><h3 style="margin:0;display:flex;gap:8px;align-items:center"><ha-icon icon="mdi:cellphone"></ha-icon><span>${_t("powercuts.app_title")}</span></h3>
      <p style="margin:8px 0">${_t("powercuts.app_text")}</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">${link("https://play.google.com/store/apps/details?id=net.galcomp.naepower", "mdi:google-play", _t("powercuts.app_android"))}${link("https://apps.apple.com/gb/app/nae-power/id6445875355", "mdi:apple", _t("powercuts.app_ios"))}</div></div>`;
  },

  // The Power cuts tab
  _powercutsView() {
    const v = this.live.powercuts, go = `<button class="btn sm" data-act="open-setting" data-k="dno_postcode"><ha-icon icon="mdi:cog"></ha-icon>${_t("powercuts.settings")}</button>`;
    const head = `<div class="bar-actions"><h2>${_t("panel.power_cuts")}</h2><div style="display:flex;gap:8px">${v ? this._pcButton(v) : ""}${go}</div></div>${v ? `<div class="err" id="dno-msg" role="status" style="min-height:0;margin:0"></div>` : ""}`;
    if (!v) return `${head}<div class="card empty"><ha-icon icon="mdi:transmission-tower-off"></ha-icon><h3>${_t("powercuts.save_first")}</h3>${_t("powercuts.uk_only")}</div>${this._pcApp()}`;
    const every = v.all && !v.postcode;      // no postcode: there is nothing to say about one home
    const postcode = esc(v.postcode), quiet = v.status === "clear" || v.status === "near";
    const [icon, color, text] = every ? ["mdi:format-list-bulleted", "var(--hp-muted)", v.part ? _t("powercuts.status_part", { n: v.total, name: esc(v.name), part: esc(v.part) }) : _t("powercuts.status_all", { n: v.total, name: esc(v.name) })]
      : v.status === "cut" ? ["mdi:transmission-tower-off", "var(--hp-err)", _t("powercuts.status_cut", { postcode })]
      : v.status === "planned" ? ["mdi:calendar-alert", "var(--hp-warn)", _t("powercuts.status_planned", { postcode })]
      : quiet && !v.old ? ["mdi:check-circle-outline", "var(--hp-ok)", _t("powercuts.status_clear", { postcode })]
      : ["mdi:help-circle-outline", "var(--hp-warn)", quiet ? _t("powercuts.status_old", { postcode }) : _t("powercuts.status_none")];
    const grid = (l) => `<div class="grid g-cards" style="margin-top:12px">${l.map((c) => this._pcCut(c)).join("")}</div>`;
    return `${head}<div class="card" id="pc-status" style="overflow-wrap:anywhere"><h3 style="margin:0;display:flex;gap:8px;align-items:center"><ha-icon icon="${icon}" style="color:${color}"></ha-icon><span style="min-width:0">${text}</span></h3>
        ${v.cuts.length ? hint(_t("powercuts.mine_note")) : ""}${v.old ? hint(_t("powercuts.old"), true) : ""}${this._pcReceived(v)}${v.received && !every ? hint(v.part ? _t("powercuts.status_part", { n: v.total, name: esc(v.name), part: esc(v.part) }) : _t("powercuts.total", { n: v.total })) : ""}</div>
      ${v.cuts.length ? grid(v.cuts) : ""}
      ${v.near.length && !v.all ? `<h3 style="margin:16px 0 0">${_t("powercuts.near", { area: esc(v.postcode.split(" ")[0]) })}</h3>${grid(v.near)}${v.near_count > v.near.length ? hint(_t("powercuts.near_more", { n: v.near_count - v.near.length })) : ""}` : ""}
      ${v.all ? [false, true].map((planned) => {
        const l = v.all.filter((c) => !!c.planned === planned);
        return `<h3 style="margin:16px 0 0" data-all="${planned ? "planned" : "live"}">${planned ? _t("powercuts.all_planned", { n: l.length }) : _t("powercuts.all_live", { n: l.length })}</h3>${l.length ? grid(l) : hint(_t("powercuts.all_none"))}`;
      }).join("") : ""}
      <div class="card" style="margin-top:12px"><p style="margin:0">${_t("powercuts.call_105")}</p>${hint(_t("powercuts.uk_only"))}
        <p style="margin:8px 0 0"><a href="${esc(v.site)}" target="_blank" rel="noopener noreferrer">${_t("powercuts.site")}</a></p></div>${this._pcApp()}`;
  },
  };
};
