/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   Smart meters: devices that measure the grid connection, solar from another inverter, the house's use or circuits, read but
   never controlled. A circuit is shown on the Sockets tab and the Flow chart as a socket is. */
export default (U) => {
  const { esc, fmtW, slug, _t, en, fixedIpHint } = U;
  const roleLabel = () => ({ grid: _t("meters.grid_connection_importing"), solar: _t("meters.solar_another_inverter"), house: _t("meters.house_use_all_of_it_after"),
    circuit: _t("meters.a_circuit_shown_as_a_socket"), none: _t("meters.not_used") });       // (looked up as it is drawn: in the language in use)
  const NETWORK = ["anker_meter", "ez1", "opendtu", "zendure_solar"];      // meters read at an address on the network (core/meters.NETWORK_DRIVERS)
  const hint = (t) => `<span class="hint" style="font-size:12px;color:var(--secondary-text-color)">${t}</span>`;
  return {
  get _meterCat() { return this.data.meter_catalogue || { kinds: {}, roles: ["grid", "solar", "house", "circuit", "none"] }; },

  // A meter that measures only solar (its parts solar or not used): a solar-only inverter, plug-in solar. It is shown on the
  // Inverters tab beside the batteries, not here (#499); stored as a meter all the same.
  _solarOnly(m) {
    const roles = (m.channels || []).map((c) => c.role).filter((x) => x !== "none");
    return roles.length > 0 && roles.every((x) => x === "solar");
  },

  // The Meters tab: smart meters (grid, house, circuits), and the ones found by themselves.
  _meters() {
    const meters = (this.data.meters || []).filter((m) => !this._solarOnly(m));
    const head = `<div class="bar-actions"><h2>${_t("meters.smart_meters")}</h2><span style="display:flex;gap:8px"><button class="btn" data-act="find-meter" ${this._meterScanning ? "disabled" : ""}><ha-icon icon="mdi:magnify"></ha-icon>${this._meterScanning ? _t("meters.looking") : _t("meters.look_for_meters")}</button><button class="btn" data-act="add-meter"><ha-icon icon="mdi:plus"></ha-icon>${_t("meters.add_smart_meter")}</button></span></div>` + this._foundMeters(false);
    const ext = this.live && this.live.solar_ext_w != null
      ? `<p class="hint" style="font-size:13px;color:var(--secondary-text-color)">${_t("meters.solar_from_another_inverter_now_it", { p0: fmtW(this.live.solar_ext_w), p1: this.live.solar_ext_source ? ` (${esc(this.live.solar_ext_source)})` : "" })}</p>` : "";
    if (!meters.length) return head + ext + `<div class="card empty"><ha-icon icon="mdi:meter-electric-outline"></ha-icon><h3>${_t("meters.no_smart_meters_yet")}</h3>${_t("meters.a_meter_on_the_grid_connection")}<button class="btn pri" data-act="find-meter" ${this._meterScanning ? "disabled" : ""}>${this._meterScanning ? _t("meters.looking") : _t("meters.look_for_meters")}</button> <button class="btn" data-act="add-meter">${_t("meters.add_one_yourself")}</button></div>`;
    return head + ext + `<div class="grid g-cards">${meters.map((m) => this._meterCard(m)).join("")}</div>`;
  },

  // The Inverters tab's solar-only part: plug-in solar (and any meter of solar alone), found ones offered to add.
  _solarInverters() {
    const meters = (this.data.meters || []).filter((m) => this._solarOnly(m));
    const head = `<div class="bar-actions" style="margin-top:20px"><h3>${_t("meters.solar_only_no_battery")}</h3><span style="display:flex;gap:8px"><button class="btn" data-act="find-meter" ${this._meterScanning ? "disabled" : ""}><ha-icon icon="mdi:magnify"></ha-icon>${this._meterScanning ? _t("meters.looking") : _t("meters.look_for_solar_inverters")}</button><button class="btn" data-act="add-solar-meter"><ha-icon icon="mdi:plus"></ha-icon>${_t("meters.add_plug_in_solar")}</button></span></div>` + this._foundMeters(true);
    if (!meters.length) return head + `<p class="hint" style="font-size:13px;color:var(--secondary-text-color)">${_t("meters.plug_in_solar_a_microinverter_with")}</p>`;
    return head + `<div class="grid g-cards">${meters.map((m) => this._meterCard(m)).join("")}</div>`;
  },

  _meterCard(m) {
    const live = (this.live && this.live.meters) || {}, cat = this._meterCat.kinds, solo = this._solarOnly(m);
    const r = live[m.meter_id] || {}, k = cat[m.kind] || { label: m.kind };
    const state = r.pending ? `<span class="chip">${_t("meters.waiting_for_the_first_reading")}</span>`
      : r.online && r.error ? `<span class="chip warn" title="${esc(r.error)}">${_t("meters.missed_a_reading_showing_the_last")}</span>`      // held a minute
      : r.online ? `<span class="chip" style="color:var(--hp-ok)">${_t("meters.online")}</span>` : `<span class="chip bad">${_t("meters.no_reading", { p0: r.error ? ": " + esc(r.error) : "" })}</span>`;
    const chips = (r.online && (r.missing || []).length) ? [`<span class="chip bad">${_t("meters.no_reading_check_that_part_s", { p0: esc(r.missing.map((x) => ({ grid: _t("meters.part_grid"), solar: _t("meters.part_solar"), house: _t("meters.house_use"), circuit: _t("meters.part_circuit") }[x] || x)).join(_t("meters.part_or"))) })}</span>`] : [];
    if (r.grid_w != null) chips.push(`<span class="chip">${_t("meters.grid", { p0: fmtW(Math.abs(r.grid_w)), p1: r.grid_w >= 0 ? _t("meters.import") : _t("meters.export") })}</span>`);
    if (r.solar_w != null) chips.push(`<span class="chip"><ha-icon icon="mdi:solar-power" style="--mdc-icon-size:14px"></ha-icon>${_t("meters.solar", { p0: fmtW(r.solar_w) })}</span>`);
    if (r.house_w != null) chips.push(`<span class="chip"><ha-icon icon="mdi:home-lightning-bolt" style="--mdc-icon-size:14px"></ha-icon>${_t("meters.house", { p0: fmtW(r.house_w) })}</span>`);
    const cut = ((this.live && this.live.curtail) || {})[m.meter_id];
    const why = !cut ? "" : cut.why === "price" ? _t("meters.exporting_costs_money_now") : cut.why === "limit" ? _t("meters.over_the_export_limit", { p0: fmtW(cut.export_limit_w || 0) }) : "";
    if (cut) chips.push(`<span class="chip warn" title="${esc(why)}"><ha-icon icon="mdi:solar-power-variant" style="--mdc-icon-size:14px"></ha-icon>${esc(_t("meters.output_limited_to", { p0: fmtW(cut.limit_w) }))}${why ? esc(`: ${why}`) : ""}</span>`);
    const chans = (m.channels || []).map((c) => `${esc(c.label || c.key)}: ${roleLabel()[c.role] ? esc(roleLabel()[c.role].split(" (")[0]) : esc(c.role)}${r.channels && r.channels[c.key] != null ? " · " + fmtW(r.channels[c.key]) : ""}`).join("<br>");
    const info = r.info || {};
    const via = m.kind === "anker_x1_meter" && (this.data.devices || []).find((d) => d.device_id === (m.connection || {}).battery);
    const details = this._meterDetails(info);
    return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="${solo ? "mdi:solar-panel" : "mdi:meter-electric"}"></ha-icon><b>${esc(m.name)}</b> ${state}</div>
      <div class="sub" style="font-size:13px;color:var(--secondary-text-color);margin-top:4px">${esc(info.model || k.label)}${info.serial ? " · " + esc(info.serial) : ""}${info.firmware ? _t("meters.firmware") + esc(info.firmware) : ""}${via ? _t("meters.read_through") + esc(via.name) : ""}<br>${chans}</div>
      <div class="chips">${chips.join("")}</div>${details}
      <div style="margin-top:12px"><button class="btn sm" data-act="edit-meter" data-id="${esc(m.meter_id)}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("meters.edit")}</button></div></div>`;
  },

  // Meters found by themselves (Shelly, Anker's and EcoFlow's integrations, Anker meters on the network), each one click to add.
  _foundMeters(solar) {
    const found = (this._meterFound || []).map((f, i) => ({ f, i })).filter((x) => this._solarOnly(x.f) === solar);
    if (!found.length) return this._meterScanned ? `<p class="hint" style="font-size:13px;color:var(--secondary-text-color)">${solar ? _t("meters.no_plug_in_solar_found") : _t("meters.no_other_meters_found_check_modbus")}</p>` : "";
    return `<div class="card" style="margin-bottom:12px"><b>${_t("meters.found")}</b> <span class="hint" style="font-size:13px;color:var(--secondary-text-color)">${_t("meters.not_read_by_homepower_yet_check")}</span>
      <div class="chips" style="margin-top:8px">${found.map(({ f, i }) => `<button class="btn sm" data-act="pick-meter" data-i="${i}"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${esc(f.name)} <span>· ${esc(f.source)}</span></button>`).join("")}</div></div>`;
  },

  async _loadFoundMeters(scan) {
    try {
      const r = await this._hass.callWS({ type: "homepower/meter/found", scan });
      this._meterFound = (r && r.found) || [];
      if (scan) this._meterScanned = true;
    } catch (e) { if (scan) alert(U.errText(e)); }      // (asked for by hand: said, and what was found before stays)
  },

  // An Anker meter's own figures (the Gen 2's, or the X1's copy of its meter): each phase, voltage, power factor and its kWh
  // counters. Nothing for a meter read from Home Assistant sensors (its sensors are in Home Assistant already).
  _meterDetails(info) {
    const n = (v) => typeof v === "number" && isFinite(v);
    const rows = [];
    if (info.phases === "three phase" && (info.ct1_phase_w || []).some(n)) rows.push(_t("meters.phases", { p0: (info.ct1_phase_w || []).map((w) => n(w) ? fmtW(w) : "–").join(" / ") }));
    const v = (info.voltage || []).filter((x) => n(x) && x > 0);
    if (v.length) rows.push(`${_t("meters.voltage", { p0: v.map((x) => `${Math.round(x)} V`).join(" / ") })}`);
    if (n(info.ct1_pf)) rows.push(_t("meters.power_factor", { p0: info.ct1_pf.toFixed(2) }));
    if (info.asleep) rows.push(_t("meters.asleep_for_the_night_it_runs"));
    if (n(info.panels_w)) rows.push(_t("meters.panels_now", { p0: fmtW(info.panels_w) }));     // a SolarFlow's panels, before its own use
    if (n(info.today_kwh) || n(info.lifetime_kwh)) rows.push(`${n(info.today_kwh) ? _t("meters.kwh_today", { p0: info.today_kwh.toFixed(2) }) : ""}${n(info.today_kwh) && n(info.lifetime_kwh) ? ", " : ""}${n(info.lifetime_kwh) ? _t("meters.kwh_in_all", { p0: info.lifetime_kwh.toFixed(1) }) : ""}`);
    if (n(info.ct1_import_kwh) || n(info.ct1_export_kwh)) rows.push(_t("meters.meter_s_own_count", { p0: n(info.ct1_import_kwh) ? info.ct1_import_kwh.toFixed(1) + _t("meters.kwh_imported") : "", p1: n(info.ct1_import_kwh) && n(info.ct1_export_kwh) ? ", " : "", p2: n(info.ct1_export_kwh) ? info.ct1_export_kwh.toFixed(1) + _t("meters.kwh_exported") : "" }));
    return rows.length ? `<div class="sub mt-details" style="font-size:12px;color:var(--secondary-text-color);margin-top:6px">${rows.map(esc).join(" · ")}</div>` : "";
  },

  // The meter form; solar: a solar-only inverter (plug-in solar, from the Inverters tab), offered only the kinds that read one
  // (a kind whose parts are all solar, or Home Assistant sensors with only the solar sensor shown). The kind it has is always kept.
  _meterModal(m, isNew, solar) {
    const all = this._meterCat.kinds, solarKind = (k) => (k.channels || []).length > 0 && k.channels.every((c) => c.role === "solar");
    const kinds = Object.fromEntries(Object.entries(all).filter(([id, k]) => id === m.kind || id === "entities" || solarKind(k) === !!solar));
    this._meterSolar = !!solar;
    this._meterDraft = { ...m, channels: (m.channels || []).map((c) => ({ ...c })) };
    this._meterEditing = isNew ? null : m.meter_id;
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${solar ? _t("meters.plug_in_solar") : _t("meters.smart_meter")}">
      <h2>${solar ? (isNew ? _t("meters.add_plug_in_solar") : _t("meters.edit_plug_in_solar")) : isNew ? _t("meters.add_smart_meter") : _t("meters.edit_smart_meter")}</h2>
      <p class="lead">${solar ? _t("meters.homepower_reads_what_it_makes_as") : _t("meters.homepower_reads_the_meter_for_the")}</p>
      <h3>${solar ? _t("meters.1_which_inverter") : _t("meters.1_which_meter")}</h3>
      <div class="f"><select id="mt-kind" aria-label="${solar ? _t("meters.which_inverter") : _t("meters.which_meter")}">${Object.entries(kinds).map(([id, k]) => `<option value="${esc(id)}" ${id === m.kind ? "selected" : ""}>${esc(k.label)}</option>`).join("")}</select></div>
      <div id="mt-help"></div>
      <h3>${_t("meters.2_connect_and_what_each_part")}</h3>
      <div id="mt-form"></div>
      <div id="mt-test"></div>
      <h3>${_t("meters.3_name")}</h3>
      <div class="f"><label>${_t("meters.name")}</label><input type="text" id="mt-name" maxlength="80" value="${esc(m.name || "")}" placeholder="${solar ? _t("meters.e_g_balcony_solar") : _t("meters.e_g_house_meter")}"></div>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot">${isNew ? "<span></span>" : `<button class="btn danger" data-act="del-meter" data-id="${esc(m.meter_id)}"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("meters.remove")}</button>`}
        <div class="r"><button class="btn" data-act="test-meter">${_t("meters.test")}</button><button class="btn" data-act="close">${_t("meters.cancel")}</button><button class="btn pri" data-act="save-meter">${_t("meters.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
    this._renderMeterForm(m.kind);
  },

  // only: the roles a part can have (a microinverter's output is solar, or not used), else all of them
  _roleSelect(id, role, only) {
    return `<select id="${id}" aria-label="${_t("meters.what_it_measures")}">${this._meterCat.roles.filter((r) => !only || only.includes(r)).map((r) => `<option value="${r}" ${r === role ? "selected" : ""}>${esc(roleLabel()[r] || r)}</option>`).join("")}</select>`;
  },

  _channelRow(i, c, labelHtml, only) {
    return `<div class="two mt-ch" data-i="${i}" style="align-items:end;margin-bottom:6px"><div class="f"><label>${labelHtml}</label>${this._roleSelect("mt-role-" + i, c.role, only)}</div>
      <label style="display:flex;gap:6px;align-items:center;margin-bottom:10px"><input type="checkbox" id="mt-inv-${i}" ${c.invert ? "checked" : ""}>${_t("meters.reverse_it_reads_the_wrong_way")}</label></div>
      <div class="f" style="margin-bottom:10px"><label for="mt-lbl-${i}">${_t("meters.name_a_circuit_is_shown_by")}</label><input type="text" id="mt-lbl-${i}" maxlength="80" value="${esc(c.label || "")}"></div>`;
  },

  // A sensor picker for any other meter: a saved sensor Home Assistant does not show right now (unavailable, renamed) is kept,
  // not quietly dropped on save.
  _meterSensorOpts(sel) {
    const list = this._entityOptions(["sensor"]);
    const missing = sel && !list.includes(`value="${esc(sel)}"`) ? `<option value="${esc(sel)}" selected>${_t("meters.not_found_now", { p0: esc(sel) })}</option>` : "";
    return `<option value="">${_t("meters.none")}</option>` + missing + list.replace(`value="${esc(sel)}"`, `value="${esc(sel)}" selected`);
  },

  // An output limit: a number entity (a saved one Home Assistant does not show right now is kept, as for a sensor).
  _meterLimitOpts(sel) {
    const list = this._entityOptions(["number", "input_number"]);
    const missing = sel && !list.includes(`value="${esc(sel)}"`) ? `<option value="${esc(sel)}" selected>${_t("meters.not_found_now", { p0: esc(sel) })}</option>` : "";
    return `<option value="">${_t("meters.none")}</option>` + missing + list.replace(`value="${esc(sel)}"`, `value="${esc(sel)}" selected`);
  },

  // Any other meter's circuits: a sensor and a name each (each is shown as a socket).
  _renderCircuitRows() {
    const box = this.shadowRoot.getElementById("mt-circs");
    if (!box) return;
    box.innerHTML = (this._meterCircuits || []).map((c, i) => `<div class="two" style="align-items:end"><div class="f"><label for="mt-circ-${i}">${_t("meters.circuit_sensor")}</label><select id="mt-circ-${i}">${this._meterSensorOpts(c.entity || "")}</select></div>
      <div class="f"><label for="mt-circ-name-${i}">${_t("meters.name")}</label><input type="text" id="mt-circ-name-${i}" maxlength="80" value="${esc(c.label || "")}"></div></div>
      <label style="display:flex;gap:6px;align-items:center;margin:0 0 10px"><input type="checkbox" id="mt-circ-inv-${i}" ${c.invert ? "checked" : ""}>${_t("meters.reverse_it_reads_negative_while_drawing")}</label>`).join("");
  },

  // The circuit rows as they are in the form now (before another is added, so nothing typed is lost).
  _keepCircuitRows() {
    const r = this.shadowRoot, v = (id) => ((r.getElementById(id) || {}).value || "").trim();
    this._meterCircuits = (this._meterCircuits || []).map((c, i) => ({ entity: v("mt-circ-" + i), label: v("mt-circ-name-" + i), invert: !!(r.getElementById("mt-circ-inv-" + i) || {}).checked }));
  },

  // The part of the form that depends on the kind of meter.
  async _renderMeterForm(kind) {
    const r = this.shadowRoot, k = this._meterCat.kinds[kind] || {}, d = this._meterDraft || {};
    const help = this._meterSolar && kind === "entities" ? _t("meters.pick_the_sensor_for_the_inverter_s") : k.setup_help ? esc(k.setup_help) : "";
    r.getElementById("mt-help").innerHTML = help ? `<p class="hint" style="font-size:13px;color:var(--secondary-text-color)">${help}</p>` : "";
    const box = r.getElementById("mt-form");
    if (NETWORK.includes(k.driver)) {     // read at an address: an Anker meter, an EZ1, an OpenDTU, a SolarFlow
      const conn = d.kind === kind ? d.connection || {} : {};
      const given = Object.fromEntries((d.kind === kind ? d.channels || [] : []).map((c) => [c.key, c]));
      this._meterChannels = k.channels.map((c) => ({ key: c.key, label: (given[c.key] || {}).label || c.label, role: (given[c.key] || c).role, invert: !!(given[c.key] || {}).invert }));
      const field = (f) => f.type === "password"
        ? `<div class="f"><label>${esc(f.label)}</label><input type="password" id="mc-${f.k}" autocomplete="new-password" value="" placeholder="${conn.secret_saved ? _t("meters.saved_leave_empty_to_keep_it") : ""}"></div>`
        : `<div class="f"><label>${esc(f.label)}</label><input type="${f.type === "number" ? "number" : "text"}" id="mc-${f.k}" value="${esc(conn[f.k] ?? f.default ?? "")}">${f.k === "host" ? fixedIpHint() : ""}</div>`;
      box.innerHTML = `<div class="three">${k.connection.map(field).join("")}</div>
        ${this._meterChannels.map((c, i) => this._channelRow(i, c, esc(c.label), k.channels.every((x) => x.role === "solar") ? ["solar", "none"] : null)).join("")}
        ${k.driver === "anker_meter" && k.channels.length > 1 ? hint(_t("meters.ct1_is_normally_the_grid_connection")) : ""}`;
      return;
    }
    if (k.driver === "x1_meter") {        // the X1's own meter: pick the X1; read through it, so no address
      const x1s = (this.data.devices || []).filter((x) => x.kind === "anker_x1"), was = ((d.kind === kind ? d.connection : null) || {}).battery;
      if (was && !x1s.some((x) => x.device_id === was)) x1s.unshift({ device_id: was, name: _t("meters.not_found_now", { p0: was }) });     // never another X1 instead (#973)
      const given = Object.fromEntries((d.kind === kind ? d.channels || [] : []).map((c) => [c.key, c]));
      this._meterChannels = k.channels.map((c) => ({ key: c.key, label: (given[c.key] || {}).label || c.label, role: (given[c.key] || c).role, invert: !!(given[c.key] || {}).invert }));
      if (!x1s.length) { box.innerHTML = `<div class="err">${_t("meters.there_is_no_anker_x1_in")}</div>`; return; }
      const pick = was;
      box.innerHTML = `<div class="f"><label for="mc-battery">${_t("meters.the_x1_it_is_wired_to")}</label><select id="mc-battery">${x1s.map((x) => `<option value="${esc(x.device_id)}" ${x.device_id === pick ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></div>
        ${this._meterChannels.map((c, i) => this._channelRow(i, c, esc(c.label))).join("")}`;
      if (!r.getElementById("mt-name").value) r.getElementById("mt-name").value = _t("meters.name_meter", { name: (x1s.find((x) => x.device_id === pick) || x1s[0]).name });
      return;
    }
    if (kind === "shelly") {
      this._meterChannels = [];          // until the Shelly's own are listed: never another kind's channels
      box.innerHTML = `<div class="hint" style="font-size:13px;color:var(--secondary-text-color)">${_t("meters.looking_for_shelly_meters_in_home")}</div>`;
      let devs = [];
      try { devs = ((await this._hass.callWS({ type: "homepower/meter/shelly" })) || {}).devices || []; }
      catch (e) { box.innerHTML = `<div class="err">${esc(U.errText(e))}</div>`; return; }
      const kindNow = r.getElementById("mt-kind");
      if (!kindNow || kindNow.value !== kind || !box.isConnected) return;      // another kind picked (or the form closed) meanwhile
      // the one it reads is not there now (disabled, say): it stays, with its channels as saved, never another Shelly instead (#973)
      if (d.kind === kind && d.ha_device && (d.channels || []).length && !devs.some((x) => x.device_id === d.ha_device))
        devs = [{ device_id: d.ha_device, name: _t("meters.not_found_now", { p0: d.name }), channels: d.channels }, ...devs];
      this._shellyDevs = devs;
      if (!devs.length) { box.innerHTML = `<div class="err">${_t("meters.no_shelly_meter_found_add_it")}</div>`; this._meterChannels = []; return; }
      const pick = d.ha_device && devs.some((x) => x.device_id === d.ha_device) ? d.ha_device : devs[0].device_id;
      box.innerHTML = `<div class="f"><label>${_t("meters.shelly")}</label><select id="mt-shelly">${devs.map((x) => `<option value="${esc(x.device_id)}" ${x.device_id === pick ? "selected" : ""}>${esc(x.name)}${x.model ? " (" + esc(x.model) + ")" : ""}</option>`).join("")}</select></div><div id="mt-chans"></div>`;
      this._renderShellyChannels(pick);
      return;
    }
    // any other meter: a grid sensor, a solar sensor, a house sensor and circuits, any of them
    const saved = d.kind === kind ? d.channels || [] : [];
    const by = Object.fromEntries(saved.filter((c) => c.role !== "circuit").map((c) => [c.role, c]));
    this._meterChannels = null;
    this._meterCircuits = saved.filter((c) => c.role === "circuit").map((c) => ({ entity: c.entity, label: c.label, invert: !!c.invert }));
    const opts = (sel) => this._meterSensorOpts(sel);
    const limit = `<div class="two" style="margin-top:10px"><div class="f"><label for="mt-limit">${_t("meters.output_limit_of_that_solar_inverter")}</label><select id="mt-limit">${this._meterLimitOpts(d.kind === kind ? d.limit_entity || "" : "")}</select></div>
        <div class="f"><label for="mt-rated">${_t("meters.its_most_output_w_needed_for")}</label><input type="number" id="mt-rated" min="30" max="20000" value="${esc(d.kind === kind && d.rated_w ? d.rated_w : "")}"></div></div>
      ${hint(_t("meters.only_used_with_limit_plug_in"))}`;
    if (this._meterSolar) {     // a solar-only inverter: its output, and its limit; nothing else
      this._meterCircuits = [];
      box.innerHTML = `<div class="f"><label for="mt-solar">${_t("meters.its_output_sensor_w_kw_or")}</label><select id="mt-solar">${opts((by.solar || {}).entity || "")}</select></div>${limit}`;
      return;
    }
    box.innerHTML = `<div class="f"><label>${_t("meters.grid_connection_sensor_w_kw_or")}</label><select id="mt-grid">${opts((by.grid || {}).entity || "")}</select></div>
      <label style="display:flex;gap:6px;align-items:center;margin:4px 0 10px"><input type="checkbox" id="mt-grid-inv" ${(by.grid || {}).invert ? "checked" : ""}>${_t("meters.reverse_it_reads_while_exporting")}</label>
      <div class="f"><label>${_t("meters.solar_sensor_another_inverter_s_output")}</label><select id="mt-solar">${opts((by.solar || {}).entity || "")}</select></div>
      ${hint(_t("meters.either_one_is_enough_the_solar"))}
      <div class="f" style="margin-top:10px"><label for="mt-house">${_t("meters.house_use_sensor_the_house_s")}</label><select id="mt-house">${opts((by.house || {}).entity || "")}</select></div>
      <label style="display:flex;gap:6px;align-items:center;margin:4px 0 10px"><input type="checkbox" id="mt-house-inv" ${(by.house || {}).invert ? "checked" : ""}>${_t("meters.reverse_it_reads_negative_while_the")}</label>
      ${limit}
      <div id="mt-circs"></div><button class="btn sm" data-act="add-circuit-meter"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${_t("meters.add_a_circuit")}</button>
      ${hint(_t("meters.a_meter_that_measures_the_house"))}`;
    this._renderCircuitRows();
  },

  _renderShellyChannels(devId) {
    const r = this.shadowRoot, dev = (this._shellyDevs || []).find((x) => x.device_id === devId), d = this._meterDraft || {};
    if (!dev) return;
    const saved = Object.fromEntries((d.ha_device === devId ? d.channels || [] : []).map((c) => [c.entity, c]));
    this._meterChannels = dev.channels.map((c) => ({ ...c, ...(saved[c.entity] ? { role: saved[c.entity].role, invert: !!saved[c.entity].invert, label: saved[c.entity].label || c.label } : {}) }));
    r.getElementById("mt-chans").innerHTML = this._meterChannels.map((c, i) => this._channelRow(i, c, `${esc(c.label)} <span>${esc(c.entity)}</span>`)).join("")
      + hint(_t("meters.a_three_phase_total_is_the"));
    if (!r.getElementById("mt-name").value) r.getElementById("mt-name").value = dev.name;
  },

  _collectMeter() {
    const r = this.shadowRoot, v = (id) => ((r.getElementById(id) || {}).value || "").trim(), kind = v("mt-kind"), k = this._meterCat.kinds[kind] || {};
    const name = v("mt-name");
    const out = { meter_id: this._meterEditing || slug(name) || "meter_" + Date.now().toString(36), name, kind, channels: [] };
    if (k.driver === "anker_meter") {
      out.connection = { host: v("mc-host"), port: +v("mc-port") || 502, unit_id: v("mc-unit_id") === "0" ? 0 : +v("mc-unit_id") || 1 };
      const old = (this._meterDraft || {}).connection || {};
      if (old.serial && old.host === out.connection.host) out.connection.serial = old.serial;
    } else if (NETWORK.includes(k.driver)) {
      const port = (k.connection.find((f) => f.k === "port") || {}).default;
      out.connection = { host: v("mc-host"), port: +v("mc-port") || port };
      const old = (this._meterDraft || {}).connection || {};
      if (old.host === out.connection.host) for (const f of ["serial", "mac"]) if (old[f]) out.connection[f] = old[f];   // its identity (#503)
      if (k.connection.some((f) => f.k === "password")) out.connection.password = (r.querySelector("#mc-password") || {}).value || "";
    }
    if (k.driver === "x1_meter") out.connection = { battery: v("mc-battery") };
    if (this._meterChannels) {
      out.channels = this._meterChannels.map((c, i) => ({ ...(c.entity ? { entity: c.entity } : { key: c.key }), label: v("mt-lbl-" + i) || c.label, role: v("mt-role-" + i) || c.role, invert: !!(r.getElementById("mt-inv-" + i) || {}).checked }));
      if (kind === "shelly") out.ha_device = v("mt-shelly");
    } else {
      if (v("mt-grid")) out.channels.push({ entity: v("mt-grid"), label: _t("meters.grid_2"), role: "grid", invert: !!(r.getElementById("mt-grid-inv") || {}).checked });
      if (v("mt-solar")) out.channels.push({ entity: v("mt-solar"), label: _t("meters.solar_2"), role: "solar", invert: false });
      // (one chosen twice is sent as it is: the server refuses it and says which, #1141)
      if (v("mt-limit")) { out.limit_entity = v("mt-limit"); if (v("mt-rated")) out.rated_w = +v("mt-rated"); }
      if (v("mt-house")) out.channels.push({ entity: v("mt-house"), label: _t("meters.house_2"), role: "house", invert: !!(r.getElementById("mt-house-inv") || {}).checked });
      this._keepCircuitRows();
      for (const c of this._meterCircuits || []) {
        if (!c.entity && !c.label) continue;       // (named with no sensor yet: the server says so, #1142)
        const st = (this._hass && this._hass.states && this._hass.states[c.entity]) || null;
        out.channels.push({ entity: c.entity, label: c.label || (st && st.attributes && st.attributes.friendly_name) || c.entity, role: "circuit", invert: c.invert });
      }
    }
    return out;
  },

  async _testMeter() {
    const box = this.shadowRoot.getElementById("mt-test"), m = this._collectMeter();
    if (!m.name) m.name = "test";
    // an answer for a form closed meanwhile, or for another meter than is in it now, is not this meter's (#1075)
    const what = (x) => JSON.stringify({ ...x, meter_id: 0, name: "" });
    const asked = what(m), same = () => {
      if (!box.isConnected) return false;
      if (what(this._collectMeter()) === asked) return true;
      box.innerHTML = "";
      return false;
    };
    box.innerHTML = `<div class="hint" style="font-size:13px;color:var(--secondary-text-color);margin-top:8px">${this._meterSolar ? _t("meters.reading_the_inverter") : _t("meters.reading_the_meter")}</div>`;
    try {
      const r = await this._hass.callWS({ type: "homepower/meter/probe", meter: m });
      if (!same()) return;
      const ch = Object.entries(r.channels || {}).map(([key, w]) => { const c = m.channels.find((x) => x.key === key || x.entity === key) || {}; return `<span class="chip">${esc(c.label || key)} ${w == null ? "–" : fmtW(w)}</span>`; }).join("");
      const info = r.info || {};
      box.innerHTML = r.online
        ? `<div class="card" style="margin-top:8px;border-color:#16a34a"><b style="color:var(--hp-ok)">${_t("meters.reading")}</b>${info.model ? " · " + esc(info.model) : ""}${info.serial ? " · " + esc(info.serial) : ""}
          <div class="chips">${ch}${r.grid_w != null ? `<span class="chip">${_t("meters.grid", { p0: fmtW(Math.abs(r.grid_w)), p1: r.grid_w >= 0 ? _t("meters.import") : _t("meters.export") })}</span>` : ""}${r.solar_w != null ? `<span class="chip">${_t("meters.solar", { p0: fmtW(r.solar_w) })}</span>` : ""}${r.house_w != null ? `<span class="chip">${_t("meters.house", { p0: fmtW(r.house_w) })}</span>` : ""}</div>
          ${r.grid_w != null ? hint(_t("meters.check_the_grid_figure_says_import")) : ""}</div>`
        : `<div class="err">${_t("meters.no_reading_2", { p0: esc(r.error || (this._meterSolar ? _t("meters.the_inverter_did_not_answer") : _t("meters.the_meter_did_not_answer"))) })}</div>`;
      if (info.model && !this.shadowRoot.getElementById("mt-name").value) this.shadowRoot.getElementById("mt-name").value = info.model;
    } catch (e) { if (same()) box.innerHTML = `<div class="err">${this._meterSolar ? _t("meters.could_not_read_the_inverter", { p0: esc(U.errText(e)) }) : _t("meters.could_not_read_the_meter", { p0: esc(U.errText(e)) })}</div>`; }
  },

  // Clicks in the meters section and its form; true when the action was one of these.
  async _meterAct(act, t) {
    const id = t.dataset.id;
    switch (act) {
      case "find-meter": {
        if (this._meterScanning) return true;            // one scan at a time
        this._meterScanning = true; this._render();
        await this._loadFoundMeters(true);
        this._meterScanning = false; if (!this._modal) this._render(); return true;
      }
      case "pick-meter": {
        const f = (this._meterFound || [])[+t.dataset.i];
        if (f) this._meterModal({ ...f, meter_id: undefined, name: f.name }, true, this._solarOnly(f));
        return true;
      }
      case "add-meter": { const first = Object.keys(this._meterCat.kinds)[0]; this._meterModal({ kind: first, name: "", channels: [], connection: {} }, true, false); return true; }
      case "add-solar-meter": {           // plug-in solar: the first kind that reads one directly (an EZ1)
        const kinds = this._meterCat.kinds, first = Object.keys(kinds).find((id) => (kinds[id].channels || []).length && kinds[id].channels.every((c) => c.role === "solar")) || "entities";
        this._meterModal({ kind: first, name: "", channels: [], connection: {} }, true, true); return true;
      }
      case "edit-meter": { const m = (this.data.meters || []).find((x) => x.meter_id === id); if (m) this._meterModal(m, false, this._solarOnly(m)); return true; }
      case "test-meter": await this._testMeter(); return true;
      case "add-circuit-meter": this._keepCircuitRows(); this._meterCircuits.push({ entity: "", label: "", invert: false }); this._renderCircuitRows(); return true;
      case "save-meter": {
        const m = this._collectMeter();
        if (!m.name) { this._err(this._meterSolar ? _t("meters.give_the_inverter_a_name") : _t("meters.give_the_meter_a_name")); return true; }
        if (this._meterSolar && !m.channels.some((c) => c.role === "solar")) { this._err(_t("meters.pick_its_output_sensor")); return true; }
        if (!this._meterEditing) {
          if (U.sameName(this.data.meters, m.name)) { this._err(this._meterSolar ? _t("meters.a_meter_or_inverter_with_that") : _t("meters.a_meter_with_that_name_already")); return true; }
          m.meter_id = U.freeId(m.meter_id, (this.data.meters || []).map((x) => x.meter_id));
        } else if (!(await this._stillAsOpened("meters", "meter_id", this._meterEditing, m))) return true;
        if (!(await this._call({ type: "homepower/meter/save", meter: m, new: !this._meterEditing }))) return true;
        this._meterEditing = null;
        // one that is now of solar alone, or no longer, is on the other tab (#499): go there, where its card is
        if ((this.tab === "meters" || this.tab === "inverters") && this._solarOnly(m) !== (this.tab === "inverters")) this.tab = this._solarOnly(m) ? "inverters" : "meters";
        await this._reload(); await this._loadFoundMeters(false); this._formDone(t); return true;
      }
      case "del-meter":
        if (!confirm(this._meterSolar ? _t("meters.remove_this_solar_inverter_from_homepower") : _t("meters.remove_this_smart_meter_from_homepower"))) return true;
        if (!(await this._call({ type: "homepower/meter/delete", meter_id: id }))) return true;
        await this._reload(); await this._loadFoundMeters(false); this._formDone(t); return true;     // a removed meter can be offered again
    }
    return false;
  },

  _meterChange(t) {
    if (t.id === "mt-kind") { this.shadowRoot.getElementById("mt-test").innerHTML = ""; this._renderMeterForm(t.value); return true; }
    if (t.id === "mt-shelly") { this._renderShellyChannels(t.value); return true; }
    return false;
  },
  };
};
