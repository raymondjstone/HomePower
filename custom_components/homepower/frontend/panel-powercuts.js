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

  // ---- the map (#1430): a pin for each cut and the postcode sectors it is in, asked for while the tab is open, when there is another list
  async _pcLoad(v) {
    const now = Date.now(), rev = JSON.stringify([v.dno, v.received, v.postcode, v.part, !!v.all, !!v.satellite]);
    if (this._pcAsking || this._pcRev === rev || now - (this._pcFailed || 0) < 10000) return;
    this._pcAsking = true;
    try {
      const was = this._pcMap?.cuts[this._pcSel]?.ref;
      if (this._pcMapOf !== v.dno) Object.assign(this, { _pcMap: null, _pcAt: null, _pcMapOf: v.dno });      // another operator: its cuts are elsewhere
      const got = await this._hass.callWS({ type: "homepower/powercuts/map" });
      this._pcMap = got && got.cuts ? got : null;
      this._pcSel = this._pcMap && was ? this._pcMap.cuts.findIndex((c) => c.ref === was && (this._pcEvery || c.listed)) : -1;      // the one chosen stays chosen
      if (!this._pcMap || !this._pcMap.home) this._pcAt = null;      // (with no home, km are counted from the middle of the list's cuts: another place)
      this._pcRev = rev; this._pcMapErr = "";
    } catch (e) { this._pcFailed = now; this._pcMapErr = U.errText(e); }
    this._pcAsking = false;
    if (this.tab === "powercuts") this._render();
  },

  _pcEveryone() { this._pcEvery = !this._pcEvery; this._pcAt = null; this._pcSel = -1; this._render(); },
  _pcPick(i) { this._pcSel = this._pcSel === i ? -1 : i; this._render(); },

  // The map's view: where it was moved to by hand (_pcAt), else all that is shown
  _pcShown() { return this._pcMap.cuts.map((c, i) => [c, i]).filter(([c]) => this._pcEvery || c.listed); },
  _pcFit() {
    const pts = this._pcShown().map(([c]) => c.at).filter(Boolean), all = this._pcMap.home && !this._pcEvery ? [[0, 0], ...pts] : pts.length ? pts : [[0, 0]];
    const [x0, x1, y0, y1] = [0, 1].flatMap((n) => [Math.min(...all.map((p) => p[n])), Math.max(...all.map((p) => p[n]))]);
    return { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, R: Math.max(pts.length ? 8 : 25, Math.max(x1 - x0, y1 - y0) * 0.6) };
  },
  _pcLimits() { const reach = this._pcMap.reach; return { min: 1.5, max: Math.min(reach, Math.max(60, this._pcFit().R * 2)), reach }; },
  _pcView() { return this._pcAt || this._pcFit(); },

  // Another view. While a hand moves it only the map is drawn: the page follows when it lets go (`done`)
  _pcMove(view, done) {
    this._pcAt = view;
    const svg = this.shadowRoot.getElementById("pc-svg");
    if (!done && svg) { svg.innerHTML = this._pcInner(); this._mapSat(svg, this._pcMap.at, view); } else this._render();
  },

  _pcHands() {
    const svg = this.shadowRoot.getElementById("pc-svg");
    if (svg) this._mapHands(svg, () => this._pcMap && this._pcView(), () => this._pcLimits(), (view, done) => this._pcMove(view, done));
    if (svg && this._pcMap) this._mapSat(svg, this._pcMap.at, this._pcView(), true);
  },

  // The buttons: on the cut chosen, when there is one, which then stays where it is on the map (or comes to the middle, from outside it); else on the middle
  _pcZoomBy(by) {
    if (!by) { this._pcAt = null; this._render(); return; }
    const v = this._pcView(), { X, Y, inside } = this._mapView(v), at = this._pcMap.cuts[this._pcSel]?.at, p = at && inside(...at) ? [X(at[0]), Y(at[1])] : [300, 300];
    this._pcMove(this._mapMoved(at && by > 0 && !inside(...at) ? { ...v, cx: at[0], cy: at[1] } : v, p, p, by > 0 ? 0.5 : 2, this._pcLimits()), true);
  },

  // What is on the map. The page is drawn at every reading: the same view of the same list is not worked out again
  _pcInner() {
    const same = [this._pcMap, this._pcSel, !!this._pcEvery, !!this._sat?.failed, JSON.stringify(this._pcView())];
    if (!this._pcWas || same.some((x, i) => x !== this._pcWas.same[i])) this._pcWas = { same, html: this._pcPaint() };
    return this._pcWas.html;
  },

  _pcPaint() {
    const m = this._pcMap, sel = m.cuts[this._pcSel], shown = this._pcShown(), V = this._mapView(this._pcView()), { X, Y, R, inside } = V;
    const color = (c) => (c.planned ? "var(--hp-auto)" : "var(--hp-err)");
    // each sector once for the faults and once for planned work, however many cuts are in it; the chosen cut's stand out
    const area = (cuts, fill, o) => {
      const d = [...new Set(cuts.flatMap((c) => c.sectors))].map((s) => this._mapShape(m.shapes[s] || [], V)).join("");
      return d ? `<path d="${d}" fill="${fill}" fill-opacity="${o}" stroke="${fill}" stroke-width="${o > 0.3 ? 2.5 : 1}"/>` : "";
    };
    const cuts = shown.map(([c]) => c), areas = area(cuts.filter((c) => c.planned), "var(--hp-auto)", 0.2) + area(cuts.filter((c) => !c.planned), "var(--hp-err)", 0.22) + (sel ? area([sel], color(sel), 0.4) : "");
    // planned work first, then faults, the chosen one last: the last drawn is on top
    const rank = ([c]) => (c === sel ? 2 : c.planned ? 0 : 1);
    const pins = shown.filter(([c]) => c.at && inside(...c.at)).sort((a, b) => rank(a) - rank(b)).map(([c, i]) => {
      const label = esc([c.planned ? _t("powercuts.planned") : _t("powercuts.unplanned"), c.where, c.areas.join(", "), c.ref].filter(Boolean).join(" - ")), s = c === sel ? 1.4 : 1;
      return `<g class="pcpin" transform="translate(${X(c.at[0])} ${Y(c.at[1])}) scale(${s})" data-act="powercuts-pin" data-i="${i}" role="button" tabindex="0" aria-pressed="${c === sel}" aria-label="${label}" style="cursor:pointer"><title>${label}</title>
        <path d="M0 0C-2-7-9-11-9-18a9 9 0 0 1 18 0C9-11 2-7 0 0z" fill="${color(c)}" stroke="var(--card-background-color)" stroke-width="1.5"/>${c.planned ? `<rect x="-3" y="-21" width="6" height="6" fill="var(--card-background-color)"/>` : `<circle cy="-18" r="3.4" fill="var(--card-background-color)"/>`}</g>`;
    }).join("");
    const home = m.home && inside(0, 0), hx = X(0), hy = Y(0);
    const bar = [1, 2, 5, 10, 20, 50, 100, 200].filter((n) => n <= R * 0.6).pop() || 1;
    return `<g id="pc-areas" fill-rule="evenodd" stroke-linejoin="round">${areas}</g>${this._mapLines(m.outline, V, m.at)}
      ${this._mapTowns(m.outline, V, home ? [[hx - 14, hy - 14, hx + 14, hy + 14]] : [])}${home ? this._mapHome(hx, hy) : ""}<g id="pc-pins">${pins}</g>
      <g stroke="var(--primary-text-color)" stroke-width="2" fill="none"><path d="M12 582v6h${(bar * V.k).toFixed(1)}v-6"/><text x="16" y="580" font-size="12" stroke="none" fill="var(--primary-text-color)">${bar} km</text></g>`;
  },

  _pcMapCard(v) {
    if (!v.received) return "";
    this._pcLoad(v);
    const m = this._pcMap, err = this._pcMapErr ? hint(esc(this._pcMapErr), true) : "", card = (x) => `<div class="card" id="pc-map" style="margin-top:12px"><h3 style="margin:0 0 8px">${_t("powercuts.map")}</h3>${x}</div>`;
    if (!m) return card(err || hint(_t("powercuts.map_loading")));
    const rows = m.cuts, listed = rows.filter((c) => c.listed), shown = this._pcShown(), { min, max } = this._pcLimits(), R = this._pcView().R, lost = shown.filter(([c]) => !c.at).length, sel = m.cuts[this._pcSel];
    const btn = (act, text, more, off) => `<button class="btn sm" data-act="${act}" ${more} ${off ? "disabled" : ""}>${text}</button>`;
    const key = (html, t) => `<span style="display:inline-flex;gap:6px;align-items:center">${html}${t}</span>`, dot = (x, r) => `<i style="width:12px;height:12px;border-radius:${r};background:${x}"></i>`;
    return card(`<div style="display:flex;gap:8px;flex-wrap:wrap">${btn("powercuts-zoom", _t("powercuts.map_in"), `data-k="in" data-by="1"`, R <= min * 1.01)}${btn("powercuts-zoom", _t("powercuts.map_out"), `data-k="out" data-by="-1"`, R >= max * 0.99)}${btn("powercuts-zoom", _t("powercuts.map_fit"), `data-k="fit" data-by="0"`)}
        ${listed.length < rows.length ? btn("powercuts-everyone", this._pcEvery ? _t("powercuts.map_some", { n: listed.length }) : _t("powercuts.map_every", { n: rows.length }), `aria-pressed="${!!this._pcEvery}"`) : ""}</div>
      ${err}${this._mapFrame(_t("powercuts.map_label"), "group", this._pcInner(), `id="pc-svg" tabindex="0"`, "cursor:grab;touch-action:none;user-select:none;-webkit-user-select:none;", !!m.at)}${this._mapSatText(m.at)}
      <div style="display:flex;gap:6px 16px;flex-wrap:wrap;margin-top:10px;font-size:13px">${key(dot("var(--hp-err)", "50%"), _t("powercuts.unplanned"))}${key(dot("var(--hp-auto)", "2px"), _t("powercuts.planned"))}${key(`<i style="width:16px;height:12px;border:1px solid var(--hp-err);background:color-mix(in srgb,var(--hp-err) 22%,transparent)"></i>`, _t("powercuts.map_area"))}</div>
      ${shown.length ? hint(_t("powercuts.map_hint")) : hint(_t("powercuts.map_none"))}${shown.some(([c]) => c.rough && c.at) ? hint(_t("powercuts.map_rough")) : ""}${lost ? hint(_t("powercuts.map_lost", { n: lost }), true) : ""}
      <div aria-live="polite">${sel ? `<div style="margin-top:12px">${this._pcCut(sel)}</div>` : ""}</div>${hint(_t("powercuts.map_credit"))}`);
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
      ${v.cuts.length ? grid(v.cuts) : ""}${this._pcMapCard(v)}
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
