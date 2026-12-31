/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class). */
export default (U) => {
  const { MODES, SERIES, DAYS, esc, fmtW, fmtDay, fmtDM, fmtKwh, slug, CSS, _t, en } = U;
  const WATCH_MISSES = 10;          // the register watch reads every 3 s: this many missed in a row end it
  return {
  // ---- diagnostics tab -----------------------------------------------------------
  _portScanCard() {
    const ps = this._ports || {}, rows = ps.results || [];
    let out = "";
    if (ps.error) out = `<div class="err">${esc(ps.error)}</div>`;
    else if (ps.busy) out = `<div class="sub">${ps.wide ? _t("diag.wide_scan_running_ports_1_to") : _t("diag.scanning_this_takes_a_few_seconds")}</div>`;
    else if (rows.length || ps.wide) {
      const wide = !!ps.wide, prev = ps.prev && !!ps.prev.wide === wide ? ps.prev : null, at = prev ? new Date(prev.at).toLocaleTimeString(U.loc(), this._tzOpt()) : "";
      const open = rows.filter((r) => r.state === "open");
      const sum = open.length ? `<b class="ok">${_t("diag.open_2", { length: open.length, p0: open.map((r) => r.port + (r.service ? " (" + esc(r.service) + ")" : "")).join(", ") })}</b>`
        : (wide ? `<b>${_t("diag.no_open_port_found")}</b>` : `<b>${_t("diag.nothing_is_listening_on_these_ports")}</b>`);
      let diff = "";
      if (prev) {
        const was = new Set(prev.results.filter((r) => r.state === "open").map((r) => r.port)), now = new Set(open.map((r) => r.port));
        const gained = [...now].filter((p) => !was.has(p)), lost = [...was].filter((p) => !now.has(p));
        diff = gained.length || lost.length ? `<div class="ok" style="margin-top:4px">${_t("diag.changed_since_the_scan_at", { at, p0: [...gained.map((p) => _t("diag.is_now_open", { p })), ...lost.map((p) => _t("diag.is_no_longer_open", { p }))].join("; ") })}</div>`
          : `<div class="sub" style="margin-top:4px">${_t("diag.no_change_since_the_scan_at", { at })}</div>`;
      }
      const c = ps.counts || {};
      const tally = wide ? `<div class="sub" style="font-size:12px;color:var(--secondary-text-color);margin-top:4px">${_t("diag.checked_ports_1_to_open_closed", { p0: (ps.total || 0).toLocaleString(U.loc(), this._tzOpt()), p1: c.open || 0, p2: (c.closed || 0).toLocaleString(U.loc(), this._tzOpt()), p3: (c["no answer"] || 0).toLocaleString(U.loc(), this._tzOpt()), p4: ps.complete === false ? `. <b class="bad">${_t("diag.incomplete_the_device_answered_too_slowly", { p0: (c.skipped || 0).toLocaleString(U.loc(), this._tzOpt()) })}</b>` : "." })}</div>` : "";
      const table = rows.length ? `<div class="tblw"><table class="tbl"><tr><th>${_t("diag.port")}</th><th>${_t("diag.service")}</th><th>${_t("diag.state")}</th><th>${_t("diag.it_says")}</th></tr>${rows.map((r) => `<tr><td>${r.port}</td><td>${esc(r.service)}</td><td class="${r.state === "open" ? "ok" : ""}">${r.state === "open" ? _t("diag.open") : esc(r.state)}</td><td>${esc(r.banner)}</td></tr>`).join("")}</table></div>` : "";
      out = `<p style="margin:8px 0 4px">${sum} <span class="sub" style="font-size:12px;color:var(--secondary-text-color)">(${esc(ps.address || ps.host)}${wide ? _t("diag.wide_scan") : ""})</span></p>${diff}${tally}${table}`;
    }
    return `<div class="card" style="margin-bottom:12px"><h2>${_t("diag.find_local_control_ports")}</h2>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin-top:0">${_t("diag.checks_whether_a_device_on_your")}</p>
      <div class="row2"><input type="text" id="ps-host" placeholder="192.168.1.50" value="${esc(ps.host || "")}" style="min-width:200px" aria-label="${_t("diag.device_ip_address")}">
      <button class="btn pri" data-act="scan-ports"${ps.busy ? " disabled" : ""}><ha-icon icon="mdi:lan-connect" style="--mdc-icon-size:16px"></ha-icon>${_t("diag.scan")}</button>
      <button class="btn" data-act="scan-ports-wide"${ps.busy ? " disabled" : ""} title="${_t("diag.checks_every_port_from_1_to")}"><ha-icon icon="mdi:radar" style="--mdc-icon-size:16px"></ha-icon>${_t("diag.wide_scan_1_10_000")}</button></div>${out}</div>`;
  },

  async _scanPorts(wide = false) {
    const host = ((this.shadowRoot.getElementById("ps-host") || {}).value || "").trim(), old = this._ports || {};
    if (!host) { this._ports = { ...old, host, busy: false, error: _t("diag.type_the_device_s_ip_address") }; return this._render(); }
    // the previous scan of the same kind of the same address, to show what changed
    const last = old.host === host && old.results ? { results: old.results, at: old.at, wide: !!old.wide } : (old.host === host ? old.prev : null);
    this._ports = { host, busy: true, wide, prev: last };
    this._render();
    const r = await this._call({ type: "homepower/scan_ports", host, wide }, (m) => { this._ports = { host, busy: false, wide, error: m, prev: last }; }, true);
    if (r) this._ports = { host, wide, results: r.results || [], address: r.address, counts: r.counts, total: r.total, complete: r.complete, at: Date.now(), prev: last };
    this._render();
  },

  // GitHub's "new issue" page with the versions and battery types filled in, for the user to finish and send. Only model names
  // from HomePower's own list go in: never a battery's name, address, serial number or key.
  // GitHub's "new issue" page for sharing a hardware report: the model names only; the user attaches the downloaded file.
  // The main results are in the text too, so they arrive even when attaching the file is forgotten (#1193).
  _hwIssueUrl(kinds, report) {
    const v = this.data.versions || {}, profiles = (this.data.catalogue || {}).profiles || [];
    const names = (kinds || []).map((k) => (profiles.find((p) => p.id === k) || {}).label || k);
    const results = ((report && report.batteries) || []).filter((b) => (kinds || []).includes(b.kind)).map((b) => {
      const test = b.control_test, bad = ((test && test.steps) || []).filter((s) => s.ok === false).map((s) => s.name);
      return en(`- ${(profiles.find((p) => p.id === b.kind) || {}).label || b.kind}: Test control ${!test ? "not run" : `${test.passed ? "passed" : "failed"}${bad.length ? ` (not: ${bad.join(", ")})` : ""}`}; `
        + `followed the plan ${b.followed_plan_pct == null ? "unknown" : `${b.followed_plan_pct}%`}${b.last_error ? `; last error: ${String(b.last_error).slice(0, 200)}` : ""}`);
    });
    // the issue is read by HomePower's maintainer: in English whatever the panel's language
    const title = en(`Hardware report: ${names.join(", ") || "battery"}`);
    const body = en(`Attach the hardware report file that was just downloaded (homepower-hardware-report-....json) by dragging it here.\n\n`
      + `**Batteries**\n${names.map((n) => `- ${n}`).join("\n")}\n\n- HomePower: ${v.homepower || "unknown"}\n- Home Assistant: ${v.home_assistant || "unknown"}\n\n`
      + (results.length ? `**Results**\n${results.join("\n")}\n\n` : "")
      + `Anything else worth knowing (the battery's app settings, anything odd you saw):\n`);
    return `https://github.com/raymondjstone/HomePower/issues/new?title=${encodeURIComponent(title)}&labels=hardware-report&body=${encodeURIComponent(body)}`;
  },

  _issueUrl() {
    const v = this.data.versions || {}, profiles = (this.data.catalogue || {}).profiles || [], count = new Map();
    for (const d of this.data.devices || []) {
      const label = (profiles.find((p) => p.id === d.kind) || {}).label || en("Unknown type");      // (for the maintainer: English)
      count.set(label, (count.get(label) || 0) + 1);
    }
    const batteries = en([...count].map(([label, n]) => `- ${label}${n > 1 ? ` x${n}` : ""}`).join("\n") || "- none added yet");
    const kinds = ((this.data.meter_catalogue || {}).kinds) || {};
    const listOf = (ms) => { const c = new Map(); for (const m of ms) { const l = (kinds[m.kind] || {}).label || m.kind; c.set(l, (c.get(l) || 0) + 1); }
      return [...c].map(([label, n]) => `- ${label}${n > 1 ? ` x${n}` : ""}`).join("\n"); };
    const meters = listOf((this.data.meters || []).filter((m) => !this._solarOnly(m)));
    const solar = listOf((this.data.meters || []).filter((m) => this._solarOnly(m)));      // plug-in solar: inverters, not meters (#499)
    const body = en(`### What happened\n\n\n### What you expected\n\n\n### Steps to reproduce\n\n\n---\n`
      + `- HomePower: ${v.homepower || "unknown"}\n- Home Assistant: ${v.home_assistant || (this._hass.config || {}).version || "unknown"}\n\n**Batteries**\n${batteries}\n`
      + (meters ? `\n**Smart meters**\n${meters}\n` : "") + (solar ? `\n**Solar-only inverters**\n${solar}\n` : ""));
    return `https://github.com/raymondjstone/HomePower/issues/new?body=${encodeURIComponent(body)}`;
  },

  // Which whole-house grid reading is right: each one against the reference (the Glow display, the supplier's own meter, when
  // there is one) over the last hour, with what to change for one that is off.
  _gridCompareCard() {
    const g = this.live.grid_compare || {};
    if (!(g.sources || []).length) return "";
    const rows = g.sources.map((x) => `<tr><td>${esc(x.name)}${x.key === g.reference ? ` <span class="chip">${_t("diag.reference")}</span>` : ""}</td><td>${fmtW(x.now_w)}</td><td>${fmtW(x.avg_w)}</td><td class="${x.key === g.reference ? "" : x.ok ? "ok" : x.agree_pct == null ? "" : "bad"}">${x.key === g.reference ? "–" : x.agree_pct == null ? "–" : x.agree_pct + "%"}</td><td>${esc(x.verdict)}</td></tr>`).join("");
    return `<div class="card" style="margin-bottom:16px"><h2><ha-icon icon="mdi:transmission-tower"></ha-icon>${_t("diag.which_grid_reading_is_right")}</h2>
      <div class="tblw"><table class="tbl"><tr><th>${_t("diag.reading")}</th><th>${_t("diag.now")}</th><th>${_t("diag.average_last_hour")}</th><th>${_t("diag.agrees_with_the_reference")}</th><th>${_t("diag.what_it_means")}</th></tr>${rows}</table></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("diag.every_reading_that_should_be_your", { p0: g.reference === "glow" ? _t("diag.your_glow_display_the_supplier_s") : _t("diag.the_reading_that_agrees_with_the") })}</p></div>`;
  },

  _diagView() {
    const dg = this._diag;
    if (!dg) return `<div class="bar-actions"><h2>${_t("diag.diagnostics")}</h2></div><div class="card">${_t("diag.loading")}</div>`;
    const rows = Object.entries(dg.devices).map(([id, x]) => `<div class="card" style="margin-bottom:12px"><h2>${esc(x.name)} <span class="chip ${x.online ? "" : x.link === "stale" ? "warn" : "bad"}">${x.online ? _t("diag.online") : x.link === "stale" ? _t("diag.read_failed_not_offline_yet") : _t("diag.offline")}</span> <span class="chip">${esc(x.driver || "")}</span> ${x.control_enabled ? "" : `<span class="chip warn">${_t("diag.monitor_only")}</span>`}</h2>
      <table class="tbl"><tr><th>${_t("diag.connection")}</th><td>${esc(Object.entries(x.connection || {}).filter(([k]) => k !== "map").map(([k, v]) => `${k}=${v}`).join("  "))}</td></tr>
      <tr><th>${_t("diag.last_good_read")}</th><td>${x.last_read_ok ? new Date(x.last_read_ok).toLocaleString(U.loc(), this._tzOpt()) : _t("diag.never")}</td></tr>
      <tr><th>${_t("diag.battery_reports")}</th><td>${esc(x.actual_mode || "?")}${x.word_order ? ` · ${_t("diag.32_bit_word_order", { p0: esc(x.word_order) })}` : ""}${(this.live.devices || {})[id] && this.live.devices[id].firmware ? ` · ${_t("diag.software", { p0: esc(this.live.devices[id].firmware) })}` : ""}</td></tr>
      <tr><th>${_t("diag.homepower_wants")}</th><td>${x.desired ? esc(x.desired.mode) + (x.desired.power_w ? " " + fmtW(x.desired.power_w) : "") : _t("diag.nothing_battery_runs_itself")} ${x.reason ? "· " + esc(x.reason) : ""}</td></tr>
      <tr><th>${_t("diag.last_command")}</th><td>${x.last_command ? `${_t("diag.command_at", { mode: esc(x.last_command.mode), power: x.last_command.power_w ? fmtW(x.last_command.power_w) : "", time: new Date(x.last_command.at).toLocaleTimeString(U.loc(), this._tzOpt()), result: esc(x.last_command.result) })}${x.last_command.why ? `<div class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("diag.because", { p0: esc(x.last_command.why), p1: x.last_command.soc != null ? ` · ${_t("diag.charge", { p0: Math.round(x.last_command.soc) })}` : "", p2: x.last_command.target_soc != null ? ` → ${x.last_command.target_soc}%` : "", p3: x.last_command.price != null ? ` · ${_t("diag.price_now", { p0: (+x.last_command.price).toFixed(3) })}` : "", p4: x.last_command.grid_w != null ? ` · ${_t("diag.grid_w", { p0: Math.round(x.last_command.grid_w) })}` : "" })}</div>` : ""}` : _t("diag.none_yet")}</td></tr>
      <tr><th>${_t("diag.problems")}</th><td>${x.last_error ? `<span class="bad">${esc(x.last_error)}</span>` : _t("diag.none")}${x.unconfirmed ? ` · ${_t("diag.unconfirmed", { unconfirmed: x.unconfirmed })}` : ""}${x.release_pending ? _t("diag.holding_control") : ""}</td></tr></table>
      <div style="margin-top:10px">${((this.data.devices.find((d) => d.device_id === id) || {}).supported_modes || []).length === 1 ? "" : `<button class="btn sm" data-act="test-control" data-id="${esc(id)}"><ha-icon icon="mdi:flask-outline" style="--mdc-icon-size:16px"></ha-icon>${_t("diag.test_control")}</button>`}
        ${x.driver === "anker_modbus" ? `<button class="btn sm" data-act="scan-save" data-id="${esc(id)}" title="${_t("diag.read_every_register_read_only_and")}">${_t("diag.registers_save_baseline")}</button> <button class="btn sm" data-act="scan-compare" data-id="${esc(id)}" title="${_t("diag.read_the_registers_again_and_list")}">${_t("diag.registers_compare")}</button> <button class="btn sm" data-act="scan-show" data-id="${esc(id)}" title="${_t("diag.read_every_register_read_only_and_2")}">${_t("diag.registers_show_all")}</button> <button class="btn sm" data-act="scan-watch" data-id="${esc(id)}" title="${_t("diag.watch_chosen_registers_live_read_only")}">${_t("diag.registers_watch")}</button> <a class="sub" style="font-size:12px" href="${x.kind === "anker_x1" ? "https://salesforce-knowledge-download.s3.us-west-2.amazonaws.com/000029136/en_US/000029136.pdf" : "https://salesforce-knowledge-download.s3.us-west-2.amazonaws.com/000039871/en_US/000039871.pdf"}" target="_blank" rel="noopener">${x.kind === "anker_x1" ? _t("diag.anker_s_x1_register_list_pdf") : _t("diag.anker_solix_register_list_pdf")}</a>` : ""}</div>
      <div class="steps" id="scan-${esc(id)}" style="margin-top:8px">${this._scanHtml(id)}</div>
      <div class="steps" id="test-${esc(id)}" style="margin-top:8px">${this._tests && this._tests[id] ? this._tests[id] : ""}</div></div>`).join("");
    const ev = (dg.events || []).slice().reverse().slice(0, 40).map(([t, id, m]) => `<div><span class="t">${esc(this._logTime(t))}</span> <b>${esc(this._logWho(id))}</b> ${esc(m)}</div>`).join("");
    const unsent = { monitor_only: _t("diag.planned_not_sent_monitor_only"), paused: _t("diag.planned_not_sent_paused"), test_run: _t("diag.planned_not_sent_test_run"),
      waiting: _t("diag.planned_not_sent_waiting"), protected: _t("diag.planned_not_sent_protected"),
      offline: _t("diag.planned_not_sent_offline"), limit: _t("diag.planned_not_sent_limit") };
    const dec = (dg.decisions || []).map((e) => {
      const i = e.inputs || {};
      const bits = [i.charge_pct != null ? _t("diag.charge", { p0: Math.round(i.charge_pct) }) : "", i.grid_w != null ? _t("diag.grid_power", { p0: fmtW(i.grid_w) }) : "", i.price_now != null ? _t("diag.price_now", { p0: i.price_now }) : "",
        i.cheap_rate ? _t("diag.cheap_rate") : "", i.backup_mode ? _t("diag.backup_mode") : "", i.away ? _t("diag.away") : "", i.paused ? _t("diag.paused") : "", i.forecast_kwh != null ? _t("diag.solar_forecast_kwh", { forecast_kwh: i.forecast_kwh }) : "",
        i.reserve_floor_pct ? _t("diag.reserve_floor", { reserve_floor_pct: i.reserve_floor_pct }) : "", i.solar_ceiling_pct != null ? _t("diag.room_for_solar_limit", { solar_ceiling_pct: i.solar_ceiling_pct }) : ""].filter(Boolean);
      return `<details><summary><span class="t">${esc(this._logTime(e.t))}</span> <b>${esc(e.name)}</b> → ${esc(e.mode)}${e.power_w ? " " + fmtW(e.power_w) : ""}: ${esc(e.reason)}${e.unsent ? ` <i>${unsent[e.unsent] || unsent.paused}</i>` : ""}</summary><div class="sub" style="margin:4px 0 8px 12px">${esc(bits.join(" · ") || _t("diag.no_readings"))}${(i.notes || []).length ? "<br>" + esc(i.notes.join("; ")) : ""}</div></details>`;
    }).join("");
    return `<div class="bar-actions"><h2>${_t("diag.diagnostics")}</h2><span><a class="btn" href="${esc(this._issueUrl())}" target="_blank" rel="noopener noreferrer" title="${_t("diag.opens_github_with_your_homepower_and")}"><ha-icon icon="mdi:bug-outline" style="--mdc-icon-size:16px"></ha-icon>${_t("diag.report_an_issue")}</a> <button class="btn" data-act="download-debug" title="${_t("diag.one_file_with_the_readings_command")}"><ha-icon icon="mdi:download" style="--mdc-icon-size:16px"></ha-icon>${_t("diag.download_debug_file")}</button> <button class="btn" data-act="copy-debug"><ha-icon icon="mdi:content-copy" style="--mdc-icon-size:16px"></ha-icon>${_t("diag.copy_debug_info")}</button> <button class="btn" data-act="download-hw-report" title="${_t("diag.how_each_battery_really_responded_to")}"><ha-icon icon="mdi:clipboard-check-outline" style="--mdc-icon-size:16px"></ha-icon>${_t("diag.hardware_report")}</button></span></div>
      ${this.live.startup ? `<p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin:0 0 8px">${esc(this.live.startup)}</p>` : ""}
      ${(dg.alerts || []).length ? `<div class="banner warn">${_t("diag.active_alerts", { p0: esc((dg.alert_labels || dg.alerts).join(", ")) })}</div>` : ""}${this._setupCard(true)}${this._gridCompareCard()}${rows || `<div class="card empty">${_t("diag.no_batteries_yet")}</div>`}${this._portScanCard()}
      <div class="card" style="margin-bottom:12px"><h2>${_t("diag.why_it_did_that")}</h2><p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin-top:0">${_t("diag.each_time_a_battery_s_instruction")}</p>${dec || `<span class="sub">${_t("diag.nothing_yet")}</span>`}</div>
      <div class="card"><h2>${_t("diag.recent_activity")}</h2><div class="log">${ev || _t("diag.nothing_yet")}</div></div>`;
  },

  // Find which register an app setting lives in: save a baseline, change ONE setting in the vendor app, compare.
  async _scanRegisters(id, compare) {
    const set = (html) => { (this._scans ||= {})[id] = { ...(this._scans[id] || {}), html }; const el = this.shadowRoot.getElementById("scan-" + id); if (el) el.innerHTML = html; };
    const base = (this._scans || {})[id] && this._scans[id].base;
    if (compare && !base) return set(`<div class="bad">${_t("diag.save_a_baseline_first")}</div>`);
    set(`<div class="sub">${_t("diag.reading_registers_read_only_this_can")}</div>`);
    let now;
    try { now = await this._hass.callWS({ type: "homepower/device/scan", device_id: id }); }
    catch (e) { return set(`<div class="bad">${esc(U.errText(e))}</div>`); }
    if (!compare) {
      this._scans[id].base = now;
      const n = Object.keys(now.holding).length + Object.keys(now.input).length;
      return set(`<div class="ok">${_t("diag.baseline_saved_registers_change_one_setting", { n })}</div>`);
    }
    // Names come from Anker's own register document where the device has one (X1): live readings are set aside, since
    // power and energy move by themselves; what is left is what you changed. Reading the holding and input copies of a
    // register shows the same data, so each register is listed once.
    const names = now.names || base.names || {}, rows = [], live = [], seen = new Set();
    for (const kind of ["holding", "input"]) {
      for (const a of [...new Set([...Object.keys(base[kind]), ...Object.keys(now[kind])])].sort((p, q) => p - q)) {
        const x = base[kind][a], y = now[kind][a];
        if (x === undefined || y === undefined || x === y || seen.has(a)) continue;
        seen.add(a);
        const [nm, acc, k] = names[a] || [_t("diag.not_in_anker_s_list"), "", ""];
        (k === "live" ? live : rows).push(`<tr><td>${a}</td><td>${esc(nm)}${acc ? ` <span class="chip">${acc}</span>` : ""}</td><td>${x} → ${y}</td></tr>`);
      }
    }
    const tbl = (r) => `<div class="tblw"><table class="tbl"><tr><th>${_t("diag.register")}</th><th>${_t("diag.what_it_is")}</th><th>${_t("diag.change")}</th></tr>${r.join("")}</table></div>`;
    set((rows.length ? `<div>${_t("diag.changed_settings_status_and_unknown_registers")}</div>${tbl(rows)}` : `<div class="sub">${_t("diag.no_setting_or_unknown_register_changed")}</div>`)
      + (live.length ? `<details style="margin-top:8px"><summary class="sub">${live.length === 1 ? _t("diag.live_readings_also_moved_one") : _t("diag.live_readings_also_moved", { length: live.length })}</summary>${tbl(live)}</details>` : ""));
  },

  // Every register the battery answers, with its name (where Anker's register list has one) and value; filterable, and
  // downloadable as a CSV file. Read-only.
  async _showRegisters(id) {
    const el = () => this.shadowRoot.getElementById("scan-" + id);
    const put = (html) => { (this._scans ||= {})[id] = { ...(this._scans[id] || {}), html }; if (el()) el().innerHTML = html; };
    put(`<div class="sub">${_t("diag.reading_every_register_read_only_this")}</div>`);
    let r;
    try { r = await this._hass.callWS({ type: "homepower/device/scan", device_id: id }); }
    catch (e) { return put(`<div class="bad">${esc(U.errText(e))}</div>`); }
    const names = r.names || {}, notes = await this._loadNotes(id), addrs = [...new Set([...Object.keys(r.holding), ...Object.keys(r.input)])].sort((a, b) => a - b);
    const text = (a) => {   // text registers (model, serial, software version) hold two characters each: low byte first on an X1, high byte first on a Solarbank
      const nm = (names[a] || [""])[0], v = r.input[a] ?? r.holding[a];
      if (!/model name|serial number|software version|hardware version/i.test(nm) || !v) return "";
      const lo = v & 255, hi = v >> 8;
      return (r.text_low_first === false ? String.fromCharCode(hi, lo) : String.fromCharCode(lo, hi)).replace(/[^ -~]/g, "");
    };
    const dec = (a) => {   // a number held in two registers: worked out from the first of the pair, in the battery's word order
      const [, , , first, n] = names[a] || [];
      if (n !== 2 || +a !== first || !r.order) return "";
      const w0 = r.input[a] ?? r.holding[a], w1 = r.input[+a + 1] ?? r.holding[+a + 1];
      if (w0 === undefined || w1 === undefined) return "";
      const u = r.order === "big" ? w0 * 65536 + w1 : w1 * 65536 + w0;
      return String(u > 2147483647 ? u - 4294967296 : u);
    };
    const rows = addrs.map((a) => { const [nm, acc, kind] = names[a] || ["", "", ""]; return { a, nm, acc, kind, h: r.holding[a], i: r.input[a], t: text(a), d: dec(a), lb: notes[a] || "" }; });
    const cell = (v) => (v === undefined ? "–" : v);
    const csv = [_t("diag.register_name_access_type_holding_input"), ...rows.map((x) => [x.a, x.nm, x.acc, x.kind, x.h ?? "", x.i ?? "", x.t, x.d, x.lb].map(U.csvCell).join(","))].join("\n");      // (a register's text or a note like a formula is not run)
    const urls = (this._regUrls ||= {});
    if (urls[id]) URL.revokeObjectURL(urls[id]);            // the previous listing's download: freed, not kept for the life of the page
    const url = (urls[id] = URL.createObjectURL(U.csvBlob(csv)));
    const dev = (this.data.devices.find((d) => d.device_id === id) || {}).name || id;
    this._regRows = this._regRows || {}; this._regRows[id] = rows;
    const body = (this._regBody ||= {})[id] = (only, q) => rows.filter((x) => (!only || x.nm) && (!q || `${x.a} ${x.nm} ${x.t} ${x.lb}`.toLowerCase().includes(q))).map((x) =>
      `<tr><td>${x.a}</td><td>${x.lb ? `<b>✎ ${esc(x.lb)}</b> ` : ""}${esc(x.nm) || `<span style="color:var(--secondary-text-color)">${_t("diag.not_in_anker_s_list_2")}</span>`}${x.acc ? ` <span class="chip">${x.acc}</span>` : ""}</td><td>${cell(x.h)}</td><td>${cell(x.i)}</td><td>${esc(x.t)}</td><td>${esc(x.d)}</td></tr>`).join("");
    put(`<div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:6px">
        <b>${_t("diag.registers", { length: rows.length })}</b> <a class="btn sm" download="registers-${esc(dev.replace(/[^\w-]+/g, "_"))}.csv" href="${url}">${_t("diag.download_csv")}</a>
        <input type="text" id="reg-q-${esc(id)}" placeholder="${_t("diag.filter_by_number_or_name")}" style="min-width:200px" autocomplete="off">
        <label style="display:flex;gap:4px;align-items:center"><input type="checkbox" id="reg-named-${esc(id)}"> ${_t("diag.only_registers_in_anker_s_list")}</label></div>
      <div style="max-height:420px;overflow:auto"><table class="tbl" id="reg-t-${esc(id)}"><thead><tr><th>${_t("diag.register")}</th><th>${_t("diag.name")}</th><th>${_t("diag.holding")}</th><th>${_t("diag.input")}</th><th>${_t("diag.text")}</th><th>${_t("diag.32_bit_value")}</th></tr></thead><tbody>${body(false, "")}</tbody></table></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("diag.values_are_the_raw_16_bit")}</p>`);
  },

  // The register list's filter typed in or ticked (from the page's own listeners: the list is drawn again with the tab, #705).
  _regFilter(id) {
    const r = this.shadowRoot, t = r.getElementById("reg-t-" + id), body = (this._regBody || {})[id];
    if (t && body) t.querySelector("tbody").innerHTML = body(r.getElementById("reg-named-" + id).checked, r.getElementById("reg-q-" + id).value.trim().toLowerCase());
  },

  // What a battery's register tools show, for the tab drawn again: text kept as it was, or the watch as it stands now (#1266).
  _scanHtml(id) {
    const h = ((this._scans || {})[id] || {}).html;
    return typeof h === "function" ? h() : h || "";
  },

  // Watch a few registers live (read-only): change one setting in the vendor app and see which register moves.
  _watchStop() {
    if (!this._watch) return;
    clearInterval(this._watch.timer); this._watch.timer = null; this._watch.on = false;
    this._watchSay(this._watch.id, _t("diag.stopped"));
  },

  _watchSay(id, text) {
    ((this._watchText ||= {})[id] ||= {}).state = text;
    const s = this.shadowRoot && this.shadowRoot.getElementById("watch-state-" + id);
    if (s) s.textContent = text;
  },

  async _loadNotes(id) {
    const r = await this._hass.callWS({ type: "homepower/device/register_notes", device_id: id }).catch(() => null);
    return ((this._regNotes ||= {})[id] = (r && r.notes) || {});
  },

  _watchRegisters(id) {
    this._watchStop();
    if (this._watch && this._watch.id === id) this._watch = null;         // opened afresh: nothing seen yet
    (this._watchText ||= {})[id] = {};
    (this._scans ||= {})[id] = { ...(this._scans[id] || {}), html: () => this._watchForm(id) };
    const el = this.shadowRoot.getElementById("scan-" + id);
    if (el) el.innerHTML = this._watchForm(id);
  },

  // The watch's form with what was typed and what has been seen so far: the tab is drawn again every half-minute.
  _watchForm(id) {
    const text = (this._watchText || {})[id] || {}, w = this._watch && this._watch.id === id && this._watch.first ? this._watch : null;
    return `<div class="sub" style="margin-bottom:6px">${_t("diag.pick_registers_to_watch_read_only")}</div>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><input type="text" id="watch-regs-${esc(id)}" value="${esc(text.regs ?? "10000-10015, 10062-10080")}" style="min-width:260px" autocomplete="off" aria-label="${_t("diag.registers_to_watch_for_example_10000")}">
      <button class="btn sm pri" data-act="watch-start" data-id="${esc(id)}">${_t("diag.start")}</button> <button class="btn sm" data-act="watch-stop" data-id="${esc(id)}">${_t("diag.stop")}</button> <button class="btn sm" data-act="reg-share" data-id="${esc(id)}" title="${_t("diag.download_the_register_names_you_have")}">${_t("diag.share_findings")}</button> <span class="sub" id="watch-state-${esc(id)}">${esc(text.state || "")}</span></div>
      <div id="watch-res-${esc(id)}" style="margin-top:8px">${w ? this._watchTable(w, new Set()) : ""}</div>`;
  },

  async _watchStart(id) {
    this._watchStop();
    const root = this.shadowRoot, say = (text) => this._watchSay(id, text), addrs = [], typed = root.getElementById("watch-regs-" + id).value;
    ((this._watchText ||= {})[id] ||= {}).regs = typed;
    for (const part of typed.split(/[,;\s]+/).filter(Boolean)) {
      const m = part.match(/^(\d+)(?:-(\d+))?$/);
      if (!m) return say(_t("diag.is_not_a_register_or_a", { part }));
      for (let a = +m[1]; a <= +(m[2] || m[1]) && addrs.length <= 64; a++) addrs.push(a);
    }
    if (!addrs.length || addrs.length > 64) return say(_t("diag.choose_between_1_and_64_registers"));
    const w = (this._watch = { id, addrs, first: null, last: null, log: [], names: null, notes: {}, timer: null, busy: false, on: true, missed: 0 });
    say(_t("diag.starting"));
    w.notes = await this._loadNotes(id);
    if (!w.on) return;                  // stopped, or started again, meanwhile (#1042)
    const tick = async () => {
      if (w.busy || !w.on) return;
      if (this.tab !== "diagnostics" || !root.getElementById("watch-res-" + id)) return this._watchStop();
      w.busy = true;
      try {
        const r = await this._hass.callWS({ type: "homepower/device/registers", device_id: id, addresses: addrs, names: !w.names });
        if (!w.on) return;              // (stopped while it was on its way: nothing is watched any more)
        if (r.names) w.names = r.names;
        const now = r.values, t = new Date().toLocaleTimeString(U.loc(), this._tzOpt()), moved = new Set();
        if (!w.first) w.first = { ...now };
        for (const a of addrs) {
          const x = w.last ? w.last[a] : undefined, y = now[a];
          if (w.last && x !== y && y !== undefined && x !== undefined) { moved.add(a); w.log.unshift({ t, a, nm: ((w.names || {})[a] || [""])[0], k: ((w.names || {})[a] || [])[2], x, y }); }
        }
        w.missed = 0;
        w.last = now; w.log.length = Math.min(w.log.length, 200);
        this._watchPaint(w, moved);
        say(_t("diag.watching_registers_updated", { length: addrs.length, t }));
      } catch (e) {
        // one missed answer is no reason to stop (the battery takes one connection at a time, say); half a minute of them is (#1266)
        if (w.on && ++w.missed >= WATCH_MISSES) { w.on = false; clearInterval(w.timer); w.timer = null; }
        if (w === this._watch) say(U.errText(e));
      }
      w.busy = false;
    };
    w.timer = setInterval(tick, 3000);
    tick();
  },

  _watchPaint(w, moved) {
    const el = this.shadowRoot.getElementById("watch-res-" + w.id);
    if (el) el.innerHTML = this._watchTable(w, moved);
  },

  _watchTable(w, moved) {
    const name = (a) => ((w.notes || {})[a] ? `<b>✎ ${esc(w.notes[a])}</b> ` : "") + esc(((w.names || {})[a] || [""])[0]);
    const lab = (a) => `<button class="btn sm" data-act="reg-label" data-id="${esc(w.id)}" data-a="${a}" title="${_t("diag.give_this_register_your_own_name")}">${_t("diag.label")}</button>`;
    const rows = w.addrs.map((a) => {
      const f = w.first[a], l = w.last[a], changed = f !== l && f !== undefined && l !== undefined;
      return `<tr style="${moved.has(a) ? "background:rgba(234,179,8,.45)" : changed ? "background:rgba(234,179,8,.18)" : ""}"><td>${a}</td><td>${name(a)}</td><td>${f ?? "–"}</td><td><b>${l ?? "–"}</b></td><td>${lab(a)}</td></tr>`;
    }).join("");
    const log = w.log.map((e) => `<div style="${e.k === "live" ? "opacity:.55" : ""}"><span class="t">${esc(e.t)}</span> <b>${e.a}</b> ${(w.notes || {})[e.a] ? `<b>✎ ${esc(w.notes[e.a])}</b> ` : ""}${esc(e.nm)} ${e.x} → ${e.y}${e.k === "live" ? _t("diag.live_reading") : ""} ${lab(e.a)}</div>`).join("");
    return `<div style="max-height:300px;overflow:auto"><table class="tbl"><thead><tr><th>${_t("diag.register")}</th><th>${_t("diag.name")}</th><th>${_t("diag.at_start")}</th><th>${_t("diag.now")}</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
      <div style="margin-top:8px"><b>${_t("diag.changes_seen")}</b></div><div class="log" style="max-height:200px;overflow:auto">${log || `<span class="sub">${_t("diag.nothing_has_changed_yet")}</span>`}</div>`;
  },

  async _runTest(id) {
    const el = this.shadowRoot.getElementById("test-" + id);
    // how long the test really waits (coordinator.test_control): EcoFlow's cloud is given up to 45 s to show Hold and again
    // to show Charge; the local ES5000 also checks which way its power moves; the others need one 6 s wait, and up to 30 s
    // more for the battery's power to follow (#1197); through entities the setting itself may take 45 s to show
    const d = (this.data.devices || []).find((x) => x.device_id === id) || {};
    const takes = d.power_control === false ? _t("diag.this_can_take_up_to_two")
      : d.driver === "ecoflow_modbus" ? _t("diag.this_takes_about_20_seconds") : _t("diag.this_takes_10_to_45_seconds");
    if (el) el.innerHTML = `<div class="sub">${_t("diag.testing_homepower_sends_a_tiny_safe", { takes })}</div>`;
    let html;
    try {
      const r = await this._hass.callWS({ type: "homepower/device/test", device_id: id });
      html = `<div><b class="${r.ok ? "ok" : "bad"}">${r.ok ? _t("diag.passed_the_battery_follows_homepower_s") : _t("diag.failed")}</b></div>` + r.steps.map((x) => `<div class="${x.ok ? "ok" : x.info ? "" : "bad"}">${x.ok ? "✔" : x.info ? "ℹ" : "✘"} ${esc(x.name)}${x.detail ? ` <span class="sub" style="color:var(--secondary-text-color)">- ${esc(x.detail)}</span>` : ""}</div>`).join("");
    } catch (e) { html = `<div class="bad">${esc(U.errText(e))}</div>`; }
    (this._tests ||= {})[id] = html;
    const el2 = this.shadowRoot.getElementById("test-" + id);
    if (el2) el2.innerHTML = html;
  },

  // ---- settings tab (data driven) ---------------------------------------------------
  // Plain-language state of the room-for-solar calculation (Settings > Solar forecast).
  _solarRoomText() {
    const r = this.live.solar_room || {};
    if (r.enabled === false) return _t("diag.off_overnight_charging_is_not_limited");
    if (!(r.solar_batteries || []).length) return _t("diag.no_battery_has_solar_panels_batteries");
    if (r.missing === "forecast" || r.forecast_kwh == null) return _t("diag.no_solar_forecast_found_so_solar");
    if (r.missing === "sun") return _t("diag.sunrise_and_sunset_could_not_be");
    const b = Object.values(r.batteries || {}).map((x) => _t("diag.up_to_kwh_of_solar", { name: x.name, ceiling: x.ceiling, solar_kwh: x.solar_kwh })).join("; ");
    const pct = (this.live.solar_forecast || {}).use_pct;
    return `${_t("diag.forecast_for_kwh_sunrise_sunset_charging", { day: fmtDay(r.day), forecast_kwh: r.forecast_kwh, p0: pct != null && pct !== 100 ? ` ${_t("diag.of_the_forecast", { p0: +pct })}` : "", sunrise: r.sunrise, sunset: r.sunset, charge_ends: r.charge_ends, b, p1: (r.other_solar_batteries || []).length ? ` ${_t("diag.also_counted_as_they_soak_up", { p0: r.other_solar_batteries.join(", ") })}` : "" })}${this._roomCosts() ? ` ${_t("plan.room_for_solar_costs")}` : ""}`;
  },

  _forecastReserveText() {
    const r = this.live.forecast_reserve || {};
    if (!((this.data.settings || {}).forecast_reserve_kwh > 0)) return _t("settings.off_2");
    if (!r.day) return _t("diag.no_solar_forecast_found_yet");
    if (r.forecast_kwh == null) return _t("diag.forecast_for_not_available_so_no", { day: fmtDay(r.day) });
    return r.active ? _t("diag.forecast_for_is_kwh_below_batteries", { day: fmtDay(r.day), forecast_kwh: r.forecast_kwh, below_kwh: r.below_kwh, pct: r.pct }) : _t("diag.forecast_for_is_kwh_not_below", { day: fmtDay(r.day), forecast_kwh: r.forecast_kwh, below_kwh: r.below_kwh });
  },

  };
};
