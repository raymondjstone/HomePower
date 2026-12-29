/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class). */
export default (U) => {
  const { MODES, SERIES, DAYS, esc, fmtW, fmtKwh, slug, CSS, _t, en } = U;
  // A season's days are kept month first (MM-DD) but typed and shown day first (DD-MM); a one-off date shown DD-MM-YYYY.
  const dm = (md) => (md ? String(md).split("-").reverse().join("-") : "");
  const toMd = (t) => {        // typed DD-MM (or D/M, D.M) -> MM-DD; anything else as typed, for the save to refuse
    const m = String(t || "").trim().match(/^(\d{1,2})[-/.](\d{1,2})$/);
    return m ? `${m[2].padStart(2, "0")}-${m[1].padStart(2, "0")}` : (String(t || "").trim() || null);
  };
  const dmy = (iso) => (iso ? String(iso).split("-").reverse().join("-") : "");
  return {
  _log() {
    const ev = (this.live.events || []).slice().reverse().slice(0, 30);
    if (!ev.length) return `<div class="sub" style="color:var(--secondary-text-color)">${_t("schedules.nothing_yet_commands_homepower_sends_to")}</div>`;
    return `<div class="log">${ev.map(([t, id, m]) => `<div><span class="t">${esc(this._logTime(t))}</span> <b>${esc(this._logWho(id))}</b> ${esc(m)}</div>`).join("")}</div>`;
  },

  // Who an activity line is about: a battery by its name; HomePower itself, the grid, the diverter or an appliance in words
  // (else the id as it came: a meter's, a socket's).
  _logWho(id) {
    const dev = (this.data.devices || []).find((d) => d.device_id === id);
    return dev && dev.name ? dev.name : ({ events: _t("schedules.log_homepower"), grid: _t("schedules.log_grid"), divert: _t("schedules.log_divert"), appliance: _t("schedules.log_appliance") })[id] || id;
  },

  // ---- schedules tab -----------------------------------------------------
  _schedules() {
    const ss = this.data.schedules;
    const head = `<div class="bar-actions"><h2>${_t("schedules.schedules")}</h2><span><button class="btn" data-act="add-schedule" data-tpl="hold" title="${_t("schedules.keep_the_batteries_from_charging_or")}"><ha-icon icon="mdi:pause-circle"></ha-icon>${_t("schedules.hold_window")}</button> <button class="btn pri" data-act="add-schedule"><ha-icon icon="mdi:plus"></ha-icon>${_t("schedules.add_schedule")}</button></span></div>`;
    if (!this.data.devices.length) return head + `<div class="card empty"><ha-icon icon="mdi:home-battery-outline"></ha-icon><h3>${_t("schedules.add_a_battery_first")}</h3>${_t("schedules.schedules_tell_your_batteries_what_to")}<button class="btn pri" data-act="add-battery">${_t("schedules.add_battery")}</button></div>`;
    const apps = this._appSchedules(), shown = ss.length || this.data.devices.some((d) => this._appPlan(d));      // (the makers' apps: panel-plan.js)
    const tl = shown ? `<div class="card" style="margin-bottom:16px"><h2><ha-icon icon="mdi:timeline-clock"></ha-icon>${_t("schedules.today")}</h2>${this._timeline()}</div>` : "";
    if (!ss.length && shown) return head + tl + apps;
    if (!ss.length) return head + `<div class="card empty"><ha-icon icon="mdi:calendar-clock"></ha-icon><h3>${_t("schedules.no_schedules_yet")}</h3>${_t("schedules.try_a_cheap_rate_overnight_charge")}
      <button class="btn pri" data-act="add-schedule" data-tpl="cheap">${_t("schedules.cheap_rate_overnight_charge")}</button>
      <button class="btn" data-act="add-schedule" data-tpl="evening">${_t("schedules.evening_discharge")}</button>
      <button class="btn" data-act="add-schedule" data-tpl="hold">${_t("schedules.hold_window_one_day")}</button></div>${apps}`;
    const names = (s) => !s.device_ids.length ? _t("schedules.all_batteries") : s.device_ids.map((id) => (this.data.devices.find((d) => d.device_id === id) || {}).name || id).join(", ");
    const cards = ss.slice().sort((a, b) => a.start.localeCompare(b.start)).map((s) => {
      const m = MODES[s.mode];
      const bits = [];
      if (s.total_power_w && (s.mode === "charge" || s.mode === "discharge")) bits.push(fmtW(s.total_power_w) + _t("plan.shared_between_its_batteries"));
      else if (s.power_w) bits.push(fmtW(s.power_w));
      if (s.mode === "charge" && s.source === "solar") bits.push(_t("schedules.solar_only"));
      if (s.mode === "charge" && s.source === "both") bits.push(_t("schedules.grid_solar"));
      if (s.mode === "charge" && s.target_soc != null) bits.push(_t("schedules.up_to", { target_soc: s.target_soc }));
      if (s.mode === "discharge" && s.reserve_soc != null) bits.push(_t("schedules.keep", { reserve_soc: s.reserve_soc }));
      if (s.condition_entity) bits.push(_t("schedules.while_is_on", { condition_entity: s.condition_entity }));
      if (s.presence === "home" || s.presence === "away") bits.push(s.presence === "home" ? _t("schedules.home_only") : _t("schedules.away_mode_only"));
      if (s.on_date) bits.push(_t("schedules.only", { on_date: dmy(s.on_date) }));
      if (s.season_start) bits.push(`${dm(s.season_start)} → ${dm(s.season_end)}`);
      if (s.priority) bits.push(_t("schedules.priority", { priority: s.priority }));
      return `<div class="card sch ${s.enabled ? "" : "off"}">
        <label class="switch" title="${_t("schedules.enable_disable")}"><input type="checkbox" aria-label="${_t("schedules.enable_disable")}: ${esc(s.name || s.id)}" data-toggle="${esc(s.id)}" ${s.enabled ? "checked" : ""}><i></i></label>
        <div class="meta"><div class="when">${s.all_day ? _t("schedules.all_day") : `${s.start} – ${s.end}`} <span class="chip m" style="background:${m.color};color:${U.onFill(m.color)};vertical-align:middle;margin-left:6px"><ha-icon icon="${m.icon}" style="--mdc-icon-size:14px"></ha-icon>${m.label}</span></div>
          <div style="font-weight:600;margin-top:2px">${esc(s.id)}</div>
          <div class="sub">${esc(names(s))}${bits.length ? " · " + esc(bits.join(" · ")) : ""}</div>
          <div class="dayrow">${DAYS.map((d, i) => `<span class="${s.days.includes(i) ? "on" : ""}">${d.slice(0, 2)}</span>`).join("")}</div></div>
        <div><button class="btn sm" data-act="edit-schedule" data-id="${esc(s.id)}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>${_t("schedules.edit")}</button></div></div>`;
    }).join("");
    return head + tl + `<div class="grid g-cards">${cards}</div>
      <p class="sub" style="color:var(--secondary-text-color);font-size:13px;margin-top:16px">${_t("schedules.when_several_schedules_overlap_the_higher")}</p>${apps}`;
  },

  // The batteries' boxes of a schedule's or goal's form. One it names that is not here (deleted meanwhile, or left out of a
  // restore) stays, ticked: without it nothing would be ticked, which means every battery (#876).
  _devChecks(name, sel) {
    const devs = this.data.devices, gone = [...sel].filter((id) => !devs.some((d) => d.device_id === id));
    return [...devs.map((d) => [d.device_id, d.name]), ...gone.map((id) => [id, _t("schedules.name_not_in_homepower", { name: id })])].map(([id, label]) =>
      `<label><input type="checkbox" name="${name}" value="${esc(id)}" ${sel.has(id) ? "checked" : ""}>${esc(label)}</label>`).join("");
  },

  _scheduleModal(s, isNew) {
    const devs = this.data.devices;
    const maxP = Math.max(1000, s.power_w || 0, ...devs.map((d) => Math.max(d.max_charge_w, d.max_discharge_w)));
    // the power it has, never rounded by the slider's steps; none set on a charge or discharge is the battery's most (#704)
    const pw = s.power_w ?? (s.mode === "charge" || s.mode === "discharge" ? maxP : Math.min(3000, maxP)), step = [100, 10].find((x) => maxP % x === 0 && pw % x === 0) || 1;
    const sel = new Set(s.device_ids);
    const html = `<div class="overlay" data-close-bg><div class="modal" role="dialog" aria-label="${_t("schedules.schedule")}">
      <h2>${isNew ? _t("schedules.add_schedule") : _t("schedules.edit_schedule")}</h2><p class="lead">${_t("schedules.what_should_your_batteries_do_and")}</p>
      <div class="f"><label>${_t("schedules.name")}</label><input type="text" id="s-name" value="${esc(s.id)}" placeholder="${_t("schedules.e_g_cheap_rate_overnight_charge")}"></div>
      <h3>${_t("schedules.which_batteries")}</h3>
      <div class="checks">${this._devChecks("s-dev", sel)}</div>
      <div class="f"><span class="hint">${_t("schedules.leave_all_unticked_to_apply_to")}</span></div>
      <h3>${_t("schedules.what_to_do")}</h3>
      <div class="seg-pick">${Object.entries(MODES).map(([k, m]) => `<label style="--c:${m.color}"><input type="radio" name="s-mode" value="${k}" ${s.mode === k ? "checked" : ""}><ha-icon icon="${m.icon}" style="color:${U.INK[k] || m.color}"></ha-icon><span>${m.label}</span></label>`).join("")}</div>
      <div class="f"><span class="hint" id="s-modehelp"></span><span class="hint" id="s-unsup" style="color:var(--hp-err)"></span></div>
      <div id="s-power" class="f"><label>${_t("schedules.power")}</label><div class="rng"><input type="range" id="s-pw" min="0" max="${maxP}" step="${step}" value="${pw}"><output id="s-pwo"></output></div></div>
      <div class="f" id="s-srcwrap"><label>${_t("schedules.charge_from")}</label><select id="s-source">${[["grid", _t("schedules.grid_charge_at_the_power_above")], ["solar", _t("schedules.solar_only_use_spare_solar_never")], ["both", _t("schedules.grid_solar_the_power_above_plus")]].map(([v, l]) => `<option value="${v}" ${(s.source || "grid") === v ? "selected" : ""}>${l}</option>`).join("")}</select>
        <span class="hint" id="s-srchelp"></span></div>
      <div class="two"><div class="f" id="s-tgt"><label>${_t("schedules.stop_charging_at_soc")}</label><input type="number" id="s-target" min="0" max="100" value="${s.target_soc ?? ""}" placeholder="100"></div>
        <div class="f" id="s-res"><label>${_t("schedules.don_t_discharge_below_soc")}</label><input type="number" id="s-reserve" min="0" max="100" value="${s.reserve_soc ?? ""}" placeholder="${_t("schedules.device_minimum")}"></div></div>
      <h3>${_t("schedules.when")}</h3>
      <div class="two" id="s-times"><div class="f"><label>${_t("schedules.start")}</label><input type="time" id="s-start" value="${s.start}"></div><div class="f"><label>${_t("schedules.end")}</label><input type="time" id="s-end" value="${s.end}"></div></div>
      <div class="f" id="s-overnight"><span class="hint">${_t("schedules.an_end_time_earlier_than_the")}</span></div>
      <h3>${_t("schedules.only_while_optional")}</h3>
      <div class="f"><input type="text" id="s-cond" list="dl-cond" aria-label="${_t("schedules.only_while_this_entity_is_on")}" value="${esc(s.condition_entity || "")}" placeholder="binary_sensor.cheap_rate" autocomplete="off">${this._entityList("dl-cond", ["binary_sensor", "input_boolean", "switch"])}
        <span class="hint">${_t("schedules.follow_a_tariff_or_any_on")}</span></div>
      <label style="display:flex;gap:8px;align-items:center;margin:4px 0 12px"><input type="checkbox" id="s-allday" ${s.all_day ? "checked" : ""}>${_t("schedules.ignore_the_times_above_follow_the")}</label>
      <div class="daypick">${DAYS.map((d, i) => `<label><input type="checkbox" name="s-day" value="${i}" ${s.days.includes(i) ? "checked" : ""}><span>${d}</span></label>`).join("")}</div>
      <details ${s.season_start || s.on_date || s.priority ? "open" : ""}><summary>${_t("schedules.more_options_season_one_off_date")}</summary>
        <div class="two"><div class="f"><label>${_t("schedules.season_starts_mm_dd")}</label><input type="text" id="s-ss" value="${esc(dm(s.season_start))}" placeholder="01-10" pattern="\\d{1,2}[\\-\\/.]\\d{1,2}"></div>
          <div class="f"><label>${_t("schedules.season_ends_mm_dd")}</label><input type="text" id="s-se" value="${esc(dm(s.season_end))}" placeholder="31-03" pattern="\\d{1,2}[\\-\\/.]\\d{1,2}"></div></div>
        <div class="two"><div class="f"><label>${_t("schedules.only_on_this_date")}</label><input type="date" id="s-date" value="${esc(s.on_date || "")}"></div>
          <div class="f"><label>${_t("schedules.priority_higher_wins")}</label><input type="number" id="s-prio" value="${s.priority || 0}" min="-100" max="100"></div></div>
        <div class="two"><div class="f"><label>${_t("schedules.applies_when")}</label><select id="s-presence">${[["any", _t("schedules.always")], ["home", _t("schedules.home_only")], ["away", _t("schedules.away_mode_only")]].map(([v, l]) => `<option value="${v}" ${(s.presence || "any") === v ? "selected" : ""}>${l}</option>`).join("")}</select></div>
          <div class="f"><label>${_t("schedules.share_one_total_across_batteries_w")}</label><input type="number" id="s-total" min="0" step="100" value="${s.total_power_w ?? ""}" placeholder="${_t("schedules.off_each_battery_uses_the_power")}"></div></div></details>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot">${isNew ? "<span></span>" : `<button class="btn danger" data-act="del-schedule" data-id="${esc(s.id)}"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>${_t("schedules.delete")}</button>`}
        <div class="r"><button class="btn" data-act="close">${_t("schedules.cancel")}</button><button class="btn pri" data-act="save-schedule" data-orig="${isNew ? "" : esc(s.id)}">${_t("schedules.save")}</button></div></div>
    </div></div>`;
    this._openModal(html);
    this._syncSchedForm();
  },

  _syncSchedForm() {
    const r = this.shadowRoot;
    const mode = (r.querySelector('input[name="s-mode"]:checked') || {}).value || "charge";
    const q = (id) => r.getElementById(id);
    const allDay = q("s-allday").checked;
    q("s-times").style.display = allDay ? "none" : "";
    q("s-overnight").style.display = allDay ? "none" : "";
    q("s-power").style.display = mode === "charge" || mode === "discharge" ? "" : "none";
    q("s-tgt").style.display = mode === "charge" ? "" : "none";
    q("s-srcwrap").style.display = mode === "charge" ? "" : "none";
    const src = mode === "charge" ? (q("s-source").value || "grid") : "grid";
    q("s-srchelp").textContent = src === "solar" ? _t("schedules.follows_your_grid_meter_charges_with")
      : src === "both" ? _t("schedules.charges_at_the_power_above_from") : "";
    q("s-res").style.display = mode === "discharge" ? "" : "none";
    q("s-modehelp").textContent = MODES[mode].help;
    const picked = [...r.querySelectorAll('input[name="s-dev"]:checked')].map((x) => x.value);
    const targets = this.data.devices.filter((d) => !picked.length || picked.includes(d.device_id));
    const bad = targets.filter((d) => d.supported_modes && !d.supported_modes.includes(mode) && !(src === "solar" && d.supported_modes.includes("hold"))).map((d) => d.name);
    q("s-unsup").textContent = bad.length ? _t("schedules.isn_t_available_on_those_batteries", { label: MODES[mode].label, p0: bad.join(", ") }) : "";
    q("s-pwo").textContent = fmtW(+q("s-pw").value);
  },

  _collectSchedule() {
    const r = this.shadowRoot, v = (id) => r.getElementById(id).value;
    const mode = r.querySelector('input[name="s-mode"]:checked').value;
    const n = (id) => (v(id) === "" ? null : +v(id));
    return {
      id: v("s-name").trim(),
      device_ids: [...r.querySelectorAll('input[name="s-dev"]:checked')].map((x) => x.value),
      mode,
      power_w: mode === "charge" || mode === "discharge" ? +v("s-pw") : null,
      target_soc: mode === "charge" ? n("s-target") : null,
      reserve_soc: mode === "discharge" ? n("s-reserve") : null,
      start: v("s-start"), end: v("s-end"),
      days: [...r.querySelectorAll('input[name="s-day"]:checked')].map((x) => +x.value),
      season_start: toMd(v("s-ss")), season_end: toMd(v("s-se")),
      on_date: v("s-date") || null, priority: +v("s-prio") || 0, enabled: true,
      presence: v("s-presence") || "any", total_power_w: n("s-total"), source: mode === "charge" ? (v("s-source") || "grid") : "grid",
      all_day: r.getElementById("s-allday").checked, condition_entity: v("s-cond").trim() || null,
    };
  },

  _overrideModal(did) {
    const devs = this.data.devices;
    const html = `<div class="overlay" data-close-bg><div class="modal" role="dialog" aria-label="${_t("schedules.manual_override")}">
      <h2>${_t("schedules.manual_override")}</h2><p class="lead">${_t("schedules.take_control_for_a_while_this")}</p>
      <h3>${_t("schedules.batteries")}</h3><div class="checks">${devs.map((d) => d.control_enabled === false
        ? `<label title="${_t("schedules.control_is_off_for_this_battery")}"><input type="checkbox" name="o-dev" value="${esc(d.device_id)}" disabled>${_t("schedules.monitor_only", { p0: esc(d.name) })}</label>`
        : `<label><input type="checkbox" name="o-dev" value="${esc(d.device_id)}" ${d.device_id === did ? "checked" : ""}>${esc(d.name)}</label>`).join("")}</div>
      <h3>${_t("schedules.what_to_do")}</h3>
      <div class="seg-pick">${Object.entries(MODES).map(([k, m]) => `<label style="--c:${m.color}"><input type="radio" name="o-mode" value="${k}" ${k === "charge" ? "checked" : ""}><ha-icon icon="${m.icon}" style="color:${U.INK[k] || m.color}"></ha-icon><span>${m.label}</span></label>`).join("")}</div>
      <div class="f"><label>${_t("schedules.power_w_for_charge_discharge")}</label><input type="number" id="o-pw" min="0" max="50000" step="100" value="3000"></div>
      <div class="two"><div class="f"><label>${_t("schedules.stop_charging_at_soc")}</label><input type="number" id="o-soc" min="0" max="100" value="100"></div>
        <div class="f"><label>${_t("schedules.for_how_long")}</label><select id="o-min"><option value="30">${_t("schedules.30_minutes")}</option><option value="60" selected>${_t("schedules.1_hour")}</option><option value="120">${_t("schedules.2_hours")}</option><option value="240">${_t("schedules.4_hours")}</option><option value="720">${_t("schedules.12_hours")}</option></select></div></div>
      <div class="err" id="m-err" role="alert"></div>
      <div class="foot"><span></span><div class="r"><button class="btn" data-act="close">${_t("schedules.cancel")}</button><button class="btn pri" data-act="save-override">${_t("schedules.start_override")}</button></div></div>
    </div></div>`;
    this._openModal(html);
  },

  };
};
