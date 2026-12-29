/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class). */
export default (U) => {
  const { MODES, SERIES, DAYS, esc, fmtW, fmtKwh, slug, CSS, _t, en } = U;
  const GRID_INK = "var(--primary-text-color, #3c4043)";   // the grid's line: the theme's text colour (a fallback if a theme has none)
  const FLOW_GAP_MS = 15 * 60e3;      // the power chart: no reading for this long is a break in the line, not a straight line across
  return {
  _path(pts, W, H, color, area) {
    const max = Math.max(500, ...pts.map((x) => Math.abs(x.p)));
    const t0 = pts[0].t, t1 = pts[pts.length - 1].t || t0 + 1;
    const X = (t) => ((t - t0) / Math.max(1, t1 - t0)) * W;
    const Y = (p) => H / 2 - (p / max) * (H / 2 - 2);
    const line = pts.map((x, i) => `${i ? "L" : "M"}${X(x.t).toFixed(1)},${Y(x.p).toFixed(1)}`).join("");
    return `<line x1="0" x2="${W}" y1="${H / 2}" y2="${H / 2}" stroke="var(--divider-color)" stroke-dasharray="3 3"/>
      ${area ? `<path d="${line}L${X(t1)},${H / 2}L0,${H / 2}Z" fill="${color}" opacity=".15"/>` : ""}
      <path d="${line}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/>`;
  },

  // ---- chart helpers: nice axis ticks, a plot with labelled Y and X axes, adjustable live duration ----
  _niceTicks(lo, hi, n = 4) {
    const span = Math.max(hi - lo, 1e-9), raw = span / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = ([1, 2, 2.5, 5, 10].map((m) => m * mag).find((x) => x >= raw)) || 10 * mag;
    // rounded to the step's own decimals: 3 x 0.2 is 0.6000000000000001 in floating point, which would be printed as such
    const dec = Math.max(0, Math.ceil(-Math.log10(step)) + 1), fix = (v) => +v.toFixed(dec);
    const a = fix(Math.floor(lo / step + 1e-9) * step), b = fix(Math.ceil(hi / step - 1e-9) * step), ticks = [];
    for (let v = a; v <= b + step / 2; v += step) ticks.push(fix(Math.round(v / step) * step));
    return { lo: a, hi: b, ticks };
  },

  // At most about maxN points, each the mean of a run of neighbours. With gapMs, a run never spans a gap (points further
  // apart than that): a mean across it would be a reading in the middle of the gap that never happened.
  _downsample(pts, maxN = 300, gapMs = 0) {
    if (pts.length <= maxN) return pts;
    const k = Math.ceil(pts.length / maxN), out = [];
    let c = [];
    const flush = () => { if (c.length) out.push({ t: c.reduce((a, x) => a + x.t, 0) / c.length, v: c.reduce((a, x) => a + x.v, 0) / c.length }); c = []; };
    for (const p of pts) {
      if (c.length && (c.length >= k || (gapMs && p.t - c[c.length - 1].t > gapMs))) flush();
      c.push(p);
    }
    flush();
    return out;
  },

  // Date formatting options in Home Assistant's time zone (the home's clock), not the browser's; the browser's if the zone is unknown.
  _tzOpt(o = {}) {
    const tz = this._hass && this._hass.config && this._hass.config.time_zone;
    if (!tz) return o;
    if (this._tzOk === undefined || this._tzOk[0] !== tz) {
      let ok = true; try { new Intl.DateTimeFormat("en-GB", { timeZone: tz }); } catch (e) { ok = false; }
      this._tzOk = [tz, ok];
    }
    return this._tzOk[1] ? { ...o, timeZone: tz } : o;
  },

  _fmtT(t, span) {
    const d = new Date(t);
    if (span <= 36 * 3600e3) return d.toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit" }));
    if (span <= 3 * 86400e3) return d.toLocaleString(U.loc(), this._tzOpt({ weekday: "short", hour: "2-digit", minute: "2-digit" }));
    return d.toLocaleDateString(U.loc(), this._tzOpt({ month: "short", day: "numeric" }));
  },

  // series: [{pts:[{t,v}], color, width, dash}]; o: {lo, hi, ticks, tmin, tmax, fmtY, height, ariaLabel, gapMs}
  _plot(series, o) {
    const W = 800, H = 200, { lo, hi, ticks, tmin, tmax } = o, height = o.height || 210;
    const X = (t) => ((t - tmin) / Math.max(1, tmax - tmin)) * W;
    const Y = (v) => H - ((v - lo) / Math.max(1e-9, hi - lo)) * H;
    const xt = [0, 0.25, 0.5, 0.75, 1].map((f) => tmin + f * (tmax - tmin));
    const grid = ticks.map((v) => `<line x1="0" x2="${W}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}" stroke="var(--divider-color)" stroke-opacity="${v === 0 && lo < 0 ? 1 : 0.5}" ${v === 0 && lo < 0 ? "" : 'stroke-dasharray="3 4"'} vector-effect="non-scaling-stroke"/>`).join("")
      + xt.slice(1, -1).map((t) => `<line x1="${X(t).toFixed(1)}" x2="${X(t).toFixed(1)}" y1="0" y2="${H}" stroke="var(--divider-color)" stroke-opacity=".3" vector-effect="non-scaling-stroke"/>`).join("");
    // o.gapMs: points further apart than this were not read in between (a reading source that dropped out, a restart):
    // the line breaks there instead of drawing a made-up straight line across the gap
    const joined = (s, i) => i > 0 && !(o.gapMs && s.pts[i].t - s.pts[i - 1].t > o.gapMs);
    const lines = series.map((s) => s.pts.length < 2 ? "" : `<path d="${s.pts.map((p, i) => `${joined(s, i) ? "L" : "M"}${X(p.t).toFixed(1)},${Math.min(H, Math.max(0, Y(p.v))).toFixed(1)}`).join("")}" fill="none" stroke="${s.color}" stroke-width="${s.width || 2.2}"${s.dash ? ' stroke-dasharray="7 5"' : ""} stroke-linejoin="round" vector-effect="non-scaling-stroke"/>`).join("");
    const ylab = ticks.map((v) => `<span style="top:${((1 - (v - lo) / Math.max(1e-9, hi - lo)) * 100).toFixed(2)}%">${o.fmtY(v)}</span>`).join("");
    const xlab = xt.map((t, i) => `<span style="left:${i * 25}%">${this._fmtT(t, tmax - tmin)}</span>`).join("");
    // hovering (or touching) shows each line's value at that time (#279): what is needed for it is kept by the chart's name
    const pk = o.key || `${o.ariaLabel || ""}|${series.map((s) => s.name || "").join("|")}`;     // two of a kind on a page: told apart
    (this._plots || (this._plots = new Map())).set(pk, { series: series.map((s) => ({ name: s.name || "", color: s.color, pts: s.pts })), tmin, tmax, fmt: o.fmtY, gapMs: o.gapMs || 0 });
    return `<div class="plot"><div class="plot-y" style="height:${height}px">${ylab}</div>
      <div class="plot-main" data-plot="${esc(pk)}"><div class="plot-cur" hidden style="height:${height}px"></div><div class="plot-tip" hidden></div><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="height:${height}px" role="img" aria-label="${esc(o.ariaLabel || _t("charts.chart"))}">${grid}${lines}</svg>
      <div class="plot-x">${xlab}</div></div></div>`;
  },

  // ---- hovering a chart: a line at that time and each line's value there (#279) ----------------------------------------
  _plotHover(e) {
    const el = e.target && e.target.closest ? e.target.closest(".plot-main[data-plot]") : null;
    if (!el) { if (this._hoverAt) this._plotHide(); return; }
    const svg = el.querySelector("svg"), r = svg ? svg.getBoundingClientRect() : null;
    if (!r || !r.width) return;
    const f = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    this._hoverAt = { key: el.getAttribute("data-plot"), f };
    this._plotShow(el, f);
  },

  _plotOut(e) {
    if (e.pointerType === "touch") return;        // a finger lifted: the values stay, to be read, until something else is tapped (#1079)
    const el = e.target && e.target.closest ? e.target.closest(".plot-main[data-plot]") : null;
    if (el && !(e.relatedTarget && el.contains(e.relatedTarget))) this._plotHide();
  },

  _plotHide() {
    this._hoverAt = null;
    for (const x of this.shadowRoot.querySelectorAll(".plot-tip:not([hidden]), .plot-cur:not([hidden])")) x.hidden = true;
  },

  // The page is redrawn as readings arrive: the value shown stays where the pointer is (only on a fresh chart, so this own
  // change to the page does not call it again).
  _plotRehover() {
    const h = this._hoverAt;
    if (!h) return;
    const el = [...this.shadowRoot.querySelectorAll(".plot-main[data-plot]")].find((x) => x.getAttribute("data-plot") === h.key);
    const tip = el && el.querySelector(".plot-tip");
    if (tip && tip.hidden) this._plotShow(el, h.f);
  },

  _plotShow(el, f) {
    const d = (this._plots || new Map()).get(el.getAttribute("data-plot")), tip = el.querySelector(".plot-tip"), cur = el.querySelector(".plot-cur");
    if (!d || !tip || !cur) return;
    const span = Math.max(1, d.tmax - d.tmin), t = d.tmin + f * span, near = Math.max(d.gapMs, span / 40);
    const at = (pts) => {           // the reading nearest that time (the points are in time order)
      let a = 0, b = pts.length - 1;
      while (b - a > 1) { const m = (a + b) >> 1; if (pts[m].t < t) a = m; else b = m; }
      const p = Math.abs(pts[a].t - t) <= Math.abs(pts[b].t - t) ? pts[a] : pts[b];
      return p && Math.abs(p.t - t) <= near ? p : null;
    };
    const rows = d.series.map((s) => [s, s.pts.length ? at(s.pts) : null]).filter(([, p]) => p && p.v != null && isFinite(p.v));
    if (!rows.length) { tip.hidden = cur.hidden = true; return; }
    const when = new Date(rows[0][1].t), o = span <= 36 * 3600e3 ? { hour: "2-digit", minute: "2-digit" } : { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" };
    const val = (v) => d.fmt(Math.abs(v) < 100 ? +v.toFixed(1) : Math.round(v));
    tip.innerHTML = `<b>${esc(when.toLocaleString(U.loc(), this._tzOpt(o)))}</b>` + rows.map(([s, p]) =>
      `<div><i class="sw" style="background:${s.color}"></i>${s.name ? `${esc(s.name)}: ` : ""}<b>${esc(String(val(p.v)))}</b></div>`).join("");
    const x = (f * 100).toFixed(2);
    cur.style.left = `${x}%`;
    // beside the line (8px off it, in the CSS), on its left near the right edge so it stays on the chart
    tip.classList.toggle("lft", f > 0.6);
    tip.style.left = f > 0.6 ? "" : `${x}%`;
    tip.style.right = f > 0.6 ? `${(100 - f * 100).toFixed(2)}%` : "";
    tip.hidden = cur.hidden = false;
  },

  // ---- legends: click an item to hide that series, again to show it (remembered in this browser) ----------------
  _hiddenSet() {
    if (!this._hiddenV) {
      let saved = [];
      try { saved = JSON.parse(localStorage.getItem("homepower.hidden") || "[]"); } catch (e) { /* storage unavailable or damaged */ }
      this._hiddenV = new Set(Array.isArray(saved) ? saved : []);
    }
    return this._hiddenV;
  },

  _isHidden(chart, key) { return this._hiddenSet().has(JSON.stringify([chart, key])); },

  _toggleSeries(chart, key) {
    const set = this._hiddenSet(), k = JSON.stringify([chart, key]);
    if (!set.delete(k)) set.add(k);
    try { localStorage.setItem("homepower.hidden", JSON.stringify([...set])); } catch (e) { /* optional */ }
    this._render();
    const again = [...this.shadowRoot.querySelectorAll('[data-act="legend"]')].find((b) => b.dataset.chart === chart && b.dataset.key === key);
    if (again) again.focus();       // the redraw replaced the button: a keyboard user stays on it
  },

  // items: [{key, name, color, mark?}] (mark: the swatch's own HTML, when a plain square will not do)
  _legend(chart, items) {
    return items.map((s) => {
      const off = this._isHidden(chart, s.key);
      return `<button type="button" class="lg${off ? " off" : ""}" data-act="legend" data-chart="${esc(chart)}" data-key="${esc(s.key)}" aria-pressed="${!off}" title="${off ? _t("charts.show") : _t("charts.hide")}">${s.mark || `<i class="sw" style="background:${s.color}"></i>`}${esc(s.name)}</button>`;
    }).join("");
  },

  _flowMin() {
    let v = this._flowMinV;
    if (!v) { try { v = parseInt(localStorage.getItem("homepower.flowMin"), 10); } catch (e) { /* storage unavailable */ } }
    return (this._flowMinV = [15, 30, 60, 180, 360, 720, 1440].includes(v) ? v : 30);
  },

  _durLabel(m) { return m < 60 ? _t("charts.minutes", { m }) : m === 60 ? _t("charts.hour") : m >= 2880 ? _t("charts.days", { p0: m / 1440 }) : _t("charts.hours", { p0: m / 60 }); },

  _durButtons() {
    const cur = this._flowMin();
    return [[15, "15m"], [30, "30m"], [60, "1h"], [180, "3h"], [360, "6h"], [720, "12h"], [1440, "24h"]]
      .map(([m, l]) => `<button class="btn sm ${m === cur ? "pri" : ""}" data-act="flowdur" data-m="${m}">${l}</button>`).join("");
  },

  // History older than this page has been open comes from Home Assistant's own statistics (5-minute averages).
  async _backfillFlow() {
    const mins = this._flowMin(), ids = (this.data.entity_ids || {}).devices || {};
    const list = [...Object.values(ids).map((e) => e && e.power), (this.data.entity_ids || {}).grid_power].filter(Boolean);   // each battery, and the grid
    const key = `${mins}:${list.join(",")}`;
    if (!list.length || mins <= 30 || (this._flowBack && this._flowBack.key === key && Date.now() - this._flowBack.at < 120000)) return;
    this._flowBack = { key, at: Date.now(), data: (this._flowBack && this._flowBack.key === key) ? this._flowBack.data : {} };
    try {
      const end = new Date(), start = new Date(end - mins * 60e3);
      const res = await this._hass.callWS({ type: "recorder/statistics_during_period", start_time: start.toISOString(), end_time: end.toISOString(),
        statistic_ids: list, period: "5minute", types: ["mean"], units: { power: "W" } });   // not the sensor's display unit
      this._flowBack.data = res || {};
      if (this.tab === "overview" && !this._modal) this._render();
    } catch (e) { /* recorder statistics are optional: the live samples still draw */ }
  },

  _flowChart() {
    const ds = this.data.devices, mins = this._flowMin(), now = Date.now(), tmin = now - mins * 60e3;
    this._backfillFlow();
    const back = (this._flowBack && this._flowBack.data) || {}, ids = (this.data.entity_ids || {}).devices || {};
    // what the page recorded while open, and before that (longer periods) Home Assistant's 5-minute statistics of the sensor
    const line = (samples, eid) => {
      const live = (samples || []).filter((x) => x.p != null && x.t >= tmin).map((x) => ({ t: x.t, v: x.p }));
      const first = live.length ? live[0].t : now;
      const old = mins > 30 && eid ? (back[eid] || []).filter((r) => r.mean != null).map((r) => ({ t: typeof r.start === "number" ? r.start : Date.parse(r.start), v: r.mean })).filter((x) => x.t >= tmin && x.t < first) : [];
      return this._downsample([...old, ...live], 300, FLOW_GAP_MS);
    };
    const series = ds.map((d, i) => ({ key: d.device_id, name: d.name, pts: line(this._hist[d.device_id], (ids[d.device_id] || {}).power), color: this._color(i), width: 2.4 }));
    // the house's grid power (+ importing): dashed, in the text colour, so it is never taken for a battery
    series.push({ key: "__grid", name: _t("charts.grid"), pts: line(this._hist.__grid, (this.data.entity_ids || {}).grid_power), color: GRID_INK, width: 1.8, dash: true,
      mark: `<i class="sw" style="background:repeating-linear-gradient(90deg,${GRID_INK} 0 5px,transparent 5px 8px)"></i>` });
    for (let i = series.length - 1; i >= 0; i--) if (series[i].pts.length < 2) series.splice(i, 1);
    if (!series.length) return `<div class="sub" style="color:var(--secondary-text-color)">${_t("charts.collecting_live_data_the_chart_fills")}</div>`;
    const all = series.flatMap((s) => s.pts), shown = series.filter((s) => !this._isHidden("flow", s.key));
    const m = Math.max(500, ...shown.flatMap((s) => s.pts).map((x) => Math.abs(x.v)));      // the scale fits what is shown
    const nt = this._niceTicks(-m, m, 4);
    const t0 = Math.min(tmin, ...all.map((x) => x.t));
    const covered = Math.round((now - Math.min(...all.map((x) => x.t))) / 60e3);
    return `${this._plot(shown, { lo: nt.lo, hi: nt.hi, ticks: nt.ticks, tmin: t0, tmax: now, fmtY: (v) => (v === 0 ? "0" : fmtW(v)), ariaLabel: _t("charts.battery_and_grid_power_over_time"), gapMs: FLOW_GAP_MS })}
      <div class="legend">${this._legend("flow", series)}
      <span>${_t("charts.batteries_above_0_charging_below_discharging", { p0: covered < mins - 2 ? ` · ${_t("charts.showing_the_last_min_so_far", { covered, p0: mins > 30 ? _t("charts.older_data_comes_from_home_assistant") : "" })}` : "" })}</span></div>`;
  },

  // ---- charge level (%) over time: every battery on the Overview, one in its details sheet ----------------------------------
  _socMin() {
    let v = this._socMinV;
    if (!v) { try { v = parseInt(localStorage.getItem("homepower.socMin"), 10); } catch (e) { /* storage unavailable */ } }
    return (this._socMinV = [60, 180, 360, 720, 1440, 4320].includes(v) ? v : 1440);
  },

  _socDurButtons() {
    const cur = this._socMin();
    return [[60, "1h"], [180, "3h"], [360, "6h"], [720, "12h"], [1440, "24h"], [4320, "3d"]]
      .map(([m, l]) => `<button class="btn sm ${m === cur ? "pri" : ""}" data-act="socdur" data-m="${m}">${l}</button>`).join("");
  },

  // Before the page was open: Home Assistant's 5-minute statistics of each battery's charge-level sensor (all of them at once,
  // so the Overview and a details sheet share one fetch).
  async _backfillSoc() {
    const mins = this._socMin(), ids = (this.data.entity_ids || {}).devices || {};
    const list = Object.values(ids).map((e) => e && e.soc).filter(Boolean);
    const key = `${mins}:${list.join(",")}`;
    if (!list.length || (this._socBack && this._socBack.key === key && Date.now() - this._socBack.at < 120000)) return;
    this._socBack = { key, at: Date.now(), data: (this._socBack && this._socBack.key === key) ? this._socBack.data : {} };
    try {
      const end = new Date(), start = new Date(end - mins * 60e3);
      const res = await this._hass.callWS({ type: "recorder/statistics_during_period", start_time: start.toISOString(), end_time: end.toISOString(),
        statistic_ids: list, period: "5minute", types: ["mean"] });
      this._socBack.data = res || {};
      if (this._modal && this._detail) this._paintDetails();
      else if (this.tab === "overview" && !this._modal) this._render();
    } catch (e) { /* recorder statistics are optional: the live samples still draw */ }
  },

  // devs: the batteries to draw; chart: the legend's name (what is hidden is remembered per chart)
  _socChart(devs, chart) {
    const mins = this._socMin(), now = Date.now(), tmin = now - mins * 60e3;
    this._backfillSoc();
    const back = (this._socBack && this._socBack.data) || {}, ids = (this.data.entity_ids || {}).devices || {};
    const all = this.data.devices;
    const series = devs.map((d) => {
      const live = (this._hist[d.device_id] || []).filter((x) => x.s != null && x.t >= tmin).map((x) => ({ t: x.t, v: x.s }));
      const first = live.length ? live[0].t : now, eid = (ids[d.device_id] || {}).soc;
      const old = eid ? (back[eid] || []).filter((r) => r.mean != null).map((r) => ({ t: typeof r.start === "number" ? r.start : Date.parse(r.start), v: r.mean }))
        .filter((x) => x.t >= tmin && x.t < first) : [];
      return { key: d.device_id, name: d.name, pts: this._downsample([...old, ...live], 300, FLOW_GAP_MS), color: this._color(Math.max(0, all.indexOf(d))), width: 2.4 };
    }).filter((s) => s.pts.length >= 2);
    if (!series.length) return `<div class="sub" style="color:var(--secondary-text-color)">${_t("charts.collecting_readings_the_chart_fills_in", { p0: (ids[(devs[0] || {}).device_id] || {}).soc ? "" : _t("charts.home_assistant_s_history_of_the") })}</div>`;
    const shown = devs.length > 1 ? series.filter((s) => !this._isHidden(chart, s.key)) : series;
    const t0 = Math.min(tmin, ...series.flatMap((s) => s.pts.map((x) => x.t)));
    return `${this._plot(shown, { lo: 0, hi: 100, ticks: [0, 25, 50, 75, 100], tmin: t0, tmax: now, fmtY: (v) => `${v}%`, ariaLabel: _t("charts.battery_charge_level_over_time"), key: `soc:${chart}`, gapMs: FLOW_GAP_MS, height: devs.length > 1 ? 210 : 160 })}
      ${devs.length > 1 ? `<div class="legend">${this._legend(chart, series)}</div>` : ""}`;
  },

  // "Now" on Home Assistant's clock (schedules run in its time zone), as a Date whose local fields show that time: a browser in another
  // time zone would otherwise draw today's bars on the wrong day and the now-line at the wrong hour.
  _haNow() {
    const tz = this._hass && this._hass.config && this._hass.config.time_zone, d = new Date();
    if (!tz) return d;
    try {
      const p = Object.fromEntries(new Intl.DateTimeFormat("en-GB", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" })
        .formatToParts(d).map((x) => [x.type, x.value]));
      return new Date(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second);
    } catch (e) { return d; }          // an unknown zone name: fall back to the browser's clock
  },

  // When a line of a log happened: the time, and for another day on the home's clock which day too (#773).
  _logTime(at) {
    const d = new Date(at), day = (x) => x.toLocaleDateString("en-CA", this._tzOpt());
    if (isNaN(d)) return "";
    const o = { hour: "2-digit", minute: "2-digit", second: "2-digit" };
    return d.toLocaleString(U.loc(), this._tzOpt(day(d) === day(new Date()) ? o : { weekday: "short", day: "numeric", month: "short", ...o }));
  },

  _segmentsToday(s) {
    const now = this._haNow();
    const dayOk = (dt) => {
      if (s.on_date) return s.on_date === `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
      const wd = (dt.getDay() + 6) % 7;
      if (!s.days.includes(wd)) return false;
      if (s.season_start && s.season_end) {
        const [sm, sd] = s.season_start.split("-").map(Number), [em, ed] = s.season_end.split("-").map(Number);
        const cur = (dt.getMonth() + 1) * 100 + dt.getDate(), a = sm * 100 + sd, b = em * 100 + ed;
        return a <= b ? cur >= a && cur <= b : cur >= a || cur <= b;
      }
      return true;
    };
    const hm = (t) => { const [h, m] = t.split(":").map(Number); return h + m / 60; };
    if (s.all_day) return dayOk(now) ? [[0, 24]] : [];
    const a = hm(s.start), b = hm(s.end);
    const yest = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1, 12);     // (not 24 h ago: a day of a clock change has 23 or 25, #774)
    const out = [];
    if (b > a) { if (dayOk(now)) out.push([a, b]); }
    else { if (dayOk(now)) out.push([a, 24]); if (dayOk(yest)) out.push([0, b]); }
    return out;
  },

  // The schedules a battery could follow today, the one in force last where several overlap, as the engine picks it (core/
  // schedule.resolve_entry): the highest priority, then one with a date, then the first in the list; one for home or away only
  // while that is so (#703).
  _schedulesFor(d, list) {
    const away = !!this.live.away;
    return list.filter((s) => s.enabled && (!s.device_ids.length || s.device_ids.includes(d.device_id)) && (!s.presence || s.presence === "any" || (s.presence === "away") === away))
      .reverse().sort((x, y) => x.priority - y.priority || !!x.on_date - !!y.on_date);
  },

  // Their parts of today, in that order ({a, b} in hours, s: the schedule). One the battery cannot do on command leaves it
  // alone, as the engine does: it is not shown, and neither is what it is in the way of (#953).
  _spansFor(d, list) {
    const skips = ((this.live.devices || {})[d.device_id] || {}).skips || [];
    let out = [];
    for (const s of this._schedulesFor(d, list)) {
      const mine = this._segmentsToday(s).map(([a, b]) => ({ a, b, s }));
      if (!skips.includes(s.id)) { out.push(...mine); continue; }
      for (const m of mine) out = out.flatMap((x) => [{ ...x, b: Math.min(x.b, m.a) }, { ...x, a: Math.max(x.a, m.b) }].filter((y) => y.b > y.a));
    }
    return out;
  },

  _timeline() {
    const ds = this.data.devices;
    if (!ds.length) return "";
    const now = this._haNow(), nowH = now.getHours() + now.getMinutes() / 60;
    const rows = ds.map((d) => {
      const zi = this.data.settings.zero_import_device === d.device_id;
      // the schedule set in the maker's app: in place of HomePower's while it only watches, else under it (as on the Plan tab)
      const app = this._appPlan(d), own = app && this._ankerRuns(d) ? [] : this.data.schedules;
      const segs = this._spansFor(d, own).map(({ a, b, s }) => `<div class="seg" title="${esc(s.id)}: ${s.start}–${s.end}" style="left:${(a / 24) * 100}%;width:${((b - a) / 24) * 100}%;background:${MODES[s.mode].color};color:${U.onFill(MODES[s.mode].color)}">${b - a > 2 ? esc(s.id) : ""}</div>`);
      return `<div class="row"><div class="nm" title="${esc(d.name)}">${esc(d.name)}</div><div class="bar ${zi ? "zi" : ""}">${app ? this._appToday(app) : ""}${segs.join("")}<div class="now" style="left:${(nowH / 24) * 100}%"></div></div></div>`;
    }).join("");
    const total = ds.length > 1 ? this._chargeTotalRow(ds, nowH) : "";
    const ticks = `<div class="axis"><div></div><div><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>24:00</span></div></div>`;
    const legend = `<div class="legend">${Object.entries(MODES).map(([k, m]) => `<span><i class="sw" style="background:${m.color}"></i>${m.label}</span>`).join("")}${this.data.settings.zero_import_device ? `<span><i class="sw" style="background:repeating-linear-gradient(45deg,#cbd5e1,#cbd5e1 3px,#93b4f5 3px,#93b4f5 6px)"></i>${_t("charts.zero_import_when_no_schedule_applies")}</span>` : ""}<span><i class="sw" style="background:var(--primary-text-color);width:3px"></i>${_t("charts.now")}</span></div>`;
    return `<div class="tl">${rows}${total}${ticks}</div>${legend}`;
  },

  // The charging power planned for today across every battery, as the rows above show it (#620): where one of HomePower's
  // schedules applies, the highest priority's power (none set: the battery's most, as the engine does; a total shared across
  // batteries counted once, up to what they can take; solar-only charging has no figure, so it is left out); elsewhere the power of the maker's app's
  // charging slot (one with no limit: the battery's most). Each stretch is a bar with its sum; a gap is no charging.
  _chargeTotal(ds) {
    const h = (t) => { const [x, y] = t.split(":").map(Number); return x + y / 60; }, day = (this._haNow().getDay() + 6) % 7;
    const per = ds.map((d) => {
      const app = this._appPlan(d), own = app && this._ankerRuns(d) ? [] : this.data.schedules;
      const ownSpans = this._spansFor(d, own);
      const appSpans = !app ? [] : this._appDaySlots(app, day).map((sl) => ({ a: h(sl.start), b: h(sl.end), sl }));
      return { d, ownSpans, appSpans };
    });
    const cuts = [...new Set([0, 24, ...per.flatMap((p) => [...p.ownSpans, ...p.appSpans].flatMap((x) => [x.a, x.b]))])].sort((x, y) => x - y);
    const out = [];
    for (let i = 0; i + 1 < cuts.length; i++) {
      const a = cuts[i], b = cuts[i + 1], mid = (a + b) / 2, shared = new Map();
      let w = 0, app = 0;
      for (const { d, ownSpans, appSpans } of per) {
        const s = ownSpans.filter((x) => x.a <= mid && mid < x.b).map((x) => x.s).at(-1);
        if (s) {
          if (s.mode !== "charge" || s.source === "solar") continue;
          if (s.total_power_w) { shared.set(s, (shared.get(s) || 0) + (d.max_charge_w || Infinity)); continue; }
          const want = s.power_w ?? d.max_charge_w ?? 0;
          w += d.max_charge_w ? Math.min(want, d.max_charge_w) : want;
          continue;
        }
        const sl = appSpans.find((x) => x.a <= mid && mid < x.b);
        if (sl && sl.sl.mode === "charge") app += sl.sl.power_w || d.max_charge_w || 0;     // (no limit set, as an EcoFlow task may have: the battery's most, #626)
      }
      for (const [s, most] of shared) w += Math.min(s.total_power_w, most);     // (never more than its batteries can take, as the engine shares it, #936)
      w = Math.min(w, this.data.settings.total_charge_limit_w || Infinity) + app;     // (the total charge limit holds for HomePower's own, #1151)
      if (w > 0 && out.length && out.at(-1).w === w && out.at(-1).b === a) out.at(-1).b = b;
      else if (w > 0) out.push({ a, b, w });
    }
    return out;
  },

  _chargeTotalRow(ds, nowH) {
    const hhmm = (x) => { const m = Math.round(x * 60); return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`; };
    const c = MODES.charge.color, segs = this._chargeTotal(ds).map(({ a, b, w }) => `<div class="seg" title="${_t("charts.total_charging_at", { p0: hhmm(a), p1: hhmm(b), p2: fmtW(w) })}" style="left:${(a / 24) * 100}%;width:${((b - a) / 24) * 100}%;background:${c};color:${U.onFill(c)}">${b - a > 1.5 ? fmtW(w) : ""}</div>`).join("");
    return `<div class="row" data-total><div class="nm" title="${_t("charts.total_charging_hint")}"><b>${_t("charts.total_charging")}</b></div><div class="bar">${segs}<div class="now" style="left:${(nowH / 24) * 100}%"></div></div></div>`;
  },

  };
};
