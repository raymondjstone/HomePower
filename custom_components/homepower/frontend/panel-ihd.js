/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   IHD: in-home displays and the smart-meter data behind them. Today a Hildebrand Glow account (the Bright app's login):
   each smart meter's usage, cost and export today from the DCC, its tariff, a Glow display's power and meter register,
   the meter points and whether each display is online. Its sensors are HomePower's (manager_ihd.py, sensor_ihd.py); the
   Hildebrand Glow (DCC) integration can be taken over, keeping its sensors' entity ids and history. */
export default (U) => {
  const { esc, fmtW, _t, fixedIpHint } = U;
  const INK = U.INK || {};
  const hint = (t) => `<span class="hint" style="font-size:12px;color:var(--secondary-text-color)">${t}</span>`;
  const num = (v, d) => v == null ? "–" : Number(v).toFixed(d);
  // money and prices in £ (the meters' own figures): below zero (Agile) the minus before the £, as everywhere else (#675)
  const gbp = (v, d) => v == null ? "–" : d === 2 ? U.fmtMoney("£", v) : U.fmtPrice("£", v, d);
  // a stamp on the home's clock (tz: the panel's _tzOpt(), Home Assistant's time zone), as every other time the panel shows
  const when = (iso, tz) => { if (!iso) return "–"; const d = new Date(iso); return isNaN(d) ? "–" : d.toLocaleString(U.loc(), { dateStyle: "short", timeStyle: "short", ...tz }); };
  return {
  // The IHD tab.
  _ihdView() {
    const v = this._ihd;
    const head = `<div class="bar-actions"><h2>${_t("ihd.in_home_displays")}</h2></div>`;
    if (!v) return head + `<div class="card empty"><h3>${_t("ihd.loading")}</h3></div>`;
    const take = v.glow_integration ? `<div class="card" style="margin-bottom:12px"><div class="nm"><ha-icon icon="mdi:swap-horizontal"></ha-icon> <b>${_t("ihd.the_hildebrand_glow_dcc_integration_is")}</b></div>
      <p>${_t("ihd.homepower_can_take_its_place_its")} ${_t("ihd.sensors_that_would_move")} <b>${v.glow_integration.entities}</b></p>
      <button class="btn pri" data-act="takeover-ihd"><ha-icon icon="mdi:swap-horizontal" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.take_over_from_the_glow_integration")}</button></div>` : "";
    const g = v.glow;
    const top = this._ihdHeadline(v);
    if (!g) {
      return head + take + top + this._tariffBandsCard() + `<div class="card empty"><ha-icon icon="mdi:home-analytics"></ha-icon><h3>${_t("ihd.no_in_home_display_yet")}</h3>
        <p>${_t("ihd.add_your_hildebrand_glow_account_the")}</p>
        <button class="btn pri" data-act="add-ihd"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.add_glow_account")}</button></div>` + this._hwView() + this._tbView() + this._geoView() + this._octoView() + this._n3View() + this._ihdMore();
    }
    const status = g.status === "ok" ? `<span class="chip" style="color:var(--hp-ok)">${_t("ihd.connected")}</span>`
      : g.status === "starting" ? `<span class="chip">${_t("ihd.reading_the_account")}</span>`
      : g.status === "auth_failed" ? `<span class="chip bad">${_t("ihd.login_refused_enter_it_again")}</span>`
      : `<span class="chip bad">${_t("ihd.could_not_read_the_account")}${g.error ? ": " + esc(g.error) : ""}</span>`;
    const acct = `<div class="card" style="margin-bottom:12px"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="mdi:home-analytics"></ha-icon><b>${_t("ihd.hildebrand_glow")}</b> ${status}</div>
      <div class="sub" style="font-size:13px;color:var(--secondary-text-color);margin-top:4px">${esc(g.username)} · ${g.mqtt ? `${_t("ihd.live_data_from_the_display_s")} (${g.mqtt_messages} ${_t("ihd.messages")})` : _t("ihd.live_data_from_hildebrand_s_servers")}</div>
      <div style="margin-top:12px;display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn sm" data-act="edit-ihd"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.edit")}</button>
        <button class="btn sm" data-act="catchup-ihd" title="${_t("ihd.ask_hildebrand_to_fetch_the_newest")}"><ha-icon icon="mdi:cloud-download" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.catch_up")}</button>
        <button class="btn sm" data-act="cache-ihd" title="${_t("ihd.make_hildebrand_drop_its_cached_data")}"><ha-icon icon="mdi:cached" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.clear_cache")}</button>
        <button class="btn sm danger" data-act="remove-ihd"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.remove")}</button></div></div>`;
    const meters = (g.meters || []).map((m) => {
      const chips = [`<span class="chip">${_t("ihd.today")} <b>${num(m.usage_kwh, 2)} kWh</b></span>`];
      if (m.has_cost) chips.push(`<span class="chip">${_t("ihd.cost_today")} <b>${gbp(m.cost, 2)}</b></span>`);
      if (m.has_export) chips.push(`<span class="chip">${_t("ihd.export_today")} <b>${num(m.export_kwh, 2)} kWh</b></span>`);
      if (m.power_w != null) chips.push(`<span class="chip">${_t("ihd.now")} <b>${fmtW(m.power_w)}</b></span>`);
      if (m.rate != null) chips.push(`<span class="chip">${_t("ihd.kwh", { p0: _t("ihd.rate"), p1: gbp(m.rate, 4) })}</span>`);
      if (m.standing != null) chips.push(`<span class="chip">${_t("ihd.day", { p0: _t("ihd.standing_charge"), p1: gbp(m.standing, 4) })}</span>`);
      const rows = [];
      if (m.tariff) rows.push(`<tr><th scope="row">${_t("ihd.tariff")}</th><td>${esc(m.tariff)}</td></tr>`);
      if (m.supplier) rows.push(`<tr><th scope="row">${_t("ihd.supplier")}</th><td>${esc(m.supplier)}</td></tr>`);
      if (m.register) rows.push(`<tr><th scope="row">${_t("ihd.meter_reading")}</th><td>${num(m.register.value, 3)} ${esc(m.register.unit || "")}</td></tr>`);
      rows.push(`<tr><th scope="row">${_t("ihd.newest_half_hour")}</th><td>${when(m.last_reading, this._tzOpt())}</td></tr>`);
      if (m.first_reading) rows.push(`<tr><th scope="row">${_t("ihd.data_held_since")}</th><td>${when(m.first_reading, this._tzOpt())}</td></tr>`);
      if (m.mqtt_at) rows.push(`<tr><th scope="row">${_t("ihd.display_last_sent")}</th><td>${when(m.mqtt_at, this._tzOpt())}</td></tr>`);
      if (g.mqtt && m.source === "api") rows.push(`<tr><th scope="row">${_t("ihd.figures_from")}</th><td style="color:${INK.warn || "inherit"}">${_t("ihd.feed_quiet_from_hildebrand")}</td></tr>`);
      return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center"><ha-icon icon="${m.supply === "gas" ? "mdi:meter-gas" : "mdi:meter-electric"}"></ha-icon><b>${esc(m.name)}</b>${m.available ? "" : ` <span class="chip warn">${_t("ihd.no_data_yet")}</span>`}</div>
        <div class="chips">${chips.join("")}</div><table class="kv" style="margin-top:8px;font-size:13px">${rows.join("")}</table></div>`;
    }).join("");
    const points = (g.meter_points || []).length ? `<div class="card" style="margin-top:12px"><h2>${_t("ihd.meter_points")}</h2><table class="kv" style="font-size:13px">${g.meter_points.map((p) =>
      `<tr><th scope="row">${esc(p.kind)}${p.meter ? " · " + esc(p.meter) : ""}</th><td>${p.verified ? _t("ihd.verified") : _t("ihd.not_verified")}${p.valid_until ? " · " + _t("ihd.data_may_be_read_until") + " " + when(p.valid_until, this._tzOpt()) : ""}</td></tr>`).join("")}</table>
      ${hint(_t("ihd.the_meter_point_numbers_are_on"))}</div>` : "";
    const displays = (g.displays || []).length ? `<div class="card" style="margin-top:12px"><h2>${_t("ihd.glow_displays")}</h2><table class="kv" style="font-size:13px">${g.displays.map((d) =>
      `<tr><th scope="row">${esc(d.name)}</th><td>${d.online == null ? "–" : d.online ? `<span style="color:var(--hp-ok)">${_t("ihd.online")}</span>` : `<span style="color:var(--hp-warn)">${_t("ihd.offline")}</span>`} · ${_t("ihd.last_seen")} ${when(d.last_seen, this._tzOpt())}</td></tr>`).join("")}</table></div>` : "";
    const none = g.status === "ok" && !(g.meters || []).length ? `<div class="card empty"><h3>${_t("ihd.no_smart_meters_on_this_account")}</h3>${_t("ihd.check_in_the_bright_app_that")}</div>` : "";
    return head + take + top + this._tariffBandsCard() + acct + none + `<div class="grid g-cards">${meters}</div>` + points + displays + this._hwView() + this._tbView() + this._geoView() + this._octoView() + this._n3View() + this._ihdMore();
  },

  // The tariff as the smart meter's price data shows it (#280): each rate level, its times and price, from the last week of the
  // price sensor's history (the Glow display's or the DCC's unit rate).
  _tariffBandsCard() {
    const b = this.live.tariff_bands, cur = esc(this.live.currency || "");
    if (!b) return "";
    const t = (iso, o) => (iso ? new Date(iso).toLocaleString(U.loc(), this._tzOpt(o)) : "–");
    const n = b.levels.length;
    const name = (i) => (n === 1 ? _t("ihd.single_rate") : i === 0 ? _t("ihd.cheap") : i === n - 1 ? _t("ihd.peak") : n === 3 ? _t("ihd.standard") : _t("ihd.mid_rate", { i }));
    const span = (w) => (w[0] === w[1] ? _t("ihd.all_day") : `${w[0]}–${w[1]}`);
    const rows = b.levels.map((lv, i) => `<tr><td><b>${name(i)}</b></td><td>${lv.windows.map(span).join(", ")}</td><td>${_t("ihd.kwh_2", { cur: "", p0: U.fmtPrice(cur, lv.price, 4) })}</td><td>${lv.hours} h</td>
      <td class="sub" style="color:var(--secondary-text-color)">${lv.last_began ? _t("ihd.last_began", { p0: t(lv.last_began, { weekday: "short", hour: "2-digit", minute: "2-digit" }) }) : ""}</td></tr>`).join("");
    const body = b.varies ? `<p>${_t("ihd.the_price_changes_through_the_day")}</p>`
      : `<div class="tblw"><table class="tbl"><tr><th>${_t("ihd.rate")}</th><th>${_t("ihd.times")}</th><th>${_t("ihd.price")}</th><th>${_t("ihd.a_day")}</th><th></th></tr>${rows}</table></div>`;
    const gaps = b.known_slots < 48 ? ` ${b.known_slots === 46 ? _t("ihd.hours_of_the_day_have_not_one") : _t("ihd.hours_of_the_day_have_not", { p0: (48 - b.known_slots) / 2 })}` : "";
    return `<div class="card" style="margin-bottom:12px"><div class="nm" style="display:flex;gap:8px;align-items:center"><ha-icon icon="mdi:cash-clock"></ha-icon><b>${_t("ihd.tariff")}</b></div>${body}
      ${hint(_t("ihd.from_the_price_history_of_over", { p0: esc(b.entity), p1: t(b.last_change, { weekday: "short", hour: "2-digit", minute: "2-digit" }), gaps }))}</div>`;
  },

  // The figures at a glance, from whatever is set up: power now, today's use and cost, export, gas, the rate.
  _ihdHeadline(v) {
    const g = (v.glow && v.glow.status === "ok" && v.glow.meters) || [];
    const elec = g.find((m) => m.supply !== "gas" && m.available) || null, gas = g.find((m) => m.supply === "gas" && m.available) || null;
    const hws = (v.homewizard || []).filter((m) => m.online && m.reading);
    const money = (x) => gbp(x, 2);
    const tile = (label, val, sub, icon, colour) => `<div class="card tile"><ha-icon icon="${icon}" style="color:${colour || INK.auto || "var(--primary-color)"}"></ha-icon>
      <div class="lbl">${label}</div><div class="val"${colour ? ` style="color:${colour}"` : ""}>${val}</div><div class="sub">${sub}</div></div>`;
    const tiles = [];
    // power now: a P1 meter (seconds old) first, else the Glow display's
    const hwPower = hws.find((m) => m.reading.power_w != null);
    const octos = ((v.octopus && v.octopus.meters) || []).filter((m) => m.reading);
    const octoPower = octos.find((m) => m.live && m.reading.power_w != null);
    const tbp = v.tibber && v.tibber.online && v.tibber.reading && v.tibber.reading.power_w != null ? v.tibber : null;
    const geoE = v.geo && v.geo.supplies && v.geo.supplies.electricity, geoP = v.geo && v.geo.online && geoE && geoE.power_w != null ? geoE : null;
    const pw = hwPower ? hwPower.reading.power_w : tbp ? tbp.reading.power_w : elec && elec.power_w != null ? elec.power_w : geoP ? geoP.power_w : octoPower ? octoPower.reading.power_w : null;
    if (pw != null) {
      const way = Math.abs(pw) < 20 ? _t("ihd.top_balanced") : pw > 0 ? _t("ihd.top_importing") : _t("ihd.top_exporting");
      tiles.push(tile(_t("ihd.top_power_now"), fmtW(Math.abs(pw)), `${way} · ${esc(hwPower ? hwPower.name : tbp ? _t("ihd.tb_title") : elec && elec.power_w != null ? elec.name : geoP ? _t("ihd.geo_title") : octoPower.name)}`,
        "mdi:transmission-tower", Math.abs(pw) < 20 ? "" : pw > 0 ? INK.err : INK.charge));
    }
    if (elec && elec.usage_kwh != null) {
      tiles.push(tile(_t("ihd.top_electricity_today"), `${num(elec.usage_kwh, 2)}<small> kWh</small>`,
        elec.has_cost && elec.cost != null ? _t("ihd.top_costing", { p0: money(elec.cost) }) : _t("ihd.top_so_far"), "mdi:flash"));
    }
    if (!(elec && elec.usage_kwh != null) && geoE && geoE.today_kwh != null) {
      tiles.push(tile(_t("ihd.top_electricity_today"), `${num(geoE.today_kwh, 2)}<small> kWh</small>`,
        geoE.cost_today != null ? _t("ihd.top_costing", { p0: money(geoE.cost_today) }) : _t("ihd.top_so_far"), "mdi:flash"));
    } else if (!(elec && elec.usage_kwh != null) && octos.length) {
      tiles.push(tile(_t("ihd.top_electricity_today"), `${num(octos[0].reading.today_kwh, 2)}<small> kWh</small>`, _t("ihd.top_so_far"), "mdi:flash"));
    }
    // each supply's cost from Glow, else from a geo display (#241)
    const geoG = v.geo && v.geo.supplies && v.geo.supplies.gas;
    const costs = [[elec, geoE, false], [gas, geoG, true]].map(([m, s, isGas]) => m && m.has_cost && m.cost != null ? { gas: isGas, cost: m.cost, geo: false }
      : s && s.cost_today != null ? { gas: isGas, cost: s.cost_today, geo: true } : null).filter((c) => c);
    if (costs.length) {
      const total = costs.reduce((a, c) => a + Number(c.cost), 0);
      const parts = costs.map((c) => `${c.gas ? _t("ihd.top_gas") : _t("ihd.top_electricity")} ${money(c.cost)}`).join(" · ");
      tiles.push(tile(_t("ihd.top_cost_today"), money(total), costs.length > 1 ? parts : costs[0].geo ? _t("ihd.top_so_far") : _t("ihd.top_so_far_as_hildebrand"), "mdi:cash", INK.warn));
    }
    if (gas && gas.usage_kwh != null) {
      tiles.push(tile(_t("ihd.top_gas_today"), `${num(gas.usage_kwh, 2)}<small> kWh</small>`,
        gas.has_cost && gas.cost != null ? _t("ihd.top_costing", { p0: money(gas.cost) }) : _t("ihd.top_so_far"), "mdi:fire", "var(--hp-gas)"));
    } else if (geoG && geoG.today_kwh != null) {
      tiles.push(tile(_t("ihd.top_gas_today"), `${num(geoG.today_kwh, 2)}<small> kWh</small>`,
        geoG.cost_today != null ? _t("ihd.top_costing", { p0: money(geoG.cost_today) }) : _t("ihd.top_so_far"), "mdi:fire", "var(--hp-gas)"));
    }
    if (elec && elec.has_export && elec.export_kwh != null) {
      tiles.push(tile(_t("ihd.top_exported_today"), `${num(elec.export_kwh, 2)}<small> kWh</small>`, _t("ihd.top_to_the_grid"), "mdi:transmission-tower-export", INK.charge));
    }
    if (elec && elec.rate != null) {
      tiles.push(tile(_t("ihd.top_unit_rate"), _t("ihd.top_rate_value", { p0: gbp(elec.rate, 3) }),
        elec.standing != null ? _t("ihd.top_standing", { p0: gbp(elec.standing, 2) }) : esc(elec.tariff || ""), "mdi:tag-outline"));
    } else if (geoE && geoE.rate != null) {
      tiles.push(tile(_t("ihd.top_unit_rate"), _t("ihd.top_rate_value", { p0: gbp(geoE.rate, 3) }), _t("ihd.geo_title"), "mdi:tag-outline"));
    }
    const hwGas = hws.find((m) => m.reading.gas_m3 != null);
    if (hwGas && !gas) {
      tiles.push(tile(_t("ihd.top_gas_meter"), `${num(hwGas.reading.gas_m3, 1)}<small> m³</small>`, esc(hwGas.name), "mdi:meter-gas", "var(--hp-gas)"));
    }
    return tiles.length ? `<div class="grid g-tiles g-over" style="margin-bottom:16px">${tiles.join("")}</div>` : "";
  },

  // HomeWizard Wi-Fi P1 meters: read on the home network.
  _hwView() {
    const list = (this._ihd && this._ihd.homewizard) || [];
    const cards = list.map((m) => {
      const r = m.reading || {};
      const status = m.auth_failed ? `<span class="chip bad">${_t("ihd.hw_pair_again")}</span>`
        : m.online ? `<span class="chip" style="color:var(--hp-ok)">${_t("ihd.connected")}</span>`
        : `<span class="chip bad">${m.error ? esc(m.error) : _t("ihd.hw_waiting")}</span>`;
      const chips = [];
      if (r.power_w != null) chips.push(`<span class="chip">${_t("ihd.now")} <b>${fmtW(r.power_w)}</b></span>`);
      if (r.import_kwh != null) chips.push(`<span class="chip">${_t("ihd.hw_imported")} <b>${num(r.import_kwh, 1)} kWh</b></span>`);
      if (r.export_kwh != null) chips.push(`<span class="chip">${_t("ihd.hw_exported")} <b>${num(r.export_kwh, 1)} kWh</b></span>`);
      if (r.gas_m3 != null) chips.push(`<span class="chip">${_t("ihd.hw_gas")} <b>${num(r.gas_m3, 3)} m³</b></span>`);
      const phases = Object.entries(r.phases_w || {});
      const rows = [`<tr><th scope="row">${_t("ihd.hw_address")}</th><td>${esc(m.host)} · ${m.api === "v2" ? _t("ihd.hw_api_v2") : _t("ihd.hw_api_v1")}</td></tr>`];
      if (phases.length > 1) rows.push(`<tr><th scope="row">${_t("ihd.hw_phases")}</th><td>${phases.map(([n, w]) => `L${esc(n)} ${fmtW(w)}`).join(" · ")}</td></tr>`);
      if (r.tariff != null) rows.push(`<tr><th scope="row">${_t("ihd.tariff")}</th><td>${esc(r.tariff)}</td></tr>`);
      if (r.meter_model) rows.push(`<tr><th scope="row">${_t("ihd.hw_smart_meter")}</th><td>${esc(r.meter_model)}</td></tr>`);
      return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="mdi:meter-electric"></ha-icon><b>${esc(m.name)}</b> ${status}</div>
        <div class="chips">${chips.join("")}</div><table class="kv" style="margin-top:8px;font-size:13px">${rows.join("")}</table>
        <div style="margin-top:12px;display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn sm" data-act="edit-hw" data-id="${esc(m.id)}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.edit")}</button>
          <button class="btn sm danger" data-act="remove-hw" data-id="${esc(m.id)}"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.remove")}</button></div></div>`;
    }).join("");
    return `<div class="card" style="margin-top:12px"><div class="nm" style="display:flex;gap:8px;align-items:center"><ha-icon icon="mdi:meter-electric-outline"></ha-icon><b>${_t("ihd.hw_title")}</b></div>
      <p>${_t("ihd.hw_intro")}</p>
      <button class="btn sm" data-act="add-hw"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.hw_add")}</button></div>`
      + (cards ? `<div class="grid g-cards" style="margin-top:12px">${cards}</div>` : "");
  },

  _hwModal(id) {
    const m = ((this._ihd && this._ihd.homewizard) || []).find((x) => x.id === id) || null;
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("ihd.hw_title")}">
      <h2>${m ? _t("ihd.hw_edit") : _t("ihd.hw_add")}</h2>
      <p class="lead">${_t("ihd.hw_form_lead")}</p>
      <div class="f"><label for="hw-host">${_t("ihd.hw_address")}</label><input type="text" id="hw-host" maxlength="255" value="${esc((m && m.host) || "")}" placeholder="192.168.1.50"></div>
      <div class="f"><label for="hw-name">${_t("ihd.hw_name")}</label><input type="text" id="hw-name" maxlength="60" value="${esc((m && m.name) || "")}" placeholder="${_t("ihd.hw_p1_meter")}"></div>
      ${hint(_t("ihd.hw_v1_or_v2"))}
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="close">${_t("ihd.cancel")}</button>
        ${m ? "" : `<button class="btn" data-act="pair-hw">${_t("ihd.hw_pair")}</button>`}
        <button class="btn pri" data-act="save-hw" data-id="${esc((m && m.id) || "")}">${_t("ihd.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
  },

  // Tibber Pulse: its bridge, read on the home network.
  _tbView() {
    const p = (this._ihd && this._ihd.tibber) || null;
    let card = "";
    if (p) {
      const r = p.reading || {};
      const status = p.auth_failed ? `<span class="chip bad">${_t("ihd.tb_refused")}</span>`
        : p.online ? `<span class="chip" style="color:var(--hp-ok)">${_t("ihd.connected")}</span>`
        : `<span class="chip bad">${p.error ? esc(p.error) : _t("ihd.hw_waiting")}</span>`;
      const chips = [];
      if (r.power_w != null && p.online) chips.push(`<span class="chip">${_t("ihd.now")} <b>${fmtW(r.power_w)}</b></span>`);
      if (r.import_kwh != null) chips.push(`<span class="chip">${_t("ihd.hw_imported")} <b>${num(r.import_kwh, 1)} kWh</b></span>`);
      if (r.export_kwh != null) chips.push(`<span class="chip">${_t("ihd.hw_exported")} <b>${num(r.export_kwh, 1)} kWh</b></span>`);
      const phases = Object.entries(r.phases_w || {});
      const rows = [`<tr><th scope="row">${_t("ihd.tb_bridge")}</th><td>${esc(p.host)} · ${_t("ihd.tb_node", { p0: p.node })}</td></tr>`];
      if (phases.length > 1) rows.push(`<tr><th scope="row">${_t("ihd.hw_phases")}</th><td>${phases.map(([n, w]) => `L${esc(n)} ${fmtW(w)}`).join(" · ")}</td></tr>`);
      card = `<div class="grid g-cards" style="margin-top:12px"><div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="mdi:meter-electric"></ha-icon><b>${_t("ihd.tb_title")}</b> ${status}</div>
        <div class="chips">${chips.join("")}</div><table class="kv" style="margin-top:8px;font-size:13px">${rows.join("")}</table></div></div>`;
    }
    return `<div class="card" style="margin-top:12px"><div class="nm" style="display:flex;gap:8px;align-items:center"><ha-icon icon="mdi:access-point-network"></ha-icon><b>${_t("ihd.tb_title")}</b></div>
      <p>${_t("ihd.tb_intro")}</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">${p
        ? `<button class="btn sm" data-act="edit-tb"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.edit")}</button>
           <button class="btn sm danger" data-act="remove-tb"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.remove")}</button>`
        : `<button class="btn sm" data-act="add-tb"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.tb_add")}</button>`}</div></div>` + card;
  },

  _tbModal() {
    const p = (this._ihd && this._ihd.tibber) || null;
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("ihd.tb_title")}">
      <h2>${p ? _t("ihd.tb_edit") : _t("ihd.tb_add")}</h2>
      <p class="lead">${_t("ihd.tb_form_lead")}</p>
      <div class="f"><label for="tb-host">${_t("ihd.tb_address")}</label><input type="text" id="tb-host" maxlength="255" value="${esc((p && p.host) || "")}" placeholder="tibber-bridge">${fixedIpHint()}</div>
      <div class="f"><label for="tb-pass">${_t("ihd.tb_password")}</label><input type="password" id="tb-pass" maxlength="20" autocomplete="new-password" data-lpignore="true" data-1p-ignore placeholder="${p ? _t("ihd.unchanged") : _t("ihd.tb_password_example")}"></div>
      <div class="f"><label for="tb-node">${_t("ihd.tb_node_label")}</label><input type="number" id="tb-node" min="1" max="25" value="${(p && p.node) || 1}"></div>
      ${hint(_t("ihd.tb_web_server_hint"))}
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="close">${_t("ihd.cancel")}</button>
        <button class="btn pri" data-act="save-tb">${_t("ihd.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
  },

  // geo: a Trio or SeeZero display, read through geo's cloud.
  _geoView() {
    const g = (this._ihd && this._ihd.geo) || null;
    const state = !g ? "" : g.auth_failed ? `<span class="chip bad">${_t("ihd.geo_refused")}</span>`
      : g.online ? `<span class="chip" style="color:var(--hp-ok)">${_t("ihd.connected")}</span>`
      : `<span class="chip bad">${g.error ? esc(g.error) : _t("ihd.hw_waiting")}</span>`;
    const cards = Object.entries((g && g.supplies) || {}).map(([sup, s]) => {
      const chips = [];
      if (s.power_w != null && g.online) chips.push(`<span class="chip">${_t("ihd.now")} <b>${fmtW(s.power_w)}</b></span>`);
      if (s.today_kwh != null) chips.push(`<span class="chip">${_t("ihd.today")} <b>${num(s.today_kwh, 2)} kWh</b></span>`);
      if (s.cost_today != null) chips.push(`<span class="chip">${_t("ihd.cost_today")} <b>${gbp(s.cost_today, 2)}</b></span>`);
      if (s.rate != null) chips.push(`<span class="chip">${_t("ihd.kwh", { p0: _t("ihd.rate"), p1: gbp(s.rate, 4) })}</span>`);
      if (s.register != null) chips.push(`<span class="chip">${_t("ihd.meter_reading")} <b>${num(s.register, 3)} ${sup === "gas" ? _t("ihd.unit_m3") : _t("ihd.unit_kwh")}</b></span>`);
      return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center"><ha-icon icon="${sup === "gas" ? "mdi:fire" : "mdi:flash"}"></ha-icon><b>${sup === "gas" ? _t("ihd.top_gas_meter") : _t("ihd.n3_electricity")}</b></div>
        <div class="chips">${chips.join("")}</div></div>`;
    }).join("");
    return `<div class="card" style="margin-top:12px"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="mdi:home-lightning-bolt-outline"></ha-icon><b>${_t("ihd.geo_title")}</b>${g && g.system ? ` <span class="sub">${esc(g.system)}</span>` : ""} ${state}</div>
      <p>${_t("ihd.geo_intro")}</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">${g
        ? `<button class="btn sm" data-act="edit-geo"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.edit")}</button>
           <button class="btn sm danger" data-act="remove-geo"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.remove")}</button>`
        : `<button class="btn sm" data-act="add-geo"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.geo_add")}</button>`}</div></div>`
      + (cards ? `<div class="grid g-cards" style="margin-top:12px">${cards}</div>` : "");
  },

  _geoModal() {
    const g = (this._ihd && this._ihd.geo) || null;
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("ihd.geo_title")}">
      <h2>${g ? _t("ihd.geo_edit") : _t("ihd.geo_add")}</h2>
      <p class="lead">${_t("ihd.geo_form_lead")}</p>
      <div class="f"><label for="geo-user">${_t("ihd.email_address")}</label><input type="email" id="geo-user" autocomplete="off" data-lpignore="true" data-1p-ignore value="${esc((g && g.username) || "")}"></div>
      <div class="f"><label for="geo-pass">${_t("ihd.password")}</label><input type="password" id="geo-pass" autocomplete="new-password" data-lpignore="true" data-1p-ignore placeholder="${g ? _t("ihd.unchanged") : ""}"></div>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="close">${_t("ihd.cancel")}</button>
        <button class="btn pri" data-act="save-geo">${_t("ihd.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
  },

  // Octopus Home Mini: its readings through Octopus's API.
  _octoView() {
    const o = (this._ihd && this._ihd.octopus) || null;
    const head = `<div class="card" style="margin-top:12px"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="mdi:octagon-outline"></ha-icon><b>${_t("ihd.octo_title")}</b>${o ? ` <span class="sub">${esc(o.account)}</span>` : ""}
      ${o ? (o.auth_failed ? `<span class="chip bad">${_t("ihd.octo_key_refused")}</span>` : o.error ? `<span class="chip bad">${esc(o.error)}</span>` : "") : ""}</div>
      <p>${_t("ihd.octo_intro")}</p>${o && o.gas_meters ? `<p class="sub">${_t("ihd.octo_gas_not_read")}</p>` : ""}
      <div style="display:flex;gap:8px;flex-wrap:wrap">${o
        ? `<button class="btn sm" data-act="edit-octo"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.edit")}</button>
           <button class="btn sm danger" data-act="remove-octo"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.remove")}</button>`
        : `<button class="btn sm" data-act="add-octo"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.octo_add")}</button>`}</div></div>`;
    const cards = ((o && o.meters) || []).map((m) => {
      const r = m.reading;
      const status = !r ? `<span class="chip bad">${_t("ihd.octo_no_readings")}</span>`
        : m.live ? `<span class="chip" style="color:var(--hp-ok)">${_t("ihd.connected")}</span>` : `<span class="chip bad">${_t("ihd.octo_not_sending")}</span>`;
      const chips = [];
      if (r && r.power_w != null && m.live) chips.push(`<span class="chip">${_t("ihd.now")} <b>${fmtW(r.power_w)}</b></span>`);
      if (r) chips.push(`<span class="chip">${_t("ihd.today")} <b>${num(r.today_kwh, 2)} kWh</b></span>`);
      if (r && r.import_kwh != null) chips.push(`<span class="chip">${_t("ihd.hw_imported")} <b>${num(r.import_kwh, 1)} kWh</b></span>`);
      if (r && r.export_kwh != null) chips.push(`<span class="chip">${_t("ihd.hw_exported")} <b>${num(r.export_kwh, 1)} kWh</b></span>`);
      const rows = r && r.read_at ? `<tr><th scope="row">${_t("ihd.octo_newest")}</th><td>${when(r.read_at, this._tzOpt())}</td></tr>` : "";
      return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="mdi:meter-electric"></ha-icon><b>${esc(m.name)}</b> ${status}</div>
        <div class="chips">${chips.join("")}</div>${rows ? `<table class="kv" style="margin-top:8px;font-size:13px">${rows}</table>` : ""}</div>`;
    }).join("");
    return head + (cards ? `<div class="grid g-cards" style="margin-top:12px">${cards}</div>` : "");
  },

  _octoModal() {
    const o = (this._ihd && this._ihd.octopus) || null;
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("ihd.octo_title")}">
      <h2>${o ? _t("ihd.octo_edit") : _t("ihd.octo_add")}</h2>
      <p class="lead">${_t("ihd.octo_form_lead")}</p>
      <div class="f"><label for="octo-acc">${_t("ihd.octo_account")}</label><input type="text" id="octo-acc" maxlength="20" value="${esc((o && o.account) || "")}" placeholder="${_t("ihd.octo_account_example")}"></div>
      <div class="f"><label for="octo-key">${_t("ihd.octo_key")}</label><input type="password" id="octo-key" maxlength="80" autocomplete="new-password" data-lpignore="true" data-1p-ignore placeholder="${o ? _t("ihd.unchanged") : "sk_live_…"}"></div>
      ${hint(_t("ihd.octo_key_hint"))}
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="close">${_t("ihd.cancel")}</button>
        <button class="btn pri" data-act="save-octo">${_t("ihd.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
  },

  // n3rgy: the home's DCC half hours (historic: hours behind), keyed by the display's MAC address.
  _n3View() {
    const n = (this._ihd && this._ihd.n3rgy) || null;
    const state = !n ? "" : n.auth_failed ? `<span class="chip bad">${_t("ihd.n3_refused")}</span>`
      : n.error ? `<span class="chip bad">${esc(n.error)}</span>` : !n.read ? `<span class="chip">${_t("ihd.n3_reading")}</span>` : "";
    const fuels = Object.entries((n && n.fuels) || {}).map(([fuel, r]) => {
      const u = r ? esc(r.unit) : "";
      const chips = !r ? `<span class="chip bad">${_t("ihd.n3_no_data")}</span>` : [
        `<span class="chip">${_t("ihd.today")} <b>${r.today == null ? "–" : `${num(r.today, 2)} ${u}`}</b></span>`,
        `<span class="chip">${_t("ihd.n3_yesterday")} <b>${r.yesterday != null ? `${num(r.yesterday, 2)} ${u}` : r.yesterday_so_far != null ? _t("ihd.n3_incomplete", { p0: `${num(r.yesterday_so_far, 2)} ${u}` }) : "–"}</b></span>`,
        r.newest_at ? `<span class="chip">${_t("ihd.n3_newest")} <b>${when(r.newest_at, this._tzOpt())}</b></span>` : ""].join("");
      return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center"><ha-icon icon="${fuel === "gas" ? "mdi:fire" : "mdi:flash"}"></ha-icon><b>${fuel === "gas" ? _t("ihd.top_gas_meter") : _t("ihd.n3_electricity")}</b></div>
        <div class="chips">${chips}</div></div>`;
    }).join("");
    return `<div class="card" style="margin-top:12px"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="mdi:database-clock-outline"></ha-icon><b>${_t("ihd.n3_title")}</b> ${state}</div>
      <p>${_t("ihd.n3_intro")}</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">${n
        ? `<button class="btn sm" data-act="edit-n3"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.edit")}</button>
           <button class="btn sm danger" data-act="remove-n3"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.remove")}</button>`
        : `<button class="btn sm" data-act="add-n3"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.n3_add")}</button>`}</div></div>`
      + (fuels ? `<div class="grid g-cards" style="margin-top:12px">${fuels}</div>` : "");
  },

  _n3Modal() {
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("ihd.n3_title")}">
      <h2>${_t("ihd.n3_title")}</h2>
      <p class="lead">${_t("ihd.n3_form_lead")}</p>
      <div class="f"><label for="n3-mac">${_t("ihd.n3_mac")}</label><input type="text" id="n3-mac" maxlength="40" autocomplete="off" placeholder="${_t("ihd.n3_mac_example")}"></div>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="close">${_t("ihd.cancel")}</button>
        <button class="btn pri" data-act="save-n3">${_t("ihd.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
  },

  // Chameleon displays (no way in to the display itself: its meter read another way, #212), and what else is supported.
  _ihdMore() {
    const v = this._ihd || {};
    const used = [v.glow ? _t("ihd.cham_via_bright") : "", v.n3rgy ? _t("ihd.cham_via_n3rgy") : ""].filter((x) => x);
    const btns = [v.glow ? "" : `<button class="btn sm" data-act="add-ihd"><ha-icon icon="mdi:cellphone-link" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.cham_bright")}</button>`,
      v.n3rgy ? "" : `<button class="btn sm" data-act="add-n3"><ha-icon icon="mdi:database-clock-outline" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.cham_n3rgy")}</button>`].join("");
    return `<div class="card" style="margin-top:12px"><div class="nm" style="display:flex;gap:8px;align-items:center"><ha-icon icon="mdi:tablet-dashboard"></ha-icon><b>${_t("ihd.cham_title")}</b></div>
      <p>${_t("ihd.cham_intro")}</p>${used.length ? `<p class="sub">${_t("ihd.cham_in_use", { p0: used.join(" · ") })}</p>` : ""}
      ${btns ? `<div style="display:flex;gap:8px;flex-wrap:wrap">${btns}</div>` : ""}</div>
      <div class="card" style="margin-top:12px"><h2>${_t("ihd.other_in_home_displays")}</h2>
      <p>${_t("ihd.only_glow_and_homewizard_so_far")}</p></div>`;
  },

  _ihdModal() {
    const g = (this._ihd && this._ihd.glow) || null;
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("ihd.glow_account")}">
      <h2>${g ? _t("ihd.edit_glow_account") : _t("ihd.add_glow_account")}</h2>
      <p class="lead">${_t("ihd.the_email_address_and_password_you")}</p>
      <div class="f"><label for="ihd-user">${_t("ihd.email_address")}</label><input type="email" id="ihd-user" autocomplete="off" data-lpignore="true" data-1p-ignore value="${esc((g && g.username) || "")}"></div>
      <div class="f"><label for="ihd-pass">${_t("ihd.password")}</label><input type="password" id="ihd-pass" autocomplete="new-password" data-lpignore="true" data-1p-ignore placeholder="${g ? _t("ihd.unchanged") : ""}"></div>
      <label style="display:flex;gap:6px;align-items:center;margin:10px 0 4px"><input type="checkbox" id="ihd-mqtt" ${g && g.mqtt ? "checked" : ""}>${_t("ihd.use_the_display_s_mqtt_feed")}</label>
      ${hint(_t("ihd.a_glow_display_can_publish_to"))}
      <div class="f" style="margin-top:10px"><label for="ihd-prefix">${_t("ihd.mqtt_topic_prefix_optional")}</label><input type="text" id="ihd-prefix" maxlength="64" value="${esc((g && g.prefix) || "")}" placeholder="glow"></div>
      ${hint(_t("ihd.leave_empty_to_accept_the_display"))}
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="close">${_t("ihd.cancel")}</button><button class="btn pri" data-act="save-ihd">${_t("ihd.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
  },

  // Clicks in the IHD tab and its form; true when the action was one of these.
  async _ihdAct(act, t) {
    const r = this.shadowRoot;
    switch (act) {
      case "add-ihd": case "edit-ihd": this._ihdModal(); return true;
      case "add-hw": case "edit-hw": this._hwModal(act === "edit-hw" ? t.dataset.id : null); return true;
      case "save-hw": case "pair-hw": {
        const host = ((r.getElementById("hw-host") || {}).value || "").trim(), name = ((r.getElementById("hw-name") || {}).value || "").trim();
        if (!host) { this._err(_t("ihd.hw_enter_the_address")); return true; }
        const pair = act === "pair-hw";
        if (pair) this._err(_t("ihd.hw_press_the_button"));
        t.disabled = true;
        const res = await this._call({ type: pair ? "homepower/ihd/homewizard/pair" : "homepower/ihd/homewizard/save", host, name, ...(pair ? {} : { meter_id: t.dataset.id || "" }) }, null, true);
        t.disabled = false;
        if (!res) return true;
        this._ihd = res; this._formDone(t); return true;
      }
      case "add-octo": case "edit-octo": this._octoModal(); return true;
      case "add-n3": case "edit-n3": this._n3Modal(); return true;
      case "add-tb": case "edit-tb": this._tbModal(); return true;
      case "add-geo": case "edit-geo": this._geoModal(); return true;
      case "save-geo": {
        const username = ((r.getElementById("geo-user") || {}).value || "").trim(), password = (r.getElementById("geo-pass") || {}).value || "";
        if (!username) { this._err(_t("ihd.geo_enter_login")); return true; }
        t.disabled = true;
        const res = await this._call({ type: "homepower/ihd/geo/save", username, password }, null, true);
        t.disabled = false;
        if (!res) return true;
        this._ihd = res; this._formDone(t); return true;
      }
      case "remove-geo":
        if (!confirm(_t("ihd.geo_remove_confirm"))) return true;
        { const res = await this._call({ type: "homepower/ihd/geo/remove" }, (m) => alert(m), true); if (res) { this._ihd = res; this._render(); } }
        return true;
      case "save-tb": {
        const host = ((r.getElementById("tb-host") || {}).value || "").trim(), password = ((r.getElementById("tb-pass") || {}).value || "").trim();
        const node = Math.min(25, Math.max(1, parseInt((r.getElementById("tb-node") || {}).value, 10) || 1));
        if (!host) { this._err(_t("ihd.tb_enter_address")); return true; }
        t.disabled = true;
        const res = await this._call({ type: "homepower/ihd/tibber/save", host, password, node }, null, true);
        t.disabled = false;
        if (!res) return true;
        this._ihd = res; this._formDone(t); return true;
      }
      case "remove-tb":
        if (!confirm(_t("ihd.tb_remove_confirm"))) return true;
        { const res = await this._call({ type: "homepower/ihd/tibber/remove" }, (m) => alert(m), true); if (res) { this._ihd = res; this._render(); } }
        return true;
      case "save-n3": {
        const mac = ((r.getElementById("n3-mac") || {}).value || "").trim();
        if (!mac) { this._err(_t("ihd.n3_enter_mac")); return true; }
        t.disabled = true;
        const res = await this._call({ type: "homepower/ihd/n3rgy/save", mac }, null, true);
        t.disabled = false;
        if (!res) return true;
        this._ihd = res; this._formDone(t); return true;
      }
      case "remove-n3":
        if (!confirm(_t("ihd.n3_remove_confirm"))) return true;
        { const res = await this._call({ type: "homepower/ihd/n3rgy/remove" }, (m) => alert(m), true); if (res) { this._ihd = res; this._render(); } }
        return true;
      case "save-octo": {
        const account = ((r.getElementById("octo-acc") || {}).value || "").trim(), key = ((r.getElementById("octo-key") || {}).value || "").trim();
        if (!account) { this._err(_t("ihd.octo_enter_account")); return true; }
        t.disabled = true;
        const res = await this._call({ type: "homepower/ihd/octopus/save", account, key }, null, true);
        t.disabled = false;
        if (!res) return true;
        this._ihd = res; this._formDone(t); return true;
      }
      case "remove-octo":
        if (!confirm(_t("ihd.octo_remove_confirm"))) return true;
        { const res = await this._call({ type: "homepower/ihd/octopus/remove" }, (m) => alert(m), true); if (res) { this._ihd = res; this._render(); } }
        return true;
      case "remove-hw":
        if (!confirm(_t("ihd.hw_remove_confirm"))) return true;
        { const res = await this._call({ type: "homepower/ihd/homewizard/remove", meter_id: t.dataset.id }, (m) => alert(m), true); if (res) { this._ihd = res; this._render(); } }
        return true;
      case "save-ihd": {
        const v = (id) => ((r.getElementById(id) || {}).value || "").trim();
        if (!v("ihd-user")) { this._err(_t("ihd.enter_the_email_address_of_your")); return true; }
        t.disabled = true;
        const res = await this._call({ type: "homepower/ihd/glow/save", username: v("ihd-user"), password: (r.getElementById("ihd-pass") || {}).value || "",
          mqtt: !!(r.getElementById("ihd-mqtt") || {}).checked, prefix: v("ihd-prefix") }, null, true);
        t.disabled = false;
        if (!res) return true;
        this._ihd = res; this._formDone(t); return true;
      }
      case "remove-ihd":
        if (!confirm(_t("ihd.remove_the_glow_account_from_homepower"))) return true;
        { const res = await this._call({ type: "homepower/ihd/glow/remove" }, (m) => alert(m), true); if (res) { this._ihd = res; this._render(); } }
        return true;
      case "catchup-ihd": case "cache-ihd": {
        t.disabled = true;
        const res = await this._call({ type: "homepower/ihd/glow/action", action: act === "catchup-ihd" ? "catchup" : "clear_cache" }, (m) => alert(m), true);
        t.disabled = false;
        if (res && res.failed) alert(_t("ihd.hildebrand_could_not_do_it_for", { failed: res.failed }));
        await this._tabLoad(); return true;
      }
      case "takeover-ihd": {
        if (!confirm(_t("ihd.take_over_from_the_hildebrand_glow"))) return true;
        t.disabled = true;
        const res = await this._call({ type: "homepower/ihd/glow/takeover" }, (m) => alert(m), true);
        t.disabled = false;
        if (!res) return true;
        alert(res.moved === 1 ? _t("ihd.done_sensors_moved_homepower_is_restarting_one") : _t("ihd.done_sensors_moved_homepower_is_restarting", { moved: res.moved }));
        await this._tabLoad(); return true;         // (the offer is gone: the integration is off)
      }
    }
    return false;
  },
  };
};
