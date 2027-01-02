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
globalThis.window = w;      // (where the panel listens for the end of a press)
await import(`${PANEL}?v=pc`); await customElements.get("homepower-panel").ready;
const clone = (x) => JSON.parse(JSON.stringify(x)), sleep = (ms) => new Promise((r) => setTimeout(r, ms));
payload.get.live.powercuts = null; Object.assign(payload.get.settings, { dno: "", dno_postcode: "", dno_all: false });      // off to begin with
let failures = 0, answer = null, map = null;
const sent = [];
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
el.hass = { states: {}, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => {
    sent.push(m.type);
    if (m.type === "homepower/get") return clone(payload.get);
    if (m.type === "homepower/powercuts/refresh") { if (answer instanceof Error) throw answer; return clone(answer); }
    if (m.type === "homepower/powercuts/map") { if (map instanceof Error) throw map; return clone(map); }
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
// the map (#1430)
const q = (s) => R.querySelectorAll(`#pc-map ${s}`), press = (e) => { e.dispatchEvent(new w.MouseEvent("click", { bubbles: true, composed: true })); }, act = (a, k) => R.querySelector(`#pc-map [data-act="powercuts-${a}"]${k ? `[data-k="${k}"]` : ""}`);
const asks = () => sent.filter((t) => t === "homepower/powercuts/map").length, open = async (o) => { view(o); show("powercuts"); await sleep(20); };
const mc = (ref, at, x) => ({ ...cut, ref, at, areas: ["EH14"], sectors: ["EH14 2"], rough: false, listed: false, ...x });
const box4 = [0, 0, 4, 0, 4, 4, 0, 4], hole = [1, 1, 2, 1, 2, 2, 1, 2];
await open({ received: null }); check(!R.getElementById("pc-map"), "no list yet: no map");
map = new Error("no <b>map");
await open({ received: "2026-12-26T13:00:00+00:00" });
check(/no <b>map/.test(R.getElementById("pc-map").textContent) && !q("svg").length, "the map cannot be had: why, as written");
const tries = asks(); show("powercuts"); await sleep(20); check(asks() === tries, "and not asked for again at once");
el._pcFailed = 0;
map = { home: true, reach: 300, outline: { coast: [[-50, 0, 50, 5]], borders: [[-20, -20, 20, -20]], places: [["Ham<b>let", 3, 3, 1], ["Faraway", 900, 900, 1]] }, shapes: { "EH14 2": [box4, hole], "G1 1": [[-60, 0, -62, 0, -62, 3]] },
  cuts: [mc("M1", [2, 1], { listed: true }), mc("F<2>", [-61, 1], { where: evil, sectors: ["G1 1"], rough: true }), mc("P3", [5, 5], { planned: true, sectors: ["EH14 2", "XX1 1"] }), mc("L4", null, { sectors: [] })] };
show("powercuts"); check(/Loading the map/.test(text()) || /no <b>map/.test(text()), "while it is fetched"); await sleep(20);
check(q(".pcpin").length === 1 && q(".mhome").length === 1 && q("#pc-areas path").length === 1 && !/no <b>map/.test(text()), "only what the tab shows to begin with: its pin, its area, and the home");
check((q("#pc-areas path")[0].getAttribute("d").match(/Z/g) || []).length === 2 && q("#pc-areas")[0].getAttribute("fill-rule") === "evenodd", "an area with its hole");
check([...q(".mtowns text")].map((t) => t.textContent).join() === "Ham<b>let", "towns on the map, escaped; those off it not");
const n0 = asks(); el._render(); await sleep(20); check(asks() === n0, "the same list: not asked for again");
check(act("everyone").textContent === "Show all of the operator's cuts (4)" && act("everyone").getAttribute("aria-pressed") === "false" && !/without a place/.test(text()), "the button for all of the operator's");
press(act("everyone"));
check(q(".pcpin").length === 3 && /without a place that can be shown on the map: 1/.test(text()) && /gives postcodes and no place/.test(text()) && act("everyone").textContent === "Show only those for this page (1)", "all of them: three pins, one cut without a place");
check(q("#pc-areas path").length === 2 && !R.querySelector("i.evil") && [...q(".pcpin")].some((p) => p.getAttribute("aria-label").includes("F<2>")), "areas of faults and of planned work; the operator's words escaped");
check([...q(".pcpin")].map((p) => p.dataset.i).join() === "2,0,1" && q(".pcpin rect").length === 1 && q(".pcpin circle").length === 2, "faults on top of planned work, and another mark");
const pin = (i) => R.querySelector(`#pc-map .pcpin[data-i="${i}"]`);
press(pin(1));
check(q("[data-cut]").length === 1 && q("[data-cut]")[0].dataset.cut === "F<2>" && pin(1).getAttribute("aria-pressed") === "true" && [...q(".pcpin")].pop() === pin(1) && q("#pc-areas path").length === 3, "a pin chosen: its cut below, on top, its area stronger");
pin(0).dispatchEvent(new w.KeyboardEvent("keydown", { key: "Enter", bubbles: true, composed: true }));
check(q("[data-cut]")[0].dataset.cut === "M1", "with the keyboard too");
press(pin(1));
const V = () => el._pcView(), fit = V(), same2 = (a, b) => ["cx", "cy", "R"].every((k) => Math.abs(a[k] - b[k]) < 1e-6);
const spot = (i) => /translate\(([-\d.]+) ([-\d.]+)\)/.exec(pin(i).getAttribute("transform")).slice(1).map(Number), s0 = spot(1);
press(act("zoom", "in")); check(V().R === fit.R / 2 && Math.hypot(spot(1)[0] - s0[0], spot(1)[1] - s0[1]) < 0.5, "nearer with the button: the one chosen stays where it is");
for (let i = 0; i < 9; i++) if (!act("zoom", "in").disabled) press(act("zoom", "in"));
check(act("zoom", "in").disabled && V().R === 1.5 && pin(1) && q(".pcpin").length === 1 && !q(".mhome").length, "as near as it goes");
press(act("zoom", "fit")); check(same2(V(), fit) && !act("zoom", "in").disabled, "all of it again");
for (let i = 0; i < 9; i++) if (!act("zoom", "out").disabled) press(act("zoom", "out"));
check(act("zoom", "out").disabled && Math.abs(V().R - fit.R * 2) < 1e-6 || V().R === 60, "further out, to an end");
press(act("zoom", "fit"));
// moved by hand (#1431)
const svg = () => R.getElementById("pc-svg"), ev = (type, x, y, o) => { const e = new w.MouseEvent(type, { bubbles: true, composed: true, cancelable: true, clientX: x, clientY: y, ...o }); for (const [k, v] of Object.entries({ pointerId: 1, deltaY: 0, deltaMode: 0, ...o })) if (!(k in e)) Object.defineProperty(e, k, { value: v }); return e; };
const send = (type, x, y, o, to = svg()) => { const e = ev(type, x, y, o); to.dispatchEvent(e); return e; };
const k = fit.R / 300, held = svg();
send("pointerdown", 100, 100); send("pointermove", 103, 102); check(same2(V(), fit), "a press that trembles moves nothing");
send("pointermove", 160, 130);
check(Math.abs(V().cx - (fit.cx - 60 * k)) < 1e-6 && Math.abs(V().cy - (fit.cy + 30 * k)) < 1e-6 && V().R === fit.R && svg() === held, "dragged: the map goes with the hand, drawn in place");
el._lastHtml = null; el._render(); check(svg() === held, "a reading that comes meanwhile does not take it out of the hand");
send("pointerup", 160, 130); await sleep(90); check(svg() !== held && act("zoom", "fit"), "let go: the page is drawn"); const moved = V();
send("pointermove", 300, 300); check(same2(V(), moved), "no button down: nothing moves");
send("pointerdown", 10, 10, { button: 2 }); send("pointermove", 90, 90); check(same2(V(), moved), "nor with the right button");
press(act("zoom", "fit"));
const spotAt = (x, y) => [V().cx + (x - 300) * V().R / 300, V().cy - (y - 300) * V().R / 300], near2 = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]) < 1e-6;
let under = spotAt(450, 200); const roll = send("wheel", 450, 200, { deltaY: -250 });
check(roll.defaultPrevented && Math.abs(V().R - fit.R / 2) < 1e-6 && near2(spotAt(450, 200), under), "the wheel: nearer, on what is under the pointer, and the page does not scroll");
send("wheel", 450, 200, { deltaY: 7.6, deltaMode: 1 }); check(Math.abs(V().R - fit.R) / fit.R < 0.01, "and back, with a wheel that counts lines"); await sleep(280);
check(!act("zoom", "in").disabled, "the buttons follow"); press(act("zoom", "fit"));
under = spotAt(300, 300);
send("pointerdown", 250, 300); send("pointerdown", 350, 300, { pointerId: 2 }); send("pointerdown", 9, 9, { pointerId: 3 }); send("pointermove", 200, 300); send("pointermove", 400, 300, { pointerId: 2 });
check(Math.abs(V().R - fit.R / 2) < 1e-6 && near2(spotAt(300, 300), under), "two fingers apart: nearer, on what is between them");
const two = V(); send("pointerup", 200, 300); send("pointermove", 430, 300, { pointerId: 2 });
check(V().R === two.R && Math.abs(V().cx - (two.cx - 30 * two.R / 300)) < 1e-6, "one lifted: the other goes on moving it"); send("pointercancel", 430, 300, { pointerId: 2 }); await sleep(90);
press(act("zoom", "fit")); under = spotAt(200, 100); send("dblclick", 200, 100); check(Math.abs(V().R - fit.R / 2) < 1e-6 && near2(spotAt(200, 100), under), "a double click: nearer, there");
press(act("zoom", "fit")); send("dblclick", 200, 100, {}, pin(1)); check(same2(V(), fit), "not on a pin");
const type = (key, o) => svg().dispatchEvent(new w.KeyboardEvent("keydown", { key, bubbles: true, composed: true, cancelable: true, ...o }));
svg().focus(); type("ArrowRight"); check(V().cx > fit.cx && V().cy === fit.cy && R.activeElement === svg(), "arrows move it, and the keyboard stays on it"); type("ArrowLeft"); type("ArrowUp"); check(V().cy > fit.cy, "up too"); type("ArrowDown");
type("+"); check(Math.abs(V().R - fit.R / 2) < 1e-6, "+ and - zoom"); type("-"); type("x"); type("+", { ctrlKey: true }); check(same2(V(), fit), "other keys do nothing (Ctrl and + is the browser's)");
for (let i = 0; i < 60; i++) type("ArrowRight"); check(Math.abs(V().cx + V().R - 300) < 1e-6, "it goes no further than there is a coast to draw");
press(act("zoom", "in")); check(pin(1) && Math.abs(spot(1)[0] - 300) < 0.5, "the one chosen is out of sight: the button goes to it");
send("pointerdown", 100, 100, {}, pin(1)); press(pin(1)); check(!q("[data-cut]").length, "a press on a pin still chooses, or puts away"); press(pin(1)); send("pointerup", 100, 100); await sleep(90);
send("pointerdown", 200, 300); send("pointerdown", 400, 300, { pointerId: 2 }); send("pointermove", 190, 300); send("pointerup", 190, 300); await sleep(90); const mid2 = svg();
el._lastHtml = null; el._render(); check(svg() === mid2, "one finger still on it: a reading does not end the move"); send("pointerup", 400, 300, { pointerId: 2 }); await sleep(10); el._lastHtml = null; el._render(); check(svg() !== mid2, "both up: drawn again");
const kept = V(); await open({ received: "2026-12-26T13:30:00+00:00" }); check(same2(V(), kept), "another list: the map stays where it was moved to");
press(act("zoom", "fit")); map.cuts.reverse(); await open({ received: "2026-12-26T14:00:00+00:00" });
check(asks() > n0 && q("[data-cut]")[0].dataset.cut === "F<2>", "another list: asked for, and the one chosen still is");
press(pin(2)); check(!q("[data-cut]").length, "chosen again: put away");
press(pin(2)); map.cuts = map.cuts.filter((c) => c.ref !== "F<2>"); await open({ received: "2026-12-26T14:30:00+00:00" }); check(!q("[data-cut]").length && q("svg").length === 1, "the one chosen is over: none is");
press(act("everyone")); map = { ...map, home: false, cuts: [] }; await open({ received: "2026-12-26T15:00:00+00:00" });
check(!act("everyone") && !q(".pcpin").length && !q(".mhome").length && /There are no cuts to show/.test(text()) && q("svg").length === 1, "an empty list: said, with no button for more");
map = { ...map, cuts: [mc("A", [1, 1]), mc("B", [3, 3])] }; await open({ received: "2026-12-26T16:00:00+00:00" });
check(/There are no cuts to show/.test(text()) && q("svg").length === 1 && act("everyone"), "none for this page, and no home: still a map");
press(act("everyone")); check(q(".pcpin").length === 2 && !/There are no cuts/.test(text()), "and all of them when asked for");
// another operator: the old one's map goes at once, also when the new one cannot be had
map = new Error("no map"); await open({ dno: "NPG", received: "2026-12-26T17:00:00+00:00" }); check(!q("svg").length && /no map/.test(text()) && !el._pcAt, "another operator: not the old one's cuts"); el._pcFailed = 0;
// one chosen that is no longer for this page is put away
map = { home: true, reach: 300, outline: { coast: [], borders: [], places: [] }, shapes: {}, cuts: [mc("Z", [1, 1], { listed: true }), mc("Y", [2, 2])] }; await open({ dno: "NPG", received: "2026-12-26T17:30:00+00:00" }); if (el._pcEvery) press(act("everyone"));
press(pin(0)); check(q("[data-cut]").length === 1, "chosen"); map.cuts[0].listed = false; await open({ dno: "NPG", received: "2026-12-26T18:00:00+00:00" }); check(!q("[data-cut]").length && !q(".pcpin").length, "no longer on this page: nor its details");
const paint = el._pcPaint; let paints = 0; el._pcPaint = function () { paints++; return paint.call(this); }; for (let i = 0; i < 3; i++) { el._lastHtml = null; el._render(); } check(!paints, "the same view of the same list is not worked out again"); delete el._pcPaint;
// the contents go while the hand is on the map (another operator saved): nothing moves, nothing throws
const gone = el._pcMap, errs = []; w.addEventListener("error", (e) => { errs.push(e.message); e.preventDefault(); });
const on = svg(), s9 = (t, x, o) => send(t, x, x, o, on);
s9("pointerdown", 100); el._pcMap = null; s9("pointermove", 200); s9("wheel", 100, { deltaY: 90 }); s9("dblclick", 100); on.dispatchEvent(new w.KeyboardEvent("keydown", { key: "+" })); s9("pointerup", 200);
el._pcMap = gone; s9("wheel", 100, { deltaY: 90 }); el._pcMap = null; await sleep(280); s9("pointerdown", 9); el._pcMap = gone; s9("pointermove", 90); check(!errs.length, "the map's contents gone in the middle of a move: " + errs.join()); await sleep(80);
// a long line with both ends outside is drawn where it crosses, and only there
const way = el._mapPath([-900, 0, -500, 0, 500, 1, 900, 0, 900, 900, 0.1, 0.1], el._mapView({ cx: 0, cy: 0, R: 10 })); check((way.match(/M/g) || []).length === 2 && (way.match(/L/g) || []).length === 2, "only the parts of a coast that are on the map: " + way);
el.remove();
console.log(failures ? `${failures} FAILED` : "all ok"); process.exit(failures ? 1 : 0);
