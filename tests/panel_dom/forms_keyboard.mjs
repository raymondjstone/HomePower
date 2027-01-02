// A form used by keyboard (#970): the focus goes into it, the page behind is out of reach, Escape closes it while nothing in it was
// changed, and the focus is back on the button that opened it.
// usage: node forms_keyboard.mjs
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event", "KeyboardEvent"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
globalThis.alert = () => {}; globalThis.confirm = () => true;
process.on("unhandledRejection", (e) => { console.log("UNHANDLED", e && e.stack); process.exitCode = 1; });
await import(`${PANEL}?v=1`);
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, callWS: async (m) => (m.type === "homepower/get" ? payload.get : {}), connection: { subscribeMessage: () => Promise.resolve(() => {}) }, user: { is_admin: true } };
const wait = (ms) => new Promise((r) => setTimeout(r, 3 * ms));
await wait(200);
let failures = 0;
const must = (name, ok, extra = "") => { console.log(ok ? "ok  " : "FAIL", name, ok ? "" : extra); if (!ok) failures++; };
const R = el.shadowRoot, $ = (q) => R.querySelector(q), at = () => R.activeElement, app = R.getElementById("app");
const press = (key) => (at() || app).dispatchEvent(new w.KeyboardEvent("keydown", { key, bubbles: true, composed: true }));
const fire = (e, type) => e.dispatchEvent(new w.Event(type, { bubbles: true, composed: true }));
const open = async (tab, act) => {
  el.tab = tab; el._lastHtml = null; el._render();
  const b = $(`#app [data-act="${act}"]`); b.focus(); b.click(); await wait(20);
};
const isOn = (act) => !!at() && at().dataset.act === act && app.contains(at());

for (const [tab, act] of [["inverters", "add-battery"], ["inverters", "edit-battery"], ["inverters", "battery-details"], ["schedules", "add-schedule"]]) {
  await open(tab, act);
  must(`${act}: the keyboard goes into the form`, !!$(".modal") && $(".modal").contains(at()), String(at() && at().outerHTML).slice(0, 120));
  must(`${act}: the page behind is out of its reach`, app.hasAttribute("inert") && $(".modal").getAttribute("aria-modal") === "true");
  press("Escape");
  must(`${act}: Escape closes it, nothing being changed`, !$(".modal") && !app.hasAttribute("inert"));
  must(`${act}: the keyboard is back on the button that opened it`, isOn(act), String(at() && at().outerHTML).slice(0, 120));
}

// a phone's Back button (#1086): the form is a step in the history; Back closes it and the page stays
const H = w.history, back = async () => { H.back(); await wait(60); }, inForm = () => !!(H.state && H.state.homepowerForm);
await wait(60);
must("closed another way, the form's step in the history is gone", !inForm());
await open("inverters", "add-battery");
must("an open form is a step in the history", inForm());
await back();
must("Back closes the form", !$(".modal") && !inForm() && isOn("add-battery"));
await open("inverters", "add-battery");
{ const n = $("#b-name"); n.value = "Loft"; fire(n, "input"); }
await back();
must("Back does not throw away what was typed", !!$(".modal") && $("#b-name").value === "Loft" && inForm());
$('.modal [data-act="close"]').click(); await wait(60);
must("Cancel then closes it, and leaves no step behind", !$(".modal") && !inForm());
await open("inverters", "add-battery");
el._closeModal(); el.shadowRoot.querySelector('#app [data-act="add-battery"]').click(); await wait(60);
must("a form opened straight after another stays", !!$(".modal") && inForm());
el._closeModal(); await wait(5); el.shadowRoot.querySelector('#app [data-act="add-battery"]').click(); await wait(60);
must("...also while the first one's step is going", !!$(".modal") && inForm());
H.pushState({ dialog: "more-info" }, ""); await back();
must("a Home Assistant dialog over the form closed: the form stays", !!$(".modal"));
el.remove(); await back();
must("Back while the page is not shown is not the page's", !!$(".modal"));
document.body.appendChild(el); el._closeModal(); await wait(60);
H.pushState({ homepowerForm: true }, "");
el.remove(); document.body.appendChild(el); await wait(60);
must("loaded again with a form's step left: it goes", !inForm());

// typed in: Escape does not throw it away; Cancel does, and the next form starts afresh
await open("inverters", "add-battery");
const name = $("#b-name"); name.focus(); name.value = "Loft"; fire(name, "input");
press("Escape");
must("a form typed in stays open on Escape", !!$(".modal") && $("#b-name").value === "Loft");
$('.modal [data-act="close"]').click();
must("Cancel closes it, the keyboard back where it was", !$(".modal") && isOn("add-battery"));
await open("inverters", "add-battery"); press("Escape");
must("what was typed in one form does not hold the next open", !$(".modal"));
// a button in the form that changes it counts as a change too
await open("inverters", "add-battery");
$('.modal [data-act]:not([data-act="close"]):not([data-act="save-battery"])').click(); await wait(20); press("Escape");
must("a button used in the form holds it open", !!$(".modal"));
el._closeModal();
await open("schedules", "add-schedule");
const day = $('.modal [name="s-day"]'); day.checked = !day.checked; fire(day, "change"); press("Escape");
must("a day ticked holds it open", !!$(".modal"));
el._closeModal();
// Enter in a field presses the form's main button (#1118)
{
  await open("schedules", "add-schedule");
  let saves = 0; const main = $('.modal [data-act="save-schedule"]'), real = main.click; main.click = () => { saves++; };
  $("#s-name").focus(); press("Enter");
  must("Enter in a field saves", saves === 1);
  $('.modal [name="s-day"]').focus(); press("Enter"); main.focus(); press("Enter");
  must("...not on a tick box, nor twice on the button itself", saves === 1);
  main.disabled = true; $("#s-name").focus(); press("Enter"); main.disabled = false;
  at().dispatchEvent(new w.KeyboardEvent("keydown", { key: "Enter", bubbles: true, composed: true, isComposing: true }));
  $("#s-name").setAttribute("list", "x"); press("Enter");
  must("...nor while it cannot, a word is composed or a suggestion picked", saves === 1);
  main.click = real; el._closeModal();
}
el._closeModal();

// drawn again while in use: the same box keeps the keyboard (another model chosen; the sheet's readings arriving)
await open("inverters", "add-battery");
const kind = $("#b-kind"); kind.focus(); kind.value = [...kind.options].find((o) => !o.selected).value; fire(kind, "change"); await wait(20);
must("another model chosen: the keyboard stays on the list", !!at() && at().id === "b-kind" && $(".modal").contains(at()), String(at() && at().outerHTML).slice(0, 120));
el._closeModal();
await open("inverters", "battery-details");
$('.modal [data-act="close"]').focus(); el._paintDetails();
must("the details drawn again: the keyboard stays on its button", !!at() && at().dataset.act === "close" && $(".modal").contains(at()));
$('.modal [data-act="edit-battery"]').click(); await wait(20);
must("Edit in the details opens the form with the keyboard in it", !!$("#b-name") && $(".modal").contains(at()));
press("Escape");
must("...and Escape goes back to the page, on the Details button", !$(".modal") && isOn("battery-details"), String(at() && at().outerHTML).slice(0, 120));
// a table wider than its box can be reached and so scrolled by keyboard, and keeps the focus when drawn again (#972)
el.tab = "insights"; el._lastHtml = null; el._render();
{
  const wide = (on) => { Object.defineProperty(w.HTMLElement.prototype, "scrollWidth", { configurable: true, get() { return on && this.classList.contains("tblw") ? 900 : 0; } }); };
  const box = () => [...app.querySelectorAll(".tblw")].find((b) => !b.querySelector("button,a,input,select,textarea,summary"));
  must("the page has a table", !!box());
  wide(false); press("Tab");
  must("a table that fits is no stop", !box().hasAttribute("tabindex"));
  wide(true); press("Tab");
  must("a wide one is, by name", box().tabIndex === 0 && !!box().getAttribute("aria-label"), box().outerHTML.slice(0, 120));
  const was = box(); was.focus(); el._lastHtml = null; el._render();
  must("drawn again: still on it", box() !== was && at() === box(), String(at() && at().outerHTML).slice(0, 120));
  const t = box().cloneNode(true); t.removeAttribute("tabindex"); t.id = "with-button"; t.append(document.createElement("button")); app.append(t); press("Tab");
  must("one with a button in it needs no stop of its own", !t.hasAttribute("tabindex"));
  t.remove();
  delete w.HTMLElement.prototype.scrollWidth;
}
// what went wrong, and "Saved", are read out
{
  const dir = path.join(HERE, "..", "..", "custom_components", "homepower", "frontend");
  const silent = fs.readdirSync(dir).filter((f) => f.endsWith(".js")).flatMap((f) => [...fs.readFileSync(path.join(dir, f), "utf8").matchAll(/<div class="err" id="[^>]*/g)].map((m) => `${f}: ${m[0]}`)).filter((x) => !/role="(alert|status)"/.test(x));
  must("every message place is announced", !silent.length, silent.join(", "));
}
console.log(failures ? `${failures} FAILED` : "all ok");
process.exit(failures || process.exitCode ? 1 : 0);
