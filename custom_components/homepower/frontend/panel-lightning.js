/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   Lightning (#1429): recent lightning around the home on a map drawn here, so no map service is asked. Two sources, kept apart: the
   single strikes of the Blitzortung integration, shown and credited only (its terms allow no storm warnings), and the flashes
   EUMETSAT's satellite sees, which are what the messages come from. The tab is there once it is switched on in Settings > Backup &
   loads. The map's contents are asked for while the tab is open, when there is something new. */
export default (U) => {
  const { esc, fmtDay, _t } = U;
  const at = (v) => esc(fmtDay(String(v || "").replace(/^(\d{4}-\d\d-\d\dT\d\d:\d\d).*$/, "$1")));      // the home's clock, to the minute
  const hint = (t, warn) => `<p class="hint" style="margin:6px 0 0${warn ? ";color:var(--hp-warn)" : ""}">${t}</p>`;
  const WIND = [() => _t("lightning.north"), () => _t("lightning.north_east"), () => _t("lightning.east"), () => _t("lightning.south_east"),
    () => _t("lightning.south"), () => _t("lightning.south_west"), () => _t("lightning.west"), () => _t("lightning.north_west")];
  const ZOOMS = [50, 100, 200, 300], AGES = [[15, "#d32f2f"], [60, "#f57c00"], [121, "#7e8a97"]];      // minutes old: up to this, in this colour
  const color = (min) => (AGES.find(([most]) => min < most) || AGES[2])[1];
  const MAP_EVERY_MS = 60000;      // the map's ages move on with nothing new to show
  return {
  _ltOn() { return !!(this.data.settings || {}).lightning; },

  // How far and which way
  _ltWhere(n) { return n.km < 3 ? _t("lightning.at_home") : _t("lightning.away", { km: n.km, wind: WIND[n.wind]() }); },

  // What each source last had: on the tab and in Settings
  _ltSources(v) {
    const sat = !v.seen ? hint(_t("lightning.not_seen"), true)
      : hint(v.until ? _t("lightning.received", { when: `<b style="white-space:nowrap">${at(v.until)}</b>` }) : _t("lightning.never")) + (v.error ? hint(_t("lightning.failed", { when: at(v.asked), error: esc(v.error) }), true) : "")
        + (v.until && v.old ? hint(_t("lightning.old"), true) : "");
    return (v.blitz ? "" : hint(_t("lightning.no_blitz"), true)) + sat;
  },

  // Settings: where it stands
  _ltBox() {
    const v = this.live.lightning;
    return v ? this._ltSources(v) : hint(_t("lightning.save_first"));
  },

  // Settings is not redrawn as readings come (it is typed into): this one part of it is
  _ltPatch() {
    const box = this.shadowRoot.getElementById("lightning-box"), html = this._ltBox();
    if (box && this._ltHtml !== html) { this._ltHtml = html; box.innerHTML = html; }
  },

  // What is on the map, asked for when there is something new (and each minute, for the ages); the coast once for each place
  async _ltLoad(v) {
    const now = Date.now(), place = v.place;
    if (this._ltAsking || (this._ltRev === v.rev && this._ltPlace === place && now - this._ltLoaded < MAP_EVERY_MS) || now - (this._ltFailed || 0) < 10000) return;
    this._ltAsking = true;
    try {
      const outline = !this._ltMap || this._ltPlace !== place;
      const got = await this._hass.callWS({ type: "homepower/lightning/map", outline });
      this._ltMap = { ...got, outline: outline ? got.outline : this._ltMap.outline };
      Object.assign(this, { _ltRev: v.rev, _ltPlace: place, _ltLoaded: now, _ltErr: "" });
    } catch (e) { this._ltFailed = now; this._ltErr = U.errText(e); }
    this._ltAsking = false;
    if (this.tab === "lightning") this._render();
  },

  _ltZoom(km) { this._ltKm = km; this._render(); },
  _ltToggle() { this._ltHide = !this._ltHide; this._render(); },

  _ltDraw(v) {
    const m = this._ltMap, R = this._ltKm || (ZOOMS.find((z) => z >= v.km * 1.5) || 300), W = 600, k = W / 2 / R;
    const X = (x) => (W / 2 + x * k).toFixed(1), Y = (y) => (W / 2 - y * k).toFixed(1), inside = (x, y) => Math.abs(x) <= R && Math.abs(y) <= R;
    const path = (lines) => lines.map((l) => { let d = ""; for (let i = 0; i < l.length; i += 2) d += `${i ? "L" : "M"}${X(l[i])} ${Y(l[i + 1])}`; return d; }).join("");
    // towns: the biggest first, those whose name would lie over another's left out
    const taken = [[W / 2 - 14, W / 2 - 14, W / 2 + 14, W / 2 + 14]], towns = [];
    for (const [name, x, y] of m.outline.places) {
      if (!inside(x, y) || towns.length >= 24) continue;
      const px = +X(x), py = +Y(y), w = name.length * 7 + 10, left = px + w > W, b = [left ? px - w : px - 4, py - 9, left ? px + 4 : px + w, py + 9];
      if (taken.some((t) => b[0] < t[2] && b[2] > t[0] && b[1] < t[3] && b[3] > t[1])) continue;
      taken.push(b);
      towns.push(`<circle cx="${px}" cy="${py}" r="2"/><text x="${left ? px - 6 : px + 6}" y="${py + 4}"${left ? ` text-anchor="end"` : ""}>${esc(name)}</text>`);
    }
    const side = Math.max(4, 6.7 * k);      // (a square of the satellite's, about 6.7 km)
    const flashes = this._ltHide ? "" : [...m.flashes].filter(([x, y]) => inside(x, y)).sort((a, b) => b[2] - a[2])
      .map(([x, y, min]) => `<rect x="${(X(x) - side / 2).toFixed(1)}" y="${(Y(y) - side / 2).toFixed(1)}" width="${side.toFixed(1)}" height="${side.toFixed(1)}" fill="${color(min)}"/>`).join("");
    const strikes = [...m.strikes].filter(([x, y]) => inside(x, y)).sort((a, b) => b[2] - a[2])
      .map(([x, y, min]) => `<path d="M${X(x)} ${Y(y)}m2-9l-7 10h5l-2 8 7-10h-5z" fill="${color(min)}"/>`).join("");
    const rings = [R / 2, R].map((r) => `<circle cx="300" cy="300" r="${(r * k).toFixed(1)}"/><text x="304" y="${(300 - r * k + 13).toFixed(1)}">${r} km</text>`).join("");
    return `<svg viewBox="0 0 ${W} ${W}" role="img" aria-label="${_t("lightning.map_label", { km: R })}" style="display:block;width:100%;max-width:720px;margin:12px auto 0;border-radius:8px;border:1px solid var(--divider-color);background:color-mix(in srgb,var(--hp-auto) 7%,var(--card-background-color))">
      <g fill="none" stroke="var(--secondary-text-color)"><path id="lt-coast" d="${path(m.outline.coast)}" stroke-width="1.3"/><path d="${path(m.outline.borders)}" stroke-width="1" stroke-dasharray="4 3"/></g>
      <g id="lt-flashes" fill-opacity=".45">${flashes}</g>
      <g id="lt-rings" fill="none" stroke="var(--secondary-text-color)" stroke-opacity=".5" font-size="11">${rings.replace(/<text/g, `<text stroke="none" fill="var(--secondary-text-color)"`)}</g>
      ${v.notify ? `<circle id="lt-within" cx="300" cy="300" r="${(v.km * k).toFixed(1)}" fill="none" stroke="var(--hp-err)" stroke-width="2" stroke-dasharray="8 5"/>` : ""}
      <g id="lt-towns" fill="var(--primary-text-color)" font-size="12" stroke="var(--card-background-color)" stroke-width="3" stroke-opacity=".8" paint-order="stroke">${towns.join("")}</g>
      <g id="lt-strikes" stroke="var(--card-background-color)" stroke-width=".8">${strikes}</g>
      <path d="M300 289l12 11h-3v9h-18v-9h-3z" fill="var(--hp-auto)" stroke="var(--card-background-color)" stroke-width="1.5"/></svg>`;
  },

  // The Lightning tab
  _lightningView() {
    const v = this.live.lightning, go = `<button class="btn sm" data-act="open-setting" data-k="lightning"><ha-icon icon="mdi:cog"></ha-icon>${_t("lightning.settings")}</button>`;
    const head = `<div class="bar-actions"><h2>${_t("panel.lightning")}</h2>${go}</div>`;
    if (!v) return `${head}<div class="card empty"><ha-icon icon="mdi:flash-alert"></ha-icon><h3>${_t("lightning.save_first")}</h3></div>`;
    this._ltLoad(v);
    const quiet = !v.near && !v.strike, blind = quiet && !v.blitz && (!v.seen || v.old);
    const [icon, c, text] = blind ? ["mdi:help-circle-outline", "var(--hp-warn)", _t("lightning.status_unknown")]
      : quiet ? ["mdi:check-circle-outline", "var(--hp-ok)", _t("lightning.status_none", { km: v.map_km })]
      : ["mdi:flash-alert", "var(--hp-warn)", _t("lightning.status_some")];
    const rows = [[_t("lightning.by_blitz"), v.blitz && (v.strike ? _t("lightning.strike", { where: this._ltWhere(v.strike), when: at(v.strike.at), n: v.strikes }) : _t("lightning.none_hour"))],
      [_t("lightning.by_satellite"), v.seen && v.until && (v.near ? _t("lightning.flash", { where: this._ltWhere(v.near), from: at(v.near.from), to: at(v.near.to) }) : _t("lightning.none_hour"))]].filter(([, x]) => x);
    const R = this._ltKm || (ZOOMS.find((z) => z >= v.km * 1.5) || 300);
    const key = (html, t) => `<span style="display:inline-flex;gap:6px;align-items:center">${html}${t}</span>`, dot = (x) => `<i style="width:12px;height:12px;border-radius:3px;background:${x}"></i>`;
    return `${head}<div class="card" id="lt-status" style="overflow-wrap:anywhere"><h3 style="margin:0;display:flex;gap:8px;align-items:center"><ha-icon icon="${icon}" style="color:${c}"></ha-icon><span style="min-width:0">${text}</span></h3>
        ${rows.length ? `<table class="tbl" style="margin-top:8px">${rows.map(([h, x]) => `<tr><th scope="row" style="overflow-wrap:normal">${h}</th><td>${x}</td></tr>`).join("")}</table>` : ""}
        ${this._ltSources(v)}${hint(v.notify ? _t("lightning.notify_on", { km: v.km }) : _t("lightning.notify_off"))}</div>
      <div class="card" style="margin-top:12px"><div style="display:flex;gap:8px;flex-wrap:wrap">${ZOOMS.map((z) => `<button class="btn sm${z === R ? " pri" : ""}" data-act="lightning-zoom" data-km="${z}" aria-pressed="${z === R}">${z} km</button>`).join("")}
          <button class="btn sm" data-act="lightning-satellite" aria-pressed="${!this._ltHide}">${this._ltHide ? _t("lightning.show_satellite") : _t("lightning.hide_satellite")}</button></div>
        ${this._ltErr ? hint(esc(this._ltErr), true) : ""}${this._ltMap ? this._ltDraw(v) : hint(_t("lightning.loading"))}
        <div style="display:flex;gap:6px 16px;flex-wrap:wrap;margin-top:10px;font-size:13px">${key(dot(AGES[0][1]), _t("lightning.age_new"))}${key(dot(AGES[1][1]), _t("lightning.age_hour"))}${key(dot(AGES[2][1]), _t("lightning.age_old"))}
          ${key(`<ha-icon icon="mdi:flash" style="--mdc-icon-size:16px"></ha-icon>`, _t("lightning.key_strike"))}${key(`<i style="width:12px;height:12px;background:currentColor;opacity:.45"></i>`, _t("lightning.key_flash"))}</div></div>
      <div class="card" style="margin-top:12px"><p style="margin:0">${_t("lightning.safety")}</p>${hint(_t("lightning.about_satellite"))}
        ${hint(`${_t("lightning.credit_blitz", { link: `<a href="${esc(v.blitz_site)}" target="_blank" rel="noopener noreferrer">${_t("lightning.name_blitz")}</a>` })}`)}
        ${hint(`${_t("lightning.credit_satellite", { link: `<a href="${esc(v.site)}" target="_blank" rel="noopener noreferrer">${_t("lightning.name_satellite")}</a>` })}`)}</div>`;
  },
  };
};
