// The Sockets tab (list, figures, add / edit / remove form) and the sockets on the Flow chart (branches out of the house,
// groups, "Unallocated", a socket feeding a battery kept off, sockets on a battery's backup sockets drawn from that battery,
// "too much" note). Nothing changes on the Flow chart with no sockets.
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
await import(`${PANEL}?v=s`); await customElements.get("homepower-panel").ready;
const el = document.createElement("homepower-panel"); document.body.appendChild(el);
const clone = (x) => JSON.parse(JSON.stringify(x));
const sent = [];
const states = { "sensor.kettle_plug_power": { state: "-1500", attributes: { unit_of_measurement: "W", friendly_name: "Kettle plug power" } } };
el.hass = { states, language: "en", connection: { subscribeMessage: () => Promise.resolve(() => {}) },
  callWS: async (m) => { sent.push(m); return m.type === "homepower/get" ? clone(payload.get) : m.type === "homepower/diagnostics" ? clone(payload.diag)
    : m.type === "homepower/socket/candidates" ? { sensors: [{ entity: "sensor.kettle_plug_power", name: "Kettle plug power", unit: "W", power: true, plug: true }] } : {}; } };
await new Promise((r) => setTimeout(r, 200));
globalThis.confirm = w.confirm = () => true;

let failures = 0;
const check = (ok, what) => { console.log(ok ? "ok  " : "FAIL", what); if (!ok) failures++; };
const text = () => el.shadowRoot.textContent;

// no sockets: an empty tab that says what a socket is, and a Flow chart without a sockets row
el.data = { ...clone(payload.get), sockets: [] }; el.live = { ...clone(el.live || payload.get.live), sockets: {}, socket_flow: null };
el.tab = "sockets"; el._render();
check(/No sockets yet/.test(text()) && !!el.shadowRoot.querySelector('[data-act="add-socket"]'), "empty tab explains sockets and offers Add");
check([...el.shadowRoot.querySelectorAll("[data-tab]")].some((t) => t.dataset.tab === "sockets"), "a Sockets tab");
el.tab = "flow"; el._lastHtml = null; el._render();
check(!el.shadowRoot.querySelector('[id^="fn-sock-"]'), "no sockets: the Flow chart has no sockets row");

// with sockets
const socks = [
  { socket_id: "kettle", name: "Kettle", entity: "sensor.kettle_plug_power", invert: true, group: "Kitchen", icon: "", feeds_battery: false },
  { socket_id: "toaster", name: "Toaster", entity: "sensor.toaster_power", invert: false, group: "Kitchen", icon: "", feeds_battery: false },
  { socket_id: "tv", name: "TV <b>", entity: "sensor.tv_power", invert: false, group: "", icon: "mdi:television", feeds_battery: false },
  { socket_id: "ebike", name: "E-bike", entity: "sensor.ebike_power", invert: false, group: "", icon: "", feeds_battery: true }];
const slots = Array(48).fill(0); slots[14] = 0.4;
el.data = { ...clone(payload.get), sockets: socks };
el.live = { ...el.live, currency: "£", house_w: 3200, sockets: {
  kettle: { w: 1500, online: true, stale: false, age_s: 3, today_kwh: 0.6, today_cost: 0.18, cost_part: 1, share: 0.05, slots, days: [{ day: "2026-11-30", kwh: 1.2 }, { day: "2026-12-01", kwh: 0.6 }] },
  toaster: { w: null, online: false, stale: false, error: "the sensor has no reading (unavailable)", today_kwh: 0, slots: Array(48).fill(0), days: [] },
  tv: { w: 120, online: true, stale: true, age_s: 1800, today_kwh: 0.3, slots: Array(48).fill(0), days: [] },
  ebike: { w: 300, online: true, today_kwh: 1, slots: Array(48).fill(0), days: [] } },
  socket_flow: { branches: [{ key: "s:kettle", name: "Kettle", w: 1500, ids: ["kettle"] }, { key: "s:toaster", name: "Toaster", w: null, ids: ["toaster"] },
    { key: "s:tv", name: "TV <b>", w: null, ids: ["tv"] }],
    measured_w: 1500, other_w: 1700, over: false } };
el.tab = "sockets"; el._render();
const t = text();
check(/Kettle/.test(t) && /1\.50 kW/.test(t) && /0\.60 kWh/.test(t) && /5% of the house today/.test(t) && /£0\.18/.test(t), "a socket's power, energy, share and cost today");
check(/No reading: the sensor has no reading/.test(t), "a socket with no reading says so");
check(/No update for 30 min/.test(t), "an old reading says how old, and that it is not counted");
check(/Feeds a battery/.test(t) && /Reversed/.test(t) && /Kitchen/.test(t), "group, Reversed and Feeds a battery shown");
check(/Unallocated/.test(t) && /1\.70 kW/.test(t), "the sockets' total and the unallocated rest");
check(!el.shadowRoot.innerHTML.includes("TV <b>") && el.shadowRoot.innerHTML.includes("TV &lt;b&gt;"), "names are escaped");
// a live update redraws the Sockets tab (its figures follow the readings, as the Overview's do)
el.live = { ...el.live, sockets: { ...el.live.sockets, kettle: { ...el.live.sockets.kettle, w: 1234 } } };
el._lastRender = 0; el._tick(true);
check(/1\.23 kW/.test(text()), "a live update shows the new figure on the Sockets tab");
check(el.shadowRoot.querySelectorAll('svg[aria-label="Today by half hour"]').length === 1, "a bar chart for a socket that has used energy");
check(el.shadowRoot.querySelector('svg[aria-label="The last 2 days"]') && /2 days/.test(text()), "its days: how many");
el.live = { ...el.live, sockets: { ...el.live.sockets, kettle: { ...el.live.sockets.kettle, days: [{ day: "2026-12-01", kwh: 0.6 }] } } };
el._lastHtml = null; el._render();
check(el.shadowRoot.querySelector('svg[aria-label="The last day"]') && /1 day/.test(text()) && !/1 days/.test(text()), "one day: '1 day', not '1 days'");

// the Flow chart: each socket by its name (its location under it), then Unallocated; the e-bike's charger is not a branch
el.tab = "flow"; el._lastHtml = null; el._render(); el._flowPatch();
const nodes = [...el.shadowRoot.querySelectorAll('[id^="fn-sock-"]')].map((n) => n.querySelector(".fs").textContent);
check(JSON.stringify(nodes) === JSON.stringify(["Kettle", "Toaster", "TV <b>", "Unallocated"]), `branches out of the house, by name: ${JSON.stringify(nodes)}`);
const kit = el.shadowRoot.querySelector('[id^="fn-sock-s_3a_kettle"]');
check(kit && kit.querySelector(".fv").textContent === "1.50 kW" && kit.querySelector(".fp").textContent === "Kitchen" && /Kettle \(Kitchen\)/.test(kit.title),
  "a socket's own figure, its location under its name");
check(!el.shadowRoot.querySelector('[id^="fn-sock-s_3a_tv"] .fp'), "no location: nothing under the name");
// sockets in the same location sit side by side, wherever they were added
el.data = { ...el.data, sockets: [socks[0], socks[2], { ...socks[1], group: "kitchen" }, socks[3]] }; el._lastHtml = null; el._render();
check(JSON.stringify([...el.shadowRoot.querySelectorAll('[id^="fn-sock-"]')].map((n) => n.querySelector(".fs").textContent)) === JSON.stringify(["Kettle", "Toaster", "TV <b>", "Unallocated"]),
  "the same location (any case) side by side");
el.data = { ...el.data, sockets: socks }; el._lastHtml = null; el._render(); el._flowPatch();
check(el.shadowRoot.querySelector('[id^="fn-sock-s_3a_tv"]').classList.contains("off"), "a branch with no reading now is shown as off");
check(el.shadowRoot.querySelector("#fn-sock-other .fv").textContent === "1.70 kW", "Unallocated: the house's use the sockets do not measure");
check(!!el.shadowRoot.querySelector('.fdots[data-k="sock:s:kettle"].on'), "dots move out of the house to the kettle");
check(/Sockets\s*1\.50 kW/.test(el.shadowRoot.getElementById("fsum").textContent), "the summary gives the sockets' total");
el.live = { ...el.live, socket_flow: { ...el.live.socket_flow, over: true } }; el._flowPatch();
check(/add up to more than the house is using/.test(el.shadowRoot.getElementById("fsum").textContent), "sockets adding up to more than the house: a note");
const box = el.shadowRoot.querySelector(".flow");
const H = +/aspect-ratio:\s*\d+\s*\/\s*(\d+)/.exec(box.getAttribute("style"))[1];
check(H > 410, "the chart grows to make room for the sockets row");

// many sockets: past 8 branches the rest share one circle ("3 more", their sum), so the circles stay readable
const many = Array.from({ length: 10 }, (_, i) => ({ socket_id: `m${i}`, name: `M${i}`, entity: `sensor.m${i}`, invert: false, group: "", icon: "", feeds_battery: false }));
el.data = { ...el.data, sockets: many };
el.live = { ...el.live, socket_flow: { branches: many.map((m, i) => ({ key: `s:${m.socket_id}`, name: m.name, w: i === 9 ? null : 100 * i, ids: [m.socket_id] })), measured_w: 3600, other_w: 0, over: false } };
el.tab = "flow"; el._lastHtml = null; el._render(); el._flowPatch();
const mn = [...el.shadowRoot.querySelectorAll('[id^="fn-sock-"]')].map((n) => [n.querySelector(".fs").textContent, n.querySelector(".fv").textContent]);
check(mn.length === 9 && mn[7][0] === "3 more" && mn[7][1] === "1.50 kW" && mn[8][0] === "Unallocated", `many sockets fold into "3 more" with their sum: ${JSON.stringify(mn)}`);
el.data = { ...el.data, sockets: socks };

// sockets on a battery's backup sockets: a row below the batteries, each joined to its battery; one on a battery no longer in
// HomePower is drawn from the house (as the backend counts it); Unallocated is there whenever any socket is
const bid = payload.get.devices[0].device_id, bname = payload.get.devices[0].name;
const onBat = [
  { socket_id: "fridge", name: "Fridge", entity: "sensor.fridge", invert: false, group: "", icon: "", feeds_battery: false, parent: bid },
  { socket_id: "freezer", name: "Freezer", entity: "sensor.freezer", invert: false, group: "Cold", icon: "", feeds_battery: false, parent: bid },
  { socket_id: "chest", name: "Chest", entity: "sensor.chest", invert: false, group: "cold", icon: "", feeds_battery: false, parent: bid },
  { socket_id: "lamp", name: "Lamp", entity: "sensor.lamp", invert: false, group: "", icon: "", feeds_battery: false, parent: "gone" }];
el.data = { ...el.data, sockets: onBat };
el.live = { ...el.live, socket_flow: { branches: [{ key: `b:${bid}:s:fridge`, w: 110, parent: bid }, { key: `b:${bid}:s:freezer`, w: 40, parent: bid }, { key: `b:${bid}:s:chest`, w: 30, parent: bid }, { key: "s:lamp", w: 15, parent: "" }],
  measured_w: 195, other_w: 3010, over: false } };
el.tab = "flow"; el._lastHtml = null; el._render(); el._flowPatch();
const top = (n) => parseFloat(/top:\s*([\d.]+)%/.exec(n.getAttribute("style"))[1]);
const batNode = el.shadowRoot.querySelector('[id^="fn-bat-"]');
const kidNodes = [...el.shadowRoot.querySelectorAll('[id^="fn-sock-b_"]')];
check(JSON.stringify(kidNodes.map((n) => n.querySelector(".fs").textContent)) === JSON.stringify(["Fridge", "Freezer", "Chest"]), `on the battery's sockets: ${JSON.stringify(kidNodes.map((n) => n.querySelector(".fs").textContent))}`);
check(kidNodes.every((n) => top(n) > top(batNode)), "drawn below the battery");
check(kidNodes[1].querySelector(".fv").textContent === "40 W" && kidNodes[0].querySelector(".fv").textContent === "110 W" && kidNodes[1].querySelector(".fp").textContent === "Cold", "their figures and locations");
// the line starts at the battery (below the house) and runs down to the socket, so + moves the dots from the battery
const fd = el.shadowRoot.querySelector(`.fdots[data-k="sock:b:${bid}:s:fridge"]`), ys = (fd.getAttribute("d").match(/-?[\d.]+/g) || []).map(Number);
check(fd.classList.contains("on") && ys[1] < ys[ys.length - 1] && el._flowSpeed[`sock:b:${bid}:s:fridge`] > 0, "dots move from the battery down to the fridge");
// the battery's line into the house: its power less what its backup port gives the sockets on it (not counted twice)
el.live = { ...el.live, devices: { ...el.live.devices, [bid]: { ...(el.live.devices || {})[bid], online: true, waiting: false, power_w: -1000, pv_w: 0, ac_w: null } } };
el._flowPatch();
const batLbl = el.shadowRoot.querySelector(`.flbl[data-k="bat:${bid}"]`);
check(batLbl && batLbl.textContent === "820 W", `battery into the house: 1000 W less 180 W on its backup port (${batLbl && batLbl.textContent})`);
check(/Batteries\s*820 W/.test(el.shadowRoot.getElementById("fsum").textContent), "and in the power-in summary");
// the fridge's sensor unavailable: its power, worked out by the backend, is still its own, marked as estimated (#556)
el.live = { ...el.live, socket_flow: { ...el.live.socket_flow, branches: el.live.socket_flow.branches.map((b) => b.key.endsWith("fridge") ? { ...b, est: true } : b) } };
el._flowPatch();
check(kidNodes[0].querySelector(".fv").textContent === "~110 W" && /110 W · estimated from/.test(kidNodes[0].title) && !/estimated/.test(kidNodes[1].title) && batLbl.textContent === "820 W", "an estimated socket: ~110 W, said so, and not going into the house");
const topNames = [...el.shadowRoot.querySelectorAll('[id^="fn-sock-"]')].filter((n) => !n.id.startsWith("fn-sock-b_")).map((n) => n.querySelector(".fs").textContent);
check(JSON.stringify(topNames) === JSON.stringify(["Lamp", "Unallocated"]), `a removed battery's socket hangs off the house: ${JSON.stringify(topNames)}`);
check(el.shadowRoot.querySelector("#fn-sock-other .fv").textContent === "3.01 kW", "Unallocated: the house less every socket");
const H2 = +/aspect-ratio:\s*\d+\s*\/\s*(\d+)/.exec(el.shadowRoot.querySelector(".flow").getAttribute("style"))[1];
check(H2 > H, `the chart grows again for the row below the batteries (${H2} > ${H})`);
// a battery whose backup sockets power the house: the sockets on them are drawn from the house, as house sockets
el.data = { ...el.data, devices: el.data.devices.map((d) => d.device_id === bid ? { ...d, backup_powers_house: true } : d) };
el._lastHtml = null; el._render();
check(!el.shadowRoot.querySelector('[id^="fn-sock-b_"]') && !!el.shadowRoot.querySelector('[id^="fn-sock-s_3a_fridge"]'), "backup sockets that power the house: drawn from the house");
el.data = { ...el.data, devices: el.data.devices.map((d) => d.device_id === bid ? { ...d, backup_powers_house: false } : d) };
// many on one battery: past 3 they share one circle under it
el.data = { ...el.data, sockets: Array.from({ length: 5 }, (_, i) => ({ socket_id: `k${i}`, name: `K${i}`, entity: `sensor.k${i}`, group: "", icon: "", feeds_battery: false, parent: bid })) };
el.live = { ...el.live, socket_flow: { branches: Array.from({ length: 5 }, (_, i) => ({ key: `b:${bid}:s:k${i}`, w: 10 * (i + 1), parent: bid })), measured_w: 150, other_w: 0, over: false } };
el._lastHtml = null; el._render(); el._flowPatch();
const kn = [...el.shadowRoot.querySelectorAll('[id^="fn-sock-b_"]')].map((n) => [n.querySelector(".fs").textContent, n.querySelector(".fv").textContent]);
check(JSON.stringify(kn) === JSON.stringify([["K0", "10 W"], ["K1", "20 W"], ["3 more", "120 W"]]), `many on one battery fold: ${JSON.stringify(kn)}`);
// only a socket that feeds a battery: no branch, but Unallocated (the whole house) is there
el.data = { ...el.data, sockets: [socks[3]] };
el.live = { ...el.live, socket_flow: { branches: [], measured_w: 0, other_w: 3200, over: false } };
el._lastHtml = null; el._render(); el._flowPatch();
check(JSON.stringify([...el.shadowRoot.querySelectorAll('[id^="fn-sock-"]')].map((n) => n.querySelector(".fs").textContent)) === JSON.stringify(["Unallocated"]),
  "any socket at all: Unallocated is shown");
// the Sockets tab says which battery one is run from
el.data = { ...el.data, sockets: onBat }; el.tab = "sockets"; el._render();
check(text().includes(`From ${bname}`) && (text().match(/From /g) || []).length === 3, "the card says which battery's sockets it is on (not for a removed battery)");
el.data = { ...el.data, sockets: socks };

// add: the form lists the sensors offered, shows what the sensor reads, warns when it reads below 0, and sends the socket
el.tab = "sockets"; el._render();
el.shadowRoot.querySelector('[data-act="add-socket"]').click(); await new Promise((r) => setTimeout(r, 50));
const R = el.shadowRoot;
check(!!R.querySelector('#sk-ents option[value="sensor.kettle_plug_power"]'), "the sensors offered are listed");
R.getElementById("sk-ent").value = "sensor.kettle_plug_power"; R.getElementById("sk-ent").dispatchEvent(new w.Event("input", { bubbles: true }));
check(/Reads -1500 W now/.test(R.getElementById("sk-now").textContent) && /tick Reverse/.test(R.getElementById("sk-now").textContent), "what it reads now, and Reverse suggested for a negative one");
check(R.getElementById("sk-name").value === "Kettle plug", "the name is filled from the sensor's");
R.getElementById("sk-inv").checked = true; R.getElementById("sk-inv").dispatchEvent(new w.Event("change", { bubbles: true }));
check(!/tick Reverse/.test(R.getElementById("sk-now").textContent), "the warning goes once Reverse is ticked");
// a kW plug reading -0.5 kW is -500 W: warned about too (the number alone is above -15)
states["sensor.heater_power"] = { state: "-0.5", attributes: { unit_of_measurement: "kW" } };
R.getElementById("sk-inv").checked = false; R.getElementById("sk-ent").value = "sensor.heater_power"; R.getElementById("sk-ent").dispatchEvent(new w.Event("input", { bubbles: true }));
check(/tick Reverse/.test(R.getElementById("sk-now").textContent), "a kW sensor below 0 is warned about");
states["sensor.dryer_energy"] = { state: "12.5", attributes: { unit_of_measurement: "kWh" } };
R.getElementById("sk-ent").value = "sensor.dryer_energy"; R.getElementById("sk-ent").dispatchEvent(new w.Event("input", { bubbles: true }));
check(/Reads 12\.5 kWh now\. An energy counter: its power is worked out as it rises/.test(R.getElementById("sk-now").textContent), "an energy counter: said how its power is found");
states["sensor.dryer_energy"].attributes.unit_of_measurement = "MJ"; el._socketNow();
check(/An energy counter/.test(R.getElementById("sk-now").textContent), "one shown in MJ too");
states["sensor.dryer_energy"].attributes.unit_of_measurement = "kWh"; el._socketNow();
R.getElementById("sk-ent").value = "sensor.kettle_plug_power"; R.getElementById("sk-inv").checked = true; R.getElementById("sk-ent").dispatchEvent(new w.Event("input", { bubbles: true }));
check([...R.querySelectorAll("#sk-par option")].map((o) => o.value).join(",") === ["", ...payload.get.devices.map((d) => d.device_id)].join(","), "powered from: the house or each battery");
R.getElementById("sk-name").value = "New kettle"; R.getElementById("sk-group").value = "Kitchen"; R.getElementById("sk-bat").checked = true;
R.getElementById("sk-par").value = bid;
R.querySelector('[data-act="save-socket"]').click(); await new Promise((r) => setTimeout(r, 80));
const save = sent.filter((m) => m.type === "homepower/socket/save").pop();
check(save && save.new === true && save.socket.socket_id === "new_kettle" && save.socket.entity === "sensor.kettle_plug_power" && save.socket.invert === true
  && save.socket.group === "Kitchen" && save.socket.feeds_battery === true && save.socket.parent === bid, `save sends the socket: ${JSON.stringify(save && save.socket)}`);
// a name already used, and no sensor: said in the form, nothing sent
el.data = { ...el.data, sockets: socks }; el.tab = "sockets"; el._render();
el.shadowRoot.querySelector('[data-act="add-socket"]').click(); await new Promise((r) => setTimeout(r, 50));
const n0 = sent.length;
R.getElementById("sk-name").value = "Kettle"; R.querySelector('[data-act="save-socket"]').click(); await new Promise((r) => setTimeout(r, 30));
check(/Pick the sensor/.test(R.getElementById("m-err").textContent), "no sensor: said in the form");
R.getElementById("sk-ent").value = "sensor.x"; R.querySelector('[data-act="save-socket"]').click(); await new Promise((r) => setTimeout(r, 30));
check(/already exists/.test(R.getElementById("m-err").textContent) && !sent.slice(n0).some((m) => m.type === "homepower/socket/save"), "a name already used: said, nothing sent");
el._closeModal();
// edit keeps its id; remove sends it
el.tab = "sockets"; el._render();
el.shadowRoot.querySelector('[data-act="edit-socket"][data-id="tv"]').click(); await new Promise((r) => setTimeout(r, 50));
check(R.getElementById("sk-icon").value === "mdi:television" && R.getElementById("sk-name").value === "TV <b>" && R.getElementById("sk-par").value === "", "edit opens with its settings");
R.getElementById("sk-name").value = "Television"; R.querySelector('[data-act="save-socket"]').click(); await new Promise((r) => setTimeout(r, 80));
const ed = sent.filter((m) => m.type === "homepower/socket/save").pop();
check(ed.new === false && ed.socket.socket_id === "tv" && ed.socket.name === "Television", "a rename keeps the socket's id");
el.data = { ...el.data, sockets: socks }; el.tab = "sockets"; el._render();
el.shadowRoot.querySelector('[data-act="edit-socket"][data-id="tv"]').click(); await new Promise((r) => setTimeout(r, 50));
R.querySelector('[data-act="del-socket"]').click(); await new Promise((r) => setTimeout(r, 80));
check(sent.some((m) => m.type === "homepower/socket/delete" && m.socket_id === "tv"), "Remove sends the socket's id");
// a smart meter's circuits: listed with the sockets, from their meter, edited there; on the Flow chart as sockets are
el._closeModal && el._closeModal();
const circ = { socket_id: "sub__sensor_oven", name: "Oven", entity: "sensor.oven", invert: false, group: "Sub-meter", icon: "", feeds_battery: false, parent: "", meter: "sub", channel: "sensor.oven" };
el.data = { ...clone(payload.get), sockets: socks.slice(0, 1), meter_circuits: [circ], meters: [{ meter_id: "sub", name: "Sub-meter", kind: "entities", channels: [] }] };
el.live = { ...el.live, sockets: { ...el.live.sockets, sub__sensor_oven: { w: 800, online: true, stale: false, age_s: 2, today_kwh: 0.2, slots: Array(48).fill(0), days: [] } } };
el.tab = "sockets"; el._render();
check(/Oven/.test(text()) && /A circuit of smart meter Sub-meter/.test(text()) && /800 W/.test(text()), "a meter's circuit is listed, from its meter, with its reading");
check(!!el.shadowRoot.querySelector('[data-act="edit-meter"][data-id="sub"]') && !el.shadowRoot.querySelector('[data-act="edit-socket"][data-id="sub__sensor_oven"]'), "a circuit is edited on its meter, not as a socket");
const keys = el._flowSocketKeys().top.map((b) => b.key);
check(keys.includes("s:sub__sensor_oven") && keys.includes("s:kettle"), "the Flow chart has the circuit as a branch");
el.data = { ...el.data, sockets: [], meter_circuits: [circ] }; el.tab = "sockets"; el._render();
check(!/No sockets yet/.test(text()) && /Oven/.test(text()), "a meter's circuits alone fill the tab");
process.exit(failures ? 1 : 0);
