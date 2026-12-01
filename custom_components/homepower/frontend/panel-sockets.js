/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   Sockets: Home Assistant sensors that measure power used inside the house (smart plugs, sub-meters), added by hand and only
   ever read. Each shows what it draws now and its energy, share of the house's use and cost today; the Flow chart shows them
   taking power from the house. */
export default (U) => {
  const { esc, fmtW, slug } = U;
  const hint = (t) => `<span class="hint" style="font-size:12px;color:var(--secondary-text-color)">${t}</span>`;
  const kwh = (v) => v == null ? "–" : v >= 10 ? `${v.toFixed(1)} kWh` : `${v.toFixed(2)} kWh`;
  const ago = (s) => s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${Math.round(s / 3600)} h`;
  return {
  // The Sockets tab.
  _sockets() {
    const socks = this.data.sockets || [], live = (this.live && this.live.sockets) || {}, cur = esc((this.live && this.live.currency) || "£");
    const head = `<div class="bar-actions"><h2>Sockets</h2><button class="btn" data-act="add-socket"><ha-icon icon="mdi:plus"></ha-icon>Add socket</button></div>`;
    if (!socks.length) return head + `<div class="card empty"><ha-icon icon="mdi:power-socket-uk"></ha-icon><h3>No sockets yet</h3>A socket is a sensor Home Assistant already has that measures power used inside the house: a smart plug, a sub-meter or an appliance monitor. HomePower shows what each one draws on the Flow chart, and its energy, share of the house's use and cost each day. It only reads them, it never switches anything.<br><br><button class="btn pri" data-act="add-socket">Add a socket</button></div>`;
    const flow = (this.live && this.live.socket_flow) || null;
    const sum = flow ? `<div class="card" style="margin-bottom:12px"><div class="chips"><span class="chip">Sockets now <b>${fmtW(flow.measured_w)}</b></span>${flow.other_w != null ? `<span class="chip" title="The house's use the sockets do not measure: the house's figure less every socket's">Unallocated <b>${fmtW(flow.other_w)}</b></span>` : ""}${this.live.house_w != null ? `<span class="chip">House <b>${fmtW(this.live.house_w)}</b></span>` : ""}</div>
      ${flow.over ? `<p class="hint" style="font-size:13px;color:#b45309;margin:8px 0 0">The sockets add up to more than the house is using: two of them may measure the same thing (a plug on a sub-metered circuit), or one feeds a battery (tick "feeds a battery" on it).</p>` : ""}</div>` : "";
    const cards = socks.map((s) => {
      const r = live[s.socket_id] || {};
      const state = r.pending ? `<span class="chip">Waiting for the first reading</span>`
        : r.stale ? `<span class="chip warn">No update for ${ago(r.age_s || 0)}: not counted now</span>`
        : r.online ? `<span class="chip" style="color:var(--hp-ok)">Reading</span>` : `<span class="chip bad">No reading${r.error ? ": " + esc(r.error) : ""}</span>`;
      const chips = [`<span class="chip">Now <b>${fmtW(r.w)}</b></span>`, `<span class="chip">Today <b>${kwh(r.today_kwh)}</b></span>`];
      if (r.share != null) chips.push(`<span class="chip">${Math.round(r.share * 100)}% of the house today</span>`);
      if (r.today_cost != null) chips.push(`<span class="chip" title="${r.cost_part != null && r.cost_part < 0.99 ? `${Math.round(r.cost_part * 100)}% of today's energy had a known price` : "At the price of each moment"}">Cost today <b>${r.today_cost < 0 ? "−" : ""}${cur}${Math.abs(r.today_cost).toFixed(2)}</b></span>`);
      if (s.group) chips.push(`<span class="chip"><ha-icon icon="mdi:folder-outline" style="--mdc-icon-size:14px"></ha-icon>${esc(s.group)}</span>`);
      const from = s.parent && (this.data.devices || []).find((d) => d.device_id === s.parent && !d.backup_powers_house);
      if (from) chips.push(`<span class="chip" title="Run from this battery's own backup sockets"><ha-icon icon="mdi:home-battery" style="--mdc-icon-size:14px"></ha-icon>From ${esc(from.name)}</span>`);
      if (s.feeds_battery) chips.push(`<span class="chip" title="Its power is the battery's charging: kept out of the house's use">Feeds a battery</span>`);
      if (s.invert) chips.push(`<span class="chip">Reversed</span>`);
      return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="${esc(s.icon || "mdi:power-socket-uk")}"></ha-icon><b>${esc(s.name)}</b> ${state}</div>
        <div class="sub" style="font-size:13px;color:var(--secondary-text-color);margin-top:4px">${esc(s.entity)}</div>
        <div class="chips">${chips.join("")}</div>
        ${this._socketBars(r)}
        <div style="margin-top:12px"><button class="btn sm" data-act="edit-socket" data-id="${esc(s.socket_id)}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>Edit</button></div></div>`;
    }).join("");
    return head + sum + `<div class="grid g-cards">${cards}</div>`;
  },

  // Today by half hour, and the last 7 days, as small bar charts.
  _socketBars(r) {
    const slots = r.slots || [], days = r.days || [];
    if (!slots.some((x) => x > 0) && !days.some((d) => d.kwh > 0)) return "";
    const W = 240, H = 40, mx = Math.max(...slots, 1e-6), bw = W / 48;
    const today = slots.map((v, i) => v > 0 ? `<rect x="${(i * bw + 0.5).toFixed(1)}" y="${(H - (v / mx) * H).toFixed(1)}" width="${(bw - 1).toFixed(1)}" height="${((v / mx) * H).toFixed(1)}" fill="var(--primary-color, #03a9f4)"><title>${String(Math.floor(i / 2)).padStart(2, "0")}:${i % 2 ? "30" : "00"} ${kwh(v)}</title></rect>` : "").join("");
    const dm = Math.max(...days.map((d) => d.kwh), 1e-6), dw = days.length ? 100 / days.length : 0;
    const week = days.map((d, i) => `<rect x="${(i * dw + 1).toFixed(1)}" y="${(H - (d.kwh / dm) * H).toFixed(1)}" width="${(dw - 2).toFixed(1)}" height="${((d.kwh / dm) * H).toFixed(1)}" fill="var(--secondary-text-color, #6b7280)" opacity=".7"><title>${esc(d.day)}: ${kwh(d.kwh)}</title></rect>`).join("");
    return `<div style="display:flex;gap:12px;margin-top:10px;align-items:end;font-size:11px;color:var(--secondary-text-color)">
      <div style="flex:3"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="width:100%;height:40px" role="img" aria-label="Today by half hour">${today}</svg>Today</div>
      <div style="flex:1.2"><svg viewBox="0 0 100 ${H}" preserveAspectRatio="none" style="width:100%;height:40px" role="img" aria-label="The last ${days.length} days">${week}</svg>${days.length} days</div></div>`;
  },

  _socketModal(s, isNew) {
    this._socketEditing = isNew ? null : s.socket_id;
    const groups = [...new Set((this.data.sockets || []).map((x) => x.group).filter(Boolean))];
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="Socket">
      <h2>${isNew ? "Add socket" : "Edit socket"}</h2>
      <p class="lead">A sensor Home Assistant already has that measures power used inside the house (a smart plug, a sub-meter). HomePower only reads it.</p>
      <div class="f"><label for="sk-name">Name</label><input type="text" id="sk-name" maxlength="80" value="${esc(s.name || "")}" placeholder="e.g. Dishwasher"></div>
      <div class="f"><label for="sk-ent">Sensor (W, kW or a kWh counter)</label><input type="text" id="sk-ent" list="sk-ents" value="${esc(s.entity || "")}" placeholder="sensor.…" autocomplete="off"><datalist id="sk-ents">${(this._socketCands || []).map((c) => `<option value="${esc(c.entity)}">${esc(c.name)}${c.unit ? " (" + esc(c.unit) + ")" : ""}</option>`).join("")}</datalist></div>
      <div id="sk-now"></div>
      <label style="display:flex;gap:6px;align-items:center;margin:4px 0 10px"><input type="checkbox" id="sk-inv" ${s.invert ? "checked" : ""}>Reverse (it reads negative while drawing power)</label>
      <div class="two"><div class="f"><label for="sk-group">Location (optional)</label><input type="text" id="sk-group" list="sk-groups" maxlength="40" value="${esc(s.group || "")}" placeholder="e.g. Kitchen"><datalist id="sk-groups">${groups.map((g) => `<option value="${esc(g)}"></option>`).join("")}</datalist></div>
        <div class="f"><label for="sk-icon">Icon (optional)</label><input type="text" id="sk-icon" maxlength="64" value="${esc(s.icon || "")}" placeholder="mdi:dishwasher"></div></div>
      ${hint("Shown under the socket's name on the Flow chart, where sockets in the same location sit side by side.")}
      <div class="f" style="margin-top:10px"><label for="sk-par">Powered from</label><select id="sk-par">
        <option value="">The house</option>${(this.data.devices || []).map((d) => `<option value="${esc(d.device_id)}" ${s.parent === d.device_id ? "selected" : ""}>${esc(d.name)}'s backup sockets</option>`).join("")}</select></div>
      ${hint("Pick a battery for a circuit run from that battery's own backup (EPS) sockets rather than plugged in to the house: the Flow chart then draws it from the battery, and it is not part of the house's use.")}
      <label style="display:flex;gap:6px;align-items:center;margin:10px 0 4px"><input type="checkbox" id="sk-bat" ${s.feeds_battery ? "checked" : ""}>It feeds a battery HomePower already counts (a plug-in battery's charger)</label>
      ${hint("Its power is then that battery's charging, so it is kept out of the house's use (it would count twice).")}
      <div class="err" id="m-err"></div>
      <div class="foot">${isNew ? "<span></span>" : `<button class="btn danger" data-act="del-socket" data-id="${esc(s.socket_id)}"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>Remove</button>`}
        <div class="r"><button class="btn" data-act="close">Cancel</button><button class="btn pri" data-act="save-socket">Save</button></div></div>
    </div></div>`;
    this._openModal(html);
    this._socketNow();
  },

  // What the picked sensor reads now, so a wrong sensor or a reversed one shows before saving.
  _socketNow() {
    const r = this.shadowRoot, box = r.getElementById("sk-now"), ent = ((r.getElementById("sk-ent") || {}).value || "").trim();
    if (!box) return;
    const st = ent && this._hass && this._hass.states[ent];
    if (!ent) { box.innerHTML = ""; return; }
    if (!st) { box.innerHTML = hint(`${esc(ent)} is not in Home Assistant now.`); return; }
    const unit = (st.attributes || {}).unit_of_measurement || "", v = parseFloat(st.state), inv = !!(r.getElementById("sk-inv") || {}).checked;
    const watts = /^kw$/i.test(unit) ? v * 1000 : v;
    const neg = !isNaN(v) && (inv ? -watts : watts) < -15 && /^k?w$/i.test(unit);
    const counter = /^[km]?wh$/i.test(unit);
    box.innerHTML = hint(`Reads <b>${esc(st.state)}${unit ? " " + esc(unit) : ""}</b> now${neg ? ` <span style="color:#b45309">: below 0, tick Reverse if it reads negative while drawing power</span>` : ""}${counter ? ". An energy counter: its power is worked out as it rises (a few minutes), and Reverse does not apply to it" : ""}.`);
    const name = r.getElementById("sk-name");
    if (name && !name.value && st.attributes && st.attributes.friendly_name) name.value = String(st.attributes.friendly_name).replace(/\s+(power|energy|consumption)$/i, "");
  },

  _collectSocket() {
    const r = this.shadowRoot, v = (id) => ((r.getElementById(id) || {}).value || "").trim(), name = v("sk-name");
    return { socket_id: this._socketEditing || slug(name) || "socket_" + Date.now().toString(36), name, entity: v("sk-ent"),
      invert: !!(r.getElementById("sk-inv") || {}).checked, group: v("sk-group"), icon: v("sk-icon"), parent: v("sk-par"), feeds_battery: !!(r.getElementById("sk-bat") || {}).checked };
  },

  async _loadSocketCands() {
    try { this._socketCands = ((await this._hass.callWS({ type: "homepower/socket/candidates" })) || {}).sensors || []; }
    catch (e) { this._socketCands = []; }
  },

  // Clicks in the sockets section and its form; true when the action was one of these.
  async _socketAct(act, t) {
    const id = t.dataset.id;
    switch (act) {
      case "add-socket": await this._loadSocketCands(); this._socketModal({ name: "", entity: "" }, true); return true;
      case "edit-socket": { const s = (this.data.sockets || []).find((x) => x.socket_id === id); if (s) { await this._loadSocketCands(); this._socketModal(s, false); } return true; }
      case "save-socket": {
        const s = this._collectSocket();
        if (!s.name) { this._err("Give the socket a name."); return true; }
        if (!s.entity) { this._err("Pick the sensor that measures this socket."); return true; }
        if (!this._socketEditing && (this.data.sockets || []).some((x) => x.socket_id === s.socket_id)) { this._err("A socket with that name already exists."); return true; }
        if (!(await this._call({ type: "homepower/socket/save", socket: s, new: !this._socketEditing }))) return true;
        this._socketEditing = null;
        await this._reload(); this._closeModal(); return true;
      }
      case "del-socket":
        if (!confirm("Remove this socket from HomePower? (The sensor itself is untouched; its figures in HomePower go.)")) return true;
        if (!(await this._call({ type: "homepower/socket/delete", socket_id: id }))) return true;
        await this._reload(); this._closeModal(); return true;
    }
    return false;
  },

  _socketChange(t) {
    if (t.id === "sk-ent" || t.id === "sk-inv") { this._socketNow(); return true; }
    return false;
  },
  };
};
