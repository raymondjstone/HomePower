/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   Sockets: Home Assistant sensors that measure power used inside the house (smart plugs, sub-meters), added by hand and only
   ever read. Each shows what it draws now and its energy, share of the house's use and cost today; the Flow chart shows them
   taking power from the house. A smart meter's circuits are listed too (read-only here: edited on the Meters tab). */
export default (U) => {
  const { esc, fmtW, fmtDay, fmtDM, slug, _t, en } = U;
  const hint = (t) => `<span class="hint" style="font-size:12px;color:var(--secondary-text-color)">${t}</span>`;
  const kwh = (v) => v == null ? "–" : v >= 10 ? `${v.toFixed(1)} kWh` : `${v.toFixed(2)} kWh`;
  const ago = (s) => s < 90 ? `${Math.round(s)} s` : s < 5400 ? _t("sockets.min", { p0: Math.round(s / 60) }) : `${Math.round(s / 3600)} h`;
  return {
  // The Sockets tab.
  _sockets() {
    const socks = [...(this.data.sockets || []), ...(this.data.meter_circuits || [])], live = (this.live && this.live.sockets) || {}, cur = esc((this.live && this.live.currency) || "£");
    const head = `<div class="bar-actions"><h2>${_t("sockets.sockets")}</h2><button class="btn" data-act="add-socket"><ha-icon icon="mdi:plus"></ha-icon>${_t("sockets.add_socket")}</button></div>`;
    if (!socks.length) return head + `<div class="card empty"><ha-icon icon="mdi:power-socket-uk"></ha-icon><h3>${_t("sockets.no_sockets_yet")}</h3>${_t("sockets.a_socket_is_a_sensor_home")}<button class="btn pri" data-act="add-socket">${_t("sockets.add_a_socket")}</button></div>`;
    const flow = (this.live && this.live.socket_flow) || null;
    const sum = flow ? `<div class="card" style="margin-bottom:12px"><div class="chips"><span class="chip">${_t("sockets.sockets_now")} <b>${fmtW(flow.measured_w)}</b></span>${flow.other_w != null ? `<span class="chip" title="${_t("sockets.the_house_s_use_the_sockets")}">${_t("sockets.unallocated")} <b>${fmtW(flow.other_w)}</b></span>` : ""}${this.live.house_w != null ? `<span class="chip">${_t("sockets.house")} <b>${fmtW(this.live.house_w)}</b></span>` : ""}</div>
      ${flow.over ? `<p class="hint" style="font-size:13px;color:var(--hp-warn);margin:8px 0 0">${_t("sockets.the_sockets_add_up_to_more")}</p>` : ""}</div>` : "";
    const cards = socks.map((s) => {
      const r = live[s.socket_id] || {};
      const state = r.pending ? `<span class="chip">${_t("sockets.waiting_for_the_first_reading")}</span>`
        : r.stale ? `<span class="chip warn">${_t("sockets.no_update_for_not_counted_now", { p0: ago(r.age_s || 0) })}</span>`
        : r.online ? `<span class="chip" style="color:var(--hp-ok)">${_t("sockets.reading")}</span>` : `<span class="chip bad">${_t("sockets.no_reading", { p0: r.error ? ": " + esc(r.error) : "" })}</span>`;
      const chips = [`<span class="chip">${_t("sockets.now")} <b>${fmtW(r.w)}</b></span>`, `<span class="chip">${_t("sockets.today")} <b>${kwh(r.today_kwh)}</b></span>`];
      if (r.share != null) chips.push(`<span class="chip">${_t("sockets.of_the_house_today", { p0: Math.round(r.share * 100) })}</span>`);
      if (r.today_cost != null) chips.push(`<span class="chip" title="${r.cost_part != null && r.cost_part < 0.99 ? _t("sockets.of_today_s_energy_had_a", { p0: Math.round(r.cost_part * 100) }) : _t("sockets.at_the_price_of_each_moment")}">${_t("sockets.cost_today")} <b>${r.today_cost < 0 ? "−" : ""}${cur}${Math.abs(r.today_cost).toFixed(2)}</b></span>`);
      if (s.group) chips.push(`<span class="chip"><ha-icon icon="mdi:folder-outline" style="--mdc-icon-size:14px"></ha-icon>${esc(s.group)}</span>`);
      const from = s.parent && (this.data.devices || []).find((d) => d.device_id === s.parent && !d.backup_powers_house);
      if (from) chips.push(`<span class="chip" title="${_t("sockets.run_from_this_battery_s_own")}"><ha-icon icon="mdi:home-battery" style="--mdc-icon-size:14px"></ha-icon>${_t("sockets.from", { p0: esc(from.name) })}</span>`);
      if (s.feeds_battery) chips.push(`<span class="chip" title="${_t("sockets.its_power_is_the_battery_s")}">${_t("sockets.feeds_a_battery")}</span>`);
      if (s.invert) chips.push(`<span class="chip">${_t("sockets.reversed")}</span>`);
      const meter = s.meter && (this.data.meters || []).find((m) => m.meter_id === s.meter);
      const edit = s.meter ? `<button class="btn sm" data-act="edit-meter" data-id="${esc(s.meter)}"><ha-icon icon="mdi:meter-electric" style="--mdc-icon-size:16px"></ha-icon>${_t("sockets.edit_its_meter")}</button>`
        : `<button class="btn sm" data-act="edit-socket" data-id="${esc(s.socket_id)}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("sockets.edit")}</button>`;
      return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="${esc(s.icon || (s.meter ? "mdi:meter-electric-outline" : "mdi:power-socket-uk"))}"></ha-icon><b>${esc(s.name)}</b> ${state}</div>
        <div class="sub" style="font-size:13px;color:var(--secondary-text-color);margin-top:4px">${s.meter ? _t("sockets.a_circuit_of_smart_meter", { p0: esc(meter ? meter.name : s.meter) }) : esc(s.entity)}</div>
        <div class="chips">${chips.join("")}</div>
        ${this._socketBars(r)}
        <div style="margin-top:12px">${edit}</div></div>`;
    }).join("");
    return head + sum + `<div class="grid g-cards">${cards}</div>`;
  },

  // Today by half hour, and the last 7 days, as small bar charts.
  _socketBars(r) {
    const slots = r.slots || [], days = r.days || [];
    if (!slots.some((x) => x > 0) && !days.some((d) => d.kwh > 0)) return "";
    const W = 240, H = 40, mx = Math.max(...slots, 1e-6), bw = W / 48;
    const today = slots.map((v, i) => v > 0 ? `<rect x="${(i * bw + 0.5).toFixed(1)}" y="${(H - (v / mx) * H).toFixed(1)}" width="${(bw - 1).toFixed(1)}" height="${((v / mx) * H).toFixed(1)}" fill="var(--primary-color, #03a9f4)"><title>${String(Math.floor(i / 2)).padStart(2, "0")}:${i % 2 ? "30" : "00"} ${kwh(v)}</title></rect>` : "").join("");
    const dm = Math.max(...days.map((d) => d.kwh), 1e-6), dw = days.length ? 100 / days.length : 0;
    const week = days.map((d, i) => `<rect x="${(i * dw + 1).toFixed(1)}" y="${(H - (d.kwh / dm) * H).toFixed(1)}" width="${(dw - 2).toFixed(1)}" height="${((d.kwh / dm) * H).toFixed(1)}" fill="var(--secondary-text-color, #6b7280)" opacity=".7"><title>${esc(fmtDay(d.day))}: ${kwh(d.kwh)}</title></rect>`).join("");
    return `<div style="display:flex;gap:12px;margin-top:10px;align-items:end;font-size:11px;color:var(--secondary-text-color)">
      <div style="flex:3"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="width:100%;height:40px" role="img" aria-label="${_t("sockets.today_by_half_hour")}">${today}</svg>${_t("sockets.today")}</div>
      <div style="flex:1.2"><svg viewBox="0 0 100 ${H}" preserveAspectRatio="none" style="width:100%;height:40px" role="img" aria-label="${days.length === 1 ? _t("sockets.the_last_days_one") : _t("sockets.the_last_days", { length: days.length })}">${week}</svg>${days.length === 1 ? _t("sockets.days_one") : _t("sockets.days", { length: days.length })}</div></div>`;
  },

  _socketModal(s, isNew) {
    this._socketEditing = isNew ? null : s.socket_id;
    const groups = [...new Set((this.data.sockets || []).map((x) => x.group).filter(Boolean))];
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("sockets.socket")}">
      <h2>${isNew ? _t("sockets.add_socket") : _t("sockets.edit_socket")}</h2>
      <p class="lead">${_t("sockets.a_sensor_home_assistant_already_has")}</p>
      <div class="f"><label for="sk-name">${_t("sockets.name")}</label><input type="text" id="sk-name" maxlength="80" value="${esc(s.name || "")}" placeholder="${_t("sockets.e_g_dishwasher")}"></div>
      <div class="f"><label for="sk-ent">${_t("sockets.sensor_w_kw_or_a_kwh")}</label><input type="text" id="sk-ent" list="sk-ents" value="${esc(s.entity || "")}" placeholder="${_t("sockets.sensor")}" autocomplete="off"><datalist id="sk-ents">${(this._socketCands || []).map((c) => `<option value="${esc(c.entity)}">${esc(c.name)}${c.unit ? " (" + esc(c.unit) + ")" : ""}</option>`).join("")}</datalist></div>
      <div id="sk-now"></div>
      <label style="display:flex;gap:6px;align-items:center;margin:4px 0 10px"><input type="checkbox" id="sk-inv" ${s.invert ? "checked" : ""}>${_t("sockets.reverse_it_reads_negative_while_drawing")}</label>
      <div class="two"><div class="f"><label for="sk-group">${_t("sockets.location_optional")}</label><input type="text" id="sk-group" list="sk-groups" maxlength="40" value="${esc(s.group || "")}" placeholder="${_t("sockets.e_g_kitchen")}"><datalist id="sk-groups">${groups.map((g) => `<option value="${esc(g)}"></option>`).join("")}</datalist></div>
        <div class="f"><label for="sk-icon">${_t("sockets.icon_optional")}</label><input type="text" id="sk-icon" maxlength="64" value="${esc(s.icon || "")}" placeholder="mdi:dishwasher"></div></div>
      ${hint(_t("sockets.shown_under_the_socket_s_name"))}
      <div class="f" style="margin-top:10px"><label for="sk-par">${_t("sockets.powered_from")}</label><select id="sk-par">
        <option value="">${_t("sockets.the_house")}</option>${(this.data.devices || []).map((d) => `<option value="${esc(d.device_id)}" ${s.parent === d.device_id ? "selected" : ""}>${_t("sockets.s_backup_sockets", { p0: esc(d.name) })}</option>`).join("")}</select></div>
      ${hint(_t("sockets.pick_a_battery_for_a_circuit"))}
      <label style="display:flex;gap:6px;align-items:center;margin:10px 0 4px"><input type="checkbox" id="sk-bat" ${s.feeds_battery ? "checked" : ""}>${_t("sockets.it_feeds_a_battery_homepower_already")}</label>
      ${hint(_t("sockets.its_power_is_then_that_battery"))}
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot">${isNew ? "<span></span>" : `<button class="btn danger" data-act="del-socket" data-id="${esc(s.socket_id)}"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("sockets.remove")}</button>`}
        <div class="r"><button class="btn" data-act="close">${_t("sockets.cancel")}</button><button class="btn pri" data-act="save-socket">${_t("sockets.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
    this._socketNow();
  },

  // What the picked sensor reads now, so a wrong sensor or a reversed one shows before saving.
  _socketNow() {
    const r = this.shadowRoot, box = r.getElementById("sk-now"), ent = ((r.getElementById("sk-ent") || {}).value || "").trim();
    if (!box) return;
    const st = ent && this._hass && this._hass.states[ent];
    if (!ent) { box.innerHTML = ""; return; }
    if (!st) { box.innerHTML = hint(_t("sockets.is_not_in_home_assistant_now", { p0: esc(ent) })); return; }
    const unit = (st.attributes || {}).unit_of_measurement || "", v = parseFloat(st.state), inv = !!(r.getElementById("sk-inv") || {}).checked;
    const scale = U.UNITS.power[unit] ?? (/^kw$/i.test(unit) ? 1000 : /^w$/i.test(unit) ? 1 : 0), watts = v * scale;
    const neg = !isNaN(v) && (inv ? -watts : watts) < -15 && scale > 0;
    const counter = unit in U.UNITS.energy || /^[kmg]?wh$/i.test(unit);
    box.innerHTML = hint(`${_t("sockets.reads_now", { p0: esc(st.state), p1: unit ? " " + esc(unit) : "", p2: neg ? ` <span style="color:var(--hp-warn)">${_t("sockets.below_0_tick_reverse_if_it")}</span>` : "", p3: counter ? _t("sockets.an_energy_counter_its_power_is") : "" })}`);
    const name = r.getElementById("sk-name");
    if (name && !name.value && st.attributes && st.attributes.friendly_name) name.value = String(st.attributes.friendly_name).replace(/\s+(power|energy|consumption)$/i, "");
  },

  _collectSocket() {
    const r = this.shadowRoot, v = (id) => ((r.getElementById(id) || {}).value || "").trim(), name = v("sk-name");
    return { socket_id: this._socketEditing || slug(name) || "socket_" + Date.now().toString(36), name, entity: v("sk-ent"),
      invert: !!(r.getElementById("sk-inv") || {}).checked, group: v("sk-group"), icon: v("sk-icon"), parent: v("sk-par"), feeds_battery: !!(r.getElementById("sk-bat") || {}).checked };
  },

  async _loadSocketCands() {
    try { this._socketCands = ((await this._hass.callWS({ type: "homepower/socket/candidates" })) || {}).sensors || []; }
    catch (e) { this._socketCands = []; }
  },

  // Clicks in the sockets section and its form; true when the action was one of these.
  async _socketAct(act, t) {
    const id = t.dataset.id;
    switch (act) {
      case "add-socket": await this._loadSocketCands(); this._socketModal({ name: "", entity: "" }, true); return true;
      case "edit-socket": { const s = (this.data.sockets || []).find((x) => x.socket_id === id); if (s) { await this._loadSocketCands(); this._socketModal(s, false); } return true; }
      case "save-socket": {
        const s = this._collectSocket();
        if (!s.name) { this._err(_t("sockets.give_the_socket_a_name")); return true; }
        if (!s.entity) { this._err(_t("sockets.pick_the_sensor_that_measures_this")); return true; }
        if (!this._socketEditing) {
          if (U.sameName(this.data.sockets, s.name)) { this._err(_t("sockets.a_socket_with_that_name_already")); return true; }
          s.socket_id = U.freeId(s.socket_id, [...(this.data.sockets || []), ...(this.data.meter_circuits || [])].map((x) => x.socket_id));
        } else if (!(await this._stillAsOpened("sockets", "socket_id", this._socketEditing, s))) return true;
        if (!(await this._call({ type: "homepower/socket/save", socket: s, new: !this._socketEditing }))) return true;
        this._socketEditing = null;
        await this._reload(); this._formDone(t); return true;
      }
      case "del-socket":
        if (!confirm(_t("sockets.remove_this_socket_from_homepower_the"))) return true;
        if (!(await this._call({ type: "homepower/socket/delete", socket_id: id }))) return true;
        await this._reload(); this._formDone(t); return true;
    }
    return false;
  },

  _socketChange(t) {
    if (t.id === "sk-ent" || t.id === "sk-inv") { this._socketNow(); return true; }
    return false;
  },
  };
};
