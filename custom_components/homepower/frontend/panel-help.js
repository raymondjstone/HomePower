/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   Help: common questions and their answers, in plain words. Each entry can lead to the tab (and Settings sub-tab) where
   the answer is acted on, and other tabs link to an entry with U.helpLink(id) (the offline chip, the paused banner, the
   address boxes). New entries come from questions people raise on GitHub that others are likely to ask too. */
export default (U) => {
  const { esc, _t } = U;
  return {
  // [id, icon, question, answer, where to go: [tab, settings sub-tab or null, button text] or null]
  _helpEntries() {
    return [
      ...this._helpChanges(),
      ["not-charging", "mdi:battery-clock", _t("help.q_not_charging"), _t("help.a_not_charging"), ["settings", "prices", _t("help.go_tariff")]],
      ["offline", "mdi:lan-disconnect", _t("help.q_offline"), _t("help.a_offline"), ["inverters", null, _t("help.go_inverters")]],
      ["fixed-ip", "mdi:ip-network", _t("help.q_fixed_ip"), _t("help.a_fixed_ip"), null],
      ["monitor-only", "mdi:eye-outline", _t("help.q_monitor_only"), _t("help.a_monitor_only"), ["inverters", null, _t("help.go_inverters")]],
      ["solar", "mdi:solar-power-variant", _t("help.q_solar"), _t("help.a_solar"), ["meters", null, _t("help.go_meters")]],
      ["dismiss-fix", "mdi:playlist-check", _t("help.q_dismiss_fix"), _t("help.a_dismiss_fix"), ["diagnostics", null, _t("help.go_diagnostics")]],
      ["other-integration", "mdi:connection", _t("help.q_other_integration"), _t("help.a_other_integration"), ["inverters", null, _t("help.go_inverters")]],
      ["tariffs", "mdi:cash", _t("help.q_tariffs"), _t("help.a_tariffs"), ["settings", "prices", _t("help.go_tariff")]],
      ["vendor-integration", "mdi:puzzle-outline", _t("help.q_vendor_integration"), _t("help.a_vendor_integration"), null],
      ["default-dashboard", "mdi:view-dashboard-outline", _t("help.q_default_dashboard"), _t("help.a_default_dashboard"), ["settings", "system", _t("help.go_default_dashboard")]],
      ["power-cuts", "mdi:transmission-tower-off", _t("help.q_power_cuts"), _t("help.a_power_cuts"), ["settings", "backup", _t("help.go_power_cuts")]],
      ["lightning", "mdi:flash-alert", _t("help.q_lightning"), _t("help.a_lightning"), ["settings", "backup", _t("help.go_power_cuts")]],
      ["weather-warnings", "mdi:weather-lightning-rainy", _t("help.q_weather_warnings"), _t("help.a_weather_warnings"), ["settings", "backup", _t("help.go_power_cuts")]],
      ["full-charge", "mdi:battery-sync", _t("help.q_full_charge"), _t("help.a_full_charge"), ["settings", "extras", _t("help.go_full_charge")]],
      ["pause", "mdi:pause-circle-outline", _t("help.q_pause"), _t("help.a_pause"), null],
      ["plug-in-solar", "mdi:solar-panel", _t("help.q_plug_in_solar"), _t("help.a_plug_in_solar"), ["inverters", null, _t("help.go_inverters")]],
      ["report", "mdi:bug-outline", _t("help.q_report"), _t("help.a_report"), ["diagnostics", null, _t("help.go_diagnostics")]],
    ];
  },

  // What has changed since the last main release (changes.js, written by tools/changes.py): each issue by its title, with a
  // link to it. Read when Help is first opened; without it (or with nothing changed yet) the entry is left out.
  _helpChanges() {
    if (this._changes === undefined) {
      this._changes = null;
      import(`./changes.js${new URL(import.meta.url).search}`).then((m) => { this._changes = m.default; if (this.tab === "help") this._render(); }).catch(() => {});
    }
    const c = this._changes;
    if (!c || !c.items.length) return [];
    const part = (kind, head) => {
      const l = c.items.filter((x) => x[2] === kind);
      return l.length ? `<b>${head}</b><ul class="changes">${l.map(([n, title]) => `<li>${esc(title)} <a href="https://github.com/raymondjstone/HomePower/issues/${+n}" target="_blank" rel="noopener noreferrer">#${+n}</a></li>`).join("")}</ul>` : "";
    };
    return [["changes", "mdi:new-box", _t("help.q_changes", { p0: esc(c.since) }), part("new", _t("help.changes_new")) + part("fixed", _t("help.changes_fixed")), null]];
  },

  // An entry matches the search when every word typed is in its question or answer (tags left out, case ignored).
  _helpMatch(q, a, typed) {
    // searched as it reads: tags out, and entities as the characters they show ("Settings &gt; Tariff &amp; prices")
    const ent = { gt: ">", lt: "<", amp: "&", quot: '"', apos: "'", nbsp: " ", "#39": "'" };
    const hay = (q + " " + a).replace(/<[^>]*>/g, " ").replace(/&(gt|lt|amp|quot|apos|nbsp|#39);/g, (_, k) => ent[k]).toLowerCase();
    return String(typed || "").toLowerCase().split(/\s+/).filter(Boolean).every((w) => hay.includes(w));
  },

  // The Help tab.
  _helpView() {
    const open = this._helpOpen || new Set();
    const typed = this._helpQ || "";
    const all = this._helpEntries();
    const items = all.map(([id, icon, q, a, go]) => {
      const on = open.has(id);
      return `<div class="card faq${on ? " on" : ""}" data-faq="${id}" ${this._helpMatch(q, a, typed) ? "" : "hidden"}>
        <button class="faq-q" data-act="faq" data-id="${id}" aria-expanded="${on}"><ha-icon icon="${icon}"></ha-icon><span>${q}</span><ha-icon class="chev" icon="${on ? "mdi:chevron-up" : "mdi:chevron-down"}"></ha-icon></button>
        ${on ? `<div class="faq-a"><div class="faq-t">${a}</div>${go ? `<button class="btn sm" data-act="help-go" data-id="${go[0]}" data-sub="${go[1] || ""}"><ha-icon icon="mdi:arrow-right" style="--mdc-icon-size:16px"></ha-icon>${go[2]}</button>` : ""}</div>` : ""}</div>`;
    }).join("");
    const none = all.every(([, , q, a]) => !this._helpMatch(q, a, typed));
    return `<div class="bar-actions"><h2>${_t("help.common_questions")}</h2></div>
      <input type="text" id="help-q" value="${esc(typed)}" placeholder="${_t("help.search_the_questions")}" aria-label="${_t("help.search_the_questions")}" style="margin-bottom:12px">
      <div class="faqs">${items}</div>
      <div class="card empty" id="help-none" ${none ? "" : "hidden"}><h3>${_t("help.nothing_matches")}</h3></div>
      <div class="card" style="margin-top:12px"><p style="margin:0">${_t("help.not_answered_here")}</p>
        <div style="margin-top:10px"><button class="btn sm" data-act="help-go" data-id="diagnostics" data-sub=""><ha-icon icon="mdi:stethoscope" style="--mdc-icon-size:16px"></ha-icon>${_t("help.go_diagnostics")}</button></div></div>`;
  },

  // Typing in the search box: entries are shown or hidden where they are (no redraw, so the box keeps its caret).
  _helpFilter(typed) {
    this._helpQ = typed;
    const byId = new Map(this._helpEntries().map(([id, , q, a]) => [id, this._helpMatch(q, a, typed)]));
    for (const c of this.shadowRoot.querySelectorAll("[data-faq]")) c.hidden = !byId.get(c.dataset.faq);
    const none = this.shadowRoot.getElementById("help-none");
    if (none) none.hidden = [...byId.values()].some(Boolean);
  },

  // An entry opened or closed.
  _helpToggle(id) {
    const open = new Set(this._helpOpen || []);
    if (open.has(id)) open.delete(id); else open.add(id);
    this._helpOpen = open;
    this._render();
  },

  // A help link elsewhere (U.helpLink): the Help tab, with that entry open and in view, the search cleared.
  _helpShow(id) {
    if (this._modal) this._closeModal();
    this.tab = "help"; this._helpQ = ""; this._helpOpen = new Set([id]);
    this._render();
    const c = this.shadowRoot.querySelector(`[data-faq="${id}"]`);
    if (c && c.scrollIntoView) c.scrollIntoView({ block: "start" });
  },

  // An entry's button: its tab, and for Settings its sub-tab.
  _helpGo(tab, sub) {
    this.tab = tab;
    this._render();
    if (sub) this._settingsSub(sub);                 // (as a click on the sub-tab: kept for "Open on the last tab" too)
    return this._tabLoad();
  },
  };
};
