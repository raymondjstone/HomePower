/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   IHD: in-home displays and the smart-meter data behind them. Today a Hildebrand Glow account (the Bright app's login):
   each smart meter's usage, cost and export today from the DCC, its tariff, a Glow display's power and meter register,
   the meter points and whether each display is online. Its sensors are HomePower's (manager_ihd.py, sensor_ihd.py); the
   Hildebrand Glow (DCC) integration can be taken over, keeping its sensors' entity ids and history. */
export default (U) => {
  const { esc, fmtW, _t } = U;
  const INK = U.INK || {};
  const hint = (t) => `<span class="hint" style="font-size:12px;color:var(--secondary-text-color)">${t}</span>`;
  const num = (v, d) => v == null ? "–" : Number(v).toFixed(d);
  const when = (iso) => { if (!iso) return "–"; const d = new Date(iso); return isNaN(d) ? "–" : d.toLocaleString([], { dateStyle: "short", timeStyle: "short" }); };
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
      return head + take + top + `<div class="card empty"><ha-icon icon="mdi:home-analytics"></ha-icon><h3>${_t("ihd.no_in_home_display_yet")}</h3>
        <p>${_t("ihd.add_your_hildebrand_glow_account_the")}</p>
        <button class="btn pri" data-act="add-ihd"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${_t("ihd.add_glow_account")}</button></div>` + this._hwView() + this._ihdMore();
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
      if (m.has_cost) chips.push(`<span class="chip">${_t("ihd.cost_today")} <b>£${num(m.cost, 2)}</b></span>`);
      if (m.has_export) chips.push(`<span class="chip">${_t("ihd.export_today")} <b>${num(m.export_kwh, 2)} kWh</b></span>`);
      if (m.power_w != null) chips.push(`<span class="chip">${_t("ihd.now")} <b>${fmtW(m.power_w)}</b></span>`);
      if (m.rate != null) chips.push(`<span class="chip">${_t("ihd.kwh", { p0: _t("ihd.rate"), p1: num(m.rate, 4) })}</span>`);
      if (m.standing != null) chips.push(`<span class="chip">${_t("ihd.day", { p0: _t("ihd.standing_charge"), p1: num(m.standing, 4) })}</span>`);
      const rows = [];
      if (m.tariff) rows.push(`<tr><td>${_t("ihd.tariff")}</td><td>${esc(m.tariff)}</td></tr>`);
      if (m.supplier) rows.push(`<tr><td>${_t("ihd.supplier")}</td><td>${esc(m.supplier)}</td></tr>`);
      if (m.register) rows.push(`<tr><td>${_t("ihd.meter_reading")}</td><td>${num(m.register.value, 3)} ${esc(m.register.unit || "")}</td></tr>`);
      rows.push(`<tr><td>${_t("ihd.newest_half_hour")}</td><td>${when(m.last_reading)}</td></tr>`);
      if (m.first_reading) rows.push(`<tr><td>${_t("ihd.data_held_since")}</td><td>${when(m.first_reading)}</td></tr>`);
      if (m.mqtt_at) rows.push(`<tr><td>${_t("ihd.display_last_sent")}</td><td>${when(m.mqtt_at)}</td></tr>`);
      return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center"><ha-icon icon="${m.supply === "gas" ? "mdi:meter-gas" : "mdi:meter-electric"}"></ha-icon><b>${esc(m.name)}</b>${m.available ? "" : ` <span class="chip warn">${_t("ihd.no_data_yet")}</span>`}</div>
        <div class="chips">${chips.join("")}</div><table class="kv" style="margin-top:8px;font-size:13px">${rows.join("")}</table></div>`;
    }).join("");
    const points = (g.meter_points || []).length ? `<div class="card" style="margin-top:12px"><h3>${_t("ihd.meter_points")}</h3><table class="kv" style="font-size:13px">${g.meter_points.map((p) =>
      `<tr><td>${esc(p.kind)}${p.meter ? " · " + esc(p.meter) : ""}</td><td>${p.verified ? _t("ihd.verified") : _t("ihd.not_verified")}${p.valid_until ? " · " + _t("ihd.data_may_be_read_until") + " " + when(p.valid_until) : ""}</td></tr>`).join("")}</table>
      ${hint(_t("ihd.the_meter_point_numbers_are_on"))}</div>` : "";
    const displays = (g.displays || []).length ? `<div class="card" style="margin-top:12px"><h3>${_t("ihd.glow_displays")}</h3><table class="kv" style="font-size:13px">${g.displays.map((d) =>
      `<tr><td>${esc(d.name)}</td><td>${d.online == null ? "–" : d.online ? `<span style="color:var(--hp-ok)">${_t("ihd.online")}</span>` : `<span style="color:#b45309">${_t("ihd.offline")}</span>`} · ${_t("ihd.last_seen")} ${when(d.last_seen)}</td></tr>`).join("")}</table></div>` : "";
    const none = g.status === "ok" && !(g.meters || []).length ? `<div class="card empty"><h3>${_t("ihd.no_smart_meters_on_this_account")}</h3>${_t("ihd.check_in_the_bright_app_that")}</div>` : "";
    return head + take + top + acct + none + `<div class="grid g-cards">${meters}</div>` + points + displays + this._hwView() + this._ihdMore();
  },

  // The figures at a glance, from whatever is set up: power now, today's use and cost, export, gas, the rate.
  _ihdHeadline(v) {
    const g = (v.glow && v.glow.status === "ok" && v.glow.meters) || [];
    const elec = g.find((m) => m.supply !== "gas" && m.available) || null, gas = g.find((m) => m.supply === "gas" && m.available) || null;
    const hws = (v.homewizard || []).filter((m) => m.online && m.reading);
    const money = (x) => `£${num(x, 2)}`;
    const tile = (label, val, sub, icon, colour) => `<div class="card tile"><ha-icon icon="${icon}" style="color:${colour || INK.auto || "var(--primary-color)"}"></ha-icon>
      <div class="lbl">${label}</div><div class="val"${colour ? ` style="color:${colour}"` : ""}>${val}</div><div class="sub">${sub}</div></div>`;
    const tiles = [];
    // power now: a P1 meter (seconds old) first, else the Glow display's
    const hwPower = hws.find((m) => m.reading.power_w != null);
    const pw = hwPower ? hwPower.reading.power_w : elec && elec.power_w != null ? elec.power_w : null;
    if (pw != null) {
      const way = Math.abs(pw) < 20 ? _t("ihd.top_balanced") : pw > 0 ? _t("ihd.top_importing") : _t("ihd.top_exporting");
      tiles.push(tile(_t("ihd.top_power_now"), fmtW(Math.abs(pw)), `${way} · ${esc(hwPower ? hwPower.name : elec.name)}`,
        "mdi:transmission-tower", Math.abs(pw) < 20 ? "" : pw > 0 ? INK.err : INK.charge));
    }
    if (elec && elec.usage_kwh != null) {
      tiles.push(tile(_t("ihd.top_electricity_today"), `${num(elec.usage_kwh, 2)}<small> kWh</small>`,
        elec.has_cost && elec.cost != null ? _t("ihd.top_costing", { p0: money(elec.cost) }) : _t("ihd.top_so_far"), "mdi:flash"));
    }
    const costs = [elec, gas].filter((m) => m && m.has_cost && m.cost != null);
    if (costs.length) {
      const total = costs.reduce((a, m) => a + Number(m.cost), 0);
      const parts = costs.map((m) => `${m.supply === "gas" ? _t("ihd.top_gas") : _t("ihd.top_electricity")} ${money(m.cost)}`).join(" · ");
      tiles.push(tile(_t("ihd.top_cost_today"), money(total), costs.length > 1 ? parts : _t("ihd.top_so_far_as_hildebrand"), "mdi:cash", INK.warn));
    }
    if (gas && gas.usage_kwh != null) {
      tiles.push(tile(_t("ihd.top_gas_today"), `${num(gas.usage_kwh, 2)}<small> kWh</small>`,
        gas.has_cost && gas.cost != null ? _t("ihd.top_costing", { p0: money(gas.cost) }) : _t("ihd.top_so_far"), "mdi:fire", "#ea580c"));
    }
    if (elec && elec.has_export && elec.export_kwh != null) {
      tiles.push(tile(_t("ihd.top_exported_today"), `${num(elec.export_kwh, 2)}<small> kWh</small>`, _t("ihd.top_to_the_grid"), "mdi:transmission-tower-export", INK.charge));
    }
    if (elec && elec.rate != null) {
      tiles.push(tile(_t("ihd.top_unit_rate"), _t("ihd.top_rate_value", { p0: num(elec.rate, 3) }),
        elec.standing != null ? _t("ihd.top_standing", { p0: `£${num(elec.standing, 2)}` }) : esc(elec.tariff || ""), "mdi:tag-outline"));
    }
    const hwGas = hws.find((m) => m.reading.gas_m3 != null);
    if (hwGas && !gas) {
      tiles.push(tile(_t("ihd.top_gas_meter"), `${num(hwGas.reading.gas_m3, 1)}<small> m³</small>`, esc(hwGas.name), "mdi:meter-gas", "#ea580c"));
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
      const rows = [`<tr><td>${_t("ihd.hw_address")}</td><td>${esc(m.host)} · ${m.api === "v2" ? _t("ihd.hw_api_v2") : _t("ihd.hw_api_v1")}</td></tr>`];
      if (phases.length > 1) rows.push(`<tr><td>${_t("ihd.hw_phases")}</td><td>${phases.map(([n, w]) => `L${esc(n)} ${fmtW(w)}`).join(" · ")}</td></tr>`);
      if (r.tariff != null) rows.push(`<tr><td>${_t("ihd.tariff")}</td><td>${esc(r.tariff)}</td></tr>`);
      if (r.meter_model) rows.push(`<tr><td>${_t("ihd.hw_smart_meter")}</td><td>${esc(r.meter_model)}</td></tr>`);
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
      <div class="err" id="m-err"></div>
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="close">${_t("ihd.cancel")}</button>
        ${m ? "" : `<button class="btn" data-act="pair-hw">${_t("ihd.hw_pair")}</button>`}
        <button class="btn pri" data-act="save-hw" data-id="${esc((m && m.id) || "")}">${_t("ihd.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
  },

  // Displays that may come later.
  _ihdMore() {
    return `<div class="card" style="margin-top:12px"><h3>${_t("ihd.other_in_home_displays")}</h3>
      <p>${_t("ihd.only_glow_and_homewizard_so_far")}</p></div>`;
  },

  _ihdModal() {
    const g = (this._ihd && this._ihd.glow) || null;
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("ihd.glow_account")}">
      <h2>${g ? _t("ihd.edit_glow_account") : _t("ihd.add_glow_account")}</h2>
      <p class="lead">${_t("ihd.the_email_address_and_password_you")}</p>
      <div class="f"><label for="ihd-user">${_t("ihd.email_address")}</label><input type="email" id="ihd-user" autocomplete="username" value="${esc((g && g.username) || "")}"></div>
      <div class="f"><label for="ihd-pass">${_t("ihd.password")}</label><input type="password" id="ihd-pass" autocomplete="current-password" placeholder="${g ? _t("ihd.unchanged") : ""}"></div>
      <label style="display:flex;gap:6px;align-items:center;margin:10px 0 4px"><input type="checkbox" id="ihd-mqtt" ${g && g.mqtt ? "checked" : ""}>${_t("ihd.use_the_display_s_mqtt_feed")}</label>
      ${hint(_t("ihd.a_glow_display_can_publish_to"))}
      <div class="f" style="margin-top:10px"><label for="ihd-prefix">${_t("ihd.mqtt_topic_prefix_optional")}</label><input type="text" id="ihd-prefix" maxlength="64" value="${esc((g && g.prefix) || "")}" placeholder="glow"></div>
      ${hint(_t("ihd.leave_empty_to_accept_the_display"))}
      <div class="err" id="m-err"></div>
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
        this._ihd = res; this._closeModal(); return true;
      }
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
        this._ihd = res; this._closeModal(); return true;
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
        alert(_t("ihd.done_sensors_moved_homepower_is_restarting", { moved: res.moved }));
        await this._tabLoad(); return true;         // (the offer is gone: the integration is off)
      }
    }
    return false;
  },
  };
};
