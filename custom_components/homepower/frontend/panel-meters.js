/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   Smart meters: devices that measure the grid connection, solar from another inverter, the house's use or circuits, read but
   never controlled. A circuit is shown on the Sockets tab and the Flow chart as a socket is. */
export default (U) => {
  const { esc, fmtW, slug, _t, en } = U;
  const ROLE_LABEL = { grid: _t("meters.grid_connection_importing"), solar: _t("meters.solar_another_inverter"), house: _t("meters.house_use_all_of_it_after"),
    circuit: _t("meters.a_circuit_shown_as_a_socket"), none: _t("meters.not_used") };
  const hint = (t) => `<span class="hint" style="font-size:12px;color:var(--secondary-text-color)">${t}</span>`;
  return {
  get _meterCat() { return this.data.meter_catalogue || { kinds: {}, roles: ["grid", "solar", "house", "circuit", "none"] }; },

  // The Meters tab: smart meters, and the ones found by themselves.
  _meters() {
    const meters = this.data.meters || [], live = (this.live && this.live.meters) || {}, cat = this._meterCat.kinds;
    const head = `<div class="bar-actions"><h2>${_t("meters.smart_meters")}</h2><span style="display:flex;gap:8px"><button class="btn" data-act="find-meter" ${this._meterScanning ? "disabled" : ""}><ha-icon icon="mdi:magnify"></ha-icon>${this._meterScanning ? _t("meters.looking") : _t("meters.look_for_meters")}</button><button class="btn" data-act="add-meter"><ha-icon icon="mdi:plus"></ha-icon>${_t("meters.add_smart_meter")}</button></span></div>` + this._foundMeters();
    const ext = this.live && this.live.solar_ext_w != null
      ? `<p class="hint" style="font-size:13px;color:var(--secondary-text-color)">${_t("meters.solar_from_another_inverter_now_it", { p0: fmtW(this.live.solar_ext_w), p1: this.live.solar_ext_source ? ` (${esc(this.live.solar_ext_source)})` : "" })}</p>` : "";
    if (!meters.length) return head + ext + `<div class="card empty"><ha-icon icon="mdi:meter-electric-outline"></ha-icon><h3>${_t("meters.no_smart_meters_yet")}</h3>${_t("meters.a_meter_on_the_grid_connection")}<button class="btn pri" data-act="find-meter" ${this._meterScanning ? "disabled" : ""}>${this._meterScanning ? _t("meters.looking") : _t("meters.look_for_meters")}</button> <button class="btn" data-act="add-meter">${_t("meters.add_one_yourself")}</button></div>`;
    const cards = meters.map((m) => {
      const r = live[m.meter_id] || {}, k = cat[m.kind] || { label: m.kind };
      const state = r.pending ? `<span class="chip">${_t("meters.waiting_for_the_first_reading")}</span>`
        : r.online && r.error ? `<span class="chip warn" title="${esc(r.error)}">${_t("meters.missed_a_reading_showing_the_last")}</span>`      // held a minute
        : r.online ? `<span class="chip" style="color:var(--hp-ok)">${_t("meters.online")}</span>` : `<span class="chip bad">${_t("meters.no_reading", { p0: r.error ? ": " + esc(r.error) : "" })}</span>`;
      const chips = (r.online && (r.missing || []).length) ? [`<span class="chip bad">${_t("meters.no_reading_check_that_part_s", { p0: esc(r.missing.map((x) => ({ grid: _t("meters.part_grid"), solar: _t("meters.part_solar"), house: _t("meters.house_use"), circuit: _t("meters.part_circuit") }[x] || x)).join(_t("meters.part_or"))) })}</span>`] : [];
      if (r.grid_w != null) chips.push(`<span class="chip">${_t("meters.grid", { p0: fmtW(Math.abs(r.grid_w)), p1: r.grid_w >= 0 ? _t("meters.import") : _t("meters.export") })}</span>`);
      if (r.solar_w != null) chips.push(`<span class="chip"><ha-icon icon="mdi:solar-power" style="--mdc-icon-size:14px"></ha-icon>${_t("meters.solar", { p0: fmtW(r.solar_w) })}</span>`);
      if (r.house_w != null) chips.push(`<span class="chip"><ha-icon icon="mdi:home-lightning-bolt" style="--mdc-icon-size:14px"></ha-icon>${_t("meters.house", { p0: fmtW(r.house_w) })}</span>`);
      const chans = (m.channels || []).map((c) => `${esc(c.label || c.key)}: ${ROLE_LABEL[c.role] ? esc(ROLE_LABEL[c.role].split(" (")[0]) : esc(c.role)}${r.channels && r.channels[c.key] != null ? " · " + fmtW(r.channels[c.key]) : ""}`).join("<br>");
      const info = r.info || {};
      const via = m.kind === "anker_x1_meter" && (this.data.devices || []).find((d) => d.device_id === (m.connection || {}).battery);
      const details = this._meterDetails(info);
      return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="mdi:meter-electric"></ha-icon><b>${esc(m.name)}</b> ${state}</div>
        <div class="sub" style="font-size:13px;color:var(--secondary-text-color);margin-top:4px">${esc(info.model || k.label)}${info.serial ? " · " + esc(info.serial) : ""}${info.firmware ? _t("meters.firmware") + esc(info.firmware) : ""}${via ? _t("meters.read_through") + esc(via.name) : ""}<br>${chans}</div>
        <div class="chips">${chips.join("")}</div>${details}
        <div style="margin-top:12px"><button class="btn sm" data-act="edit-meter" data-id="${esc(m.meter_id)}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("meters.edit")}</button></div></div>`;
    }).join("");
    return head + ext + `<div class="grid g-cards">${cards}</div>`;
  },

  // Meters found by themselves (Shelly, Anker's and EcoFlow's integrations, Anker meters on the network), each one click to add.
  _foundMeters() {
    const found = this._meterFound || [];
    if (!found.length) return this._meterScanned ? `<p class="hint" style="font-size:13px;color:var(--secondary-text-color)">${_t("meters.no_other_meters_found_check_modbus")}</p>` : "";
    return `<div class="card" style="margin-bottom:12px"><b>${_t("meters.found")}</b> <span class="hint" style="font-size:13px;color:var(--secondary-text-color)">${_t("meters.not_read_by_homepower_yet_check")}</span>
      <div class="chips" style="margin-top:8px">${found.map((f, i) => `<button class="btn sm" data-act="pick-meter" data-i="${i}"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${esc(f.name)} <span style="opacity:.7">· ${esc(f.source)}</span></button>`).join("")}</div></div>`;
  },

  async _loadFoundMeters(scan) {
    try {
      const r = await this._hass.callWS({ type: "homepower/meter/found", scan });
      this._meterFound = (r && r.found) || [];
      if (scan) this._meterScanned = true;
    } catch (e) { if (scan) this._meterFound = []; }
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
    if (n(info.ct1_import_kwh) || n(info.ct1_export_kwh)) rows.push(_t("meters.meter_s_own_count", { p0: n(info.ct1_import_kwh) ? info.ct1_import_kwh.toFixed(1) + _t("meters.kwh_imported") : "", p1: n(info.ct1_import_kwh) && n(info.ct1_export_kwh) ? ", " : "", p2: n(info.ct1_export_kwh) ? info.ct1_export_kwh.toFixed(1) + _t("meters.kwh_exported") : "" }));
    return rows.length ? `<div class="sub mt-details" style="font-size:12px;color:var(--secondary-text-color);margin-top:6px">${rows.map(esc).join(" · ")}</div>` : "";
  },

  _meterModal(m, isNew) {
    const kinds = this._meterCat.kinds;
    this._meterDraft = { ...m, channels: (m.channels || []).map((c) => ({ ...c })) };
    this._meterEditing = isNew ? null : m.meter_id;
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("meters.smart_meter")}">
      <h2>${isNew ? _t("meters.add_smart_meter") : _t("meters.edit_smart_meter")}</h2>
      <p class="lead">${_t("meters.homepower_reads_the_meter_for_the")}</p>
      <h3>${_t("meters.1_which_meter")}</h3>
      <div class="f"><select id="mt-kind" aria-label="${_t("meters.which_meter")}">${Object.entries(kinds).map(([id, k]) => `<option value="${esc(id)}" ${id === m.kind ? "selected" : ""}>${esc(k.label)}</option>`).join("")}</select></div>
      <div id="mt-help"></div>
      <h3>${_t("meters.2_connect_and_what_each_part")}</h3>
      <div id="mt-form"></div>
      <div id="mt-test"></div>
      <h3>${_t("meters.3_name")}</h3>
      <div class="f"><label>${_t("meters.name")}</label><input type="text" id="mt-name" maxlength="80" value="${esc(m.name || "")}" placeholder="${_t("meters.e_g_house_meter")}"></div>
      <div class="err" id="m-err"></div>
      <div class="foot">${isNew ? "<span></span>" : `<button class="btn danger" data-act="del-meter" data-id="${esc(m.meter_id)}"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("meters.remove")}</button>`}
        <div class="r"><button class="btn" data-act="test-meter">${_t("meters.test")}</button><button class="btn" data-act="close">${_t("meters.cancel")}</button><button class="btn pri" data-act="save-meter">${_t("meters.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
    this._renderMeterForm(m.kind);
  },

  _roleSelect(id, role) {
    return `<select id="${id}" aria-label="${_t("meters.what_it_measures")}">${this._meterCat.roles.map((r) => `<option value="${r}" ${r === role ? "selected" : ""}>${esc(ROLE_LABEL[r] || r)}</option>`).join("")}</select>`;
  },

  _channelRow(i, c, labelHtml) {
    return `<div class="two mt-ch" data-i="${i}" style="align-items:end;margin-bottom:6px"><div class="f"><label>${labelHtml}</label>${this._roleSelect("mt-role-" + i, c.role)}</div>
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
    r.getElementById("mt-help").innerHTML = k.setup_help ? `<p class="hint" style="font-size:13px;color:var(--secondary-text-color)">${esc(k.setup_help)}</p>` : "";
    const box = r.getElementById("mt-form");
    if (k.driver === "anker_meter") {
      const conn = d.kind === kind ? d.connection || {} : {};
      const given = Object.fromEntries((d.kind === kind ? d.channels || [] : []).map((c) => [c.key, c]));
      this._meterChannels = k.channels.map((c) => ({ key: c.key, label: (given[c.key] || {}).label || c.label, role: (given[c.key] || c).role, invert: !!(given[c.key] || {}).invert }));
      box.innerHTML = `<div class="three">${k.connection.map((f) => `<div class="f"><label>${esc(f.label)}</label><input type="${f.type === "number" ? "number" : "text"}" id="mc-${f.k}" value="${esc(conn[f.k] ?? f.default ?? "")}"></div>`).join("")}</div>
        ${this._meterChannels.map((c, i) => this._channelRow(i, c, esc(c.label))).join("")}
        ${hint(_t("meters.ct1_is_normally_the_grid_connection"))}`;
      return;
    }
    if (k.driver === "x1_meter") {        // the X1's own meter: pick the X1; read through it, so no address
      const x1s = (this.data.devices || []).filter((x) => x.kind === "anker_x1");
      const given = Object.fromEntries((d.kind === kind ? d.channels || [] : []).map((c) => [c.key, c]));
      this._meterChannels = k.channels.map((c) => ({ key: c.key, label: (given[c.key] || {}).label || c.label, role: (given[c.key] || c).role, invert: !!(given[c.key] || {}).invert }));
      if (!x1s.length) { box.innerHTML = `<div class="err">${_t("meters.there_is_no_anker_x1_in")}</div>`; return; }
      const pick = ((d.kind === kind ? d.connection : null) || {}).battery;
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
      catch (e) { box.innerHTML = `<div class="err">${esc(e.message || e)}</div>`; return; }
      const kindNow = r.getElementById("mt-kind");
      if (!kindNow || kindNow.value !== kind || !box.isConnected) return;      // another kind picked (or the form closed) meanwhile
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
    box.innerHTML = `<div class="f"><label>${_t("meters.grid_connection_sensor_w_kw_or")}</label><select id="mt-grid">${opts((by.grid || {}).entity || "")}</select></div>
      <label style="display:flex;gap:6px;align-items:center;margin:4px 0 10px"><input type="checkbox" id="mt-grid-inv" ${(by.grid || {}).invert ? "checked" : ""}>${_t("meters.reverse_it_reads_while_exporting")}</label>
      <div class="f"><label>${_t("meters.solar_sensor_another_inverter_s_output")}</label><select id="mt-solar">${opts((by.solar || {}).entity || "")}</select></div>
      ${hint(_t("meters.either_one_is_enough_the_solar"))}
      <div class="f" style="margin-top:10px"><label for="mt-house">${_t("meters.house_use_sensor_the_house_s")}</label><select id="mt-house">${opts((by.house || {}).entity || "")}</select></div>
      <label style="display:flex;gap:6px;align-items:center;margin:4px 0 10px"><input type="checkbox" id="mt-house-inv" ${(by.house || {}).invert ? "checked" : ""}>${_t("meters.reverse_it_reads_negative_while_the")}</label>
      <div id="mt-circs"></div><button class="btn sm" data-act="add-circuit-meter"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${_t("meters.add_a_circuit")}</button>
      ${hint(_t("meters.a_meter_that_measures_the_house"))}`;
    this._renderCircuitRows();
  },

  _renderShellyChannels(devId) {
    const r = this.shadowRoot, dev = (this._shellyDevs || []).find((x) => x.device_id === devId), d = this._meterDraft || {};
    if (!dev) return;
    const saved = Object.fromEntries((d.ha_device === devId ? d.channels || [] : []).map((c) => [c.entity, c]));
    this._meterChannels = dev.channels.map((c) => ({ ...c, ...(saved[c.entity] ? { role: saved[c.entity].role, invert: !!saved[c.entity].invert, label: saved[c.entity].label || c.label } : {}) }));
    r.getElementById("mt-chans").innerHTML = this._meterChannels.map((c, i) => this._channelRow(i, c, `${esc(c.label)} <span style="opacity:.7">${esc(c.entity)}</span>`)).join("")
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
    }
    if (k.driver === "x1_meter") out.connection = { battery: v("mc-battery") };
    if (this._meterChannels) {
      out.channels = this._meterChannels.map((c, i) => ({ ...(c.entity ? { entity: c.entity } : { key: c.key }), label: v("mt-lbl-" + i) || c.label, role: v("mt-role-" + i) || c.role, invert: !!(r.getElementById("mt-inv-" + i) || {}).checked }));
      if (kind === "shelly") out.ha_device = v("mt-shelly");
    } else {
      if (v("mt-grid")) out.channels.push({ entity: v("mt-grid"), label: _t("meters.grid_2"), role: "grid", invert: !!(r.getElementById("mt-grid-inv") || {}).checked });
      if (v("mt-solar") && v("mt-solar") !== v("mt-grid")) out.channels.push({ entity: v("mt-solar"), label: _t("meters.solar_2"), role: "solar", invert: false });
      const taken = () => new Set(out.channels.map((c) => c.entity));
      if (v("mt-house") && !taken().has(v("mt-house"))) out.channels.push({ entity: v("mt-house"), label: _t("meters.house_2"), role: "house", invert: !!(r.getElementById("mt-house-inv") || {}).checked });
      this._keepCircuitRows();
      for (const c of this._meterCircuits || []) {
        if (!c.entity || taken().has(c.entity)) continue;
        const st = (this._hass && this._hass.states && this._hass.states[c.entity]) || null;
        out.channels.push({ entity: c.entity, label: c.label || (st && st.attributes && st.attributes.friendly_name) || c.entity, role: "circuit", invert: c.invert });
      }
    }
    return out;
  },

  async _testMeter() {
    const box = this.shadowRoot.getElementById("mt-test"), m = this._collectMeter();
    if (!m.name) m.name = "test";
    box.innerHTML = `<div class="hint" style="font-size:13px;color:var(--secondary-text-color);margin-top:8px">${_t("meters.reading_the_meter")}</div>`;
    try {
      const r = await this._hass.callWS({ type: "homepower/meter/probe", meter: m });
      const ch = Object.entries(r.channels || {}).map(([key, w]) => { const c = m.channels.find((x) => x.key === key || x.entity === key) || {}; return `<span class="chip">${esc(c.label || key)} ${w == null ? "–" : fmtW(w)}</span>`; }).join("");
      const info = r.info || {};
      box.innerHTML = r.online
        ? `<div class="card" style="margin-top:8px;border-color:#16a34a"><b style="color:var(--hp-ok)">${_t("meters.reading")}</b>${info.model ? " · " + esc(info.model) : ""}${info.serial ? " · " + esc(info.serial) : ""}
          <div class="chips">${ch}${r.grid_w != null ? `<span class="chip">${_t("meters.grid", { p0: fmtW(Math.abs(r.grid_w)), p1: r.grid_w >= 0 ? _t("meters.import") : _t("meters.export") })}</span>` : ""}${r.solar_w != null ? `<span class="chip">${_t("meters.solar", { p0: fmtW(r.solar_w) })}</span>` : ""}${r.house_w != null ? `<span class="chip">${_t("meters.house", { p0: fmtW(r.house_w) })}</span>` : ""}</div>
          ${r.grid_w != null ? hint(_t("meters.check_the_grid_figure_says_import")) : ""}</div>`
        : `<div class="err">${_t("meters.no_reading_2", { p0: esc(r.error || _t("meters.the_meter_did_not_answer")) })}</div>`;
      if (info.model && !this.shadowRoot.getElementById("mt-name").value) this.shadowRoot.getElementById("mt-name").value = info.model;
    } catch (e) { box.innerHTML = `<div class="err">${_t("meters.could_not_read_the_meter", { p0: esc(e.message || e) })}</div>`; }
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
        if (f) this._meterModal({ ...f, meter_id: undefined, name: f.name }, true);
        return true;
      }
      case "add-meter": { const first = Object.keys(this._meterCat.kinds)[0]; this._meterModal({ kind: first, name: "", channels: [], connection: {} }, true); return true; }
      case "edit-meter": { const m = (this.data.meters || []).find((x) => x.meter_id === id); if (m) this._meterModal(m, false); return true; }
      case "test-meter": await this._testMeter(); return true;
      case "add-circuit-meter": this._keepCircuitRows(); this._meterCircuits.push({ entity: "", label: "", invert: false }); this._renderCircuitRows(); return true;
      case "save-meter": {
        const m = this._collectMeter();
        if (!m.name) { this._err(_t("meters.give_the_meter_a_name")); return true; }
        if (!this._meterEditing && (this.data.meters || []).some((x) => x.meter_id === m.meter_id)) { this._err(_t("meters.a_meter_with_that_name_already")); return true; }
        if (!(await this._call({ type: "homepower/meter/save", meter: m, new: !this._meterEditing }))) return true;
        this._meterEditing = null;
        await this._reload(); await this._loadFoundMeters(false); this._closeModal(); return true;
      }
      case "del-meter":
        if (!confirm(_t("meters.remove_this_smart_meter_from_homepower"))) return true;
        if (!(await this._call({ type: "homepower/meter/delete", meter_id: id }))) return true;
        await this._reload(); await this._loadFoundMeters(false); this._closeModal(); return true;     // a removed meter can be offered again
    }
    return false;
  },

  _meterChange(t) {
    if (t.id === "mt-kind") { this._renderMeterForm(t.value); return true; }
    if (t.id === "mt-shelly") { this._renderShellyChannels(t.value); return true; }
    return false;
  },
  };
};
