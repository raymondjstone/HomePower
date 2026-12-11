/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class). */
export default (U) => {
  const { MODES, SERIES, DAYS, esc, fmtW, fmtKwh, slug, CSS, _t, en } = U;
  return {
  // ---- alerts banner ------------------------------------------------------
  _alertsBanner() {
    const out = [];
    const nameOf = (id) => (this.data.devices.find((d) => d.device_id === id) || {}).name || id;
    const TEXT = { offline: _t("plan.offline_homepower_cannot_read_it"), error: _t("plan.a_command_failed"), unconfirmed: _t("plan.is_not_following_homepower_s_commands"),
      protect: _t("plan.manufacturer_protection_is_active"), grid: _t("plan.reports_the_grid_is_down_and"),
      stuck: _t("plan.was_told_to_charge_but_is"),
      gridsign: _t("plan.its_grid_reading_points_the_opposite"),
      health: _t("plan.its_round_trip_efficiency_has_dropped"), countgap: _t("plan.homepower_is_missing_some_of_its"), trend: _t("plan.its_temperature_or_voltage_is_drifting"),
      capacity: _t("plan.it_holds_clearly_less_than_it"), unusable: _t("plan.its_saved_settings_cannot_be_used") };
    for (const a of this.live.alerts || []) {
      const before = out.length;
      this._alertBanner(a, out, nameOf, TEXT);
      const scope = a.startsWith("meter") ? _t("plan.for_this_meter_only") : a.startsWith("griddisagree") || a === "tariffdrift" ? "" : _t("plan.for_this_battery_only");
      if (out.length > before) out[out.length - 1] = out[out.length - 1].replace(/<\/div>$/, ` <span style="white-space:nowrap"><button class="btn sm" data-act="alert-copy" data-key="${esc(a)}" title="${_t("plan.copy_this_alert_s_full_text")}">${_t("plan.copy")}</button> <button class="btn sm" data-act="alert-suppress" data-key="${esc(a)}" data-h="24" title="${_t("plan.silence_it_for_a_day_it", { scope })}">${_t("plan.snooze_1_day")}</button> <button class="btn sm" data-act="alert-suppress" data-key="${esc(a)}" data-h="168" title="${_t("plan.silence_it_for_7_days_it", { scope })}">${_t("plan.snooze_7_days")}</button> <button class="btn sm" data-act="alert-suppress" data-key="${esc(a)}" title="${_t("plan.stop_this_alert_until_you_bring", { scope })}">${_t("plan.suppress")}</button></span></div>`);
    }
    const sup = (this.live.suppressed || []).filter((x) => x.active).length;
    if (sup) out.push(`<div class="banner info">${_t("plan.suppressed_alert_active_settings_alerts_amp", { sup, p0: sup > 1 ? _t("plan.s_are") : _t("plan.is") })}</div>`);
    for (const n of this.live.notes || []) out.push(`<div class="banner info">${esc(n)}</div>`);
    if (this.live.backup) {
      const by = { storm: _t("plan.backup_on_storm"),
                   outage: _t("plan.backup_on_outage") }[this.live.backup_by];
      out.push(`<div class="banner info">${_t("plan.backup_mode_is_on_batteries_are")}${by ? " " + by : ""}</div>`);
    }
    if (this.live.away) out.push(`<div class="banner info">${_t("plan.away_mode_is_on_only_schedules")}</div>`);
    return out.join("");
  },

  // What turns a whole-house grid reading the other way round: untick the setting that reverses it when it is ticked already
  // (core/sanity.reverse_fix). key: "meter.<id>", "inuse" (the grid sensor in Settings), or a battery's / the Glow's.
  _reverseFix(key) {
    if (key.startsWith("meter.")) {
      const m = (this.data.meters || []).find((x) => x.meter_id === key.slice(6));
      const on = !!(m && (m.channels || []).some((c) => c.role === "grid" && c.invert));
      return on ? _t("plan.untick_reverse_on_its_grid_part") : _t("plan.tick_reverse_on_its_grid_part");
    }
    if (key === "inuse") {
      return (this.data.settings || {}).grid_invert ? _t("plan.untick_positive_when_exporting_for_your")
        : _t("plan.tick_positive_when_exporting_for_your");
    }
    return _t("plan.check_which_way_round_it_is");
  },

  // One alert's banner (pushed onto out).
  _alertBanner(a, out, nameOf, TEXT) {
    {
      const [kind, id, ...rest] = a.split(":");                      // alerts are "kind:device_id[:detail]", or a bare kind
      if (kind === "griddisagree") {       // two readings that should both be the house's grid: which two
        const label = (k) => k.startsWith("bat.") ? nameOf(k.slice(4)) : k.startsWith("meter.") ? ((this.data.meters || []).find((x) => x.meter_id === k.slice(6)) || {}).name || k.slice(6) : k === "glow" ? _t("plan.your_glow_display") : k === "ihd" ? _t("plan.the_meter_reader_on_the_ihd") : _t("plan.the_grid_reading_in_use");
        const [k1, k2] = a.slice("griddisagree:".length).split("|");
        if (!k2 && (this.live.grid_mirror || []).includes(a)) {   // the other readings' power turned round: this one is reversed
          out.push(`<div class="banner warn">${_t("plan.reads_the_opposite_way_to_your", { p0: esc(label(k1)), p1: this._reverseFix(k1) })}</div>`);
          return;
        }
        if (k2 && (this.live.grid_mirror || []).includes(a)) {    // the same power, one turned round: a reversed reading
          out.push(`<div class="banner warn">${_t("plan.and_are_mirror_images_of_each", { p0: esc(label(k1)), p1: esc(label(k2)), p2: [k1, k2].filter((k) => k.startsWith("meter.") || k === "inuse").map((k) => `${esc(label(k))}: ${this._reverseFix(k)}`).join(" Or ") || _t("plan.check_which_way_round_each_is") })}</div>`);
          return;
        }
        // a smart meter among them may be on the house's own supply or a circuit, not the grid connection
        const meterFix = [k1, k2].some((k) => k && k.startsWith("meter.")) ? _t("plan.for_a_smart_meter_that_is") : "";
        out.push(k2 ? `<div class="banner warn">${_t("plan.and_give_different_readings_for_your", { p0: esc(label(k1)), p1: esc(label(k2)) })}${meterFix}</div>`
          : `<div class="banner warn">${_t("plan.disagrees_with_your_other_readings_of", { p0: esc(label(k1)) })}${meterFix}</div>`);
        return;
      }
      if (kind === "meterreversed") {      // a meter's grid clamp the wrong way round
        const m = (this.data.meters || []).find((x) => x.meter_id === id);
        out.push(`<div class="banner warn">${_t("plan.smart_meter_has_said_the_house", { p0: esc(m ? m.name : id), p1: this._reverseFix("meter." + id).replace(/\.$/, "") })}</div>`);
        return;
      }
      if (kind === "meteroffline") {       // a smart meter, not a battery: its own name and what is missing meanwhile
        const m = (this.data.meters || []).find((x) => x.meter_id === id);
        out.push(`<div class="banner warn">${_t("plan.smart_meter_has_no_reading_homepower", { p0: esc(m ? m.name : id) })}</div>`);
        return;
      }
      if (kind === "tariffdrift") { out.push(`<div class="banner warn">${_t("plan.your_cheap_rate_hours_no_longer")}</div>`); return; }
      if (kind === "unusable" && (this.live.alert_text || {})[a]) {   // not read, so not among the batteries: the alert names it and says why
        out.push(`<div class="banner warn">${esc(this.live.alert_text[a])}</div>`);
        return;
      }
      // an alarm key carries the battery's own alarm text; a solar string's, the string's number
      const what = kind === "alarm" ? _t("plan.reports", { p0: rest.join(":") }) : kind === "pv" ? _t("plan.solar_string_is_giving_much_less", { p0: rest[0] || "" }) : TEXT[kind] || kind;
      out.push(`<div class="banner warn">${id ? esc(nameOf(id)) + ": " : ""}${esc(what)}</div>`);
    }
  },

  // ---- plan tab: goals, 24h preview, conflicts ----------------------------------
  // Prices for the next 24 hours as bars, with the half-hours HomePower plans to charge in picked out.
  _priceChart() {
    const pv = this._preview, pr = (pv && pv.prices) || [];
    if (pr.length < 2) return "";
    const cur = esc(this.live.currency || "£"), W = 800, H = 200;
    const t0 = Date.parse(pr[0].start), t1 = Date.parse(pr[pr.length - 1].end), span = Math.max(1, t1 - t0);
    const nt = this._niceTicks(Math.min(0, ...pr.map((x) => x.price)), Math.max(...pr.map((x) => x.price), 0.01), 4);
    const X = (t) => ((t - t0) / span) * W, Y = (v) => H - ((v - nt.lo) / Math.max(1e-9, nt.hi - nt.lo)) * H;
    const planned = (a, b) => (pv.plan || []).some((x) => Date.parse(x.start) < b && Date.parse(x.end) > a)
      || Object.values(pv.segments || {}).some((l) => l.some((g) => g.mode === "charge" && Date.parse(g.start) < b && Date.parse(g.end) > a));
    // the day plan (where stored energy is worth most) and grid events, over the same half-hours
    const dp = (pv.day_plan && pv.day_plan.slots) || [], holds = !!(pv.day_plan && pv.day_plan.holds);
    const inPlan = (a, b) => dp.filter((s) => Date.parse(s.start) < b && Date.parse(s.end) > a);
    const sum = (l, k) => l.reduce((t, s) => t + (s[k] || 0), 0);
    const events = pv.events || [];
    const bars = pr.map((x) => {
      const a = Date.parse(x.start), b = Date.parse(x.end), y = Y(Math.max(x.price, 0)), h = Math.abs(Y(x.price) - Y(0)), chg = planned(a, b);
      const ps = inPlan(a, b), exp = sum(ps, "export_wh"), house = sum(ps, "house_wh"), kept = holds && ps.length && !house && sum(ps, "load_wh") > 0;
      const fill = chg ? MODES.charge.color : exp > 0 ? MODES.discharge.color : x.cheap ? "#60a5fa" : x.dear ? "#f87171" : "var(--disabled-text-color,#9ca3af)";
      const what = [chg ? _t("plan.charging_planned") : "", exp > 0 ? _t("plan.exporting_about", { p0: fmtKwh(exp) }) : "", house > 0 ? _t("plan.battery_runs_the_house", { p0: fmtKwh(house) }) : "", kept ? _t("plan.stored_energy_kept_for_dearer_hours") : "", x.dear && !chg ? _t("plan.peak_rate_avoid") : ""].filter(Boolean).join(" · ");
      const strip = ps.length ? `<rect x="${(X(a) + 0.6).toFixed(1)}" y="${H - 4}" width="${Math.max(1, X(b) - X(a) - 1.2).toFixed(1)}" height="4" fill="${house > 0 ? "#16a34a" : kept ? "#b45309" : "transparent"}"/>` : "";
      return `<rect x="${(X(a) + 0.6).toFixed(1)}" y="${Math.min(y, Y(0)).toFixed(1)}" width="${Math.max(1, X(b) - X(a) - 1.2).toFixed(1)}" height="${Math.max(1, h).toFixed(1)}" fill="${fill}" opacity="${chg || exp > 0 ? 1 : 0.75}"><title>${_t("plan.kwh", { p0: new Date(a).toLocaleTimeString([], this._tzOpt({ hour: "2-digit", minute: "2-digit" })), cur, p1: x.price.toFixed(3), p2: what ? " · " + what : "" })}</title></rect>${strip}`;
    }).join("");
    const shade = events.map((ev) => {
      const a = Math.max(t0, Date.parse(ev.start)), b = Math.min(t1, Date.parse(ev.end));
      return b > a ? `<rect x="${X(a).toFixed(1)}" y="0" width="${(X(b) - X(a)).toFixed(1)}" height="${H}" fill="#7c3aed" opacity="0.12"><title>${_t("plan.grid_event_saving_session")}</title></rect>` : "";
    }).join("");
    const grid = nt.ticks.map((v) => `<line x1="0" x2="${W}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}" stroke="var(--divider-color)" stroke-opacity=".5" stroke-dasharray="3 4" vector-effect="non-scaling-stroke"/>`).join("");
    const now = Date.now(), nowLine = now > t0 && now < t1 ? `<line x1="${X(now).toFixed(1)}" x2="${X(now).toFixed(1)}" y1="0" y2="${H}" stroke="var(--primary-color)" stroke-width="2" vector-effect="non-scaling-stroke"/>` : "";
    const ylab = nt.ticks.map((v) => `<span style="top:${((1 - (v - nt.lo) / Math.max(1e-9, nt.hi - nt.lo)) * 100).toFixed(2)}%">${cur}${v.toFixed(2)}</span>`).join("");
    const xlab = [0, 0.25, 0.5, 0.75, 1].map((f, i) => `<span style="left:${i * 25}%">${this._fmtT(t0 + f * span, span)}</span>`).join("");
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:chart-bar"></ha-icon>${_t("plan.prices_and_planned_charging_per_kwh")}</h2>
      <div class="plot"><div class="plot-y" style="height:190px">${ylab}</div><div class="plot-main"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="height:190px" role="img" aria-label="${_t("plan.electricity_prices_for_the_next_24")}">${grid}${shade}${bars}${nowLine}</svg><div class="plot-x">${xlab}</div></div></div>
      <div class="legend"><span><i class="sw" style="background:${MODES.charge.color}"></i>${_t("plan.charging_planned_2")}</span><span><i class="sw" style="background:#60a5fa"></i>${_t("plan.cheap_rate")}</span><span><i class="sw" style="background:var(--disabled-text-color,#9ca3af)"></i>${_t("plan.standard_rate")}</span>${pr.some((x) => x.dear) ? `<span><i class="sw" style="background:#f87171"></i>${_t("plan.peak_rate_avoid")}</span>` : ""}${dp.some((s) => s.export_wh > 0) ? `<span><i class="sw" style="background:${MODES.discharge.color}"></i>${_t("plan.exporting_planned")}</span>` : ""}${dp.length ? `<span><i class="sw" style="background:#16a34a"></i>${_t("plan.battery_runs_the_house_2")}</span>${holds ? `<span><i class="sw" style="background:#b45309"></i>${_t("plan.kept_for_dearer_hours")}</span>` : ""}` : ""}${events.length ? `<span><i class="sw" style="background:#7c3aed;opacity:.35"></i>${_t("plan.grid_event")}</span>` : ""}<span>${_t("plan.line_now")}</span></div>${pv.day_plan ? `<p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin:6px 0 0">${_t("plan.stored_energy_usable_planned_before_when", { p0: fmtKwh(pv.day_plan.budget_wh), p1: fmtKwh(pv.day_plan.used_wh), p2: new Date(pv.day_plan.until).toLocaleString([], this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" })), p3: pv.day_plan.horizon_h > 24 ? ` ${_t("plan.looking_hours_ahead_tomorrow_s_prices", { p0: Math.round(pv.day_plan.horizon_h) })}` : "", cur, p4: pv.day_plan.threshold.toFixed(3) })}</p>` : ""}</div>`;
  },

  // Is everything set up? Shown on Overview until all is done or dismissed, and always on Diagnostics (where a dismissed
  // item can be shown again, #243).
  _setupCard(always) {
    const items = this.live.setup || [], missing = items.filter((x) => !x.ok), shown = missing.filter((x) => !x.dismissed);
    if (!items.length || (!always && !shown.length)) return "";
    const fix = (x) => !x.action ? "" : x.action === "set" ? `<button class="btn sm" data-act="setup-set" data-k="${esc(x.setting)}" data-v="${esc(x.value)}">${_t("plan.use_this")}</button>` : x.action === "test" ? `<button class="btn sm" data-act="setup-test" data-id="${esc(x.target)}">${_t("plan.test_now")}</button>` : `<button class="btn sm" data-tab="${esc(x.target)}">${_t("plan.fix")}</button>`;
    const btns = (x) => x.ok ? "<span></span>" : x.dismissed
      ? `<div class="r"><span class="chip">${_t("plan.setup_dismissed")}</span><button class="btn sm" data-act="setup-undismiss" data-id="${esc(x.key)}">${_t("plan.setup_show_again")}</button></div>`
      : `<div class="r">${fix(x)}<button class="btn sm" data-act="setup-dismiss" data-id="${esc(x.key)}" title="${_t("plan.setup_dismiss_title")}">${_t("plan.setup_dismiss")}</button></div>`;
    const list = (always ? items : shown).map((x) => `<div class="it"><ha-icon class="${x.ok ? "ok" : x.dismissed ? "" : "no"}" icon="${x.ok ? "mdi:check-circle" : x.dismissed ? "mdi:eye-off-outline" : "mdi:alert-circle-outline"}"></ha-icon><div>${esc(x.title)}${x.detail ? `<small>${esc(x.detail)}</small>` : ""}</div>${btns(x)}</div>`).join("");
    const hidden = missing.length - shown.length;
    return `<div class="card" style="margin-bottom:16px"><h2><ha-icon icon="mdi:clipboard-check-outline"></ha-icon>${_t("plan.setup_check_of_done", { p0: items.length - missing.length, length: items.length })}</h2><div class="chk">${list}</div>
      ${!always && hidden ? `<p class="sub" style="font-size:12px;margin:6px 0 0">${_t("plan.setup_n_dismissed", { p0: hidden })}</p>` : ""}</div>`;
  },

  // Where a goal is likely to finish (core/confidence.py): a range drawn from how closely the batteries have charged as told.
  _goalRange(g) {
    const r = (this.live.goal_ranges || {})[g.id];
    if (r === undefined) return "";
    if (r === null) return `<div class="sub" style="font-size:12px">${_t("plan.finish_range_learning")}</div>`;
    const txt = r.low === r.high ? _t("plan.likely_to_finish_at", { p0: r.mid }) : _t("plan.likely_to_finish_between", { p0: r.low, p1: r.high, p2: r.mid });
    return `<div class="sub ${r.short ? "bad" : ""}" style="font-size:12px" title="${_t("plan.from_half_hours_of_charging", { slots: r.slots })}">${txt}${r.short ? ` · ${_t("plan.short_of_the_target", { p0: r.target })}` : ""}</div>`;
  },

  // Run an appliance at the cheapest time before a deadline (core/appliance.py): the runs set up, and a form for a new one.
  _applianceCard() {
    const runs = this.live.appliances || [], cur = esc(this.live.currency || "");
    const delay = !!(this.data.settings || {}).appliance_extras;       // its own delay-start number may be picked (#262)
    const t = (iso) => new Date(iso).toLocaleString([], this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" }));
    const st = { waiting: _t("plan.appliance_waiting"), running: _t("plan.appliance_running"), stopping: _t("plan.appliance_stopping"), done: _t("plan.appliance_done"), failed: _t("plan.appliance_failed") };
    const rows = runs.map((r) => `<tr><td>${esc(r.name || r.entity_id)}</td><td>${t(r.start)}</td><td>${_t("plan.minutes", { p0: r.minutes })}</td><td>${r.price == null ? "–" : `${cur}${r.price.toFixed(3)}`}</td><td>${st[r.state] || esc(r.state)}${r.note ? ` <span class="sub">(${esc(r.note)})</span>` : ""}</td><td>${["waiting", "running", "stopping"].includes(r.state) ? `<button class="btn sm" data-act="appliance-cancel" data-id="${esc(r.id)}">${_t("plan.cancel")}</button>` : ""}</td></tr>`).join("");
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:washing-machine"></ha-icon>${_t("plan.run_an_appliance_at_the_cheapest")}</h2>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin-top:0">${_t("plan.pick_a_switch_how_long_it")}</p>${delay ? `<p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin-top:0">${_t("plan.an_appliance_with_its_own_delay")}</p>` : ""}
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end">
        <div class="f"><label>${_t("plan.switch")}</label><input id="ap-entity" list="ap-switches" placeholder="switch.dishwasher" autocomplete="off"><datalist id="ap-switches">${Object.keys((this._hass && this._hass.states) || {}).filter((e) => (delay ? /^(switch|input_boolean|number|input_number)\./ : /^(switch|input_boolean)\./).test(e)).map((e) => `<option value="${esc(e)}">`).join("")}</datalist></div>
        <div class="f"><label>${_t("plan.run_minutes")}</label><input id="ap-minutes" type="number" min="15" max="720" step="15" value="120" style="width:90px"></div>
        <div class="f"><label>${_t("plan.finished_by")}</label><input id="ap-by" type="time" value="07:00"></div>
        <label style="display:flex;gap:6px;align-items:center;margin-bottom:8px"><input type="checkbox" id="ap-off" checked>${_t("plan.switch_off_after")}</label>
        <button class="btn pri sm" data-act="appliance-plan" style="margin-bottom:8px">${_t("plan.plan_it")}</button></div>
      ${rows ? `<div class="tblw"><table class="tbl"><tr><th>${_t("plan.switch")}</th><th>${_t("plan.starts")}</th><th>${_t("plan.runs_for")}</th><th>${_t("plan.average_price")}</th><th>${_t("plan.state")}</th><th></th></tr>${rows}</table></div>` : ""}</div>`;
  },

  _planView() {
    const goals = this.data.goals || [];
    const names = (g) => !g.device_ids.length ? _t("plan.all_batteries") : g.device_ids.map((id) => (this.data.devices.find((d) => d.device_id === id) || {}).name || id).join(", ");
    const gcards = goals.map((g) => `<div class="card sch ${g.enabled ? "" : "off"}">
      <label class="switch"><input type="checkbox" data-gtoggle="${esc(g.id)}" ${g.enabled ? "checked" : ""}><i></i></label>
      <div class="meta"><div class="when">${_t("plan.by", { target_soc: g.target_soc, by: g.by })}</div><div style="font-weight:600">${esc(g.id)}</div>
        <div class="sub">${esc(names(g))}${g.source === "solar" ? _t("plan.solar_only") : g.source === "both" ? _t("plan.solar_first_then_grid") : ""}${g.use_forecast ? _t("plan.less_when_solar_is_forecast") : ""}${g.max_power_w ? _t("plan.max") + fmtW(g.max_power_w) : ""}</div>
        <div class="dayrow">${DAYS.map((d, i) => `<span class="${g.days.includes(i) ? "on" : ""}">${d.slice(0, 2)}</span>`).join("")}</div>${g.enabled ? this._goalRange(g) : ""}</div>
      <div><button class="btn sm" data-act="edit-goal" data-id="${esc(g.id)}">${_t("plan.edit")}</button></div></div>`).join("");
    const pv = this._preview;
    let timeline = `<div class="sub" style="color:var(--secondary-text-color)">${_t("plan.loading")}</div>`;
    if (pv) {
      const t0 = Date.now(), span = 24 * 3600e3;
      const rows = this.data.devices.map((d) => {
        const segs = (pv.segments[d.device_id] || []).map((sg) => {
          const a = Math.max(0, (Date.parse(sg.start) - t0) / span), b = Math.min(1, (Date.parse(sg.end) - t0) / span);
          if (b <= a) return "";
          const m = MODES[sg.mode] || MODES.hold;
          return `<div class="seg2" title="${esc(sg.source)}: ${esc(m.label)}${sg.power_w ? " " + fmtW(sg.power_w) : sg.shared_w ? ", " + fmtW(sg.shared_w) + _t("plan.shared_between_its_batteries") : ""}" style="left:${a * 100}%;width:${(b - a) * 100}%;background:${m.color};color:${U.onFill(m.color)}">${b - a > 0.12 ? esc(sg.source) : ""}</div>`;
        }).join("");
        const watch = d.control_enabled === false;    // what the plan would do, but nothing is sent to it: shown faded
        return `<div class="row"${watch ? ` title="${_t("plan.monitor_only_control_is_off_for")}"` : ""}><div class="nm">${esc(d.name)}${watch ? _t("plan.monitor_only") : ""}</div><div class="bar"${watch ? ' style="opacity:.4"' : ""}>${segs}<div class="now" style="left:0"></div></div></div>`;
      }).join("");
      const hrs = [0, 6, 12, 18, 24].map((h) => `<span>${new Date(t0 + h * 3600e3).toLocaleTimeString([], this._tzOpt({ hour: "2-digit", minute: "2-digit" }))}</span>`).join("");
      const conflicts = pv.conflicts.map((c) => `<div class="banner warn">${_t("plan.schedules_clash_on_from_to_give", { p0: c.schedules.map((x) => `"${esc(x)}"`).join(" and "), p1: esc((this.data.devices.find((d) => d.device_id === c.device_id) || {}).name || c.device_id), p2: new Date(c.start).toLocaleString([], this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" })), p3: new Date(c.end).toLocaleTimeString([], this._tzOpt({ hour: "2-digit", minute: "2-digit" })) })}</div>`).join("");
      const plan = pv.plan.length ? `<details><summary>${_t("plan.planned_cheap_rate_charging_slots", { length: pv.plan.length })}</summary><div class="tblw"><table class="tbl"><tr><th>${_t("plan.battery")}</th><th>${_t("plan.from")}</th><th>${_t("plan.to")}</th><th>${_t("plan.power")}</th><th>${_t("plan.price")}</th></tr>${pv.plan.map((x) => `<tr><td>${esc((this.data.devices.find((d) => d.device_id === x.device_id) || {}).name || x.device_id)}</td><td>${new Date(x.start).toLocaleTimeString([], this._tzOpt({ hour: "2-digit", minute: "2-digit" }))}</td><td>${new Date(x.end).toLocaleTimeString([], this._tzOpt({ hour: "2-digit", minute: "2-digit" }))}</td><td>${fmtW(x.power_w)}</td><td>${x.price}</td></tr>`).join("")}</table></div></details>` : "";
      timeline = `${conflicts}<div class="tl">${rows}<div class="axis"><div></div><div>${hrs}</div></div></div>${this._planWords(pv)}${plan}
        <div class="legend">${Object.entries(MODES).map(([k, m]) => `<span><i class="sw" style="background:${m.color}"></i>${m.label}</span>`).join("")}<span>${_t("plan.gaps_no_instruction_the_battery_runs")}</span></div>`;
    }
    return `<div class="bar-actions"><h2>${_t("plan.goals")}</h2><button class="btn pri" data-act="add-goal"><ha-icon icon="mdi:plus"></ha-icon>${_t("plan.add_goal")}</button></div>
      ${goals.length ? `<div class="grid g-cards">${gcards}</div>` : `<div class="card empty"><ha-icon icon="mdi:target"></ha-icon><h3>${_t("plan.no_goals_yet")}</h3>${_t("plan.be_at_90_by_07_00")}<button class="btn pri" data-act="add-goal">${_t("plan.add_a_goal")}</button></div>`}
      ${this._priceChart()}${this._applianceCard()}
      <div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:timeline-clock"></ha-icon>${_t("plan.what_will_happen_next_24_hours")}</h2>${this._tabError ? `<div class="err">${esc(this._tabError)}</div>` : ""}${timeline}</div>`;
  },

  // A day (YYYY-MM-DD, the home's clock) in words: today, tomorrow, else its weekday (not the bare date).
  _dayWord(day) {
    if (!day) return _t("plan.the_next_day");
    const at = (ms) => { try { return new Intl.DateTimeFormat("en-CA", this._tzOpt({ year: "numeric", month: "2-digit", day: "2-digit" })).format(new Date(ms)); } catch (e) { return ""; } };
    if (day === this._today()) return _t("plan.day_today");
    if (day === at(Date.now() + 86400000)) return _t("plan.day_tomorrow");
    const [y, m, n] = String(day).split("-").map(Number), d = new Date(y, m - 1, n, 12);     // (noon: the same weekday anywhere)
    return isNaN(d) ? day : d.toLocaleDateString([], { weekday: "long" });
  },

  // The same 24 hours in words, per battery: each instruction with its time and why, the room left for solar, and what the
  // battery does the rest of the time.
  _planWords(pv) {
    const hm = (iso) => new Date(iso).toLocaleTimeString([], this._tzOpt({ hour: "2-digit", minute: "2-digit" }));
    const room = (this.live.solar_room || {}), rb = room.batteries || {};
    const why = (src) => src === "goal plan" ? _t("plan.to_reach_a_goal_in_the") : src.startsWith("schedule ") ? _t("plan.schedule", { p0: src.slice(9) }) : src;
    const items = this.data.devices.map((d) => {
      const segs = (pv.segments[d.device_id] || []).filter((sg) => Date.parse(sg.end) > Date.now());
      const lines = segs.map((sg) => {
        const m = MODES[sg.mode] || MODES.hold;
        const pw = sg.power_w ? ` ${_t("plan.at", { p0: fmtW(sg.power_w) })}` : sg.shared_w ? ` ${_t("plan.shared_with_its_other_batteries", { p0: fmtW(sg.shared_w) })}` : "";
        return `<li>${hm(sg.start)}–${hm(sg.end)}: <b>${esc(m.label)}</b>${pw}, ${esc(why(sg.source))}</li>`;
      });
      const r = rb[d.device_id];
      if (r && r.ceiling < 100) lines.push(`<li>${_t("plan.overnight_charging_stops_at_leaving_room", { ceiling: r.ceiling, solar_kwh: r.solar_kwh, p0: esc(this._dayWord(room.day)) })}</li>`);
      lines.push(`<li>${segs.length ? _t("plan.the_rest_of_the_time") : _t("plan.all_day")}: ${d.control_enabled === false ? _t("plan.monitor_only_nothing_is_sent_to") : _t("plan.it_runs_itself_within_homepower_s")}.</li>`);
      return `<div style="margin-top:8px"><b>${esc(d.name)}</b><ul style="margin:4px 0 0 18px;padding:0">${lines.join("")}</ul></div>`;
    }).join("");
    return items ? `<details style="margin-top:10px"><summary>${_t("plan.in_words")}</summary>${items}<p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("plan.from_the_schedules_goals_and_prices")}</p></details>` : "";
  },

  _goalModal(g, isNew) {
    const devs = this.data.devices, sel = new Set(g.device_ids);
    this._openModal(`<div class="overlay" data-close-bg><div class="modal" role="dialog" aria-label="${_t("plan.goal")}">
      <h2>${isNew ? _t("plan.add_goal") : _t("plan.edit_goal")}</h2><p class="lead">${_t("plan.be_at_a_charge_level_by")}</p>
      <div class="f"><label>${_t("plan.name")}</label><input type="text" id="gl-name" value="${esc(g.id)}" placeholder="${_t("plan.e_g_ready_for_the_morning")}"></div>
      <h3>${_t("plan.which_batteries")}</h3><div class="checks">${devs.map((d) => `<label><input type="checkbox" name="gl-dev" value="${esc(d.device_id)}" ${sel.has(d.device_id) ? "checked" : ""}>${esc(d.name)}</label>`).join("")}</div>
      <div class="f"><span class="hint">${_t("plan.leave_all_unticked_for_every_battery")}</span></div>
      <div class="two"><div class="f"><label>${_t("plan.target_charge")}</label><input type="number" id="gl-target" min="1" max="100" value="${g.target_soc}"></div>
        <div class="f"><label>${_t("plan.be_there_by")}</label><input type="time" id="gl-by" value="${g.by}"></div></div>
      <div class="daypick">${DAYS.map((d, i) => `<label><input type="checkbox" name="gl-day" value="${i}" ${g.days.includes(i) ? "checked" : ""}><span>${d}</span></label>`).join("")}</div>
      <div class="f"><span class="hint">${_t("plan.the_day_the_deadline_falls_on")}</span></div>
      <div class="f"><label>${_t("plan.charge_from")}</label><select id="gl-source">${[["grid", _t("plan.grid_the_cheapest_half_hours_before")], ["solar", _t("plan.solar_only_spare_solar_nothing_from")], ["both", _t("plan.solar_first_then_the_cheapest_grid")]].map(([v, l]) => `<option value="${v}" ${(g.source || "grid") === v ? "selected" : ""}>${l}</option>`).join("")}</select>
        <span class="hint">${_t("plan.solar_charging_follows_your_grid_meter")}</span></div>
      <label style="display:flex;gap:8px;align-items:center;margin:8px 0"><input type="checkbox" id="gl-auto" ${g.auto_target ? "checked" : ""}>${_t("plan.work_the_target_out_from_my")}</label>
      <label style="display:flex;gap:8px;align-items:center;margin:8px 0"><input type="checkbox" id="gl-forecast" ${g.use_forecast ? "checked" : ""}>${_t("plan.charge_less_when_the_coming_solar")}</label>
      <div class="f"><label>${_t("plan.max_total_charge_power_for_this")}</label><input type="number" id="gl-max" min="0" step="100" value="${g.max_power_w ?? ""}"></div>
      <div class="err" id="m-err"></div>
      <div class="foot">${isNew ? "<span></span>" : `<button class="btn danger" data-act="del-goal" data-id="${esc(g.id)}">${_t("plan.delete")}</button>`}
        <div class="r"><button class="btn" data-act="close">${_t("plan.cancel")}</button><button class="btn pri" data-act="save-goal" data-orig="${isNew ? "" : esc(g.id)}">${_t("plan.save")}</button></div></div>
    </div></div>`);
  },

  _collectGoal() {
    const r = this.shadowRoot, v = (id) => r.getElementById(id).value;
    return { id: v("gl-name").trim(), device_ids: [...r.querySelectorAll('input[name="gl-dev"]:checked')].map((x) => x.value),
      target_soc: v("gl-target"), by: v("gl-by"), days: [...r.querySelectorAll('input[name="gl-day"]:checked')].map((x) => +x.value),
      use_forecast: r.getElementById("gl-forecast").checked, auto_target: r.getElementById("gl-auto").checked, source: v("gl-source") || "grid", max_power_w: v("gl-max") === "" ? null : +v("gl-max"), enabled: true };
  },

  };
};
