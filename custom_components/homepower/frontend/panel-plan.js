/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class). */
export default (U) => {
  const { MODES, SERIES, DAYS, esc, fmtW, fmtKwh, slug, CSS, _t, en } = U;
  const setW = (w) => `${Math.round(w)} W`;         // a power someone set: in watts, as it was typed (1550 W, not 1.55 kW)
  return {
  // ---- alerts banner ------------------------------------------------------
  _alertsBanner() {
    const out = [];
    const nameOf = (id) => (this.data.devices.find((d) => d.device_id === id) || {}).name || id;
    const TEXT = { offline: _t("plan.offline_homepower_cannot_read_it"), error: _t("plan.a_command_failed"), unconfirmed: _t("plan.is_not_following_homepower_s_commands"),
      protect: _t("plan.manufacturer_protection_is_active"), grid: _t("plan.reports_the_grid_is_down_and"),
      stuck: _t("plan.was_told_to_charge_but_is"),
      nothold: _t("plan.was_told_to_hold_but_goes"),
      gridsign: _t("plan.its_grid_reading_points_the_opposite"),
      health: _t("plan.its_round_trip_efficiency_has_dropped"), countgap: _t("plan.homepower_is_missing_some_of_its"), trend: _t("plan.its_temperature_or_voltage_is_drifting"),
      capacity: _t("plan.it_holds_clearly_less_than_it"), handback: _t("plan.handback_choose_mode_in_app"), unusable: _t("plan.its_saved_settings_cannot_be_used") };
    for (const a of this.live.alerts || []) {
      const before = out.length;
      this._alertBanner(a, out, nameOf, TEXT);
      const scope = a.startsWith("solaroffline") ? _t("plan.for_this_inverter_only") : a.startsWith("meter") ? _t("plan.for_this_meter_only") : a.startsWith("griddisagree") || a === "tariffdrift" ? "" : _t("plan.for_this_battery_only");
      if (out.length > before) out[out.length - 1] = out[out.length - 1].replace(/<\/div>$/, ` <span style="display:inline-flex;flex-wrap:wrap;gap:4px"><button class="btn sm" data-act="alert-copy" data-key="${esc(a)}" title="${_t("plan.copy_this_alert_s_full_text")}">${_t("plan.copy")}</button> <button class="btn sm" data-act="alert-suppress" data-key="${esc(a)}" data-h="24" title="${_t("plan.silence_it_for_a_day_it", { scope })}">${_t("plan.snooze_1_day")}</button> <button class="btn sm" data-act="alert-suppress" data-key="${esc(a)}" data-h="168" title="${_t("plan.silence_it_for_7_days_it", { scope })}">${_t("plan.snooze_7_days")}</button> <button class="btn sm" data-act="alert-suppress" data-key="${esc(a)}" title="${_t("plan.stop_this_alert_until_you_bring", { scope })}">${_t("plan.suppress")}</button></span></div>`);
    }
    const sup = (this.live.suppressed || []).filter((x) => x.active).length;
    if (sup) out.push(`<div class="banner info">${_t("plan.suppressed_alert_active_settings_alerts_amp", { sup, p0: sup > 1 ? _t("plan.s_are") : _t("plan.is") })}</div>`);
    for (const n of this.live.notes || []) out.push(`<div class="banner info">${esc(n)}</div>`);
    if (this.live.backup) {
      const by = { storm: _t("plan.backup_on_storm"),
                   outage: _t("plan.backup_on_outage") }[this.live.backup_by];
      // nothing is sent to the batteries: said, not that they are topped up (#1244)
      const idle = this.live.paused ? _t("plan.backup_idle_paused") : (this.data.settings || {}).dry_run ? _t("plan.backup_idle_test_run")
        : !this.data.devices.length || this.data.devices.some((d) => d.control_enabled !== false) ? "" : _t("plan.backup_idle_monitor_only");
      out.push(`<div class="banner ${idle ? "warn" : "info"}">${idle || _t("plan.backup_mode_is_on_batteries_are")}${by ? " " + by : ""}</div>`);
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
          out.push(`<div class="banner warn">${_t("plan.and_are_mirror_images_of_each", { p0: esc(label(k1)), p1: esc(label(k2)), p2: [k1, k2].filter((k) => k.startsWith("meter.") || k === "inuse").map((k) => `${esc(label(k))}: ${this._reverseFix(k)}`).join(_t("plan.or_between")) || _t("plan.check_which_way_round_each_is") })}</div>`);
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
      if (kind === "meteroffline" || kind === "solaroffline") {       // a smart meter or a solar-only inverter, not a battery: its own name
        const m = (this.data.meters || []).find((x) => x.meter_id === id);
        out.push(`<div class="banner warn">${kind === "solaroffline" ? _t("plan.solar_inverter_has_no_reading_homepower", { p0: esc(m ? m.name : id) }) : _t("plan.smart_meter_has_no_reading_homepower", { p0: esc(m ? m.name : id) })}</div>`);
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
      return `<rect x="${(X(a) + 0.6).toFixed(1)}" y="${Math.min(y, Y(0)).toFixed(1)}" width="${Math.max(1, X(b) - X(a) - 1.2).toFixed(1)}" height="${Math.max(1, h).toFixed(1)}" fill="${fill}" opacity="${chg || exp > 0 ? 1 : 0.75}"><title>${_t("plan.kwh", { p0: new Date(a).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" })), cur: "", p1: U.fmtPrice(cur, x.price), p2: what ? " · " + what : "" })}</title></rect>${strip}`;
    }).join("");
    const shade = events.map((ev) => {
      const a = Math.max(t0, Date.parse(ev.start)), b = Math.min(t1, Date.parse(ev.end));
      return b > a ? `<rect x="${X(a).toFixed(1)}" y="0" width="${(X(b) - X(a)).toFixed(1)}" height="${H}" fill="#7c3aed" opacity="0.12"><title>${_t("plan.grid_event_saving_session")}</title></rect>` : "";
    }).join("");
    const grid = nt.ticks.map((v) => `<line x1="0" x2="${W}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}" stroke="var(--divider-color)" stroke-opacity=".5" stroke-dasharray="3 4" vector-effect="non-scaling-stroke"/>`).join("");
    const now = Date.now(), nowLine = now > t0 && now < t1 ? `<line x1="${X(now).toFixed(1)}" x2="${X(now).toFixed(1)}" y1="0" y2="${H}" stroke="var(--primary-color)" stroke-width="2" vector-effect="non-scaling-stroke"/>` : "";
    const ylab = nt.ticks.map((v) => `<span style="top:${((1 - (v - nt.lo) / Math.max(1e-9, nt.hi - nt.lo)) * 100).toFixed(2)}%">${U.fmtMoney(cur, v)}</span>`).join("");
    const xlab = [0, 0.25, 0.5, 0.75, 1].map((f, i) => `<span style="left:${i * 25}%">${this._fmtT(t0 + f * span, span)}</span>`).join("");
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:chart-bar"></ha-icon>${_t("plan.prices_and_planned_charging_per_kwh")}</h2>
      <div class="plot"><div class="plot-y" style="height:190px">${ylab}</div><div class="plot-main"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="height:190px" role="img" aria-label="${_t("plan.electricity_prices_for_the_next_24")}">${grid}${shade}${bars}${nowLine}</svg><div class="plot-x">${xlab}</div></div></div>
      <div class="legend"><span><i class="sw" style="background:${MODES.charge.color}"></i>${_t("plan.charging_planned_2")}</span><span><i class="sw" style="background:#60a5fa"></i>${_t("plan.cheap_rate")}</span><span><i class="sw" style="background:var(--disabled-text-color,#9ca3af)"></i>${_t("plan.standard_rate")}</span>${pr.some((x) => x.dear) ? `<span><i class="sw" style="background:#f87171"></i>${_t("plan.peak_rate_avoid")}</span>` : ""}${dp.some((s) => s.export_wh > 0) ? `<span><i class="sw" style="background:${MODES.discharge.color}"></i>${_t("plan.exporting_planned")}</span>` : ""}${dp.length ? `<span><i class="sw" style="background:#16a34a"></i>${_t("plan.battery_runs_the_house_2")}</span>${holds ? `<span><i class="sw" style="background:#b45309"></i>${_t("plan.kept_for_dearer_hours")}</span>` : ""}` : ""}${events.length ? `<span><i class="sw" style="background:#7c3aed;opacity:.35"></i>${_t("plan.grid_event")}</span>` : ""}<span>${_t("plan.line_now")}</span></div>${pv.day_plan ? `<p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin:6px 0 0">${_t("plan.stored_energy_usable_planned_before_when", { p0: fmtKwh(pv.day_plan.budget_wh), p1: fmtKwh(pv.day_plan.used_wh), p2: new Date(pv.day_plan.until).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" })), p3: pv.day_plan.horizon_h > 24 ? ` ${_t("plan.looking_hours_ahead_tomorrow_s_prices", { p0: Math.round(pv.day_plan.horizon_h) })}` : "", cur, p4: pv.day_plan.threshold.toFixed(3) })}</p>` : ""}</div>`;
  },

  // Is everything set up? Shown on Overview until all is done or dismissed, and always on Diagnostics (where a dismissed
  // item can be shown again, #243).
  _setupCard(always) {
    const items = this.live.setup || [], missing = items.filter((x) => !x.ok), shown = missing.filter((x) => !x.dismissed);
    if (!items.length || (!always && !shown.length)) return "";
    const fix = (x) => !x.action ? "" : x.action === "set" ? `<button class="btn sm" data-act="setup-set" data-k="${esc(x.setting)}" data-v="${esc(x.value)}">${_t("plan.use_this")}</button>` : x.action === "test" ? `<button class="btn sm" data-act="setup-test" data-id="${esc(x.target)}">${_t("plan.test_now")}</button>` : x.target === "settings" ? `<button class="btn sm" data-act="open-setting" data-k="${esc(x.setting || "")}">${_t("plan.fix")}</button>` : `<button class="btn sm" data-tab="${esc(x.target)}">${_t("plan.fix")}</button>`;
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
    const t = (iso) => new Date(iso).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" }));
    const st = { waiting: _t("plan.appliance_waiting"), running: _t("plan.appliance_running"), stopping: _t("plan.appliance_stopping"), done: _t("plan.appliance_done"), failed: _t("plan.appliance_failed") };
    const rows = runs.map((r) => `<tr><td>${esc(r.name || r.entity_id)}</td><td>${t(r.start)}</td><td>${_t("plan.minutes", { p0: r.minutes })}</td><td>${r.price == null ? "–" : U.fmtPrice(cur, r.price)}</td><td>${st[r.state] || esc(r.state)}${r.note ? ` <span class="sub">(${esc(r.note)})</span>` : ""}</td><td>${["waiting", "running", "stopping"].includes(r.state) ? `<button class="btn sm" data-act="appliance-cancel" data-id="${esc(r.id)}">${_t("plan.cancel")}</button>` : ""}</td></tr>`).join("");
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:washing-machine"></ha-icon>${_t("plan.run_an_appliance_at_the_cheapest")}</h2>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin-top:0">${_t("plan.pick_a_switch_how_long_it")}</p>${delay ? `<p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin-top:0">${_t("plan.an_appliance_with_its_own_delay")}</p>` : ""}
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end">
        <div class="f"><label>${_t("plan.switch")}</label><input type="text" id="ap-entity" list="ap-switches" placeholder="switch.dishwasher" autocomplete="off">${this._entityList("ap-switches", ["switch", "input_boolean", ...(delay ? ["number", "input_number"] : [])])}</div>
        <div class="f"><label>${_t("plan.run_minutes")}</label><input id="ap-minutes" type="number" min="15" max="720" step="15" value="120" style="width:90px"></div>
        <div class="f"><label>${_t("plan.finished_by")}</label><input id="ap-by" type="time" value="07:00"></div>
        <label style="display:flex;gap:6px;align-items:center;margin-bottom:8px"><input type="checkbox" id="ap-off" checked>${_t("plan.switch_off_after")}</label>
        <button class="btn pri sm" data-act="appliance-plan" style="margin-bottom:8px">${_t("plan.plan_it")}</button></div>
      ${rows ? `<div class="tblw"><table class="tbl"><tr><th>${_t("plan.switch")}</th><th>${_t("plan.starts")}</th><th>${_t("plan.runs_for")}</th><th>${_t("plan.average_price")}</th><th>${_t("plan.state")}</th><th></th></tr>${rows}</table></div>` : ""}</div>`;
  },

  // What is written on a bar of the timeline: what it is and the power it is set to; on a short one the power alone, and
  // nothing where not even that fits (panel-util.js, .seg2).
  _segText(name, power) {
    return power ? `<span class="sg-n">${esc(name)}</span><span class="sg-p${power.length > 7 ? " sg-m" : ""}">${power}</span>` : `<span class="sg-l">${esc(name)}</span>`;
  },

  // ---- the Anker app's own schedules (#554): read from Anker's cloud; its slots can be changed from here (#613)
  _ankerMode(m) {
    const label = { charge: _t("plan.anker_charge"), discharge: _t("plan.anker_discharge"), auto: _t("plan.anker_self_consumption"), hold: _t("plan.anker_standby"), idle: _t("plan.anker_idle") }[m] || String(m ?? "");      // (none: no word, #629)
    return { label, color: (MODES[m] || MODES.hold).color };
  },

  _ankerSlot(s, x1) {
    const p = s.power_w ? ` ${_t("plan.at", { p0: setW(s.power_w) })}${x1 && s.mode === "charge" ? ` ${_t("plan.anker_plus_solar")}` : ""}` : "";
    return `${this._ankerMode(s.mode).label}${p}${s.soc ? `, ${_t("plan.anker_up_to", { p0: s.soc })}` : ""}`;
  },

  // Is HomePower leaving this battery to itself? Then the app's schedule is the one it follows.
  _ankerRuns(d) { return d.control_enabled === false || !!this.data.paused; },

  // A battery's schedule as its maker's app has it, when the app follows it; else null.
  _appPlan(d) {
    const of = (k) => ((this.live[k] || {}).batteries || {})[d.device_id], a = of("anker_app"), e = of("ecoflow_app");
    const b = a || (e && { ...e, eco: true });
    return b && b.custom ? b : null;
  },

  // A bar of an app's schedule on a timeline, from a to b (parts of its width).
  _appBar(sg, plan, a, b) {
    const k = this._ankerMode(sg.mode), eco = plan.eco;
    const power = !sg.power_w ? "" : eco && sg.mode === "charge" ? _t("plan.bar_max", { p0: setW(sg.power_w) }) : setW(sg.power_w);
    return `<div class="seg2" title="${eco ? _t("plan.eco_app") : _t("plan.anker_app")}: ${esc(eco ? this._ecoSlot(sg) : this._ankerSlot(sg, plan.x1))}" style="left:${a * 100}%;width:${(b - a) * 100}%;background:${k.color};color:${U.onFill(k.color)}">${this._segText(k.label, power)}</div>`;
  },

  // Today's part of it (the Schedules tab's and the Overview's timeline).
  _appToday(b) {
    const day = (this._haNow().getDay() + 6) % 7, h = (t) => { const [x, y] = t.split(":").map(Number); return (x + y / 60) / 24; };
    return this._appDaySlots(b, day).map((sl) => this._appBar(sl, b, h(sl.start), h(sl.end))).join("");
  },

  // An app schedule's slots on a day (0 = Monday): only those with both times (one with a part missing is left out, #629).
  _appDaySlots(b, day) {
    return (b.week || []).filter((g) => g && (g.days || []).includes(day)).flatMap((g) => g.slots || [])
      .filter((sl) => sl && typeof sl.start === "string" && typeof sl.end === "string" && /^\d\d:\d\d$/.test(sl.start) && /^\d\d:\d\d$/.test(sl.end));
  },

  // ---- the Schedules tab's part for each maker's app: its login and Refresh, and every slot as a card, as HomePower's own are
  _appSection(a, maker) {
    const eco = maker === "eco", when = a.read_at ? new Date(a.read_at).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })) : "";
    const p = (txt) => `<p class="sub" style="font-size:13px;color:var(--secondary-text-color);margin:6px 0">${txt}</p>`, title = eco ? _t("plan.eco_title") : _t("plan.anker_title");
    const busy = eco ? this._ecoBusy : this._ankerBusy;
    const tools = !a.login ? "" : `<span><button class="btn sm" data-act="${maker}-refresh" title="${eco ? _t("plan.eco_lead") : _t("plan.anker_lead")}" ${busy || a.auth_failed ? "disabled" : ""}><ha-icon icon="mdi:refresh" style="--mdc-icon-size:16px"></ha-icon>${busy ? _t("plan.anker_refreshing") : eco ? _t("plan.eco_refresh") : _t("plan.anker_refresh")}</button>
        <button class="btn sm" data-act="${maker}-login"><ha-icon icon="mdi:account-cog" style="--mdc-icon-size:16px"></ha-icon>${eco ? _t("plan.eco_login") : _t("plan.anker_login")}</button></span>`;
    const head = `<div class="bar-actions" style="margin:24px 0 6px"><h3>${title}</h3>${tools}</div>`;
    if (!a.login) return `${head}<div class="card">${p(eco ? _t("plan.eco_intro") : _t("plan.anker_intro"))}<button class="btn" data-act="${maker}-login"><ha-icon icon="mdi:login"></ha-icon>${eco ? _t("plan.eco_log_in") : _t("plan.anker_log_in")}</button></div>`;
    const draw = (name, b, known) => eco ? this._ecoCards(name, b, known, p) : this._ankerCards(name, b, known, p);
    const list = this.data.devices.filter((d) => a.batteries[d.device_id]).map((d) => draw(d.name, a.batteries[d.device_id], true)).join("")
      + a.others.map((b) => draw(eco ? b.device_name : [b.site_name, b.model].filter(Boolean).join(" · "), b, false)).join("");
    const read = when ? _t("plan.anker_read_at", { p0: when }) : a.error ? "" : _t("plan.loading");
    return `${head}${a.error ? `<div class="err">${title}: ${esc(a.error)}${a.read_at ? `. ${_t("plan.anker_still_showing", { p0: when })}` : ""}</div>` : ""}
      ${p(`${eco ? _t("plan.eco_lead") : _t("plan.anker_lead")} ${read}`)}${list || (a.read_at ? p(eco ? _t("plan.eco_none_found") : _t("plan.anker_none_found")) : "")}`;
  },

  _appSchedules() {
    const a = this.live.anker_app, e = this.live.ecoflow_app;            // (none in a home without one of that maker's batteries)
    return (a ? this._appSection(a, "anker") : "") + (e ? this._appSection(e, "eco") : "");
  },

  _appGroup(name, state, cards, none) {
    return `<div style="margin-top:14px"><b>${esc(name)}</b> <span class="sub" style="font-size:12px;color:var(--secondary-text-color)">${state}</span>
      ${cards ? `<div class="grid g-cards" style="margin-top:8px">${cards}</div>` : none}</div>`;
  },

  _appCard(x) {
    const m = this._ankerMode(x.mode), icon = (MODES[x.mode] || MODES.hold).icon;
    const more = x.what.startsWith(m.label) ? x.what.slice(m.label.length).replace(/^[,· ]+/, "") : x.what;      // (the chip says the first word)
    const sub = [x.on === undefined ? "" : x.on ? _t("plan.eco_on") : _t("plan.eco_off"), more].filter(Boolean).join(" · ");
    return `<div class="card sch ${x.on === false ? "off" : ""}"><div class="meta">
      <div class="when">${x.start} – ${x.end} <span class="chip m" style="background:${m.color};color:${U.onFill(m.color)};vertical-align:middle;margin-left:6px"><ha-icon icon="${icon}" style="--mdc-icon-size:14px"></ha-icon>${esc(m.label)}</span></div>
      ${sub ? `<div class="sub">${esc(sub)}</div>` : ""}
      <div class="dayrow">${(x.days || []).length ? DAYS.map((d, i) => `<span class="${x.days.includes(i) ? "on" : ""}">${d.slice(0, 2)}</span>`).join("") : `<span style="width:auto;padding:2px 6px">${x.once ? esc(new Date(`${x.once}T12:00`).toLocaleDateString(U.loc(), { weekday: "short", day: "numeric", month: "short", year: "numeric" })) : _t("plan.eco_other_days")}</span>`}</div></div>${x.edit || ""}</div>`;
  },

  _ankerCards(name, b, known, p) {
    const modes = { self: _t("plan.anker_self_consumption"), backup: _t("plan.anker_mode_backup"), tou: _t("plan.anker_mode_tou"), smart: _t("plan.anker_mode_smart"), slots: _t("plan.anker_mode_slots"), storm: _t("plan.anker_mode_storm"), offgrid: _t("plan.anker_mode_offgrid"), bill: _t("plan.anker_mode_bill"), normal: _t("plan.anker_mode_normal") };
    const state = !b.custom ? _t("plan.anker_not_in_use", { p0: modes[b.mode] || _t("plan.anker_mode_other") }) : `${_t("plan.app_mode", { p0: _t("plan.anker_mode_custom") })}${known ? "" : ` ${_t("plan.anker_not_in_homepower")}`}`;
    const edit = !b.editable ? "" : ` <button class="btn sm" data-act="anker-edit" data-key="${esc(b.key)}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("plan.anker_edit_schedule")}</button>`;
    // Edit on each slot too: the same editor, that slot picked out (#619)
    const one = (gi, i, sl) => !b.editable ? "" : `<div><button class="btn sm" data-act="anker-edit" data-key="${esc(b.key)}" data-g="${gi}" data-i="${i}" aria-label="${_t("plan.anker_edit_slot", { p0: sl.start, p1: sl.end })}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("plan.edit")}</button></div>`;
    return this._appGroup(name, state + edit, b.week.flatMap((g, gi) => g.slots.map((sl, i) => this._appCard({ ...sl, days: g.days, edit: one(gi, i, sl),
      what: [this._ankerSlot(sl, b.x1), this._ankerSlotRates(b, g.days, sl)].filter(Boolean).join(" · ") }))).join(""), p(_t("plan.anker_no_slots"))) + this._ankerRates(b, p);
  },

  // ---- the X1's rate plan as set in the Anker app: super off-peak, off-peak, mid-peak and peak (#615)
  _ankerRate(r) { return { super_off_peak: _t("plan.rate_super_off_peak"), off_peak: _t("plan.rate_off_peak"), mid_peak: _t("plan.rate_mid_peak"), peak: _t("plan.rate_peak") }[r]; },

  // The rates a slot runs in, in this season.
  _ankerSlotRates(b, days, sl) {
    const on = (b.rates || []).filter((s) => s.now).flatMap((s) => s.groups).filter((g) => g.days.some((d) => days.includes(d)))
      .flatMap((g) => g.periods).filter((q) => q.start < sl.end && q.end > sl.start).sort((x, y) => x.start < y.start ? -1 : 1).map((q) => this._ankerRate(q.rate));
    return on.length ? _t("plan.rate_in_slot", { p0: [...new Set(on)].join(", ") }) : "";
  },

  _ankerRates(b, p) {      // (a price as money: 0.1 as 0.10, 0.2735 kept)
    if (!(b.rates || []).length) return "";
    const cur = this.live.currency || "", money = (v) => U.fmtPrice(cur, v, Math.min(4, Math.max(2, (String(v).split(".")[1] || "").length))), month = (m) => new Date(2026, m - 1, 1).toLocaleDateString(U.loc(), { month: "long" });
    const line = (q) => `<li>${q.start} – ${q.end} <b>${this._ankerRate(q.rate)}</b>${q.buy == null ? "" : `, ${esc(_t("plan.rate_buy", { p0: money(q.buy) }))}`}${q.sell == null ? "" : `, ${esc(_t("plan.rate_sell", { p0: money(q.sell) }))}`}</li>`;
    const seasons = b.rates.map((s) => `<div style="margin-top:6px"><b>${esc(s.name)}</b> ${s.from === 1 && s.to === 12 ? _t("plan.rate_all_year") : `${month(s.from)} – ${month(s.to)}`}${s.now ? "" : ` (${_t("plan.rate_not_now")})`}
      ${s.groups.map((g) => `<div style="margin-top:4px">${g.days.length === 7 ? _t("plan.anker_every_day") : g.days.includes(0) ? _t("plan.rate_weekdays") : _t("plan.rate_weekends")}<ul style="margin:2px 0;padding-left:20px">${g.periods.map(line).join("")}</ul></div>`).join("")}</div>`).join("");
    return `<div class="card" data-rates style="margin-top:10px"><b>${_t("plan.rate_title")}</b>${seasons}${p((this.data.settings || {}).anker_rate_prices ? _t("plan.rate_note_used") : _t("plan.rate_note"))}</div>`;
  },

  // ---- the whole schedule edited at once (#613): its slots, their days, and the E5000 Pro's mode (custom or self-consumption)
  _ankerEdit(key, g, i) {
    const a = this.live.anker_app || {}, b = (a.batteries || {})[key] || (a.others || []).find((x) => x.key === key);
    if (!b || !b.editable) return;
    const week = b.week.length ? JSON.parse(JSON.stringify(b.week)) : [{ days: [0, 1, 2, 3, 4, 5, 6], slots: [] }];
    this._ankerEd = { key, x1: b.x1, was: b.week, mode: b.x1 ? null : b.mode, week, pick: g === undefined ? null : `${g}-${i}` };   // (pick: the slot whose Edit was pressed)
    this._ankerWeekModal();
    const row = g === undefined ? null : this.shadowRoot.getElementById(`aw-${g}-${i}-start`);
    if (row) row.focus();
  },

  // what the form holds now, into this._ankerEd (before a slot or a group is added or taken away, and before saving)
  _ankerEdRead() {
    const r = this.shadowRoot, e = this._ankerEd, v = (id) => (r.getElementById(id) || {}).value || "";
    const n = (id) => v(id) === "" ? null : Math.round(+v(id));
    if (!e.x1 && r.getElementById("aw-mode")) e.mode = v("aw-mode");
    e.week = e.week.map((g, gi) => ({ days: [0, 1, 2, 3, 4, 5, 6].filter((d) => e.x1 && e.week.length === 1 || (r.getElementById(`aw-${gi}-d${d}`) || {}).checked),
      slots: g.slots.map((sl, i) => { const id = `aw-${gi}-${i}`, mode = v(`${id}-mode`);
        return { start: v(`${id}-start`), end: v(`${id}-end`), mode, power_w: mode === "charge" || mode === "discharge" ? n(`${id}-power`) : 0, soc: e.x1 && mode === "charge" ? n(`${id}-soc`) : null }; }) }));
  },

  _ankerWeekModal() {
    const e = this._ankerEd, hm = (x) => x === "24:00" ? "00:00" : x, step = e.x1 ? 60 : 1800;
    // (the X1: a slot of a kind it can only be given in the app is listed as it is, never shown as another: it is refused if kept)
    const kinds = e.x1 ? [...new Set(["charge", "auto", ...e.week.flatMap((g) => g.slots.map((sl) => sl.mode))])] : ["charge", "discharge", "auto", "hold", "idle"];
    const row = (sl, gi, i) => { const id = `aw-${gi}-${i}`, power = sl.mode === "charge" || sl.mode === "discharge";
      return `<div class="aw-row" style="display:flex;flex-wrap:wrap;gap:6px 10px;align-items:flex-end;margin:4px 0;padding:2px;outline:${e.pick === `${gi}-${i}` ? 2 : 0}px solid var(--primary-color)">
        <div class="f" style="flex:1 1 6.5em;margin:4px 0"><label for="${id}-start">${_t("plan.from")}</label><input type="time" id="${id}-start" step="${step}" value="${esc(hm(sl.start || ""))}"></div>
        <div class="f" style="flex:1 1 6.5em;margin:4px 0"><label for="${id}-end">${_t("plan.to")}</label><input type="time" id="${id}-end" step="${step}" value="${esc(hm(sl.end || ""))}"></div>
        <div class="f" style="flex:2 1 10em;margin:4px 0"><label for="${id}-mode">${_t("plan.anker_slot_does")}</label><select id="${id}-mode" data-akind="1">${kinds.map((k) => `<option value="${k}" ${k === sl.mode ? "selected" : ""}>${esc(this._ankerMode(k).label)}</option>`).join("")}</select></div>
        <div class="f" style="flex:1 1 6.5em;margin:4px 0"><label for="${id}-power">${_t("plan.anker_power")}</label><input type="number" id="${id}-power" min="0" max="20000" step="1" value="${power ? sl.power_w ?? "" : ""}" ${power ? "" : "disabled"}></div>
        ${e.x1 ? `<div class="f" style="flex:1 1 6.5em;margin:4px 0"><label for="${id}-soc">${_t("plan.eco_charge_to")}</label><input type="number" id="${id}-soc" min="1" max="100" value="${sl.mode === "charge" ? sl.soc ?? 100 : ""}" ${sl.mode === "charge" ? "" : "disabled"}></div>` : ""}
        <button class="btn sm" data-act="anker-ed-del" data-g="${gi}" data-i="${i}" aria-label="${_t("plan.anker_remove_slot")}" title="${_t("plan.anker_remove_slot")}"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon></button></div>`; };
    const group = (g, gi) => `<div class="card" style="margin:8px 0;padding:8px">
      <div class="dayrow" role="group" aria-label="${_t("plan.anker_days")}">${DAYS.map((d, i) => `<label style="margin-right:6px"><input type="checkbox" id="aw-${gi}-d${i}" aria-label="${d}" ${g.days.includes(i) ? "checked" : ""} ${e.x1 ? "disabled" : ""}> ${d.slice(0, 2)}</label>`).join("")}</div>
      ${g.slots.map((sl, i) => row(sl, gi, i)).join("") || `<p class="sub">${_t("plan.anker_no_slots")}</p>`}
      <div style="display:flex;gap:6px;margin-top:4px">${g.slots.length >= (e.x1 ? 24 : 3) ? "" /* (as many as the battery takes: core/anker_app.py DAY_SLOTS, X1_SLOTS) */ : `<button class="btn sm" data-act="anker-ed-add" data-g="${gi}"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${_t("plan.anker_add_slot")}</button>`}
        ${e.week.length < 2 ? "" : `<button class="btn sm" data-act="anker-ed-delgroup" data-g="${gi}">${_t("plan.anker_remove_days")}</button>`}</div></div>`;
    // drawn again (a slot's kind changed, a slot or days added or taken away): where the form was scrolled to, and what had
    // the focus, are kept, so a phone's long form does not jump back to the top (#625)
    const was = this.shadowRoot.querySelector("#modal .overlay"), top = was ? was.scrollTop : 0, focus = was && this.shadowRoot.activeElement ? this.shadowRoot.activeElement.id : "";
    this._openModal(`<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("plan.anker_week_title")}" style="max-width:760px">
      <h2>${_t("plan.anker_week_title")}</h2><p class="lead">${_t("plan.anker_week_lead")}</p>
      ${e.x1 ? "" : `<div class="f"><label for="aw-mode">${_t("plan.anker_app_mode")}</label><select id="aw-mode"><option value="custom" ${e.mode === "custom" ? "selected" : ""}>${_t("plan.anker_mode_custom")}</option><option value="self" ${e.mode === "self" ? "selected" : ""}>${_t("plan.anker_self_consumption")}</option></select></div>`}
      ${e.week.map(group).join("")}
      ${e.x1 || e.week.length >= 7 ? "" : `<button class="btn sm" data-act="anker-ed-addgroup"><ha-icon icon="mdi:calendar-plus" style="--mdc-icon-size:16px"></ha-icon>${_t("plan.anker_add_days")}</button>`}
      <div class="f"><span class="hint">${e.x1 ? _t("plan.anker_week_hint_x1") : _t("plan.anker_week_hint")}</span></div>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="close">${_t("plan.cancel")}</button>
        <button class="btn pri" data-act="anker-week-save">${_t("plan.save")}</button></div></div></div></div>`);
    const box = this.shadowRoot.querySelector("#modal .overlay"), back = focus && this.shadowRoot.getElementById(focus);
    if (box && top) box.scrollTop = top;
    if (back) back.focus({ preventScroll: true });
  },

  // the EcoFlow app's tasks, on or off, each with Edit
  _ecoCards(name, b, known, p) {
    const mode = { self: _t("plan.eco_mode_self"), ai: _t("plan.eco_mode_ai"), tou: _t("plan.anker_mode_tou"), stop: _t("plan.eco_mode_stop"), scheduled: _t("plan.eco_mode_scheduled") }[b.mode];
    const state = `${b.scheduled === false ? (mode ? _t("plan.eco_other_mode", { p0: mode }) : _t("plan.eco_not_in_use")) : `${mode ? _t("plan.app_mode", { p0: mode }) : ""}${known ? "" : ` ${_t("plan.anker_not_in_homepower")}`}`}${b.online === false ? ` ${_t("plan.eco_offline")}` : ""}`;
    const byIndex = (i) => b.tasks.find((t) => t.index === i) || {};
    // tasks set to overlap in the app (the batteries take them): a warning, with Settings > EcoFlow's switch on (#638)
    const clash = (this.data.settings || {}).eco_overlap_warn ? (b.clashes || []).map(([x, y]) => `<div class="banner warn">${_t("plan.eco_tasks_overlap", { p0: esc(name), p1: `${esc(byIndex(x).start)}–${esc(byIndex(x).end)}`, p2: `${esc(byIndex(y).start)}–${esc(byIndex(y).end)}` })}</div>`).join("") : "";
    return clash + this._appGroup(name, state, b.tasks.map((t) => this._appCard({ start: t.start, end: t.end, mode: t.kind, on: t.enabled, days: t.days, once: t.once,
      what: this._ecoSlot({ mode: t.kind, soc: t.soc, power_w: t.kind === "charge" ? t.limit_w : t.home_w }),
      edit: `<div><button class="btn sm" data-act="eco-edit" data-key="${esc(b.key)}" data-index="${t.index}" ${b.online === false ? "disabled" : ""}><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("plan.edit")}</button></div>` })).join(""), p(_t("plan.eco_no_tasks")));
  },

  // The one schedule a battery follows over the next 24 hours. An Anker battery whose app schedule has been read: that
  // schedule, in place of HomePower's; where HomePower controls the battery, its instructions come first and the app's
  // schedule (which the battery goes back to) fills the time between them.
  _planSegs(d, pv) {
    const own = pv.segments[d.device_id] || [], b = this._appPlan(d);
    if (!b) return { segs: own, app: false };
    const mine = this._ankerRuns(d) ? [] : own, out = [...mine];
    for (const sg of b.segments) {
      let at = Date.parse(sg.start);
      const end = Date.parse(sg.end), add = (a, z) => { if (z > a) out.push({ ...sg, start: new Date(a).toISOString(), end: new Date(z).toISOString(), ...(b.eco ? { eco: true } : { anker: true, x1: b.x1 }) }); };
      for (const o of mine.slice().sort((x, y) => Date.parse(x.start) - Date.parse(y.start))) {
        add(at, Math.min(end, Date.parse(o.start)));
        at = Math.max(at, Date.parse(o.end));
      }
      add(at, end);
    }
    return { segs: out.sort((x, y) => Date.parse(x.start) - Date.parse(y.start)), app: true };
  },

  _ankerModal() {
    const a = this.live.anker_app || {};
    this._openModal(`<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("plan.anker_login_title")}">
      <h2>${_t("plan.anker_login_title")}</h2><p class="lead">${_t("plan.anker_login_lead")}</p>
      <div class="f"><label for="anker-user">${_t("plan.anker_email")}</label><input type="email" id="anker-user" maxlength="120" autocomplete="off" value="${esc(a.username || "")}"></div>
      <div class="f"><label for="anker-pass">${_t("plan.anker_password")}</label><input type="password" id="anker-pass" maxlength="200" autocomplete="new-password" data-lpignore="true" data-1p-ignore placeholder="${a.login ? _t("plan.anker_unchanged") : ""}"></div>
      <div class="f"><label for="anker-server">${_t("plan.anker_region")}</label><select id="anker-server"><option value="eu" ${a.server === "com" ? "" : "selected"}>${_t("plan.anker_region_eu")}</option><option value="com" ${a.server === "com" ? "selected" : ""}>${_t("plan.anker_region_com")}</option></select></div>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span>${a.login ? `<button class="btn danger" data-act="anker-remove">${_t("plan.anker_remove")}</button>` : ""}</span><div class="r"><button class="btn" data-act="close">${_t("plan.cancel")}</button>
        <button class="btn pri" data-act="anker-save">${_t("plan.anker_save")}</button></div></div></div></div>`);
  },

  async _ankerAct(act, t) {
    const v = (id) => (this.shadowRoot.getElementById(id) || {}).value || "";
    const show = (res) => { this.live = { ...this.live, anker_app: res }; };
    if (act === "anker-login") return this._ankerModal();
    if (act === "anker-edit") return this._ankerEdit(t.dataset.key, t.dataset.g, t.dataset.i);
    if (act.startsWith("anker-ed-")) {                    // a slot or a group of days added or taken away: drawn again
      const e = this._ankerEd, g = +t.dataset.g;
      this._ankerEdRead();
      e.pick = null;                                      // (the slots move along: none is picked out any more)
      if (act === "anker-ed-add") { const last = e.week[g].slots.at(-1); e.week[g].slots.push({ start: !last ? "00:00" : ["00:00", "24:00", ""].includes(last.end) ? "" : last.end, /* (after one to the end of the day: a time to type) */ end: "", mode: "charge", power_w: e.x1 ? 800 : 200, soc: e.x1 ? 100 : null }); }
      if (act === "anker-ed-del") e.week[g].slots.splice(+t.dataset.i, 1);
      if (act === "anker-ed-addgroup") e.week.push({ days: [], slots: [] });
      if (act === "anker-ed-delgroup") e.week.splice(g, 1);
      return this._ankerWeekModal();
    }
    if (act === "anker-refresh") {
      this._ankerBusy = true; this._render();
      const res = await this._call({ type: "homepower/anker/refresh" }, (m) => alert(m), true);
      this._ankerBusy = false;
      if (res) show(res);
      return this._render();
    }
    if (act === "anker-remove" && !confirm(_t("plan.anker_remove_confirm"))) return;
    if (act === "anker-save" && !v("anker-user").trim()) return this._err(_t("plan.anker_enter_login"));
    if (act === "anker-week-save") { this._ankerEdRead(); this._err(_t("plan.anker_sending")); }
    t.disabled = true;
    const res = await this._call(act === "anker-remove" ? { type: "homepower/anker/remove" }
      : act === "anker-week-save" ? { type: "homepower/anker/week", key: this._ankerEd.key, was: this._ankerEd.was, week: this._ankerEd.week, ...(this._ankerEd.x1 ? {} : { mode: this._ankerEd.mode }) }
      : { type: "homepower/anker/save", username: v("anker-user").trim(), password: v("anker-pass"), server: v("anker-server") }, null, true);
    t.disabled = false;
    if (res === false) return;                            // (why is in the form, which stays open)
    show(res);
    this._formDone(t);
    if (this.tab === "inverters" && act !== "anker-week-save") this._loadReserves().then(() => this._render());      // (they were waiting for it, #792)
  },

  // ---- the EcoFlow app's own schedules (#558): read through the EcoFlow app's login, and changed from here when asked
  _ecoSlot(s) {
    if (s.mode === "charge") return [_t("plan.anker_charge"), s.soc ? _t("plan.anker_up_to", { p0: s.soc }) : "", s.power_w ? _t("plan.eco_grid_limit", { p0: setW(s.power_w) }) : ""].filter(Boolean).join(", ");
    return s.power_w ? `${_t("plan.anker_discharge")} ${_t("plan.at", { p0: setW(s.power_w) })}` : _t("plan.eco_discharge_home");
  },

  _ecoModal() {
    const a = this.live.ecoflow_app || {};
    this._openModal(`<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("plan.eco_login_title")}">
      <h2>${_t("plan.eco_login_title")}</h2><p class="lead">${_t("plan.eco_login_lead")}</p>
      <div class="f"><label for="eco-user">${_t("plan.anker_email")}</label><input type="email" id="eco-user" maxlength="120" autocomplete="off" value="${esc(a.username || "")}"></div>
      <div class="f"><label for="eco-pass">${_t("plan.anker_password")}</label><input type="password" id="eco-pass" maxlength="200" autocomplete="new-password" data-lpignore="true" data-1p-ignore placeholder="${a.login ? _t("plan.anker_unchanged") : ""}"></div>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span>${a.login ? `<button class="btn danger" data-act="eco-remove">${_t("plan.anker_remove")}</button>` : ""}</span><div class="r"><button class="btn" data-act="close">${_t("plan.cancel")}</button>
        <button class="btn pri" data-act="eco-save">${_t("plan.anker_save")}</button></div></div></div></div>`);
  },

  _ecoFind(key) {
    const a = this.live.ecoflow_app || {};
    return (a.batteries || {})[key] || (a.others || []).find((b) => b.key === key);
  },

  _ecoTaskModal(key, index) {
    const b = this._ecoFind(key), t = b && b.tasks.find((x) => x.index === index);
    if (!t) return;
    const hm = (v) => v === "24:00" ? "00:00" : v, charge = t.kind === "charge";
    this._ecoEditing = { key, index };
    this._openModal(`<div class="overlay"><div class="modal" role="dialog" aria-label="${_t("plan.eco_task_title")}">
      <h2>${_t("plan.eco_task_title")}</h2><p class="lead">${charge ? _t("plan.anker_charge") : _t("plan.anker_discharge")}, ${esc(t.days.length === 7 ? _t("plan.anker_every_day") : t.days.map((d) => DAYS[d]).join(", ") || (t.once ? new Date(`${t.once}T12:00`).toLocaleDateString(U.loc(), { weekday: "short", day: "numeric", month: "short", year: "numeric" }) : _t("plan.eco_other_days")))}. ${_t("plan.eco_task_lead")}</p>
      <label style="display:flex;gap:8px;align-items:center;margin:8px 0"><input type="checkbox" id="eco-on" ${t.enabled ? "checked" : ""}>${_t("plan.eco_task_on")}</label>
      <div class="two"><div class="f"><label for="eco-start">${_t("plan.from")}</label><input type="time" id="eco-start" step="60" value="${hm(t.start)}"></div>
        <div class="f"><label for="eco-end">${_t("plan.to")}</label><input type="time" id="eco-end" step="60" value="${hm(t.end)}"></div></div>
      ${charge ? `<div class="two"><div class="f"><label for="eco-soc">${_t("plan.eco_charge_to")}</label><input type="number" id="eco-soc" min="1" max="100" value="${t.soc ?? 100}"></div>
        <div class="f"><label for="eco-limit">${_t("plan.eco_limit")}</label><input type="number" id="eco-limit" min="0" max="20000" step="50" value="${t.limit_w ?? 0}"></div></div>` : ""}
      <div class="f"><span class="hint">${_t("plan.eco_task_hint")}</span></div>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="close">${_t("plan.cancel")}</button>
        <button class="btn pri" data-act="eco-task-save">${_t("plan.save")}</button></div></div></div></div>`);
  },

  async _ecoAct(act, t) {
    const r = this.shadowRoot, v = (id) => (r.getElementById(id) || {}).value || "";
    const show = (res) => { this.live = { ...this.live, ecoflow_app: res }; };
    if (act === "eco-login") return this._ecoModal();
    if (act === "eco-edit") return this._ecoTaskModal(t.dataset.key, +t.dataset.index);
    if (act === "eco-refresh") {
      this._ecoBusy = true; this._render();
      const res = await this._call({ type: "homepower/ecoflow_app/refresh" }, (m) => alert(m), true);
      this._ecoBusy = false;
      if (res) show(res);
      return this._render();
    }
    if (act === "eco-remove" && !confirm(_t("plan.eco_remove_confirm"))) return;
    if (act === "eco-save" && !v("eco-user").trim()) return this._err(_t("plan.eco_enter_login"));
    let msg;
    if (act === "eco-task-save") {
      const e = this._ecoEditing, n = (id) => r.getElementById(id) ? Math.round(+v(id)) : null;
      msg = { type: "homepower/ecoflow_app/task", key: e.key, index: e.index, enabled: r.getElementById("eco-on").checked, start: v("eco-start"), end: v("eco-end"), soc: n("eco-soc"), limit_w: n("eco-limit") };
      this._err(_t("plan.eco_sending"));
    } else msg = act === "eco-remove" ? { type: "homepower/ecoflow_app/remove" } : { type: "homepower/ecoflow_app/save", username: v("eco-user").trim(), password: v("eco-pass") };
    t.disabled = true;
    const res = await this._call(msg, null, true);
    t.disabled = false;
    if (res === false) return;                            // (why is in the form, which stays open)
    show(res);
    this._formDone(t);
  },

  _planView() {
    const goals = this.data.goals || [];
    const names = (g) => !g.device_ids.length ? _t("plan.all_batteries") : g.device_ids.map((id) => (this.data.devices.find((d) => d.device_id === id) || {}).name || id).join(", ");
    const gcards = goals.map((g) => `<div class="card sch ${g.enabled ? "" : "off"}">
      <label class="switch" title="${_t("schedules.enable_disable")}"><input type="checkbox" aria-label="${_t("schedules.enable_disable")}: ${esc(g.id)}" data-gtoggle="${esc(g.id)}" ${g.enabled ? "checked" : ""}><i></i></label>
      <div class="meta"><div class="when">${_t("plan.by", { target_soc: g.target_soc, by: g.by })}</div><div style="font-weight:600">${esc(g.id)}</div>
        <div class="sub">${esc(names(g))}${g.source === "solar" ? _t("plan.solar_only") : g.source === "both" ? _t("plan.solar_first_then_grid") : ""}${g.use_forecast ? _t("plan.less_when_solar_is_forecast") : ""}${g.max_power_w ? _t("plan.max") + fmtW(g.max_power_w) : ""}</div>
        <div class="dayrow">${DAYS.map((d, i) => `<span class="${g.days.includes(i) ? "on" : ""}">${d.slice(0, 2)}</span>`).join("")}</div>${g.enabled ? this._goalRange(g) : ""}${g.enabled && g.source !== "solar" && this.live.solar_forecast && this.live.forecast_saves === !g.use_forecast ? `<div class="sub" style="font-size:12px">${g.use_forecast ? _t("plan.goal_forecast_costs") : _t("plan.goal_ignores_the_forecast")}</div>` : ""}${g.enabled && g.source !== "solar" && this._roomCosts() ? `<div class="sub" style="font-size:12px">${_t("plan.goal_stops_for_solar")} ${_t("plan.room_for_solar_costs")}</div>` : ""}</div>
      <div><button class="btn sm" data-act="edit-goal" data-id="${esc(g.id)}">${_t("plan.edit")}</button></div></div>`).join("");
    const pv = this._preview;
    let timeline = `<div class="sub" style="color:var(--secondary-text-color)">${_t("plan.loading")}</div>`;
    if (!this.data.devices.length) {                  // (no chart of nothing, #982)
      timeline = `<div class="sub" style="color:var(--secondary-text-color)">${_t("plan.no_batteries_yet")}</div>`;
    } else if (pv) {
      const t0 = Date.now(), span = 24 * 3600e3;
      const rows = this.data.devices.map((d) => {
        const plan = this._planSegs(d, pv);
        const segs = plan.segs.map((sg) => {
          const a = Math.max(0, (Date.parse(sg.start) - t0) / span), b = Math.min(1, (Date.parse(sg.end) - t0) / span);
          if (b <= a) return "";
          if (sg.eco || sg.anker) return this._appBar(sg, sg, a, b);
          const m = MODES[sg.mode] || MODES.hold;
          return `<div class="seg2" title="${esc(sg.source)}: ${esc(m.label)}${sg.power_w ? " " + fmtW(sg.power_w) : sg.shared_w ? ", " + fmtW(sg.shared_w) + _t("plan.shared_between_its_batteries") : ""}" style="left:${a * 100}%;width:${(b - a) * 100}%;background:${m.color};color:${U.onFill(m.color)}">${this._segText(sg.source, sg.power_w ? setW(sg.power_w) : "")}</div>`;
        }).join("");
        // monitor only: what HomePower's plan would do, but nothing is sent to it, so shown faded (the app's schedule is followed: solid)
        const watch = d.control_enabled === false;
        return `<div class="row"${watch ? ` title="${plan.app ? (plan.segs.some((s) => s.eco) ? _t("plan.eco_row_runs") : _t("plan.anker_row_runs")) : _t("plan.monitor_only_control_is_off_for")}"` : ""}><div class="nm">${esc(d.name)}${watch ? _t("plan.monitor_only") : ""}</div><div class="bar"${watch && !plan.app ? ' style="opacity:.4"' : ""}>${segs}<div class="now" style="left:0"></div></div></div>`;
      }).join("");
      const hrs = [0, 6, 12, 18, 24].map((h) => `<span>${new Date(t0 + h * 3600e3).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" }))}</span>`).join("");
      const conflicts = pv.conflicts.map((c) => `<div class="banner warn">${_t("plan.schedules_clash_on_from_to_give", { p0: c.schedules.map((x) => `"${esc(x)}"`).join(_t("plan.and_between")), p1: esc((this.data.devices.find((d) => d.device_id === c.device_id) || {}).name || c.device_id), p2: new Date(c.start).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" })), p3: new Date(c.end).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" })) })}</div>`).join("");
      const plan = pv.plan.length ? `<details><summary>${pv.plan.length === 1 ? _t("plan.planned_cheap_rate_charging_slots_one") : _t("plan.planned_cheap_rate_charging_slots", { length: pv.plan.length })}</summary><div class="tblw"><table class="tbl"><tr><th>${_t("plan.battery")}</th><th>${_t("plan.from")}</th><th>${_t("plan.to")}</th><th>${_t("plan.power")}</th><th>${_t("plan.price")}</th></tr>${pv.plan.map((x) => `<tr><td>${esc((this.data.devices.find((d) => d.device_id === x.device_id) || {}).name || x.device_id)}</td><td>${new Date(x.start).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" }))}</td><td>${new Date(x.end).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" }))}</td><td>${fmtW(x.power_w)}</td><td>${esc(U.fmtPrice(this.live.currency || "£", x.price))}</td></tr>`).join("")}</table></div></details>` : "";
      timeline = `${conflicts}<div class="tl">${rows}<div class="axis"><div></div><div>${hrs}</div></div></div>${this._planWords(pv)}${plan}
        <div class="legend">${Object.entries(MODES).map(([k, m]) => `<span><i class="sw" style="background:${m.color}"></i>${m.label}</span>`).join("")}<span>${_t("plan.gaps_no_instruction_the_battery_runs")}</span></div>`;
    }
    return `<div class="bar-actions"><h2>${_t("plan.goals")}</h2><button class="btn pri" data-act="add-goal"><ha-icon icon="mdi:plus"></ha-icon>${_t("plan.add_goal")}</button></div>
      ${goals.length ? `<div class="grid g-cards">${gcards}</div>` : `<div class="card empty"><ha-icon icon="mdi:target"></ha-icon><h3>${_t("plan.no_goals_yet")}</h3>${_t("plan.be_at_90_by_07_00")}<button class="btn pri" data-act="add-goal">${_t("plan.add_a_goal")}</button></div>`}
      ${this._priceChart()}${this._applianceCard()}
      <div class="card" style="margin-top:16px"><div class="bar-actions"><h2><ha-icon icon="mdi:timeline-clock"></ha-icon>${_t("plan.what_will_happen_next_24_hours")}</h2></div>${this._tabError ? `<div class="err">${esc(this._tabError)}</div>` : ""}${timeline}</div>`;
  },

  // A day (YYYY-MM-DD, the home's clock) in words: today, tomorrow, else its weekday (not the bare date).
  _dayWord(day) {
    if (!day) return _t("plan.the_next_day");
    const at = (ms) => { try { return new Intl.DateTimeFormat("en-CA", this._tzOpt({ year: "numeric", month: "2-digit", day: "2-digit" })).format(new Date(ms)); } catch (e) { return ""; } };
    if (day === this._today()) return _t("plan.day_today");
    if (day === at(Date.now() + 86400000)) return _t("plan.day_tomorrow");
    const [y, m, n] = String(day).split("-").map(Number), d = new Date(y, m - 1, n, 12);     // (noon: the same weekday anywhere)
    return isNaN(d) ? day : d.toLocaleDateString(U.loc(), { weekday: "long" });
  },

  // The same 24 hours in words, per battery: each instruction with its time and why, the room left for solar, and what the
  // battery does the rest of the time.
  // Room for solar holds a battery's overnight charge back where selling the sun pays more than the cheap rate (#929).
  _roomCosts() {
    const r = this.live.solar_room || {};
    return this.live.forecast_saves === false && r.enabled !== false && Object.entries(r.batteries || {}).some(([id, x]) => x.ceiling < 100 && !x.full_due
      && this.data.devices.some((d) => d.device_id === id && d.control_enabled !== false));
  },

  _planWords(pv) {
    const hm = (iso) => new Date(iso).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" }));
    const room = (this.live.solar_room || {}), rb = room.batteries || {};
    const why = (src) => src === "goal plan" ? _t("plan.to_reach_a_goal_in_the") : src.startsWith("schedule ") ? _t("plan.schedule", { p0: src.slice(9) })
      : src === "manual override" ? _t("plan.manual_override_words") : src === "grid event" ? _t("plan.grid_event_saving_session")
      : src === "paid to import" ? _t("plan.paid_to_import_words") : src === "emptying" ? _t("plan.emptying_words") : src;
    const items = this.data.devices.map((d) => {
      const { segs: all, app } = this._planSegs(d, pv), segs = all.filter((sg) => Date.parse(sg.end) > Date.now());
      const lines = segs.map((sg) => {
        if (sg.anker) return `<li>${hm(sg.start)}–${hm(sg.end)}: <b>${esc(this._ankerSlot(sg, sg.x1))}</b>, ${_t("plan.anker_words")}</li>`;
        if (sg.eco) return `<li>${hm(sg.start)}–${hm(sg.end)}: <b>${esc(this._ecoSlot(sg))}</b>, ${_t("plan.eco_words")}</li>`;
        const m = MODES[sg.mode] || MODES.hold;
        const pw = sg.power_w ? ` ${_t("plan.at", { p0: fmtW(sg.power_w) })}` : sg.shared_w ? ` ${_t("plan.shared_with_its_other_batteries", { p0: fmtW(sg.shared_w) })}` : "";
        return `<li>${hm(sg.start)}–${hm(sg.end)}: <b>${esc(m.label)}</b>${pw}, ${esc(why(sg.source))}</li>`;
      });
      const r = rb[d.device_id];
      if (r && r.ceiling < 100 && d.control_enabled !== false) lines.push(`<li>${_t("plan.overnight_charging_stops_at_leaving_room", { ceiling: r.ceiling, solar_kwh: r.solar_kwh, p0: esc(this._dayWord(room.day)) })}</li>`);
      if (!app) lines.push(`<li>${segs.length ? _t("plan.the_rest_of_the_time") : _t("plan.all_day")}: ${d.control_enabled === false ? _t("plan.monitor_only_nothing_is_sent_to") : _t("plan.it_runs_itself_within_homepower_s")}.</li>`);
      return `<div style="margin-top:8px"><b>${esc(d.name)}</b><ul style="margin:4px 0 0 18px;padding:0">${lines.join("")}</ul></div>`;
    }).join("");
    return items ? `<details style="margin-top:10px"><summary>${_t("plan.in_words")}</summary>${items}<p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("plan.from_the_schedules_goals_and_prices")}</p></details>` : "";
  },

  _goalModal(g, isNew) {
    const sel = new Set(g.device_ids);
    this._openModal(`<div class="overlay" data-close-bg><div class="modal" role="dialog" aria-label="${_t("plan.goal")}">
      <h2>${isNew ? _t("plan.add_goal") : _t("plan.edit_goal")}</h2><p class="lead">${_t("plan.be_at_a_charge_level_by")}</p>
      <div class="f"><label>${_t("plan.name")}</label><input type="text" id="gl-name" value="${esc(g.id)}" placeholder="${_t("plan.e_g_ready_for_the_morning")}"></div>
      <h3>${_t("plan.which_batteries")}</h3><div class="checks">${this._devChecks("gl-dev", sel)}</div>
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
      <div class="err" id="m-err" role="alert"></div>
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
