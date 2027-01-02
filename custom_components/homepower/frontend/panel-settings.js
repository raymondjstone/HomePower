/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class). */
// Settings' sub-tabs: [id, icon] (their names are in _settingsView)
const SUBTABS = [["grid", "mdi:transmission-tower"], ["prices", "mdi:cash"], ["solar", "mdi:weather-sunny"], ["backup", "mdi:shield-home"],
  ["alerts", "mdi:bell"], ["extras", "mdi:lightbulb-on-outline"], ["system", "mdi:cog"]];

export default (U) => {
  const { MODES, SERIES, DAYS, esc, fmtW, fmtDay, fmtDM, fmtKwh, slug, CSS, _t, en } = U;
  return {
  // How the EcoFlow live feed is doing, so a feed that quietly fell back to polling says why.
  _liveText() {
    const l = this.live.ecoflow_live;
    if (!l || !l.on) return "";
    if (l.connected) return ` ${l.messages === 1 ? _t("settings.right_now_connected_updates_one") : _t("settings.right_now_connected_updates", { messages: l.messages })}`;
    return ` ${_t("settings.right_now_not_connected_so_readings", { p0: l.problem ? ` (${l.problem})` : "" })}`;
  },

  // The tariff the recorded import points to, with a button that fills the cheap-rate boxes (never applied by itself).
  _guessLine() {
    const g = this.live.tariff_guess;
    if (!g || !(g.windows || []).length) return "";
    if (((this.live.band_prices || {}).cheap_windows || []).length) return "";      // the meter's own prices give the hours: no guess beside them (#870)
    const [a, b] = g.windows[0], x = g.windows.slice(1).map(([p, q]) => `${p}-${q}`).join(", ");
    const st = this.data.settings || {}, bare = (v) => String(v || "").replace(/\s/g, "");
    const hm = (v) => String(v || "").slice(0, 5);        // (a time saved with seconds, 23:30:00, is the same hours as 23:30)
    if (hm(st.offpeak_start) === a && hm(st.offpeak_end) === b && bare(st.offpeak_extra) === bare(x)) return "";   // already the hours set (#405)
    const hours = g.windows.map(([p, q]) => `${p}-${q}`).join(", ");
    const msg = g.name ? _t("settings.your_import_looks_like", { p0: esc(g.name), p1: hours, share: g.share, days: g.days })
      : _t("settings.most_of_your_import_falls_in", { p1: hours, share: g.share, days: g.days });
    return `<p class="hint" style="margin:0 0 6px">${msg} <button class="btn sm" data-act="tariff-preset" data-a="${a}" data-b="${b}" data-x="${x}">${_t("settings.use_these_hours")}</button></p>`;
  },

  // The peak hours (#421): whether now is one, or when the next begins.
  _dearText() {
    const d = this.live.dear;
    if (!d) return "";
    const hm = (v) => new Date(v).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" }));
    return d.now ? ` ${_t("settings.dear_now_until", { until: hm(d.until) })}` : ` ${_t("settings.dear_next_at", { next: hm(d.next) })}`;
  },

  // The usual use following the temperature (#288): what it does to the coming day (today until midday).
  _tempLoadText() {
    const w = this.live.weather || {}, d = w.day_delta_wh;
    if (!(this.data.settings || {}).temp_load) return _t("settings.off_2");
    if (d == null) return w.k_wh_per_degree == null ? _t("settings.still_learning_how_the_temperature_changes") : _t("settings.no_forecast_temperature_for_tomorrow_yet");
    const kwh = Math.abs(d / 1000).toFixed(1);
    if (w.today) return d >= 0 ? _t("settings.today_about_kwh_more_than_lately", { kwh }) : _t("settings.today_about_kwh_less_than_lately", { kwh });
    return d >= 0 ? _t("settings.tomorrow_about_kwh_more_than_lately", { kwh }) : _t("settings.tomorrow_about_kwh_less_than_lately", { kwh });
  },

  // Planned power cuts (#293): the next one, and whether backup mode is on for it.
  _outageText() {
    const o = (this.live.advice || {}).outage;
    if (!o) return "";
    const when = new Date(o.start).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }));     // (the hint is escaped where it is shown)
    return o.active ? ` ${_t("settings.now_backup_mode_is_on_for", { when })}` : ` ${_t("settings.next", { when })}`;
  },

  // Free electricity sessions (#1442): the one under way or coming.
  _freeText() {
    const f = this.live.free;
    if (!f) return _t("settings.off_2");
    if (!f.known) return _t("settings.free_unknown");
    const at = (iso) => new Date(iso).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }));
    return f.on ? _t("settings.free_on") : f.start ? _t("settings.free_next", { start: at(f.start), end: at(f.end) }) : _t("settings.free_none");
  },

  // How much of the solar forecast to count on, as learnt (#1445).
  _learntForecastText() {
    const l = (this.live.solar_forecast || {}).learnt;
    if (!l) return "";
    return ` ${l.pct == null ? _t("settings.forecast_learn_wait", { days: l.days, need: l.need }) : _t("settings.forecast_learnt", { pct: l.pct, days: l.days })}`;
  },

  // Prices left blank, filled from the meter's price history (#612): what is used, and where it comes from.
  _bandPricesText(s) {
    const b = this.live.band_prices;
    if (!b || (s.price_peak != null && s.price_offpeak != null)) return "";
    const cur = this.live.currency || "", p = (v) => U.fmtPrice(cur, v, 4);
    if (s.price_peak != null) return ` ${_t("settings.band_cheap_used", { cheap: p(b.offpeak) })}`;      // (only the blank one is filled, #628)
    if (s.price_offpeak != null) return ` ${_t("settings.band_standard_used", { peak: p(b.peak) })}`;
    return ` ${_t("settings.band_prices_used", { peak: p(b.peak), cheap: p(b.offpeak) })}`;
  },

  // Backup mode from a number (#261): what it reads now.
  _stormText() {
    const st = (this.live.advice || {}).storm;
    if (!st || st.value == null) return "";
    return ` ${st.on ? _t("settings.now_backup_mode_is_on", { value: st.value }) : _t("settings.now", { value: st.value })}`;
  },

  // HomePower's updates (#281): what is installed, and what was found when it last looked.
  _updateText() {
    const u = this.live.update;
    if (!u) return _t("settings.off_2");
    if (u.error) return _t("settings.you_have_the_last_look_at", { installed: u.installed, error: u.error });
    if (!u.checked) return _t("settings.you_have_looking_at_the_releases", { installed: u.installed });
    return _t("settings.you_have", { installed: u.installed, p0: u.latest ? _t("settings.is_available", { version: u.latest.version }) : _t("settings.that_is_the_newest", { p0: u.betas ? _t("settings.betas_included") : _t("settings.release") }), p1: u.hacs ? "" : _t("settings.hacs_was_not_found_so_it") });
  },

  // The frost reserve (#263): tonight's forecast low and what is kept.
  _frostText() {
    const f = (this.live.advice || {}).frost;
    if (!f) return _t("settings.off_2");
    const low = f.low_c == null ? _t("settings.no_forecast_low_for_tonight_yet") : _t("settings.tonight_s_forecast_low_c", { low_c: f.low_c });
    const res = f.reserve_kwh == null ? _t("settings.still_learning_what_the_heater_uses") : f.guess ? _t("settings.reserve_kwh_its_power_for_6", { reserve_kwh: f.reserve_kwh }) : f.nights === 1 ? _t("settings.reserve_kwh_what_it_used_on_one", { reserve_kwh: f.reserve_kwh }) : _t("settings.reserve_kwh_what_it_used_on", { reserve_kwh: f.reserve_kwh, nights: f.nights });
    return `${low} ${res}${f.active ? ` ${_t("settings.keeping_now", { pct: f.pct })}` : ""}`;
  },

  // Heating as storage (#413): what HomePower has raised or lowered just now.
  _heatText() {
    const h = (this.live.advice || {}).heat;
    if (!h || !Object.keys(h.held || {}).length) return "";
    return " " + Object.entries(h.held).map(([e, x]) => (x.phase === "boost" ? _t("settings.heat_now_boost", { entity: e, set_to: x.set_to, base: x.base }) : _t("settings.heat_now_cut", { entity: e, set_to: x.set_to, base: x.base }))).join(" ");
  },

  // Live Octopus prices (#411): when they were last read and for which tariffs.
  _octopusText() {
    const o = (this.live.advice || {}).octopus;
    if (!o) return _t("settings.octopus_note_off");
    return o.at ? _t("settings.octopus_note_read", { at: new Date(o.at).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" })), tariffs: o.tariffs.join(", ") })
      : _t("settings.octopus_note_waiting");
  },

  _settingsView() {
    const s = this.data.settings || {};
    const num = (k, label, hint, step = 1) => ({ k, t: "num", label, hint, step, min: step === 1 && !/^(storm|frost)_(below|above)/.test(k) ? 0 : null });
    // Pushover's sounds: as loaded from Pushover, else its built-in ones; a saved sound in neither is still offered, once
    const sounds = this._poSounds || Object.fromEntries((this.live.pushover_sounds || []).map((x) => [x, x]));
    // each smart meter with a grid part, to be put in its own place in the grid reading order (#634)
    const gridMeters = (this.data.meters || []).filter((m) => m && m.meter_id && (m.channels || []).some((c) => c && c.role === "grid"));
    const SEC = [
      [_t("settings.grid_meter"), "mdi:transmission-tower", "grid", [
        { k: "grid_import_entity", t: "entity", dom: ["sensor"], label: _t("settings.smart_meter_import_sensor_optional"), hint: (this.live.meter_entity && !s.grid_import_entity ? `${_t("settings.using_automatically", { meter_entity: this.live.meter_entity })} ` : "") + _t("settings.power_w_kw_or_a_cumulative") },
        { k: "grid_export_entity", t: "entity", dom: ["sensor"], label: _t("settings.smart_meter_export_sensor_optional"), hint: _t("settings.subtracted_from_import_power_or_energy") },
        { k: "grid_invert", t: "bool", label: _t("settings.sensor_is_positive_when_exporting") },
        { k: "grid_order", t: "order", label: _t("settings.where_the_grid_reading_comes_from"), hint: (this.live.grid_source ? `${_t("settings.using_now", { grid_source: this.live.grid_source })} ` : _t("settings.no_grid_reading_right_now")) + _t("settings.the_first_one_with_a_reading"),
          items: [["sensor", _t("settings.the_sensor_chosen_above")], ...gridMeters.map((m) => [`meter:${m.meter_id}`, _t("settings.smart_meter_named", { name: m.name || m.meter_id })]),
            ["meter", gridMeters.length ? _t("settings.any_other_smart_meter") : _t("settings.a_smart_meter_added_on_the")], ["battery", _t("settings.a_battery_that_measures_the_whole")], ["glow", _t("settings.hildebrand_glow_the_display_s_live")], ["ihd", _t("settings.a_meter_reader_added_on_the_ihd")], ["cloud", _t("settings.ecoflow_s_cloud_figure")]], added: [["meter", "sensor"], ["ihd", "glow", "cloud"]], before: gridMeters.map((m) => `meter:${m.meter_id}`) }]],
      [_t("settings.limits"), "mdi:shield-check", "grid", [
        num("import_limit_w", _t("settings.house_import_limit_w"), _t("settings.caps_total_charging_with_peak_shaving")),
        { k: "peak_shaving", t: "bool", label: _t("settings.peak_shaving_discharge_to_keep_import") },
        num("export_limit_w", _t("settings.export_limit_w_0_none"), _t("settings.for_grid_connection_rules_g98_g99")),
        num("total_charge_limit_w", _t("settings.max_total_charge_w_0_none")), num("total_discharge_limit_w", _t("settings.max_total_discharge_w_0_none")),
        num("cooldown_s", _t("settings.re_apply_cooldown_s"), _t("settings.stops_the_same_command_being_re")),
        num("offline_after_min", _t("settings.show_a_battery_offline_after_minutes"), _t("settings.a_failed_read_is_often_just"))]],
      [_t("settings.zero_import_battery"), "mdi:scale-balance", "grid", [{ k: "zero_import_device", t: "device", label: _t("settings.keeps_grid_import_at_0_w") }]],
      [_t("settings.tariff_prices"), "mdi:cash", "prices", [
        { k: "tariff_presets", t: "presets", label: _t("settings.quick_fill_the_cheap_rate_hours") },
        { k: "rates_entity", t: "entity", dom: ["sensor", "event"], label: _t("settings.tariff_sensor_octopus_agile_nord_pool"), hint: (this.live.rates_entity && !s.rates_entity ? `${_t("settings.using_automatically_2", { rates_entity: this.live.rates_entity })} ` : "") + _t("settings.a_list_of_start_end_value") },
        { k: "rates_unit", t: "select", label: _t("settings.rates_are_in"), options: [["auto", _t("settings.detect_automatically")], ["pence", _t("settings.pence_or_cents")], ["main", _t("settings.pounds_or_euros")]] },
        num("price_peak", _t("settings.standard_rate"), _t("settings.used_when_there_is_no_rates") + this._bandPricesText(s), "any"), num("price_offpeak", _t("settings.cheap_rate"), "", "any"),
        num("export_price", _t("settings.export_price_what_you_are_paid"), _t("settings.same_unit_as_the_prices_above") + (this.live.export_better ? _t("settings.right_now_exporting_pays_more") : ""), "any"),
        num("export_price_dear", _t("settings.export_price_in_the_peak_hours"), _t("settings.flux_and_the_like_pay_more"), "any"),
        num("export_price_cheap", _t("settings.export_price_in_the_cheap_hours"), _t("settings.left_empty_the_export_price_above"), "any"),
        { k: "solar_at_export", t: "bool", label: _t("settings.solar_at_export"), hint: _t("settings.solar_at_export_hint") },
        { k: "offpeak_auto", t: "bool", label: _t("settings.work_out_the_night_cheap_period") + (this.live.tariff_inferred ? ` ${this.live.tariff_inferred.days === 1 ? _t("settings.estimated_from_days_of_readings_which_one", { start: this.live.tariff_inferred.start, end: this.live.tariff_inferred.end }) : _t("settings.estimated_from_days_of_readings_which", { start: this.live.tariff_inferred.start, end: this.live.tariff_inferred.end, days: this.live.tariff_inferred.days })}` : "") },
        { k: "offpeak_start", t: "time", label: _t("settings.cheap_rate_starts"), hint: _t("settings.leave_both_times_empty_to_use") }, { k: "offpeak_end", t: "time", label: _t("settings.cheap_rate_ends") },
        { k: "offpeak_extra", t: "text", label: _t("settings.more_cheap_periods_optional"), hint: _t("settings.for_tariffs_with_several_cheap_periods") },
        num("price_dear", _t("settings.peak_rate_optional"), _t("settings.for_tariffs_with_a_third_dearer"), "any"),
        { k: "dear_windows", t: "text", label: _t("settings.peak_hours_optional"), hint: _t("settings.when_the_peak_rate_applies_e") + this._dearText() },
        { k: "dispatch_entity", t: "entity", dom: ["binary_sensor"], label: _t("settings.intelligent_octopus_dispatching_sensor_optional"), hint: (this.live.dispatch_found ? `${_t("settings.found_pick_it_to_use_it", { dispatch_found: this.live.dispatch_found })} ` : "") + (this.live.dispatching ? _t("settings.a_dispatch_is_running_now") : "") + _t("settings.the_octopus_energy_integration_s_intelligent") },
        { k: "save_for_peak", t: "bool", label: _t("settings.save_the_battery_for_peak_hours") },
        { k: "hold_for_dearer", t: "bool", label: _t("settings.keep_stored_energy_for_dearer_hours") },
        { k: "hold_with_sun", t: "bool", label: _t("settings.keep_for_dearer_hours_with_the_sun") },
        { k: "paid_import", t: "bool", label: _t("settings.below_zero_prices_agile_plunge_while") + (this.live.paid_now ? _t("settings.right_now_you_are_paid_to") : "") },
        num("wear_cost", _t("settings.battery_wear_per_kwh_optional"), _t("settings.what_cycling_one_kwh_through_the"), "any"),
        { k: "currency", t: "text", label: _t("settings.currency_symbol") }]],
      [_t("settings.lowest_carbon"), "mdi:leaf", "prices", [
        num("carbon_weight", _t("settings.choose_goal_charging_half_hours_by"), _t("settings.goals_pick_the_half_hours_they") + (this.live.carbon && this.live.carbon.now != null ? ` ${_t("settings.now_gco2_kwh", { p0: Math.round(this.live.carbon.now) })}` : "") + (this.live.carbon && this.live.carbon.greenest ? ` ${_t("settings.greenest_in_the_next_24_h", { p0: new Date(this.live.carbon.greenest.start).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" })), p1: Math.round(this.live.carbon.greenest.g) })}` : "")),
        { k: "carbon_entity", t: "entity", dom: ["sensor"], label: _t("settings.carbon_intensity_forecast_sensor_optional"), hint: _t("settings.a_sensor_listing_from_to_intensity") },
        { k: "carbon_online", t: "bool", label: _t("settings.or_ask_national_grid_eso_s") }]],
      [_t("settings.paid_export"), "mdi:transmission-tower-export", "prices", [
        { k: "export_rates_entity", t: "entity", dom: ["sensor", "event"], label: _t("settings.export_price_sensor_agile_outgoing_flux"), hint: _t("settings.price_slots_in_its_attributes_or") + (this.live.export && this.live.export.price_now != null ? ` ${_t("settings.now_exporting_pays_buying_back_costs", { p0: U.fmtPrice(this.live.currency || "£", this.live.export.price_now), p1: this.live.export.buyback != null ? U.fmtPrice(this.live.currency || "£", this.live.export.buyback) : "?" })}` : "") },
        { k: "export_discharge", t: "bool", label: _t("settings.discharge_to_the_grid_while_exporting") },
        num("export_keep_pct", _t("settings.but_never_below"), _t("settings.paid_export_also_keeps_enough_for") + (this.live.export && this.live.export.keep_pct != null ? ` ${_t("settings.right_now_it_would_stop_at", { keep_pct: this.live.export.keep_pct })}` : "")),
        { k: "x1_export_limit_plan", t: "bool", label: _t("settings.x1_export_limit_plan") + (this.live.export && this.live.export.x1_limit_w != null ? ` ${_t("settings.x1_export_limit_now", { p0: Math.round(this.live.export.x1_limit_w) })}` : "") },
        { k: "export_note", t: "note", label: _t("settings.only_batteries_that_can_be_told") },
        { k: "solar_curtail", t: "bool", label: _t("settings.limit_plug_in_solar_output_a") }]],
      [_t("settings.grid_events"), "mdi:calendar-alert", "prices", [
        { k: "event_entity", t: "text", label: _t("settings.while_any_of_these_is_on"), hint: (this.live.grid_event ? _t("settings.a_grid_event_is_running_now") : "") + _t("settings.a_binary_sensor_the_octopus_energy") },
        num("event_charge_pct", _t("settings.charge_up_to_before_the_next"), _t("settings.charges_in_the_cheapest_half_hours"))]],
      [_t("settings.free_sessions"), "mdi:lightning-bolt-circle", "prices", [
        { k: "free_entity", t: "text", label: _t("settings.free_entity"), hint: _t("settings.free_entity_hint") },
        { k: "free_note", t: "note", label: this._freeText() }]],
      [_t("settings.savings_check"), "mdi:piggy-bank-outline", "prices", [
        { k: "savings_check", t: "bool", label: _t("settings.savings_check_label") }]],
      [_t("settings.solar_forecast"), "mdi:weather-sunny", "solar", [
        { k: "solar_room", t: "bool", label: _t("settings.leave_room_for_the_solar_forecast") },
        num("base_load_w", _t("settings.house_base_load_w"), _t("settings.your_steady_use_fridge_standby_outside")),
        { k: "base_load_auto", t: "bool", label: _t("settings.use_the_base_load_homepower_has") },
        { k: "base_load_learnt_note", t: "learnt" },
        { k: "solar_room_note", t: "note", label: this._solarRoomText() },
        num("forecast_use_pct", _t("settings.use_this_much_of_the_solar"), _t("settings.100_takes_the_forecast_as_it")),
        { k: "forecast_learn", t: "bool", label: _t("settings.forecast_learn"), hint: _t("settings.forecast_learn_hint") + this._learntForecastText() },
        { k: "forecast_entity", t: "entity", dom: ["sensor"], label: _t("settings.tomorrow_s_solar_forecast_kwh_optional"), hint: _t("settings.leave_empty_to_use_forecast_solar") },
        num("forecast_share", _t("settings.share_of_forecast_solar_that_reaches"), "", "0.05")]],
      [_t("settings.cold_weather"), "mdi:snowflake-thermometer", "solar", [
        { k: "weather_boost", t: "bool", label: _t("settings.charge_more_overnight_before_a_cold") },
        { k: "temp_load", t: "bool", label: _t("settings.goals_following_usual_use_move_that") },
        { k: "temp_load_note", t: "note", label: this._tempLoadText() },
        { k: "weather_entity", t: "entity", dom: ["weather"], label: _t("settings.weather_entity_tomorrow_s_forecast"), hint: _t("settings.any_weather_integration_met_no_openweathermap") },
        { k: "temp_sensor_entity", t: "entity", dom: ["sensor"], label: _t("settings.outdoor_temperature_sensor_optional"), hint: _t("settings.homepower_learns_from_your_own_recorded") },
        { k: "forecast_temp_entity", t: "entity", dom: ["sensor"], label: _t("settings.tomorrow_s_temperature_sensor_optional_fallback"), hint: _t("settings.used_only_if_the_weather_entity") },
        { k: "weather_online", t: "bool", label: _t("settings.also_ask_open_meteo_if_nothing") },
        { k: "weather_note", t: "note", label: this._weatherText() }]],
      [_t("settings.backup_away"), "mdi:shield-home", "backup", [
        num("backup_reserve_pct", _t("settings.backup_reserve"), _t("settings.backup_mode_tops_up_to_this")),
        num("forecast_reserve_kwh", _t("settings.keep_a_reserve_when_the_day"), _t("settings.before_midday_it_uses_today_s")),
        num("forecast_reserve_pct", _t("settings.the_reserve_on_those_days")),
        { k: "forecast_reserve_note", t: "note", label: this._forecastReserveText() },
        { k: "storm_entity", t: "entity", dom: ["binary_sensor", "input_boolean", "switch"], label: _t("settings.turn_backup_mode_on_automatically_while") },
        { k: "outage_calendar", t: "entity", dom: ["calendar"], label: _t("settings.planned_power_cuts_a_calendar_whose"), hint: _t("settings.backup_mode_from_the_hours_below") + this._outageText() },
        num("outage_lead_h", _t("settings.hours_before_a_planned_cut_to"), "0-48"),
        { k: "storm_number_entity", t: "entity", dom: ["sensor", "weather"], label: _t("settings.or_from_a_number_optional_a"), hint: _t("settings.off_until_a_level_below_or") + this._stormText() },
        num("storm_below", _t("settings.backup_mode_while_it_is_below"), "", "any"),
        num("storm_above", _t("settings.backup_mode_while_it_is_above"), "", "any"),
        { k: "away_entity", t: "entity", dom: ["binary_sensor", "input_boolean", "person", "device_tracker", "zone"], label: _t("settings.away_entity_on_away_not_home") },
        num("away_rest_pct", _t("settings.rest_level_while_away"), _t("settings.rest_level_hint"))]],
      [_t("settings.grid_down"), "mdi:home-battery", "backup", [
        { k: "shed_entities", t: "text", label: _t("settings.shed_entities"), hint: _t("settings.shed_entities_hint") },
        { k: "outage_claim", t: "bool", label: _t("settings.outage_claim"), hint: _t("settings.outage_claim_hint") }]],
      [_t("settings.power_cuts"), "mdi:transmission-tower-off", "backup", [
        { k: "dno_note", t: "note", label: _t("settings.power_cuts_note") },
        { k: "dno_postcode", t: "text", label: _t("settings.dno_postcode"), hint: _t("settings.dno_postcode_hint") },
        { k: "dno", t: "select", label: _t("settings.dno"), hint: _t("settings.dno_hint"), options: [["", _t("settings.dno_off")], ...Object.entries(this.live.dnos || {}).map(([k, n]) => [esc(k), esc(n)])], blank: true },
        { k: "dno_notify", t: "bool", label: _t("settings.dno_notify"), hint: _t("settings.dno_notify_hint") },
        { k: "dno_prepare", t: "bool", label: _t("settings.dno_prepare"), hint: _t("settings.dno_prepare_hint") },
        { k: "dno_all", t: "bool", label: _t("settings.dno_all") },
        { k: "dno_part", t: "select", label: _t("settings.dno_part"), hint: _t("settings.dno_part_hint"), options: [["", _t("settings.dno_part_all")], ...Object.entries(this.live.dno_parts || {}).map(([k, n]) => [esc(k), esc(n)])], blank: true },
        { k: "dno_limits", t: "note", label: _t("powercuts.uk_only") },
        { k: "dno_status", t: "powercuts" }]],
      [_t("settings.warnings"), "mdi:weather-lightning-rainy", "backup", [
        { k: "warn_note", t: "note", label: _t("settings.warn_note") },
        { k: "warn_country", t: "select", label: _t("settings.warn_country"), options: [["", _t("settings.dno_off")], ...Object.entries(this.live.warn_countries || {}).map(([k, n]) => [esc(k), esc(n)])], blank: true },
        { k: "warn_place", t: "text", label: _t("settings.warn_place"), hint: _t("settings.warn_place_hint") },
        { k: "warn_all", t: "bool", label: _t("settings.warn_all") },
        { k: "warn_notify", t: "bool", label: _t("settings.warn_notify"), hint: _t("settings.warn_notify_hint") },
        { k: "warn_level", t: "select", label: _t("settings.warn_level"), options: [["2", _t("settings.warn_level_2")], ["3", _t("settings.warn_level_3")], ["4", _t("settings.warn_level_4")]] },
        { k: "warn_prepare", t: "bool", label: _t("settings.warn_prepare"), hint: _t("settings.warn_prepare_hint") },
        { k: "warn_status", t: "warnings" }]],
      [_t("panel.lightning"), "mdi:flash-alert", "backup", [
        { k: "lightning_note", t: "note", label: _t("settings.lightning_note") },
        { k: "lightning", t: "bool", label: _t("settings.lightning") },
        { k: "lightning_notify", t: "bool", label: _t("settings.lightning_notify"), hint: _t("settings.lightning_notify_hint") },
        num("lightning_km", _t("settings.lightning_km"), _t("settings.lightning_km_hint")),
        { k: "lightning_status", t: "lightning" }]],
      [_t("settings.maps"), "mdi:satellite-variant", "backup", [
        { k: "map_satellite", t: "bool", label: _t("settings.map_satellite"), hint: _t("settings.map_satellite_hint") }]],
      [_t("settings.frost_protection"), "mdi:snowflake-alert", "solar", [
        num("frost_below_c", _t("settings.keep_a_reserve_on_nights_forecast"), _t("settings.from_midday_until_09_00_on"), "any"),
        { k: "frost_entity", t: "entity", dom: ["sensor", "switch", "binary_sensor", "input_boolean"], label: _t("settings.the_frost_heater_its_power_sensor") },
        num("frost_load_w", _t("settings.its_power_while_switched_on_w"), _t("settings.with_a_switch_used_to_count")),
        { k: "frost_note", t: "note", label: this._frostText() }]],
      [_t("settings.advice_and_extras"), "mdi:lightbulb-on-outline", "extras", [
        { k: "advice_note", t: "note", label: _t("settings.each_of_these_is_off_until") },
        { k: "losses_report", t: "bool", label: _t("settings.insights_each_battery_s_losses_per") },
        { k: "efficient_first", t: "bool", label: _t("settings.use_the_most_efficient_battery_first") },
        { k: "voice", t: "bool", label: _t("settings.voice_assist_in_english_what_is") },
        ...(this.live.voice_note ? [{ k: "voice_note", t: "note", label: this.live.voice_note }] : []),
        { k: "plan_calendar", t: "bool", label: _t("settings.a_calendar_with_the_plan_homepower") },
        { k: "remember_tab", t: "bool", label: _t("settings.this_panel_opens_on_the_tab") },
        { k: "power_eff_report", t: "bool", label: _t("settings.insights_each_battery_s_efficiency_at") },
        { k: "power_eff_first", t: "bool", label: _t("settings.share_a_discharge_towards_the_battery") },
        { k: "peak_import_watch", t: "bool", label: _t("settings.insights_grid_import_at_the_standard") },
        { k: "peak_import_notify", t: "bool", label: _t("settings.also_send_a_message_the_first") },
        { k: "sized_charge", t: "bool", label: _t("settings.insights_the_overnight_charge_sized_to") },
        { k: "spread_charge", t: "bool", label: _t("settings.goals_spread_grid_charging_over_the") },
        num("sized_margin_pct", _t("settings.margin_on_top_of_the_usual"), _t("settings.also_the_margin_of_a_goal")),
        { k: "base_load_watch", t: "bool", label: _t("settings.insights_the_always_on_load_split") },
        { k: "setup_hints", t: "bool", label: _t("settings.setup_check_offer_what_is_installed") },
        { k: "appliance_extras", t: "bool", label: _t("settings.appliances_energy_and_cost_of_each") },
        { k: "appliance_energy_entities", t: "text", label: _t("settings.appliance_sensors_for_the_cost_of"), hint: _t("settings.sensors_separated_by_commas_a_per") },
        { k: "cross_charge_watch", t: "bool", label: _t("settings.cross_charge_watch") },
        num("full_charge_days", _t("settings.full_charge_days"), _t("settings.full_charge_days_hint")),
        { k: "full_charge_lift", t: "bool", label: _t("settings.full_charge_lift") },
        { k: "full_charge_now", t: "bool", label: _t("settings.full_charge_now"), hint: _t("settings.full_charge_now_hint") },
        { k: "full_charge_empty", t: "bool", label: _t("settings.full_charge_empty"), hint: _t("settings.full_charge_empty_hint") },
        { k: "idle_drain_notify", t: "bool", label: _t("settings.idle_drain_notify") },
        { k: "carbon_report", t: "bool", label: _t("settings.carbon_report") },
        num("payback_cost", _t("settings.payback_cost"), _t("settings.payback_cost_hint"), "any"),
        num("payback_before", _t("settings.payback_before"), "", "any"),
        { k: "voltage_entity", t: "entity", dom: ["sensor"], label: _t("settings.voltage_entity") },
        num("voltage_high", _t("settings.voltage_high"), _t("settings.voltage_high_hint")),
        { k: "good_time_sensors", t: "bool", label: _t("settings.good_time_sensors") },
        { k: "soiling_watch", t: "bool", label: _t("settings.soiling_watch") },
        { k: "gauge_watch", t: "bool", label: _t("settings.gauge_watch") },
        { k: "alarm_help", t: "bool", label: _t("settings.alarm_help") },
        { k: "year_report", t: "bool", label: _t("settings.year_report") },
        { k: "bill_kwh_entity", t: "entity", dom: ["sensor"], label: _t("settings.bill_kwh_entity"), hint: _t("settings.bill_kwh_hint") },
        { k: "bill_cost_entity", t: "entity", dom: ["sensor"], label: _t("settings.bill_cost_entity"), hint: _t("settings.bill_cost_hint") },
        num("bill_standing", _t("settings.bill_standing"), _t("settings.bill_standing_hint"), "any"),
        num("bill_drift_pct", _t("settings.bill_drift_pct"))]],
      [_t("settings.heat_storage"), "mdi:radiator", "solar", [
        { k: "heat_note", t: "note", label: _t("settings.heat_note") },
        { k: "heat_entities", t: "text", label: _t("settings.heat_entities"), hint: _t("settings.heat_entities_hint") + this._heatText() },
        num("heat_boost_c", _t("settings.heat_boost_c"), "", "0.5"),
        num("heat_cut_c", _t("settings.heat_cut_c"), _t("settings.heat_cut_hint"), "0.5")]],
      [_t("settings.protect_loads"), "mdi:ev-station", "backup", [{ k: "load_rules", t: "rules", label: _t("settings.don_t_charge_discharge_the_battery") },
        { k: "ev_protect", t: "bool", label: _t("settings.ev_protect_label") + (this.live.big_loads && this.live.big_loads.length ? ` ${_t("settings.ev_protect_found", { p0: this.live.big_loads.map(esc).join(", ") })}` : "") }]],
      [_t("settings.alerts_heads_ups"), "mdi:bell", "alerts", [{ k: "suppressed_list", t: "suppressed" }, { k: "notify_service", t: "text", label: _t("settings.also_send_alerts_to_e_g"), hint: _t("settings.alerts_always_appear_as_home_assistant") },
        { k: "phone_actions", t: "bool", label: _t("settings.more_buttons_on_phone_alerts_snooze") },
        { k: "notify_full", t: "bool", label: _t("settings.tell_me_when_the_home_battery") },
        num("notify_low_pct", _t("settings.tell_me_when_the_charge_falls")),
        { k: "notify_cheap_soon", t: "bool", label: _t("settings.warn_me_30_minutes_before_the") },
        num("cheap_soon_below_pct", _t("settings.this_charge")),
        { k: "daily_summary_time", t: "time", label: _t("settings.send_a_daily_summary_at"), hint: _t("settings.battery_level_yesterday_s_charging_savings") },
        { k: "weekly_digest", t: "bool", label: _t("settings.also_send_a_weekly_digest_every") },
        { k: "monthly_report", t: "bool", label: _t("settings.monthly_report_label") },
        { k: "clock_change_notify", t: "bool", label: _t("settings.clock_change_notify") },
        { k: "quiet_start", t: "time", label: _t("settings.quiet_start"), hint: _t("settings.quiet_hint") },
        { k: "quiet_end", t: "time", label: _t("settings.quiet_end") },
        { k: "preview_time", t: "time", label: _t("settings.preview_time"), hint: _t("settings.preview_hint") },
        { k: "notify_routes", t: "area", label: _t("settings.notify_routes") },
        { k: "notify_routes_note", t: "note", label: _t("settings.notify_routes_hint") }]],
      [_t("settings.solar_surplus"), "mdi:water-boiler", "solar", [
        { k: "divert_entity", t: "entity", dom: ["switch", "input_boolean"], label: _t("settings.switch_this_on_when_the_batteries"), hint: (this.live.divert ? `${_t("settings.currently", { p0: this.live.divert.on ? _t("settings.on") : _t("settings.off") })} ` : "") + _t("settings.for_example_an_immersion_heater_switched") },
        num("divert_export_w", _t("settings.export_needed_to_switch_it_on"), _t("settings.roughly_the_power_the_device_uses")),
        num("divert_min_soc", _t("settings.only_when_the_home_battery_is")),
        { k: "divert_cheap", t: "bool", label: _t("settings.also_switch_it_on_during_cheap") },
        { k: "divert_power_entity", t: "entity", dom: ["number", "input_number"], label: _t("settings.divert_power_entity"), hint: _t("settings.divert_power_hint") }]],
      [_t("settings.anker_x1_limits"), "mdi:transmission-tower", "grid", [
        { k: "x1_grid_limits", t: "bool", label: _t("settings.also_set_the_x1_s_own") },
        { k: "x1_grid_limits_note", t: "note", label: _t("settings.writes_the_limit_into_the_x1") }]],
      [_t("settings.compare_tariffs"), "mdi:scale-balance", "prices", [
        { k: "compare_tariffs_note", t: "note", label: _t("settings.homepower_records_your_grid_import_and") },
        { k: "compare_tariffs", t: "area", label: _t("settings.tariffs_one_per_line") },
        { k: "compare_tariffs_lines", t: "lines", label: "" },
        { k: "octopus_region", t: "select", label: _t("settings.octopus_region"), options: [["", _t("settings.octopus_region_off")], ...Object.entries(this.live.octopus_regions || {}).map(([r, n]) => [esc(r), `${esc(r)}: ${esc(n)}`])] },
        { k: "octopus_note", t: "note", label: this._octopusText() }]],
      [_t("settings.ecoflow"), "mdi:flash", "system", [{ k: "ecoflow_live", t: "bool", label: _t("settings.use_ecoflow_s_live_feed_for") },
        { k: "ecoflow_live_note", t: "note", label: _t("settings.off_by_default_it_opens_a") + this._liveText() },
        { k: "eco_overlap_warn", t: "bool", label: _t("settings.eco_overlap_warn") }]],
      [_t("settings.anker_app"), "mdi:cellphone-link", "system", [
        { k: "anker_rate_prices", t: "bool", label: _t("settings.anker_rate_prices") },
        { k: "anker_battery_check", t: "bool", label: _t("settings.anker_battery_check") }]],
      [_t("settings.finding_batteries"), "mdi:lan-pending", "system", [{ k: "auto_discover", t: "bool", label: _t("settings.find_batteries_automatically") },
        { k: "auto_discover_note", t: "note", label: _t("settings.on_anker_batteries_and_smart_meters") }]],
      [_t("settings.updates"), "mdi:update", "system", [
        { k: "update_button", t: "bool", label: _t("settings.offer_homepower_s_updates_here_installed") },
        { k: "update_betas", t: "bool", label: _t("settings.include_beta_versions_the_newest_work") },
        num("update_check_min", _t("settings.look_for_a_new_version_every"), _t("settings.1_to_1440_also_when_this")),
        { k: "update_note", t: "note", label: this._updateText() }]],
      [_t("settings.ha_database"), "mdi:database-clock-outline", "system", [
        num("power_step_w", _t("settings.power_step_w"), _t("settings.power_step_w_hint"))]],
      [_t("settings.warranty"), "mdi:shield-check-outline", "extras", [
        { k: "warranty_note", t: "note", label: _t("settings.off_until_a_line_is_added_2") },
        { k: "warranty", t: "area", label: _t("settings.one_battery_per_line_battery_from") }]],
      [_t("settings.bad_data"), "mdi:database-remove-outline", "extras", [
        { k: "bad_data_note", t: "note", label: _t("settings.off_until_a_line_is_added") },
        { k: "bad_data", t: "area", label: _t("settings.one_period_per_line_battery_start") }]],
      [_t("settings.pushover"), "mdi:cellphone-message", "alerts", [
        { k: "pushover_on", t: "bool", label: _t("settings.also_send_alerts_to_pushover") },
        { k: "pushover_note", t: "note", label: this.live.pushover_service ? _t("settings.the_pushover_integration_is_set_up", { pushover_service: this.live.pushover_service }) : _t("settings.through_the_pushover_integration_if_you") },
        { k: "pushover_user", t: "secret", label: _t("settings.user_key") },
        { k: "pushover_token", t: "secret", label: _t("settings.application_api_token") },
        { k: "pushover_device", t: "text", label: _t("settings.device_s_optional_separated_by_commas") },
        { k: "pushover_sound", t: "select", label: _t("settings.alert_sound"), options: [["", _t("settings.your_default_in_the_pushover_app")], ...Object.entries(sounds).map(([v, l]) => [esc(v), esc(l)]), ...(s.pushover_sound && !Object.hasOwn(sounds, s.pushover_sound) ? [[esc(s.pushover_sound), esc(s.pushover_sound)]] : [])], blank: true },
        { k: "pushover_priority", t: "select", label: _t("settings.priority"), options: [["-1", _t("settings.quiet_no_sound")], ["0", _t("settings.normal")], ["1", _t("settings.high_past_quiet_hours")]] },
        { k: "pushover_buttons", t: "pushover" }]],
      [_t("settings.backup_restore"), "mdi:backup-restore", "system", [{ k: "backup_restore", t: "backup", label: "" }]],
      [_t("settings.default_dashboard"), "mdi:view-dashboard-outline", "system", [{ k: "dashboard_add", t: "dashboard", label: "" }]],
      [_t("settings.test_run"), "mdi:test-tube", "system", [{ k: "dry_run", t: "bool", label: _t("settings.test_run_dry_run_work_everything") },
        { k: "dry_run_note", t: "note", label: _t("settings.unlike_pause_the_plan_is_still") }]],
      [_t("settings.if_you_remove_homepower"), "mdi:delete-outline", "system", [{ k: "erase_on_remove", t: "bool", label: _t("settings.erase_everything_when_homepower_is_deleted") },
        { k: "erase_on_remove_note", t: "note", label: _t("settings.off_your_batteries_ecoflow_keys_schedules") }]],
    ];
    const field = (f) => {
      const v = s[f.k] ?? "";
      if (f.t === "bool") return `<label style="display:flex;gap:8px;align-items:center;margin:8px 0;overflow-wrap:anywhere"><input type="checkbox" id="st-${f.k}" ${s[f.k] ? "checked" : ""}>${esc(f.label)}</label>${f.hint ? `<span class="hint">${esc(f.hint)}</span>` : ""}`;
      if (f.t === "select") return `<div class="f"><label>${esc(f.label)}</label><select id="st-${f.k}">${f.options.map(([val, l]) => `<option value="${val}" ${String(f.blank ? v : v || "auto") === String(val) ? "selected" : ""}>${l}</option>`).join("")}</select>${f.hint ? `<span class="hint">${esc(f.hint)}</span>` : ""}</div>`;
      if (f.t === "secret") return `<div class="f"><label>${esc(f.label)}</label><input type="password" id="st-${f.k}" value="${esc(v ?? "")}" autocomplete="new-password" data-lpignore="true" data-1p-ignore></div>`;
      if (f.t === "pushover") return `<div class="presets"><button class="btn sm" data-act="pushover-test">${_t("settings.send_a_test")}</button><button class="btn sm" data-act="pushover-sounds">${_t("settings.load_sounds_from_pushover")}</button></div><div class="err" id="po-msg" role="status"></div>`;
      if (f.t === "powercuts") return `<div id="dno-box">${this._pcBox()}</div><div class="err" id="dno-msg" role="status"></div>`;
      if (f.t === "lightning") return `<div id="lightning-box">${this._ltBox()}</div>`;
      if (f.t === "warnings") return `<div id="warn-box">${this._wxBox()}</div><div class="err" id="warn-msg" role="status"></div>`;
      if (f.t === "device") return `<div class="f"><label>${esc(f.label)}</label><select id="st-${f.k}"><option value="">${_t("settings.none")}</option>${this.data.devices.map((d) => `<option value="${esc(d.device_id)}" ${v === d.device_id ? "selected" : ""}>${esc(d.name)}</option>`).join("")}</select></div>`;
      if (f.t === "order") {
        const cur = String(s[f.k] || f.items.map(([k]) => k).join(",")).split(",").map((x) => x.trim()).filter(Boolean);
        // as the backend reads an order saved before k existed: after `after`; without it, before `before` (else last), or first
        for (const [k, after, before] of f.added || []) if (!cur.includes(k) && !cur.includes("-" + k)) cur.splice(cur.includes(after) ? cur.indexOf(after) + 1 : !before ? 0 : cur.includes(before) ? cur.indexOf(before) : cur.length, 0, k);
        // rows not in the order saved that go just before another (a smart meter by name: where "any smart meter" was, #634)
        for (const k of f.before || []) if (!cur.includes(k) && !cur.includes("-" + k)) cur.splice(cur.includes("meter") ? cur.indexOf("meter") : cur.includes("-meter") ? cur.indexOf("-meter") : cur.length, 0, k);
        const all = [...cur.filter((k) => f.items.some(([i]) => i === k)), ...f.items.map(([k]) => k).filter((k) => !cur.includes(k))];
        const label = Object.fromEntries(f.items);
        return `<div class="f"><label>${esc(f.label)}</label><div id="st-${f.k}" class="ordlist">${all.map((k) => `<div class="ord" data-key="${k}"><input type="checkbox" class="o-on" ${cur.includes(k) ? "checked" : ""} aria-label="${_t("settings.use", { p0: esc(label[k]) })}"><span>${esc(label[k])}</span><button class="btn sm" data-act="ord-up" title="${_t("settings.move_up")}" aria-label="${_t("settings.move_up")}">▲</button><button class="btn sm" data-act="ord-down" title="${_t("settings.move_down")}" aria-label="${_t("settings.move_down")}">▼</button></div>`).join("")}</div>${f.hint ? `<span class="hint">${esc(f.hint)}</span>` : ""}</div>`;
      }
      if (f.t === "area") return `<div class="f"><label>${esc(f.label)}</label><textarea id="st-${f.k}" rows="5" style="width:100%;box-sizing:border-box;font-family:inherit" autocomplete="off">${esc(v ?? "")}</textarea></div>`;
      if (f.t === "learnt") {      // the learnt base load beside the typed one
        const r = this.live.solar_room || {}, l = r.base_load_learnt_w;
        return `<p class="hint" style="margin:0 0 8px">${l == null ? _t("settings.learnt_base_load_not_known_yet") : _t("settings.learnt_base_load_for_you_typed", { p0: esc(r.day ? fmtDay(r.day) : _t("settings.the_next_day")), p1: fmtW(l), p2: fmtW(r.base_load_typed_w || 0), p3: r.base_load_used === "learnt" ? _t("settings.the_learnt_one") : _t("settings.the_one_you_typed") })}</p>`;
      }
      if (f.t === "suppressed") {     // alerts silenced from their banner: one battery's (or meter's) only, brought back here
        const list = this.live.suppressed || [];
        return `<div class="f"><label>${_t("settings.suppressed_alerts")}</label>${list.length ? `<div class="tblw"><table class="tbl">${list.map((x) => `<tr><td>${esc(x.label)}${x.active ? ` <span class="chip">${_t("settings.active_now")}</span>` : ""}</td><td class="sub" style="color:var(--secondary-text-color);font-size:12px">${x.until ? _t("settings.snoozed_until", { p0: esc(new Date(x.until).toLocaleString(U.loc(), this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" }))) }) : _t("settings.suppressed", { p0: esc(fmtDay(x.at || "")) })}</td><td style="text-align:right"><button class="btn sm" data-act="alert-unsuppress" data-key="${esc(x.key)}">${_t("settings.unsuppress")}</button></td></tr>`).join("")}</table></div>`
          : `<p class="hint" style="margin:0">${_t("settings.none_an_alert_s_snooze_a")}</p>`}</div>`;
      }
      if (f.t === "note") return `<p class="hint" style="margin:0 0 8px">${esc(f.label)}</p>`;
      if (f.t === "lines") return `<div class="presets"><button class="btn sm" data-act="tariff-lines"><ha-icon icon="mdi:playlist-plus"></ha-icon>${this.live.uk_tariffs === false ? _t("settings.add_my_tariff") : _t("settings.add_common_uk_tariffs")}</button></div><span class="hint">${this.live.uk_tariffs === false ? _t("settings.adds_your_own_tariff_only") : _t("settings.adds_your_own_tariff_from_the")}</span>`;
      if (f.t === "presets") return `${this._guessLine()}<div class="presets">${[[_t("settings.octopus_go"), "00:30", "05:30", ""], [_t("settings.intelligent_octopus_go"), "23:30", "05:30", ""], [_t("settings.economy_7_check_your_bill"), "00:30", "07:30", ""], ["", "23:30", "07:30", ""], [_t("settings.cosy_octopus_3_periods"), "04:00", "07:00", "13:00-16:00, 22:00-00:00", "16:00-19:00"], [_t("settings.octopus_flux_peak_16_00_19"), "02:00", "05:00", "", "16:00-19:00"]]
        .map(([n, a, b, x, d]) => `<button class="btn sm" data-act="tariff-preset" data-a="${a}" data-b="${b}" data-x="${x}" data-d="${d || ""}">${[esc(n), x || d ? "" : `${a}-${b}`].filter(Boolean).join(" ")}</button>`).join("")}</div><span class="hint">${_t("settings.fills_the_two_time_boxes_below")}</span>`;
      // Home Assistant offers only dashboards as the default, never this sidebar page: a dashboard of the page (#691)
      if (f.t === "dashboard") return `<p class="hint" style="margin-top:0">${_t("settings.dashboard_hint")}</p>
        <div class="presets"><button class="btn sm" data-act="add-dashboard"><ha-icon icon="mdi:view-dashboard-edit-outline"></ha-icon>${_t("settings.add_dashboard")}</button></div><div class="err" id="db-msg" role="status"></div>`;
      if (f.t === "backup") return `<p class="hint" style="margin-top:0">${_t("settings.save_everything_batteries_schedules_goals_scenes")}</p>
        <label style="display:flex;gap:8px;align-items:center;margin:6px 0"><input type="checkbox" id="bk-secrets">${_t("settings.include_ecoflow_access_keys_in_the")}</label>
        <div class="presets"><button class="btn sm" data-act="do-export"><ha-icon icon="mdi:download"></ha-icon>${_t("settings.download_backup")}</button><button class="btn sm" data-act="do-export-setup"><ha-icon icon="mdi:content-copy"></ha-icon>${_t("settings.download_setup_copy")}</button></div>
        <span class="hint">${_t("settings.setup_copy_hint")}</span>
        <div class="f"><label>${_t("settings.restore_from_a_backup_file")}</label><input type="file" id="imp-file" accept=".json,application/json"></div>
        <div class="presets"><button class="btn sm" data-act="do-import"><ha-icon icon="mdi:upload"></ha-icon>${_t("settings.restore")}</button></div><div class="err" id="bk-msg" role="status"></div>
        <div class="f" style="margin-top:12px"><label>${_t("settings.automatic_daily_copies_kept_in_home")}</label>${(this._backups || []).length ? this._backups.map((b) => `<div style="display:flex;gap:10px;align-items:center;margin:4px 0"><span>${esc(fmtDay(b.name.replace(/^homepower-|\.json$/g, "")))}</span><span class="sub">${_t("settings.kb", { p0: Math.max(1, Math.round(b.size / 1024)) })}</span><button class="btn sm" data-act="restore-backup" data-id="${esc(b.name)}">${_t("settings.restore")}</button></div>`).join("") : `<span class="hint">${this._backups ? _t("settings.none_yet_the_first_is_written") : _t("settings.loading")}</span>`}</div>
        <div class="presets"><button class="btn sm" data-act="backup-now"><ha-icon icon="mdi:content-save"></ha-icon>${_t("settings.back_up_now")}</button></div>`;
      if (f.t === "rules") {
        const rows = (s.load_rules || []).map((r) => this._ruleRow(r)).join("");
        return `<div class="f"><label>${esc(f.label)}</label><div id="st-load_rules">${rows}</div><div><button class="btn sm" data-act="add-rule">${_t("settings.add_rule")}</button></div></div>`;
      }
      const dl = f.t === "entity" ? `list="dl-st-${f.k}"` : "", opts = f.t === "entity" ? this._entityList(`dl-st-${f.k}`, f.dom) : "";
      const type = f.t === "num" ? "number" : f.t === "time" ? "time" : "text";
      return `<div class="f"><label>${esc(f.label)}</label><input type="${type}" id="st-${f.k}" ${dl} value="${esc(v ?? "")}" ${f.t === "num" ? `step="${f.step || 1}"${f.min === 0 ? ` min="0"` : ""}` : ""} autocomplete="off">${opts}${f.hint ? `<span class="hint">${esc(f.hint)}</span>` : ""}</div>`;
    };
    this._settingKeys = SEC.flatMap(([, , , fs]) => fs);
    // The sections in sub-tabs, each saved on its own (all of them are in the page, the others hidden: what is typed in one
    // stays while another is looked at, and is not saved by the other's button)
    this._settingGroups = Object.fromEntries(SUBTABS.map(([g]) => [g, SEC.filter((x) => x[2] === g).flatMap(([, , , fs]) => fs)]));
    const cur = SUBTABS.some(([g]) => g === this._setSub) ? this._setSub : SUBTABS[0][0];
    const name = { grid: _t("settings.group_grid"), prices: _t("settings.group_prices"), solar: _t("settings.group_solar"), backup: _t("settings.group_backup"),
      alerts: _t("settings.group_alerts"), extras: _t("settings.group_extras"), system: _t("settings.group_system") };
    // What the search looks through (#718): every setting, with the sub-tab and section it is in. Those that are not one plain field
    // (notes, buttons, lists) are searched by all they say, and stand for their section.
    const plain = (html) => html.replace(/<[^>]*>/g, " ").replace(/&(gt|lt|amp|quot|apos|nbsp|#39);/g, (_, k) => ({ gt: ">", lt: "<", amp: "&", quot: '"', apos: "'", nbsp: " ", "#39": "'" })[k]).replace(/\s+/g, " ").trim();
    const FIELDS = ["num", "text", "time", "bool", "select", "secret", "device", "entity", "area", "order", "rules"];
    this._settingIndex = SEC.flatMap(([h, , g, fs], sec) => fs.map((f) => {
      const own = FIELDS.includes(f.t), section = plain(h), hint = own ? f.hint || "" : f.t === "note" ? f.label : plain(field(f));
      const picks = f.t === "select" ? f.options.map(([, l]) => plain(l)) : f.t === "order" ? f.items.map(([, l]) => l) : [];
      return { k: own ? f.k : "", sec, g, tab: name[g], section, title: own ? f.label : section, hint, more: [...picks, f.k.replace(/_/g, " ")].join(" ") };
    }));
    return `<div class="bar-actions"><h2>${_t("settings.settings")}</h2></div>
      <div class="set-find" role="search"><input type="search" id="set-q" value="${esc(this._setQ || "")}" placeholder="${_t("settings.search_settings")}" aria-label="${_t("settings.search_settings")}" aria-controls="set-found" autocomplete="off">
        <div id="set-found" aria-live="polite">${this._settingResults()}</div></div>
      <div class="subtabs" role="tablist">${SUBTABS.map(([g, icon]) => `<button class="${g === cur ? "on" : ""}" role="tab" aria-selected="${g === cur}" data-act="settings-sub" data-id="${g}"><ha-icon icon="${icon}"></ha-icon>${esc(name[g])}</button>`).join("")}</div>
      ${SUBTABS.map(([g]) => `<div class="setpane" data-sub="${g}" role="tabpanel" ${g === cur ? "" : "hidden"}><div class="setcols">${SEC.map((x, i) => [...x, i]).filter((x) => x[2] === g).map(([h, icon, , fs, i]) => `<div class="card" data-sec="${i}" style="margin-bottom:16px"><h2><ha-icon icon="${icon}"></ha-icon>${h}</h2>${fs.map(field).join("")}</div>`).join("")}</div>
      <div><div class="err" id="g-msg-${g}" role="status" ${this._savedNote === g ? 'style="color:var(--hp-ok)"' : ""}>${this._savedNote === g ? _t("settings.saved") : ""}</div><div class="foot"><span></span><div class="r"><button class="btn pri" data-act="save-settings" data-id="${g}">${_t("settings.save_group", { group: esc(name[g]) })}</button></div></div></div></div>`).join("")}`;
  },

  // A setup check's Fix (or any link to one setting): the Settings tab on the sub-tab that holds setting k, scrolled to it and
  // marked for a moment. A setting no sub-tab holds (or none named) opens the sub-tab last looked at.
  async _openSetting(k) {
    this.tab = "settings";
    this._render();                                   // (works out which sub-tab holds each setting: _settingGroups)
    await this._tabLoad();                            // (its backups list: drawn again, so the mark goes on after)
    const g = k && Object.keys(this._settingGroups || {}).find((x) => this._settingGroups[x].some((f) => f.k === k));
    if (g) this._settingsSub(g);
    if (k) this._settingMark(this.shadowRoot.getElementById(`st-${k}`));
  },

  // One setting (or a section) brought into view and marked for a moment, its card outlined
  _settingMark(box) {
    if (!box) return;
    const card = box.closest(".card") || box, row = box === card ? card : box.closest(".f,label") || box;
    if (row.scrollIntoView) row.scrollIntoView({ block: row === card ? "start" : "center" });
    card.classList.add("flash"); setTimeout(() => card.classList.remove("flash"), 2500);
    if (box !== card && box.focus) box.focus({ preventScroll: true });
  },

  // The settings that match what was typed (#718): every word, in any order, in the setting's name, section, sub-tab, hint or
  // choices. Those whose own name matches come first, then those of a section that does; a section stands once.
  _settingSearch(typed) {
    const fold = (v) => String(v || "").toLowerCase();
    const words = fold(typed).split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    const has = (v) => { const t = fold(v); return words.every((w) => t.includes(w)); };
    const seen = new Set();
    return (this._settingIndex || []).map((x) => ({ ...x, rank: has(x.title) ? 0 : has(`${x.title} ${x.section} ${x.tab}`) ? 1 : has(`${x.title} ${x.section} ${x.tab} ${x.hint} ${x.more}`) ? 2 : 3 }))
      .filter((x) => x.rank < 3).sort((a, b) => a.rank - b.rank)
      .filter((x) => { const id = x.k || `#${x.sec}`; if (seen.has(id)) return false; seen.add(id); return true; });
  },

  // The matches under the search box: each a button with its name, where it is, and its hint when that is what matched
  _settingResults() {
    if (!String(this._setQ || "").trim()) return "";
    const found = this._settingSearch(this._setQ);
    if (!found.length) return `<p class="hint" style="margin:8px 0 0">${_t("settings.search_none")}</p>`;
    const cut = (v) => v.length > 160 ? `${v.slice(0, 157).trimEnd()}...` : v;
    return `<p class="hint" style="margin:8px 0 4px">${_t("settings.search_found", { n: found.length })}</p><div class="set-res">${found.map((x) => `<button data-act="settings-found" data-k="${esc(x.k)}" data-i="${x.sec}">
      <b>${esc(x.title)}</b><span class="where">${esc(x.k ? `${x.tab} › ${x.section}` : x.tab)}</span>${x.rank === 2 && x.hint ? `<span class="why">${esc(cut(x.hint))}</span>` : ""}</button>`).join("")}</div>`;
  },

  _settingFilter(typed) {
    this._setQ = typed;
    const box = this.shadowRoot.getElementById("set-found");
    if (box) box.innerHTML = this._settingResults();
  },

  // A match chosen: its sub-tab, the setting in view. Nothing is redrawn, so what was typed and not saved yet stays.
  _settingFound(k, sec) {
    const card = this.shadowRoot.querySelector(`.setpane .card[data-sec="${sec}"]`);
    if (!card) return;
    this._settingsSub(card.closest(".setpane").dataset.sub);
    this._settingMark((k && this.shadowRoot.getElementById(`st-${k}`)) || card);
  },

  // Settings' sub-tabs: shown without redrawing the page, so what was typed in the others stays
  _settingsSub(g) {
    this._setSub = g;
    try { if ((this.data.settings || {}).remember_tab) localStorage.setItem("homepower.settingsSub", g); } catch (e) { /* storage unavailable */ }
    for (const p of this.shadowRoot.querySelectorAll(".setpane")) p.hidden = p.dataset.sub !== g;
    for (const b of this.shadowRoot.querySelectorAll('[data-act="settings-sub"]')) { const on = b.dataset.id === g; b.classList.toggle("on", on); b.setAttribute("aria-selected", String(on)); }
  },

  _ruleRow(r) {
    return `<div class="rule"><div class="f"><label>${_t("settings.entity")}</label><input type="text" class="r-ent" list="dl-rule" value="${esc(r.entity || "")}" placeholder="sensor.ev_charger_power">${this._entityList("dl-rule", ["sensor", "binary_sensor", "switch", "input_boolean"])}</div>
      <div class="f"><label>${_t("settings.busy_above_w_blank_on_off")}</label><input type="number" class="r-above" value="${r.above_w ?? ""}"></div>
      <div class="f"><label>${_t("settings.block")}</label><select class="r-block">${["discharge", "charge", "both"].map((b) => `<option value="${b}" ${r.block === b ? "selected" : ""}>${({ discharge: _t("settings.block_discharge"), charge: _t("settings.block_charge"), both: _t("settings.block_both") })[b]}</option>`).join("")}</select></div>
      <button class="btn sm" data-act="del-rule">✕</button></div>`;
  },

  // Before a redraw that keeps what was typed: the load rules' rows as they are on the page (a row with no entity yet too,
  // which a save leaves out) and the grid sources' order; only those `keep` accepts (not the sub-tab just saved)
  _typedLists(keep) {
    const r = this.shadowRoot, out = {}, rules = r.getElementById("st-load_rules"), ord = r.getElementById("st-grid_order");
    if (rules && keep(rules)) out.load_rules = [...rules.querySelectorAll(".rule")].map((row) => ({ entity: row.querySelector(".r-ent").value, above_w: row.querySelector(".r-above").value, block: row.querySelector(".r-block").value }));
    if (ord && keep(ord)) out.grid_order = this._collectSettings("grid").grid_order;
    return out;
  },

  // After a redraw that keeps what was typed: the load rules' rows and the grid sources' order as they were on the page
  _restoreLists(was) {
    const r = this.shadowRoot, rules = r.getElementById("st-load_rules");
    if (rules && Array.isArray(was.load_rules)) rules.innerHTML = was.load_rules.map((x) => this._ruleRow({ ...x, above_w: x.above_w === "" ? null : x.above_w })).join("");
    const ord = r.getElementById("st-grid_order");
    if (ord && typeof was.grid_order === "string") {
      for (const k of was.grid_order.split(",").filter(Boolean)) {
        const row = [...ord.querySelectorAll(".ord")].find((x) => x.dataset.key === k.replace(/^-/, ""));
        if (!row) continue;
        row.querySelector(".o-on").checked = !k.startsWith("-");
        ord.appendChild(row);          // in the order they were in
      }
    }
  },

  // The settings typed in one sub-tab (`group`), or in all of them
  _collectSettings(group) {
    const r = this.shadowRoot, out = {};
    for (const f of (group ? (this._settingGroups || {})[group] : this._settingKeys) || []) {
      if (f.t === "rules") {
        out[f.k] = [...r.querySelectorAll("#st-load_rules .rule")].map((row) => ({ entity: row.querySelector(".r-ent").value.trim(), above_w: row.querySelector(".r-above").value, block: row.querySelector(".r-block").value })).filter((x) => x.entity || x.above_w);      // (watts with no sensor yet: the server says so, #1142)
        continue;
      }
      const el = r.getElementById("st-" + f.k);
      if (!el) continue;
      if (f.t === "order") { out[f.k] = [...(el.querySelectorAll ? el.querySelectorAll(".ord") : [])].map((row) => (row.querySelector(".o-on").checked ? "" : "-") + row.dataset.key).join(","); continue; }      // "-key": switched off (a source added in a later version is then not switched on by itself)
      out[f.k] = f.t === "bool" ? el.checked : el.value.trim ? el.value.trim() : el.value;
    }
    return out;
  },

  };
};
