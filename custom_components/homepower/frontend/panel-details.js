/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   The battery details sheet: readings, HomePower's settings, the settings the battery lets you change, what it reports itself,
   its solar strings and the matching Home Assistant device. */
export default (U) => {
  const { MODES, SERIES, DAYS, esc, fmtW, fmtDMT, fmtDay, fmtKwh, slug, CSS, _t, en } = U;
  return {
  // The sheet for one battery: HomePower's settings, the live readings, the settings the battery lets you change (checked and sent by
  // the backend), what the battery itself reports (Anker's named registers, EcoFlow's values) and the Home Assistant device and its
  // controls. Opened from the cog on a battery card.
  // What it was told and why, and what happened, newest first (core/timeline.py); and its firmware changes (core/firmware.py).
  _timelineHtml(det) {
    if (!det) return "";
    const tl = det.timeline || [], fw = det.firmware || [];
    const when = (t) => (t ? new Date(t).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" })) : "");
    const inputs = (x) => Object.entries(x || {}).map(([k, v]) => `${esc(k.replace(/_/g, " "))} ${esc(v === true ? _t("details.yes_word") : String(v))}`).join(" · ");
    const rows = tl.map((e) => `<tr><th>${when(e.t)}</th><td>${e.kind === "decision" ? `<b>${esc(e.text)}</b>${Object.keys(e.inputs || {}).length ? `<br><small>${inputs(e.inputs)}</small>` : ""}` : esc(e.text)}</td></tr>`).join("");
    const fwh = fw.length ? `<p class="sub" style="font-size:12px">${_t("details.firmware_changes")}: ${fw.map((r) => esc(`${fmtDay(r[0])}: ${r[1]} → ${r[2]}`)).join(" · ")}</p>` : "";
    return `<h3>${_t("details.why_it_did_that")}</h3>${rows ? `<details><summary>${_t("details.timeline_entries", { length: tl.length })}</summary><div class="tblw"><table class="tbl">${rows}</table></div></details>` : `<p class="sub">${_t("details.nothing_recorded_yet")}</p>`}${fwh}`;
  },

  async _batteryDetails(id) {
    const d = this.data.devices.find((x) => x.device_id === id);
    if (!d) return;
    this._settingMsg = {}; this._haMsg = {};
    const mine = (this._detail = { d, dg: null, det: null });
    this._openModal(this._detailsHtml(d, null, null));
    const [dg, det] = await Promise.all([
      this._hass.callWS({ type: "homepower/diagnostics" }).then((r) => (r.devices || {})[id] || false).catch(() => false),
      this._hass.callWS({ type: "homepower/device/details", device_id: id }).catch((e) => ({ error: U.errText(e) })),
    ]);
    if (this._detail !== mine) return;      // another battery's sheet was opened while this one was loading
    this._detail = { d, dg, det };
    this._paintDetails();
  },

  // Draws the sheet again from what it already has, keeping the scroll position and which groups were open.
  _paintDetails() {
    const x = this._detail, box = this.shadowRoot.getElementById("modal");
    if (!x || !this._modal || !box || !this.shadowRoot.getElementById("bd-" + x.d.device_id)) return;
    const open = new Map([...box.querySelectorAll("details")].map((e) => [(e.querySelector("summary") || {}).textContent, e.open]));
    const top = (box.querySelector(".modal") || {}).scrollTop || 0;
    const typed = new Map([...box.querySelectorAll('input[id^="bs-"], select[id^="bs-"], input[id^="ha-"], select[id^="ha-"]')].map((e) => [e.id, e.value]));      // what was typed or chosen in the other boxes
    this._modalHtml(this._detailsHtml(x.d, x.dg, x.det));
    for (const e of box.querySelectorAll("details")) { const k = (e.querySelector("summary") || {}).textContent; if (open.has(k)) e.open = open.get(k); }
    for (const [id, v] of typed) { const e = box.querySelector('[id="' + id + '"]'); if (e && e.value !== v) e.value = v; }
    const m = box.querySelector(".modal"); if (m) m.scrollTop = top;
  },

  // The battery's own settings, as editors: a number, a choice or a switch each, with the vendor's limits; one that cannot be changed
  // right now shows why.
  _settingsHtml(d, det) {
    const list = (det && det.settings) || [];
    if (!list.length) return "";
    const id = esc(d.device_id), flash = this._settingMsg || {};
    const shown = (x) => (x.kind === "select" ? ((x.options.find((o) => o.value === x.value) || {}).label ?? x.value) : x.kind === "switch" ? (x.value ? _t("details.on") : _t("details.off")) : `${x.value}${x.unit ? " " + x.unit : ""}`);
    const row = (x) => {
      const k = esc(x.key), msg = flash[x.key] ? `<div class="${flash[x.key].err ? "err" : "sub"}" style="font-size:12px">${esc(flash[x.key].text)}</div>` : "";
      let ctl;
      if (x.kind === "info") ctl = esc(String(x.value));
      else if (x.locked) ctl = `${esc(shown(x))} <span class="chip warn">${_t("details.locked")}</span><div class="sub" style="font-size:12px;color:var(--secondary-text-color)">${esc(x.locked)}</div>`;
      else if (x.kind === "number") ctl = `<input type="number" id="bs-${k}" value="${esc(x.value)}" min="${x.min}" max="${x.max}" step="${x.step || 1}" style="width:96px"> ${esc(x.unit)} <button class="btn sm pri" data-act="setting-set" data-id="${id}" data-key="${k}">${_t("details.set")}</button> <span class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("details.to", { min: x.min, max: x.max })}</span>`;
      else if (x.kind === "select") ctl = `<select id="bs-${k}">${x.options.map((o) => `<option value="${esc(o.value)}" ${o.value === x.value ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select> <button class="btn sm pri" data-act="setting-set" data-id="${id}" data-key="${k}">${_t("details.set")}</button>`;
      else ctl = `${x.value ? _t("details.on") : _t("details.off")} <button class="btn sm" data-act="setting-set" data-id="${id}" data-key="${k}" data-value="${x.value ? 0 : 1}">${_t("details.turn", { p0: x.value ? _t("details.off_2") : _t("details.on_2") })}</button>`;
      return `<tr><th>${esc(x.label)}</th><td>${ctl}${x.hint && !x.locked && x.kind !== "info" ? `<div class="sub" style="font-size:12px;color:var(--secondary-text-color)">${esc(x.hint)}</div>` : ""}${msg}</td></tr>`;
    };
    // the backend names each setting's group in English (its key); the heading is shown in the panel's language
    return [["Controls", _t("details.controls")], ["Configuration", _t("details.configuration")]].map(([g, title]) => { const l = list.filter((x) => x.group === g); return l.length ? `<div style="margin-top:6px;font-weight:600">${title}</div><div><table class="tbl">${l.map(row).join("")}</table></div>` : ""; }).join("");
  },

  // Sends one change to the battery (the backend checks it against the vendor's own limits and rules first).
  async _applySetting(id, key, given) {
    const x = this._detail, s = ((x && x.det && x.det.settings) || []).find((q) => q.key === key);
    if (!s) return;
    const msg = (this._settingMsg ||= {});
    let value = given !== undefined ? given : (this.shadowRoot.getElementById("bs-" + key) || {}).value;
    if (s.kind === "switch") value = String(value) === "1";
    else {
      const typed = String(value ?? "").trim();      // a blank box is not 0
      value = typed === "" ? NaN : Number(typed);
      if (!Number.isFinite(value)) { msg[key] = { err: true, text: _t("details.enter_a_number") }; return this._paintDetails(); }
    }
    const what = s.kind === "select" ? ((s.options.find((o) => o.value === value) || {}).label ?? value) : s.kind === "switch" ? (value ? _t("details.on_2") : _t("details.off_2")) : `${value}${s.unit ? " " + s.unit : ""}`;
    if (!confirm(_t("details.change_on_to_this_is_sent", { label: s.label, name: x.d.name, what }))) return;
    msg[key] = { text: _t("details.sending") }; this._paintDetails();
    try {
      const r = await this._hass.callWS({ type: "homepower/device/setting", device_id: id, key, value });
      if ((r.settings || []).length) x.det.settings = x.det.settings.map((o) => r.settings.find((n) => n.key === o.key) || o);      // the new values, keeping any control the reply did not mention
      msg[key] = { text: r.pending ? _t("details.sent_ecoflow_s_cloud_applies_it") : _t("details.saved_the_battery_now_reports_this") };
    } catch (e) { msg[key] = { err: true, text: U.errText(e) }; }
    this._paintDetails();
  },

  // A control of the matching Home Assistant device, changed the way Home Assistant itself does it (its own services).
  async _haSet(eid, op) {
    const dom = eid.split(".")[0], el = this.shadowRoot.getElementById("ha-" + eid), msg = (this._haMsg ||= {});
    let service, data = { entity_id: eid };
    if (op === "number") { service = "set_value"; data.value = Number(el && el.value); if (!el || el.value === "" || !Number.isFinite(data.value)) { msg[eid] = { err: true, text: _t("details.enter_a_number") }; return this._paintDetails(); } }
    else if (op === "text") { service = "set_value"; data.value = el ? el.value : ""; }
    else if (op === "select") { service = "select_option"; data.option = el ? el.value : ""; }
    else if (op === "on" || op === "off") service = op === "on" ? "turn_on" : "turn_off";
    else if (op === "press") service = "press";
    else return;
    msg[eid] = { text: _t("details.sending") }; this._paintDetails();
    try { await this._hass.callService(dom, service, data); msg[eid] = { text: _t("details.sent") }; }
    catch (e) { msg[eid] = { err: true, text: U.errText(e) }; }
    this._paintDetails();
    setTimeout(() => this._paintDetails(), 1500);      // Home Assistant has the new state by then
  },

  // The Home Assistant device(s) that belong to this battery: the one its mapped entities sit on, else one whose serial
  // number or name matches. Returns [{dev, why}].
  _haDevicesFor(d, serial) {
    const hd = this._hass.devices || {}, en = this._hass.entities || {};
    const norm = (x) => String(x || "").trim().toLowerCase();
    const out = new Map();
    for (const eid of Object.values(d.entities || {})) {
      const e = en[eid];
      if (e && e.device_id && hd[e.device_id]) out.set(e.device_id, _t("details.found_by_its_entities"));
    }
    if (!out.size && serial) {
      for (const x of Object.values(hd)) if (norm(x.serial_number) === norm(serial)) out.set(x.id, _t("details.found_by_its_serial"));
    }
    if (!out.size) {
      const names = [norm(d.name), norm(this._profile(d.kind).label)].filter(Boolean);
      for (const x of Object.values(hd)) if (names.includes(norm(x.name_by_user || x.name))) out.set(x.id, _t("details.found_by_its_name"));
    }
    return [...out].map(([id, why]) => ({ dev: hd[id], why }));
  },

  _haDeviceHtml(dev, why) {
    const st = this._hass.states, en = Object.values(this._hass.entities || {}).filter((e) => e.device_id === dev.id);
    const nm = dev.name_by_user || dev.name || dev.id;
    const label = (e) => { const f = (st[e.entity_id] || { attributes: {} }).attributes.friendly_name || e.name || e.entity_id; return f.startsWith(nm) && f.length > nm.length ? f.slice(nm.length).trim() : f; };
    const cat = (e) => String(e.entity_category ?? "");
    const control = new Set(["number", "select", "switch", "button", "text", "time", "date", "datetime", "input_number", "input_select", "input_boolean"]);
    const row = (e) => {
      const s = st[e.entity_id], a = (s && s.attributes) || {};
      let v = s ? s.state : _t("details.not_available");
      if (a.unit_of_measurement && !["unavailable", "unknown"].includes(v)) v += " " + a.unit_of_measurement;
      const dom = e.entity_id.split(".")[0];
      const extra = [dom === "number" && a.min != null ? _t("details.to_2", { min: a.min, max: a.max, p0: a.step ? _t("details.step") + a.step : "" }) : "", dom === "select" && (a.options || []).length ? _t("details.options", { p0: a.options.join(", ") }) : ""].filter(Boolean).join(" · ");
      const unavailable = !s || ["unavailable", "unknown"].includes(s.state), id = esc(e.entity_id), m = (this._haMsg || {})[e.entity_id];
      let edit = "";
      if (!unavailable && ["number", "input_number"].includes(dom)) edit = `<input type="number" id="ha-${id}" value="${esc(s.state)}" ${a.min != null ? `min="${a.min}"` : ""} ${a.max != null ? `max="${a.max}"` : ""} step="${a.step || "any"}" style="width:96px"> <button class="btn sm pri" data-act="ha-set" data-op="number" data-eid="${id}">${_t("details.set")}</button>`;
      else if (!unavailable && ["select", "input_select"].includes(dom)) edit = `<select id="ha-${id}">${(a.options || []).map((o) => `<option value="${esc(o)}" ${o === s.state ? "selected" : ""}>${esc(o)}</option>`).join("")}</select> <button class="btn sm pri" data-act="ha-set" data-op="select" data-eid="${id}">${_t("details.set")}</button>`;
      else if (!unavailable && ["switch", "input_boolean"].includes(dom)) edit = `<button class="btn sm" data-act="ha-set" data-op="${s.state === "on" ? "off" : "on"}" data-eid="${id}">${_t("details.turn", { p0: s.state === "on" ? _t("details.off_2") : _t("details.on_2") })}</button>`;
      else if (!unavailable && dom === "button") edit = `<button class="btn sm" data-act="ha-set" data-op="press" data-eid="${id}">${_t("details.press")}</button>`;
      else if (!unavailable && ["text", "input_text"].includes(dom)) edit = `<input type="text" id="ha-${id}" value="${esc(s.state)}" style="width:160px"> <button class="btn sm pri" data-act="ha-set" data-op="text" data-eid="${id}">${_t("details.set")}</button>`;
      const shownValue = edit && ["number", "input_number", "select", "input_select", "text", "input_text"].includes(dom) ? "" : esc(v);
      return `<tr><th title="${esc(e.entity_id)}">${esc(label(e))}</th><td>${shownValue}${shownValue && edit ? " " : ""}${edit}${a.unit_of_measurement && edit && ["number", "input_number"].includes(dom) ? " " + esc(a.unit_of_measurement) : ""}${extra ? `<div class="sub" style="font-size:12px;color:var(--secondary-text-color)">${esc(extra)}</div>` : ""}${m ? `<div class="${m.err ? "err" : "sub"}" style="font-size:12px">${esc(m.text)}</div>` : ""}</td></tr>`;
    };
    const ctl = en.filter((e) => control.has(e.entity_id.split(".")[0]) || ["config", "1"].includes(cat(e)));
    const diag = en.filter((e) => !ctl.includes(e) && ["diagnostic", "2"].includes(cat(e)));
    const rest = en.filter((e) => !ctl.includes(e) && !diag.includes(e));
    const grp = (title, list, open) => (list.length ? `<details ${open ? "open" : ""} style="margin-top:6px"><summary>${title} (${list.length})</summary><table class="tbl">${list.sort((a, b) => label(a).localeCompare(label(b))).map(row).join("")}</table></details>` : "");
    return `<div class="sub" style="font-size:13px;color:var(--secondary-text-color);margin:4px 0">${_t("details.found_by", { p0: esc(nm), p1: dev.manufacturer ? " · " + esc(dev.manufacturer) : "", p2: dev.model ? " " + esc(dev.model) : "", p3: dev.sw_version ? _t("details.software") + esc(dev.sw_version) : "", p4: dev.hw_version ? _t("details.hardware") + esc(dev.hw_version) : "", p5: esc(why) })}</div>`
      + (en.length ? grp(_t("details.controls_and_settings"), ctl, true) + grp(_t("details.readings"), rest, true) + grp(_t("details.diagnostic"), diag, false) : `<div class="sub" style="font-size:13px;color:var(--secondary-text-color)">${_t("details.this_device_has_no_entities")}</div>`);
  },

  _detailsHtml(d, dg, det) {
    const id = d.device_id, r = this._reading(d), lv = r.lv || {}, prof = this._profile(d.kind);
    const when = (s) => (s ? new Date(s).toLocaleString(U.loc(), this._tzOpt()) : null);
    const yn = (v) => (v ? _t("details.yes") : _t("details.no"));
    const auto = (v) => (v === "yes" || v === "no" ? yn(v === "yes") : _t("batteries.detect_automatically"));      // (as its form says it, #960)
    const L = (lv.limits || null);
    const sent = d.control_enabled !== false && !this.data.paused;       // else nothing is sent to it: it is held at no limit and runs no schedule (#1247)
    const rows = (list) => `<table class="tbl">${list.filter(([, v]) => v != null && v !== "").map(([k, v]) => `<tr><th>${esc(k)}</th><td>${v}</td></tr>`).join("")}</table>`;
    const t = (v) => (v == null ? null : esc(String(v)));
    const w = (v) => (v == null ? null : fmtW(v));
    const p = r.power, A = (det && det.actual) || {}, settingsHtml = this._settingsHtml(d, det);
    const regv = (re) => { const x = ((det && det.registers) || []).find((q) => re.test(q.name)); return x ? x.value : null; };
    const info = [regv(/^model( name)?$/i), (regv(/^software version$/i) || lv.firmware) ? _t("details.software_2") + (regv(/^software version$/i) || lv.firmware) : null, det && det.serial ? _t("details.serial") + det.serial : null].filter(Boolean);
    const settings = rows([
      [_t("details.model"), esc(prof.label)], [_t("details.connects_through"), t(prof.driver)],
      [_t("details.capacity"), d.capacity_wh ? fmtKwh(d.capacity_wh) : null], [_t("details.max_charge"), d.max_charge_w ? fmtW(d.max_charge_w) : null], [_t("details.max_discharge"), d.max_discharge_w ? fmtW(d.max_discharge_w) : null],
      [_t("details.minimum_charge"), d.min_soc != null ? d.min_soc + "%" : null], [_t("details.priority"), t(d.priority)], [_t("details.role"), d.role === "reserve" ? _t("details.reserve") : _t("details.everyday")],
      [_t("details.solar_panels_attached"), auto(d.solar)], [_t("details.meter_measures_whole_house"), auto(d.grid_meter)],
      [_t("details.modes"), (d.supported_modes || []).map((m) => (MODES[m] || {}).label || m).join(", ")],
      [_t("details.homepower_may_send_commands"), yn(d.control_enabled !== false)],
      [_t("details.zero_import_battery"), this.data.settings.zero_import_device === id ? _t("details.yes") : null],
      ...Object.entries(d.entities || {}).filter(([, v]) => v).map(([k, v]) => [_t("details.entity", { k }), esc(v)]),
      ...Object.entries(d.mode_map || {}).filter(([, v]) => v).map(([k, v]) => [_t("details.mode_name", { k }), esc(v)]),
      ...(d.invert_power ? [[_t("details.power_sign_flipped"), _t("details.yes")]] : []),
    ]);
    const live = rows([
      [_t("details.status"), r.stale ? _t("details.readings_stale_showing_the_last_good") : r.online ? _t("details.online") : r.waiting ? _t("details.waiting_for_readings") : _t("details.offline")], [_t("details.why_offline"), !r.online && !r.waiting ? t(lv.offline_hint) : null],
      [_t("details.last_failure"), r.stale ? t(lv.stale_reason) : !r.online ? t(lv.offline_reason) : null], [_t("details.last_read"), r.stale || !r.online ? when(lv.last_read_ok) : null], [_t("details.charge"), r.soc != null ? Math.round(r.soc) + "%" : null],
      [_t("details.stored_energy"), r.soc != null && d.capacity_wh ? fmtKwh((r.soc / 100) * d.capacity_wh) : null],
      [_t("details.power"), p == null ? null : Math.abs(p) < 20 ? _t("details.idle") : (p > 0 ? _t("details.charging") : _t("details.discharging")) + fmtW(Math.abs(p))],
      [_t("details.solar_input"), lv.pv_w != null ? fmtW(lv.pv_w) : w(A.pv_w)],
      [_t("details.solar_from_another_inverter_its_paired"), A.pv_ext_w ? fmtW(A.pv_ext_w) : null], [_t("details.house_load"), w(A.load_w)],
      [_t("details.grid"), A.grid_w != null ? `${fmtW(Math.abs(A.grid_w))} ${A.grid_w > 0 ? _t("details.import") : A.grid_w < 0 ? _t("details.export") : ""}` : null],
      [_t("details.set_point_on_the_battery"), A.set_power_w != null ? fmtW(A.set_power_w) : null],
      [_t("details.target_charge_it_holds"), A.target_soc != null ? A.target_soc + "%" : null], [_t("details.reserve_it_holds"), A.reserve_soc != null ? A.reserve_soc + "%" : null],
      [_t("details.temperature"), lv.temp_c != null ? lv.temp_c.toFixed(1) + " °C" : null],
      [_t("details.software_version"), t(lv.firmware)], [_t("details.mode_it_reports"), t((MODES[lv.mode] || {}).label || lv.mode)],
      [_t("details.homepower_wants"), (() => {
        const plan = lv.desired_mode ? esc((MODES[lv.desired_mode] || {}).label || lv.desired_mode) + (lv.desired_power_w ? " " + fmtW(lv.desired_power_w) : "") : null;
        const idle = sent ? null : d.control_enabled === false ? _t("details.monitor_only") : _t("details.homepower_is_paused");   // then nothing is sent to it
        if (idle) return _t("details.nothing", { idle }) + (plan && lv.desired_mode !== "auto" ? ` ${_t("details.the_plan_would_say", { plan })}` : "");
        return plan || _t("details.nothing_the_battery_runs_itself");
      })()],
      [_t("details.because"), t(lv.reason)], [_t("details.why_idle"), lv.why && !lv.last_error ? esc(lv.why) : null],
      [_t("details.battery_s_own_limits"), L ? _t("details.charges_to_stops_discharging_at", { p0: L[0], p1: L[1], p2: L[3] ? _t("details.backup_reserve", { p0: L[2] }) : "" }) : null],
      [_t("details.charges_at_measured"), lv.measured_charge_w ? fmtW(lv.measured_charge_w) : null],
      [_t("details.grid_down"), lv.off_grid ? _t("details.yes") : null], [_t("details.protection_active"), lv.protected ? _t("details.yes") : null], [_t("details.soc_limit_reached"), lv.guard_held && sent ? _t("details.yes") : null],
      [_t("details.alarms"), (lv.alarms || []).length ? lv.alarms.map((x) => esc(x) + ((lv.alarm_help || {})[x] ? ` <span class="sub">${esc(lv.alarm_help[x])}</span>` : "")).join("<br>") : null],
      [_t("details.active_schedules"), (lv.active_schedules || []).length && sent ? esc(lv.active_schedules.join(", ")) : null],
      [_t("details.manual_override"), lv.override ? _t("details.until", { p0: esc((MODES[lv.override.mode] || {}).label || lv.override.mode), p1: when(lv.override.until) }) : null],
      [_t("details.last_write_failed"), t(lv.last_error)],
      [_t("details.charge_command"), lv.charge_verdict === "unreliable" ? _t("details.not_working_no_effect") : null],
      [_t("details.command_results"), (lv.traces || []).length ? (lv.traces || []).map((x) => esc(_t("details.peak_w", { p0: fmtDMT(x.at).replace("T", " "), mode: x.mode, p1: x.ok ? _t("details.reacted_after") + x.reaction_s + " s" : _t("details.no_effect"), peak_w: x.peak_w }))).join("<br>") : null],
      [_t("details.battery_id_for_actions"), `<code>${esc(id)}</code>`],
      [_t("details.settings_changed"), (lv.setting_changes || []).length ? lv.setting_changes.map((c) => esc(`${fmtDay(c.at)} ${c.key}: ${c.from} → ${c.to}`)).join("<br>") : null],
    ]);
    const loading = `<div class="sub" style="font-size:13px;color:var(--secondary-text-color)">${_t("details.loading")}</div>`;
    const none = (m) => `<div class="sub" style="font-size:13px;color:var(--secondary-text-color)">${m}</div>`;
    // What HomePower knows about the connection.
    let tech = dg === null ? loading : none(_t("details.not_available_2"));
    if (dg) {
      const conn = Object.entries(dg.connection || {}).filter(([k]) => k !== "map").map(([k, v]) => `${k}=${v}`).join("  ");
      const lc = dg.last_command;
      tech = rows([
        [_t("details.connection"), conn ? esc(conn) : null], [_t("details.last_good_read"), when(dg.last_read_ok) || _t("details.never")],
        [_t("details.32_bit_word_order"), t(dg.word_order)], [_t("details.driver_error"), t(dg.driver_error)],
        [_t("details.recent_dropouts"), (dg.recent_outages || []).length ? dg.recent_outages.slice().reverse().map((o) => esc(_t("details.silent_for", { at: fmtDay(o.at), p0: o.seconds >= 120 ? _t("panel.min", { p0: Math.round(o.seconds / 60) }) : o.seconds + " s" }))).join("<br>") : null],
        [_t("details.solar_readings_held_back"), dg.pv_readings_ignored ? _t("details.ecoflow_sometimes_reports_grid_charging_as", { pv_readings_ignored: dg.pv_readings_ignored }) : null],
        [_t("details.last_command"), lc ? _t("details.at", { p0: esc(lc.mode), p1: lc.power_w ? " " + fmtW(lc.power_w) : "", p2: esc(new Date(lc.at).toLocaleTimeString(U.loc(), this._tzOpt())), p3: esc(lc.result) }) : _t("details.none_yet")],
        [_t("details.unconfirmed_commands"), dg.unconfirmed ? dg.unconfirmed : null], [_t("details.holding_control"), dg.release_pending ? _t("details.yes") : null],
      ]);
    }
    // What the battery itself reports: Anker's named registers, or EcoFlow's values.
    let onBattery = det === null ? loading : "";
    if (det && det.error && !det.registers && !det.raw) onBattery = `<div class="err">${esc(det.error)}</div>`;
    else if (det) {
      if (det.error) onBattery += `<div class="err">${esc(det.error)}</div>`;
      const fmt = (x) => `${esc(x.value)}${x.unit ? " " + esc(x.unit) : ""}`;
      const tbl = (list) => `<table class="tbl">${list.map((x) => `<tr><th title="${typeof x.addr === "number" ? _t("details.register") + x.addr : esc(x.addr)}">${esc(x.name)}</th><td>${fmt(x)}${x.access === "RW" ? ` <span class="chip">${_t("details.can_be_changed")}</span>` : ""} ${x.addr !== "" && x.addr != null ? `<span class="sub" style="font-size:11px;color:var(--secondary-text-color)">${esc(x.addr)}</span>` : ""}</td></tr>`).join("")}</table>`;
      if (det.registers) {
        const groups = [["setting", _t("details.controls_and_settings"), true], ["live", _t("details.sensors"), true], ["alarm", _t("details.alarms"), true], ["info", _t("details.identity_and_diagnostics"), false], ["other", _t("details.other_values_the_battery_sent"), false]];
        const main = det.registers.filter((x) => !/^Pack \d+ /.test(x.name)), packs = det.registers.filter((x) => /^Pack \d+ /.test(x.name));
        for (const [k, title, open] of groups) {
          const l = main.filter((x) => x.kind === k);
          if (l.length) onBattery += `<details ${open ? "open" : ""} style="margin-top:6px"><summary>${title} (${l.length})</summary>${tbl(l)}</details>`;
        }
        const nums = [...new Set(packs.map((x) => x.name.match(/^Pack (\d+) /)[1]))];
        for (const n of nums) {
          const l = packs.filter((x) => x.name.startsWith(`Pack ${n} `)).map((x) => ({ ...x, name: x.name.replace(/^Pack \d+ /, "") }));
          onBattery += `<details style="margin-top:6px"><summary>${_t("details.battery_pack", { n, length: l.length })}</summary>${tbl(l)}</details>`;
        }
        if (det.registers.some((x) => typeof x.addr === "number")) onBattery += `<p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("details.names_are_from_anker_s_own")}</p>`;
        else onBattery += `<p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("details.names_and_units_follow_the_ecoflow")}</p>`;
      }
      if (!det.registers && det.raw && Object.keys(det.raw).length) onBattery += `<details style="margin-top:6px"><summary>${_t("details.every_value_the_battery_has_sent", { length: Object.keys(det.raw).length })}</summary><table class="tbl">${Object.entries(det.raw).sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => `<tr><th>${esc(k)}</th><td>${esc(typeof v === "object" && v !== null ? JSON.stringify(v) : String(v))}</td></tr>`).join("")}</table></details>`;
      if ((det.changes || []).length) onBattery += `<details style="margin-top:6px"><summary>${_t("details.settings_changed_lately", { length: det.changes.length })}</summary><table class="tbl">${det.changes.slice().reverse().map((c) => `<tr><th>${esc(fmtDay(c.at))}</th><td>${esc(c.key)}: ${esc(c.from)} → ${esc(c.to)}</td></tr>`).join("")}</table></details>`;
      // (read through Home Assistant entities: those are on its Home Assistant device; otherwise the battery sent nothing to show)
      if (!onBattery) onBattery = none(prof.driver === "entities" ? _t("details.homepower_reads_this_battery_through_home") : _t("details.nothing_from_the_battery_itself_yet"));
    }
    // The Home Assistant device that goes with it.
    let ha = "";
    try {
      const found = this._haDevicesFor(d, det && det.serial);
      ha = found.length ? found.map((f) => this._haDeviceHtml(f.dev, f.why)).join("") : none(_t("details.no_home_assistant_device_was_found"));
    } catch (e) { ha = none(_t("details.could_not_read_the_home_assistant")); }
    return `<div class="overlay" data-close-bg><div class="modal" role="dialog" aria-label="${_t("details.battery_details")}" id="bd-${esc(id)}" style="max-width:760px">
      <h2>${esc(d.name)} ${this._linkChip(r)}</h2>
      <div style="display:flex;gap:16px;align-items:center;margin-bottom:8px">${this._ring(r.soc, 80)}<div class="sub" style="font-size:13px;color:var(--secondary-text-color)">${esc(prof.label)}${info.length ? `<br>${info.map(esc).join(" · ")}` : ""}</div></div>
      <h3>${_t("details.readings_now")}</h3>${live}
      ${this._packsTable(lv) ? `<h3>${_t("batteries.battery_packs")}</h3>${this._packsTable(lv)}` : ""}
      <h3 style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">${_t("details.charge_level_last", { p0: this._durLabel(this._socMin()) })}<span class="durs" style="margin-left:auto">${this._socDurButtons()}</span></h3>${this._socChart([d], "soc-" + id)}
      ${this._pvHtml((det && det.pv) || lv.pv) ? `<h3>${_t("details.solar_strings")}</h3>${this._pvHtml((det && det.pv) || lv.pv)}` : ""}
      <h3>${_t("details.homepower_s_settings_for_it")}</h3>${settings}
      ${settingsHtml ? `<h3>${_t("details.settings_you_can_change")}</h3>${settingsHtml}` : ""}${det && det.settings_error ? `<div class="err">${esc(det.settings_error)}</div>` : ""}
      <h3>${_t("details.on_the_battery_itself")}</h3>${onBattery}${this._timelineHtml(det)}
      <h3>${_t("details.home_assistant_device")}</h3>${ha}
      <h3>${_t("details.connection")}</h3>${tech}
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="battery-details" data-id="${esc(id)}"><ha-icon icon="mdi:refresh" style="--mdc-icon-size:16px"></ha-icon>${_t("details.refresh")}</button><button class="btn" data-act="edit-battery" data-id="${esc(id)}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("details.edit")}</button><button class="btn pri" data-act="close">${_t("details.close")}</button></div></div>
    </div></div>`;
  },

  // An inverter's solar strings (Anker X1 PV1-PV8): live volts, amps and watts, a bar for each string's share of the power now,
  // and its health against its own usual share of a day's solar (see core/pv_health.py). Unused strings are left out.
  _pvHtml(pv) {
    if (!pv || !(pv.strings || []).length) return "";
    const used = pv.strings.filter((s) => s.state !== "unused");
    if (!used.length) return "";
    const total = used.reduce((a, s) => a + (s.watts || 0), 0);
    const STATE = { ok: [_t("details.ok"), ""], weak: [_t("details.weaker_than_usual"), "warn"], dead: [_t("details.not_producing"), "bad"], learning: [_t("details.learning"), ""] };
    const row = (s) => {
      const [label, cls] = STATE[s.state] || [s.state, ""];
      const share = total > 0 && s.watts != null ? Math.round((100 * s.watts) / total) : null;
      const live = s.watts != null ? `${fmtW(s.watts)} <span class="sub">(${s.volts} V × ${s.amps} A)</span>` : `<span class="sub">${_t("details.no_reading")}</span>`;
      const bar = share != null ? `<div title="${_t("details.of_the_solar_now", { share })}" style="height:6px;border-radius:3px;background:var(--divider-color,#ddd);margin-top:4px"><div style="height:6px;border-radius:3px;width:${share}%;background:var(--primary-color)"></div></div>` : "";
      const usual = s.usual_share != null ? (s.today_share != null ? _t("details.today_of_the_solar_usually", { p0: s.today_share + "%", usual_share: s.usual_share }) : _t("details.usually_of_the_solar", { usual_share: s.usual_share })) : _t("details.usual_share_not_known_yet_needs");
      return `<tr><th>${_t("details.pv", { string: s.string })}</th><td>${live}${bar}<div class="sub" style="font-size:12px">${esc(usual)}</div>${s.note ? `<div class="sub" style="font-size:12px">${esc(s.note)}</div>` : ""}</td><td><span class="chip ${cls}">${esc(label)}</span></td></tr>`;
    };
    return `<table class="tbl">${used.map(row).join("")}${pv.total_w != null ? `<tr><th>${_t("details.all_strings")}</th><td>${fmtW(pv.total_w)} <span class="sub">${_t("details.the_inverter_s_own_total")}</span></td><td></td></tr>` : ""}</table>`;
  },

  };
};
