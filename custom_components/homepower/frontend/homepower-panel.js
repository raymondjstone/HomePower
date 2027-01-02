/* HomePower sidebar panel - dependency-free web component for Home Assistant.
   The panel is split over several files (panel-*.js). Each adds its methods to the class below; they are loaded with
   this file's own ?v= tag so a new version is never mixed with cached old parts. */
const V = new URL(import.meta.url).search;
// Which panel files this page runs (the ?v= tag Home Assistant loaded it with). After an update and a restart of Home
// Assistant, an open page keeps running these older files (a custom element cannot be redefined): the server tells the
// page its tag, and a page whose tag differs reloads itself (see _checkVersion).
const MY_TAG = new URLSearchParams(V).get("v") || "";
// A tag is the version and a hash of the files. The same files under another version label (a beta made a release) are not older.
const filesOf = (tag) => String(tag).split("-").pop();
const LIVE_FRESH_MS = 60000;      // live updates come every cycle (10 s): none for this long and the page has no current reading
const FILES = ["overview", "charts", "schedules", "inverters", "reserve", "details", "plan", "insights", "diag", "settings", "history", "flow", "meters", "sockets", "ihd", "map", "powercuts", "weather", "lightning", "help"];
// The parts are fetched in the background: the panel element exists at once and shows a loading page with the sidebar
// button, instead of Home Assistant showing a blank page until every file has arrived.
let U, MODES, SERIES, DAYS, esc, fmtW, fmtKwh, slug, CSS, _t, en;
// One of HomePower's files. A request that fails, or says nothing for a while (a stalled connection), is made again under a
// new address (a browser may remember a failed one), and the first that arrives is used: one lost request must not leave the
// page blank until somebody refreshes it. Given up, with the reason, when every try failed or nothing came for a minute.
let retries = 0;
const loadFile = (path, get = (url) => import(url), quiet = 8000, giveUp = 60000) => new Promise((resolve, reject) => {
  let left = 3, open = 0, over = false;
  const timers = [];
  const end = (fn, v) => { over = true; timers.forEach(clearTimeout); fn(v); };
  const go = () => {
    if (over || !left) return;
    const again = left-- < 3;
    open++;
    const next = setTimeout(go, quiet);
    timers.push(next);
    get(path + V + (again ? (V ? "&" : "?") + "retry=" + ++retries : "")).then((m) => { if (!over) end(resolve, m); }, (e) => {
      if (over) return;
      open--;
      clearTimeout(next);
      if (left) timers.push(setTimeout(go, quiet / 8)); else if (!open) end(reject, e);      // (a second later)
    });
  };
  timers.push(setTimeout(() => end(reject, new Error(`no answer for ${path}`)), giveUp));
  go();
});
const READY = (async () => {
  const [u, enTexts, ...parts] = await Promise.all([loadFile("./panel-util.js"), loadFile("./i18n/en.js"), ...FILES.map((f) => loadFile("./panel-" + f + ".js"))]);
  U = u;
  U.setTexts(enTexts.default, null, enTexts.LANGS);   // English; the user's language is laid over it once known (_useLang)
  ({ MODES, SERIES, DAYS, esc, fmtW, fmtKwh, slug, CSS, _t, en } = U);
  // Add each part's methods (and getters) to the class.
  for (const part of parts) Object.defineProperties(HomePowerPanel.prototype, Object.getOwnPropertyDescriptors(part.default(U)));
})();
READY.catch(() => {});      // shown on the page by _init
// Text shown before the panel's files (its translations among them) can have loaded, or when they could not: English.
const pre = (s) => s;

// What shows while the parts and the first data load (no dependency on the parts' styles).
const SHELL_CSS = `:host{display:block;color:var(--primary-text-color);min-height:100vh;font-family:var(--ha-font-family-body,var(--paper-font-body1_-_font-family,Roboto,sans-serif))}
:host([safe]){box-sizing:border-box;padding:0 var(--safe-area-content-inset-right,var(--safe-area-inset-right,0px)) var(--safe-area-inset-bottom,0px) var(--safe-area-content-inset-left,var(--safe-area-inset-left,0px))}
:host([safe]) header{border-top:var(--safe-area-inset-top,0px) solid transparent}
header{display:flex;align-items:center;gap:12px;padding:12px 20px;background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,#fff)}
h1{font-size:20px;font-weight:500;margin:0;display:flex;align-items:center;gap:8px}
.wait{display:flex;flex-direction:column;align-items:center;gap:14px;padding:64px 16px;color:var(--secondary-text-color);text-align:center}
.spin{width:36px;height:36px;border-radius:50%;border:4px solid var(--divider-color,#ddd);border-top-color:var(--primary-color,#03a9f4);animation:r 1s linear infinite}
@keyframes r{to{transform:rotate(360deg)}}
button{font:inherit;padding:8px 16px;border-radius:8px;border:1px solid var(--divider-color);background:var(--card-background-color);color:var(--primary-text-color);cursor:pointer}`;

// The dashboard "Add as a dashboard" makes (Settings > System): Home Assistant can make that one its default, not this panel.
const DASHBOARD_URL = "home-power";
// Its configuration: one panel view of the page card. Not the dashboard strategy: Home Assistant gives up on a strategy whose
// file has not loaded within a few seconds (after a restart, say), while a card whose file comes late is drawn when it comes.
const DASHBOARD = { views: [{ type: "panel", path: "home-power", icon: "mdi:home-battery", cards: [{ type: "custom:homepower-page-card" }] }] };

// What tells one control from another when the page is drawn again: the focused one is found by these
// Which control in `box` has the keyboard, by what it does and its place among those alike; and the same one in what is drawn anew.
const focusWhat = (e) => [e.tagName, ...FOCUS_BY.map((k) => e.getAttribute(k)), e.tagName === "SUMMARY" ? e.textContent : ""].join("\n");
const focusAlike = (box, what) => [...box.querySelectorAll("button,a,input,select,textarea,summary,[tabindex]")].filter((e) => focusWhat(e) === what);
const focusPlace = (box, e) => { if (!e || !box.contains(e)) return null; const what = focusWhat(e); return { what, nth: focusAlike(box, what).indexOf(e) }; };
// Tables and logs wider or longer than their box, with nothing in them to tab to: the keyboard can go to the box and scroll it (Safari
// does not do that by itself, #972). Looked for when Tab is pressed, so that drawing the page measures nothing.
const reachScrollers = (root) => {
  for (const b of root.querySelectorAll(".tblw,.log,[style*='overflow:auto']")) {
    if ((b.scrollWidth <= b.clientWidth && b.scrollHeight <= b.clientHeight) || b.querySelector("button,a,input,select,textarea,summary")) continue;
    const head = b.closest(".card,.modal")?.querySelector("h2,h3");
    b.tabIndex = 0; b.setAttribute("role", "group");
    if (head) b.setAttribute("aria-label", head.textContent.trim());
  }
};
// The boxes on the page that scroll by themselves (the row of tabs, wide tables, lists), each under a name it has again once the page is
// drawn anew: its class and its card's heading. Those scrolled keep their place (#1115).
const scrollers = (box) => {
  const seen = {};
  return [...box.querySelectorAll("nav,.tblw,.log,.set-res,[style*='overflow:auto']")].map((e) => {
    const k = `${e.className || e.localName}|${(e.closest(".card")?.querySelector("h2,h3") || {}).textContent || ""}`;
    seen[k] = (seen[k] || 0) + 1;
    return [`${k}|${seen[k]}`, e];
  });
};
const focusAgain = (box, place) => { if (place && place.what.startsWith("DIV")) reachScrollers(box); const e = place && focusAlike(box, place.what)[place.nth]; if (e) e.focus({ preventScroll: true }); return !!e; };
const FOCUS_BY = ["id", "data-act", "data-id", "data-tab", "data-k", "data-dir", "data-flag", "data-i", "data-chart", "data-key", "data-m", "data-r", "data-h"];

class HomePowerPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.tab = "overview";
    this.data = { devices: [], schedules: [], settings: {}, presets: {}, live: { devices: {}, events: [] } };
    this.live = { devices: {}, events: [] };
    this._hist = {};
    this._lastSample = 0;
    this._lastRender = 0;
    this._touched = new Set();      // the settings changed on the page and not saved yet (their fields' ids)
    this._modal = null;
    this._loaded = false;
  }

  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    // dates in the user's way, never month first unless they chose it (once the parts have loaded, if they have not yet)
    if (U) U.setLocale(h); else READY.then(() => U.setLocale(this._hass), () => {});
    this.toggleAttribute("dark", !!(h && h.themes && h.themes.darkMode));     // theme-aware text colours (panel-util CSS)
    if (first) this._init();
    this._useLang(h);
    this._sample();
  }

  // The panel's texts in Home Assistant's language (a translation shipped in i18n/), English where there is none or a text
  // is missing from it. Followed when the user changes their language while the panel is open.
  async _useLang(h) {
    const lang = (h && ((h.locale && h.locale.language) || h.language)) || "en";
    if (lang === this._lang) return;
    this._lang = lang;
    this.lang = "en"; this.dir = "ltr";             // English text is laid out as English, whatever Home Assistant's direction (#1031)
    let local = null;
    try {
      await READY;
      const code = U.langFor(lang);
      if (code) local = (await import(`./i18n/${code}.js${V}`)).default;
    } catch (e) {
      if (!U) return;                               // the panel itself could not load: _init says so
    }
    if (this._lang !== lang) return;                // changed again while this one loaded
    U.setTexts(null, local);
    if (local) { this.lang = lang; this.removeAttribute("dir"); }      // a translation: Home Assistant's own direction
    if (this._loaded) this._render();
  }

  set panel(v) { this._panel = v; if (this.isConnected) this._keepClear(); }

  set route(v) {}

  disconnectedCallback() {
    if (this._watchStop) this._watchStop();         // a register watch must not keep reading the battery while the panel is not shown
    if (this._unsub) { this._unsub.then?.((u) => u(), () => {}); this._unsub = null; }
    clearInterval(this._timer);
    this._timer = null;
    if (this._onBack) this._win.removeEventListener("popstate", this._onBack);
  }

  // On a phone whose screen goes behind the status bar, the notch and the bottom edge, the page keeps clear of them itself (the
  // top bar's colour fills the space above it, also when scrolled): #1078. Not in a dashboard, whose own toolbar is above it,
  // nor inside a Home Assistant that already left that room (its files new, itself not restarted yet).
  _keepClear() {
    const box = this.parentElement;
    this.toggleAttribute("safe", !!(this._panel && this._panel.config && this._panel.config._panel_custom) && !(box && box.style.paddingTop));
  }

  // Home Assistant may detach the panel (a hidden tab) and attach the same element again later: pick the live feed up again.
  connectedCallback() {
    this._keepClear();
    this._win.addEventListener("popstate", this._onBack ||= () => this._back());
    this._goingBack = false;
    this._formLeft();                     // (the page loaded again with a form open: the step made for it goes)
    if (!this._parts || this._timer || !this._hass) return;          // still starting (_init sets it all up) or never left
    this._timer = setInterval(() => this._tick(false), 2000);
    if (!this._loaded) return;            // left before the first load worked: the timer retries it, then subscribes
    this._subscribeIfNeeded();
    // (what was typed into Settings and not saved yet stays: a look at another page of Home Assistant detaches the panel)
    this._keepForm = true;
    this._reload().finally(() => { this._keepForm = false; });
  }

  set narrow(v) { this._narrow = v; const mb = this.shadowRoot && this.shadowRoot.querySelector("ha-menu-button"); if (mb) mb.narrow = v; }

  // A page with the sidebar button and a spinner (or what went wrong), drawn before the parts have loaded.
  _shell(msg, failed) {
    this.shadowRoot.innerHTML = pre(`<style>${SHELL_CSS}</style><header><ha-menu-button></ha-menu-button><h1>Home Power</h1></header>
      <div class="wait">${failed ? "" : `<div class="spin"></div>`}<div id="msg"></div>${failed ? `<button id="again">Try again</button>` : ""}</div>`);
    this.shadowRoot.getElementById("msg").textContent = msg;
    const mb = this.shadowRoot.querySelector("ha-menu-button");
    if (mb) { mb.hass = this._hass; mb.narrow = this._narrow; }
    const again = this.shadowRoot.getElementById("again");
    if (again) again.addEventListener("click", () => location.reload());
  }

  async _init() {
    this._shell(pre("Loading HomePower…"));
    const first = this._hass.callWS({ type: "homepower/get" });     // the data is fetched while the parts load, not after
    first.catch(() => {});
    try {
      await READY;
    } catch (e) {
      this._shell(pre(`HomePower's panel could not load (${e.message || e}). This usually clears after a refresh; if not, restart Home Assistant.`), true);
      return;
    }
    this.shadowRoot.innerHTML = `<style>${CSS}</style><div id="app"></div><div id="modal"></div><div id="tip" role="status" hidden></div>`;
    // Whatever is drawn (pages, dialogs, the parts of the battery form filled in later), each field's label is linked to it.
    if (!this._labelObs && typeof MutationObserver !== "undefined") {
      this._labelObs = new MutationObserver(() => { this._linkLabels(this.shadowRoot); this._plotRehover(); });
      this._labelObs.observe(this.shadowRoot, { childList: true, subtree: true });
    }
    this.shadowRoot.addEventListener("click", (e) => { this._press = false; this._click(e); });
    this.shadowRoot.addEventListener("pointerdown", (e) => { this._finger = e.pointerType === "touch"; });
    this.shadowRoot.addEventListener("click", (e) => this._tipTap(e));
    this.shadowRoot.addEventListener("change", (e) => this._change(e));
    this.shadowRoot.addEventListener("input", (e) => this._input(e));
    this.shadowRoot.addEventListener("focusin", (e) => this._fillEntityList(e.target));
    this.shadowRoot.addEventListener("pointerdown", (e) => this._reserveHold(e));
    this.shadowRoot.addEventListener("pointerdown", () => this._pressed());
    // The wheel scrolls the page; over a number field being edited it would count that number up or down, unnoticed (#1122).
    this.shadowRoot.addEventListener("wheel", (e) => { const a = this.shadowRoot.activeElement; if (a && a === e.target && a.type === "number") a.blur(); }, { passive: true });
    for (const k of ["focusin", "input", "keydown", "pointerdown"]) this.shadowRoot.addEventListener(k, () => { this._handAt = Date.now(); if (k === "pointerdown") this._focusDue = null; });
    this.shadowRoot.addEventListener("keydown", (e) => this._key(e));
    for (const k of ["pointermove", "pointerdown"]) this.shadowRoot.addEventListener(k, (e) => this._plotHover(e));    // a chart's values (#279)
    this.shadowRoot.addEventListener("pointerout", (e) => this._plotOut(e));
    this._parts = true;
    this._render();                                  // the page with 'Loading' until the data arrives, never a blank one
    await this._reload(first);
    // Detached while that load ran: nothing starts now (connectedCallback does it on the way back). Attached again meanwhile:
    // connectedCallback already started the timer, so a second one is not started beside it.
    if (!this.isConnected) return;
    if (this._loaded) this._subscribeIfNeeded();     // otherwise the retry in _tick subscribes once a load works
    if (!this._timer) this._timer = setInterval(() => this._tick(false), 2000);
  }

  _subscribe() {
    // the old subscription (if any) is dropped first; it may already be dead (Home Assistant restarted), so failing is fine
    if (this._unsub) this._unsub.then?.((u) => { try { Promise.resolve(u()).catch(() => {}); } catch (e) { /* already gone */ } }, () => {});
    const p = this._hass.connection.subscribeMessage((msg) => { const ev = this._received(msg); this._checkVersion(ev.asset_tag); this.live = ev; this._liveAt = Date.now(); for (const k of ["paused", "safe"]) if (ev[k] !== undefined) this.data[k] = ev[k]; this._tick(true); this._followConfig(ev.config_tag); }, this._allParts ? { type: "homepower/subscribe" } : { type: "homepower/subscribe", changes: true });
    this._unsub = p;
    Promise.resolve(p).catch(() => { this._allParts = !this._allParts; if (this._unsub === p) this._unsub = null; });   // refused (still starting): subscribe again later
  }

  // A live update: the whole view, or only its parts that changed since the last one (#873). They go onto what the server sent,
  // not onto this.live, which this page may have changed itself meanwhile. (An older HomePower, its files updated and Home
  // Assistant not restarted yet, refuses "changes": the next try asks for whole views.)
  _received(msg) {
    this._sent = msg.changed ? { ...this._sent, ...msg.changed } : msg;
    for (const k of msg.gone || []) delete this._sent[k];
    return { ...this._sent };
  }

  // Something was changed elsewhere (another tab, a phone, the Configure dialog): this page takes it over, so that its next
  // switch or save does not put the old version back (#780). Not while a form is open (the next update asks again), and what
  // was changed in Settings here and not saved yet stays.
  async _followConfig(tag) {
    if (!tag || !this._loaded || this._modal || this._following || tag === this.data.config_tag) return;
    this._following = true;
    try {
      const data = await this._hass.callWS({ type: "homepower/get" });
      if (this._modal) return;
      this.data = data;
      if (this.tab === "settings") { this._keepForm = this._onlyTouched = true; try { this._render(); } finally { this._keepForm = this._onlyTouched = false; } }
      else this._tick(true);
    } catch (e) { /* the next update tries again */ } finally { this._following = false; }
  }

  _touch(t) { const f = t && t.closest && t.closest('[id^="st-"]'); if (f) this._touched.add(f.id); }

  // The server has newer panel files than this page runs (HomePower was updated and Home Assistant restarted): reload the
  // page, which fetches them, so a forced refresh is never needed. Not in the middle of a form (it waits until the form is
  // closed, with a banner meanwhile), and only once for each version: if the browser still hands back the old files, the
  // banner asks for a reload instead of reloading over and over.
  _checkVersion(serverTag) {
    if (!serverTag || !MY_TAG || filesOf(serverTag) === filesOf(MY_TAG)) { this._staleTag = null; return; }
    this._staleTag = serverTag;
    // Home Assistant still starting: a reload now would leave the user on its launch screen. The next live update asks again.
    const ha = ((this._hass && this._hass.config) || {}).state;
    if (ha && ha !== "RUNNING") return;
    let tried = null;
    try { tried = sessionStorage.getItem("homepower.reloadedFor"); } catch (e) { /* storage unavailable */ }
    if (this._modal || tried === serverTag) return;       // shown as a banner (_render); a form open: tried again when it closes
    try { sessionStorage.setItem("homepower.reloadedFor", serverTag); } catch (e) { /* storage unavailable */ }
    this._reloadPage();
  }

  _reloadPage() { location.reload(); }

  _subscribeIfNeeded() {
    if (!this._unsub) this._subscribe();
  }

  async _reload(pending) {
    try {
      this.data = await (pending || this._hass.callWS({ type: "homepower/get" }));
      this._checkVersion((this.data.versions || {}).asset_tag);
      this.live = this.data.live || this.live;
      if (this.data.live) this._liveAt = Date.now();
      this._loaded = true;
      this._loadError = null;                       // a later success clears an earlier failure
    } catch (e) {
      this._loadError = U.errText(e);
    }
    this._render();
  }

  // ---- live data -------------------------------------------------------
  _num(eid) {
    const s = eid && this._hass.states[eid];
    const v = s ? parseFloat(s.state) : NaN;
    return Number.isFinite(v) ? v : null;
  }

  // Online / Readings stale / Waiting for readings / Offline, as a chip. Offline only once reads have failed for the
  // "offline after" time (Settings > Limits), or the network says the battery is not there.
  _linkChip(r) {
    const mins = (this.data.settings || {}).offline_after_min || 5;
    const why = _t("panel.homepower_could_not_read_it_just", { mins });
    const last = r.lv && r.lv.last_read_ok ? ` ${_t("panel.last_good_read", { p0: new Date(r.lv.last_read_ok).toLocaleTimeString(U.loc(), this._tzOpt({ hour: "2-digit", minute: "2-digit", second: "2-digit" })) })}` : "";
    if (r.online && r.stale) return `<span class="chip warn" title="${esc(why + last)}">${_t("panel.readings_stale")}</span>${U.helpLink("offline")}`;
    if (r.online) return `<span class="chip">${_t("panel.online")}</span>`;
    if (r.waiting) return `<span class="chip warn" title="${esc(why)}">${_t("panel.waiting_for_readings")}</span>`;
    return `<span class="chip bad">${_t("panel.offline")}</span>${U.helpLink("offline")}`;
  }

  // A power entity in W, whatever unit it is shown in: a kW sensor read as it stands would show 1000 times too small (the server scales it the same way).
  _watts(eid) {
    const v = this._num(eid);
    const unit = v == null ? "" : String((this._hass.states[eid].attributes || {}).unit_of_measurement || "").trim();
    return v == null ? v : v * (U.UNITS.power[unit] ?? (/^kw$/i.test(unit) ? 1000 : 1));
  }

  _reading(d) {
    const e = d.entities || {};
    const lv = (this.live.devices || {})[d.device_id] || {};
    if (d.driver && d.driver !== "entities") {  // HomePower talks to this battery itself
      // stale: this cycle's read failed but not for long (another Modbus client may hold the battery): the last reading is shown
      return { soc: lv.soc ?? null, power: lv.power_w ?? null, online: !!lv.online, stale: !!lv.stale, waiting: !lv.online && lv.link === "stale", lv };
    }
    const bad = (k) => { const st = e[k] && this._hass.states[e[k]]; return !st || ["unavailable", "unknown"].includes(st.state); };
    // Whichever control entity this battery family has tells us whether it is reachable.
    const probe = ["mode", "work_mode", "engage", "backup_reserve", "soc"].find((k) => e[k]);
    const online = probe ? !bad(probe) : false;
    let p = this._watts(e.power);
    if (p != null && d.invert_power) p = -p;
    // no battery power sensor (an EcoFlow power station through EcoFlow-Cloud): as HomePower works it out (#943)
    if (p == null && online && lv.online && !lv.stale) p = lv.power_w ?? null;
    // its integration reports it unavailable, but not for long yet: waiting, not offline (the same rule as a direct battery)
    return { soc: this._num(e.soc), power: p, online, waiting: !online && lv.link === "stale", lv };
  }

  _gridW() {
    // Only the server's figure (meter sensors, units, energy counters, export, Glow): the sensor's own state may be a kWh
    // counter or in kW, so it is never shown as it stands.
    return this.live.grid_w ?? null;
  }

  _sample() {
    const now = Date.now();
    if (now - this._lastSample < 5000 || !this._loaded) return;
    this._lastSample = now;
    // No live update for a minute (Home Assistant restarting, the connection lost, the computer asleep): what the page last
    // heard is no reading of now. Recorded as none, the charts show a gap, not the old figures drawn flat across it.
    const fresh = now - (this._liveAt || 0) < LIVE_FRESH_MS;
    for (const d of this.data.devices) {
      const r = this._reading(d);
      const h = (this._hist[d.device_id] ||= []);
      const ok = !r.stale && fresh;                                   // a held (stale) reading is not a new sample
      h.push({ t: now, p: ok ? r.power : null, s: ok && r.online && r.soc != null ? r.soc : null });   // an offline battery's last level is no reading of now
      while (h.length && h[0].t < now - 24 * 3600e3) h.shift();
    }
    const g = fresh ? this._gridW() : null;
    (this._hist.__grid ||= []).push({ t: now, p: g });
    while (this._hist.__grid.length && this._hist.__grid[0].t < now - 24 * 3600e3) this._hist.__grid.shift();
  }

  _tick(force) {
    if (!this._loaded || this._loadError) {         // a load failed (Home Assistant still starting, the connection lost for a moment, #1287): keep trying
      if (!this._retrying && Date.now() - (this._lastTry || 0) > 8000) {
        this._retrying = true; this._lastTry = Date.now();
        this._keepForm = true;                       // (what was typed in Settings meanwhile stays)
        this._reload().then(() => { if (this._loaded) this._subscribeIfNeeded(); }).finally(() => { this._retrying = this._keepForm = false; });
      }
      return;
    }
    const now = Date.now();
    // No live update for a minute although the page is loaded: the subscription is dead. After a restart Home Assistant
    // subscribes an open page again by itself, but if that comes before HomePower has started it is refused, and nothing
    // would try again: the page would sit on old figures (and never hear that there is a newer version). Try again, every
    // 30 s until updates come.
    if (now - (this._liveAt || 0) > LIVE_FRESH_MS && now - (this._resubAt || 0) > 30000) {
      this._resubAt = now;
      this._subscribe();
    }
    if (this._modal || this._selecting(now) || this._typing(now)) return;
    const busy = this.tab === "diagnostics" && !!this.shadowRoot.querySelector('[id^="reg-t-"]');   // a register list is open: a refresh would wipe its filter
    if (!force && now - this._lastRender < 1900) return;
    // tabs that show live readings and have nothing typed into outside a form (a form open stops this, above): redrawn as readings come
    this._reservesDue();
    if (["overview", "flow", "schedules", "inverters", "meters", "sockets", "powercuts", "weather", "lightning"].includes(this.tab)) this._render();
    else if (this.tab === "settings") { this._pcPatch(); this._wxPatch(); this._ltPatch(); }
    else if (["plan", "insights", "diagnostics", "ihd"].includes(this.tab) && now - (this._lastTabLoad || 0) > 30000 && !(this._watch && this._watch.timer) && !busy) this._tabLoad();
  }

  async _tabLoad() {
    if (this._modal) return;
    this._lastTabLoad = Date.now();
    this._tabError = null;
    const no = (this._tabLoads = (this._tabLoads || 0) + 1);      // (another tab, or day, picked while this is still loading: #1069)
    try {
      if (this.tab === "inverters") this._loadReserves().then(() => { if (this.tab === "inverters" && !this._modal) this._render(); });      // (a battery slow to answer holds nothing up)
      if (this.tab === "meters" || this.tab === "inverters") await this._loadFoundMeters(false);     // Inverters lists found plug-in solar too
      else if (this.tab === "plan") this._preview = await this._hass.callWS({ type: "homepower/preview", hours: 24 });
      else if (this.tab === "settings") this._backups = ((await this._hass.callWS({ type: "homepower/backups" }).catch(() => ({ backups: [] }))).backups) || [];
      else if (this.tab === "diagnostics") this._diag = await this._hass.callWS({ type: "homepower/diagnostics" });
      else if (this.tab === "ihd") this._ihd = await this._hass.callWS({ type: "homepower/ihd" });
      else if (this.tab === "insights") {
        this._energyPrefs = await this._hass.callWS({ type: "energy/get_prefs" }).catch(() => null);   // the Energy dashboard's set-up
        await this._loadHistory();
        this._tariffs = await this._hass.callWS({ type: "homepower/tariffs/compare", days: 30 }).catch((e) => ({ error: U.errText(e) }));
        const day = this._solarDay;
        const cmp = await this._hass.callWS({ type: "homepower/solar_forecast", days: 30, ...(day ? { day } : {}) }).catch(() => null);
        if (day === this._solarDay) this._solarCmp = cmp;
      }
    } catch (e) { if (no === this._tabLoads) this._tabError = U.errText(e); }
    if (!this._modal) this._render();
  }

  // Settings > Open on the last tab (#311, off by default): the tab is kept in this browser; once the settings have loaded, the
  // panel opens on it (if it is still a tab and nothing chose another first). Switched off, the kept tab is forgotten.
  _rememberTab(ids) {
    const on = !!(this.data.settings || {}).remember_tab;
    try {
      if (!this._tabRestored) {
        this._tabRestored = true;
        const was = on ? localStorage.getItem("homepower.tab") : null;
        const kept = was === "batteries" ? "inverters" : was;      // kept before the Batteries tab became Inverters (#499)
        if (kept && kept !== this.tab && ids.includes(kept) && this.tab === "overview") { this.tab = kept; this._tabLoad(); }
        if (on && !this._setSub) this._setSub = localStorage.getItem("homepower.settingsSub");     // and Settings' sub-tab
      }
      if (on) localStorage.setItem("homepower.tab", this.tab); else { localStorage.removeItem("homepower.tab"); localStorage.removeItem("homepower.settingsSub"); }
    } catch (e) { /* storage unavailable: the panel opens on Overview as usual */ }
  }

  // A button held down stays the same button until it is let go: drawn anew in between, the press would do nothing (#1116).
  _pressed() {
    if (this._press) return;
    this._press = true;
    const ends = ["pointerup", "pointercancel", "blur"];
    const end = () => {
      for (const k of ends) window.removeEventListener(k, end, true);
      setTimeout(() => { this._press = false; if (this._late) { this._late = false; if (!this._modal) this._render(); } }, 60);      // (the click comes after it)
    };
    for (const k of ends) window.addEventListener(k, end, true);
  }

  // Text on the page is selected (to copy it): readings wait for it, for half a minute at most.
  _selecting(now) {
    const s = this.shadowRoot.getSelection ? this.shadowRoot.getSelection() : document.getSelection && document.getSelection();
    if (!s || s.isCollapsed || !s.anchorNode || !this.shadowRoot.contains(s.anchorNode)) { this._selAt = 0; return false; }
    this._selAt = this._selAt || now;
    return now - this._selAt < 30000;
  }

  // A field on the page is being typed or chosen in: drawn anew, its open list would shut and its cursor jump to the end. Readings
  // wait until it is left, or until nothing has been done in it for a quarter of a minute.
  _typing(now) {
    const e = this.shadowRoot.activeElement;
    return !!e && e.matches("input:not([type=checkbox]):not([type=radio]), select, textarea") && now - (this._handAt || 0) < 15000;
  }

  // ---- rendering -------------------------------------------------------
  _render() {
    const app = this.shadowRoot.getElementById("app");
    if (!app || this._rsvDrag) return;                 // (a reserve's handle is being dragged, #788)
    if ((this._press || this._mapHeld) && !this._keepForm && this._drawnTab === this.tab) { this._late = true; return; }      // (drawn when the press ends: below)
    this._lastRender = Date.now();
    const tabs = [["overview", "mdi:view-dashboard", _t("panel.overview")], ["flow", "mdi:home-lightning-bolt-outline", _t("panel.flow")], ["plan", "mdi:target", _t("panel.plan")], ["schedules", "mdi:calendar-clock", _t("panel.schedules")], ["inverters", "mdi:home-battery", _t("panel.inverters")], ["meters", "mdi:meter-electric", _t("panel.meters")], ["ihd", "mdi:home-analytics", _t("panel.ihd")], ["sockets", "mdi:power-socket-uk", _t("panel.sockets")], ...(this._pcOn() ? [["powercuts", "mdi:transmission-tower-off", _t("panel.power_cuts")]] : []), ...(this._wxOn() ? [["weather", "mdi:weather-lightning-rainy", _t("panel.weather")]] : []), ...(this._ltOn() ? [["lightning", "mdi:flash-alert", _t("panel.lightning")]] : []), ["insights", "mdi:chart-line", _t("panel.insights")], ["settings", "mdi:cog", _t("panel.settings")], ["diagnostics", "mdi:stethoscope", _t("panel.diagnostics")], ["help", "mdi:help-circle-outline", _t("panel.help")]];
    if (this._loaded) this._rememberTab(tabs.map((x) => x[0]));
    let body = "";
    try {
      if (!this._loaded && !this._loadError) body = `<div class="card empty"><h3>${_t("panel.loading_homepower")}</h3></div>`;
      else if (!this._loaded) body = `<div class="card empty"><ha-icon icon="mdi:alert-circle"></ha-icon><h3>${_t("panel.couldn_t_load_homepower")}</h3>${esc(this._loadError)}</div>`;
      else if (this.tab === "overview") body = this._overview();
      else if (this.tab === "flow") body = this._flowView();
      else if (this.tab === "schedules") body = this._schedules();
      else if (this.tab === "inverters") body = this._inverters();
      else if (this.tab === "meters") body = this._meters();
      else if (this.tab === "sockets") body = this._sockets();
      else if (this.tab === "ihd") body = this._ihdView();
      else if (this.tab === "powercuts") body = this._powercutsView();
      else if (this.tab === "weather") body = this._weatherView();
      else if (this.tab === "lightning") body = this._lightningView();
      else if (this.tab === "plan") body = this._planView();
      else if (this.tab === "insights") body = this._insightsView();
      else if (this.tab === "diagnostics") body = this._diagView();
      else if (this.tab === "help") body = this._helpView();
      else body = this._settingsView();
      // (one read lost on a page that is loaded: it stays, with what was typed in it, and says so; _tick tries again, #1452)
      if (this._loaded && this._loadError) body = `<div class="strip" role="alert"><ha-icon icon="mdi:alert-circle"></ha-icon><span>${_t("panel.couldn_t_load_homepower")}: ${esc(this._loadError)}</span></div>${body}`;
    } catch (e) {
      // A drawing error must never leave a blank page (it would repeat on every refresh): say what failed, keep the tabs usable.
      if (String(e) !== this._lastDrawError) { this._lastDrawError = String(e); console.error("HomePower: could not draw the", this.tab, "tab", e); }
      const where = ((e && e.stack) || "").split("\n").slice(0, 3).join("\n");
      body = `<div class="card empty"><ha-icon icon="mdi:alert-circle"></ha-icon><h3>${_t("panel.this_tab_could_not_be_shown")}</h3>
        <p>${_t("panel.something_in_the_current_readings_tripped", { p0: esc(this.tab) })}</p><pre style="white-space:pre-wrap;text-align:left;font-size:12px">${esc(U.errText(e))}
${esc(where)}</pre></div>`;
    }
    const paused = !!this.data.paused;
    const html = `<header><ha-menu-button></ha-menu-button><h1><ha-icon icon="mdi:home-battery"></ha-icon>${_t("panel.home_power")}</h1>
      <button class="btn sm" data-act="flag" data-flag="backup" data-on="${this.live.backup ? 0 : 1}" title="${this.live.backup_by ? _t("panel.backup_on_by_trigger") : _t("panel.keep_a_reserve_for_power_cuts")}">${this.live.backup ? _t("panel.backup_on") : _t("panel.backup_mode")}</button>
      <button class="btn sm" data-act="flag" data-flag="away" data-on="${this.live.away ? 0 : 1}" title="${_t("panel.use_the_away_schedules")}">${this.live.away ? _t("panel.away_on") : _t("panel.away_mode")}</button>
      <button class="btn sm" data-act="pause" title="${_t("panel.stop_homepower_sending_any_commands")}">${paused ? _t("panel.resume_control") : _t("panel.pause_control")}</button>
      <button class="btn sm ${this.data.safe ? "pri" : ""}" data-act="safe" title="${_t("panel.hand_every_battery_back_to_its")}">${this.data.safe ? _t("panel.leave_safe_mode") : _t("panel.safe_mode")}</button></header>
      ${!paused && (this.data.settings || {}).dry_run ? `<div style="background:#2563eb;color:#fff;padding:10px 20px;font-weight:500">${_t("panel.test_run_homepower_works_out_its")}</div>` : ""}
      ${this._staleTag ? `<div style="background:#2563eb;color:#fff;padding:10px 20px;font-weight:500;display:flex;gap:12px;align-items:center;flex-wrap:wrap">${_t("panel.homepower_has_been_updated_this_page")} <button class="btn sm" data-act="reload-page">${_t("panel.reload_now")}</button></div>` : ""}
      ${this._updateStrip()}
      ${paused ? `<div style="background:#b45309;color:#fff;padding:10px 20px;font-weight:500">${_t("panel.homepower_is_paused_it_is_only")} ${U.helpLink("pause", true)}</div>` : ""}
      <nav>${tabs.map(([k, i, l]) => k === "help"      // Help: its icon alone, at the end, so twelve tabs still fit a laptop's width
        ? `<button class="${this.tab === k ? "on" : ""}" style="margin-left:auto" data-tab="${k}" title="${l}" aria-label="${l}"><ha-icon icon="${i}"></ha-icon></button>`
        : `<button class="${this.tab === k ? "on" : ""}" data-tab="${k}"><ha-icon icon="${i}"></ha-icon>${l}</button>`).join("")}</nav>
      <main>${body}</main>`;
    if (html === this._lastHtml) { if (this.tab === "flow") this._flowFigures(); return; }   // Flow: the figures change in place
    this._lastHtml = html;
    // A header button (Pause, Backup, Away, Safe) redraws the page: keep what was typed into Settings and not yet saved.
    // (Not in the sub-tab just saved (_keepExcept): it shows what was saved, as the backend tidied it.)
    // (After a change made elsewhere (_onlyTouched): only what was changed here, the rest shows the new settings.)
    const keep = (e) => (!this._keepExcept || !e.closest(`.setpane[data-sub="${this._keepExcept}"]`)) && (!this._onlyTouched || this._touched.has(e.id));
    const typed = this._keepForm && this.tab === "settings" ? [...app.querySelectorAll('[id^="st-"]')].filter((e) => ("value" in e || "checked" in e) && keep(e)).map((e) => [e.id, e.type === "checkbox" ? e.checked : e.value]) : null;
    // (and the rows of a list: the load rules added and the grid sources' order, which are not single fields)
    const lists = typed ? this._typedLists(keep) : null;
    // The appliance form on the Plan tab sits on a page that readings redraw every few seconds: what was typed in it stays.
    const apTyped = [...app.querySelectorAll('[id^="ap-"]')].filter((e) => e.tagName !== "DATALIST").map((e) => [e.id, e.type === "checkbox" ? e.checked : e.value]);
    // Keyboard focus survives a redraw (readings arrive every few seconds): the same control, found by what it does, is focused again.
    // Several alike (a section's opening line, a chart's Download link): the one at the same place among them.
    // One that is greyed out while it works cannot hold it: it gets it back once it is done, unless the focus went elsewhere (#1456).
    const place = focusPlace(app, this.shadowRoot.activeElement) || (this._focusDue && !this.shadowRoot.activeElement ? this._focusDue : null);
    // Open sections (<details>) stay open: readings redraw the page every few seconds, which would otherwise shut them again.
    const opened = new Map([...app.querySelectorAll("details")].map((e) => [(e.querySelector("summary") || {}).textContent, e.open]));
    const scrolled = new Map(scrollers(app).filter(([k, e]) => (e.scrollLeft || e.scrollTop) && (this._drawnTab === this.tab || k.startsWith("nav|"))).map(([k, e]) => [k, [e.scrollLeft, e.scrollTop]]));
    app.innerHTML = html;
    for (const e of app.querySelectorAll("details")) { const k = (e.querySelector("summary") || {}).textContent; if (opened.has(k)) e.open = opened.get(k); }
    this._focusDue = focusAgain(app, place) && !this.shadowRoot.activeElement ? place : null;
    if (scrolled.size) for (const [k, e] of scrollers(app)) if (scrolled.has(k)) [e.scrollLeft, e.scrollTop] = scrolled.get(k);
    if (this._drawnTab !== this.tab) {                 // another tab: its button in view, when the row of tabs is wider than the screen
      this._drawnTab = this.tab;
      const nav = app.querySelector("nav"), on = nav && nav.querySelector(".on");
      if (on) {
        const n = nav.getBoundingClientRect(), b = on.getBoundingClientRect();
        if (b.right > n.right) nav.scrollLeft += b.right - n.right + 24; else if (b.left < n.left) nav.scrollLeft -= n.left - b.left + 24;
      }
    }
    if (typed) { const now = [...app.querySelectorAll('[id^="st-"]')]; for (const [id, v] of typed) { const e = now.find((x) => x.id === id); if (e) { if (e.type === "checkbox") e.checked = v; else e.value = v; } } }
    if (lists) this._restoreLists(lists);
    for (const [id, v] of apTyped) { const e = app.querySelector("#" + id); if (e) { if (e.type === "checkbox") e.checked = v; else e.value = v; } }
    const mb = app.querySelector("ha-menu-button");
    if (mb) { mb.hass = this._hass; mb.narrow = this._narrow; }
    if (this.tab === "flow") this._flowFigures();
    this._mapHeld = false;
    if (this.tab === "powercuts") this._pcHands();
    if (this.tab === "lightning") this._ltHands();
  }

  // Flow's figures, put in place on every update: an error there is reported once and leaves the last figures, as a drawing
  // error does (it must not escape into the update that brought the reading).
  _flowFigures() {
    try { this._flowPatch(); } catch (e) {
      if (String(e) !== this._lastFlowError) { this._lastFlowError = String(e); console.error("HomePower: could not update the Flow figures", e); }
    }
  }

  _color(i) { return SERIES[i % SERIES.length]; }

  _hours(h) { return h == null ? "–" : h < 1 ? _t("panel.min", { p0: Math.round(h * 60) }) : h >= 48 ? _t("panel.days", { p0: Math.round(h / 24) }) : `${h.toFixed(1)} h`; }

  // ---- events --------------------------------------------------------------
  // A field's <label> sits beside its control (<div class="f"><label>..</label><input ..>) without for=: link them, so a
  // screen reader names the field and a click on the label focuses it. Checkboxes and radio buttons are left alone (a label
  // there usually names the whole group), and an existing for= or aria-label is never changed.
  _linkLabels(root) {
    for (const lab of root.querySelectorAll(".f > label:not([for])")) {
      const ctl = lab.parentElement.querySelector("input:not([type=checkbox]):not([type=radio]):not([type=hidden]), select, textarea");
      if (!ctl || ctl.closest("label") || ctl.hasAttribute("aria-label") || ctl.hasAttribute("aria-labelledby")) continue;
      if (ctl.id) lab.htmlFor = ctl.id;
      else ctl.setAttribute("aria-label", lab.textContent.trim());
    }
  }

  // A form or sheet over the page: the keyboard goes into it, the page behind is out of its reach, and when it closes the keyboard
  // is back on the button that opened it (#970).
  _openModal(html) {
    const app = this.shadowRoot.getElementById("app");
    if (!this._modal) { this._opener = focusPlace(app, this.shadowRoot.activeElement); this._modalEdited = false; }
    this._modal = true;
    this._formData = this.data;                                // what this form was filled in from (#1285)
    this._formStep();
    app.toggleAttribute("inert", true);
    this._modalHtml(html);
  }

  // A phone's Back button closes the form, as it does Home Assistant's own dialogs, rather than leave the page (#1086): an open
  // form is a step in the browser's history, which goes again when the form closes another way.
  get _win() { return this.ownerDocument.defaultView; }

  _formStep() { if (!this._win.history.state?.homepowerForm) this._win.history.pushState({ homepowerForm: true }, ""); }

  _formLeft() {
    if (this._modal || this._goingBack || !this.isConnected || !this._win.history.state?.homepowerForm) return;
    this._goingBack = true;
    this._win.history.back();
  }

  _back() {
    const own = this._goingBack;
    this._goingBack = false;
    if (!this._modal || this._win.history.state?.homepowerForm) return;    // (a Home Assistant dialog over the form closed)
    if (own || this._modalEdited) this._formStep();            // a form opened meanwhile, or changed and not saved (as Escape): it stays
    else this._closeModal();
  }

  // What the open form shows, drawn (again): the same control keeps the keyboard, else the form itself has it.
  _modalHtml(html) {
    const box = this.shadowRoot.getElementById("modal"), place = focusPlace(box, this.shadowRoot.activeElement);
    box.innerHTML = html;
    const m = box.querySelector(".modal");
    if (!m) return;
    m.tabIndex = -1; m.setAttribute("aria-modal", "true");
    if (!focusAgain(box, place)) m.focus({ preventScroll: true });
  }

  _closeModal() {
    const app = this.shadowRoot.getElementById("app"), opener = this._opener;
    this._modal = this._opener = null;
    this.shadowRoot.getElementById("modal").innerHTML = "";
    app.toggleAttribute("inert", false);
    this._render();
    focusAgain(app, opener);
    setTimeout(() => this._formLeft(), 0);                    // (not when another form opens straight after)
    if (this._staleTag) this._checkVersion(this._staleTag);
  }

  // What an open form is about may have been changed somewhere else since it was opened (a phone, another tab, Configure): saving
  // would put the old values back without a word, so it is asked first (#1285). Gives the item as it is saved now ({} when that is
  // not known), or null: not to be saved. `mine` is what is about to be saved: only what the form holds is compared.
  async _stillAsOpened(list, key, id, mine) {
    if (this._asking) return null;                             // (Save pressed twice)
    this._asking = true;
    try {
      const now = await this._hass.callWS({ type: "homepower/get" }).catch(() => null);
      if (!now || !Array.isArray(now[list])) return {};        // (the save itself says what is wrong)
      const find = (d) => ((d || {})[list] || []).find((x) => x[key] === id), was = find(this._formData), cur = find(now);
      if (!was) return cur || {};
      const text = (v) => JSON.stringify(v, (k, x) => (k === "serial" || k === "mac" ? undefined : x));      // (learned by HomePower itself)
      const same = (k) => k === "enabled" || text(was[k]) === text(cur[k]);
      if (cur && Object.keys(mine).every(same)) return cur;
      if (confirm(cur ? _t("panel.changed_elsewhere") : _t("panel.removed_elsewhere"))) return cur || {};
      this._err(_t("panel.not_saved_open_again"));
      return null;
    } finally { this._asking = false; }
  }

  // What button t was pressed for is done: its form closes. A form closed meanwhile and another opened: that one stays (#1068).
  _formDone(t) { if (t.closest("#modal")) this._closeModal(); else this._render(); }

  // Something in the open form was changed: Escape no longer closes it. (Not by looking about in it, nor by what is saved at once.)
  _noteEdit(t, act) {
    if (this._modal && t.closest && t.closest("#modal") && !/^(close|edit-battery|battery-details|hist.*|socdur|setting-set|ha-set)$/.test(act || "")) this._modalEdited = true;
  }

  // The first of these number boxes holding what its own limits do not allow, said in words ("": all of them are fine, #1125).
  _outOfRange(...ids) {
    for (const e of ids.map((id) => this.shadowRoot.getElementById(id))) {
      const lo = +e.min, hi = +e.max;
      if (!e.value.trim() ? e.validity && e.validity.badInput : !(+e.value >= lo && +e.value <= hi)) return _t("panel.enter_a_number_from_to", { what: e.closest(".f").querySelector("label").textContent, lo, hi });
    }
    return "";
  }

  _err(m) { const e = this.shadowRoot.getElementById("m-err"); if (e) e.textContent = m; }

  _blankSchedule(tpl) {
    const base = { id: "", device_ids: [], all_day: false, condition_entity: null, start: "23:30", end: "07:30", mode: "charge", power_w: 3000, target_soc: 100, reserve_soc: null, days: [0, 1, 2, 3, 4, 5, 6], priority: 0, season_start: null, season_end: null, on_date: null, enabled: true };
    if (tpl === "cheap") return { ...base, id: _t("panel.template_cheap_rate_overnight_charge") };
    if (tpl === "hold") {
      const d = this._haNow();      // today on Home Assistant's clock (the schedule runs there), not the browser's
      return { ...base, id: _t("panel.template_hold_window"), mode: "hold", start: "17:00", end: "20:00", power_w: null, target_soc: null, priority: 50, on_date: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}` };
    }
    if (tpl === "evening") return { ...base, id: _t("panel.template_evening_discharge"), mode: "discharge", start: "17:00", end: "22:00", target_soc: null, reserve_soc: 20 };
    return base;
  }

  // Today's date (YYYY-MM-DD) on the home's clock, for file names: toISOString() is UTC, a day out in the evening west of it.
  _today() {
    try { return new Intl.DateTimeFormat("en-CA", this._tzOpt({ year: "numeric", month: "2-digit", day: "2-digit" })).format(new Date()); }
    catch (e) { return new Date().toISOString().slice(0, 10); }
  }

  // A setting's key in what the server says: shown as the label it has on the page, or in the scene's form (#1291).
  _named(m) {
    return String(m).replace(/\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b/g, (k) => {
      const e = this.shadowRoot.getElementById(`sc-${k}`) || this.shadowRoot.getElementById(`st-${k}`), lab = (e?.closest(".f")?.querySelector("label") || e?.closest("label"))?.textContent.trim();
      return lab ? `"${lab}"` : k;
    });
  }

  _restored(res) {
    const a = res.added || {}, left = (res.skipped || []).map((x) => (x.startsWith("settings: ") ? this._named(x) : x));      // (#1102)
    alert(_t("panel.restored_batteries_smart_meters_sockets_schedule", { p0: a.devices || 0, p1: a.meters || 0, p2: a.sockets || 0, p3: a.schedules || 0, p4: a.goals || 0, p5: a.scenes || 0 }) + (left.length ? _t("panel.skipped", { p0: left.join("\n- ") }) : ""));
  }

  // HomePower's update, with Settings > offer updates on (#281): what is newer, its notes, Install; then the restart it needs.
  _updateStrip() {
    const u = this.live.update;
    if (!u) return "";
    const bar = (html) => `<div style="background:#047857;color:#fff;padding:10px 20px;font-weight:500;display:flex;gap:12px;align-items:center;flex-wrap:wrap">${html}</div>`;
    if (u.restart) return bar(`${_t("panel.homepower_is_installed_restart_home_assistant", { p0: esc(u.restart) })} <button class="btn sm" data-act="update-restart">${_t("panel.restart_now")}</button>`);
    if (this._updBusy || u.installing) return bar(_t("panel.installing_homepower_through_hacs", { p0: esc(u.installing || this._updBusy) }));   // (a later one than shown may be what is installed, #614)
    if (!u.latest) return "";
    const l = u.latest, notes = l.url ? `<a href="${esc(l.url)}" target="_blank" rel="noreferrer" style="color:#fff">${_t("panel.release_notes")}</a>` : "";
    const act = u.can_install ? `<button class="btn sm" data-act="update-install" data-v="${esc(l.version)}">${_t("panel.install")}</button>`
      : u.hacs ? _t("panel.install_it_from_hacs_its_update") : _t("panel.hacs_was_not_found_install_it");
    return bar(_t("panel.homepower_is_available_you_have", { p0: esc(l.version), p1: l.beta ? " (beta)" : "", p2: esc(u.installed), notes, act }));
  }

  async _call(msg, errTarget, wantResult) {
    const box = this.shadowRoot.getElementById("m-err");
    // A button clicked twice: its command goes once, and the first click alone tells how it went (#1117).
    const same = JSON.stringify(msg), under = this._underWay = this._underWay || new Map();
    if (under.has(same)) {
      const res = await under.get(same).catch(() => false);
      return wantResult && !/\/(save|delete)$/.test(msg.type) ? res : false;
    }
    try {
      const asked = this._hass.callWS(msg); under.set(same, Promise.resolve(asked));
      try { const res = await asked; return wantResult ? res : true; } finally { under.delete(same); }
    }
    catch (e) {      // (the form it is about closed meanwhile: told on its own, not in another form)
      (errTarget || ((m) => { if (box && box.isConnected === false) alert(m); else this._err(m); }))(U.errText(e));
      return false;
    }
  }

  // What the dashboard at this address holds: "page" (the Home Power page card, whatever else was added), "none" (nothing saved, or
  // the strategy beta 437 made), "other" (someone's own) or "error" (it could not be read; told)
  async _dashboardHas(url, say) {
    let c;
    try { c = await this._hass.callWS({ type: "lovelace/config", url_path: url }); }
    catch (e) { if (e && e.code === "config_not_found") return "none"; say(U.errText(e)); return "error"; }
    if (c && c.strategy && c.strategy.type === "custom:homepower") return "none";
    return JSON.stringify(c || {}).includes('"custom:homepower-page-card"') ? "page" : "other";
  }

  // A figure that opens a popup (role="button" on a card, not a real button) opens with Enter or Space too; Escape closes a
  // form or popup, unless something in it was changed and not saved.
  _key(e) {
    if (e.key === "Enter" && e.target && e.target.dataset && e.target.dataset.rsvn) { e.preventDefault(); this._reserveSet(e.target.dataset.rsvn, false); return; }
    if (e.key === "Tab") return reachScrollers(this.shadowRoot);
    if (e.key === "Escape" && this._modal && !this._modalEdited) { e.preventDefault(); this._closeModal(); return; }
    const t = e.target;
    if (e.key === "Enter" && t && t.id === "set-q") { const first = this.shadowRoot.querySelector("#set-found button"); e.preventDefault(); if (first) first.click(); return; }
    // Enter in a form's field: its main button (#1118). Not while a word is being composed, nor where Enter picks a suggestion.
    if (e.key === "Enter" && !e.isComposing && this._modal && t && t.matches && t.matches("#modal input:not([type=checkbox]):not([type=radio]):not([type=file]):not([list])")) {
      const main = this.shadowRoot.querySelector("#modal .btn.pri[data-act*=save]");
      e.preventDefault();
      if (main && !main.disabled) main.click();
      return;
    }
    if ((e.key === "Enter" || e.key === " ") && t && t.getAttribute && t.getAttribute("role") === "button" && t.dataset.act) { e.preventDefault(); if (t.click) t.click(); else t.dispatchEvent(new MouseEvent("click", { bubbles: true, composed: true })); }      // (a map's pin has no click())
  }

  // A number the browser cannot read ("1e", or "0,25" where it wants a point) or half a time ("07:--") comes to the page as an empty box: saving would
  // blank the setting without a word (#812). The browser says at the box what is wrong, and nothing is saved.
  _unreadable(t) {
    const scope = t.closest(".modal") || t.closest(".setpane") || t.closest(".card") || this.shadowRoot;
    const bad = [...scope.querySelectorAll("input")].find((x) => x.validity?.badInput && (!x.checkVisibility || x.checkVisibility()));
    if (bad) { bad.focus(); bad.reportValidity(); }
    return !!bad;
  }

  // A label's explanation (its title) appears when the mouse rests on it, which a finger cannot do: a tap shows it at the foot of
  // the page, until the next tap (#1080). Buttons and fields keep their own tap.
  _tipTap(e) {
    const box = this.shadowRoot.getElementById("tip"), el = this._finger ? e.target.closest("[title]") : null;
    const text = el && !e.target.closest("button,a,input,select,textarea,label,summary,[data-act],[data-tab]") ? el.getAttribute("title") : "";
    const shut = !text || (!box.hidden && box.textContent === text);
    box.textContent = shut ? "" : text;
    box.hidden = shut;
  }

  async _click(e) {
    const bg = e.target.closest("[data-close-bg]");
    if (bg && e.target === bg) return this._closeModal();
    const t = e.target.closest("[data-tab],[data-act]");
    if (!t) return;
    this._touch(t);
    this._noteEdit(t, t.dataset.act);
    if (t.dataset.tab) { this._setQ = ""; this._touched.clear(); this.tab = t.dataset.tab; this._render(); return this._tabLoad(); }     // (the settings search starts afresh)
    const { act, id } = t.dataset;
    if (/(^|-)save(-|$)/.test(act || "") && this._unreadable(t)) return;
    const dev = () => this.data.devices.find((d) => d.device_id === id);
    if (/-meter$/.test(act || "") && await this._meterAct(act, t)) return;
    if (/-socket$/.test(act || "") && await this._socketAct(act, t)) return;
    if (/-(ihd|hw|octo|n3|tb|geo)$/.test(act || "") && await this._ihdAct(act, t)) return;
    switch (act) {
      case "close": return this._closeModal();
      case "reload-page": return this._reloadPage();
      case "anker-login": case "anker-save": case "anker-remove": case "anker-refresh": case "anker-edit": case "anker-week-save": case "anker-ed-add": case "anker-ed-del": case "anker-ed-addgroup": case "anker-ed-delgroup": return this._ankerAct(act, t);     // (#554)
      case "eco-login": case "eco-save": case "eco-remove": case "eco-refresh": case "eco-edit": case "eco-task-save": return this._ecoAct(act, t);   // (#558)
      case "update-install": {     // HomePower's update, through HACS (#281)
        const v = t.dataset.v;
        if (!confirm(_t("panel.install_homepower_home_assistant_needs_a", { v }))) return;
        this._updBusy = v; this._render();
        await this._call({ type: "homepower/update/install", version: v }, (m) => alert(m));
        this._updBusy = ""; await this._reload();
        return;
      }
      case "update-restart":
        if (confirm(_t("panel.restart_home_assistant_now_it_is"))) await this._hass.callService("homeassistant", "restart", {});
        return;
      case "override": return this._overrideModal(id);
      case "clear-override":
        await this._call({ type: "homepower/override/clear", device_ids: [id] }, (m) => alert(m));
        return;
      case "save-override": {
        const r = this.shadowRoot, mode = r.querySelector('input[name="o-mode"]:checked').value;
        const ids = [...r.querySelectorAll('input[name="o-dev"]:checked')].map((x) => x.value);
        if (!ids.length) return this._err(_t("panel.pick_at_least_one_battery"));
        const charging = mode === "charge", moving = charging || mode === "discharge";
        const wrong = this._outOfRange(...(moving ? ["o-pw"] : []), ...(charging ? ["o-soc"] : []));
        if (wrong) return this._err(wrong);
        const num = (id) => { const v = r.getElementById(id).value.trim(); return v === "" ? null : +v; };     // a cleared box means "not set", not 0
        if (!(await this._call({ type: "homepower/override", device_ids: ids, mode, power_w: moving ? num("o-pw") : null,
              target_soc: charging ? num("o-soc") : null, minutes: +r.getElementById("o-min").value }))) return;
        return this._formDone(t);
      }
      case "safe": {
        const next = !this.data.safe;
        if (next && !confirm(_t("panel.safe_mode_hands_every_battery_back"))) return;
        if (await this._call({ type: "homepower/safe", enabled: next }, (m) => alert(m))) { this._keepForm = true; await this._reload(); this._keepForm = false; }
        return;
      }
      case "alert-suppress": case "alert-unsuppress": {      // one alert for one battery or meter (Settings lists the silenced ones)
        const key = t.dataset.key, on = act === "alert-suppress", hours = t.dataset.h ? Number(t.dataset.h) : null;
        if (on && !hours && !confirm(_t("panel.stop_this_alert_it_will_not", { p0: key.startsWith("solaroffline") ? _t("panel.for_this_inverter_only") : key.startsWith("meter") ? _t("panel.for_this_meter_only") : key.startsWith("griddisagree") || key === "tariffdrift" ? "" : _t("panel.for_this_battery_only") }))) return;
        if (await this._call({ type: "homepower/alert/suppress", key, suppressed: on, ...(on && hours ? { hours } : {}) }, (m) => alert(m))) {
          const sup = (this.live.suppressed || []).filter((x) => x.key !== key);
          this.live = { ...this.live, alerts: on ? (this.live.alerts || []).filter((x) => x !== key) : this.live.alerts, suppressed: on ? [...sup, { key, label: key, at: "", until: hours ? new Date(Date.now() + hours * 3600e3).toISOString() : "", active: true }] : sup };
          this._keepForm = true; this._render(); this._keepForm = false;
        }
        return;
      }
      case "alert-copy": {      // the alert in full (as in the notification), else the words on its banner
        const banner = t.closest(".banner"), shown = banner ? [...banner.childNodes].filter((n) => !(n.nodeType === 1 && n.tagName === "SPAN" && n.querySelector("button"))).map((n) => n.textContent).join("").trim() : "";
        const txt = ((this.live && this.live.alert_text) || {})[t.dataset.key] || shown;
        if (!txt) return;
        try { await navigator.clipboard.writeText(txt); const was = t.textContent; t.textContent = _t("panel.copied"); setTimeout(() => { t.textContent = was; }, 1500); }
        catch (e) { prompt(_t("panel.copy_this_alert"), txt); }      // no clipboard (Home Assistant opened over plain http)
        return;
      }
      case "hw-share": case "hw-later": case "hw-never": {
        const kinds = (this.live && this.live.hw_report_ask) || [];
        if (act === "hw-share") {
          // the report first (it is quick: the click still counts for popup blockers), as its results go in the issue's text
          const r = await this._call({ type: "homepower/hardware_report" }, (m) => alert(m), true);
          if (!r) return;
          window.open(this._hwIssueUrl(kinds, r), "_blank", "noopener");
          const a = document.createElement("a");
          a.href = URL.createObjectURL(new Blob([JSON.stringify(r, null, 2)], { type: "application/json" }));
          a.download = `homepower-hardware-report-${this._today()}.json`;
          a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
        }
        if (await this._call({ type: "homepower/hardware_report/answer", kinds, never: act === "hw-never" }, (m) => alert(m))) {
          this.live = { ...this.live, hw_report_ask: [] };
          this._render();
        }
        return;
      }
      case "download-debug":
      case "download-hw-report": {
        const hw = act === "download-hw-report";
        const r = await this._call({ type: hw ? "homepower/hardware_report" : "homepower/debug" }, (m) => alert(m), true);
        if (!r) return;
        const a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([JSON.stringify(r, null, 2)], { type: "application/json" }));
        const file = hw ? "hardware-report" : "debug";        // a file name: the same in every language (never text to translate)
        a.download = `homepower-${file}-${this._today()}.json`;
        a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
        return;
      }
      case "pause": {
        const next = !this.data.paused;
        if (next && !confirm(_t("panel.pause_homepower_it_will_stop_sending"))) return;
        if (await this._call({ type: "homepower/pause", paused: next }, (m) => alert(m))) { this.data.paused = next; this._keepForm = true; this._render(); this._keepForm = false; }
        return;
      }
      case "add-schedule": return this._scheduleModal(this._blankSchedule(t.dataset.tpl), true);
      case "edit-schedule": return this._scheduleModal(this.data.schedules.find((s) => s.id === id), false);
      case "save-schedule": {
        const s = this._collectSchedule(), orig = t.dataset.orig;
        if (!s.id) return this._err(_t("panel.give_the_schedule_a_name"));
        if (orig !== s.id && this.data.schedules.some((x) => x.id === s.id)) return this._err(_t("panel.a_schedule_with_that_name_already"));
        const now = orig ? await this._stillAsOpened("schedules", "id", orig, s) : {};
        if (!now) return;
        s.enabled = now.enabled !== false;                     // its switch is not in the form: it stays as it is now
        const saved = await this._call({ type: "homepower/schedule/save", schedule: s, new: orig !== s.id, ...(orig && orig !== s.id ? { was: orig } : {}) }, undefined, true);
        if (!saved) return;
        await this._reload(); this._formDone(t);
        if ((saved.warnings || []).length) alert(_t("panel.saved_but_note") + saved.warnings.join("\n\n"));
        return;
      }
      case "del-schedule":
        if (!confirm(_t("panel.delete_schedule", { id }))) return;
        if (!(await this._call({ type: "homepower/schedule/delete", schedule_id: id }))) return;      // an error stays on screen (the dialog stays open)
        await this._reload(); return this._formDone(t);
      case "add-battery": {
        this._editingId = null;                    // a cancelled edit must not leak its id into a new battery's test
        const first = (this._cat.profiles[0] || {}).id || "custom";
        return this._batteryModal({ kind: first, name: "", capacity_wh: null, max_charge_w: null, max_discharge_w: null, min_soc: 10, priority: 0, entities: {}, mode_map: {}, connection: {}, control_enabled: false }, true);
      }
      case "scan-anker": return this._scanAnker();
      case "pick-host": {
        const r = this.shadowRoot;
        r.getElementById("c-host").value = t.dataset.host; r.getElementById("c-port").value = t.dataset.port;
        return this._testBattery("");
      }
      case "find-eco": return this._findEco();
      case "test-battery": return this._testBattery(this._editingId || "");
      case "scan-show": return this._showRegisters(id);
      case "scan-watch": return this._watchRegisters(id);
      case "whatif-run": {
        const r = this.shadowRoot, g = (k, d = 0) => { const v = r.getElementById("wi-" + k).value; return v === "" ? d : +v; };
        const inn = { br: g("br"), bc: g("bc"), ar: g("ar"), ac: g("ac"), ak: g("ak"), as: g("as", 100) };     // (an emptied solar box: no change)
        const wrong = this._outOfRange("wi-br", "wi-bc", "wi-ar", "wi-ac", "wi-ak", "wi-as");
        if (wrong) { this._whatif = { in: inn, error: wrong }; return this._render(); }
        try {
          const res = await this._hass.callWS({ type: "homepower/whatif", days: 30, base: { reserve: inn.br, cheap: inn.bc },
            alt: { reserve: inn.ar, cheap: inn.ac, add_kwh: inn.ak, solar_pct: inn.as } });    // (#363: more battery, more solar)
          this._whatif = { in: inn, ran: inn, result: res };     // (ran: what the result is for, whatever is typed after)
        } catch (e) { this._whatif = { in: inn, error: U.errText(e) }; }
        return this._render();
      }
      case "savings-run": {
        this._savings = { busy: true }; this._render();
        try { this._savings = { result: await this._hass.callWS({ type: "homepower/savings" }) }; }
        catch (e) { this._savings = { error: U.errText(e) }; }
        return this._render();
      }
      case "watch-start": return this._watchStart(id);
      case "watch-stop": return this._watchStop();
      case "reg-label": {
        const a = +t.dataset.a, cur = (((this._regNotes || {})[id]) || {})[a] || "";
        const label = prompt(_t("panel.your_name_for_register_leave_empty", { a }), cur);
        if (label === null) return;
        const res = await this._call({ type: "homepower/device/register_notes", device_id: id, address: a, label }, (m) => alert(m), true);
        if (!res) return;
        (this._regNotes ||= {})[id] = res.notes;
        if (this._watch && this._watch.id === id) { this._watch.notes = res.notes; if (this._watch.last) this._watchPaint(this._watch, new Set()); }
        return;
      }
      case "reg-share": {
        const d = this.data.devices.find((x) => x.device_id === id) || {}, notes = ((this._regNotes || {})[id]) || (await this._loadNotes(id));
        const a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([JSON.stringify({ homepower_register_notes: 1, battery: d.name, model: d.kind, software: ((this.live.devices || {})[id] || {}).firmware || "", registers: notes }, null, 2)], { type: "application/json" }));
        a.download = `homepower-registers-${(d.name || id).replace(/[^\w-]+/g, "_")}.json`; a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 5000);
        return;
      }
      case "pushover-test": case "pushover-sounds": {     // Settings > Pushover (#294): a test message, or the sounds to pick from
        const msg = this.shadowRoot.getElementById("po-msg");
        const res = await this._call({ type: act === "pushover-test" ? "homepower/pushover/test" : "homepower/pushover/sounds" }, (m) => { if (msg) msg.textContent = m; }, true);
        if (!res) return;
        if (act === "pushover-test") { if (msg) msg.textContent = res.via === "api" ? _t("panel.sent_with_the_keys_above") : _t("panel.sent_through", { via: res.via }); return; }
        this._poSounds = res.sounds; this._keepForm = true; this._render(); this._keepForm = false; return;     // what is typed in Settings and not saved stays
      }
      case "add-dashboard": {         // a dashboard of this page, through Home Assistant's own dashboard calls (#691)
        const msg = this.shadowRoot.getElementById("db-msg"), say = (m, ok) => { if (msg) { msg.textContent = m; msg.style.color = ok ? "var(--hp-ok)" : ""; } };
        const list = await this._call({ type: "lovelace/dashboards/list" }, say, true);
        if (!list) return;
        // A dashboard already at that address may be the user's own (one they called "Home Power" gets it): never written over,
        // the page then gets the next free address (#692)
        let url = DASHBOARD_URL, had, has = "none";
        for (let n = 2; (had = (Array.isArray(list) ? list : []).find((d) => d && d.url_path === url)); url = `${DASHBOARD_URL}-${n++}`) {
          has = await this._dashboardHas(url, say);
          if (has === "error") return;
          if (has !== "other") break;
        }
        // not admin-only: Home Assistant refuses an admin-only dashboard as the default (the page card tells others it is for admins)
        if (!had) {
          has = "none";
          const made = await this._call({ type: "lovelace/dashboards/create", url_path: url, title: _t("panel.home_power"), icon: "mdi:home-battery",
            mode: "storage", require_admin: false, show_in_sidebar: false }, say, true);
          if (!made) return;
        } else if (had.require_admin) {             // made admin-only by beta 438
          if (!await this._call({ type: "lovelace/dashboards/update", dashboard_id: had.id, require_admin: false }, say)) return;
        }
        if (has !== "page" && !await this._call({ type: "lovelace/config/save", url_path: url, config: DASHBOARD }, say)) return;
        say(_t("panel.dashboard_added"), true);
        return;
      }
      case "backup-now": {
        const msg = this.shadowRoot.getElementById("bk-msg");
        const res = await this._call({ type: "homepower/backups/now" }, (m) => { if (msg) msg.textContent = m; }, true);
        if (!res) return;
        this._backups = res.backups; this._keepForm = true; this._render(); this._keepForm = false; return;     // (as above)
      }
      case "restore-backup": {
        const msg = this.shadowRoot.getElementById("bk-msg");
        if (!confirm(_t("panel.restore_from_items_with_the_same", { id }))) return;
        const res = await this._call({ type: "homepower/backups/restore", name: id }, (m) => { if (msg) msg.textContent = m; }, true);
        if (!res) return;
        await this._reload();
        return this._restored(res);
      }
      case "scan-ports": return this._scanPorts(false);
      case "scan-ports-wide": return this._scanPorts(true);
      case "scan-save": case "scan-compare": return this._scanRegisters(id, act === "scan-compare");
      case "confirm-first": {
        if (!confirm(_t("panel.allow_homepower_to_send_its_first"))) return;
        if (await this._call({ type: "homepower/device/confirm", device_id: id }, (m) => alert(m))) await this._reload();
        return;
      }
      case "toggle-control": {
        const on = t.dataset.on === "1";
        if (on && !confirm(_t("panel.allow_homepower_to_send_charge_discharge"))) return;
        if (await this._call({ type: "homepower/device/control", device_id: id, enabled: on }, (m) => alert(m))) await this._reload();
        return;
      }
      case "trial-start": {
        if (!confirm(_t("panel.start_a_trial_of_control"))) return;
        if (await this._call({ type: "homepower/trial/start", device_id: id, days: +t.dataset.days }, (m) => alert(m))) await this._reload();
        return;
      }
      case "appliance-plan": {
        const r = this.shadowRoot, ent = r.getElementById("ap-entity").value.trim();
        if (!ent) { alert(_t("panel.pick_a_switch_first")); return; }
        if (await this._call({ type: "homepower/appliance/plan", entity_id: ent, minutes: +r.getElementById("ap-minutes").value || 60, by: r.getElementById("ap-by").value || "07:00", switch_off: r.getElementById("ap-off").checked }, (m) => alert(m))) await this._reload();
        return;
      }
      case "appliance-cancel":
        if (await this._call({ type: "homepower/appliance/cancel", run_id: id }, (m) => alert(m))) await this._reload();
        return;
      case "trial-stop":
        if (await this._call({ type: "homepower/trial/stop", device_id: id, keep: t.dataset.keep === "1" }, (m) => alert(m))) await this._reload();
        return;
      case "move-battery": {
        const ids = this.data.devices.map((d) => d.device_id), i = ids.indexOf(id), j = i + (+t.dataset.dir);
        if (i < 0 || j < 0 || j >= ids.length) return;
        [ids[i], ids[j]] = [ids[j], ids[i]];
        if (await this._call({ type: "homepower/device/reorder", device_ids: ids }, (m) => alert(m))) await this._reload();
        return;
      }
      case "battery-details": return this._batteryDetails(id);
      case "reserve-set": return this._reserveSet(id, false);
      case "reserve-off": return this._reserveSet(id, true);
      case "reserve-undo": return this._reserveUndo(id);
      case "setting-set": return this._applySetting(id, t.dataset.key, t.dataset.value);
      case "ha-set": return this._haSet(t.dataset.eid, t.dataset.op);
      case "edit-battery": this._editingId = id; return this._batteryModal(dev(), false);
      case "save-battery": {
        const d = this._collectBattery(t.dataset.id);
        if (!d.name) return this._err(_t("panel.give_the_battery_a_name"));
        if (!t.dataset.id) {
          if (U.sameName(this.data.devices, d.name)) return this._err(_t("panel.a_battery_with_that_name_already"));
          d.device_id = U.freeId(d.device_id, this.data.devices.map((x) => x.device_id));
        } else if (!(await this._stillAsOpened("devices", "device_id", t.dataset.id, d))) return;
        if (!(await this._call({ type: "homepower/device/save", device: d, new: !t.dataset.id }))) return;     // the dialog stays open: Test still tests this battery
        if (t.closest("#modal")) this._editingId = null;
        await this._reload(); return this._formDone(t);
      }
      case "del-battery":
        if (!confirm(_t("panel.remove_this_battery_from_homepower_the"))) return;
        if (!(await this._call({ type: "homepower/device/delete", device_id: id }))) return;          // e.g. "could not be handed back": say so, do not close
        await this._reload(); return this._formDone(t);
      case "settings-sub": return this._settingsSub(id);
      case "settings-found": return this._settingFound(t.dataset.k, t.dataset.i);
      case "powercuts-refresh": return this._pcRefresh(t);
      case "powercuts-everyone": return this._pcEveryone();
      case "powercuts-pin": return this._pcPick(+t.dataset.i);
      case "powercuts-zoom": return this._pcZoomBy(+t.dataset.by);
      case "warnings-refresh": return this._wxRefresh(t);
      case "lightning-zoom": return this._ltZoom(+t.dataset.km);
      case "lightning-satellite": return this._ltToggle();
      case "faq": return this._helpToggle(id);
      case "help": return this._helpShow(id);
      case "help-go": return this._helpGo(id, t.dataset.sub);
      case "save-settings": {     // one sub-tab's settings (id), saved on their own
        const msg = this.shadowRoot.getElementById(`g-msg-${id}`);
        const ok = await this._call({ type: "homepower/settings/save", settings: this._collectSettings(id) }, (m) => { msg.style.color = ""; msg.textContent = this._named(m); });
        if (ok) {
          for (const k of [...this._touched]) { const e = this.shadowRoot.getElementById(k); if (!e || e.closest(`.setpane[data-sub="${id}"]`)) this._touched.delete(k); }
          this._savedNote = id;     // survives the re-render that follows
          this._keepForm = true; this._keepExcept = id;    // what is typed in the other sub-tabs and not saved yet stays
          try { await this._reload(); } finally { this._keepForm = false; this._keepExcept = null; }
          setTimeout(() => { if (this._savedNote !== id) return; this._savedNote = false; if (this.tab === "settings" && !this._modal && !this.shadowRoot.activeElement) { this._keepForm = true; this._render(); this._keepForm = false; } }, 3000);   // not while the user is typing
        }
        return;
      }
      case "ord-up": { const row = t.closest(".ord"); if (row.previousElementSibling) row.parentNode.insertBefore(row, row.previousElementSibling); return; }
      case "ord-down": { const row = t.closest(".ord"); if (row.nextElementSibling) row.parentNode.insertBefore(row.nextElementSibling, row); return; }
      case "add-rule": { this._touched.add("st-load_rules"); this.shadowRoot.getElementById("st-load_rules").insertAdjacentHTML("beforeend", this._ruleRow({ block: "discharge" })); return; }
      case "del-rule": { t.closest(".rule").remove(); return; }
      case "flag":
        if (await this._call({ type: "homepower/flag", flag: t.dataset.flag, enabled: t.dataset.on === "1" }, (m) => alert(m))) { this.live[t.dataset.flag] = t.dataset.on === "1"; this._keepForm = true; this._render(); this._keepForm = false; }
        return;
      case "add-goal": return this._goalModal({ id: "", device_ids: [], target_soc: 90, by: "07:00", days: [0, 1, 2, 3, 4, 5, 6], use_forecast: !!this.live.solar_forecast && this.live.forecast_saves === true, auto_target: false, max_power_w: null, enabled: true }, true);
      case "edit-goal": return this._goalModal((this.data.goals || []).find((x) => x.id === id), false);
      case "save-goal": {
        const g = this._collectGoal(), orig = t.dataset.orig;
        if (!g.id) return this._err(_t("panel.give_the_goal_a_name"));
        if (orig !== g.id && (this.data.goals || []).some((x) => x.id === g.id)) return this._err(_t("panel.a_goal_with_that_name_already"));
        const now = orig ? await this._stillAsOpened("goals", "id", orig, g) : {};
        if (!now) return;
        g.enabled = now.enabled !== false;
        const saved = await this._call({ type: "homepower/goal/save", goal: g, new: orig !== g.id, ...(orig && orig !== g.id ? { was: orig } : {}) }, undefined, true);
        if (!saved) return;
        await this._reload(); this._formDone(t); this._tabLoad();
        if ((saved.warnings || []).length) alert(_t("panel.saved_but_note") + saved.warnings.join("\n\n"));
        return;
      }
      case "del-goal":
        if (!confirm(_t("panel.delete_goal", { id }))) return;
        if (!(await this._call({ type: "homepower/goal/delete", goal_id: id }))) return;
        await this._reload(); this._formDone(t); return this._tabLoad();
      case "range": this._range = t.dataset.r; return this._tabLoad();
      case "solar-day": this._solarDay = t.dataset.day || null; return this._tabLoad();
      case "setup-test": this.tab = "diagnostics"; this._render(); await this._tabLoad(); return this._runTest(id);
      case "setup-set": {     // a setup hint's one setting, changed only now that it is accepted (#260)
        if (await this._call({ type: "homepower/settings/save", settings: { [t.dataset.k]: t.dataset.v } }, (m) => alert(m))) await this._reload();
        return;
      }
      case "setup-dismiss": case "setup-undismiss": {     // a setup item off Overview for good, or back (#243)
        const dismissed = act === "setup-dismiss";
        if (!(await this._call({ type: "homepower/setup/dismiss", key: id, dismissed }, (m) => alert(m)))) return;
        const it = (this.live.setup || []).find((x) => x.key === id);
        if (it) it.dismissed = dismissed;
        return this._render();
      }
      case "goto-tariff": this.tab = "settings"; this._settingsSub("prices"); this._render(); return this._tabLoad();
      case "open-setting": return this._openSetting(t.dataset.k);
      case "tariff-preset": {
        const r = this.shadowRoot;
        for (const k of ["offpeak_start", "offpeak_end", "offpeak_extra", "dear_windows", "offpeak_auto"]) this._touched.add("st-" + k);
        r.getElementById("st-offpeak_start").value = t.dataset.a; r.getElementById("st-offpeak_end").value = t.dataset.b;
        r.getElementById("st-offpeak_extra").value = t.dataset.x || "";
        const dear = r.getElementById("st-dear_windows");
        if (dear && t.dataset.d !== undefined) dear.value = t.dataset.d;     // a preset's peak hours (#421); the guess knows none: kept
        const auto = r.getElementById("st-offpeak_auto"); if (auto) auto.checked = false;
        return;
      }
      case "tariff-lines": {     // the common tariffs (and yours) as comparison lines; lines already there are kept
        this._touched.add("st-compare_tariffs");
        const box = this.shadowRoot.getElementById("st-compare_tariffs"), have = new Set(box.value.split("\n").map((l) => l.split(";")[0].trim().toLowerCase()).filter(Boolean));
        const add = String(this.live.tariff_lines || "").split("\n").filter((l) => l && !have.has(l.split(";")[0].trim().toLowerCase())).slice(0, Math.max(0, 8 - have.size));   // (8 at most: core/tariffs.py)
        box.value = [box.value.trim(), ...add].filter(Boolean).join("\n");
        return;
      }
      case "apply-scene":
        if (await this._call({ type: "homepower/scene/apply", name: id }, (m) => alert(m))) { await this._reload(); }
        return;
      case "add-scene": return this._sceneModal({ name: "", backup: false, away: false, paused: false, settings: {} }, true);
      case "edit-scene": return this._sceneModal((this.data.scenes || []).find((x) => x.name === id), false);
      case "save-scene": {
        const sc = this._collectScene(), orig = t.dataset.orig;
        if (!sc.name) return this._err(_t("panel.give_the_scene_a_name"));
        if (orig !== sc.name && (this.data.scenes || []).some((x) => x.name === sc.name)) return this._err(_t("panel.a_scene_with_that_name_already"));
        if (orig && !(await this._stillAsOpened("scenes", "name", orig, sc))) return;
        if (!(await this._call({ type: "homepower/scene/save", scene: sc, new: orig !== sc.name, ...(orig && orig !== sc.name ? { was: orig } : {}) }, (m) => this._err(this._named(m))))) return;
        await this._reload(); return this._formDone(t);
      }
      case "del-scene":
        if (!confirm(_t("panel.delete_scene", { id }))) return;
        if (!(await this._call({ type: "homepower/scene/delete", name: id }))) return;
        await this._reload(); return this._formDone(t);
      case "do-export": {
        const keys = this.shadowRoot.getElementById("bk-secrets").checked, msg = this.shadowRoot.getElementById("bk-msg");
        const dump = await this._call({ type: "homepower/export", include_secrets: keys }, (m) => { msg.textContent = m; }, true);
        if (!dump) return;
        const a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([JSON.stringify(dump, null, 2)], { type: "application/json" }));
        a.download = `homepower-backup-${this._today()}.json`; a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 5000);
        return;
      }
      case "do-export-setup": {      // a setup copy for another Home Assistant (#420): no keys, addresses or serial numbers
        const msg = this.shadowRoot.getElementById("bk-msg");
        const dump = await this._call({ type: "homepower/export_setup" }, (m) => { msg.textContent = m; }, true);
        if (!dump) return;
        const a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([JSON.stringify(dump, null, 2)], { type: "application/json" }));
        a.download = `homepower-setup-${this._today()}.json`; a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 5000);
        return;
      }
      case "do-import": {
        const f = this.shadowRoot.getElementById("imp-file").files[0], msg = this.shadowRoot.getElementById("bk-msg");
        if (!f) { msg.textContent = _t("panel.choose_a_backup_file_first"); return; }
        let data;
        try { data = JSON.parse(await f.text()); } catch (e) { msg.textContent = _t("panel.that_file_is_not_valid_json"); return; }
        if (!confirm(_t("panel.restore_from_this_file_items_with"))) return;
        const res = await this._call({ type: "homepower/import", data }, (m) => { msg.textContent = m; }, true);
        if (!res) return;
        await this._reload();
        return this._restored(res);
      }
      case "legend": return this._toggleSeries(t.dataset.chart, t.dataset.key);
      case "hist": return this._histModal(t.dataset.k);
      case "hist-range": return this._histRange(parseInt(t.dataset.h, 10));
      case "hist-legend": return this._histToggle(t.dataset.key);
      case "socdur":
        this._socMinV = parseInt(t.dataset.m, 10);
        try { localStorage.setItem("homepower.socMin", String(this._socMinV)); } catch (e) { /* optional */ }
        if (this._modal && this._detail) return this._paintDetails();
        return this._render();
      case "flowdur":
        this._flowMinV = parseInt(t.dataset.m, 10);
        try { localStorage.setItem("homepower.flowMin", String(this._flowMinV)); } catch (e) { /* optional */ }
        return this._render();
      case "test-control": return this._runTest(id);
      case "copy-debug": {
        const dbg = await this._call({ type: "homepower/debug" }, (m) => alert(m), true);   // the same scrubbed text as the downloadable file
        if (!dbg) return;
        const txt = JSON.stringify(dbg, null, 2);
        try { await navigator.clipboard.writeText(txt); alert(_t("panel.debug_info_copied_secrets_are_hidden")); }
        catch (e) { prompt(_t("panel.copy_this_debug_info"), txt); }
        return;
      }
    }
  }

  // A switch on the page was moved and sent. Refused, what is saved has not changed, nor has the page's HTML: drawn all the same,
  // so that the switch goes back to what is saved (#1265).
  async _switched(ok) {
    if (!ok) this._lastHtml = null;
    await this._reload();
  }

  async _change(e) {
    const t = e.target;
    this._touch(t);
    this._noteEdit(t);
    if (t.dataset && t.dataset.akind && this._ankerEd) { this._ankerEdRead(); return this._ankerWeekModal(); }   // an Anker slot's kind: its power and level fields follow (#613)
    const day = /^aw-(\d+)-d(\d)$/.exec(t.id || "");                // a day ticked in one group of the Anker editor leaves the others
    if (day && t.checked) { for (const box of this.shadowRoot.querySelectorAll(`[id$="-d${day[2]}"][id^="aw-"]`)) if (box !== t) box.checked = false; return; }
    if (t.dataset && t.dataset.gtoggle) {
      const g = (this.data.goals || []).find((x) => x.id === t.dataset.gtoggle);
      if (g) { await this._switched(await this._call({ type: "homepower/goal/save", goal: { ...g, enabled: t.checked } }, (m) => alert(m))); this._tabLoad(); }
      return;
    }
    if (t.dataset && t.dataset.toggle) {
      const s = this.data.schedules.find((x) => x.id === t.dataset.toggle);
      if (s) await this._switched(await this._call({ type: "homepower/schedule/save", schedule: { ...s, enabled: t.checked } }, (m) => alert(m)));
      return;
    }
    if (t.name === "s-mode" || t.id === "s-allday" || t.id === "s-source") this._syncSchedForm();     // the source changes the help and which batteries can do it
    if (this._meterChange(t)) return;
    if (this._socketChange(t)) return;
    if (t.id && t.id.startsWith("reg-named-")) return this._regFilter(t.id.slice(10));
    if (t.id === "b-kind") this._renderProfile(t.value, {}, false);
    if (t.id === "b-devsel" && t.value) this._autofill(t.value);
    if (t.id === "b-control" && t.checked && !confirm(_t("panel.allow_homepower_to_send_charge_discharge"))) t.checked = false;
    if (t.id && t.id.startsWith("e-")) this._fillModeSelects();
    if (t.name === "s-dev") this._syncSchedForm();
  }

  _input(e) {
    this._touch(e.target);
    this._noteEdit(e.target);
    if (e.target.dataset && (e.target.dataset.rsvr || e.target.dataset.rsvn)) return this._reserveInput(e.target);
    if (e.target.id === "sk-ent") this._socketNow();
    if (e.target.id === "s-pw") this._syncSchedForm();
    if (String(e.target.id || "").startsWith("reg-q-")) this._regFilter(e.target.id.slice(6));
    if (String(e.target.id || "").startsWith("watch-regs-")) ((this._watchText ||= {})[e.target.id.slice(11)] ||= {}).regs = e.target.value;      // kept across the tab's refresh (#1266)
    if (e.target.id === "help-q") this._helpFilter(e.target.value);
    if (e.target.id === "set-q") this._settingFilter(e.target.value);
    if (e.target.id === "ps-host") this._ports = { ...(this._ports || {}), host: e.target.value };   // kept across the tab's refresh
    const m = /^wi-(br|bc|ar|ac|ak|as)$/.exec(e.target.id || "");
    if (m) this._whatif = { ...(this._whatif || {}), in: { br: 10, bc: 0, ar: 10, ac: 80, ak: 0, as: 100, ...((this._whatif || {}).in || {}), [m[1]]: e.target.value === "" ? "" : +e.target.value } };   // kept across the tab's periodic reload
  }

}


HomePowerPanel.ready = READY;        // resolves once every part has been added (tests wait on it)
if (!customElements.get("homepower-panel")) customElements.define("homepower-panel", HomePowerPanel);   // loaded again under a new ?v= (an update): the page keeps the first until reloaded
