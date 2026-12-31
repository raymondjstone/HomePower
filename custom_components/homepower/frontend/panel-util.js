/* HomePower sidebar panel - dependency-free web component for Home Assistant. */
// ---- translations: every text the panel shows is looked up by key (i18n/en.js holds the English, i18n/<language>.js a
// translation). A key a translation lacks is shown in English. {name} in a text is filled from the values given.
let LANGS = [];              // the translations shipped in i18n/ besides English (their language codes, e.g. "de", "pt-BR": i18n/en.js lists them)
let EN = {}, LOCAL = {};
const t = (key, vars) => {
  let s = LOCAL[key] ?? EN[key];
  if (s == null) return key;
  if (vars) s = s.replace(/\{([A-Za-z0-9_]+)\}/g, (m, k) => (Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : m));
  return s;
};
// The translation to use for a Home Assistant language ("de-CH" falls back to "de"), or null for English.
const langFor = (lang) => {
  const l = String(lang || "en");
  return LANGS.find((x) => x.toLowerCase() === l.toLowerCase()) || LANGS.find((x) => x.toLowerCase() === l.split("-")[0].toLowerCase()) || null;
};
const MODES = {
  auto: { label: "", color: "#3b82f6", icon: "mdi:auto-fix", help: "" },
  charge: { label: "", color: "#16a34a", icon: "mdi:battery-charging", help: "" },
  discharge: { label: "", color: "#f59e0b", icon: "mdi:battery-arrow-down", help: "" },
  hold: { label: "", color: "#6b7280", icon: "mdi:pause-circle", help: "" },
};
const DAYS = ["", "", "", "", "", "", ""];
// The texts in use: English, and a translation on top (null for none). Shared constants are filled in again in place.
const setTexts = (en, local, langs) => {
  EN = en || EN;
  if (langs) LANGS = langs;
  LOCAL = local || {};
  for (const m of Object.keys(MODES)) Object.assign(MODES[m], { label: t(`util.mode_${m}`), help: t(`util.mode_${m}_help`) });
  ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].forEach((d, i) => { DAYS[i] = t(`util.day_${d}`); });
};
// Text kept in English on purpose: written for HomePower's maintainer (an issue report sent to GitHub).
const en = (s) => s;
// every unit Home Assistant lets a power or an energy sensor be shown in, in W and in kWh (core/meter.py has the same, #1025)
const UNITS = { power: { mW: 0.001, W: 1, kW: 1e3, MW: 1e6, GW: 1e9, TW: 1e12, "BTU/h": 0.29307107 },
  energy: { mWh: 1e-6, Wh: 0.001, kWh: 1, MWh: 1e3, GWh: 1e6, J: 1 / 3.6e6, kJ: 1 / 3600, MJ: 1 / 3.6, GJ: 1e3 / 3.6, TWh: 1e9,
    cal: 4.184 / 3.6e6, kcal: 4.184 / 3600, Mcal: 4.184 / 3.6, Gcal: 4184 / 3.6, thm: 29.307107 } };
const SERIES = ["#4c8bf5", "#e8710a", "#9334e6", "#12a4af", "#d93f6b", "#7a8b1f"];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtW = (w) => (w == null ? "–" : Math.abs(w) >= 1000 ? `${(w / 1000).toFixed(2)} kW` : `${Math.round(w)} W`);
const fmtKwh = (wh) => `${(wh / 1000).toFixed(1)} kWh`;
// Money, to the penny: a minus sign before the currency (−£0.25, not £-0.25), and never "-0.00" for a tiny loss.
const fmtMoney = (cur, v) => { const r = Math.round((+v || 0) * 100) / 100; return `${r < 0 ? "−" : ""}${cur}${Math.abs(r).toFixed(2)}`; };
// A price per kWh the same way, to `d` places: prices go below zero (Agile, export), −£0.050 rather than £-0.050.
const fmtPrice = (cur, v, d = 3) => { const n = +v || 0, f = Math.abs(n).toFixed(d); return `${n < 0 && +f !== 0 ? "−" : ""}${cur}${f}`; };
const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
// A new thing's id is made from its name, and keeps only a-z and 0-9: two names may give the same one ("Küche", "Köche"), so one
// that is taken is numbered, as Configure does (#1286). Only a name that really is the same is refused.
const freeId = (id, taken) => { const has = new Set(taken); let x = id; for (let n = 2; has.has(x); n++) x = `${id}_${n}`; return x; };
const sameName = (list, name) => (list || []).some((x) => String(x.name || "").trim().toLowerCase() === name.trim().toLowerCase());

const CSS = `
:host{color-scheme:light;--hp-ok:#166534;--hp-warn:#b45309;--hp-err:#b91c1c;--hp-auto:#1d4ed8;--hp-charge:#15803d;--hp-discharge:#b45309;--hp-hold:#4b5563;--hp-solar:#ca8a04;--hp-gas:#c2410c}
ha-icon{display:inline-flex;vertical-align:middle;min-width:var(--mdc-icon-size,24px);min-height:var(--mdc-icon-size,24px)}
:host([dark]){color-scheme:dark;--hp-ok:#4ade80;--hp-warn:#fbbf24;--hp-err:#f87171;--hp-auto:#60a5fa;--hp-charge:#4ade80;--hp-discharge:#fbbf24;--hp-hold:#9ca3af;--hp-solar:#fde047;--hp-gas:#fb923c}
:host{display:block;color:var(--primary-text-color);min-height:100vh;font-family:var(--ha-font-family-body,var(--paper-font-body1_-_font-family,Roboto,sans-serif))}
*{box-sizing:border-box}
:host([safe]){box-sizing:border-box;padding:0 var(--safe-area-content-inset-right,var(--safe-area-inset-right,0px)) var(--safe-area-inset-bottom,0px) var(--safe-area-content-inset-left,var(--safe-area-inset-left,0px))}
:host([safe]) header{border-top:var(--safe-area-inset-top,0px) solid transparent}
header{display:flex;align-items:center;gap:12px;padding:12px 20px;background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,#fff);position:sticky;top:0;z-index:5}
header h1{font-size:20px;font-weight:500;margin:0;flex:1;display:flex;align-items:center;gap:8px}
header ha-menu-button,header ha-icon-button{color:inherit}
nav{display:flex;gap:4px;padding:0 16px;background:var(--card-background-color);border-bottom:1px solid var(--divider-color);overflow-x:auto}
nav button{background:none;border:0;border-bottom:3px solid transparent;color:var(--secondary-text-color);padding:14px 12px;font:inherit;font-weight:500;cursor:pointer;display:flex;gap:6px;align-items:center;white-space:nowrap}
nav button.on{color:var(--primary-color);border-color:var(--primary-color)}
.subtabs{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 16px}.subtabs button{background:none;border:1px solid var(--divider-color,#d0d0d0);border-radius:18px;color:var(--secondary-text-color,#555);padding:6px 14px;font:inherit;font-size:13px;font-weight:500;cursor:pointer;display:flex;gap:6px;align-items:center;white-space:nowrap}.subtabs button ha-icon{--mdc-icon-size:18px}.subtabs button.on{color:var(--primary-color,#03a9f4);border-color:var(--primary-color,#03a9f4);background:color-mix(in srgb,var(--primary-color,#03a9f4) 12%,transparent)}.setpane[hidden]{display:none}
main{padding:16px 24px;margin:0 auto}
.grid{display:grid;gap:16px}
.g-tiles{grid-template-columns:repeat(auto-fit,minmax(190px,1fr))}
.g-cards{grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr))}
.card{background:var(--card-background-color);border-radius:14px;padding:16px;box-shadow:var(--ha-card-box-shadow,0 1px 3px rgba(0,0,0,.18));border:1px solid var(--divider-color)}
.card h2{font-size:15px;margin:0 0 12px;font-weight:600;display:flex;align-items:center;gap:8px;overflow-wrap:anywhere}
.card h2 .chip{flex:none;max-width:100%}
.tile .lbl{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--secondary-text-color)}
.tile .val{font-size:28px;font-weight:600;margin:4px 0}
.tile .sub{font-size:12px;color:var(--secondary-text-color)}
.g-over{grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:10px}
.g-over .tile{text-align:center;padding:14px 8px}.g-over .tile>ha-icon{--mdc-icon-size:30px}
.g-over .tile .lbl{font-size:11px;margin-top:6px}.g-over .tile .val{font-size:22px}.g-over .tile .val small{font-size:13px;font-weight:500}
.strip{display:flex;gap:12px;align-items:center;margin:0 0 16px;padding:10px 14px;border-radius:12px;font-size:14px;border:1px solid var(--hp-auto);background:color-mix(in srgb,var(--hp-auto) 10%,var(--card-background-color))}
.strip>ha-icon{color:var(--hp-auto);--mdc-icon-size:28px;flex:none}
.bat{display:flex;gap:14px;align-items:center}
.bat .info{flex:1;min-width:0}
.bat .nm{font-weight:600;font-size:16px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}.bat .who{display:flex;gap:8px;align-items:center;min-width:0;overflow-wrap:anywhere}.bat .who .dot{flex:none}.bat .nm .btn{flex:none}
.pw{font-size:22px;font-weight:600;margin:2px 0}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.chip{font-size:12px;padding:3px 9px;border-radius:99px;background:var(--secondary-background-color);color:var(--primary-text-color);display:inline-flex;gap:4px;align-items:center;border:1px solid var(--divider-color)}
.chip.m{color:#fff;border:0}
.chip.warn{background:#b45309;color:#fff;border:0}
.chip.bad{background:#b91c1c;color:#fff;border:0}
.dot{width:8px;height:8px;border-radius:50%;display:inline-block}
.ring text{fill:var(--primary-text-color)}
.spark{width:100%;height:46px;margin-top:10px}
.plot{display:flex;margin:8px 0 2px}
.plot-y{position:relative;width:58px;flex:none}
.plot-y span{position:absolute;right:6px;transform:translateY(-50%);font-size:11px;color:var(--secondary-text-color);white-space:nowrap}
#tip{position:fixed;left:12px;right:12px;bottom:calc(12px + var(--safe-area-inset-bottom,0px));z-index:30;max-width:560px;max-height:50vh;overflow:auto;margin:0 auto;box-sizing:border-box;white-space:pre-line;overflow-wrap:anywhere;font-size:14px;line-height:1.45;padding:12px 16px;border-radius:10px;border:1px solid var(--divider-color,#ddd);background:var(--card-background-color,#fff);color:var(--primary-text-color,#111);box-shadow:0 4px 16px rgba(0,0,0,.3)}
#tip[hidden]{display:none}
.plot-main{flex:1;min-width:0;position:relative;touch-action:pan-y pinch-zoom}
.plot-cur{position:absolute;top:0;left:0;width:0;border-left:1px dashed var(--secondary-text-color,#6b7280);pointer-events:none;z-index:1}
.plot-tip{position:absolute;top:4px;z-index:2;pointer-events:none;background:var(--card-background-color,#fff);color:var(--primary-text-color,#111);border:1px solid var(--divider-color,#ddd);border-radius:6px;padding:4px 8px;font-size:12px;line-height:1.5;white-space:nowrap;box-shadow:0 2px 8px rgba(0,0,0,.18);margin-left:8px}
.plot-tip.lft{margin-left:0;margin-right:8px}
.plot-tip .sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.plot-main svg{display:block;width:100%;border-left:1px solid var(--divider-color);border-bottom:1px solid var(--divider-color)}
.plot-x{position:relative;height:18px;margin-top:4px}
.plot-x span{position:absolute;transform:translateX(-50%);font-size:11px;color:var(--secondary-text-color);white-space:nowrap}
.plot-x span:first-child{transform:none}.plot-x span:last-child{transform:translateX(-100%)}
.plot-x.cols span{transform:translateX(-50%)}
.fc2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(340px,100%),1fr));gap:4px 28px}
.fc2 h3{display:flex;align-items:center;flex-wrap:wrap;gap:6px;min-height:30px;margin:10px 0 2px;font-size:14px}.fc2 h3 .durs{margin-left:auto}
.durs{display:inline-flex;gap:4px;flex-wrap:wrap;margin-left:12px;vertical-align:middle}
.hb{display:grid;grid-template-columns:auto auto 1fr;gap:22px;align-items:center}
.hb b{font-size:20px;font-weight:600}.hb span{font-size:12px;color:var(--secondary-text-color)}
.hb .held{display:grid;gap:8px}
.hb .nums{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));row-gap:12px}
.hb .fig{display:flex;flex-direction:column;align-items:center;text-align:center;gap:2px;padding:0 8px;border-left:1px solid var(--divider-color)}
.hb .fig ha-icon{--mdc-icon-size:28px}
[data-act=hist]{cursor:pointer;border-radius:12px;transition:background .15s}
[data-act=hist]:hover{background:var(--secondary-background-color)}
[data-act=hist]:focus-visible{outline:2px solid var(--primary-color);outline-offset:2px}
.modal.hist{max-width:860px}.modal.hist .legend>span{flex-wrap:wrap}.modal:focus{outline:none}main,.modal{overflow-wrap:break-word}.nm b{min-width:0;overflow-wrap:anywhere}
.setcols{columns:520px 3;column-gap:16px}.setcols>.card{break-inside:avoid;display:inline-block;width:100%;box-sizing:border-box}
.flow{position:relative;width:100%;max-width:1400px;margin:0 auto;container-type:inline-size}
.flow>svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
.ftrack{fill:none;stroke:var(--divider-color);stroke-width:3}
.fglow{fill:none;stroke:transparent;stroke-linecap:round;opacity:0}
.fglow.on{animation:fpulse 1.8s ease-in-out infinite}
@keyframes fpulse{0%,100%{opacity:.06}50%{opacity:.22}}
.fdots{fill:none;stroke:transparent;stroke-linecap:round}
.fnode{position:absolute;transform:translate(-50%,-50%);aspect-ratio:1;container-type:inline-size}
.fcirc{width:100%;height:100%;box-sizing:border-box;border-radius:50%;border:3px solid var(--bc,var(--divider-color));background:var(--card-background-color);
  display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;box-shadow:0 2px 10px rgba(0,0,0,.18);overflow:hidden;padding:4%}
.fcirc ha-icon{--mdc-icon-size:28cqi;color:var(--bc,var(--secondary-text-color))}
.fcirc .fv{font-size:17cqi;font-weight:600;line-height:1.15;white-space:nowrap}
.fcirc .fp{font-size:9.5cqi;color:var(--secondary-text-color);line-height:1.2;max-width:84%;text-align:center;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.fcirc .fs{font-size:10.5cqi;color:var(--secondary-text-color);line-height:1.2;max-width:92%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.fsoc{width:58%;height:5%;min-height:3px;border-radius:3px;background:var(--divider-color);margin-top:4%;overflow:hidden}.fsoc i{display:block;height:100%;width:0;transition:width .6s}
#fn-house .fcirc{--bc:var(--primary-color);border-width:4px}
#fn-grid .fcirc{--bc:var(--hp-auto)}#fn-solar .fcirc{--bc:var(--hp-solar)}

.fnode.off .fcirc{border-color:color-mix(in srgb,var(--bc,var(--divider-color)) 45%,transparent);box-shadow:none}.fnode.off ha-icon,.fnode.off .fsoc{opacity:.45}
.fcirc .fp.fw{display:block;white-space:nowrap;text-overflow:ellipsis;max-width:78%}
.fcirc .ficons{display:flex;align-items:flex-end;justify-content:center;gap:2cqi}
.fcirc .fsock{display:flex}.fcirc .fsock[hidden]{display:none}
.fcirc .fsock ha-icon{--mdc-icon-size:15cqi;color:var(--hp-ok)}
.fnode[data-act=hist]:hover{background:none}.fnode[data-act=hist]:hover .fcirc{box-shadow:0 0 0 3px var(--primary-color)}
.flbl{position:absolute;transform:translate(-50%,-50%);font-size:clamp(11px,1.7cqi,14px);font-weight:600;padding:1px 8px;border-radius:10px;background:var(--card-background-color);border:2px solid transparent;white-space:nowrap;opacity:0;transition:opacity .3s}
.flbl.on{opacity:1;box-shadow:0 1px 4px rgba(0,0,0,.15)}
.fsum{margin-top:10px}.fsum .legend>span{flex-wrap:wrap}.fsi{white-space:nowrap;margin-right:6px}
.fbar{display:flex;height:10px;border-radius:5px;overflow:hidden;background:var(--divider-color);margin-bottom:8px}.fbar i{display:block;height:100%;transition:width .6s}
@media (prefers-reduced-motion:reduce){.fglow.on{animation-duration:4s}}
/* Windows' high contrast replaces every colour: what only its colour tells keeps it, and the open tab alone is underlined */
@media print{:host{-webkit-print-color-adjust:exact;print-color-adjust:exact}.card{break-inside:avoid}h2,h3{break-after:avoid}}
@media (forced-colors:active){.dot,.sw,.seg,.seg2,.fsoc i,.fbar i,.switch i,.switch i:before,.rsvb>i{forced-color-adjust:none}nav button{border-bottom-color:Canvas}nav button.on{border-bottom-color:Highlight}}
.banner{display:flex;gap:12px;align-items:center;flex-wrap:wrap;background:var(--card-background-color);border:1px solid var(--warning-color,#b45309);border-left-width:5px;border-radius:12px;padding:12px 16px;margin-bottom:16px}
.banner .t{flex:1;min-width:200px}
.scenes{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.presets{display:flex;gap:6px;flex-wrap:wrap;margin:4px 0 10px}
.ordlist{display:grid;gap:6px;margin:4px 0}.ord{display:grid;grid-template-columns:24px minmax(0,1fr) auto auto;gap:8px;align-items:center;padding:6px 8px;border:1px solid var(--divider-color);border-radius:8px}
.chk{display:grid;gap:6px}.chk .it{display:grid;grid-template-columns:24px minmax(0,1fr) auto;overflow-wrap:anywhere;gap:8px;align-items:center;padding:6px 0;border-bottom:1px solid var(--divider-color)}
.chk .it:last-child{border-bottom:0}.chk .it .r{display:flex;gap:6px;align-items:center;flex-wrap:wrap;justify-content:flex-end}.chk .ok{color:var(--hp-ok)}.chk .no{color:var(--hp-warn)}.chk small{display:block;color:var(--secondary-text-color)}
@media(max-width:700px){header{flex-wrap:wrap;padding:10px 12px;gap:8px}header h1{flex:1 1 calc(100% - 68px);font-size:18px}header .btn{padding:6px 10px;font-size:12px}
 main{padding:10px}.hb{grid-template-columns:1fr;justify-items:center;text-align:center}.hb .nums{align-self:stretch;justify-self:stretch}.plot-y{width:46px}.card{padding:14px}nav button{padding:12px 10px}.durs{margin-left:0;margin-top:6px;display:flex}}
.tl{margin:8px 0 14px}
.tl .row{display:grid;grid-template-columns:130px 1fr;gap:10px;align-items:center;margin:8px 0}
.tl .nm{font-size:13px;line-height:1.2;overflow-wrap:anywhere}
.bar{position:relative;height:26px;background:var(--secondary-background-color);border-radius:6px;overflow:hidden}
.bar.zi{background:repeating-linear-gradient(45deg,var(--secondary-background-color),var(--secondary-background-color) 6px,rgba(59,130,246,.18) 6px,rgba(59,130,246,.18) 12px)}
.seg{position:absolute;top:3px;bottom:3px;border-radius:4px;font-size:11px;color:#fff;padding:0 6px;display:flex;align-items:center;overflow:hidden;white-space:nowrap}
.now{position:absolute;top:0;bottom:0;width:2px;background:var(--primary-text-color);z-index:2}
.axis{display:grid;grid-template-columns:130px 1fr;gap:10px;font-size:11px;color:var(--secondary-text-color)}
.axis div:last-child{display:flex;justify-content:space-between}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--secondary-text-color);margin-top:8px}
.legend span{display:inline-flex;gap:6px;align-items:center}
.legend button.lg{min-height:24px;text-align:start;overflow-wrap:anywhere;font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer;display:inline-flex;gap:6px;align-items:center}
.legend button.lg.off{opacity:.45;text-decoration:line-through}
.sw{width:12px;height:12px;border-radius:3px;display:inline-block}
button.btn,a.btn{text-decoration:none;font:inherit;font-weight:500;border-radius:8px;border:1px solid var(--divider-color);background:var(--card-background-color);color:var(--primary-text-color);padding:8px 14px;cursor:pointer;display:inline-flex;gap:6px;align-items:center;vertical-align:middle}
button.btn:hover,a.btn:hover{background:var(--secondary-background-color)}
button.btn.pri{background:var(--primary-color);color:var(--text-primary-color,#fff);border-color:transparent}
button.btn.danger{color:var(--hp-err)}
button.btn.sm{padding:4px 10px;font-size:13px}
.setpane .card{scroll-margin-top:64px}.set-find{max-width:720px;margin:0 0 16px}.set-find input{width:100%;box-sizing:border-box}
.set-res{display:flex;flex-direction:column;gap:4px;max-height:360px;overflow-y:auto}
.set-res button{display:block;text-align:left;font:inherit;color:inherit;background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:10px;padding:8px 12px;cursor:pointer}
.set-res button:hover,.set-res button:focus-visible{border-color:var(--primary-color)}
.set-res .where,.set-res .why{display:block;font-size:12.5px;color:var(--secondary-text-color)}
.card.flash{outline:3px solid var(--primary-color);outline-offset:2px;transition:outline-color 1s}
details.fixed-ip-more{font-size:12px;color:var(--secondary-text-color)}details.fixed-ip-more summary{cursor:pointer;color:var(--hp-auto)}
button.helpq{background:none;border:0;padding:0 2px;margin:0;cursor:pointer;color:var(--secondary-text-color);vertical-align:middle;--mdc-icon-size:18px;line-height:1}
button.helpq.light{color:inherit}
button.helpq:hover{color:var(--primary-color)}
button.helpq.light:hover{color:inherit;opacity:.8}
.faq{margin-bottom:8px;padding:0;scroll-margin-top:64px}@media(max-width:700px){.faq{scroll-margin-top:120px}}
.faq-q{display:flex;gap:10px;align-items:center;width:100%;text-align:left;font:inherit;font-weight:500;background:none;border:0;color:var(--primary-text-color);padding:14px 16px;cursor:pointer}
.faq-q span{flex:1}
.faq-q .chev{color:var(--secondary-text-color)}
.faq-a{padding:0 16px 14px 50px;color:var(--primary-text-color)}
.faq-t{margin:0 0 10px;line-height:1.5}
.changes{margin:4px 0 12px;padding-left:18px}.changes li{margin:3px 0}.changes a{color:var(--hp-auto);white-space:nowrap}
.bar-actions{display:flex;justify-content:space-between;align-items:center;margin:0 0 14px;gap:10px;flex-wrap:wrap}
.bar-actions h2{margin:0;font-size:18px}
.bar-actions h3{margin:0;font-size:16px}
.empty{text-align:center;padding:40px 20px;color:var(--secondary-text-color)}
.empty ha-icon{--mdc-icon-size:56px;opacity:.5}.empty .btn ha-icon{--mdc-icon-size:20px;opacity:1}
.empty h3{color:var(--primary-text-color);margin:10px 0 4px}
.sch{display:flex;gap:12px;align-items:center}
.sch .when{font-size:20px;font-weight:600}
.sch .meta{flex:1;min-width:0}
.sch .sub{font-size:13px;color:var(--secondary-text-color);margin-top:2px}
.sch.off{opacity:.55}
.dayrow{display:flex;gap:3px;margin-top:6px}
.dayrow span{font-size:10px;width:26px;text-align:center;padding:2px 0;border-radius:4px;background:var(--secondary-background-color);color:var(--secondary-text-color)}
.dayrow span.on{background:var(--primary-color);color:var(--text-primary-color,#fff)}
.log{font-family:monospace;font-size:12px;max-height:240px;overflow:auto}
.log div{padding:3px 0;border-bottom:1px solid var(--divider-color)}
.log .t{color:var(--secondary-text-color)}
.switch{position:relative;width:42px;height:24px;flex:none}
.switch input{opacity:0;width:0;height:0}
.switch i{position:absolute;inset:0;background:var(--disabled-text-color,#999);border-radius:99px;cursor:pointer;transition:.15s}
.switch i:before{content:"";position:absolute;width:18px;height:18px;left:3px;top:3px;background:#fff;border-radius:50%;transition:.15s}
.switch input:checked+i{background:var(--primary-color)}
.switch input:checked+i:before{transform:translateX(18px)}
.overlay{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:20;display:flex;align-items:flex-start;justify-content:center;overflow:auto;padding:24px 12px}
.modal{background:var(--card-background-color);border-radius:16px;width:100%;max-width:640px;padding:22px;box-shadow:0 10px 40px rgba(0,0,0,.4)}
.modal h2{margin:0 0 4px;font-size:20px}
.modal .lead{color:var(--secondary-text-color);margin:0 0 16px;font-size:14px}
.modal h3{font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--secondary-text-color);margin:20px 0 8px}
.f{display:flex;flex-direction:column;gap:4px;margin:10px 0;min-width:0}
.f label{font-size:13px;color:var(--secondary-text-color);overflow-wrap:anywhere}
.hint,p.sub,div.sub{font-size:12px;color:var(--secondary-text-color)}span.sub{color:var(--secondary-text-color)}
input[type=text],input[type=email],input[type=password],input[type=search],input[type=number],input[type=time],input[type=date],input[type=month],select,textarea{font:inherit;padding:9px 10px;border-radius:8px;border:1px solid var(--divider-color);background:var(--secondary-background-color);color:var(--primary-text-color);width:100%}
input::-webkit-calendar-picker-indicator{margin-block:-4px}input::-webkit-datetime-edit{margin-block:-1px}
input:focus,select:focus,textarea:focus{outline:2px solid var(--primary-color);outline-offset:-1px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.three{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.seg-pick{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
.seg-pick label{border:2px solid var(--divider-color);border-radius:10px;padding:10px 6px;text-align:center;cursor:pointer;font-size:13px;display:flex;flex-direction:column;align-items:center;gap:4px;color:var(--primary-text-color)}
/* not display:none: the Tab key and a screen reader would pass them by (#1295) */
.seg-pick label,.daypick label,.presets label{position:relative}.seg-pick input,.daypick input,.presets label input{position:absolute;opacity:0;width:1px;height:1px;min-height:0;margin:0;padding:0;border:0;pointer-events:none}
.seg-pick label:has(input:focus-visible),.daypick label:has(input:focus-visible) span,.presets label:has(input:focus-visible){outline:3px solid var(--primary-text-color);outline-offset:2px}
.seg-pick input:checked+span{font-weight:700}
.seg-pick label:has(input:checked){border-color:var(--c);background:color-mix(in srgb,var(--c) 18%,transparent)}
.daypick{display:flex;gap:6px;flex-wrap:wrap}
.daypick label{cursor:pointer}
.daypick span{display:block;padding:8px 11px;border-radius:8px;border:1px solid var(--divider-color);font-size:13px}
.daypick input:checked+span{background:var(--primary-color);color:var(--text-primary-color,#fff);border-color:transparent}
.presets{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px}
.presets label{border:2px solid var(--divider-color);border-radius:10px;padding:10px;cursor:pointer;font-size:13px}
.presets label:has(input:checked){border-color:var(--primary-color);background:color-mix(in srgb,var(--primary-color) 14%,transparent)}
.checks{display:flex;gap:8px;flex-wrap:wrap}
.checks label{display:flex;gap:6px;align-items:center;border:1px solid var(--divider-color);border-radius:8px;padding:6px 10px;font-size:14px;color:var(--primary-text-color)}
.err{color:var(--hp-err);font-size:14px;margin-top:12px;min-height:18px}
.foot{display:flex;justify-content:space-between;gap:8px;margin-top:18px;flex-wrap:wrap}
.foot .r{display:flex;gap:8px;margin-left:auto}
details summary{cursor:pointer;color:var(--secondary-text-color);font-size:13px;margin:7px 0 0;padding:5px 0}
.rsv{margin-top:14px;padding-top:12px;border-top:1px solid var(--divider-color)}.rsv .sub{font-size:12px;color:var(--secondary-text-color);margin-top:6px}.rsv .sub.err{color:var(--error-color,#c62828)}
.rsvh{display:flex;align-items:center;gap:6px}.rsvh ha-icon{--mdc-icon-size:18px;color:var(--primary-color)}.rsvh span{margin-left:auto;font-weight:600;font-size:16px}
.rsvb{position:relative;height:26px;margin:14px 0 2px;border-radius:8px;background:var(--divider-color)}.rsvb>i{position:absolute;top:0;bottom:0;left:0;border-radius:8px}
.rsvb .ch{background:var(--hp-ok);opacity:.45}.rsvb .kp{background:repeating-linear-gradient(45deg,var(--primary-color) 0 5px,transparent 5px 10px);opacity:.75;border-radius:8px 0 0 8px}.rsvb.off .kp{opacity:.2}
.rsvb .mk{width:4px;margin-left:-2px;background:var(--primary-color)}
.rsvb input[type=range]{-webkit-appearance:none;appearance:none;position:absolute;top:-7px;height:40px;margin:0;padding:0;border:0;background:none;box-sizing:border-box;cursor:ew-resize;min-width:0;max-width:none;touch-action:pan-y}
.rsvb input[type=range]::-webkit-slider-runnable-track{height:40px;background:none}.rsvb input[type=range]::-moz-range-track{height:40px;background:none}
.rsvb input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:24px;height:40px;border-radius:12px;border:3px solid var(--card-background-color,#fff);background:var(--primary-color);box-shadow:0 1px 4px rgba(0,0,0,.45)}
.rsvb input[type=range]::-moz-range-thumb{box-sizing:border-box;width:24px;height:40px;border-radius:12px;border:3px solid var(--card-background-color,#fff);background:var(--primary-color);box-shadow:0 1px 4px rgba(0,0,0,.45)}
.rsvb input[type=range]:focus{outline:none}.rsvb input[type=range]:focus-visible::-webkit-slider-thumb{box-shadow:0 0 0 3px var(--primary-text-color)}.rsvb input[type=range]:focus-visible::-moz-range-thumb{box-shadow:0 0 0 3px var(--primary-text-color)}
.rsv [hidden]{display:none}.rsvr .btn[disabled]{opacity:.45;cursor:default}
.rsvs{display:flex;justify-content:space-between;font-size:11px;color:var(--secondary-text-color);margin-top:8px}
.rsvr{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:8px}.rsvr input{width:76px}
.rng{display:flex;gap:10px;align-items:center}.rng input[type=range]{flex:1}.rng output{min-width:70px;text-align:right;font-weight:600}
.tbl .nw{white-space:nowrap}.tbl{width:100%;border-collapse:collapse;font-size:13px}
.tblw{overflow-x:auto;max-width:100%}
.tbl th,.tbl td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--divider-color)}
.tbl th{color:var(--secondary-text-color);font-weight:500}
.kv th{text-align:left;font-weight:400}
.banner{border-radius:10px;padding:10px 14px;margin:0 0 14px;font-size:14px}
.banner.warn{background:#b45309;color:#fff}.banner.info{background:var(--secondary-background-color)}
a{color:var(--hp-auto)}
.seg2{position:absolute;top:3px;bottom:3px;border-radius:4px;color:#fff;font-size:11px;padding:0 5px;display:flex;align-items:center;overflow:hidden;white-space:nowrap}
.seg2{container-type:inline-size}.seg2 .sg-n{margin-right:4px}.seg2 .sg-l{overflow:hidden;text-overflow:ellipsis}@container (max-width:105px){.seg2 .sg-n{display:none}}@container (max-width:62px){.seg2 .sg-m{display:none}}@container (max-width:36px){.seg2 .sg-p,.seg2 .sg-l{display:none}}
.rule{display:grid;grid-template-columns:2fr 1fr 1fr auto;gap:8px;align-items:end;margin:6px 0}
.steps div{padding:3px 0}.ok{color:var(--hp-ok)}.bad{color:var(--hp-err)}
@media(max-width:430px){.chk .it{grid-template-columns:24px minmax(0,1fr)}.chk .it>:nth-child(3){grid-column:2}}
/* (last: it must win over the rules above, #1293) */
@media (forced-colors:active){svg text{fill:CanvasText!important}.now{background:CanvasText}.dayrow span.on,.daypick input:checked+span,.subtabs button.on{forced-color-adjust:none;background:Highlight;color:HighlightText;border-color:Highlight}.seg-pick label:has(input:checked),.presets label:has(input:checked){border-color:Highlight;outline:2px solid Highlight}.seg-pick label:has(input:focus-visible),.presets label:has(input:focus-visible){outline:3px dashed CanvasText}}
@media(max-width:600px){.plot-x span:nth-child(2),.plot-x span:nth-child(4){display:none}.tl .row,.axis{grid-template-columns:80px 1fr}.tl .nm{font-size:12px}.two,.three{grid-template-columns:1fr}.three>.f{grid-column:auto!important}.seg-pick{grid-template-columns:repeat(2,1fr)}}
`;


// Meaning carried by text, icons or thin marks needs a shade per theme: no one colour reads at 4.5:1 on both a white and a
// near-black card. These follow Home Assistant's light / dark mode (the panel sets [dark] from hass.themes.darkMode).
const INK = { ok: "var(--hp-ok)", warn: "var(--hp-warn)", err: "var(--hp-err)", auto: "var(--hp-auto)",
  charge: "var(--hp-charge)", discharge: "var(--hp-discharge)", hold: "var(--hp-hold)" };
// Text on a coloured fill (mode chips, schedule bars): near-black or white, whichever has more contrast on that fill.
const onFill = (hex) => {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ""));
  if (!m) return "#fff";
  const ch = (i) => { const c = parseInt(m[1].slice(i, i + 2), 16) / 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  const L = 0.2126 * ch(0) + 0.7152 * ch(2) + 0.0722 * ch(4);
  return (L + 0.05) / (0.0056 + 0.05) > 1.05 / (L + 0.05) ? "#111" : "#fff";      // #111 has a luminance of 0.0056
};

// Dates as they are read here: the day first. "2026-12-01" -> "01-12-2026", a month "2026-12" -> "12-2026", anything else as
// it is. (Kept year first in the data and in CSV files, which spreadsheets sort; only what is shown is turned round.)
const fmtDay = (s) => {       // (a time after the day stays, as written: "2026-12-01T13:05+00:00" -> "01-12-2026 13:05")
  const v = String(s ?? ""), m = v.match(/^(\d{4})-(\d{2})(?:-(\d{2})(?:[ T](\d{2}:\d{2}(?::\d{2})?)(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?)?$/);
  return m ? (m[3] ? `${m[3]}-${m[2]}-${m[1]}${m[4] ? ` ${m[4]}` : ""}` : `${m[2]}-${m[1]}`) : v;
};
// ...the day, month and time of a stamp: "2026-12-01T13:05:00+00:00" -> "01-12 13:05" (its time as written)
const fmtDMT = (s) => { const m = String(s ?? "").match(/^\d{4}-(\d{2})-(\d{2})[ T](\d{2}:\d{2})/); return m ? `${m[2]}-${m[1]} ${m[3]}` : ""; };
// ...an ISO week by its Monday, day and month: "2026-W50" -> "07-12" (anything else as it is)
const fmtWeek = (s) => {
  const m = String(s ?? "").match(/^(\d{4})-W(\d{1,2})$/);
  if (!m) return String(s ?? "");
  const jan4 = new Date(Date.UTC(+m[1], 0, 4)), mon = new Date(jan4.getTime() - ((jan4.getUTCDay() + 6) % 7) * 864e5 + (+m[2] - 1) * 7 * 864e5);
  return `${String(mon.getUTCDate()).padStart(2, "0")}-${String(mon.getUTCMonth() + 1).padStart(2, "0")}`;
};
// ...the day and month only: "2026-12-01" -> "01-12"
// Under every box where an IP address is typed: a device the router gives a new address to is lost until it is found again (#536)
// A small "?" that opens the Help tab at one entry (panel-help.js). light: on a coloured banner.
const helpLink = (id, light) => { const _t = t; return `<button class="helpq${light ? " light" : ""}" data-act="help" data-id="${id}" title="${_t("util.what_does_this_mean")}" aria-label="${_t("util.what_does_this_mean")}"><ha-icon icon="mdi:help-circle-outline"></ha-icon></button>`; };
// The tip under an address box. It sits in a form, so its answer opens in place (going to the Help tab would close the
// form and lose what was typed).
const fixedIpHint = () => { const _t = t; return `<span class="hint fixed-ip">${_t("util.fixed_ip_hint")}</span><details class="hint fixed-ip-more"><summary>${_t("util.fixed_ip_how")}</summary>${_t("help.a_fixed_ip")}</details>`; };   // (_t: as the i18n check finds keys)
const fmtDM = (s) => { const v = String(s ?? ""), m = v.match(/^\d{4}-(\d{2})-(\d{2})$/); return m ? `${m[2]}-${m[1]}` : v; };

// The locale dates and times are written in: never month first unless the user chose that in their Home Assistant profile
// (Date format: MDY). English is written the British way (15/12/2026); another language its own way (its names, its order).
let LOC = "en-GB";
const setLocale = (hass) => {
  const l = (hass && hass.locale) || {}, lang = String(l.language || (hass && hass.language) || "en");
  let want = /^en\b/i.test(lang) ? (l.date_format === "MDY" ? "en-US" : "en-GB") : lang;
  try { new Intl.DateTimeFormat(want); } catch (e) { want = "en-GB"; }       // (a language the browser cannot write)
  const clock = { 12: "h12", 24: "h23" }[l.time_format];                      // the clock chosen in the profile (#1085)
  LOC = clock ? new Intl.Locale(want, { hourCycle: clock }).toString() : want;
};
const loc = () => LOC;

// Why a call failed, in words. While the connection is down Home Assistant's client answers with its whole reply
// ({type: "result", error: {code: 3}}) or the bare number 3, which read "[object Object]" and "3" (#1093).
const errText = (e) => {
  const _t = t, x = (e && e.error) || e;
  if (x === 3 || (x && x.code === 3)) return _t("util.connection_lost");
  return (x && x.message) || String(x);
};

// The days something applies to: seven marks, and in words for whoever cannot see their colour (#1294)
const dayRow = (days) => `<div class="dayrow" role="img" aria-label="${esc(days.length === 7 ? t("plan.anker_every_day") : DAYS.filter((_, i) => days.includes(i)).join(", "))}">${DAYS.map((d, i) => `<span class="${days.includes(i) ? "on" : ""}">${d.slice(0, 2)}</span>`).join("")}</div>`;

// one CSV cell, quoted; text that starts like a formula (a name typed as "=...", a register's text), not a number, is
// prefixed with ' so a spreadsheet shows it rather than runs it
// (with the mark that says it is UTF-8: without it Excel shows "Küche" and a £ sign as other letters, #845)
const csvBlob = (csv) => new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8" });
const csvCell = (c) => { let s = String(c ?? ""); if (/^[=+\-@\t\r]/.test(s) && !isFinite(Number(s))) s = "'" + s; return `"${s.replace(/"/g, '""')}"`; };

export { MODES, SERIES, UNITS, DAYS, dayRow, esc, csvBlob, csvCell, fixedIpHint, helpLink, fmtW, fmtKwh, fmtMoney, fmtPrice, fmtDay, fmtDM, fmtDMT, fmtWeek, slug, freeId, sameName, CSS, INK, onFill, t as _t, en, setTexts, langFor, LANGS, setLocale, loc, errText };
