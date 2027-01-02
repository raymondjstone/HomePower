/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class). */
export default (U) => {
  const { MODES, SERIES, DAYS, esc, fmtW, fmtDay, fmtDM, fmtWeek, fmtKwh, slug, CSS, _t, en } = U;
  const FC = "#4c8bf5", ACT = "#e26c08";       // solar forecast (blue, dashed with dots) and measured (orange bars): a pair that reads on light and dark
  // the Energy dashboard's set-up by its old names: Home Assistant 2027.1 has new ones, and drops these in 2028.1 (#1218)
  const OLD = { meter: "grid", production: "solar", storage: "battery" };
  const oldForm = (p) => p.energy_sources || !p.sources ? p : { ...p, energy_sources: p.sources.filter((s) => s.resource === "electricity" && OLD[s.type])
    .map((s) => ({ ...s, type: OLD[s.type], ...(s.rate_config ? { power_config: s.rate_config } : {}) })) };
  return {
  // ---- insights tab: savings, energy, long-term history -----------------------------
  async _loadHistory() {
    const ids = this.data.entity_ids || {}, list = [];
    if (ids.battery_power) list.push(ids.battery_power);
    if (ids.grid_power) list.push(ids.grid_power);
    for (const d of this.data.devices) { const e = (ids.devices || {})[d.device_id]; if (e && e.soc) list.push(e.soc); }
    const hours = { "6h": 6, "12h": 12, "24h": 24, "3d": 72, "7d": 168, "30d": 720 }[this._range || "24h"];
    if (!list.length) { this._hist2 = {}; this._hist2Key = null; return; }
    const end = new Date(), start = new Date(end - hours * 3600e3);
    // Home Assistant adds to its statistics every 5 minutes (a few seconds after): the open tab asks for these again only then, not
    // every 30 s as for the rest (30 days of them are half a megabyte)
    const key = `${hours} ${Math.floor((end - 20e3) / 300e3)} ${list}`;
    if (key === this._hist2Key) return;
    this._hist2Key = key;
    let got;
    try {
      got = await this._hass.callWS({ type: "recorder/statistics_during_period", start_time: start.toISOString(), end_time: end.toISOString(),
        statistic_ids: list, period: hours > 48 ? "hour" : "5minute", types: ["mean"], units: { power: "W" } });   // in W whatever unit the sensor is set to show
    } catch (e) { if (this._hist2Key === key) this._hist2Key = null; throw e; }
    if (this._hist2Key === key) this._hist2 = got;       // (another range picked meanwhile: a slow answer for the one before is not drawn under it)
  },

  _lineChart(series, unit, id) {
    const all = series.flatMap((s) => s.pts);
    if (all.length < 2) return `<div class="sub" style="color:var(--secondary-text-color)">${_t("insights.no_history_yet_it_fills_in")}</div>`;
    const tmin = Math.min(...all.map((p) => p.t)), tmax = Math.max(...all.map((p) => p.t));
    const shown = series.filter((s) => !this._isHidden(id, s.key)), vis = shown.flatMap((s) => s.pts);
    let nt;
    if (unit === "%") nt = { lo: 0, hi: 100, ticks: [0, 25, 50, 75, 100] };
    else { const m = Math.max(500, ...vis.map((p) => Math.abs(p.v))); nt = this._niceTicks(Math.min(0, ...vis.map((p) => p.v)) < 0 ? -m : 0, m, 4); }
    const ser = shown.map((s) => ({ color: s.color, pts: this._downsample(s.pts) }));
    return `${this._plot(ser, { lo: nt.lo, hi: nt.hi, ticks: nt.ticks, tmin, tmax, fmtY: (v) => (unit === "%" ? `${v}%` : v === 0 ? "0" : fmtW(v)), height: 220, ariaLabel: unit === "%" ? _t("insights.charge_level_history") : _t("insights.power_history") })}
      <div class="legend">${this._legend(id, series)}</div>`;
  },

  _cyclingText(c) {
    if (!c) return "–";
    const cur = esc(this.live.currency || ""), n = Math.abs(c.net_per_kwh).toFixed(2);
    return `${c.worth_it ? `<span class="ok">${_t("insights.yes_about_per_kwh", { cur, n })}</span>` : `<span class="bad">${_t("insights.no_loses_about_per_kwh", { cur, n })}</span>`}<span class="sub" style="color:var(--secondary-text-color)"> ${_t("insights.cheapest_to_dearest_price_at", { efficiency_pct: c.efficiency_pct, p0: c.measured ? "" : _t("insights.estimated") })}</span>`;
  },

  _planCard() {
    const pa = this.live.plan_actual || {};
    const blocks = this.data.devices.map((d, i) => {
      const x = pa[d.device_id];
      if (!x || !(x.rows || []).some((r) => r[1] != null || r[2] != null)) return "";
      const t = (r) => Date.parse(r[0]) + 900000, mk = (k) => x.rows.filter((r) => r[k] != null).map((r) => ({ t: t(r), v: r[k] }));
      const series = [{ key: "planned", name: _t("insights.planned"), color: "#9ca3af", dash: true, pts: mk(1) }, { key: "actual", name: _t("insights.actual"), color: this._color(i), pts: mk(2) }];
      const id = `plan:${d.device_id}`, shown = series.filter((s) => !this._isHidden(id, s.key));
      const vs = shown.flatMap((s) => s.pts.map((p) => p.v)).concat([0]), nt = this._niceTicks(Math.min(...vs), Math.max(...vs), 4);
      const tmin = Date.parse(x.rows[0][0]), tmax = Date.parse(x.rows[x.rows.length - 1][0]) + 1800000;
      const verdict = x.match_pct == null ? _t("insights.not_enough_time_under_homepower_s") : _t("insights.followed_the_plan_over_the_slots", { match_pct: x.match_pct });
      return `<div style="margin:10px 0"><b>${esc(d.name)}</b> <span class="sub" style="font-size:12px;color:var(--secondary-text-color)">${verdict}</span>
        ${this._plot(shown, { lo: nt.lo, hi: nt.hi, ticks: nt.ticks, tmin, tmax, fmtY: (v) => (v === 0 ? "0" : fmtW(v)), height: 130, ariaLabel: _t("insights.planned_and_actual_power_last_24", { name: d.name }) })}
        <div class="legend">${this._legend(id, series)}</div></div>`;
    }).join("");
    if (!blocks) return "";
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:chart-timeline-variant"></ha-icon>${_t("insights.plan_versus_actual_last_24_hours")}</h2>${blocks}
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.charging_is_above_the_line_discharging")}</p></div>`;
  },

  // Month by month (core/monthly.py): money, energy, cycles, grid and solar, newest first, with a CSV of them all.
  _monthlyCard() {
    const ms = this.live.monthly || [], cur = esc(this.live.currency || "");
    if (!ms.length) return "";
    const pct = (v) => (v == null ? "–" : `${v}%`);
    const rows = ms.map((m) => `<tr><td class="nw">${esc(fmtDay(m.month))}${m.days < 28 ? ` <span class="sub">(${m.days === 1 ? _t("insights.days_n_one") : _t("insights.days_n", { p0: m.days })})</span>` : ""}</td><td>${U.fmtMoney(cur, m.saved)}${m.co2_kg != null ? ` <span class="sub">${_t("insights.month_co2", { kg: m.co2_kg })}</span>` : ""}</td><td>${m.charged_kwh} / ${m.discharged_kwh}</td><td>${m.cycles == null ? "–" : m.cycles}</td><td>${m.import_kwh == null ? "–" : `${m.import_kwh} / ${m.export_kwh}`}</td><td>${pct(m.cheap_pct)}</td><td>${m.pv_kwh == null ? "–" : m.pv_kwh}</td><td>${pct(m.self_use_pct)}</td></tr>`).join("");
    const keys = ["month", "days", "saved", "value", "bought", "charged_kwh", "discharged_kwh", "cycles", "pv_kwh", "import_kwh", "export_kwh", "self_use_pct", "cheap_pct", ...(ms.some((m) => m.co2_kg != null) ? ["co2_kg"] : [])];
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:calendar-month"></ha-icon>${_t("insights.month_by_month")}</h2>
      <div class="tblw"><table class="tbl"><tr><th>${_t("insights.month")}</th><th>${_t("insights.saved")}</th><th>${_t("insights.battery_in_out_kwh")}</th><th>${_t("insights.full_cycles")}</th><th>${_t("insights.grid_in_out_kwh")}</th><th>${_t("insights.at_the_cheap_rate")}</th><th>${_t("insights.solar_kwh")}</th><th>${_t("insights.solar_used_at_home")}</th></tr>${rows}</table></div>
      <div style="margin:6px 0">${this._csvLink("homepower-months.csv", [keys, ...ms.map((m) => keys.map((k) => m[k]))])}</div></div>`;
  },

  // Optional advice (Settings > Advice and extras, core/advice.py): each card only when its setting is on.
  _adviceCards() {
    const A = this.live.advice || {}, cur = esc(this.live.currency || ""), money = (v) => (v == null ? "–" : U.fmtMoney(cur, v));
    const card = (icon, title, body, foot) => `<div class="card" style="margin-top:16px"><h2><ha-icon icon="${icon}"></ha-icon>${title}</h2>${body}${foot ? `<p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${foot}</p>` : ""}</div>`;
    const name = (did) => esc((this.data.devices.find((d) => d.device_id === did) || {}).name || did);
    let out = "";
    if (A.warranty) {     // the warranty tracker (#291)
      const W = A.warranty, kind = (l) => (l.kind === "years" ? (l.limit === 1 ? _t("insights.years_one") : _t("insights.years", { limit: l.limit })) : l.kind === "cycles" ? _t("insights.cycles_2", { limit: l.limit }) : _t("insights.mwh", { limit: l.limit }));
      const day = (d) => (d ? esc(String(d).split("-").reverse().join("-")) : "–");     // day-month-year, as the dates are typed
      const rows = Object.entries(W.batteries || {}).flatMap(([did, x]) => x.limits.map((l) => `<tr><td>${name(did)}</td><td>${kind(l)}</td><td>${l.used_pct == null ? "–" : `${l.used_pct}%`}</td><td>${l.passed ? _t("insights.already") : l.kind === "years" || l.reached ? day(l.reached) : x.rate_kwh_day == null ? _t("insights.not_known_yet") : _t("insights.not_at_this_rate")}</td><td class="sub" style="font-size:12px;color:var(--secondary-text-color)">${l.kind === "years" ? "" : x.own_counter ? _t("insights.its_own_counter") : _t("insights.homepower_s_count_since_it_first")}</td></tr>`)).join("");
      const miss = (W.unmatched || []).map(esc).join(", ");
      out += card("mdi:shield-check-outline", _t("insights.warranty"), rows ? `<div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.limit")}</th><th>${_t("insights.used")}</th><th>${_t("insights.reached")}</th><th>${_t("insights.from")}</th></tr>${rows}</table></div>` : "",
        `${_t("insights.energy_limits_are_projected_at_the", { p0: miss ? ` ${_t("insights.no_battery_is_called", { miss })}` : "" })}`);
    }
    if (A.power_eff) {     // efficiency at each power level (#287)
      const pc = (v) => (v == null ? "–" : `${v}%`), any = Object.values(A.power_eff)[0];
      const rows = Object.entries(A.power_eff).map(([did, x]) => `<tr><td>${name(did)}</td>${x.bands.map((_b, i) => `<td>${pc(x.charge[i])} / ${pc(x.discharge[i])}${x.charge[i] != null && x.discharge[i] != null ? ` <span class="sub">(${Math.round(x.charge[i] * x.discharge[i] / 100)}%)</span>` : ""}</td>`).join("")}</tr>`).join("");
      out += card("mdi:speedometer", _t("insights.efficiency_by_power_level"), rows ? `<div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th>${(any ? any.bands : []).map((b) => `<th>${esc(b)}</th>`).join("")}</tr>${rows}</table></div>` : `<p class="sub">${_t("insights.nothing_recorded_yet_it_fills_in")}</p>`,
        _t("insights.charging_discharging_one_way_from_the", { p0: A.power_eff_first ? _t("insights.a_shared_discharge_leans_towards_the") : "" }));
    }
    if (A.losses) {
      const rows = Object.entries(A.losses).map(([did, x]) => `<tr><td>${name(did)}</td><td>${x.loss_kwh_day == null ? "–" : `${x.loss_kwh_day} kWh`}${x.share != null ? ` <span class="sub">${_t("insights.of_what_went_in", { share: x.share })}</span>` : ""}</td><td>${money(x.cost_day)}</td><td>${x.idle_kwh_day == null ? "–" : `${x.idle_kwh_day} kWh`}${A.idle_year && A.idle_year[did] != null ? ` <span class="sub">${_t("insights.idle_a_year", { p0: money(A.idle_year[did]) })}</span>` : ""}</td><td class="sub" style="font-size:12px;color:var(--secondary-text-color)">${x.days.map((r) => `${fmtDM(r.day)}: ${r.loss_kwh == null ? "–" : r.loss_kwh}`).join(" · ")}${x.left_out ? ` (${x.left_out === 1 ? _t("insights.1_day_left_out_as_bad") : _t("insights.days_left_out_as_bad_data", { left_out: x.left_out })})` : ""}</td></tr>`).join("");
      out += card("mdi:battery-minus-variant", _t("insights.battery_losses"), rows ? `<div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.lost_a_day")}</th><th>${_t("insights.its_cost_a_day")}</th><th>${_t("insights.drain_while_idle_a_day")}</th><th>${_t("insights.by_day_kwh")}</th></tr>${rows}</table></div>` : `<p class="sub">${_t("insights.no_whole_day_recorded_yet")}</p>`,
        _t("insights.what_went_in_less_what_came", { p0: A.efficient_first ? _t("insights.the_most_efficient_battery_is_used") : _t("insights.settings_advice_and_extras_can_use") }));
    }
    if (A.peak_import) {
      const causes = { reserve: _t("insights.at_its_lowest_allowed_charge"), limit: _t("insights.already_giving_all_it_can"), fixed_output: _t("insights.a_fixed_output_below_the_house"), not_discharging: _t("insights.not_discharging_its_own_schedule_or"), following: _t("insights.following_the_house"), told: _t("insights.held_or_charging_as_homepower_told_it") };
      const rows = A.peak_import.map((r) => `<tr><td class="nw">${esc(fmtDay(r.day))}</td><td>${r.kwh} kWh</td><td>${money(r.cost)}</td><td>${esc(r.from)}</td><td>${r.stored_kwh} kWh</td><td>${Object.entries(r.causes).filter(([, c]) => c).map(([did, c]) => `${name(did)}: ${causes[c]}`).join("<br>")}</td></tr>`).join("");
      out += card("mdi:transmission-tower-import", _t("insights.standard_rate_import_with_charge_stored"), rows ? `<div class="tblw"><table class="tbl"><tr><th>${_t("insights.day")}</th><th>${_t("insights.imported")}</th><th>${_t("insights.cost")}</th><th>${_t("insights.from")}</th><th>${_t("insights.stored_then")}</th><th>${_t("insights.why_the_batteries_did_not_cover")}</th></tr>${rows}</table></div>` : `<p class="sub">${_t("insights.none_in_the_last_week")}</p>`,
        _t("insights.grid_energy_bought_outside_the_cheap"));
    }
    if (A.sized) {
      const z = A.sized, lv = z.levels;
      const lately = lv ? _t("insights.lately_the_batteries_reached_about_and", { top_pct: lv.top_pct, low_pct: lv.low_pct, days: lv.days }) : _t("insights.the_levels_they_reach_are_still");
      let body;
      if (z.needs === "cheap_hours") body = `<p>${_t("insights.needs_the_cheap_rate_hours_settings", { lately })}</p>`;
      else if (z.target_pct == null) body = `<p>${_t("insights.still_learning_your_usual_use", { lately })}</p>`;
      else body = `<p>${_t("insights.the_day_after_the_cheap_rate", { use_kwh: z.use_kwh, hours: z.hours, p0: z.solar_kwh != null ? _t("insights.less_kwh_of_solar_forecast_of", { solar_kwh: z.solar_kwh, p0: Math.round(z.share * 100) }) : "", margin_pct: z.margin_pct, p1: z.given_pct < 100 ? _t("insights.and_the_pct_lost_giving_it_back", { p0: 100 - z.given_pct }) : "", target_pct: z.target_pct, floor_pct: z.floor_pct })}</p><p>${lately}${z.held_kwh ? ` ${_t("insights.charging_to_would_keep_about_kwh", { target_pct: z.target_pct, held_kwh: z.held_kwh })}` : ""}</p>`;
      out += card("mdi:battery-arrow-up-outline", _t("insights.overnight_charge_for_the_next_day"), body,
        z.controlled ? (z.goal_follows ? _t("insights.a_goal_follows_your_usual_use") : _t("insights.for_batteries_homepower_controls_tick_follow")) : _t("insights.advice_only_the_batteries_are_monitor"));
    }
    if (A.base_load) {
      const b = A.base_load, yr = (v) => (v == null ? "" : ` · ${_t("insights.a_year", { p0: money(v) })}`);
      const rows = b.sockets.map((x) => `<tr><td>${esc(x.name)}</td><td>${Math.round(x.w)} W${yr(x.year)}</td></tr>`).join("");
      out += card("mdi:power-plug-outline", _t("insights.always_on_load"), `<div class="tblw"><table class="tbl"><tr><th>${_t("insights.the_house_at_night")}</th><th>${b.house_w} W${yr(b.house_year)}</th></tr>${rows}<tr><td>${_t("insights.not_on_a_socket_homepower_knows")}</td><td>${b.unmetered_w} W${yr(b.unmetered_year)}</td></tr></table></div>${b.risen ? `<div class="banner warn">${_t("insights.risen_to_about_w_at_night", { now_w: b.risen.now_w, before_w: b.risen.before_w })}</div>` : ""}`,
        b.nights === 1 ? _t("insights.the_house_s_use_from_01_one") : _t("insights.the_house_s_use_from_01", { nights: b.nights }));
    }
    if (A.runs) {
      const t = (iso) => (iso ? new Date(iso).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" })) : "–");
      const rows = Object.values(A.runs).map((r) => `<tr><td>${esc(r.name)}</td><td>${r.now ? _t("insights.running_kwh_so_far", { kwh: r.now.kwh }) : ""}${r.runs.map((x) => _t("insights.kwh_2", { p0: t(x.start), kwh: x.kwh, p1: money(x.cost) })).join("<br>") || (r.now ? "" : _t("insights.no_run_recorded_yet"))}</td></tr>`).join("");
      out += card("mdi:washing-machine", _t("insights.appliance_runs"), `<div class="tblw"><table class="tbl"><tr><th>${_t("insights.appliance")}</th><th>${_t("insights.runs_energy_cost_at_the_time")}</th></tr>${rows}</table></div>`, "");
    }
    if (A.cross) {         // batteries charging from each other (#359)
      const rows = A.cross.days.map((r) => `<tr><td class="nw">${esc(fmtDay(r.day))}</td><td>${r.kwh} kWh</td><td>${r.lost_kwh} kWh</td><td>${money(r.cost)}</td></tr>`).join("");
      out += card("mdi:battery-sync-outline", _t("insights.cross_title"), rows ? `<div class="tblw"><table class="tbl"><tr><th>${_t("insights.day")}</th><th>${_t("insights.cross_moved")}</th><th>${_t("insights.cross_lost")}</th><th>${_t("insights.its_cost")}</th></tr>${rows}</table></div>` : `<p class="sub">${_t("insights.cross_none")}</p>`,
        _t("insights.cross_foot", { pct: Math.round(A.cross.loss_share * 100) }));
    }
    if (A.full_charge) {   // the full-charge reminder (#360)
      const rows = Object.entries(A.full_charge).map(([did, x]) => `<tr><td>${name(did)}</td><td class="nw">${x.last ? esc(fmtDay(x.last)) : _t("insights.full_not_yet")}</td><td>${x.days == null ? "–" : x.days}${x.overdue ? ` <span style="color:var(--hp-warn)">${_t("insights.full_overdue")}</span>` : ""}${x.phase ? `<br><span class="sub">${x.phase === "empty" ? _t("insights.full_emptying") : _t("insights.full_filling")}</span>` : x.stopped != null ? `<br><span class="sub">${x.short ? _t("insights.full_short", { pct: esc(x.stopped) }) : _t("insights.full_stopped", { pct: esc(x.stopped) })}</span>` : ""}</td></tr>`).join("");
      out += card("mdi:battery-check-outline", _t("insights.full_title"), `${A.full_charge_empty ? `<p class="sub">${_t("insights.full_empty_warn")}</p>` : ""}<div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.full_last")}</th><th>${_t("insights.full_days")}</th></tr>${rows}</table></div>`,
        A.full_charge_days === 1 ? (A.full_charge_lift ? _t("insights.full_foot_lift_one") : _t("insights.full_foot_one"))
          : A.full_charge_lift ? _t("insights.full_foot_lift", { n: A.full_charge_days }) : _t("insights.full_foot", { n: A.full_charge_days }));
    }
    if (A.payback) {       // payback (#362)
      const P = A.payback, when = { date: P.date ? esc(fmtDay(P.date)) : "", left: money(P.left), rate: money(P.rate_day) };
      out += card("mdi:cash-check", _t("insights.payback_title"), `<p>${_t("insights.payback_saved", { saved: money(P.saved), cost: money(P.cost), pct: P.pct })}</p>
        <p class="sub">${P.paid_back ? _t("insights.payback_done") : P.date ? (P.year ? _t("insights.payback_date_year", when) : _t("insights.payback_date", when)) : P.rate_day != null ? (P.year ? _t("insights.payback_too_slow_year", when) : _t("insights.payback_too_slow", when)) : _t("insights.payback_no_rate", { left: money(P.left) })}</p>`,
        _t("insights.payback_foot"));
    }
    if (A.carbon) {        // CO2 avoided (#364)
      const C = A.carbon, rows = C.days.map((r) => `${esc(fmtDM(r.day))}: ${r.kg} kg`).join(" · ");
      out += card("mdi:molecule-co2", _t("insights.carbon_title"), C.source ? `<p>${_t("insights.carbon_month", { month: C.month_kg, year: C.year_kg })}</p>${rows ? `<p class="sub">${rows}</p>` : ""}${C.month_kg < 0 || C.year_kg < 0 || C.days.some((r) => r.kg < 0) ? `<p class="sub">${_t("insights.carbon_minus")}</p>` : ""}` : `<p class="sub">${_t("insights.carbon_no_source")}</p>`,
        _t("insights.carbon_foot"));
    }
    if (A.voltage) {       // the grid voltage watch (#366)
      const rows = A.voltage.days.map((r) => `<tr><td class="nw">${esc(fmtDay(r.day))}</td><td>${r.max_v} V</td><td>${r.min_v} V</td><td>${r.mins_high}</td><td>${r.trips}</td></tr>`).join("");
      out += card("mdi:sine-wave", _t("insights.voltage_title"), rows ? `<div class="tblw"><table class="tbl"><tr><th>${_t("insights.day")}</th><th>${_t("insights.voltage_max")}</th><th>${_t("insights.voltage_min")}</th><th>${_t("insights.voltage_mins", { v: A.voltage.high })}</th><th>${_t("insights.voltage_trips")}</th></tr>${rows}</table></div>` : `<p class="sub">${_t("insights.voltage_none")}</p>`,
        _t("insights.voltage_foot"));
    }
    if (A.quiet_held) out += card("mdi:bell-sleep-outline", _t("insights.quiet_title"), `<p class="sub">${_t("insights.quiet_held", { n: A.quiet_held })}</p>`);
    if (A.bill) {          // the bill check (#410)
      const B = A.bill, D = B.drift, pct = (v) => (v == null ? "–" : `${v > 0 ? "+" : ""}${v}%`);
      const rows = B.rows.slice().reverse().map((r) => `<tr><td class="nw">${esc(fmtDay(r.day))}${r.whole ? "" : ` <span class="sub">${_t("insights.bill_part_day")}</span>`}</td><td>${r.own_kwh} / ${r.sup_kwh}</td><td>${money(r.own_cost)} / ${r.sup_cost == null ? "–" : money(r.sup_cost)}</td></tr>`).join("");
      const verdict = !D ? _t("insights.bill_waiting") : _t("insights.bill_drift", { days: D.days, own: D.own_kwh, sup: D.sup_kwh, pct: pct(D.kwh_pct) })
        + (D.cost_pct != null ? ` ${_t("insights.bill_drift_cost", { own: money(D.own_cost), sup: money(D.sup_cost), pct: pct(D.cost_pct) })}` : "")
        + ((D.kwh_pct != null && Math.abs(D.kwh_pct) > B.limit_pct) || (D.cost_pct != null && Math.abs(D.cost_pct) > B.limit_pct) ? ` <span style="color:var(--hp-warn)">${_t("insights.bill_apart", { limit: B.limit_pct })}</span>` : ` ${_t("insights.bill_close", { limit: B.limit_pct })}`);
      out += card("mdi:receipt-text-check-outline", _t("insights.bill_title"), `<p>${verdict}</p>${rows ? `<div class="tblw"><table class="tbl"><tr><th>${_t("insights.day")}</th><th>${_t("insights.bill_kwh")}</th><th>${_t("insights.bill_cost")}</th></tr>${rows}</table></div>` : ""}`,
        _t("insights.bill_foot"));
    }
    if (A.soiling) {       // dirty or shaded panels (#415)
      const S = A.soiling, wk = S.weeks.map((w) => `${esc(fmtWeek(w.week))}: ${w.ratio}`).join(" · ");
      out += card("mdi:solar-panel", _t("insights.soiling_title"), `<p>${S.recent == null || S.usual == null ? _t("insights.soiling_waiting") : _t("insights.soiling_now", { recent: S.recent, usual: S.usual, drop: S.drop_pct })}${S.flagged ? ` <span style="color:var(--hp-warn)">${_t("insights.soiling_flagged")}</span>` : S.chance ? ` ${_t("insights.soiling_chance")}` : ""}</p>${wk ? `<p class="sub">${wk}</p>` : ""}`,
        _t("insights.soiling_foot"));
    }
    if (A.gauge) {         // a charge reading that jumped or stuck (#416)
      const rows = A.gauge.slice().reverse().map((e) => `<tr><td>${esc(e.name)}</td><td class="nw">${esc(fmtDay(e.day))} ${esc(e.at)}</td><td>${e.kind === "jump" ? _t("insights.gauge_jump", { from: e.from, to: e.to }) : _t("insights.gauge_stuck", { at: e.from, kwh: e.kwh })}</td></tr>`).join("");
      out += card("mdi:gauge", _t("insights.gauge_title"), rows ? `<div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.gauge_when")}</th><th>${_t("insights.gauge_what")}</th></tr>${rows}</table></div>` : `<p class="sub">${_t("insights.gauge_none")}</p>`,
        _t("insights.gauge_foot"));
    }
    if (A.year) {          // the year in review (#419)
      const years = Object.keys(A.year).sort().reverse();
      const body = years.map((y) => { const Y = A.year[y]; return `<h3 style="margin:8px 0 4px">${esc(y)}</h3><p>${esc(Y.text)}</p><div class="tblw"><table class="tbl"><tr><th>${_t("insights.month")}</th><th>${_t("insights.saved")}</th><th>${_t("insights.solar_kwh")}</th><th>${_t("insights.year_import")}</th></tr>${Y.by_month.map((m) => `<tr><td class="nw">${esc(fmtDay(m.month))}</td><td>${m.saved == null ? "–" : money(m.saved)}</td><td>${m.pv_kwh ?? "–"}</td><td>${m.import_kwh ?? "–"}</td></tr>`).join("")}</table></div>`; }).join("");
      out += card("mdi:calendar-star", _t("insights.year_title"), body || `<p class="sub">${_t("insights.year_none")}</p>`, _t("insights.year_foot"));
    }
    return out;
  },

  // Monitor-only batteries: what following HomePower's plan would have changed, in money, over the last week (core/shadow.py).
  _shadowCard() {
    const sh = this.live.shadow || {}, cur = esc(this.live.currency || "");
    const rows = this.data.devices.filter((d) => sh[d.device_id]).map((d) => {
      const x = sh[d.device_id], c = x.cost;
      const verdict = c < -0.004 ? `<span class="ok">${_t("insights.would_have_saved_about", { cur, p0: (-c).toFixed(2) })}</span>` : c > 0.004 ? `<span class="bad">${_t("insights.would_have_cost_about_more", { cur, p0: c.toFixed(2) })}</span>` : _t("insights.no_difference");
      const held = Math.abs(x.held_kwh) >= 0.05 ? (x.held_kwh > 0 ? _t("insights.would_hold_more_now", { p0: fmtKwh(Math.abs(x.held_kwh) * 1000) }) : _t("insights.would_hold_less_now", { p0: fmtKwh(Math.abs(x.held_kwh) * 1000) })) : "";
      const days = x.days.map((r) => `${fmtDM(r[0])}: ${r[1] < 0 ? "−" : r[1] > 0 ? "+" : ""}${cur}${Math.abs(r[1]).toFixed(2)}`).join(" · ");
      return `<tr><td>${esc(d.name)}</td><td>${verdict}</td><td>${_t("insights.kwh_moved_differently_over_hours", { p0: x.kwh == null ? "–" : (+x.kwh).toFixed(1), hours: x.hours ?? "–" })}${held ? `<br><small>${held}</small>` : ""}</td><td class="sub" style="font-size:12px;color:var(--secondary-text-color)">${days}</td></tr>`;
    }).join("");
    if (!rows) return "";
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:crystal-ball"></ha-icon>${_t("insights.if_homepower_had_controlled_them")}</h2>
      <div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.last_7_days")}</th><th>${_t("insights.energy")}</th><th>${_t("insights.by_day")}</th></tr>${rows}</table></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.for_monitor_only_batteries_homepower_works")}</p></div>`;
  },

  // Each battery's own lifetime counters against what HomePower counted for it, day by day: a battery whose readings are
  // being missed (dropping off the network while it works) shows here first. A battery that reports no totals of its own is
  // listed too, with what HomePower counted: left out, it looked like a battery lost (#861).
  _energyCheckCard() {
    const oc = this.live.own_check || {}, k1 = (v) => (v == null ? "–" : (+v).toFixed(1));     // (a figure missing: a dash, #629)
    if (!this.data.devices.some((d) => oc[d.device_id])) return "";
    const total = this.live.energy || {};
    const rows = this.data.devices.map((d) => {
      const x = oc[d.device_id];
      if (!x) return `<tr><td>${esc(d.name)}</td><td>${_t("insights.check_in_all")}</td><td>${_t("insights.check_not_reported")}</td><td>${_t("insights.kwh", { p0: k1(total[`bat:${d.device_id}_in`]), p1: k1(total[`bat:${d.device_id}_out`]) })}</td><td>${_t("insights.check_nothing_to_compare")}</td><td></td></tr>`;
      const days = x.days.slice(-3).reverse();
      return days.map((r, i) => {
        // (charging alone short is energy missed too: AC-side charging reads more than at the cells, never less)
        const cls = r.counted_pct == null ? "" : r.counted_pct >= 80 && r.counted_pct <= 120 && !(r.in_pct != null && r.in_pct < 80) ? "ok" : "bad";
        return `<tr><td>${i ? "" : esc(d.name)}</td><td class="nw">${esc(fmtDay(r.day))}</td><td>${_t("insights.kwh", { p0: k1(r.own_in), p1: k1(r.own_out) })}</td><td>${_t("insights.kwh", { p0: k1(r.hp_in), p1: k1(r.hp_out) })}</td><td class="${cls}">${r.counted_pct == null ? _t("insights.too_little_to_judge") : r.counted_pct + "%"}</td><td>${i || x.round_trip == null ? "" : x.round_trip + "%"}</td></tr>`;
      }).join("");
    }).join("");
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:scale-balance"></ha-icon>${_t("insights.energy_check")}</h2>
      <div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.day")}</th><th>${_t("insights.the_battery_counted_in_out")}</th><th>${_t("insights.homepower_counted")}</th><th>${_t("insights.counted_by_homepower")}</th><th>${_t("insights.its_own_round_trip")}</th></tr>${rows}</table></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.batteries_that_keep_their_own_lifetime")}</p></div>`;
  },

  // Which HomePower sensor goes in each slot of Home Assistant's Energy dashboard, whether it is there now, and a warning when
  // the same energy is in it twice (HomePower's whole-house figure and a smart meter's, for instance).
  _energyGuideCard() {
    const e = (this.data.entity_ids || {}).energy;
    if (!e || !e.grid_in) return "";
    const prefs = this._energyPrefs && oldForm(this._energyPrefs), used = new Set();
    const walk = (x) => { if (Array.isArray(x)) x.forEach(walk); else if (x && typeof x === "object") for (const [k, v] of Object.entries(x)) { if (k.startsWith("stat_") && typeof v === "string") used.add(v); else walk(v); } };
    if (prefs) walk(prefs.energy_sources || []);
    const nm = (id) => (((this._hass.states || {})[id] || {}).attributes || {}).friendly_name || id;
    const has = (id) => !prefs ? "" : used.has(id) ? `<span class="chip ok">${_t("insights.in_it")}</span>` : `<span class="chip">${_t("insights.not_in_it")}</span>`;
    const row = (slot, id, note, chip) => id ? `<tr><td>${slot}</td><td>${esc(nm(id))}<div class="sub" style="font-size:11px;color:var(--secondary-text-color)">${esc(id)}</div></td><td>${chip != null ? chip : has(id)}</td><td class="sub" style="font-size:12px">${note || ""}</td></tr>` : "";
    // the two solar figures are either/or: with one in it, the other is not something missing
    const solarChip = (id, other) => prefs && other && used.has(other) && !used.has(id) ? `<span class="chip">${_t("insights.using_the_other")}</span>` : null;
    const names = Object.fromEntries((this.data.devices || []).map((d) => [d.device_id, d.name]));
    let rows = row(_t("insights.grid_consumption"), e.grid_in, _t("insights.from_your_glow_display_s_own"))
      + row(_t("insights.return_to_grid"), e.grid_out, "")
      + row(_t("insights.solar_production"), e.solar, _t("insights.all_your_solar_the_batteries_panels"), solarChip(e.solar, e.solar_used))
      + row(_t("insights.solar_production_or_this_instead"), e.solar_used, _t("insights.the_part_of_that_solar_actually"), solarChip(e.solar_used, e.solar))
      + Object.entries(e.batteries || {}).map(([d, b]) => row(_t("insights.battery_energy_going_in"), b.in, esc(names[d] || d)) + row(_t("insights.battery_energy_coming_out"), b.out, esc(names[d] || d))).join("");
    // its power and charge level (#1073): HomePower's battery power is + while charging, which the dashboard calls Inverted
    const all = this.data.entity_ids, power = Object.entries(all.devices || {});
    rows += row(_t("insights.grid_power"), all.grid_power, _t("insights.choose_standard"))
      + power.map(([d, b]) => row(_t("insights.battery_power"), b.power, _t("insights.choose_inverted", { name: esc(names[d] || d) })) + row(_t("insights.battery_state_of_charge"), b.soc, _t("insights.where_your_home_assistant_asks", { name: esc(names[d] || d) }))).join("");
    const warn = [];
    if (prefs) {
      // what each slot of the dashboard holds: the grid's energy in, out, and the solar sources
      const slot = { from: new Set(), to: new Set(), solar: new Set() }, bat = { in: new Set(), out: new Set() };
      for (const src of prefs.energy_sources || []) {
        if (src.type === "grid") {
          for (const f of [...(src.flow_from || []), src]) if (f.stat_energy_from) slot.from.add(f.stat_energy_from);
          for (const f of [...(src.flow_to || []), src]) if (f.stat_energy_to) slot.to.add(f.stat_energy_to);
        } else if (src.type === "solar" && src.stat_energy_from) slot.solar.add(src.stat_energy_from);
        else if (src.type === "battery") { bat.out.add(src.stat_energy_from); bat.in.add(src.stat_energy_to); }
      }
      // one of HomePower's own in another's place: counted backwards, or as something it is not (#1126)
      const misplaced = (id, label, own) => { if (id && !own.has(id) && [...Object.values(slot), ...Object.values(bat)].some((s) => s.has(id))) warn.push(_t("insights.sensor_in_the_wrong_slot", { name: nm(id), slot: label })); };
      misplaced(e.grid_in, _t("insights.grid_consumption"), slot.from); misplaced(e.grid_out, _t("insights.return_to_grid"), slot.to);
      for (const id of [e.solar, e.solar_used]) misplaced(id, _t("insights.solar_production"), slot.solar);
      for (const b of Object.values(e.batteries || {})) { misplaced(b.in, _t("insights.battery_energy_going_in"), bat.in); misplaced(b.out, _t("insights.battery_energy_coming_out"), bat.out); }
      // (chosen as Inverted, the dashboard makes a sensor of its own from it: stat_rate is then that one)
      const plain = (src) => (src.power_config || {}).stat_rate || (src.power_config ? null : src.stat_rate);
      for (const src of prefs.energy_sources || []) {
        const mine = src.type === "battery" && power.find(([, b]) => b.power && b.power === plain(src));
        if (mine) warn.push(_t("insights.battery_power_is_in_backwards", { name: names[mine[0]] || mine[0] }));
        if (src.type === "grid" && all.grid_power && (src.power_config || {}).stat_rate_inverted === all.grid_power) warn.push(_t("insights.grid_power_is_in_backwards"));
      }
      const others = (set, mine) => [...set].filter((x) => x !== mine).map((x) => nm(x));
      if (slot.from.has(e.grid_in) && others(slot.from, e.grid_in).length) warn.push(_t("insights.your_energy_dashboard_s_grid_consumption", { p0: others(slot.from, e.grid_in).join(", ") }));
      if (slot.to.has(e.grid_out) && others(slot.to, e.grid_out).length) warn.push(_t("insights.its_return_to_grid_has_homepower", { p0: others(slot.to, e.grid_out).join(", ") }));
      if (e.solar_used && slot.solar.has(e.solar) && slot.solar.has(e.solar_used)) warn.push(_t("insights.your_energy_dashboard_s_solar_production"));
      else if (e.solar_used && slot.solar.has(e.solar_used) && others(slot.solar, e.solar_used).length) warn.push(_t("insights.its_solar_production_has_homepower_s", { p0: others(slot.solar, e.solar_used).join(", ") }));
      const notMine = [...slot.solar].filter((x) => x !== e.solar && x !== e.solar_used).map((x) => nm(x));
      if (slot.solar.has(e.solar) && notMine.length) warn.push(_t("insights.its_solar_production_has_homepower_s_2", { p0: notMine.join(", ") }));
    }
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:lightning-bolt-circle"></ha-icon>${_t("insights.energy_dashboard")}</h2>
      ${warn.map((w) => `<div class="banner warn">${esc(w)}</div>`).join("")}
      <div class="tblw"><table class="tbl"><tr><th>${_t("insights.energy_dashboard_slot")}</th><th>${_t("insights.homepower_sensor")}</th><th>${prefs ? _t("insights.in_your_dashboard") : ""}</th><th></th></tr>${rows}</table></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.add_these_in_settings_dashboards_energy", { p0: prefs ? "" : _t("insights.homepower_could_not_read_your_energy") })}</p></div>`;
  },

  // How much of each day each battery could be read: dropouts and the longest one.
  _readingsCard() {
    const av = this.live.availability || {};
    const rows = this.data.devices.map((d) => {
      const days = (av[d.device_id] || []).filter((r) => r.online_pct != null);
      if (!days.length) return "";
      const today = days[days.length - 1], week = days.slice(-7);
      const pct = (r) => r.online_pct == null ? "–" : `${r.online_pct}%`;
      const worst = week.reduce((m, r) => Math.max(m, r.longest_min), 0), drops = week.reduce((n, r) => n + r.dropouts, 0);
      const cls = today.online_pct >= 99 ? "ok" : today.online_pct < 90 ? "bad" : "";
      return `<tr><td>${esc(d.name)}</td><td class="${cls}">${pct(today)}</td><td>${today.dropouts}</td><td>${drops}</td><td>${worst >= 60 ? (worst / 60).toFixed(1) + " h" : drops && worst < 1 ? _t("insights.under_a_minute") : _t("panel.min", { p0: worst.toFixed(0) })}</td></tr>`;
    }).join("");
    if (!rows) return "";
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:lan-disconnect"></ha-icon>${_t("insights.readings")}</h2>
      <div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.readable_today")}</th><th>${_t("insights.dropouts_today")}</th><th>${_t("insights.dropouts_last_7_days")}</th><th>${_t("insights.longest_dropout_last_7_days")}</th></tr>${rows}</table></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.how_much_of_the_time_homepower")}</p></div>`;
  },

  // Batteries told only to Charge or Hold, picking their own rate, whatever their make (once EcoFlow only: #862).
  _controlReportCard() {
    const rows = this.data.devices.map((d) => {
      const r = ((this.live.devices || {})[d.device_id] || {}).report;
      if (!r) return "";
      const cls = r.verdict === "unreliable" ? "bad" : r.sent >= 3 && r.worked / r.sent >= 0.8 ? "ok" : "";
      return `<tr><td>${esc(d.name)}</td><td>${_t("insights.of", { worked: r.worked, sent: r.sent })}</td><td>${r.avg_reaction_s == null ? "–" : r.avg_reaction_s + " s"}</td><td>${r.charge_rate_w ? fmtW(r.charge_rate_w) : "–"}</td><td>${r.follows_plan_pct == null ? "–" : r.follows_plan_pct + "%"}</td><td class="${cls}">${esc(r.advice)}</td></tr>`;
    }).join("");
    if (!rows) return "";
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:clipboard-pulse"></ha-icon>${_t("insights.battery_control_report")}</h2>
      <div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.commands_that_worked")}</th><th>${_t("insights.average_reaction")}</th><th>${_t("insights.real_charge_rate")}</th><th>${_t("insights.followed_the_plan")}</th><th>${_t("insights.verdict")}</th></tr>${rows}</table></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.built_from_homepower_s_log_of")}</p></div>`;
  },

  _weatherText() {
    const w = this.live.weather || {};
    if (!w.status) return _t("insights.switch_the_first_option_on_pick");
    const bits = [w.tomorrow_c == null ? "" : w.today ? _t("insights.today_c_from", { today_c: w.tomorrow_c, source: w.source }) : _t("insights.tomorrow_c_from", { tomorrow_c: w.tomorrow_c, source: w.source }), w.lately_c != null ? _t("insights.lately_about_c", { lately_c: w.lately_c }) : "",
      w.k_wh_per_degree != null ? _t("insights.your_house_uses_about_kwh_more", { p0: (w.k_wh_per_degree / 1000).toFixed(2), days_learned: w.days_learned }) : "", w.extra_wh ? _t("insights.expected_extra_use_kwh", { p0: (w.extra_wh / 1000).toFixed(1) }) : ""].filter(Boolean);
    return _t("insights.status", { p0: bits.join(" · "), p1: bits.length ? ". " : "", status: w.status });
  },

  _healthCard() {
    const h = (this.live.health || {}), rows = this.data.devices.map((d) => {
      const x = h[d.device_id] || { efficiency: [], warning: null }, e = x.efficiency || [];
      return `<tr><td>${esc(d.name)}</td><td>${e.length ? e.map(([, v]) => v + "%").join(" → ") : _t("insights.not_enough_history_yet")}${x.left_out_weeks ? ` <span class="sub">(${x.left_out_weeks === 1 ? _t("insights.1_week_left_out_as_bad") : _t("insights.weeks_left_out_as_bad_data", { left_out_weeks: x.left_out_weeks })})</span>` : ""}</td><td>${x.warning ? `<span style="color:var(--hp-err)">${esc(x.warning)}</span>` : x.less_used ? _t("insights.lower_less_used") : e.length >= 3 ? _t("insights.steady") : "–"}</td><td>${this._cyclingText(x.cycling)}</td><td>${this._capacityText(x)}</td></tr>`;
    }).join("");
    if (!rows) return "";
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:heart-pulse"></ha-icon>${_t("insights.battery_health_weekly_round_trip_efficiency")}</h2>
      <div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.last_weeks_oldest_newest")}</th><th>${_t("insights.trend")}</th><th>${_t("insights.worth_cycling_in_the_next_24")}</th><th>${_t("insights.capacity")}</th></tr>${rows}</table></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.energy_out_divided_by_energy_in")}</p>${this._badDataNote()}</div>`;
  },

  // Settings > Bad data (#285): the periods left out, and a line naming a battery that is not there.
  _badDataNote() {
    const b = this.live.bad_data;
    if (!b) return "";
    const n = Object.values(b.periods || {}).reduce((a, x) => a + x.length, 0), miss = (b.unmatched || []).map(esc).join(", ");
    return `<p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${n === 1 ? _t("insights.1_period_is_marked_as_bad") : _t("insights.periods_are_marked_as_bad_data", { n })}${miss ? ` <span style="color:var(--hp-err)">${_t("insights.no_battery_is_called", { miss })}</span>` : ""}</p>`;
  },

  _capacityText(x) {
    const parts = [];
    if (x.capacity_wh != null) parts.push(_t("insights.of_2", { p0: fmtKwh(x.capacity_wh), p1: fmtKwh(x.set_wh || 0), p2: Math.round(100 * x.capacity_wh / Math.max(1, x.set_wh || 0)) }));
    else parts.push(x.capacity_runs ? _t("insights.measuring_of_3_long_runs", { capacity_runs: x.capacity_runs }) : _t("insights.not_measured_yet"));
    if (x.soh != null) parts.push(_t("insights.health", { soh: x.soh }));
    return esc(parts.join(", "));
  },

  _csvLink(file, rows) {
    const csv = rows.map((r) => r.map(U.csvCell).join(",")).join("\n");      // (a cell like a formula is not run: U.csvCell)
    const urls = (this._csvUrls ||= new Map());          // one blob per distinct content: not a new one (never freed) on every refresh
    if (!urls.has(csv)) {
      if (urls.size >= 12) { const [k, u] = urls.entries().next().value; URL.revokeObjectURL(u); urls.delete(k); }
      urls.set(csv, URL.createObjectURL(U.csvBlob(csv)));
    }
    return `<a class="btn sm" download="${esc(file)}" href="${urls.get(csv)}">${_t("insights.download_csv")}</a>`;
  },

  _tariffCsv(t) {
    const rows = [[_t("insights.tariff"), t.days === 1 ? _t("insights.import_last_days_one") : _t("insights.import_last_days", { days: t.days }), _t("insights.export_earned"), _t("insights.standing"), _t("insights.total")], ...t.tariffs.map((x) => [x.name, x.import_cost, x.export_earned, x.standing, x.total])];
    const m = t.monthly;
    if (m && m.months && m.months.length) {
      const names = Object.keys(m.totals);
      rows.push([], [_t("insights.month"), ...names], ...m.months.map((mo, i) => [mo, ...names.map((n) => m.totals[n][i])]));
    }
    return `<div style="margin:6px 0">${this._csvLink("tariff-comparison.csv", rows)}</div>`;
  },

  _whatifCard() {
    const w = this._whatif || {}, cur = esc(this.live.currency || "£"), v = (k, d) => (w.in ? w.in[k] : d);
    const box = (id, label, val, max = 100) => `<div class="f"><label>${label}</label><input type="number" id="wi-${id}" min="0" max="${max}" value="${val}"></div>`;
    let res = "";
    if (w.error) res = `<div class="err">${esc(w.error)}</div>`;
    else if (w.result) {
      const r = w.result, q = w.ran || w.in, d = r.alt.cost - r.base.cost, row = (l, x) => `<tr><td>${l}</td><td>${U.fmtMoney(cur, x.cost)}</td><td>${x.import_kwh} kWh</td><td>${x.export_kwh} kWh</td></tr>`;
      res = `<div class="tblw"><table class="tbl"><tr><th></th><th>${r.days === 1 ? _t("insights.cost_over_days_one") : _t("insights.cost_over_days", { days: r.days })}</th><th>${_t("insights.imported")}</th><th>${_t("insights.exported")}</th></tr>
        ${row(_t("insights.now_reserve_cheap_top_up", { br: q.br, bc: q.bc }), r.base)}${row(_t("insights.what_if_reserve_cheap_top_up", { ar: q.ar, ac: q.ac }) + (q.ak ? `, ${_t("insights.whatif_plus_kwh", { kwh: q.ak })}` : "") + ((q.as ?? 100) !== 100 ? `, ${_t("insights.whatif_solar_pct", { pct: q.as })}` : ""), r.alt)}</table></div>
        <p style="margin:8px 0"><b>${d < -0.004 ? _t("insights.the_what_if_would_have_saved", { cur, p0: (-d).toFixed(2) }) : d > 0.004 ? _t("insights.the_what_if_would_have_cost", { cur, p0: d.toFixed(2) }) : _t("insights.no_difference")}</b> ${r.days === 1 ? _t("insights.over_those_days_on_for_kwh_one", { p0: esc(r.tariff), capacity_kwh: r.capacity_kwh, max_kw: r.max_kw }) : _t("insights.over_those_days_on_for_kwh", { days: r.days, p0: esc(r.tariff), capacity_kwh: r.capacity_kwh, max_kw: r.max_kw })}</p>`;
    }
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:flask-outline"></ha-icon>${_t("insights.what_if_i_changed_the_battery")}</h2>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin-top:0">${_t("insights.replays_your_recorded_house_load_and")}</p>
      <div class="two">${box("br", _t("insights.now_reserve"), v("br", 10))}${box("bc", _t("insights.now_cheap_top_up_to"), v("bc", 0))}</div>
      <div class="two">${box("ar", _t("insights.what_if_reserve"), v("ar", 10))}${box("ac", _t("insights.what_if_cheap_top_up_to"), v("ac", 80))}</div>
      <div class="two">${box("ak", _t("insights.whatif_add_kwh"), v("ak", 0), 500)}${box("as", _t("insights.whatif_solar"), v("as", 100), 1000)}</div>
      <button class="btn pri" data-act="whatif-run">${_t("insights.compare")}</button>${res ? `<div style="margin-top:10px">${res}</div>` : ""}
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.an_estimate_95_one_way_efficiency")}</p></div>`;
  },

  // What each money setting would save, or saves already (#1441): asked for with the button, as it replays weeks of use.
  _savingsCard() {
    if (!(this.data.settings || {}).savings_check) return "";
    const s = this._savings || {}, cur = esc(this.live.currency || "£"), r = s.result;
    const name = (k, pct) => ({ cheap_pct: pct ? _t("insights.savings_cheap", { pct }) : _t("insights.savings_cheap_none"), save_for_peak: _t("insights.savings_peak"),
      hold_for_dearer: _t("insights.savings_dearer"), export_discharge: _t("insights.savings_export") })[k];
    let res = s.error ? `<div class="err" role="alert">${esc(s.error)}</div>` : "";
    if (r) {
      const words = (x) => (Math.abs(x.month) < 0.2 ? _t("insights.savings_same") : x.on ? (x.month > 0 ? _t("insights.savings_has", { p0: U.fmtMoney(cur, x.month) }) : _t("insights.savings_costs", { p0: U.fmtMoney(cur, -x.month) }))
        : x.month > 0 ? _t("insights.savings_would", { p0: U.fmtMoney(cur, x.month) }) : _t("insights.savings_would_cost", { p0: U.fmtMoney(cur, -x.month) }));
      const b = r.best, all = ["cheap_pct", "save_for_peak", "hold_for_dearer", "export_discharge"].filter((k) => (k === "cheap_pct" ? b[k] !== r.cheap_pct : b[k] !== undefined && b[k] !== ((r.rows.find((x) => x.key === k) || {}).on)));
      res = `<div class="tblw"${r.rows.length ? "" : " hidden"}><table class="tbl"><tr><th>${_t("insights.savings_setting")}</th><th>${_t("insights.savings_now")}</th><th>${_t("insights.savings_month")}</th></tr>
        ${r.rows.map((x) => `<tr><td>${esc(name(x.key, x.pct))}</td><td>${x.key === "cheap_pct" && !x.on ? _t("insights.savings_to", { pct: r.cheap_pct }) : x.on ? _t("insights.savings_on") : _t("insights.savings_off")}</td><td>${words(x)}</td></tr>`).join("")}</table></div>
        <p style="margin:8px 0"><b>${b.same || b.month < 0.2 ? _t("insights.savings_best_now") : _t("insights.savings_best", { p0: U.fmtMoney(cur, b.month) })}</b>${b.same || b.month < 0.2 ? "" : ` ${all.map((k) => esc(k === "cheap_pct" || b[k] ? name(k, b.cheap_pct) : _t("insights.savings_switch_off", { p0: name(k) }))).join("; ")}.`}</p>
        <p class="sub">${_t("insights.savings_from", { days: r.days, tariff: esc(r.tariff) })}</p>`;
    }
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:piggy-bank-outline"></ha-icon>${_t("insights.savings_title")}</h2>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color);margin-top:0">${_t("insights.savings_lead")}</p>
      <button class="btn pri" data-act="savings-run"${s.busy ? " disabled" : ""}>${s.busy ? _t("insights.savings_busy") : _t("insights.savings_run")}</button>${res ? `<div style="margin-top:10px">${res}</div>` : ""}</div>`;
  },

  _trendCard() {
    const tr = this.live.trend || {};
    const has = (d, i) => ((tr[d.device_id] || {}).days || []).some((r) => r[i] != null);
    if (!this.data.devices.some((d) => has(d, 1) || has(d, 2))) return "";
    // (a battery that reports neither is listed too, saying so: left out, it looked like a battery lost, #863)
    const rows = this.data.devices.map((d) => {
      const x = tr[d.device_id], f = (i, dp) => (has(d, i) ? x.days.slice(-14).map((r) => (r[i] == null ? "–" : r[i].toFixed(dp))).join(" ") : _t("insights.check_not_reported"));
      if (!has(d, 1) && !has(d, 2)) return `<tr><td>${esc(d.name)}</td><td>${f(1, 0)}</td><td>${f(2, 1)}</td><td>–</td></tr>`;
      return `<tr><td>${esc(d.name)}</td><td>${f(1, 0)}</td><td>${f(2, 1)}</td><td>${x.warning ? `<span style="color:var(--hp-err)">${esc(x.warning)}</span>` : x.days.length >= 5 ? _t("insights.steady") : "–"}</td></tr>`;     // (as many days as the check needs, core/insights.HealthTrend)
    }).join("");
    const series = this.data.devices.map((d, i) => ({ key: d.device_id, name: d.name, color: this._color(i), pts: (((tr[d.device_id] || {}).days) || []).filter((r) => r[1] != null).map((r) => ({ t: Date.parse(`${r[0]}T12:00Z`), v: r[1] })) })).filter((s) => s.pts.length >= 2);
    let chart = "";
    if (series.length) {
      const all = series.flatMap((s) => s.pts), shown = series.filter((s) => !this._isHidden("temp", s.key)), vs = (shown.length ? shown : series).flatMap((s) => s.pts).map((p) => p.v), nt = this._niceTicks(Math.floor(Math.min(...vs) - 2), Math.ceil(Math.max(...vs) + 2), 4);
      chart = this._plot(shown, { lo: nt.lo, hi: nt.hi, ticks: nt.ticks, tmin: Math.min(...all.map((p) => p.t)), tmax: Math.max(...all.map((p) => p.t)), fmtY: (v) => `${Math.round(v)}°`, height: 150, ariaLabel: _t("insights.hottest_temperature_each_day") })
        + `<div class="legend">${this._legend("temp", series)}</div>`;
    }
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:thermometer-lines"></ha-icon>${_t("insights.battery_temperature_and_pack_balance")}</h2>${chart}
      <div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.hottest_each_day_c")}</th><th>${_t("insights.pack_voltage_spread")}</th><th>${_t("insights.status_2")}</th></tr>${rows}</table></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.last_14_days_oldest_to_newest")}</p></div>`;
  },

  _gridEventsCard() {
    const ev = this.live.grid_events || [];
    if (!ev.length) return "";
    const dur = (e) => { const m = Math.max(0, Math.round(((e.end ? Date.parse(e.end) : Date.now()) - Date.parse(e.start)) / 60000)); return m < 60 ? _t("insights.min", { m }) : _t("insights.h_min", { p0: Math.floor(m / 60), p1: m % 60 }); };
    const pc = (v) => (v == null ? "–" : `${Math.round(v)}%`);
    const rows = ev.map((e) => `<tr><td>${esc(new Date(e.start).toLocaleString(U.loc(), this._tzOpt()))}</td><td>${esc(e.name)}</td><td>${e.end ? dur(e) : `<b>${_t("insights.still_down", { p0: dur(e) })}</b>`}</td><td>${pc(e.soc_start)} → ${e.end ? pc(e.soc_end) : "…"}</td></tr>`).join("");
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:transmission-tower-off"></ha-icon>${_t("insights.grid_outages")}</h2>
      <div class="tblw"><table class="tbl"><tr><th>${_t("insights.started")}</th><th>${_t("insights.battery")}</th><th>${_t("insights.lasted")}</th><th>${_t("insights.charge")}</th></tr>${rows}</table></div>
      <div style="margin:6px 0">${this._csvLink("grid-outages.csv", [[_t("insights.started"), _t("insights.ended"), _t("insights.battery"), _t("insights.lasted"), _t("insights.charge_at_start"), _t("insights.charge_at_end")], ...ev.map((e) => [e.start, e.end || "", e.name, dur(e), e.soc_start, e.soc_end])])}</div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.each_time_a_battery_reported_the")}</p></div>`;
  },

  // A column chart drawn like _plot: a fixed height in pixels and HTML axis labels at the panel's own text size, the drawing
  // stretched to the width it is given. (A viewBox shown at width:100% grew with the window: twice the size, labels and all,
  // on a wide screen.) o: {n columns, lo, hi, ticks, fmtY, height, aria, xlabs: [{i, text}], body(cx, Y, gw) -> SVG}.
  _colPlot(o) {
    const W = 1000, H = 200, { n, lo, hi } = o, ticks = o.ticks || [], height = o.height || 180, gw = W / n;
    const Y = (v) => H - ((v - lo) / Math.max(1e-9, hi - lo)) * H;
    const cx = (i) => (i + 0.5) * gw;
    const grid = ticks.map((v) => `<line x1="0" x2="${W}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}" stroke="var(--divider-color)" stroke-opacity="${v === 0 && lo < 0 ? 1 : 0.5}" ${v === 0 && lo < 0 ? "" : 'stroke-dasharray="3 4"'} vector-effect="non-scaling-stroke"/>`).join("");
    const ylab = ticks.map((v) => `<span style="top:${((Y(v) / H) * 100).toFixed(2)}%">${o.fmtY(v)}</span>`).join("");
    const xlab = o.xlabs.map(({ i, text }) => `<span style="left:${((cx(i) / W) * 100).toFixed(2)}%">${esc(text)}</span>`).join("");
    return `<div class="plot"><div class="plot-y" style="height:${height}px">${ylab}</div>
      <div class="plot-main"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="height:${height}px" role="img" aria-label="${esc(o.aria)}">${grid}${o.body(cx, Y, gw)}</svg>
      <div class="plot-x cols">${xlab}</div></div></div>`;
  },

  _monthChart(m, cur) {
    const names = Object.keys((m || {}).totals || {}), months = (m || {}).months || [];
    if (months.length < 2 || !names.length) return "";
    const shown = names.filter((n) => !this._isHidden("month", n));
    const vals = shown.flatMap((n) => m.totals[n]), hi = Math.max(1, ...vals), lo = Math.min(0, ...vals);
    const nt = this._niceTicks(lo, hi, 4);                       // the scale runs to the rounded ticks, so the top line and label stay inside the chart
    const body = (cx, Y, gw) => {
      const bw = Math.min(gw * 0.8 / Math.max(1, shown.length), gw * 0.16);       // a few months: slim bars, not slabs
      return months.map((mo, i) => shown.map((n, k) => {
        const j = names.indexOf(n), v = m.totals[n][i], x = cx(i) - (bw * shown.length) / 2 + k * bw;      // a tariff keeps its colour
        return `<rect x="${x.toFixed(1)}" y="${Math.min(Y(v), Y(0)).toFixed(1)}" width="${(bw * 0.88).toFixed(1)}" height="${Math.max(1, Math.abs(Y(v) - Y(0))).toFixed(1)}" fill="${SERIES[j % SERIES.length]}"><title>${esc(n)}, ${mo}: ${U.fmtMoney(cur, v)}</title></rect>`;
      }).join("")).join("");
    };
    const f = m.cheaper_than_current;
    return `<h3 style="margin:14px 0 4px;font-size:14px">${_t("insights.month_by_month")}</h3>
      ${f ? `<div class="banner warn">${_t("insights.has_been_cheaper_than_for_the", { p0: esc(f.tariff), p1: esc(f.current), months: f.months, cur, p2: f.saved.toFixed(2) })}</div>` : ""}
      ${this._colPlot({ n: months.length, lo: nt.lo, hi: nt.hi, ticks: nt.ticks, height: 180, aria: _t("insights.cost_of_each_tariff_by_month"), body,
        fmtY: (tv) => (Number.isInteger(tv) ? `${tv < 0 ? "−" : ""}${cur}${Math.abs(tv)}` : U.fmtMoney(cur, tv)), xlabs: months.map((mo, i) => ({ i, text: mo.slice(2) + (i === months.length - 1 ? "*" : "") })) })}
      <div class="legend">${this._legend("month", names.map((n, j) => ({ key: n, name: n, color: SERIES[j % SERIES.length] })))}</div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.the_month_is_still_in_progress")}</p>`;
  },

  _tariffCard(cur) {
    const t = this._tariffs;
    if (!t || (!t.error && !Array.isArray(t.tariffs))) return "";      // nothing (or an unexpected answer): no card, not a broken tab
    if (t.error) return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:scale-balance"></ha-icon>${_t("insights.tariff_comparison")}</h2><div class="err">${esc(t.error)}</div></div>`;
    if (!t.tariffs.length) return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:scale-balance"></ha-icon>${_t("insights.tariff_comparison")}</h2><p class="sub" style="color:var(--secondary-text-color)">${_t("insights.list_other_tariffs_in_settings_compare")}</p></div>`;
    const best = t.tariffs[0].total;
    const rows = t.tariffs.map((x, i) => `<tr><td>${esc(x.name)}${i === 0 ? ` <span class="chip">${_t("insights.cheapest")}</span>` : ""}</td><td>${U.fmtMoney(cur, x.import_cost)}</td><td>${x.export_earned ? U.fmtMoney(cur, -x.export_earned) : "–"}</td><td>${x.standing ? cur + x.standing.toFixed(2) : "–"}</td><td><b>${U.fmtMoney(cur, x.total)}</b></td><td>${i === 0 ? "" : "+" + cur + (x.total - best).toFixed(2)}</td></tr>`).join("");
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:scale-balance"></ha-icon>${t.days === 1 ? _t("insights.tariff_comparison_last_days_one") : _t("insights.tariff_comparison_last_days", { days: t.days })}</h2>
      <div class="tblw"><table class="tbl"><tr><th>${_t("insights.tariff")}</th><th>${_t("insights.import")}</th><th>${_t("insights.export")}</th><th>${_t("insights.standing")}</th><th>${_t("insights.total")}</th><th>${_t("insights.vs_cheapest")}</th></tr>${rows}</table></div>
      ${this._monthChart(t.monthly, cur)}${this._tariffCsv(t)}
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.your_recorded_usage_kwh_imported_kwh", { import_kwh: t.import_kwh, export_kwh: t.export_kwh })}</p></div>`;
  },

  // Bars (what was measured) with the forecast as a dashed line and dots: two charts drawn the same way, by day and by hour.
  // Colours: the two series' validated pair (blue forecast, orange measured, passes light and dark backgrounds), and the
  // forecast also differs by shape (dashed line + dots) so colour is never the only cue.
  _fcChart(rows, o) {
    const showF = !this._isHidden("solar", "forecast"), showA = !this._isHidden("solar", "actual");
    if (!rows.some((r) => r.forecast != null || r.actual != null)) return `<div class="sub" style="color:var(--secondary-text-color)">${_t("insights.nothing_recorded_yet")}</div>`;
    const n = rows.length, vals = rows.flatMap((r) => [showF ? r.forecast : null, showA ? r.actual : null]).filter((v) => v != null);
    const nt = this._niceTicks(0, Math.max(0.1, ...vals), 4);
    const fmt = (v) => (v == null ? "–" : `${v < 10 ? v.toFixed(2) : v.toFixed(1)} kWh`);
    const every = Math.max(1, Math.ceil(n / 8));                 // at most about eight labels: they fit half the width on a laptop
    const xlabs = rows.map((r, i) => ((i % every === 0 && n - 1 - i >= every / 2) || i === n - 1 ? { i, text: o.xlab(r, i) } : null)).filter(Boolean);
    const body = (cx, Y, gw) => {
      const bw = gw * 0.62;
      let g = rows.map((r, i) => (showA && r.actual != null && r.actual > 0
        ? `<rect class="fc-bar" x="${(cx(i) - bw / 2).toFixed(1)}" y="${Y(r.actual).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, Y(0) - Y(r.actual)).toFixed(1)}" fill="${ACT}"/>` : "")).join("");
      let d = "", pen = false;                                   // the forecast line breaks where the forecast is not known
      rows.forEach((r, i) => { if (!showF || r.forecast == null) { pen = false; return; } d += `${pen ? "L" : "M"}${cx(i).toFixed(1)},${Y(r.forecast).toFixed(1)}`; pen = true; });
      if (d) g += `<path d="${d}" fill="none" stroke="${FC}" stroke-width="2" stroke-dasharray="6 4" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>`;
      // dots: round caps on a dash of no length, so they stay round when the drawing is stretched to the width
      const dots = rows.map((r, i) => (showF && r.forecast ? `M${cx(i).toFixed(1)},${Y(r.forecast).toFixed(1)}h0.01` : "")).join("");
      if (dots) g += ["var(--card-background-color, #fff)", FC].map((c, k) => `<path class="fc-dots" d="${dots}" fill="none" stroke="${c}" stroke-width="${k ? 7 : 11}" stroke-linecap="round" vector-effect="non-scaling-stroke"/>`).join("");
      // hover: the whole column is the target (bigger than the marks), and says both values
      return g + rows.map((r, i) => `<rect x="${(i * gw).toFixed(1)}" y="0" width="${gw.toFixed(1)}" height="200" fill="transparent"><title>${_t("insights.forecast_measured", { p0: esc(o.title(r)), p1: fmt(r.forecast), p2: fmt(r.actual) })}</title></rect>`).join("");
    };
    return this._colPlot({ n, lo: nt.lo, hi: nt.hi, ticks: nt.ticks, fmtY: (v) => String(v), height: 170, aria: o.aria, xlabs, body });
  },

  _solarForecastCard() {
    const c = this._solarCmp, sf = this.live.solar_forecast;
    if (!c || !Array.isArray(c.days) || !Array.isArray(c.hours) || (!sf && !c.days.some((r) => r.forecast != null))) return "";
    const src = { forecast_solar: _t("insights.forecast_solar"), solcast_solar: _t("insights.solcast"), open_meteo_solar_forecast: _t("insights.open_meteo") }[c.source] || _t("insights.the_solar_forecast");
    const today = c.days.length ? c.days[c.days.length - 1].day : c.day;
    // whole days only: today's measured solar is only what has come so far, against a forecast for the whole day
    const both = c.days.filter((r) => r.day !== today && r.forecast != null && r.actual != null && r.forecast > 0);
    const sumF = both.reduce((a, r) => a + r.forecast, 0), sumA = both.reduce((a, r) => a + r.actual, 0);
    const verdict = both.length >= 3 && sumF > 0
      ? `<p style="margin:4px 0">${both.length === 1 ? _t("insights.over_the_last_days_with_both_one", { p0: Math.round((100 * sumA) / sumF), p1: esc(src) })
        : _t("insights.over_the_last_days_with_both", { length: both.length, p0: Math.round((100 * sumA) / sumF), p1: esc(src) })}</p>` : "";
    const yday = c.days.length > 1 ? c.days[c.days.length - 2].day : null;
    const dayBtn = (d, label) => (d ? `<button class="btn sm ${c.day === d ? "pri" : ""}" data-act="solar-day" data-day="${esc(d)}">${label}</button>` : "");
    const md = (s) => { const [, m, dd] = String(s).split("-"); return `${+dd}/${+m}`; };
    const csv = this._csvLink("solar-forecast-vs-measured.csv", [["day", "forecast_kwh", "measured_kwh"], ...c.days.map((r) => [r.day, r.forecast, r.actual])]);
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:weather-sunny"></ha-icon>${_t("insights.solar_forecast_against_what_came")}</h2>
      ${c.measured ? "" : `<div class="banner">${_t("insights.none_of_your_batteries_reports_solar")}</div>`}
      ${verdict}
      <div class="fc2">
        <div><h3>${_t("insights.by_day")}</h3>
          ${this._fcChart(c.days, { xlab: (r) => md(r.day), title: (r) => (r.day === today ? _t("insights.today_so_far", { day: fmtDay(r.day) }) : fmtDay(r.day)), aria: _t("insights.solar_forecast_and_measured_solar_for") })}</div>
        <div><h3>${_t("insights.by_hour", { p0: md(c.day) })} <span class="durs">${dayBtn(yday, _t("insights.yesterday"))} ${dayBtn(today, _t("insights.today"))}</span></h3>
          ${this._fcChart(c.hours, { xlab: (r) => String(r.hour).padStart(2, "0"), title: (r) => `${fmtDay(c.day)} ${String(r.hour).padStart(2, "0")}:00`, aria: _t("insights.solar_forecast_and_measured_solar_for_2") })}</div>
      </div>
      <div class="legend">${this._legend("solar", [{ key: "actual", name: _t("insights.measured_solar"), color: ACT }, { key: "forecast", name: _t("insights.forecast"), mark: `<svg width="22" height="10" aria-hidden="true" style="vertical-align:middle"><line x1="0" x2="22" y1="5" y2="5" stroke="${FC}" stroke-width="2" stroke-dasharray="5 3"/><circle cx="11" cy="5" r="3.5" fill="${FC}"/></svg>` }])}<span style="color:var(--secondary-text-color)">kWh</span></div>
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.forecast_from_by_day_the_total", { p0: esc(src), p1: c.use_pct != null && c.use_pct !== 100 ? ` ${_t("insights.these_charts_show_the_forecast_as", { p0: +c.use_pct })}` : "", csv })}</p></div>`;
  },

  _solarStringsCard() {
    const devs = this.data.devices.filter((d) => ((this.live.devices || {})[d.device_id] || {}).pv);
    const blocks = devs.map((d) => { const h = this._pvHtml(this.live.devices[d.device_id].pv); return h ? `<h3>${esc(d.name)}</h3>${h}` : ""; }).join("");
    if (!blocks) return "";
    return `<div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:solar-panel"></ha-icon>${_t("insights.solar_strings")}</h2>${blocks}
      <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.each_string_is_compared_with_the")}</p></div>`;
  },

  _insightsView() {
    const L = this.live, E = L.energy || {}, cur = esc(L.currency || "£"), ids = this.data.entity_ids || {}, H = this._hist2 || {};
    const pts = (eid) => (H[eid] || []).filter((r) => r.mean != null).map((r) => ({ t: typeof r.start === "number" ? r.start : Date.parse(r.start), v: r.mean }));
    const powerSeries = [];
    if (ids.battery_power) powerSeries.push({ key: "battery", name: _t("insights.battery_power_charging"), color: SERIES[0], pts: pts(ids.battery_power) });
    if (ids.grid_power) powerSeries.push({ key: "grid", name: _t("insights.grid_importing"), color: SERIES[1], pts: pts(ids.grid_power) });
    const socSeries = this.data.devices.map((d, i) => ({ key: d.device_id, name: d.name, color: this._color(i), pts: pts(((ids.devices || {})[d.device_id] || {}).soc) }));
    const kwh = (k) => (E[k] || 0).toFixed(1);
    const rows = this.data.devices.map((d) => {
      const kin = "bat:" + d.device_id + "_in", kout = "bat:" + d.device_id + "_out";      // the lifetime counters' keys (never text)
      const cin = E[kin] || 0, out = E[kout] || 0;
      return `<tr><td>${esc(d.name)}</td><td>${kwh(kin)} kWh</td><td>${kwh(kout)} kWh</td><td>${cin >= 1 ? Math.round((out / cin) * 100) + "%" : "–"}</td><td>${(out / Math.max(d.capacity_wh / 1000, 0.1)).toFixed(1)}</td></tr>`;
    }).join("");
    const rng = ["6h", "12h", "24h", "3d", "7d", "30d"].map((r) => `<button class="btn sm ${((this._range || "24h") === r) ? "pri" : ""}" data-act="range" data-r="${r}">${r}</button>`).join(" ");
    const tile = (l, v, sub) => `<div class="card tile"><div class="lbl">${l}</div><div class="val">${v}</div><div class="sub">${sub}</div></div>`;
    return `<div class="bar-actions"><h2>${_t("insights.insights")}</h2></div>
      <div class="grid g-tiles">
        ${tile(_t("insights.saved_today"), U.fmtMoney(cur, L.savings && L.savings.today), _t("insights.estimate_avoided_import_minus_grid_charging"))}
        ${tile(_t("insights.saved_this_month"), U.fmtMoney(cur, L.savings && L.savings.month), L.price_now != null ? _t("insights.estimate_since_the_1st") : _t("insights.needs_prices_set_in_settings"))}
        ${tile(_t("insights.grid_imported"), `${kwh("grid_in")} kWh`, _t("insights.exported_kwh", { p0: kwh("grid_out") }))}
        ${tile(_t("insights.solar"), `${kwh("pv_in")} kWh`, E.pv_used_in != null && E.pv_since_used ? _t("insights.what_the_panels_gave_since_homepower", { p0: kwh("pv_used_in"), p1: kwh("pv_since_used") }) : _t("insights.as_reported_by_your_batteries"))}
        ${L.daily && L.daily.self_consumption != null ? tile(_t("insights.solar_used_at_home_today"), `${L.daily.self_consumption}%`, _t("insights.not_exported_to_the_grid")) : ""}
        ${L.daily && L.daily.cheap_share != null ? tile(_t("insights.cheap_rate_share_today"), `${L.daily.cheap_share}%`, _t("insights.of_the_grid_energy_you_imported")) : ""}
        ${L.export && L.export.price_now != null && L.export.buyback != null ? tile(_t("insights.exporting_now_pays"), U.fmtPrice(cur, L.export.price_now), _t("insights.buying_back_costs", { cur: "", p0: U.fmtPrice(cur, L.export.buyback), p1: L.export.pays ? _t("insights.worth_exporting") : "", p2: L.export.on ? "" : _t("insights.paid_export_is_off") })) : ""}
      </div>${this._solarForecastCard()}${this._tariffCard(cur)}${this._solarStringsCard()}${this._healthCard()}${this._energyCheckCard()}${this._readingsCard()}${this._energyGuideCard()}${this._controlReportCard()}${this._planCard()}${this._shadowCard()}${this._adviceCards()}${this._monthlyCard()}${this._trendCard()}${this._gridEventsCard()}${this._savingsCard()}${this._whatifCard()}
      <div class="card" style="margin-top:16px"><h2><ha-icon icon="mdi:battery-sync"></ha-icon>${_t("insights.batteries_since_homepower_started_recording")}</h2>
        <div class="tblw"><table class="tbl"><tr><th>${_t("insights.battery")}</th><th>${_t("insights.charged")}</th><th>${_t("insights.discharged")}</th><th>${_t("insights.round_trip")}</th><th>${_t("insights.cycles")}</th></tr>${rows || ""}</table></div>
        <p class="sub" style="font-size:12px;color:var(--secondary-text-color)">${_t("insights.these_are_also_home_assistant_sensors")}</p></div>
      <div class="card" style="margin-top:16px"><h2 style="flex-wrap:wrap"><ha-icon icon="mdi:chart-areaspline"></ha-icon>${_t("insights.history", { rng })}</h2>${this._tabError ? `<div class="err">${esc(this._tabError)}</div>` : ""}
        ${this._lineChart(powerSeries, "W", "power")}<h2 style="margin-top:16px">${_t("insights.charge_level")}</h2>${this._lineChart(socSeries, "%", "soc")}</div>`;
  },

  };
};
