// Power cuts (#886): the tab is there only once a postcode and a network operator are saved; what it says for each answer, texts
// from the operator escaped; and Settings > Backup's Refresh button and last-received time, updated without a redraw.
import fs from "fs";
import { JSDOM } from "jsdom";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const PANEL = pathToFileURL(path.join(HERE, "..", "..", "custom_components", "homepower", "frontend", "homepower-panel.js")).href;
const payload = JSON.parse(fs.readFileSync(path.join(HERE, "payload.json"), "utf8"));
const w = new JSDOM("<body></body>", { url: "http://localhost/" }).window;
for (const k of ["HTMLElement", "customElements", "document", "MouseEvent", "Event"]) globalThis[k] = w[k];
Object.defineProperty(globalThis, "localStorage", { value: w.localStorage, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
await import(`${PANEL}?v=pc`); await customElements.get("homepower-panel").ready;
const clone = (x) => JSON.parse(JSON.stringify(x)), sleep = (ms) => new Promise((r) => setTimeout(r, ms));
payload.get.live.powercuts = null; Object.assign(payload.get.settings, { dno: "", dno_postcode: "", dno_all: false });      // off to begin with
let failures = 0, answer = null;
const sent = [];
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    sent.push(m.type);
    if (m.type === "homepower/get") return clone(payload.get);
    if (m.type === "homepower/powercuts/refresh") { if (answer instanceof Error) throw answer; return clone(answer); }
    return {};
  } };
await sleep(200);
const R = el.shadowRoot, text = () => R.querySelector("main").textContent.replace(/\s+/g, " ");
const show = (tab) => { el.tab = tab; el._lastHtml = null; el._render(); };

check(!R.querySelector('[data-tab="powercuts"]'), "off: no tab");
show("powercuts");
check(/Save your network operator/.test(text()) && /Isle of Man/.test(text()), "drawn all the same (kept as the last tab): how to start, and where it works");
show("settings");
check(/Save your network operator/.test(R.getElementById("dno-box").textContent) && !R.querySelector('[data-act="powercuts-refresh"]'), "Settings, off: no Refresh button");
check([...R.querySelectorAll("#st-dno option")].map((o) => o.value).join() === ",SSEN,SP,UKPN,NG,NPG,ENW" && R.getElementById("st-dno_postcode"), "the operators to pick from, and the postcode");
const sec = R.getElementById("dno-box").closest(".card").textContent;
check([...R.querySelectorAll("#st-dno_part option")].map((o) => o.value).join() === ",SHEPD,SEPD,SPD,SPM" && R.getElementById("st-dno_part").value === "", "the parts of SSEN's and Scottish Power's area, all of it to begin with (#1366)");
check(/UK only/.test(sec) && /micro/.test(sec) && /Isle of Man/.test(sec), "Settings says it is UK only, without micro-DNOs or the Isle of Man");

check(/Pick the right one/.test(sec) && /www\.powercut105\.com/.test(sec), "and that the wrong operator would never show a cut");

const at = (s) => new Date(Date.now() + s * 1000).toISOString();
const cut = { ref: "R<1>", planned: false, state: "on_site", where: "<img src=x>", customers: 12, message: "Sorry <script>", reported: "2026-12-26T10:05:00+00:00", start: null, fix: "2026-12-26T14:00:00+00:00" };
const base = { dno: "SP", name: "SP Energy Networks", site: "https://powercuts.spenergynetworks.co.uk/", postcode: "EH14 2BN", received: "2026-12-26T11:22:33+00:00", asked: "2026-12-26T11:22:33+00:00",
  next: "2026-12-26T12:22:33+00:00", manual_from: at(-5), error: "", busy: false, status: "cut", old: false, total: 7, cuts: [cut], near: [], near_count: 0 };
el.data.settings = { ...el.data.settings, dno: "SP", dno_postcode: "EH14 2BN" };
const view = (o) => { el.live.powercuts = { ...base, ...o }; };

for (const [half, on] of [[{ dno_postcode: "", dno_all: false }, false], [{ dno_postcode: "", dno_all: true }, true], [{ dno: "", dno_postcode: "EH14 2BN", dno_all: true }, false]]) {
  const had = el.data.settings; el.data.settings = { ...had, ...half }; el._lastHtml = null; el._render();
  check(!!R.querySelector('[data-tab="powercuts"]') === on, `${JSON.stringify(half)}: ${on ? "the tab" : "no tab"}`); el.data.settings = had;
}
view({});
show("powercuts");
check(R.querySelector('[data-tab="powercuts"]').textContent.includes("Power cuts"), "on: the tab");
check(/A power cut is listed for EH14 2BN/.test(text()) && /26-12-2026 11:22(?!:)/.test(text()) && /Expected back26-12-2026 14:00/.test(text()) && /Engineers on site/.test(text()) && /whole list: 7/.test(text()), "a cut, when it was received, and its details");
check(!R.querySelector("main img, main script") && text().includes("R<1>") && text().includes("Sorry <script>"), "the operator's words are escaped");
check(/UK only/.test(text()), "UK only on the tab too");
const card = () => { const c = R.querySelector("[data-cut]"); return [...c.querySelectorAll(".chip")].map((x) => x.textContent).join("|") + " " + [...c.querySelectorAll(".tbl tr")].map((r) => [...r.children].map((x) => x.textContent).join("=")).join("|"); };
check(card() === "Unplanned|Engineers on site Reported=26-12-2026 10:05|Expected back=26-12-2026 14:00|Customers affected=12|Reference=R<1>", "all that is known of a cut, each by its name: " + card());
check(R.querySelector("[data-cut] b").textContent === "<img src=x>" && R.querySelector("[data-cut] p").textContent === "Sorry <script>", "where it is, and the operator's message");
check(R.querySelector("main h2").textContent === "Power cuts" && /No power and nothing listed\? Call 105/.test(text()) && R.querySelector('[data-act="powercuts-refresh"]').textContent === "Refresh now" && R.querySelector('main [data-act="open-setting"]').textContent === "Settings"
  && [...R.querySelectorAll("main a")].some((a) => a.textContent === "The operator's power cut page" && a.href === base.site) && R.querySelector("#pc-naepower h3").textContent === "Power cuts on your phone: NaePower", "the title, the buttons, the operator's own page, and 105 for a cut that is not listed");
view({ status: "planned", cuts: [{ ...cut, planned: true, state: "on_way", start: "2026-12-28", reported: null, fix: null, where: "", message: "", customers: null }] }); show("powercuts");
check(/A planned power cut is listed/.test(text()) && /Off from28-12-2026/.test(text()) && /on their way/.test(text()), "a planned one, on its day");
check(card() === "Planned|Engineers on their way Off from=28-12-2026|Reference=R<1>", "and no row for what is not known: " + card());
view({ status: "near", cuts: [], near: [cut], near_count: 25 }); show("powercuts");
check(/No power cuts are listed for EH14 2BN/.test(text()) && /Others in EH14/.test(text()) && /And 24 more/.test(text()), "none here, others in the district");
check([...R.querySelectorAll(".tbl tr")].every((r) => r.querySelector("th[scope=row]")), "each figure's label is its row's heading (a screen reader reads the two together)");
// everything the operator or the saved list words, not only its message, is shown as written and never as page code
const evil = "<i class=evil>x</i>";
view({ status: "cut", name: evil, postcode: "EH14 2BN", cuts: [{ ...cut, ref: evil + "\"", areas: [evil], start: evil, reported: evil, fix: evil, where: evil, message: evil }], error: evil, asked: evil, received: evil, site: "https://x/\"><i class=evil>" }); show("powercuts");
check(!R.querySelector("i.evil") && (text().match(/<i class=evil>/g) || []).length >= 8, "every word of the operator's is escaped");
check(/does not always mean your home is off/.test(text()), "listed: with the note that it may not be off");
view({ status: "none", cuts: [], near: [], received: null, total: 0 }); show("powercuts");
check(!/does not always mean/.test(text()) && !/whole list/.test(text()) && !/Others in/.test(text()) && !/more in this district/.test(text()) && !/hours old/.test(text()) && !R.querySelector("[data-cut]"), "nothing received: no notes about a list there is not");
view({ status: "near", cuts: [], near: [cut], near_count: 1 }); show("powercuts");
check(/Others in EH14/.test(text()) && !/more in this district/.test(text()) && !/does not always mean/.test(text()), "one other, and that is all of them");
check(!R.querySelector("[data-cut] .chip.warn") === !!cut.planned, "a fault's mark stands out, planned work's does not");
view({ status: "clear", cuts: [], old: true, error: "it <b>answered</b> 503" }); show("powercuts");
check(/not known whether/.test(text()) && !/No power cuts are listed/.test(text()) && /failed: it <b>answered<\/b> 503/.test(text()) && /out of date/.test(text()), "an old list never says all is well, and the failure is said");
view({ status: null, received: null, next: null, cuts: [] }); show("powercuts");
check(/No list received yet/.test(text()) && /Nothing received from SP Energy Networks yet/.test(text()), "nothing received yet");
// every cut the operator lists (#887)
const far = { ...cut, ref: "FAR", areas: ["KY1", "KY<2>"] }, plan = { ...far, ref: "PLAN", planned: true };
view({ near: [cut], near_count: 1, all: [cut, far, plan] }); show("powercuts");
check(/A power cut is listed for EH14 2BN/.test(text()) && /All live faults \(2\)/.test(text()) && /All planned cuts \(1\)/.test(text()) && !/Others in/.test(text()), "every cut: the home's at the top, then all, live and planned apart");
check(/DistrictsKY1, KY<2>/.test(text()) && R.querySelectorAll('[data-cut="PLAN"]').length === 1, "each with its districts");
el.data.settings.dno_postcode = ""; el.data.settings.dno_all = true;
view({ postcode: "", status: null, cuts: [], all: [far], total: 1 }); show("powercuts");
check(R.querySelector('[data-tab="powercuts"]') && /Power cuts listed by SP Energy Networks: 1/.test(text()) && /None in the list/.test(text()) && !/listed for/.test(text()) && !/No list received/.test(text()), "no postcode: the whole list, nothing said about a home");
check(!/Listed below/.test(text()), "all of its area: nothing said of a part");
view({ postcode: "", status: null, cuts: [], all: [far], total: 1, part: "north <Scotland>" }); show("powercuts");      // one part of its area (#1366)
check(/Power cuts listed by SP Energy Networks in north <Scotland>: 1/.test(text()) && !/whole list/.test(text()) && text().split("in north <Scotland>").length === 2, "one part of its area: how many there, said once, and nothing of its whole area (#1428)");
view({ all: [far], total: 1, part: "north Scotland" }); show("powercuts");
check(/A power cut is listed for EH14 2BN/.test(text()) && /in north Scotland: 1/.test(text()) && !/whole list/.test(text()), "with a postcode too, the count of that part");
view({ total: 4, part: "north Scotland" }); show("powercuts");
check(/in north Scotland: 4/.test(text()) && !/whole list/.test(text()) && !R.querySelector("[data-all]"), "the full list off: the count is of that part all the same");
view({ postcode: "", status: null, cuts: [], all: null, total: 0, received: null }); show("powercuts");
check(/No list received yet/.test(text()), "no postcode and nothing received yet");
el.data.settings.dno_postcode = "EH14 2BN"; view({});
R.querySelector('[data-act="open-setting"]').click(); await sleep(60);
check(el.tab === "settings" && !R.querySelector('.setpane[data-sub="backup"]').hidden, "its button opens the settings");

// Settings: the button waits for its minute; pressed, the time changes in place and what is typed stays
view({}); show("settings");
const box = () => R.getElementById("dno-box"), btn = () => R.querySelector('[data-act="powercuts-refresh"]');
check(/Last received from SP Energy Networks: 26-12-2026 11:22/.test(box().textContent) && !btn().disabled && /at most once a minute/.test(box().textContent), "when a list was last received, and Refresh");
view({ manual_from: at(40) }); el._pcPatch();
check(btn().disabled, "within a minute of the last look: the button waits");
view({ busy: true }); el._pcPatch(); check(btn().disabled, "and while the list is read");
view({}); el._pcPatch();
R.getElementById("st-dno_postcode").value = "typed";
answer = { ...base, received: "2026-12-26T11:59:00+00:00", manual_from: at(60) };
btn().click(); await sleep(30);
check(sent.includes("homepower/powercuts/refresh") && /11:59/.test(box().textContent) && btn().disabled && R.getElementById("st-dno_postcode").value === "typed", "pressed: the new time, the button waiting, the form as it was");
view({}); el._pcPatch(); answer = new Error("less than a minute ago");
btn().click(); await sleep(30);
check(R.getElementById("dno-msg").textContent === "less than a minute ago" && !btn().disabled, "refused: the reason, and the button back");
el._render(); check(R.getElementById("st-dno_postcode").value === "typed", "Refresh in Settings, then the page drawn once more: what is typed is still there");
const same = btn(); el._pcPatch(); check(btn() === same, "nothing changed: not drawn again");
// the author's phone app (#889)
view({}); show("powercuts");
check([...R.querySelectorAll("#pc-naepower a")].map((a) => a.href).join() === "https://play.google.com/store/apps/details?id=net.galcomp.naepower,https://apps.apple.com/gb/app/nae-power/id6445875355"
  && /NaePower/.test(R.getElementById("pc-naepower").textContent), "the NaePower app, with its links to both stores");
// the same button on the tab (#888)
view({}); show("powercuts");
check(btn() && !btn().disabled, "the tab has Refresh too");
answer = new Error("less than a minute ago"); btn().click(); check(btn().disabled, "pressed: it waits"); await sleep(30);
check(R.getElementById("dno-msg").textContent === "less than a minute ago" && !btn().disabled, "refused on the tab: the reason, and the button back");
answer = { ...base, status: "clear", cuts: [], received: "2026-12-26T12:34:00+00:00", manual_from: at(60) }; btn().click(); await sleep(30);
check(/No power cuts are listed/.test(text()) && /12:34/.test(text()) && btn().disabled && !R.getElementById("dno-msg").textContent, "read: the new list on the tab, the button waiting its minute");
el.remove();
console.log(failures ? `${failures} FAILED` : "all ok"); process.exit(failures ? 1 : 0);
