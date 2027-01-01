/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class). */
// "a|b(c|d)|e" as [a, b(c|d), e]: the choices of a pattern, not those within brackets
const topAlternatives = (rx) => {
  const out = [""]; let deep = 0, esc = false;
  for (const ch of rx || "") {
    if (ch === "|" && !deep && !esc) { out.push(""); continue; }
    if (!esc && (ch === "(" || ch === ")")) deep += ch === "(" ? 1 : -1;
    esc = !esc && ch === "\\"; out[out.length - 1] += ch;
  }
  return out.filter(Boolean);
};

export default (U) => {
  const { MODES, SERIES, DAYS, esc, fmtW, fmtKwh, slug, CSS, _t, en, fixedIpHint } = U;
  return {
  // ---- inverters tab (#499): inverters with a battery, then solar-only ones (plug-in solar) ---------------------------
  _inverters() {
    return `<h2>${_t("batteries.inverters")}</h2>` + this._batteryCards() + this._solarInverters();
  },

  _batteryCards() {
    const head = `<div class="bar-actions"><h3>${_t("batteries.with_a_battery")}</h3><button class="btn pri" data-act="add-battery"><ha-icon icon="mdi:plus"></ha-icon>${_t("batteries.add_battery")}</button></div>`;
    if (!this.data.devices.length) return head + `<div class="card empty"><ha-icon icon="mdi:home-battery-outline"></ha-icon><h3>${_t("batteries.no_batteries_yet")}</h3>${_t("batteries.homepower_connects_or_reads")}<button class="btn pri" data-act="add-battery">${_t("batteries.add_your_first_battery")}</button></div>`;
    const cards = this.data.devices.map((d, i) => {
      const r = this._reading(d);
      return `<div class="card"><div class="bat">${this._ring(r.soc, 80)}<div class="info">
        <div class="nm"><span class="who"><span class="dot" style="background:${this._color(i)}"></span><span>${esc(d.name)}</span></span> ${this._socketIcon((this.live.devices || {})[d.device_id])}${this._linkChip(r)}</div>
        <div class="sub" style="font-size:13px;color:var(--secondary-text-color);margin-top:4px">${d.max_discharge_w > 0 ? _t("batteries.modes_in_out_min_soc", { p0: esc(this._profile(d.kind).label), p1: (d.supported_modes || []).map((m) => (MODES[m] || {}).label).join(", "), p2: fmtKwh(d.capacity_wh), p3: fmtW(d.max_charge_w), p4: fmtW(d.max_discharge_w), min_soc: d.min_soc }) : _t("batteries.modes_in_min_soc", { p0: esc(this._profile(d.kind).label), p1: (d.supported_modes || []).map((m) => (MODES[m] || {}).label).join(", "), p2: fmtKwh(d.capacity_wh), p3: fmtW(d.max_charge_w), min_soc: d.min_soc })}</div>${this._packsSummary(d, r.lv || {})}</div></div>${this._reserveBlock(d, r.soc)}
        <div style="margin-top:12px;display:flex;flex-wrap:wrap;gap:8px;align-items:center"><button class="btn sm" title="${_t("batteries.move_earlier")}" data-act="move-battery" data-dir="-1" data-id="${esc(d.device_id)}" ${i === 0 ? "disabled" : ""}><ha-icon icon="mdi:arrow-left" style="--mdc-icon-size:16px"></ha-icon></button><button class="btn sm" title="${_t("batteries.move_later")}" data-act="move-battery" data-dir="1" data-id="${esc(d.device_id)}" ${i === this.data.devices.length - 1 ? "disabled" : ""}><ha-icon icon="mdi:arrow-right" style="--mdc-icon-size:16px"></ha-icon></button><button class="btn sm" title="${_t("batteries.all_settings_and_readings")}" data-act="battery-details" data-id="${esc(d.device_id)}"><ha-icon icon="mdi:cog" style="--mdc-icon-size:16px"></ha-icon>${_t("batteries.details")}</button><button class="btn sm" data-act="edit-battery" data-id="${esc(d.device_id)}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("batteries.edit")}</button>
          ${d.control_enabled === false && (d.supported_modes || []).length === 1 ? "" : `<button class="btn sm" data-act="toggle-control" data-id="${esc(d.device_id)}" data-on="${d.control_enabled === false ? 1 : 0}">${d.control_enabled === false ? _t("batteries.allow_control") : _t("batteries.stop_control_monitor_only")}</button>`}</div>${this._trialBlock(d)}</div>`;
    }).join("");
    return head + `<div class="grid g-cards">${cards}</div>`;
  },

  // The battery packs a battery reports (an X1's modules: each one's charge, health and temperature), or the capacity it reports
  // with its expansion batteries (a Solarbank); and a word when that is not the capacity HomePower is set to.
  _packsSummary(d, lv) {
    const packs = lv.packs || [];
    const kwh = packs.length ? packs.reduce((s, p) => s + (p.capacity_kwh || 0), 0) || lv.rated_kwh : lv.rated_kwh;
    if (!packs.length && !kwh) return "";
    const sub = (html) => `<div class="sub" style="font-size:13px;color:var(--secondary-text-color);margin-top:4px">${html}</div>`;
    const off = kwh && d.capacity_wh && Math.abs(kwh * 1000 - d.capacity_wh) > 0.15 * d.capacity_wh
      ? sub(`<span style="color:var(--hp-warn)">${_t("batteries.capacity_differs", { p0: fmtKwh(kwh * 1000), p1: fmtKwh(d.capacity_wh) })}</span>`) : "";
    if (!packs.length) return sub(_t("batteries.rated_capacity_reported", { p0: fmtKwh(kwh * 1000) })) + off;
    const models = [...new Set(packs.map((p) => p.model).filter(Boolean))].join(", ");
    const lows = packs.map((p) => p.temp_min_c).filter((x) => x != null), highs = packs.map((p) => p.temp_max_c).filter((x) => x != null);
    const temps = lows.length || highs.length ? _t("batteries.pack_temps", { lo: Math.min(...(lows.length ? lows : highs)), hi: Math.max(...(highs.length ? highs : lows)) }) : "";
    const head = [_t("batteries.packs_installed", { n: packs.length }), esc(models), kwh ? fmtKwh(kwh * 1000) : "", temps].filter(Boolean).join(" · ");
    const chips = packs.map((p) => {
      const tip = [p.model, p.soh != null ? _t("batteries.pack_health", { p0: p.soh }) : "", this._packStatus(p.status),
        this._packTemp(p)].filter(Boolean).join(" · ");
      return `<span class="chip" title="${esc(tip)}">${_t("batteries.pack_chip", { n: p.n, p0: p.soc != null ? Math.round(p.soc) + "%" : "–" })}</span>`;
    }).join(" ");
    return sub(`<b>${_t("batteries.battery_packs")}</b>: ${head}<div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:4px">${chips}</div>`) + off;
  },

  // A pack's temperatures: its coldest and warmest (an X1's), or the one it reports (a Zendure pack's warmest cell).
  _packTemp(p) {
    const lo = p.temp_min_c ?? p.temp_max_c, hi = p.temp_max_c ?? p.temp_min_c;
    if (lo == null) return "";
    return lo === hi ? _t("batteries.pack_temp", { p0: lo }) : _t("batteries.pack_temps", { lo, hi });
  },

  _packStatus(s) {
    const words = { charging: _t("batteries.pack_charging"), discharging: _t("batteries.pack_discharging"), standby: _t("batteries.pack_standby"),
      sleep: _t("batteries.pack_sleep"), "SOC/SOH correction": _t("batteries.pack_correction"), heating: _t("batteries.pack_heating") };
    return s ? words[s] || esc(s) : "";
  },

  // The details sheet's table: one row per pack, everything it reports (serials too: what a warranty claim asks for).
  _packsTable(lv) {
    const packs = lv.packs || [];
    if (!packs.length) return "";
    const pw = (w) => (w == null ? "" : Math.abs(w) < 20 ? _t("details.idle") : (w > 0 ? _t("batteries.pack_charging") : _t("batteries.pack_discharging")) + " " + fmtW(Math.abs(w)));
    const c = (v, unit = "") => (v == null ? "" : esc(String(v)) + unit);
    const rows = packs.map((p) => `<tr><th>${p.n}</th><td>${c(p.model)}</td><td>${p.capacity_kwh != null ? fmtKwh(p.capacity_kwh * 1000) : ""}</td>
      <td>${c(p.soc != null ? Math.round(p.soc) : null, "%")}</td><td>${c(p.soh, "%")}</td><td>${this._packStatus(p.status)}</td>
      <td>${c(p.voltage_v != null ? p.voltage_v.toFixed(1) : null, " V")}</td><td>${pw(p.power_w)}</td>
      <td>${this._packTemp(p)}</td><td>${c(p.software)}</td><td>${c(p.serial)}</td></tr>`).join("");
    return `<div class="tblw"><table class="tbl"><tr><th>${_t("batteries.pack")}</th><th>${_t("details.model")}</th><th>${_t("details.capacity")}</th><th>${_t("details.charge")}</th><th>${_t("batteries.pack_health_head")}</th><th>${_t("details.status")}</th><th>${_t("batteries.pack_voltage")}</th><th>${_t("batteries.pack_power_now")}</th><th>${_t("details.temperature")}</th><th>${_t("details.software_version")}</th><th>${_t("batteries.pack_serial")}</th></tr>${rows}</table></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("batteries.packs_note")}</p>`;
  },

  // Guided first control (core/trial.py): offered to a monitor-only battery that can be controlled; while one runs, its step,
  // how far through it is and the steps so far, with buttons to end it.
  _trialBlock(d) {
    const t = (this.live.trials || {})[d.device_id], id = esc(d.device_id);
    const can = (d.supported_modes || []).length > 1;
    const offer = d.control_enabled === false && can ? `<div style="margin-top:8px;display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("batteries.try_control_in_steps")}</span><button class="btn sm" data-act="trial-start" data-id="${id}" data-days="1">${_t("batteries.trial_1_day")}</button><button class="btn sm" data-act="trial-start" data-id="${id}" data-days="7">${_t("batteries.trial_7_days")}</button></div>` : "";
    if (!t) return offer;
    const stage = { hold: _t("batteries.trial_stage_hold"), charge: t.mode === "discharge" ? _t("batteries.trial_stage_discharge", { p0: fmtW(t.power_w) }) : d.power_control === false ? _t("batteries.trial_stage_charge_own_rate") : _t("batteries.trial_stage_charge", { p0: fmtW(t.power_w) }), watch: _t("batteries.trial_stage_watch", { days: t.days }), passed: _t("batteries.trial_passed"), failed: _t("batteries.trial_failed"), stopped: _t("batteries.trial_stopped") }[t.stage] || esc(t.stage);
    const steps = (t.steps || []).map((x) => `<li>${x.ok ? "✓" : "✗"} ${esc(x.name)}: ${esc(x.detail)}</li>`).join("");
    const running = ["hold", "charge", "watch"].includes(t.stage);
    const bar = running ? `<div style="height:6px;border-radius:3px;background:var(--divider-color);margin:6px 0"><div style="height:6px;border-radius:3px;width:${Math.round((t.progress || 0) * 100)}%;background:var(--primary-color)"></div></div>` : "";
    const until = running && t.ends ? ` ${_t("batteries.trial_until", { p0: new Date(t.ends).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" })) })}` : "";
    const follow = running && t.followed_pct != null ? ` · ${_t("batteries.trial_followed", { p0: t.followed_pct })}` : "";
    const btns = running ? `<div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn sm" data-act="trial-stop" data-id="${id}" data-keep="1">${_t("batteries.trial_end_keep")}</button><button class="btn sm" data-act="trial-stop" data-id="${id}" data-keep="0">${_t("batteries.trial_end_hand_back")}</button></div>` : "";
    return `<div class="trial" style="margin-top:10px;border-top:1px solid var(--divider-color);padding-top:8px"><b>${_t("batteries.trial_of_control")}</b>: ${stage}${until}${follow}${t.reason ? ` <span class="sub">(${esc(t.reason)})</span>` : ""}${bar}${steps ? `<ul style="margin:4px 0;padding-left:18px;font-size:12px">${steps}</ul>` : ""}${btns}</div>${running ? "" : offer}`;
  },

  get _cat() { return this.data.catalogue || { profiles: [], drivers: {}, vendors: {} }; },

  _profile(id) { return this._cat.profiles.find((p) => p.id === id) || this._cat.profiles.find((p) => p.id === "custom") || { driver: "entities", label: id, vendor: _t("batteries.other"), notes: "" }; },

  _spec(pid) { return this._cat.drivers[this._profile(pid).driver] || { entities: [], mode_map: [], modes: [], connection: [] }; },

  _entityOptions(domains, platform) {
    const st = this._hass.states, en = this._hass.entities || {};
    let ids = Object.keys(st).filter((e) => domains.includes(e.split(".")[0]));
    const mine = platform ? ids.filter((e) => en[e] && en[e].platform === platform) : [];
    if (mine.length) ids = mine;
    return ids.sort().map((e) => `<option value="${esc(e)}">${esc(st[e].attributes.friendly_name || "")}</option>`).join("");
  },

  // A field's list of entities, empty until the field is entered (#796): with a few thousand entities, a full list for each
  // field on the page made the Settings tab take seconds to draw on a phone.
  _entityList(id, domains) { return `<datalist id="${id}" data-dom="${domains.join(",")}"></datalist>`; },

  _fillEntityList(input) {
    const id = input && input.getAttribute && input.getAttribute("list"), dl = id && this.shadowRoot.getElementById(id);
    if (dl && dl.dataset.dom && !dl.childElementCount && this._hass) dl.innerHTML = this._entityOptions(dl.dataset.dom.split(","));
  },

  _batteryModal(d, isNew) {
    const cat = this._cat;
    const vendors = [...new Set(cat.profiles.map((p) => p.vendor))];
    const profOpts = vendors.map((v) => `<optgroup label="${esc(v)}">${cat.profiles.filter((p) => p.vendor === v).map((p) => `<option value="${esc(p.id)}" ${p.id === d.kind ? "selected" : ""}>${esc(p.label)}</option>`).join("")}</optgroup>`).join("");
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("batteries.battery")}">
      <h2>${isNew ? _t("batteries.add_battery") : _t("batteries.edit_battery")}</h2><p class="lead">${_t("batteries.homepower_connects_to_your_battery_directly")}</p>
      <h3>${_t("batteries.1_which_battery")}</h3>
      <div class="f"><select id="b-kind" aria-label="${_t("batteries.which_battery")}">${profOpts}</select></div>
      <div id="b-notes"></div>
      <h3>${_t("batteries.2_connect")}</h3>
      <div id="b-conn"></div>
      <div id="b-test"></div>
      <h3>${_t("batteries.3_name")}</h3>
      <div class="f"><label>${_t("batteries.name")}</label><input type="text" id="b-name" maxlength="80" value="${esc(d.name)}" placeholder="${_t("batteries.e_g_garage_battery")}"></div>
      <p class="hint" style="font-size:13px;color:var(--secondary-text-color);margin:6px 0">${_t("batteries.capacity_power_limits_and_minimum_charge")}</p>
      <details ${isNew ? "" : "open"}><summary>${_t("batteries.limits_read_from_the_battery_override")}</summary>
        <div class="three"><div class="f"><label>${_t("batteries.capacity_wh")}</label><input type="number" id="b-cap" value="${d.capacity_wh ?? ""}" placeholder="${_t("batteries.from_the_battery")}"></div>
          <div class="f"><label>${_t("batteries.max_charge_w")}</label><input type="number" id="b-mc" value="${d.max_charge_w ?? ""}" placeholder="${_t("batteries.from_the_battery")}"></div>
          <div class="f"><label>${_t("batteries.max_discharge_w")}</label><input type="number" id="b-md" value="${d.max_discharge_w ?? ""}" placeholder="${_t("batteries.from_the_battery")}"></div></div>
        <div class="two"><div class="f"><label>${_t("batteries.minimum_soc")}</label><input type="number" id="b-min" min="0" max="100" value="${d.min_soc ?? ""}" placeholder="${_t("batteries.from_the_battery")}"></div>
          <div class="f"><label>${_t("batteries.priority_lower_gets_its_power_first")}</label><input type="number" id="b-prio" value="${d.priority ?? 0}"><span class="hint">${_t("batteries.priority_help")}</span></div></div>
        <div class="f"><label>${_t("batteries.does_this_battery_s_meter_measure")}</label><select id="b-gridmeter">${[["auto", _t("batteries.usual_for_this_model")], ["yes", _t("batteries.yes_it_sits_at_the_house")], ["no", _t("batteries.no_it_measures_only_itself_or")]].map(([v, l]) => `<option value="${v}" ${(d.grid_meter || "auto") === v ? "selected" : ""}>${l}</option>`).join("")}</select>
          <span class="hint">${_t("batteries.only_a_battery_that_measures_the")}</span></div>
        <label style="display:flex;gap:6px;align-items:center;margin:4px 0 10px"><input type="checkbox" id="b-backuphouse" ${d.backup_powers_house ? "checked" : ""}>${_t("batteries.its_backup_eps_sockets_power_the")}</label>
        <span class="hint" style="display:block;margin:-6px 0 10px">${_t("batteries.tick_this_if_the_house_is")}</span>
        <div id="b-heatbox" hidden><label style="display:flex;gap:6px;align-items:center;margin:4px 0 10px"><input type="checkbox" id="b-selfheats" ${d.self_heats ? "checked" : ""}>${_t("batteries.self_heats")}</label>
        <span class="hint" style="display:block;margin:-6px 0 10px">${_t("batteries.self_heats_hint")}</span></div>
        <div class="f"><label>${_t("batteries.solar_panels_attached_to_this_battery")}</label><select id="b-solar">${[["auto", _t("batteries.detect_automatically")], ["yes", _t("batteries.yes")], ["no", _t("batteries.no")]].map(([v, l]) => `<option value="${v}" ${(d.solar || "auto") === v ? "selected" : ""}>${l}</option>`).join("")}</select><span class="hint">${_t("batteries.solar_no_x1_hint")}</span></div>
        <div class="f"><label>${_t("batteries.role")}</label><select id="b-role"><option value="normal" ${d.role !== "reserve" ? "selected" : ""}>${_t("batteries.everyday_used_whenever_the_house_needs")}</option><option value="reserve" ${d.role === "reserve" ? "selected" : ""}>${_t("batteries.reserve_held_back_until_the_other")}</option></select>
          <span class="hint">${_t("batteries.a_reserve_battery_needs_control_allowed")}</span></div></details>
      <div id="b-ctlbox"><h3>${_t("batteries.4_control")}</h3>
      <label style="display:flex;gap:8px;align-items:flex-start"><input type="checkbox" id="b-control" ${d.control_enabled ? "checked" : ""} style="margin-top:3px"><span>${_t("batteries.let_homepower_send_commands_to_this")}</span></label></div>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot">${isNew ? "<span></span>" : `<button class="btn danger" data-act="del-battery" data-id="${esc(d.device_id)}"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("batteries.remove")}</button>`}
        <div class="r"><button class="btn" data-act="close">${_t("batteries.cancel")}</button><button class="btn pri" data-act="save-battery" data-id="${isNew ? "" : esc(d.device_id)}">${_t("batteries.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
    this._draft = d;
    this._renderProfile(d.kind, d, true);
  },

  // Rebuilds the parts of the battery form that depend on the chosen model.
  _renderProfile(pid, d, keepValues) {
    const r = this.shadowRoot, prof = this._profile(pid), spec = this._spec(pid), cat = this._cat;
    const conn = (keepValues && d.connection) || {};
    const vend = (cat.vendors[prof.vendor] || {}).regions;
    r.getElementById("b-notes").innerHTML = `<div class="sub" style="font-size:13px;color:var(--secondary-text-color);margin-top:6px">
      ${esc(prof.notes || "")}
      <div class="chips"><span class="chip">${_t("batteries.modes", { p0: (spec.modes || []).map((m) => (MODES[m] || {}).label).join(", ") })}</span></div>
      ${vend ? `<details><summary>${_t("batteries.regions_setup_notes")}</summary><p>${esc(vend)}</p></details>` : ""}</div>`;
    r.getElementById("b-test").innerHTML = "";
    r.getElementById("b-heatbox").hidden = prof.driver !== "anker_modbus";      // (only an Anker heats itself when asked, #689)
    r.getElementById("b-ctlbox").hidden = (spec.modes || []).length < 2;        // (read only: nothing to allow, #944)
    const box = r.getElementById("b-conn");
    const help = spec.setup_help ? `<p class="hint" style="font-size:13px;color:var(--secondary-text-color);margin:0 0 6px">${esc(spec.setup_help)}</p>` : "";
    if (prof.driver === "anker_modbus") {
      box.innerHTML = `${help}
        <div class="f"><button class="btn" data-act="scan-anker"><ha-icon icon="mdi:radar" style="--mdc-icon-size:16px"></ha-icon>${_t("batteries.scan_my_network")}</button><div id="b-scan"></div></div>
        <div class="three"><div class="f" style="grid-column:span 2"><label>${_t("batteries.battery_ip_address")}</label><input type="text" id="c-host" value="${esc(conn.host || "")}" placeholder="192.168.1.50">${fixedIpHint()}</div>
          <div class="f"><label>${_t("batteries.port")}</label><input type="number" id="c-port" value="${conn.port || 502}"></div></div>
        <input type="hidden" id="c-unit_id" value="${conn.unit_id || 1}">
        <button class="btn" data-act="test-battery"><ha-icon icon="mdi:lan-check" style="--mdc-icon-size:16px"></ha-icon>${_t("batteries.test_connection")}</button>`;
    } else if (prof.driver === "ecoflow_modbus") {
      box.innerHTML = `${help}
        <div class="three"><div class="f" style="grid-column:span 2"><label>${_t("batteries.battery_ip_address")}</label><input type="text" id="c-host" value="${esc(conn.host || "")}" placeholder="192.168.1.50">${fixedIpHint()}</div>
          <div class="f"><label>${_t("batteries.port")}</label><input type="number" id="c-port" value="${conn.port || 502}"></div></div>
        <input type="hidden" id="c-unit_id" value="${conn.unit_id || 1}">
        <div class="f"><label><input type="checkbox" id="c-reverse_sign" ${conn.reverse_sign ? "checked" : ""}> ${_t("batteries.reverse_the_charge_discharge_sign")}</label><span class="hint">${_t("batteries.only_if_test_control_charges_when")}</span></div>
        <button class="btn" data-act="test-battery"><ha-icon icon="mdi:lan-check" style="--mdc-icon-size:16px"></ha-icon>${_t("batteries.test_connection")}</button>`;
    } else if (spec.form === "fields") {        // a battery described by its connection fields alone (#450-#468)
      const field = (f) => {
        const val = conn[f.k] != null && conn[f.k] !== "" ? conn[f.k] : (prof[f.k] != null ? prof[f.k] : f.default != null ? f.default : "");
        const lab = `<label>${esc(f.label)}${f.req && f.type !== "select" ? " *" : ""}</label>`;
        if (f.type === "select") return `<div class="f">${lab}<select id="c-${f.k}">${f.options.map((o) => `<option value="${esc(o.value)}" ${String(o.value) === String(val) ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select></div>`;
        if (f.type === "bool") return `<div class="f"><label><input type="checkbox" id="c-${f.k}" ${conn[f.k] ? "checked" : ""}> ${esc(f.label)}</label></div>`;
        if (f.type === "password") return `<div class="f">${lab}<input type="password" id="c-${f.k}" value="" placeholder="${conn.secret_saved ? _t("batteries.saved_leave_blank_to_keep") : ""}" autocomplete="new-password"></div>`;
        return `<div class="f">${lab}<input type="${f.type === "number" ? "number" : "text"}" id="c-${f.k}" value="${esc(String(val))}"${f.k === "host" ? ' placeholder="192.168.1.50"' : ""}>${f.k === "host" ? fixedIpHint() : ""}</div>`;
      };
      box.innerHTML = `${help}
        <div class="two">${spec.connection.map(field).join("")}</div>
        <button class="btn" data-act="test-battery"><ha-icon icon="mdi:lan-check" style="--mdc-icon-size:16px"></ha-icon>${_t("batteries.test_connection")}</button>`;
    } else if (prof.driver === "ecoflow_stream") {
      const regions = spec.connection[0].options;
      box.innerHTML = `${help}
        <div class="f"><label>${_t("batteries.region")}</label><select id="c-region">${regions.map((o) => `<option value="${o.value}" ${(conn.region || "eu") === o.value ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select></div>
        <div class="two"><div class="f"><label>${_t("batteries.access_key")}</label><input type="text" id="c-access_key" value="${esc(conn.access_key || "")}" autocomplete="off"></div>
          <div class="f"><label>${_t("batteries.secret_key")}</label><input type="password" id="c-secret_key" value="" placeholder="${conn.secret_saved ? _t("batteries.saved_leave_blank_to_keep") : ""}" autocomplete="new-password"></div></div>
        <div class="f"><button class="btn" data-act="find-eco"><ha-icon icon="mdi:magnify" style="--mdc-icon-size:16px"></ha-icon>${_t("batteries.find_my_batteries")}</button></div>
        <div class="f"><label>${_t("batteries.battery_2")}</label><select id="c-sn">${conn.sn ? `<option value="${esc(conn.sn)}" selected>${esc(conn.sn)}</option>` : `<option value="">${_t("batteries.press_find_my_batteries_first")}</option>`}</select></div>
        <button class="btn" data-act="test-battery"><ha-icon icon="mdi:lan-check" style="--mdc-icon-size:16px"></ha-icon>${_t("batteries.test_connection")}</button>`;
    } else if (prof.driver === "modbus_generic") {
      const mp = conn.map || prof.preset_map || {};
      box.innerHTML = `${help}
        <div class="three"><div class="f" style="grid-column:span 2"><label>${_t("batteries.device_ip_address")}</label><input type="text" id="c-host" value="${esc(conn.host || "")}" placeholder="192.168.1.60">${fixedIpHint()}</div>
          <div class="f"><label>${_t("batteries.port")}</label><input type="number" id="c-port" value="${conn.port || 502}"></div></div>
        <div class="f"><label>${_t("batteries.modbus_unit_id")}</label><input type="number" id="c-unit_id" value="${conn.unit_id ?? prof.default_unit ?? 1}"></div>
        <div class="f"><label>${_t("batteries.register_map_json")}</label><textarea id="c-map" rows="9" style="font-family:monospace;font-size:12px;width:100%;padding:8px;border-radius:8px;border:1px solid var(--divider-color);background:var(--secondary-background-color);color:var(--primary-text-color)">${esc(JSON.stringify(mp, null, 2))}</textarea>
          <span class="hint">${_t("batteries.needs_at_least_soc_and_power")}</span></div>
        <button class="btn" data-act="test-battery"><ha-icon icon="mdi:lan-check" style="--mdc-icon-size:16px"></ha-icon>${_t("batteries.test_connection")}</button>`;
    } else {
      const ent = (keepValues && d.entities) || {};
      const en = this._hass.entities || {}, dv = this._hass.devices || {};
      const used = new Set(Object.values(en).map((e) => e.device_id));     // (once: going through them for each device froze the page for seconds, #934)
      const devs = Object.values(dv).filter((x) => used.has(x.id));
      box.innerHTML = `${help}
        ${devs.length ? `<div class="f"><label>${_t("batteries.auto_fill_from_a_device")}</label><select id="b-devsel"><option value="">${_t("batteries.choose_a_device")}</option>${devs.map((x) => `<option value="${esc(x.id)}">${esc(x.name_by_user || x.name || x.id)}</option>`).join("")}</select></div>` : ""}
        ${spec.entities.map((f) => `<div class="f"><label>${esc(f.label)}${f.req ? " *" : ""}</label><input type="text" id="e-${f.k}" list="dl-${f.k}" value="${esc(ent[f.k] || "")}" placeholder="${f.domains[0]}.…" autocomplete="off">${this._entityList(`dl-${f.k}`, f.domains)}</div>`).join("")}
        ${spec.fixed_sign ? "" : `<label style="display:flex;gap:8px;align-items:center;margin-top:8px"><input type="checkbox" id="b-invchk" ${(keepValues ? d.invert_power : spec.sign_flipped) ? "checked" : ""}>${_t("batteries.power_sensor_reports_discharging_as_positive")}</label>`}
        ${spec.mode_map.length ? `<h3>${_t("batteries.mode_names")}</h3><div class="two">${spec.mode_map.map((m) => `<div class="f"><label>${esc(m.label)}${m.optional ? _t("batteries.optional") : ""}</label><select id="mm-${m.k}"></select></div>`).join("")}</div>` : ""}`;
      this._pendingModes = (keepValues && d.mode_map) || {}; this._pendingEnts = ent;
      this._fillModeSelects(pid);
    }
  },

  _fillModeSelects(pid) {
    const r = this.shadowRoot, spec = this._spec(pid || r.getElementById("b-kind").value);
    for (const m of spec.mode_map || []) {
      const sel = r.getElementById("mm-" + m.k);
      if (!sel) continue;
      const eid = (r.getElementById("e-" + m.entity) || {}).value;
      const st = this._hass.states[eid];
      const opts = (st && st.attributes.options) || [];
      // what is picked stays, but not the names of an entity that is no longer the one chosen (#1041)
      const was = sel.value || (this._pendingModes || {})[m.k] || "", saved = (this._pendingEnts || {})[m.entity] === eid;
      const cur = saved || !opts.length || opts.includes(was) ? was : "";
      const all = [...new Set([...opts, ...(cur && !opts.includes(cur) ? [cur] : [])])];
      const guess = cur || (m.rx ? all.find((o) => new RegExp(m.rx, "i").test(o)) : "") || "";
      sel.innerHTML = `<option value="">${m.optional ? _t("batteries.not_used") : all.length ? _t("batteries.choose") : _t("batteries.pick_the_select_entity_first")}</option>` + all.map((o) => `<option value="${esc(o)}" ${o === guess ? "selected" : ""}>${esc(o)}</option>`).join("");
    }
  },

  _autofill(devId) {
    const r = this.shadowRoot, pid = r.getElementById("b-kind").value;
    const ens = this._hass.entities || {};
    const ents = Object.values(ens).filter((e) => e.device_id === devId).map((e) => e.entity_id);
    for (const f of this._spec(pid).entities) {
      const cands = ents.filter((e) => f.domains.includes(e.split(".")[0]));
      const name = (e) => `${e} ${(this._hass.states[e] || { attributes: {} }).attributes.friendly_name || ""}`;
      // the words in order, best first ("Percentage charged" before "Battery charged"), and nothing whose unit cannot be right (#1043)
      const unit = (e) => ((this._hass.states[e] || {}).attributes || {}).unit_of_measurement;
      const fits = (e) => !unit(e) || (f.k === "soc" ? unit(e) === "%" : !f.domains.includes("sensor") || /^[mkM]?W$/.test(unit(e)));
      const best = topAlternatives(f.rx).map((rx) => cands.find((e) => fits(e) && new RegExp(rx, "i").test(name(e)))).find(Boolean);
      if (best) r.getElementById("e-" + f.k).value = best;
    }
    this._fillModeSelects(pid);
  },

  _collectBattery(origId) {
    const r = this.shadowRoot, v = (id) => (r.getElementById(id) || {}).value || "", pid = v("b-kind"), prof = this._profile(pid), spec = this._spec(pid);
    const name = v("b-name").trim();
    const out = {
      device_id: origId || slug(name) || "battery_" + Date.now().toString(36),
      name, kind: pid,
      capacity_wh: v("b-cap"), max_charge_w: v("b-mc"), max_discharge_w: v("b-md"), min_soc: v("b-min"), priority: v("b-prio"), role: (r.getElementById("b-role") || {}).value || "normal", solar: (r.getElementById("b-solar") || {}).value || "auto", grid_meter: (r.getElementById("b-gridmeter") || {}).value || "auto", backup_powers_house: !!(r.getElementById("b-backuphouse") || {}).checked, self_heats: prof.driver === "anker_modbus" && !!(r.getElementById("b-selfheats") || {}).checked,
      control_enabled: !!(r.getElementById("b-control") || {}).checked && !(r.getElementById("b-ctlbox") || {}).hidden,
    };
    if (prof.driver === "entities" || spec.form === "entities") {
      out.invert_power = !!(r.getElementById("b-invchk") || {}).checked;
      out.entities = Object.fromEntries(spec.entities.map((f) => [f.k, v("e-" + f.k).trim()]));
      out.mode_map = Object.fromEntries(spec.mode_map.map((m) => [m.k, v("mm-" + m.k)]));
    } else {
      out.connection = this._collectConnection(prof, spec);
    }
    return out;
  },

  _collectConnection(prof, spec) {
    const r = this.shadowRoot, v = (k) => (r.getElementById("c-" + k) || {}).value || "";
    const c = Object.fromEntries(spec.connection.map((f) => [f.k, v(f.k).trim()]));
    if (prof.driver === "modbus_generic") { c.port = +c.port || 502; c.unit_id = c.unit_id === "0" ? 0 : +c.unit_id || 1; c.map = v("map"); }
    if (prof.driver === "anker_modbus") { c.port = +c.port || 502; c.unit_id = +c.unit_id || 1; }
    if (spec.form === "fields") {
      for (const f of spec.connection) {
        const el = r.getElementById("c-" + f.k) || {};
        if (f.type === "number") c[f.k] = el.value === "0" ? 0 : +el.value || f.default || 0;
        else if (f.type === "bool") c[f.k] = !!el.checked;
        else if (f.type === "password") c[f.k] = el.value || "";
      }
    }
    if (prof.driver === "ecoflow_modbus") { c.port = +c.port || 502; c.unit_id = +c.unit_id || 1; c.reverse_sign = !!(r.getElementById("c-reverse_sign") || {}).checked; }
    return c;
  },

  async _scanAnker() {
    const box = this.shadowRoot.getElementById("b-scan");
    box.innerHTML = `<div class="hint" style="font-size:13px;color:var(--secondary-text-color);margin-top:6px">${_t("batteries.scanning_your_network_this_can_take")}</div>`;
    try {
      const { found } = await this._hass.callWS({ type: "homepower/discover/anker" });
      box.innerHTML = found.length
        ? `<div class="chips" style="margin-top:8px">${found.map((f) => `<button class="btn sm" data-act="pick-host" data-host="${esc(f.host)}" data-port="${f.port}">${esc(f.host)} · ${esc(f.model || _t("batteries.anker_battery"))} · ${Math.round(f.soc)}%</button>`).join("")}</div>`
        : `<div class="hint" style="font-size:13px;color:var(--secondary-text-color);margin-top:6px">${_t("batteries.nothing_found_check_modbus_tcp_is")}</div>`;
    } catch (e) { box.innerHTML = `<div class="err">${esc(U.errText(e))}</div>`; }
  },

  async _findEco() {
    const r = this.shadowRoot, v = (k) => r.getElementById("c-" + k).value.trim();
    if (!v("access_key") || !v("secret_key")) return this._err(_t("batteries.enter_the_access_key_and_secret"));
    this._err("");
    const list = r.getElementById("c-sn");
    try {
      const { devices } = await this._hass.callWS({ type: "homepower/discover/ecoflow", region: v("region"), access_key: v("access_key"), secret_key: v("secret_key") });
      if (!list.isConnected) return;                 // (another form, or type, meanwhile)
      list.innerHTML = devices.length
        ? devices.map((d) => `<option value="${esc(d.sn)}">${esc(d.name)} (${esc(d.sn)})${d.online ? "" : _t("batteries.offline")}</option>`).join("")
        : `<option value="">${_t("batteries.no_batteries_on_that_account")}</option>`;
    } catch (e) { if (list.isConnected) this._err(U.errText(e)); }
  },

  async _testBattery(origId) {
    const r = this.shadowRoot, box = r.getElementById("b-test");
    box.innerHTML = `<div class="hint" style="font-size:13px;color:var(--secondary-text-color);margin-top:8px">${_t("batteries.connecting")}</div>`;
    const d = this._collectBattery(origId), what = (x) => JSON.stringify([x.kind, x.connection]);
    // an answer for a form closed meanwhile, or for another type or address than is in it now, is not this battery's (#1067)
    const same = () => {
      if (!box.isConnected) return false;
      if (what(this._collectBattery(origId)) === what(d)) return true;
      box.innerHTML = "";
      return false;
    };
    try {
      const info = await this._hass.callWS({ type: "homepower/probe", device: { kind: d.kind, device_id: origId || "", connection: d.connection } });
      if (!same()) return;
      const p = info.power_w;
      box.innerHTML = `<div class="card" style="margin-top:8px;border-color:#16a34a"><b style="color:var(--hp-ok)">${_t("batteries.connected")}</b> · ${esc(info.model || "battery")}${info.serial ? " · " + esc(info.serial) : ""}
        <div class="chips">${info.capacity_wh ? `<span class="chip">${(info.capacity_wh / 1000).toFixed(1)} kWh</span>` : ""}<span class="chip">${_t("batteries.charge", { p0: info.soc != null ? Math.round(info.soc) + "%" : "–" })}</span>${info.max_charge_w || info.max_discharge_w ? `<span class="chip">${_t("batteries.up_to_w_in_w_out", { p0: info.max_charge_w || "?", p1: info.max_discharge_w || "?" })}</span>` : ""}<span class="chip">${p == null ? "–" : Math.abs(p) < 20 ? _t("batteries.idle") : (p > 0 ? _t("batteries.charging") : _t("batteries.discharging")) + fmtW(Math.abs(p))}</span>${info.grid_w != null ? `<span class="chip">${_t("batteries.grid", { p0: fmtW(Math.abs(info.grid_w)), p1: info.grid_w > 0 ? _t("batteries.import") : _t("batteries.export") })}</span>` : ""}${info.pv_w != null ? `<span class="chip">${_t("batteries.solar", { p0: fmtW(info.pv_w) })}</span>` : ""}</div></div>`;
      const fill = (id, val) => { const el = r.getElementById(id); if (el && !el.value && val) el.value = val; };
      fill("b-cap", info.capacity_wh); fill("b-mc", info.max_charge_w); fill("b-md", info.max_discharge_w); fill("b-min", info.min_soc);
      if (!r.getElementById("b-name").value && info.model) r.getElementById("b-name").value = info.model;
    } catch (e) { if (same()) box.innerHTML = `<div class="err">${_t("batteries.could_not_read_the_battery", { p0: esc(U.errText(e)) })}</div>`; }
  },

  };
};
