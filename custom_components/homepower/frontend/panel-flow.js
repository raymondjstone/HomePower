/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   The Flow tab: the house in the middle, the grid, solar and each battery around it, joined by lines whose dots move the way
   the power is flowing (faster for more power), with the live figures on them.
   The page itself is drawn once (its layout depends only on which batteries there are); each update then only changes the
   figures, colours and speeds in place, so the moving dots never jump back to the start. */
export default (U) => {
  const { esc, fmtW, _t, en } = U;
  const IDLE = 20, DASH = 20;
  // Wide: grid, house and solar in a row with the batteries below. Narrow (a phone): grid and solar above the house, so the
  // circles stay big enough to read.
  // (UNDER: the room added below the batteries for sockets powered from a battery's backup sockets)
  const WIDE = { W: 800, H: 410, R: 66, HOUSE: [400, 100], GRID: [105, 100], SOLAR: [695, 100], BAT_Y: 340, SPAN: 620, STEP: 220, SOCK_ROW: 140, SOCK_Y: 60, SOCK_R: 54, UNDER: 150 };
  const TALL = { W: 400, H: 560, R: 56, HOUSE: [200, 250], GRID: [78, 80], SOLAR: [322, 80], BAT_Y: 470, SPAN: 300, STEP: 120, SOCK_ROW: 0, SOCK_Y: 52, SOCK_R: 44, UNDER: 120 };
  // a phone with sockets: the sockets in a row at the top, grid and solar beside the house below them
  const TALL_SOCK = { H: 575, HOUSE: [200, 265], GRID: [64, 265], SOLAR: [336, 265], BAT_Y: 485 };
  // a straight line between two circles, from edge to edge, with its label just beside the middle
  const edge = (a, b, ra, rb) => {
    const dx = b[0] - a[0], dy = b[1] - a[1], len = Math.hypot(dx, dy) || 1, ux = dx / len, uy = dy / len;
    const p = [a[0] + ux * ra, a[1] + uy * ra], q = [b[0] - ux * rb, b[1] - uy * rb];
    return { d: `M${p[0].toFixed(1)},${p[1].toFixed(1)} L${q[0].toFixed(1)},${q[1].toFixed(1)}`, mid: [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2 - (Math.abs(uy) > 0.3 ? 0 : 22)] };
  };
  return {
  // Where everything sits (viewBox units): the same numbers place the SVG lines and the HTML circles over them.
  _flowLayout() {
    const ds = this.data.devices || [], n = ds.length, solar = this._flowHasSolar();
    const w = this.clientWidth || 0, G0 = w && w < 640 ? TALL : WIDE, SK = this._flowSocketKeys(G0 === TALL ? 4 : 8, G0 === TALL ? 2 : 3);
    const socks = SK.top, kids = ds.flatMap((d) => SK.under[d.device_id] || []);
    // with sockets, a row of them above the house (everything else moves down to make room), joined to the house's top
    // (on a phone the grid and solar then sit beside the house, so the lines up to the sockets pass clear of them)
    const OY = socks.length ? G0.SOCK_ROW : 0, down = (p) => [p[0], p[1] + OY];
    const G1 = !socks.length ? G0 : G0 === TALL ? { ...TALL, ...TALL_SOCK }
      : { ...G0, H: G0.H + OY, HOUSE: down(G0.HOUSE), GRID: down(G0.GRID), SOLAR: down(G0.SOLAR), BAT_Y: G0.BAT_Y + OY };
    // more than six batteries on a phone: every other one a row lower (LOW), or their circles would overlap (#787)
    const tall = G0 === TALL, two = tall && n > 6, span = Math.min(G0.SPAN, G0.STEP * (n - 1)), step = n > 1 ? span / (n - 1) : span;
    const { R, HOUSE, BAT_Y } = G1, HR = R + 8, r = n > 1 ? Math.max(30, Math.min(R, step * (two ? 0.9 : 0.46))) : R;    // never wider than the gap between batteries
    const LOW = two ? 2 * r + 34 : 0;                                       // (room for the label over each one of the lower row)
    // a row below the batteries for their own sockets (KLOW: every other one a row lower, where one row has no room for them)
    const q = kids.length, rk = Math.max(22, Math.min(G1.SOCK_R - 4, ((G1.W - 40) / q) * 0.4)), KLOW = (G1.W - 40) / q < 2 * rk ? 2 * rk + 6 : 0;
    const G = { ...G1, H: G1.H + LOW + (q ? G0.UNDER + KLOW : 0) };
    const bats = ds.map((d, i) => ({ d, i, x: n === 1 ? HOUSE[0] : HOUSE[0] - span / 2 + step * i, y: BAT_Y + (i % 2 ? LOW : 0), r }));
    const lines = [{ key: "grid", ...edge(G.GRID, HOUSE, R, HR) }];
    if (solar) lines.push({ key: "solar", ...edge(G.SOLAR, HOUSE, R, HR) });
    for (const b of bats) {
      const ex = HOUSE[0] + (n > 1 ? ((b.i - (n - 1) / 2) * Math.min(26, 70 / (n - 1))) : 0), ey = HOUSE[1] + HR - 4;
      const sy = b.y - b.r, bend = (sy - ey) * 0.45, c1 = [b.x, sy - bend], c2 = [ex, ey + bend];
      // the label sits on the curve's middle (t = 0.5 of the cubic); with many batteries the lines are close together there:
      // nearer its battery, every other one at another height, so none covers the next (#787)
      const t = two ? (b.i % 2 ? 0.09 : 0.2) : n < (tall ? 2 : 6) ? 0.5 : n < 4 ? 0.3 : n === 4 ? 0.2 : b.i % 2 ? 0.42 : 0.15, u = 1 - t;
      const on = (k) => u * u * u * [b.x, sy][k] + 3 * u * u * t * c1[k] + 3 * u * t * t * c2[k] + t * t * t * [ex, ey][k], mx = on(0), my = on(1);
      lines.push({ key: "bat:" + b.d.device_id, d: `M${b.x},${sy} C${c1[0]},${c1[1]} ${c2[0]},${c2[1]} ${ex},${ey}`, mid: [mx, my] });
    }
    // a battery's own panels: a line from the Solar circle into the battery, carrying what they make. Their power goes into
    // the battery first (charging it, or out through its line into the house), so without this line solar charging a battery
    // moved nothing on the chart. The curve drops from the bottom of the Solar circle and comes into the battery from its
    // solar side, so it passes below the house, not through it. (Its figure is in the battery's circle: no label.)
    if (solar) for (const b of bats) if (this._flowPvBat(b.d.device_id)) {
      const sg = Math.sign(G.SOLAR[0] - b.x) || 1, ax = Math.sin(0.75) * sg, ay = -Math.cos(0.75);      // 43° off the battery's top
      const s0 = [G.SOLAR[0], G.SOLAR[1] + R], e = [b.x + ax * b.r, b.y + ay * b.r], drop = (e[1] - s0[1]) * 0.55;
      const c1 = [s0[0], s0[1] + drop], c2 = [e[0] + ax * drop * 0.7, e[1] + ay * drop * 0.7], f = (v) => v.toFixed(1);
      lines.push({ key: "pv:" + b.d.device_id, d: `M${f(s0[0])},${f(s0[1])} C${f(c1[0])},${f(c1[1])} ${f(c2[0])},${f(c2[1])} ${f(e[0])},${f(e[1])}`, mid: [0, 0], nolabel: true });
    }
    // on a phone with sockets the grid and solar sit right beside the house: no room for a label between (their figures are
    // in their circles)
    if (G0 === TALL && socks.length) for (const l of lines) if (l.key === "grid" || l.key === "solar") l.nolabel = true;
    const m = socks.length, rs = Math.max(24, Math.min(G.SOCK_R, ((G.W - 40) / m) * 0.4));
    const sock = socks.map((k, i) => ({ ...k, x: 20 + ((G.W - 40) * (i + 0.5)) / m, y: G0.SOCK_Y, r: rs }));
    for (const k of sock) {
      const sx = HOUSE[0] + (m > 1 ? (((sock.indexOf(k)) - (m - 1) / 2) * Math.min(22, 70 / (m - 1))) : 0), sy = HOUSE[1] - HR + 4;
      const ey = k.y + k.r, bend = (sy - ey) * 0.45, c1 = [sx, sy - bend], c2 = [k.x, ey + bend];
      const mx = (sx + 3 * c1[0] + 3 * c2[0] + k.x) / 8, my = (sy + 3 * c1[1] + 3 * c2[1] + ey) / 8;
      // a label on each line where there is room for one (the figure is in the socket's circle anyway)
      lines.push({ key: "sock:" + k.key, d: `M${sx},${sy} C${c1[0]},${c1[1]} ${c2[0]},${c2[1]} ${k.x},${ey}`, mid: [mx, my], nolabel: G0 === TALL || m > 6 });
    }
    // sockets on a battery's backup sockets: a row below the batteries (in the batteries' order, so each sits under or near
    // its own), each joined to the bottom of its battery, the power going from the battery to the socket
    const ky = BAT_Y + LOW + G0.UNDER;
    // under its own battery where they fit (side by side, centred on it); else spread evenly across the width
    const gap = 2 * rk + 14, near = kids.map((k) => {
      const b = bats.find((x) => x.d.device_id === k.parent), mine = kids.filter((x) => x.parent === k.parent);
      return b.x + (mine.indexOf(k) - (mine.length - 1) / 2) * gap;
    });
    const fits = near.every((x, i) => x - rk >= 10 && x + rk <= G.W - 10 && (i === 0 || x - near[i - 1] >= 2 * rk + 6));
    const under = kids.map((k, i) => ({ ...k, x: fits ? near[i] : 20 + ((G.W - 40) * (i + 0.5)) / q, y: ky + (!fits && i % 2 ? KLOW : 0), r: rk }));
    for (const k of under) {
      const b = bats.find((x) => x.d.device_id === k.parent), mine = under.filter((x) => x.parent === k.parent), j = mine.indexOf(k);
      const sx = b.x + (mine.length > 1 ? (j - (mine.length - 1) / 2) * Math.min(16, 40 / (mine.length - 1)) : 0), sy = b.y + b.r - 4;
      const ey = k.y - k.r, bend = (ey - sy) * 0.45, c1 = [sx, sy + bend], c2 = [k.x, ey - bend];
      const mx = (sx + 3 * c1[0] + 3 * c2[0] + k.x) / 8, my = (sy + 3 * c1[1] + 3 * c2[1] + ey) / 8;
      lines.push({ key: "sock:" + k.key, d: `M${sx},${sy} C${c1[0]},${c1[1]} ${c2[0]},${c2[1]} ${k.x},${ey}`, mid: [mx, my], nolabel: G0 === TALL || q > 4 || mine.length > 2 });
    }
    return { bats, lines, solar, G, sock: [...sock, ...under] };
  },

  // The Flow chart's branches, from the sockets' settings (so the page is drawn again only when they change): `top`, out of
  // the house (each socket by its name, its location under it, then "Unallocated": the house's use the sockets do not measure, there
  // whenever any socket is), and `under`, by battery, the ones powered from that battery's backup sockets. A socket feeding
  // a battery is not one: that is the battery's charging, not the house's use. The keys are the backend's (core/sockets.py
  // branch_key); one powered from a battery no longer in HomePower is drawn from the house, as the backend counts it.
  // Past `most` branches (`mostUnder` under one battery) the rest share one circle ("3 more"), so the circles stay big enough
  // to read; which ones depends only on the order the sockets were added, so the chart does not jump about.
  _flowSocketKeys(most = 8, mostUnder = 3) {
    // (a battery whose backup sockets power the house: the sockets on them are the house's, drawn from the house)
    const bats = new Set((this.data.devices || []).filter((d) => !d.backup_powers_house).map((d) => d.device_id)), all = [...(this.data.sockets || []), ...(this.data.meter_circuits || [])];    // (a meter's circuits are sockets too)
    const seen = new Set(), lists = { "": [] };
    // each socket by its name, in the order they were added, those in the same location pulled together (at the place
    // the first of them has)
    const first = new Map(), spot = (s) => s.group ? "g:" + s.group.toLowerCase() : "s:" + s.socket_id;
    all.forEach((s, i) => { if (!first.has(spot(s))) first.set(spot(s), i); });
    const ordered = all.map((s, i) => ({ s, i })).sort((a, b) => (first.get(spot(a.s)) - first.get(spot(b.s))) || (a.i - b.i)).map((x) => x.s);
    for (const s of ordered) {
      if (s.feeds_battery) continue;
      const parent = s.parent && bats.has(s.parent) ? s.parent : "";
      const own = "s:" + s.socket_id, key = parent ? `b:${parent}:${own}` : own;
      if (seen.has(key)) continue;
      seen.add(key);
      (lists[parent] = lists[parent] || []).push({ key, parent, name: s.name, where: s.group || "", icon: s.icon || "mdi:power-socket-uk", members: [key] });
    }
    const fold = (list, n, key, parent) => list.length <= n ? list : [...list.slice(0, n - 1),
      { key, parent, name: _t("flow.n_more", { n: list.length - n + 1 }), icon: "mdi:power-socket-uk", members: list.slice(n - 1).flatMap((k) => k.members) }];
    const top = fold(lists[""], most, "more", "");
    if (all.length) top.push({ key: "other", parent: "", name: _t("flow.unallocated"), icon: "mdi:help-circle-outline", members: ["other"] });
    const under = {};
    for (const [p, list] of Object.entries(lists)) if (p) under[p] = fold(list, mostUnder, "b:" + p + ":more", p);
    return { top, under };
  },

  // Solar is shown once any battery has panels, or solar from another inverter is measured (a smart meter, an Anker battery's
  // paired meter); it then stays, so the page is not redrawn when the sun goes down.
  // (A battery's own panels are part of that battery: in its circle and its line into the house. The Solar circle is solar
  // from other inverters, shown once one is measured.)
  _flowHasSolar() {
    if (!this._flowSolar) this._flowSolar = this.live.solar_ext_w != null
      || (this.data.devices || []).some((d) => this._flowPvBat(d.device_id));   // or a battery's own panels
    return this._flowSolar;
  },

  // Whether this battery has its own panels: once they have been seen making power, for good (so the page is not redrawn
  // when the sun goes down).
  _flowPvBat(id) {
    const seen = this._flowPvSeen || (this._flowPvSeen = new Set()), d = (this.live.devices || {})[id];
    if (d && d.online && (d.pv_w || 0) >= IDLE) seen.add(id);
    return seen.has(id);
  },

  _flowView() {
    const ds = this.data.devices || [];
    if (!ds.length) {
      return `<div class="card empty"><ha-icon icon="mdi:home-lightning-bolt-outline"></ha-icon><h3>${_t("flow.no_batteries_yet")}</h3>
        ${_t("flow.add_a_battery_to_see_how")}<button class="btn pri" data-act="add-battery"><ha-icon icon="mdi:plus"></ha-icon>${_t("flow.add_battery")}</button></div>`;
    }
    const L = this._flowLayout(), { W, H, R, HOUSE, GRID, SOLAR } = L.G;
    this._flowLayoutNow = L;                       // which circles the sockets have (the figures are put in by _flowPatch)
    const pos = (x, y) => `left:${(x / W) * 100}%;top:${(y / H) * 100}%`;
    const size = (r) => "width:" + ((2 * r) / W) * 100 + "%";        // CSS, never text
    // (beside: drawn next to the circle's icon, on its row: a battery's socket icon)
    const node = (id, x, y, r, icon, label, extra = "", attrs = "", css = "", beside = "") => `<div class="fnode" id="fn-${id}" style="${pos(x, y)};${size(r)}${css}"${attrs}>
      <div class="fcirc"><span class="ficons"><ha-icon icon="${icon}"></ha-icon>${beside}</span><b class="fv">–</b><span class="fs">${label}</span>${extra}</div></div>`;
    const paths = L.lines.map((l) => `<path class="ftrack" d="${l.d}"/><path class="fglow" data-k="${esc(l.key)}" d="${l.d}"/><path class="fdots" data-k="${esc(l.key)}" d="${l.d}" stroke-dasharray="0 ${DASH}"/>`).join("");
    const labels = L.lines.filter((l) => !l.nolabel).map((l) => `<div class="flbl" data-k="${esc(l.key)}" style="${pos(l.mid[0], l.mid[1])}"></div>`).join("");
    const bats = L.bats.map((b) => node(`bat-${slugId(b.d.device_id)}`, b.x, b.y, b.r, "mdi:home-battery", esc(b.d.name),
      `<span class="fp">–</span><div class="fsoc"><i style="background:${this._color(b.i)}"></i></div>`, this._histAttr("flow"), `;--bc:${this._color(b.i)}`,
      `<span class="fsock" hidden><ha-icon icon="mdi:power-socket-uk"></ha-icon></span>`)).join("");      // its own socket on (#312): set by _flowPatch
    return `<div class="card flowcard"><h2><ha-icon icon="mdi:home-lightning-bolt-outline"></ha-icon>${_t("flow.power_flow")} <span class="sub" id="fage" style="font-weight:400;font-size:13px">${_t("flow.live")}</span></h2>
      <div class="flow" style="aspect-ratio:${W}/${H};max-width:max(min(100%, 600px), min(1400px, calc((100vh - 240px) * ${(W / H).toFixed(3)})))" role="group" aria-label="${_t("flow.live_power_flow_between_the_grid", { p0: L.solar ? _t("flow.solar_comma") : "", p1: L.sock.length ? _t("flow.and_out_to_the_sockets") : "" })}">
        <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" aria-hidden="true">${paths}</svg>
        ${node("grid", GRID[0], GRID[1], R, "mdi:transmission-tower", _t("flow.grid"), "", this._histAttr("grid"))}
        ${node("house", HOUSE[0], HOUSE[1], R + 8, "mdi:home", _t("flow.house"))}
        ${L.solar ? node("solar", SOLAR[0], SOLAR[1], R, "mdi:solar-power", _t("flow.solar"), `<span class="fp"></span>`, this._histAttr("solar")) : ""}
        ${bats}${L.sock.map((k) => node(sockId(k.key), k.x, k.y, k.r, esc(k.icon), esc(k.name), k.where ? `<span class="fp fw">${esc(k.where)}</span>` : "", "", ";--bc:var(--secondary-text-color, #6b7280)")).join("")}${labels}
      </div>
      <div class="fsum" id="fsum" aria-live="polite"></div></div>`;
  },

  // This moment's figures (W): + means power moving along the line towards the house.
  _flowNow() {
    const ds = this.data.devices || [];
    const grid = this._gridW();
    const bats = ds.map((d) => { const r = this._reading(d); return { d, r, w: r.online && !r.waiting && r.power != null ? r.power : null }; });
    // the Solar circle: solar from other inverters (measured by a meter). A battery's own panels are in its own line.
    const pv = this.live.solar_ext_w != null ? this.live.solar_ext_w : null;
    // what each battery's backup port gives the sockets on it: part of the battery's power that never reaches the house
    const sf = this.live.socket_flow, socks = {}, port = {};
    for (const b of (sf && sf.branches) || []) if (b.parent && b.w != null) port[b.parent] = (port[b.parent] || 0) + b.w;
    // each battery's line into the house: what it puts out on its AC side (its own solar and its battery together: what it
    // says, else its solar less its charging; weak solar its inverter cannot start on is then not counted), less what its
    // backup port gives the sockets on it, where that is in it (a STREAM 5000's own AC figure, onGridPwr, is its grid side only,
    // #318; a Solarbank's 10006 includes its port, #320). + towards the house.
    for (const b of bats) {
      const lv = b.r.lv || {};
      b.pv = lv.online && lv.pv_w != null ? lv.pv_w : null;
      const ac = lv.ac_w != null ? lv.ac_w : b.w == null ? null : (b.pv || 0) - b.w;
      const portIn = !(lv.ac_w != null && lv.ac_port_apart);
      b.toHouse = ac == null ? null : ac - (portIn ? port[b.d.device_id] || 0 : 0);
    }
    let house = this.live.house_w;
    const est = new Set(), guessed = new Set(((sf && sf.branches) || []).filter((b) => b.est).map((b) => b.key));     // worked out, not read (#556)
    // (other inverters' solar never below 0 here, as in the backend's figure: a standby draw is not the house's use)
    if (house == null && grid != null) house = Math.max(0, grid + bats.reduce((a, b) => a + (b.toHouse || 0), 0) + Math.max(0, pv || 0));
    if (sf) {
      const by = Object.fromEntries((sf.branches || []).map((b) => [b.key, b.w]));
      by.other = sf.other_w;
      // each circle drawn: its branch's figure, or the sum of those it stands for (none when none of them has a reading)
      for (const k of (this._flowLayoutNow || {}).sock || []) {
        const vals = k.members.map((m) => by[m]).filter((v) => v != null);
        if (k.members.some((m) => guessed.has(m))) est.add(k.key);
        socks[k.key] = vals.length ? vals.reduce((a, b) => a + b, 0) : null;
      }
    }
    // the Solar circle's figure: all the solar now, the batteries' own panels included (their part flows through their own lines)
    const own = bats.reduce((a, b) => a + Math.max(0, b.pv || 0), 0);
    const pvAll = pv == null && !bats.some((b) => b.pv != null) ? null : Math.max(0, pv || 0) + own;
    return { grid, pv, pvAll, own, house, bats, socks, est, over: !!(sf && sf.over), measured: sf ? sf.measured_w : null };
  },

  _flowPatch() {
    const root = this.shadowRoot, box = root.querySelector(".flow");
    if (!box) return;
    const f = this._flowNow(), lines = {};
    const set = (id, v, s) => { const n = root.getElementById("fn-" + id); if (!n) return n; n.querySelector(".fv").textContent = v; if (s != null) n.querySelector(".fs").textContent = s; return n; };
    // grid: + importing flows grid -> house
    const g = set("grid", f.grid == null ? "–" : fmtW(Math.abs(f.grid)), f.grid == null ? _t("flow.no_reading") : Math.abs(f.grid) < IDLE ? _t("flow.balanced") : f.grid > 0 ? _t("flow.importing") : _t("flow.exporting"));
    lines.grid = { w: f.grid, col: f.grid > 0 ? U.INK.err : U.INK.charge };
    if (g) g.classList.toggle("off", f.grid == null);
    set("house", f.house == null ? "–" : fmtW(f.house), _t("flow.house"));
    if (root.getElementById("fn-solar")) {      // all solar; the line carries only other inverters' (a battery's own goes through its line)
      const sn = set("solar", f.pvAll == null ? "–" : fmtW(f.pvAll), _t("flow.solar"));
      if (sn) sn.querySelector(".fp").textContent = f.own >= IDLE ? _t("flow.in_the_batteries", { w: fmtW(f.own) }) : "";   // the batteries' own panels' part
      lines.solar = { w: f.pv, col: "var(--hp-solar)" };
    }
    for (const b of f.bats) {
      const lv = b.r.lv || {}, soc = b.r.soc;
      const n = set(`bat-${slugId(b.d.device_id)}`, soc != null && b.r.online ? `${Math.round(soc)}%` : b.r.online ? "–" : _t("flow.offline"), b.d.name);
      if (n) {
        n.querySelector(".fp").textContent = (b.r.waiting ? _t("flow.waiting") : !b.r.online ? "" : b.w == null ? _t("flow.no_reading_2") : Math.abs(b.w) < IDLE ? _t("flow.idle") : b.w > 0 ? _t("flow.charging") : _t("flow.discharging"))
          + (b.pv != null && b.pv >= IDLE ? ` · ${_t("flow.solar_w", { w: fmtW(b.pv) })}` : "")     // its own panels, part of this battery
          // and how much of it its inverter passes on, when that is less (what it loses, and weak solar it cannot start on)
          + (b.pv != null && b.pv >= IDLE && lv.pv_used_w != null && b.pv - lv.pv_used_w >= IDLE ? ` ${_t("flow.used", { p0: fmtW(lv.pv_used_w) })}` : "");
        n.classList.toggle("off", !b.r.online);
        const bar = n.querySelector(".fsoc i"); if (bar) bar.style.width = `${Math.max(0, Math.min(100, soc || 0))}%`;
        const sockTip = b.r.online ? this._socketTip(lv) : "", sock = n.querySelector(".fsock");    // its own socket on (#312, #316)
        if (sock) { sock.hidden = !sockTip; sock.title = sockTip; sock.setAttribute("aria-label", sockTip); }
        n.title = `${b.d.name}: ${soc != null ? Math.round(soc) + "% · " : ""}${b.w == null ? (b.r.online ? _t("flow.no_power_reading") : _t("flow.offline_2")) : Math.abs(b.w) < IDLE ? _t("flow.idle") : (b.w > 0 ? _t("flow.charging_w", { w: fmtW(Math.abs(b.w)) }) : _t("flow.discharging_w", { w: fmtW(Math.abs(b.w)) }))}${lv.temp_c != null ? ` · ${lv.temp_c.toFixed(0)}°C` : ""}${sockTip ? " · " + sockTip : ""}`;
      }
      // a battery discharging (-) sends power towards the house
      // (less what its backup port gives the sockets on it: that is drawn on their own lines, not counted into the house too)
      lines["bat:" + b.d.device_id] = { w: b.toHouse, col: b.toHouse != null && b.toHouse < 0 ? U.INK.charge : U.INK.discharge };
      lines["pv:" + b.d.device_id] = { w: b.pv, col: "var(--hp-solar)" };        // its own panels, from the Solar circle into it
    }
    // sockets: power going out of the house to each (+ from the house towards the socket)
    for (const [key, w] of Object.entries(f.socks || {})) {
      const about = f.est.has(key), n = set(sockId(key), w == null ? "–" : (about ? "~" : "") + fmtW(w));
      if (n) { n.classList.toggle("off", w == null); const wh = n.querySelector(".fp"); n.title = `${n.querySelector(".fs").textContent}${wh ? " (" + wh.textContent + ")" : ""}: ${w == null ? _t("flow.no_reading_2") : fmtW(w)}${about ? " · " + _t("flow.estimated") : ""}${key === "other" ? _t("flow.the_house_s_use_the_sockets") : ""}`; }
      lines["sock:" + key] = { w, col: "var(--secondary-text-color, #6b7280)" };
    }
    const reduce = this._flowReduced();
    this._flowSpeed = {};
    for (const p of root.querySelectorAll(".fdots, .fglow")) {
      const l = lines[p.dataset.k] || { w: null }, on = l.w != null && Math.abs(l.w) >= IDLE;
      const a = on ? Math.min(1, Math.sqrt(Math.abs(l.w) / 6000)) : 0;      // 0..1: how strong this flow is
      p.style.stroke = on ? l.col : "";
      p.classList.toggle("on", on);
      if (p.classList.contains("fdots")) {
        p.style.strokeWidth = on ? (4 + 6 * a).toFixed(1) : "";
        // viewBox units per second. With reduced motion asked for (Windows' "Animation effects" off sets it) the dots still
        // move, so the page never reads as frozen, but at one calm pace: direction only, not strength.
        this._flowSpeed[p.dataset.k] = on ? Math.sign(l.w) * (reduce ? 18 : 28 + 150 * a) : 0;
      } else p.style.strokeWidth = on ? (10 + 14 * a).toFixed(1) : "";
    }
    for (const el of root.querySelectorAll(".flbl")) {
      const l = lines[el.dataset.k] || { w: null }, on = l.w != null && Math.abs(l.w) >= IDLE;
      el.textContent = on ? fmtW(Math.abs(l.w)) : "";
      el.style.borderColor = on ? l.col : "";
      el.classList.toggle("on", on);
    }
    this._flowSummary(f);
    // how fresh the figures are: each control cycle sends new ones (about every 10 s). None for a while (Home Assistant busy,
    // the connection lost, a control cycle that cannot finish): said, so old figures are never taken for live ones
    const age = root.getElementById("fage");
    if (age) {
      const s = Math.round((Date.now() - (this._liveAt || 0)) / 1000), late = !this._liveAt || s > 30;
      age.textContent = !this._liveAt ? _t("flow.waiting_for_the_first_update") : late ? _t("flow.last_update_ago", { p0: s < 120 ? s + " s" : _t("panel.min", { p0: Math.round(s / 60) }) }) : _t("flow.live");
      age.style.color = late ? "var(--hp-warn)" : "";
    }
    this._flowStart();
  },

  // Where the house's power is coming from right now, and where any spare is going.
  _flowSummary(f) {
    const el = this.shadowRoot.getElementById("fsum");
    if (!el) return;
    // into the house from the batteries (their own solar included), and out of the house into them (not their own solar)
    const dis = f.bats.reduce((a, b) => a + (b.toHouse != null && b.toHouse > 0 ? b.toHouse : 0), 0);
    // what goes from the house into a battery is charging only up to what it charges at: the rest passes through it to the
    // sockets on its backup port (a battery putting out less than they draw takes the difference from the house)
    let chg = 0, thru = 0;
    for (const b of f.bats) {
      if (b.toHouse == null || b.toHouse >= 0) continue;
      const c = Math.min(-b.toHouse, Math.max(0, b.w || 0));
      chg += c; thru += -b.toHouse - c;
    }
    const imp = f.grid > 0 ? f.grid : 0, exp = f.grid < 0 ? -f.grid : 0, pv = f.pv > 0 ? f.pv : 0;
    const parts = [[imp, _t("flow.grid"), U.INK.err], [dis, _t("flow.batteries"), U.INK.discharge], [pv, _t("flow.solar"), "var(--hp-solar)"]].filter((x) => x[0] >= IDLE);
    const tot = parts.reduce((a, x) => a + x[0], 0);
    const bar = tot ? `<div class="fbar">${parts.map(([v, n, c]) => `<i style="width:${((v / tot) * 100).toFixed(1)}%;background:${c}" title="${n} ${fmtW(v)}"></i>`).join("")}</div>` : "";
    const sw = (c) => `<i class="sw" style="background:${c}"></i>`;
    const from = parts.length ? `${_t("flow.power_in", { p0: parts.map(([v, n, c]) => `<span class="fsi">${sw(c)}${n} <b>${fmtW(v)}</b> (${Math.round((v / tot) * 100)}%)</span>`).join(" ") })}` : f.grid == null && chg + thru >= IDLE ? _t("flow.power_in_not_known") : _t("flow.nothing_flowing_in_right_now");
    const to = [chg >= IDLE ? `<span class="fsi">${_t("flow.charging_batteries", { p0: sw(U.INK.charge) })} <b>${fmtW(chg)}</b></span>` : "",
      thru >= IDLE ? `<span class="fsi">${_t("flow.through_a_battery_to_its_backup", { p0: sw(U.INK.charge) })} <b>${fmtW(thru)}</b></span>` : "", exp >= IDLE ? `<span class="fsi">${sw(U.INK.charge)}${_t("flow.exporting_lc")} <b>${fmtW(exp)}</b></span>` : ""].filter(Boolean);
    const sk = f.measured != null ? `<span class="fsi">${_t("flow.sockets")} <b>${fmtW(f.measured)}</b></span>${f.socks && f.socks.other != null ? `<span class="fsi">${_t("flow.unallocated")} <b>${fmtW(f.socks.other)}</b></span>` : ""}` : "";
    el.innerHTML = `${bar}<div class="legend"><span>${from}</span>${f.house != null ? `<span class="fsi">${_t("flow.house_using")} <b>${fmtW(f.house)}</b></span>` : ""}${sk}${to.length ? `<span>${_t("flow.going_to", { p0: to.join(" ") })}</span>` : ""}</div>`
      + (f.over ? `<p class="hint" style="font-size:12px;color:var(--hp-warn);margin:6px 0 0">${_t("flow.the_sockets_add_up_to_more")}</p>` : "");
  },

  _flowReduced() {
    try { return !!(globalThis.matchMedia && globalThis.matchMedia("(prefers-reduced-motion: reduce)").matches); } catch (e) { return false; }
  },

  // Moves the dots: each line's dash offset advances by its speed, so a change of speed carries on smoothly from where it is.
  _flowStart() {
    if (this._flowRaf || typeof requestAnimationFrame !== "function") return;
    this._flowOff = this._flowOff || {};
    let last = performance.now();
    const step = (t) => {
      const dots = this.isConnected && this.tab === "flow" ? this.shadowRoot.querySelectorAll(".fdots") : [];
      if (!dots.length) { this._flowRaf = null; return; }       // left the tab or the page: stop until shown again
      const dt = Math.min(0.1, (t - last) / 1000); last = t;
      for (const p of dots) {
        const k = p.dataset.k, v = (this._flowSpeed || {})[k] || 0;
        if (!v) continue;
        this._flowOff[k] = (((this._flowOff[k] || 0) - v * dt) % DASH + DASH) % DASH;
        p.style.strokeDashoffset = this._flowOff[k].toFixed(2);
      }
      this._flowRaf = requestAnimationFrame(step);
    };
    this._flowRaf = requestAnimationFrame(step);
  },

  };
};

// A device id as an element id part (ids may hold characters an id selector would choke on).
// A socket branch's circle: every character but letters, digits and "-" written as _<hex>_, so no two branches ("g:a:b" and
// "g:a_3ab", say) ever share one.
function sockId(k) { return "sock-" + [...String(k)].map((c) => /[A-Za-z0-9-]/.test(c) ? c : "_" + c.codePointAt(0).toString(16) + "_").join(""); }
function slugId(s) { return String(s).replace(/[^A-Za-z0-9_-]/g, (c) => "_" + c.charCodeAt(0).toString(16)); }
