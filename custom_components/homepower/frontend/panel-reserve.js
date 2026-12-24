/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   The backup reserve on each battery's card (#788): what the battery keeps back for a power cut or bad weather, as set in the
   battery, changed by dragging its handle along the battery's charge, or by typing the figure. Nothing is sent until Set. */
export default (U) => {
  const { esc, _t } = U;
  const EVERY_MS = 60000;
  return {
  // Read when the tab opens and then every minute while it is shown: some of it is asked of the battery itself.
  async _loadReserves() {
    if (this._rsvBusy) return;
    this._rsvBusy = true; this._rsvAt = Date.now();
    try { this._reserves = (await this._hass.callWS({ type: "homepower/reserves" })).reserves || {}; }
    catch (e) { /* not read this time: what was read before stays */ }
    finally { this._rsvBusy = false; }
  },

  _reservesDue() {
    if (this.tab === "inverters" && Date.now() - (this._rsvAt || 0) > EVERY_MS) this._loadReserves().then(() => { if (!this._modal) this._render(); });
  },

  _reserveBlock(d, soc) {
    const r = (this._reserves || {})[d.device_id];
    if (!r) return "";
    const id = esc(d.device_id), msg = (this._rsvMsg || {})[d.device_id], off = r.on === false;
    const typed = (this._rsvEdit || {})[d.device_id], busy = !!(msg && msg.busy), v = typed ?? this._reserveStart(r), sub = (html, cls = "") => `<div class="sub ${cls}">${html}</div>`;
    const head = `<div class="rsvh"><ha-icon icon="mdi:shield-home-outline"></ha-icon><b title="${_t("batteries.reserve_what")}">${_t("batteries.reserve")}</b>
      <span>${r.level == null ? "–" : off ? _t("batteries.reserve_off") : r.level + "%"}</span></div>`;
    // (its reserve, or the switch of it, is in the vendor's cloud and there is no login for that: offered here too, #792)
    const login = r.login === "anker" ? `<div class="rsvr"><button class="btn sm pri" data-act="anker-login"><ha-icon icon="mdi:login" style="--mdc-icon-size:16px"></ha-icon>${(this.live.anker_app || {}).login ? _t("plan.anker_login") : _t("plan.anker_log_in")}</button></div>` : "";
    const said = msg ? sub(esc(msg.text), msg.err ? "err" : "") : "";
    const raised = r.raised != null && r.raised !== r.level ? sub(_t("batteries.reserve_raised", { p0: r.raised })) : "";
    if (r.locked) return `<div class="rsv" data-rsv="${id}">${head}${r.level == null ? "" : this._reserveBar(d, r, soc, r.level, true)}${raised}${sub(esc(r.locked))}${login}${said}</div>`;
    const dirty = this._reserveDirty(r, typed);
    return `<div class="rsv" data-rsv="${id}">${head}${this._reserveBar(d, r, soc, v, false)}
      <div class="rsvr"><input type="number" inputmode="numeric" id="rsv-n-${id}" data-rsvn="${id}" min="${r.lo}" max="${r.hi}" step="${r.step}" value="${esc(v)}" aria-label="${_t("batteries.reserve_type_for", { name: esc(d.name) })}"> %
        <button class="btn sm pri" data-act="reserve-set" data-id="${id}" ${(dirty || off) && !busy ? "" : "disabled"}>${off ? _t("batteries.reserve_set_on") : _t("batteries.reserve_set")}</button>
        <button class="btn sm" data-act="reserve-undo" data-id="${id}" ${dirty ? "" : "hidden"}>${_t("batteries.reserve_undo")}</button>
        ${r.can_switch && r.on ? `<button class="btn sm" data-act="reserve-off" data-id="${id}" ${busy ? "disabled" : ""}>${_t("batteries.reserve_switch_off")}</button>` : ""}</div>
      ${off ? sub(_t("batteries.reserve_off_note")) : ""}<div class="sub rsvup" ${this._reserveAbove(r, typed, soc) ? "" : "hidden"}>${_t("batteries.reserve_above_charge")}</div>${r.note ? sub(esc(r.note)) : ""}${login}${said}</div>`;
  },

  // The battery lying down: its charge now, the part kept back (hatched) and the handle at its edge. The slider covers only what
  // the battery takes, so its handle always stands over its own figure.
  _reserveBar(d, r, soc, v, locked) {
    const at = Math.max(0, Math.min(100, Number(v) || 0)), charge = soc == null ? 0 : Math.max(0, Math.min(100, soc));
    const inside = Math.max(r.lo, Math.min(r.hi, at));
    return `<div class="rsvb ${r.on === false ? "off" : ""}"><i class="ch" style="width:${charge}%"></i><i class="kp" style="width:${at}%"></i>${locked ? `<i class="mk" style="left:${at}%"></i>`
      : `<input type="range" id="rsv-r-${esc(d.device_id)}" data-rsvr="${esc(d.device_id)}" min="${r.lo}" max="${r.hi}" step="${r.step}" value="${inside}" style="left:calc(${r.lo}% - 12px);width:calc(${r.hi - r.lo}% + 24px)"
        aria-label="${_t("batteries.reserve_drag_for", { name: esc(d.name) })}" aria-valuetext="${inside}%">`}</div>
      <div class="rsvs" aria-hidden="true"><span>0</span><span>${soc == null ? "" : _t("batteries.reserve_charge_now", { p0: Math.round(soc) })}</span><span>100%</span></div>`;
  },

  // One that is off starts from a level it can be switched on at: the one it had can be too low.
  _reserveStart(r) { return r.on === false && r.level != null ? Math.max(r.lo, Math.min(r.hi, r.level)) : r.level; },
  _reserveDirty(r, typed) { return typed != null && String(typed).trim() !== "" && Number(typed) !== r.level; },
  _reserveAbove(r, typed, soc) { return this._reserveDirty(r, typed) && soc != null && Number(typed) > soc + 1; },

  // Dragged or typed: the other control, the bar and the buttons follow in place (a redraw would take the handle from the finger).
  _reserveInput(el) {
    const id = el.dataset.rsvr || el.dataset.rsvn, r = (this._reserves || {})[id], box = el.closest(".rsv");
    if (!r || !box) return;
    const v = el.value, n = Number(v), dev = (this.data.devices || []).find((x) => x.device_id === id), good = v !== "" && Number.isFinite(n);
    const busy = !!((this._rsvMsg ||= {})[id] && this._rsvMsg[id].busy);
    (this._rsvEdit ||= {})[id] = v; if (!busy) delete this._rsvMsg[id];
    const slide = box.querySelector("[data-rsvr]"), num = box.querySelector("[data-rsvn]");
    if (el === slide) num.value = v;
    else if (good) slide.value = v;
    if (good) { box.querySelector(".kp").style.width = Math.max(0, Math.min(100, n)) + "%"; slide.setAttribute("aria-valuetext", `${slide.value}%`); }
    const dirty = this._reserveDirty(r, v);
    box.querySelector('[data-act="reserve-set"]').disabled = busy || (!dirty && r.on !== false);
    box.querySelector('[data-act="reserve-undo"]').hidden = !dirty;
    box.querySelector(".rsvup").hidden = !this._reserveAbove(r, v, dev ? this._reading(dev).soc : null);
  },

  // While the handle is held the page is not redrawn (_render).
  _reserveHold(e) {
    if (!(e.target && e.target.dataset && e.target.dataset.rsvr)) return;
    this._rsvDrag = true;
    const end = () => { this._rsvDrag = false; for (const k of ["pointerup", "pointercancel", "blur"]) window.removeEventListener(k, end, true); };
    for (const k of ["pointerup", "pointercancel", "blur"]) window.addEventListener(k, end, true);
  },

  _reserveUndo(id) {
    delete (this._rsvEdit || {})[id]; if (!((this._rsvMsg || {})[id] || {}).busy) delete (this._rsvMsg || {})[id];
    this._render();
  },

  async _reserveSet(id, off) {
    const r = (this._reserves || {})[id], msg = (this._rsvMsg ||= {}), typed = (this._rsvEdit || {})[id];
    if (!r || (msg[id] && msg[id].busy)) return;          // (a switch through the vendor's cloud can take half a minute)
    const text = String(typed ?? this._reserveStart(r) ?? "").trim(), n = Number(text);
    if (!off && (text === "" || !Number.isInteger(n) || n < r.lo || n > r.hi)) { msg[id] = { err: true, text: _t("batteries.reserve_between", { lo: r.lo, hi: r.hi }) }; return this._render(); }
    msg[id] = { busy: true, text: _t("batteries.reserve_sending") }; this._render();
    try {
      const got = await this._hass.callWS({ type: "homepower/device/reserve", device_id: id, ...(off ? { on: false } : { level: n }) });
      if (got.reserve) this._reserves[id] = got.reserve;
      if (typed === (this._rsvEdit || {})[id]) delete (this._rsvEdit || {})[id];      // (moved again meanwhile: that stays)
      msg[id] = { text: off ? _t("batteries.reserve_now_off") : _t("batteries.reserve_saved", { p0: n }) };
      this._rsvAt = Date.now();
    } catch (e) { msg[id] = { err: true, text: e.message || String(e) }; }
    this._render();
  },
  };
};
