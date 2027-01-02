/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class). */
export default (U) => {
  const { MODES, SERIES, DAYS, esc, fmtW, fmtDay, fmtDMT, fmtKwh, slug, CSS, _t, en } = U;
  return {
  // All batteries as one: charge level, stored energy, flow, and how long it will last / take to fill.
  _readinessCard() {
    const r = this.live.readiness;
    if (!r) return "";
    const txt = r.hours == null ? "" : `${r.capped ? _t("overview.more_than") : _t("overview.about")}${r.hours} h`;
    return `<div class="strip"><ha-icon icon="mdi:information"></ha-icon><div><b>${_t("overview.if_the_grid_went_down_now")}</b>
      <div>${r.hours == null ? _t("overview.cover_not_known_yet", { usable_kwh: r.usable_kwh }) : _t("overview.the_batteries_could_run_the_house", { txt, usable_kwh: r.usable_kwh, p0: esc(r.basis) })}</div>${r.reserve_kwh > 0 ? `<div class="hint">${_t("overview.cover_counts_the_reserve", { kwh: r.reserve_kwh })}</div>` : ""}${r.assumes_house ? `<div class="hint">${_t("overview.cover_assumes_house")}</div>` : ""}</div></div>`;
  },

  _homeBattery() {
    const c = this.live.combined;
    if (!c || c.soc == null || (this.data.devices || []).length < 2) return "";
    const flow = c.flow_w || 0, state = Math.abs(flow) < 20 ? "idle" : flow > 0 ? "charge" : "discharge";      // decided in code, shown translated
    const kind = state === "idle" ? _t("overview.idle") : state === "charge" ? _t("overview.charging") : _t("overview.discharging");
    const n = (icon, col, v, l, hk) => `<div class="fig"${hk ? this._histAttr(hk) : ""}><ha-icon icon="${icon}" style="color:${col}"></ha-icon><b>${v}</b><span>${l}</span></div>`;
    const flowIcon = state === "charge" ? "mdi:battery-charging" : state === "discharge" ? "mdi:battery-arrow-down" : "mdi:pause-circle";
    const flowCol = state === "charge" ? U.INK.charge : state === "discharge" ? U.INK.discharge : U.INK.hold;
    return `<div class="card" style="margin-bottom:16px"><h2><ha-icon icon="mdi:home-battery" style="color:${U.INK.ok}"></ha-icon>${_t("overview.home_battery_all_batteries_together", { total: c.total, p0: c.online < c.total ? ` ${_t("overview.online", { online: c.online })}` : "" })}</h2>
      <div class="hb"><div class="ringbox"${this._histAttr("soc")}>${this._ring(c.soc, 110)}</div>
        <div class="held"${this._histAttr("stored")}><div><b>${fmtKwh(c.stored_kwh * 1000)}</b> <span>${_t("overview.stored_of", { p0: fmtKwh(c.capacity_kwh * 1000) })}</span></div>
          <div><b>${fmtKwh(c.usable_kwh * 1000)}</b> <span>${_t("overview.usable_above_the_minimum")}</span></div></div>
        <div class="nums">
        ${n(flowIcon, flowCol, fmtW(Math.abs(flow)), _t("overview.right_now", { kind }), "flow")}
        ${c.runtime_h != null ? n("mdi:clock-outline", U.INK.auto, this._hours(c.runtime_h), flow >= -20 && c.draw_w > (c.load_w || 0) + 20 ? _t("overview.lasts_at_with_backup", { p0: fmtW(c.draw_w) }) : _t("overview.lasts_at", { p0: fmtW(flow < -20 ? -flow : c.load_w) })) : ""}
        ${c.full_in_h != null ? n("mdi:timer-sand", U.INK.auto, this._hours(c.full_in_h), _t("overview.until_full_at_this_rate")) : ""}
        ${c.load_w != null ? n("mdi:home", U.INK.auto, fmtW(c.load_w), _t("overview.house_load")) : ""}</div></div></div>`;
  },

  // Cheap-rate hours are the single most important setting for planning: nudge until they are entered.
  // The price tile's line (#421): in the peak hours, that it is one and until when; else when the next one begins.
  _dearSub() {
    const d = this.live.dear;
    if (!d) return _t("overview.from_your_rates");
    const hm = (v) => new Date(v).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" }));
    return d.now ? _t("overview.peak_rate_until_avoid", { until: hm(d.until) }) : _t("overview.next_peak_rate_at", { next: hm(d.next) });
  },

  _tariffBanner() {
    const s = this.data.settings || {};
    if ((s.offpeak_start && s.offpeak_end) || s.offpeak_extra || (this.live.setup || []).length) return "";   // the setup check covers it
    const inf = this.live.tariff_inferred;
    if (!inf && this.live.price_now != null) return "";   // per-slot prices (Agile, Nord Pool...): no fixed cheap hours to enter
    const msg = inf ? _t("overview.your_cheap_rate_hours_are_being", { start: inf.start, end: inf.end })
      : _t("overview.homepower_does_not_know_your_cheap");
    return `<div class="banner"><ha-icon icon="mdi:cash-clock"></ha-icon><div class="t">${_t("overview.enter_them_once_for_exact_planning", { msg })}</div>
      <button class="btn pri sm" data-act="goto-tariff">${_t("overview.set_my_tariff")}</button></div>`;
  },

  // A battery type that has been under HomePower's control for a few days after passing Test control: sharing its hardware
  // report lets that model be listed as proven. Asked once per type; "Don't ask again" stops it for good.
  _hwReportBanner() {
    const kinds = this.live.hw_report_ask || [];
    if (!kinds.length) return "";
    const profiles = (this.data.catalogue || {}).profiles || [];
    const names = kinds.map((k) => (profiles.find((p) => p.id === k) || {}).label || k).join(", ");
    return `<div class="banner"><ha-icon icon="mdi:clipboard-check-outline"></ha-icon><div class="t">${_t("overview.homepower_has_been_controlling_your_for", { p0: esc(names) })}</div>
      <button class="btn pri sm" data-act="hw-share">${_t("overview.share_report")}</button> <button class="btn sm" data-act="hw-later" title="${_t("overview.not_for_this_type_of_battery")}">${_t("overview.no_thanks")}</button> <button class="btn sm" data-act="hw-never">${_t("overview.don_t_ask_again")}</button></div>`;
  },

  _scenesCard() {
    const sc = this.data.scenes || [], L = this.live, paused = !!this.data.paused, set = this.data.settings || {};
    const on = (x) => !!x.backup === !!L.backup && !!x.away === !!L.away && !!x.paused === paused
      && Object.entries(x.settings || {}).every(([k, v]) => +(set[k] ?? 0) === +v);      // (the limits it sets too, #954)
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:palette-swatch-variant"></ha-icon>${_t("overview.scenes")}</h2>
      <div class="scenes">${sc.map((x) => `<span style="display:inline-flex"><button class="btn sm ${on(x) ? "pri" : ""}" data-act="apply-scene" data-id="${esc(x.name)}" title="${_t("overview.switch_to_this_scene")}">${esc(x.name)}</button><button class="btn sm" data-act="edit-scene" data-id="${esc(x.name)}" title="${_t("overview.edit")}" aria-label="${_t("overview.edit_2", { p0: esc(x.name) })}">⋯</button></span>`).join("")}
        <button class="btn sm" data-act="add-scene"><ha-icon icon="mdi:plus"></ha-icon>${_t("overview.new_scene")}</button></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin:8px 0 0">${_t("overview.a_scene_is_a_saved_combination")}</p></div>`;
  },

  _sceneModal(x, isNew) {
    const st = x.settings || {}, num = (k, l) => `<div class="f"><label>${l}</label><input type="number" id="sc-${k}" min="0" step="100" value="${st[k] ?? ""}" placeholder="${_t("overview.unchanged")}"></div>`;
    this._openModal(`<div class="overlay" data-close-bg><div class="modal" role="dialog" aria-label="${_t("overview.scene")}">
      <h2>${isNew ? _t("overview.new_scene") : _t("overview.edit_scene")}</h2>
      <div class="f"><label>${_t("overview.name")}</label><input type="text" id="sc-name" maxlength="40" value="${esc(x.name || "")}" placeholder="${_t("overview.e_g_ev_charging_night")}"></div>
      <label style="display:flex;gap:8px;align-items:center;margin:8px 0"><input type="checkbox" id="sc-backup" ${x.backup ? "checked" : ""}>${_t("overview.backup_mode_on")}</label>
      <label style="display:flex;gap:8px;align-items:center;margin:8px 0"><input type="checkbox" id="sc-away" ${x.away ? "checked" : ""}>${_t("overview.away_mode_on")}</label>
      <label style="display:flex;gap:8px;align-items:center;margin:8px 0"><input type="checkbox" id="sc-paused" ${x.paused ? "checked" : ""}>${_t("overview.pause_control_only_read_send_no")}</label>
      <h3>${_t("overview.limits_this_scene_sets_leave_empty")}</h3>
      <div class="two">${num("import_limit_w", _t("overview.house_import_limit_w"))}${num("export_limit_w", _t("overview.export_limit_w"))}</div>
      <div class="two">${num("total_charge_limit_w", _t("overview.max_total_charge_w"))}${num("total_discharge_limit_w", _t("overview.max_total_discharge_w"))}</div>
      <div class="f"><label>${_t("overview.scene_peak_shaving")}</label><select id="sc-peak_shaving">${[["", _t("overview.scene_unchanged")], ["1", _t("overview.scene_on")], ["0", _t("overview.scene_off")]].map(([v, l]) => `<option value="${v}" ${(st.peak_shaving == null ? "" : st.peak_shaving ? "1" : "0") === v ? "selected" : ""}>${l}</option>`).join("")}</select></div>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot">${isNew ? "<span></span>" : `<button class="btn danger" data-act="del-scene" data-id="${esc(x.name)}">${_t("overview.delete")}</button>`}
        <div class="r"><button class="btn" data-act="close">${_t("overview.cancel")}</button><button class="btn pri" data-act="save-scene" data-orig="${isNew ? "" : esc(x.name)}">${_t("overview.save")}</button></div></div>
    </div></div>`);
  },

  _collectScene() {
    const r = this.shadowRoot, v = (id) => r.getElementById(id).value, settings = {};
    for (const k of ["import_limit_w", "export_limit_w", "total_charge_limit_w", "total_discharge_limit_w"]) if (v("sc-" + k) !== "") settings[k] = +v("sc-" + k);
    if (v("sc-peak_shaving") !== "") settings.peak_shaving = v("sc-peak_shaving") === "1";
    return { name: v("sc-name").trim(), backup: r.getElementById("sc-backup").checked, away: r.getElementById("sc-away").checked, paused: r.getElementById("sc-paused").checked, settings };
  },

  _tile(l, v, sub, c, icon, ic, hk) {
    return `<div class="card tile"${hk ? this._histAttr(hk) : ""}><ha-icon icon="${icon}" style="color:${ic || c || U.INK.auto}"></ha-icon><div class="lbl">${l}</div><div class="val" ${c ? `style="color:${c}"` : ""}>${v}</div><div class="sub">${sub}</div></div>`;
  },

  _gridTile() {
    const grid = this._gridW();
    return this._tile(_t("overview.grid"), grid == null ? "–" : fmtW(Math.abs(grid)), grid == null ? ((this.live.grid_silent || []).length ? _t("overview.nothing_from_just_now", { p0: this.live.grid_silent.map(esc).join(", ") }) : _t("overview.no_grid_reading_settings_grid_meter")) : Math.abs(grid) < 20 ? _t("overview.balanced") : grid > 0 ? _t("overview.importing") : _t("overview.exporting"), grid == null ? "" : grid > 20 ? U.INK.err : grid < -20 ? U.INK.charge : "", "mdi:transmission-tower", "", "grid");
  },

  _priceTile() {
    return this.live.price_now != null ? this._tile(_t("overview.price_now"), `${U.fmtPrice(esc(this.live.currency || "£"), this.live.price_now)}<small>${_t("overview.kwh")}</small>`, this._dearSub(), this.live.dear && this.live.dear.now ? U.INK.err : "", "mdi:tag-outline", "", "price") : "";
  },

  // A home with a meter or panels but no battery yet: what is already read, over the button to add one (#982).
  _noBatteryTiles() {
    const lv = this.live, w = (v) => fmtW(Math.max(0, v)), out = [];
    if (this._gridW() != null) out.push(this._gridTile());
    if (lv.solar_ext_w != null) out.push(this._tile(_t("overview.solar_now"), w(lv.solar_ext_w), esc(lv.solar_ext_source || ""), "", "mdi:solar-power", "var(--hp-solar)"));
    if (lv.house_w != null) out.push(this._tile(_t("overview.house_now"), w(lv.house_w), "", "", "mdi:home"));
    const more = this._solarTile((...a) => this._tile(...a)) + this._priceTile();
    return out.length || more ? `<div class="grid g-tiles g-over" style="margin-bottom:16px">${out.join("")}${more}</div>` : "";
  },

  _overview() {
    const ds = this.data.devices;
    if (!ds.length) {
      return `${this._alertsBanner()}${this._noBatteryTiles()}<div class="card empty"><ha-icon icon="mdi:home-battery-outline"></ha-icon><h3>${_t("overview.no_batteries_yet")}</h3>
        ${_t("overview.add_your_first_battery_to_start")}
        <button class="btn pri" data-act="add-battery"><ha-icon icon="mdi:plus"></ha-icon>${_t("overview.add_battery")}</button></div>`;
    }
    // only the batteries giving a reading: one not answering is no reading, never an empty battery at 0 W (#536)
    let net = 0, stored = 0, cap = 0, online = 0, powered = 0, socs = 0;
    const rd = ds.map((d) => {
      const r = this._reading(d);
      if (r.power != null) { net += r.power; powered++; }
      if (r.soc != null) { stored += (r.soc / 100) * d.capacity_wh; cap += d.capacity_wh; socs++; }
      if (r.online) online++;
      return r;
    });
    const s = this.data.settings || {};
    const netTxt = Math.abs(net) < 20 ? _t("overview.idle") : net > 0 ? _t("overview.charging") : _t("overview.discharging");
    const tile = (...a) => this._tile(...a);
    const level = cap ? Math.round((stored / cap) * 100) : 0;
    const tiles = `<div class="grid g-tiles g-over">
      ${!powered ? tile(_t("overview.battery_flow"), "–", _t("overview.no_battery_reading"), "", "mdi:flash") : ""}${powered ? tile(_t("overview.battery_flow"), fmtW(Math.abs(net)), netTxt + (s.total_charge_limit_w && net > 0 ? ` · ${_t("overview.cap", { p0: fmtW(s.total_charge_limit_w) })}` : "") + (s.total_discharge_limit_w && net < 0 ? ` · ${_t("overview.cap", { p0: fmtW(s.total_discharge_limit_w) })}` : "") + (powered < ds.length ? ` · ${_t("overview.n_not_reading", { n: ds.length - powered })}` : ""), net > 20 ? U.INK.charge : net < -20 ? U.INK.discharge : "", "mdi:lightning-bolt", "", "flow") : ""}
      ${!socs ? tile(_t("overview.stored_energy"), "–", _t("overview.no_battery_reading"), "", "mdi:battery-unknown") : tile(_t("overview.stored_energy"), fmtKwh(stored), _t("overview.of", { level, p0: fmtKwh(cap) }) + (socs < ds.length ? ` · ${_t("overview.n_not_reading", { n: ds.length - socs })}` : ""), "", this._levelIcon(level), level < 20 ? U.INK.err : level < 50 ? U.INK.warn : U.INK.ok, "stored")}
      ${this._gridTile()}
      ${tile(_t("overview.batteries_online"), `${online} / ${ds.length}`, _t("overview.reading_directly_from_the_batteries"), "", "mdi:server", online < ds.length ? U.INK.warn : U.INK.ok)}
      ${this.live.savings ? tile(_t("overview.saved_today"), U.fmtMoney(esc(this.live.currency || "£"), this.live.savings.today), _t("overview.this_month_estimate", { p0: "", p1: U.fmtMoney(esc(this.live.currency || "£"), this.live.savings.month) }), Math.round((+this.live.savings.today || 0) * 100) >= 0 ? U.INK.charge : U.INK.err, "mdi:piggy-bank-outline", "", "savings") : ""}
      ${this._solarTile(tile)}
      ${this._priceTile()}
    </div>`;
    const cards = ds.map((d, i) => this._batCard(d, rd[i], i)).join("");
    return `${this._alertsBanner()}${this._setupCard(false)}${this._tariffBanner()}${this._hwReportBanner()}${this._homeBattery()}${this._readinessCard()}${tiles}
      <h2 style="margin:22px 0 10px;font-size:18px">${_t("overview.batteries")}</h2>
      <div class="grid g-cards">${cards}</div>
      ${this._scenesCard()}
      <div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:chart-areaspline"></ha-icon>${_t("overview.power_last", { p0: this._durLabel(this._flowMin()) })}<span class="durs">${this._durButtons()}</span></h2>${this._flowChart()}</div>
      <div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:battery-charging-60"></ha-icon>${_t("overview.charge_level_last", { p0: this._durLabel(this._socMin()) })}<span class="durs">${this._socDurButtons()}</span></h2>${this._socChart(ds, "soc")}</div>
      <div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:timeline-clock"></ha-icon>${_t("overview.today_s_plan")}</h2>${this._timeline()}</div>
      <div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:text-box-outline"></ha-icon>${_t("overview.activity")}</h2>${this._log()}</div>`;
  },

  // Today's solar forecast (Forecast.Solar, Solcast or Open-Meteo, found by themselves): shown only when one is set up.
  _solarTile(tile) {
    const sf = this.live.solar_forecast;
    if (!sf) return "";
    const k = (v) => `${(+v).toFixed(1)} kWh`;
    const sub = [sf.so_far_kwh != null ? _t("overview.so_far", { p0: k(sf.so_far_kwh) }) : null, sf.remaining_kwh != null ? _t("overview.still_to_come", { p0: k(sf.remaining_kwh) }) : null,
      sf.tomorrow_kwh != null ? _t("overview.tomorrow", { p0: k(sf.tomorrow_kwh) }) : null].filter(Boolean).join(" · ");
    const src = { forecast_solar: _t("overview.forecast_solar"), solcast_solar: _t("overview.solcast"), open_meteo_solar_forecast: _t("overview.open_meteo") }[sf.source] || _t("overview.your_solar_forecast");
    const pct = sf.use_pct != null && sf.use_pct !== 100 ? ` ${(sf.learnt || {}).pct != null ? _t("overview.of_its_figures_as_learnt", { p0: +sf.use_pct }) : _t("overview.of_its_figures_as_set_in", { p0: +sf.use_pct })}` : "";
    return tile(_t("overview.solar_forecast_today"), sf.today_kwh != null ? k(sf.today_kwh) : "–", esc(sub || src), "", "mdi:solar-power", U.INK.warn)
      .replace('<div class="card tile"', `<div class="card tile" title="${_t("overview.from_forecast_against_what_really_came", { p0: esc(src), p1: pct })}"${this._histSpec("solar") ? ' data-act="hist" data-k="solar" role="button" tabindex="0"' : ""}`);
  },

  // A battery drawn as full as the batteries are (names written out so each is a real icon).
  _levelIcon(pct) {
    const steps = ["mdi:battery-outline", "mdi:battery-10", "mdi:battery-20", "mdi:battery-30", "mdi:battery-40", "mdi:battery-50",
      "mdi:battery-60", "mdi:battery-70", "mdi:battery-80", "mdi:battery-90", "mdi:battery"];
    return steps[Math.max(0, Math.min(10, Math.round((pct || 0) / 10)))];
  },

  _ring(soc, size = 96) {
    const r = 40, c = 2 * Math.PI * r, v = soc == null ? 0 : Math.max(0, Math.min(100, soc));
    const col = soc == null ? "var(--divider-color)" : soc < 20 ? U.INK.err : soc < 50 ? U.INK.warn : U.INK.ok;
    return `<svg class="ring" width="${size}" height="${size}" viewBox="0 0 100 100" role="img" aria-label="${_t("overview.state_of_charge", { p0: soc == null ? _t("overview.unknown") : _t("overview.percent", { p0: Math.round(soc) }) })}">
      <circle cx="50" cy="50" r="${r}" fill="none" stroke="var(--divider-color)" stroke-width="10"/>
      <circle cx="50" cy="50" r="${r}" fill="none" stroke="${col}" stroke-width="10" stroke-linecap="round" stroke-dasharray="${(v / 100) * c} ${c}" transform="rotate(-90 50 50)"/>
      <text x="50" y="${soc == null ? 56 : 54}" text-anchor="middle" font-size="${soc == null ? 20 : 24}" font-weight="700">${soc == null ? "–" : Math.round(soc) + "%"}</text></svg>`;
  },

  // A small green socket icon while a battery's own outlet is switched on (#312: EcoFlow reports AC 1 / AC 2 / its AC socket).
  // An Anker Solarbank says what its backup port gives instead (#316): in use from 10 W.
  _socketTip(lv) {
    const on = (lv || {}).sockets_on || [], bw = (lv || {}).backup_w;
    const parts = on.length ? [_t("overview.its_own_socket_is_switched_on", { p0: on.join(", ") })] : [];
    if (bw != null && bw >= 10) parts.push(_t("overview.its_backup_port_is_in_use", { p0: fmtW(bw) }));
    return parts.join(" · ");
  },

  _socketIcon(lv) {
    const tip = this._socketTip(lv);
    if (!tip) return "";
    return `<ha-icon class="sock-on" icon="mdi:power-socket-uk" title="${esc(tip)}" aria-label="${esc(tip)}" style="--mdc-icon-size:16px;color:var(--hp-ok);vertical-align:-3px"></ha-icon>`;
  },

  _batCard(d, r, i) {
    const lv = r.lv || {};
    const p = r.power;
    const state = r.waiting ? _t("overview.waiting_for_readings") : !r.online ? _t("overview.offline") : p == null ? "–" : Math.abs(p) < 20 ? _t("overview.idle") : p > 0 ? _t("overview.charging") : _t("overview.discharging");
    const col = !r.online ? "var(--secondary-text-color)" : p > 20 ? U.INK.charge : p < -20 ? U.INK.discharge : "var(--secondary-text-color)";
    const mode = lv.mode && MODES[lv.mode];
    const want = lv.desired_mode && MODES[lv.desired_mode];
    const chips = [];
    const sent = d.control_enabled !== false && !this.data.paused;   // monitor only or paused: nothing is sent, so no "Target" (their own chips say why)
    if (want && sent) chips.push(`<span class="chip m" style="background:${want.color};color:${U.onFill(want.color)}" title="${esc(want.help)}">${_t("overview.target", { label: want.label, p0: lv.desired_power_w ? " " + fmtW(lv.desired_power_w) : "" })}</span>`);
    else if (r.online && !this.data.paused) chips.push(`<span class="chip">${_t("overview.device_s_own_control")}</span>`);
    if (r.stale || r.waiting) chips.push(this._linkChip(r));
    if (mode) chips.push(`<span class="chip"><span class="dot" style="background:${mode.color}"></span>${_t("overview.mode", { label: mode.label })}</span>`);
    const room = ((this.live.solar_room || {}).batteries || {})[d.device_id];
    if (room && room.ceiling < 100 && sent) chips.push(`<span class="chip" title="${_t("overview.overnight_charging_stops_here_so_the", { solar_kwh: room.solar_kwh })}">${_t("overview.room_for_solar_up_to", { ceiling: room.ceiling })}</span>`);
    if (lv.has_solar || (lv.pv_w || 0) > 0) chips.push(`<span class="chip" title="${_t("overview.solar_panels_attached_to_this_battery")}"><ha-icon icon="mdi:solar-power" style="--mdc-icon-size:14px"></ha-icon>${_t("overview.solar", { p0: lv.pv_w != null ? " " + fmtW(lv.pv_w) : "" })}</span>`);
    if ((this.live.forecast_reserve || {}).active && sent) chips.push(`<span class="chip" title="${_t("overview.a_dull_day_is_forecast_so")}">${_t("overview.reserve_dull_forecast", { pct: this.live.forecast_reserve.pct })}</span>`);
    if (lv.off_grid) chips.push(`<span class="chip warn" title="${_t("overview.the_battery_reports_the_grid_is")}"><ha-icon icon="mdi:transmission-tower-off" style="--mdc-icon-size:14px"></ha-icon>${_t("overview.grid_down")}</span>`);
    else if (lv.protected) chips.push(`<span class="chip warn"><ha-icon icon="mdi:shield-alert" style="--mdc-icon-size:14px"></ha-icon>${_t("overview.protection_active")}</span>`);
    if (lv.limits) chips.push(`<span class="chip" title="${_t("overview.the_battery_s_own_limits_set", { p0: lv.limits[0], p1: lv.limits[1], p2: lv.limits[3] ? _t("overview.backup_reserve", { p0: lv.limits[2] }) : "" })}">${_t("overview.battery_limits", { p0: lv.limits[1], p1: lv.limits[0] })}</span>`);
    if (lv.temp_c != null) chips.push(`<span class="chip" title="${_t("overview.battery_temperature")}">${lv.temp_c.toFixed(0)}°C</span>`);
    for (const al of lv.alarms || []) chips.push(`<span class="chip warn" title="${esc((lv.alarm_help || {})[al] || _t("overview.the_device_itself_reports_this"))}">${esc(al)}</span>`);   // (the help in plain words, #417)
    if (lv.reason && sent) chips.push(`<span class="chip" title="${_t("overview.why_homepower_is_doing_this")}">${esc(lv.reason)}</span>`);
    if (lv.override) chips.push(`<span class="chip m" style="background:#7c3aed;color:${U.onFill("#7c3aed")}">${_t("overview.manual_until", { label: (MODES[lv.override.mode] || {}).label, p0: new Date(lv.override.until).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" })) })}</span>`);
    if (d.control_enabled === false) chips.push(`<span class="chip warn" title="${_t("overview.homepower_reads_this_battery_but_never")}">${_t("overview.monitor_only")}</span>`);
    if (lv.guard_held && sent) chips.push(`<span class="chip" title="${_t("overview.held_by_the_soc_limit")}">${_t("overview.soc_limit_reached")}</span>`);
    if (lv.last_error) chips.push(`<span class="chip bad" title="${esc(lv.last_error)}">${_t("overview.last_write_failed")}</span>`);
    if (lv.awaiting_confirm) chips.push(`<button class="btn sm pri" data-act="confirm-first" data-id="${esc(d.device_id)}" title="${_t("overview.this_battery_s_control_has_not")}">${_t("overview.allow_first_command")}</button>`);
    if (lv.charge_verdict === "unreliable") chips.push(`<span class="chip bad" title="${_t("overview.several_charge_commands_had_no_effect")}">${_t("overview.charge_not_working")}</span>`);
    if ((lv.traces || []).length) chips.push(`<span class="chip" title="${esc(lv.traces.map((t) => _t("overview.peak_w", { p0: fmtDMT(t.at).replace("T", " "), mode: t.mode, p1: t.ok ? _t("overview.reacted_after") + t.reaction_s + " s" : _t("overview.no_effect"), peak_w: t.peak_w })).join("\n"))}">${_t("overview.command_results", { length: lv.traces.length })}</span>`);
    if (lv.why && !lv.last_error && d.control_enabled !== false && lv.online) chips.push(`<span class="chip warn" title="${esc(lv.why)}">${_t("overview.why_idle", { p0: esc(lv.why.length > 48 ? lv.why.slice(0, 46) + "…" : lv.why) })}</span>${U.helpLink("not-charging")}`);
    if (lv.measured_charge_w) chips.push(`<span class="chip" title="${_t("overview.the_charge_power_this_battery_has")}">${_t("overview.charges_at_measured", { p0: fmtW(lv.measured_charge_w) })}</span>`);
    if ((lv.setting_changes || []).length) chips.push(`<span class="chip" title="${esc(lv.setting_changes.map((c) => `${fmtDay(c.at)}  ${c.key}: ${c.from} → ${c.to}`).join("\n"))}">${_t("overview.settings_changed", { length: lv.setting_changes.length })}</span>`);
    if (this.data.settings.zero_import_device === d.device_id && sent) chips.push(`<span class="chip"><ha-icon icon="mdi:scale-balance" style="--mdc-icon-size:14px"></ha-icon>${_t("overview.zero_import")}</span>`);
    for (const sid of (sent && lv.active_schedules) || []) chips.push(`<span class="chip"><ha-icon icon="mdi:calendar-clock" style="--mdc-icon-size:14px"></ha-icon>${esc(sid)}</span>`);
    return `<div class="card"><div class="bat">${this._ring(r.soc)}
      <div class="info"><div class="nm" style="flex-wrap:nowrap"><span class="who"><span class="dot" style="background:${this._color(i)}"></span><span>${esc(d.name)}</span></span>${this._socketIcon(lv)}<button class="btn sm" style="margin-left:auto;padding:2px 6px" title="${_t("overview.all_settings_and_readings")}" aria-label="${_t("overview.battery_details")}" data-act="battery-details" data-id="${esc(d.device_id)}"><ha-icon icon="mdi:cog" style="--mdc-icon-size:16px"></ha-icon></button></div>
      <div class="pw" style="color:${col}">${state}${r.online && p != null && Math.abs(p) >= 20 ? " · " + fmtW(Math.abs(p)) : ""}</div>
      ${!r.online && (lv.last_read_ok || lv.offline_hint || lv.offline_reason) ? `<div class="sub" style="font-size:12px;color:var(--secondary-text-color);margin-top:4px">${lv.last_read_ok ? _t("overview.last_read") + esc(new Date(lv.last_read_ok).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" }))) + ". " : ""}${lv.offline_reason ? esc(lv.offline_reason.charAt(0).toUpperCase() + lv.offline_reason.slice(1)) + ". " : ""}${esc(lv.offline_hint || "")}</div>` : ""}
      <div class="sub" style="font-size:12px;color:var(--secondary-text-color)">${[r.soc != null ? _t("overview.kwh_of", { p0: fmtKwh((r.soc / 100) * d.capacity_wh), p1: fmtKwh(d.capacity_wh) }) : fmtKwh(d.capacity_wh),
        d.max_discharge_w > 0 ? _t("overview.max_in_out", { p0: fmtW(d.max_charge_w), p1: fmtW(d.max_discharge_w) }) : _t("overview.max_in", { p0: fmtW(d.max_charge_w) })].join(" · ")}</div>
      <div class="chips">${chips.join("")}</div></div></div>${this._spark(this._hist[d.device_id] || [], this._color(i))}
      <div style="display:flex;gap:8px;margin-top:10px"><button class="btn sm" data-act="override" data-id="${esc(d.device_id)}"><ha-icon icon="mdi:hand-back-right" style="--mdc-icon-size:16px"></ha-icon>${_t("overview.override")}</button>${lv.override ? `<button class="btn sm" data-act="clear-override" data-id="${esc(d.device_id)}">${_t("overview.clear_override")}</button>` : ""}</div></div>`;
  },

  _spark(h, color) {
    const pts = h.filter((x) => x.p != null);
    if (pts.length < 2) return `<div class="spark" style="font-size:12px;color:var(--secondary-text-color);display:flex;align-items:center">${_t("overview.collecting_live_data")}</div>`;
    return `<svg class="spark" viewBox="0 0 300 46" preserveAspectRatio="none" aria-hidden="true">${this._path(pts, 300, 46, color, true)}</svg>`;
  },

  };
};
