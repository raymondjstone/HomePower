/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   Smart meters: devices that measure the grid connection and/or solar from another inverter, read but never controlled. */
export default (U) => {
  const { esc, fmtW, slug } = U;
  const ROLE_LABEL = { grid: "Grid connection (+ importing)", solar: "Solar (another inverter)", none: "Not used" };
  const hint = (t) => `<span class="hint" style="font-size:12px;color:var(--secondary-text-color)">${t}</span>`;
  return {
  get _meterCat() { return this.data.meter_catalogue || { kinds: {}, roles: ["grid", "solar", "none"] }; },

  // The Meters tab: smart meters, and the ones found by themselves.
  _meters() {
    const meters = this.data.meters || [], live = (this.live && this.live.meters) || {}, cat = this._meterCat.kinds;
    const head = `<div class="bar-actions"><h2>Smart meters</h2><span style="display:flex;gap:8px"><button class="btn" data-act="find-meter" ${this._meterScanning ? "disabled" : ""}><ha-icon icon="mdi:magnify"></ha-icon>${this._meterScanning ? "Looking…" : "Look for meters"}</button><button class="btn" data-act="add-meter"><ha-icon icon="mdi:plus"></ha-icon>Add smart meter</button></span></div>` + this._foundMeters();
    const ext = this.live && this.live.solar_ext_w != null
      ? `<p class="hint" style="font-size:13px;color:var(--secondary-text-color)">Solar from another inverter now: <b>${fmtW(this.live.solar_ext_w)}</b>${this.live.solar_ext_source ? ` (${esc(this.live.solar_ext_source)})` : ""}. It counts in HomePower's solar energy and the house's use.</p>` : "";
    if (!meters.length) return head + ext + `<div class="card empty"><ha-icon icon="mdi:meter-electric-outline"></ha-icon><h3>No smart meters yet</h3>A meter on the grid connection, or on solar from another inverter (not wired through a battery), lets HomePower see the whole house: an Anker SOLIX Smart Meter Gen 2, a Shelly (Pro 3EM, Pro EM, EM...) or any meter Home Assistant already reads. HomePower only reads a meter, it never controls it.<br><br><button class="btn pri" data-act="find-meter" ${this._meterScanning ? "disabled" : ""}>${this._meterScanning ? "Looking…" : "Look for meters"}</button> <button class="btn" data-act="add-meter">Add one yourself</button></div>`;
    const cards = meters.map((m) => {
      const r = live[m.meter_id] || {}, k = cat[m.kind] || { label: m.kind };
      const state = r.pending ? `<span class="chip">Waiting for the first reading</span>`
        : r.online && r.error ? `<span class="chip warn" title="${esc(r.error)}">Missed a reading: showing the last one</span>`      // held a minute
        : r.online ? `<span class="chip" style="color:var(--hp-ok)">Online</span>` : `<span class="chip bad">No reading${r.error ? ": " + esc(r.error) : ""}</span>`;
      const chips = (r.online && (r.missing || []).length) ? [`<span class="chip bad">No ${esc(r.missing.join(" or "))} reading: check that part's sensors</span>`] : [];
      if (r.grid_w != null) chips.push(`<span class="chip">Grid ${fmtW(Math.abs(r.grid_w))} ${r.grid_w >= 0 ? "import" : "export"}</span>`);
      if (r.solar_w != null) chips.push(`<span class="chip"><ha-icon icon="mdi:solar-power" style="--mdc-icon-size:14px"></ha-icon>Solar ${fmtW(r.solar_w)}</span>`);
      const chans = (m.channels || []).map((c) => `${esc(c.label || c.key)}: ${ROLE_LABEL[c.role] ? esc(ROLE_LABEL[c.role].split(" (")[0]) : esc(c.role)}${r.channels && r.channels[c.key] != null ? " · " + fmtW(r.channels[c.key]) : ""}`).join("<br>");
      const info = r.info || {};
      const via = m.kind === "anker_x1_meter" && (this.data.devices || []).find((d) => d.device_id === (m.connection || {}).battery);
      const details = this._meterDetails(info);
      return `<div class="card"><div class="nm" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><ha-icon icon="mdi:meter-electric"></ha-icon><b>${esc(m.name)}</b> ${state}</div>
        <div class="sub" style="font-size:13px;color:var(--secondary-text-color);margin-top:4px">${esc(info.model || k.label)}${info.serial ? " · " + esc(info.serial) : ""}${info.firmware ? " · firmware " + esc(info.firmware) : ""}${via ? " · read through " + esc(via.name) : ""}<br>${chans}</div>
        <div class="chips">${chips.join("")}</div>${details}
        <div style="margin-top:12px"><button class="btn sm" data-act="edit-meter" data-id="${esc(m.meter_id)}"><ha-icon icon="mdi:pencil" style="--mdc-icon-size:16px"></ha-icon>Edit</button></div></div>`;
    }).join("");
    return head + ext + `<div class="grid g-cards">${cards}</div>`;
  },

  // Meters found by themselves (Shelly, Anker's and EcoFlow's integrations, Anker meters on the network), each one click to add.
  _foundMeters() {
    const found = this._meterFound || [];
    if (!found.length) return this._meterScanned ? `<p class="hint" style="font-size:13px;color:var(--secondary-text-color)">No other meters found. Check Modbus TCP is on for an Anker meter, or that the Shelly is in Home Assistant.</p>` : "";
    return `<div class="card" style="margin-bottom:12px"><b>Found</b> <span class="hint" style="font-size:13px;color:var(--secondary-text-color)">Not read by HomePower yet: check what each part measures, then save.</span>
      <div class="chips" style="margin-top:8px">${found.map((f, i) => `<button class="btn sm" data-act="pick-meter" data-i="${i}"><ha-icon icon="mdi:plus" style="--mdc-icon-size:16px"></ha-icon>${esc(f.name)} <span style="opacity:.7">· ${esc(f.source)}</span></button>`).join("")}</div></div>`;
  },

  async _loadFoundMeters(scan) {
    try {
      const r = await this._hass.callWS({ type: "homepower/meter/found", scan });
      this._meterFound = (r && r.found) || [];
      if (scan) this._meterScanned = true;
    } catch (e) { if (scan) this._meterFound = []; }
  },

  // An Anker meter's own figures (the Gen 2's, or the X1's copy of its meter): each phase, voltage, power factor and its kWh
  // counters. Nothing for a meter read from Home Assistant sensors (its sensors are in Home Assistant already).
  _meterDetails(info) {
    const n = (v) => typeof v === "number" && isFinite(v);
    const rows = [];
    if (info.phases === "three phase" && (info.ct1_phase_w || []).some(n)) rows.push(`Phases ${(info.ct1_phase_w || []).map((w) => n(w) ? fmtW(w) : "–").join(" / ")}`);
    const v = (info.voltage || []).filter((x) => n(x) && x > 0);
    if (v.length) rows.push(`Voltage ${v.map((x) => `${Math.round(x)} V`).join(" / ")}`);
    if (n(info.ct1_pf)) rows.push(`Power factor ${info.ct1_pf.toFixed(2)}`);
    if (n(info.ct1_import_kwh) || n(info.ct1_export_kwh)) rows.push(`Meter's own count: ${n(info.ct1_import_kwh) ? info.ct1_import_kwh.toFixed(1) + " kWh imported" : ""}${n(info.ct1_import_kwh) && n(info.ct1_export_kwh) ? ", " : ""}${n(info.ct1_export_kwh) ? info.ct1_export_kwh.toFixed(1) + " kWh exported" : ""}`);
    return rows.length ? `<div class="sub mt-details" style="font-size:12px;color:var(--secondary-text-color);margin-top:6px">${rows.map(esc).join(" · ")}</div>` : "";
  },

  _meterModal(m, isNew) {
    const kinds = this._meterCat.kinds;
    this._meterDraft = { ...m, channels: (m.channels || []).map((c) => ({ ...c })) };
    this._meterEditing = isNew ? null : m.meter_id;
    const html = `<div class="overlay"><div class="modal" role="dialog" aria-label="Smart meter">
      <h2>${isNew ? "Add smart meter" : "Edit smart meter"}</h2>
      <p class="lead">HomePower reads the meter for the house's grid reading and for solar from another inverter. It never controls it.</p>
      <h3>1 · Which meter?</h3>
      <div class="f"><select id="mt-kind" aria-label="Which meter">${Object.entries(kinds).map(([id, k]) => `<option value="${esc(id)}" ${id === m.kind ? "selected" : ""}>${esc(k.label)}</option>`).join("")}</select></div>
      <div id="mt-help"></div>
      <h3>2 · Connect, and what each part measures</h3>
      <div id="mt-form"></div>
      <div id="mt-test"></div>
      <h3>3 · Name</h3>
      <div class="f"><label>Name</label><input type="text" id="mt-name" maxlength="80" value="${esc(m.name || "")}" placeholder="e.g. House meter"></div>
      <div class="err" id="m-err"></div>
      <div class="foot">${isNew ? "<span></span>" : `<button class="btn danger" data-act="del-meter" data-id="${esc(m.meter_id)}"><ha-icon icon="mdi:delete" style="--mdc-icon-size:16px"></ha-icon>Remove</button>`}
        <div class="r"><button class="btn" data-act="test-meter">Test</button><button class="btn" data-act="close">Cancel</button><button class="btn pri" data-act="save-meter">Save</button></div></div>
    </div></div>`;
    this._openModal(html);
    this._renderMeterForm(m.kind);
  },

  _roleSelect(id, role) {
    return `<select id="${id}" aria-label="What it measures">${this._meterCat.roles.map((r) => `<option value="${r}" ${r === role ? "selected" : ""}>${esc(ROLE_LABEL[r] || r)}</option>`).join("")}</select>`;
  },

  _channelRow(i, c, labelHtml) {
    return `<div class="two mt-ch" data-i="${i}" style="align-items:end;margin-bottom:6px"><div class="f"><label>${labelHtml}</label>${this._roleSelect("mt-role-" + i, c.role)}</div>
      <label style="display:flex;gap:6px;align-items:center;margin-bottom:10px"><input type="checkbox" id="mt-inv-${i}" ${c.invert ? "checked" : ""}>Reverse (grid reads the wrong way round)</label></div>`;
  },

  // The part of the form that depends on the kind of meter.
  async _renderMeterForm(kind) {
    const r = this.shadowRoot, k = this._meterCat.kinds[kind] || {}, d = this._meterDraft || {};
    r.getElementById("mt-help").innerHTML = k.setup_help ? `<p class="hint" style="font-size:13px;color:var(--secondary-text-color)">${esc(k.setup_help)}</p>` : "";
    const box = r.getElementById("mt-form");
    if (k.driver === "anker_meter") {
      const conn = d.kind === kind ? d.connection || {} : {};
      const given = Object.fromEntries((d.kind === kind ? d.channels || [] : []).map((c) => [c.key, c]));
      this._meterChannels = k.channels.map((c) => ({ key: c.key, label: c.label, role: (given[c.key] || c).role, invert: !!(given[c.key] || {}).invert }));
      box.innerHTML = `<div class="three">${k.connection.map((f) => `<div class="f"><label>${esc(f.label)}</label><input type="${f.type === "number" ? "number" : "text"}" id="mc-${f.k}" value="${esc(conn[f.k] ?? f.default ?? "")}"></div>`).join("")}</div>
        ${this._meterChannels.map((c, i) => this._channelRow(i, c, esc(c.label))).join("")}
        ${hint("CT1 is normally the grid connection and CT2 the other solar inverter; a clamp set with nothing on it can be \"Not used\".")}`;
      return;
    }
    if (k.driver === "x1_meter") {        // the X1's own meter: pick the X1; read through it, so no address
      const x1s = (this.data.devices || []).filter((x) => x.kind === "anker_x1");
      const given = Object.fromEntries((d.kind === kind ? d.channels || [] : []).map((c) => [c.key, c]));
      this._meterChannels = k.channels.map((c) => ({ key: c.key, label: c.label, role: (given[c.key] || c).role, invert: !!(given[c.key] || {}).invert }));
      if (!x1s.length) { box.innerHTML = `<div class="err">There is no Anker X1 in HomePower yet. Add the X1 on the Batteries tab first.</div>`; return; }
      const pick = ((d.kind === kind ? d.connection : null) || {}).battery;
      box.innerHTML = `<div class="f"><label for="mc-battery">The X1 it is wired to</label><select id="mc-battery">${x1s.map((x) => `<option value="${esc(x.device_id)}" ${x.device_id === pick ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></div>
        ${this._meterChannels.map((c, i) => this._channelRow(i, c, esc(c.label))).join("")}`;
      if (!r.getElementById("mt-name").value) r.getElementById("mt-name").value = `${(x1s.find((x) => x.device_id === pick) || x1s[0]).name} meter`;
      return;
    }
    if (kind === "shelly") {
      this._meterChannels = [];          // until the Shelly's own are listed: never another kind's channels
      box.innerHTML = `<div class="hint" style="font-size:13px;color:var(--secondary-text-color)">Looking for Shelly meters in Home Assistant…</div>`;
      let devs = [];
      try { devs = ((await this._hass.callWS({ type: "homepower/meter/shelly" })) || {}).devices || []; }
      catch (e) { box.innerHTML = `<div class="err">${esc(e.message || e)}</div>`; return; }
      const kindNow = r.getElementById("mt-kind");
      if (!kindNow || kindNow.value !== kind || !box.isConnected) return;      // another kind picked (or the form closed) meanwhile
      this._shellyDevs = devs;
      if (!devs.length) { box.innerHTML = `<div class="err">No Shelly meter found. Add it to Home Assistant's Shelly integration first (Settings > Devices & services), then open this again.</div>`; this._meterChannels = []; return; }
      const pick = d.ha_device && devs.some((x) => x.device_id === d.ha_device) ? d.ha_device : devs[0].device_id;
      box.innerHTML = `<div class="f"><label>Shelly</label><select id="mt-shelly">${devs.map((x) => `<option value="${esc(x.device_id)}" ${x.device_id === pick ? "selected" : ""}>${esc(x.name)}${x.model ? " (" + esc(x.model) + ")" : ""}</option>`).join("")}</select></div><div id="mt-chans"></div>`;
      this._renderShellyChannels(pick);
      return;
    }
    // any other meter: a grid sensor and/or a solar sensor
    const by = Object.fromEntries((d.kind === kind ? d.channels || [] : []).map((c) => [c.role, c]));
    this._meterChannels = null;
    const opts = (sel) => {
      const list = this._entityOptions(["sensor"]);
      // a saved sensor Home Assistant does not show right now (unavailable, renamed) is kept, not quietly dropped on save
      const missing = sel && !list.includes(`value="${esc(sel)}"`) ? `<option value="${esc(sel)}" selected>${esc(sel)} (not found now)</option>` : "";
      return `<option value="">None</option>` + missing + list.replace(`value="${esc(sel)}"`, `value="${esc(sel)}" selected`);
    };
    box.innerHTML = `<div class="f"><label>Grid connection sensor (W, kW or kWh; + while importing)</label><select id="mt-grid">${opts((by.grid || {}).entity || "")}</select></div>
      <label style="display:flex;gap:6px;align-items:center;margin:4px 0 10px"><input type="checkbox" id="mt-grid-inv" ${(by.grid || {}).invert ? "checked" : ""}>Reverse (it reads + while exporting)</label>
      <div class="f"><label>Solar sensor (another inverter's output)</label><select id="mt-solar">${opts((by.solar || {}).entity || "")}</select></div>
      ${hint("Either one is enough. The solar sensor can be your solar inverter's own power sensor.")}`;
  },

  _renderShellyChannels(devId) {
    const r = this.shadowRoot, dev = (this._shellyDevs || []).find((x) => x.device_id === devId), d = this._meterDraft || {};
    if (!dev) return;
    const saved = Object.fromEntries((d.ha_device === devId ? d.channels || [] : []).map((c) => [c.entity, c]));
    this._meterChannels = dev.channels.map((c) => ({ ...c, ...(saved[c.entity] ? { role: saved[c.entity].role, invert: !!saved[c.entity].invert } : {}) }));
    r.getElementById("mt-chans").innerHTML = this._meterChannels.map((c, i) => this._channelRow(i, c, `${esc(c.label)} <span style="opacity:.7">${esc(c.entity)}</span>`)).join("")
      + hint("A three-phase total is the grid reading (its phases are then not used, or the grid would count twice). With two clamps the first is usually the grid and the second the solar.");
    if (!r.getElementById("mt-name").value) r.getElementById("mt-name").value = dev.name;
  },

  _collectMeter() {
    const r = this.shadowRoot, v = (id) => ((r.getElementById(id) || {}).value || "").trim(), kind = v("mt-kind"), k = this._meterCat.kinds[kind] || {};
    const name = v("mt-name");
    const out = { meter_id: this._meterEditing || slug(name) || "meter_" + Date.now().toString(36), name, kind, channels: [] };
    if (k.driver === "anker_meter") {
      out.connection = { host: v("mc-host"), port: +v("mc-port") || 502, unit_id: v("mc-unit_id") === "0" ? 0 : +v("mc-unit_id") || 1 };
      const old = (this._meterDraft || {}).connection || {};
      if (old.serial && old.host === out.connection.host) out.connection.serial = old.serial;
    }
    if (k.driver === "x1_meter") out.connection = { battery: v("mc-battery") };
    if (this._meterChannels) {
      out.channels = this._meterChannels.map((c, i) => ({ ...(c.entity ? { entity: c.entity } : { key: c.key }), label: c.label, role: v("mt-role-" + i) || c.role, invert: !!(r.getElementById("mt-inv-" + i) || {}).checked }));
      if (kind === "shelly") out.ha_device = v("mt-shelly");
    } else {
      if (v("mt-grid")) out.channels.push({ entity: v("mt-grid"), label: "Grid", role: "grid", invert: !!(r.getElementById("mt-grid-inv") || {}).checked });
      if (v("mt-solar") && v("mt-solar") !== v("mt-grid")) out.channels.push({ entity: v("mt-solar"), label: "Solar", role: "solar", invert: false });
    }
    return out;
  },

  async _testMeter() {
    const box = this.shadowRoot.getElementById("mt-test"), m = this._collectMeter();
    if (!m.name) m.name = "test";
    box.innerHTML = `<div class="hint" style="font-size:13px;color:var(--secondary-text-color);margin-top:8px">Reading the meter…</div>`;
    try {
      const r = await this._hass.callWS({ type: "homepower/meter/probe", meter: m });
      const ch = Object.entries(r.channels || {}).map(([key, w]) => { const c = m.channels.find((x) => x.key === key || x.entity === key) || {}; return `<span class="chip">${esc(c.label || key)} ${w == null ? "–" : fmtW(w)}</span>`; }).join("");
      const info = r.info || {};
      box.innerHTML = r.online
        ? `<div class="card" style="margin-top:8px;border-color:#16a34a"><b style="color:var(--hp-ok)">Reading</b>${info.model ? " · " + esc(info.model) : ""}${info.serial ? " · " + esc(info.serial) : ""}
          <div class="chips">${ch}${r.grid_w != null ? `<span class="chip">Grid ${fmtW(Math.abs(r.grid_w))} ${r.grid_w >= 0 ? "import" : "export"}</span>` : ""}${r.solar_w != null ? `<span class="chip">Solar ${fmtW(r.solar_w)}</span>` : ""}</div>
          ${hint("Check the grid figure says import while the house is using power from the grid; if it says export, tick Reverse.")}</div>`
        : `<div class="err">No reading: ${esc(r.error || "the meter did not answer")}</div>`;
      if (info.model && !this.shadowRoot.getElementById("mt-name").value) this.shadowRoot.getElementById("mt-name").value = info.model;
    } catch (e) { box.innerHTML = `<div class="err">Could not read the meter: ${esc(e.message || e)}</div>`; }
  },

  // Clicks in the meters section and its form; true when the action was one of these.
  async _meterAct(act, t) {
    const id = t.dataset.id;
    switch (act) {
      case "find-meter": {
        if (this._meterScanning) return true;            // one scan at a time
        this._meterScanning = true; this._render();
        await this._loadFoundMeters(true);
        this._meterScanning = false; if (!this._modal) this._render(); return true;
      }
      case "pick-meter": {
        const f = (this._meterFound || [])[+t.dataset.i];
        if (f) this._meterModal({ ...f, meter_id: undefined, name: f.name }, true);
        return true;
      }
      case "add-meter": { const first = Object.keys(this._meterCat.kinds)[0]; this._meterModal({ kind: first, name: "", channels: [], connection: {} }, true); return true; }
      case "edit-meter": { const m = (this.data.meters || []).find((x) => x.meter_id === id); if (m) this._meterModal(m, false); return true; }
      case "test-meter": await this._testMeter(); return true;
      case "save-meter": {
        const m = this._collectMeter();
        if (!m.name) { this._err("Give the meter a name."); return true; }
        if (!this._meterEditing && (this.data.meters || []).some((x) => x.meter_id === m.meter_id)) { this._err("A meter with that name already exists."); return true; }
        if (!(await this._call({ type: "homepower/meter/save", meter: m, new: !this._meterEditing }))) return true;
        this._meterEditing = null;
        await this._reload(); await this._loadFoundMeters(false); this._closeModal(); return true;
      }
      case "del-meter":
        if (!confirm("Remove this smart meter from HomePower? (The meter itself is untouched.)")) return true;
        if (!(await this._call({ type: "homepower/meter/delete", meter_id: id }))) return true;
        await this._reload(); await this._loadFoundMeters(false); this._closeModal(); return true;     // a removed meter can be offered again
    }
    return false;
  },

  _meterChange(t) {
    if (t.id === "mt-kind") { this._renderMeterForm(t.value); return true; }
    if (t.id === "mt-shelly") { this._renderShellyChannels(t.value); return true; }
    return false;
  },
  };
};
