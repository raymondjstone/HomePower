/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   What the maps of the Lightning and Power cuts tabs have in common (#1429, #1430): the coast, borders and towns the backend sends, in km
   east and north of the home, drawn in a square of 600. A view is {cx, cy, R}: its middle, and how far it reaches, in km. */
const SAT = "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless_3857/default/g/", SAT_SITE = "https://cloudless.eox.at", SAT_FINEST = 13;      // (10 m a dot: no sharper further in)
const SAT_COAST_KM = 30;      // (closer in than this the picture's own coast is the better one: the drawn one is good to a km or so)
const SAT_KEEP = 30, SAT_WAIT_MS = 30000, RAD = Math.PI / 180, wide = (a, b) => 111.32 * Math.cos(((a + b) / 2) * RAD);      // (km in a degree east, as core/localmap.py counts them)
export default (U) => {
  const { esc, _t } = U;
  const W = 600, BOX = new WeakMap();      // (a ring's corners, worked out once)
  return {
  _mapView({ cx = 0, cy = 0, R }) {
    const k = W / 2 / R;
    return { cx, cy, R, k, W, X: (x) => +(W / 2 + (x - cx) * k).toFixed(1), Y: (y) => +(W / 2 - (y - cy) * k).toFixed(1), inside: (x, y) => Math.abs(x - cx) <= R && Math.abs(y - cy) <= R };
  },

  // A line [x, y, x, y...] as a path: only the parts on the map (a country's coast is one long line), and no step smaller than the eye sees
  _mapPath(l, { cx, cy, R, k }, closed) {
    let d = "", drawn = false, px = 0, py = 0, x = l[0], y = l[1];
    const far = R * 1.05, x0 = cx - far, x1 = cx + far, y0 = cy - far, y1 = cy + far, sx = (v) => +(W / 2 + (v - cx) * k).toFixed(1), sy = (v) => +(W / 2 - (v - cy) * k).toFixed(1);
    for (let i = 2; i < l.length; i += 2) {
      const u = l[i], v = l[i + 1];
      if (!closed && ((x < x0 && u < x0) || (x > x1 && u > x1) || (y < y0 && v < y0) || (y > y1 && v > y1))) drawn = false;
      else {
        if (!drawn) { px = sx(x); py = sy(y); d += `M${px} ${py}`; drawn = true; }
        const a = sx(u), b = sy(v);
        if (Math.abs(a - px) + Math.abs(b - py) > 1.2 || i + 2 >= l.length) { d += `L${a} ${b}`; px = a; py = b; }
      }
      x = u; y = v;
    }
    return closed ? `${d}Z` : d;
  },

  _mapLines(outline, V, at) {
    const path = (lines) => lines.map((l) => this._mapPath(l, V)).join("");
    return `<g fill="none" stroke="var(--secondary-text-color)">${at && V.R < SAT_COAST_KM && !this._sat?.failed ? "" : `<path class="mcoast" d="${path(outline.coast)}" stroke-width="1.3"/>`}<path d="${path(outline.borders)}" stroke-width="1" stroke-dasharray="4 3"/></g>`;
  },

  // Towns: the biggest first, those whose name would lie over another's over `taken` (boxes: left, top, right, bottom) or over the map's edge left out
  _mapTowns(outline, { X, Y, inside }, taken) {
    const towns = [];
    for (const [name, x, y] of outline.places) {
      if (!inside(x, y) || towns.length >= 24) continue;
      const px = X(x), py = Y(y), w = name.length * 7 + 10, left = px + w > W, b = [left ? px - w : px - 4, py - 9, left ? px + 4 : px + w, py + 9];
      if (b[1] < 0 || b[3] > W || b[0] < 0 || taken.some((t) => b[0] < t[2] && b[2] > t[0] && b[1] < t[3] && b[3] > t[1])) continue;
      taken.push(b);
      towns.push(`<circle cx="${px}" cy="${py}" r="2"/><text x="${left ? px - 6 : px + 6}" y="${py + 4}"${left ? ` text-anchor="end"` : ""}>${esc(name)}</text>`);
    }
    return `<g class="mtowns" fill="var(--primary-text-color)" font-size="12" stroke="var(--card-background-color)" stroke-width="3" stroke-opacity=".8" paint-order="stroke">${towns.join("")}</g>`;
  },

  // A view after a move: what was under `from` is under `to` (places in the square of 600), and the map reaches `by` times as far, within `min` and `max` km.
  // Nothing is drawn beyond `reach` km from the home: the view stays inside that
  _mapMoved({ cx, cy, R }, from, to, by, { min, max, reach }) {
    const far = Math.min(max, Math.max(min, R * by)), h = W / 2, most = Math.max(0, reach - far), within = (v) => Math.max(-most, Math.min(most, v));
    return { R: far, cx: within(cx + ((from[0] - h) * R - (to[0] - h) * far) / h), cy: within(cy - ((from[1] - h) * R - (to[1] - h) * far) / h) };
  },

  // A map that is moved by hand (#1431): dragged, pinched, the wheel over it, a double click, and arrows, + and - with the keyboard on it.
  // `get` gives the view (nothing: the map's contents are gone, as after a change of settings) and `limits` how far it goes; `set(view, done)` shows another one, `done` once the hand has let go.
  _mapHands(svg, get, limits, set) {
    const at = (e) => { const b = svg.getBoundingClientRect(), k = W / (b.width || W); return [(e.clientX - b.left) * k, (e.clientY - b.top) * k]; };
    const held = new Map();
    let base = null, moving = false, wheel = 0;
    const begin = () => { base = { view: get(), pts: [...held.values()] }; };
    const span = (p) => (p.length < 2 ? [p[0], 1] : [[(p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2], Math.max(20, Math.hypot(p[0][0] - p[1][0], p[0][1] - p[1][1]))]);
    svg.addEventListener("pointerdown", (e) => {
      if (e.button || held.size > 1 || !get()) return;
      if (!held.size) moving = false;
      held.set(e.pointerId, at(e)); begin();
    });
    svg.addEventListener("pointermove", (e) => {
      if (!held.has(e.pointerId) || !get()) return;
      const p = at(e), was = base.pts[[...held.keys()].indexOf(e.pointerId)];
      if (!moving && held.size < 2 && Math.hypot(p[0] - was[0], p[1] - was[1]) < 6) return;      // (a press on a pin is not quite still)
      if (!moving) { moving = true; svg.style.cursor = "grabbing"; }
      this._mapHeld = true;                                // (a reading that comes now is drawn when the last finger is up)
      for (const id of held.keys()) try { if (!svg.hasPointerCapture(id)) svg.setPointerCapture(id); } catch { /* lifted a moment ago */ }      // it goes on outside the map; what was pressed is drawn anew
      held.set(e.pointerId, p);
      const [from, wide] = span(base.pts), [to, now] = span([...held.values()]);
      set(this._mapMoved(base.view, from, to, wide / now, limits()), false);
    });
    const end = (e) => {
      if (!held.delete(e.pointerId)) return;
      if (held.size) { begin(); return; }                 // one finger of two lifted: the other goes on
      svg.style.cursor = "grab";
      this._mapHeld = false;
      if (moving) { this._press = false; if (get()) set(get(), true); }
    };
    for (const k of ["pointerup", "pointercancel"]) svg.addEventListener(k, end);
    svg.addEventListener("wheel", (e) => {
      if (!get()) return;
      e.preventDefault();                                  // (the page stays where it is. With ctrl: two fingers on a laptop's touch pad, in small steps)
      const by = 2 ** Math.max(-1, Math.min(1, e.deltaY * (e.deltaMode ? 33 : e.ctrlKey ? 5 : 1) / 250)), p = at(e);
      set(this._mapMoved(get(), p, p, by, limits()), false);
      if (held.size) begin();
      clearTimeout(wheel); wheel = setTimeout(() => { if (!held.size && svg.isConnected && get()) set(get(), true); }, 250);
    }, { passive: false });
    svg.addEventListener("dblclick", (e) => { if (e.target.closest("[data-act]") || !get()) return; const p = at(e); e.preventDefault(); set(this._mapMoved(get(), p, p, 0.5, limits()), true); });
    svg.addEventListener("keydown", (e) => {
      const mid = [W / 2, W / 2], step = { ArrowLeft: [120, 0], ArrowRight: [-120, 0], ArrowUp: [0, 120], ArrowDown: [0, -120] }[e.key], by = { "+": 0.5, "=": 0.5, "-": 2 }[e.key];
      if ((!step && !by) || !get() || e.ctrlKey || e.metaKey || e.altKey) return;
      e.preventDefault();
      set(this._mapMoved(get(), mid, step ? [mid[0] + step[0], mid[1] + step[1]] : mid, by || 1, limits()), true);
    });
  },

  // Shapes: each a list of rings [x, y, x, y...], one inside another being a hole
  _mapShape(rings, V) {
    return rings.filter((l) => {
      let box = BOX.get(l);
      if (!box) {
        box = [Infinity, -Infinity, Infinity, -Infinity];
        for (let i = 0; i < l.length; i += 2) { box = [Math.min(box[0], l[i]), Math.max(box[1], l[i]), Math.min(box[2], l[i + 1]), Math.max(box[3], l[i + 1])]; }
        BOX.set(l, box);
      }
      return box[0] <= V.cx + V.R && box[1] >= V.cx - V.R && box[2] <= V.cy + V.R && box[3] >= V.cy - V.R;
    }).map((l) => this._mapPath(l, V, true)).join("");
  },

  _mapHome(x, y) {
    return `<path class="mhome" d="M${x} ${y - 11}l12 11h-3v9h-18v-9h-3z" fill="var(--hp-auto)" stroke="var(--card-background-color)" stroke-width="1.5"/>`;
  },

  // ---- the satellite picture under a map (#1459), when it is switched on: `at` is the place the map's km are counted from
  // The squares of the picture that are in a view, at the scale that fits it
  _mapTiles([lat0, lon0], { cx, cy, R }) {
    const lat = (y) => Math.max(-85, Math.min(85, lat0 + y / 111.2)), north = lat(cy + R), south = lat(cy - R);
    const dots = (40075 * Math.cos(lat(cy) * RAD) * W) / (2 * R * 256);       // (how many squares of 256 dots go round the earth at this scale)
    const z = Math.max(0, Math.min(SAT_FINEST, Math.ceil(Math.log2(dots) - 0.3))), n = 2 ** z;
    const row = (a) => Math.max(0, Math.min(n - 1, Math.floor(((1 - Math.asinh(Math.tan(a * RAD)) / Math.PI) / 2) * n)));
    const lons = [north, south].flatMap((a) => [cx - R, cx + R].map((x) => lon0 + x / wide(a, lat0))), col = (l) => Math.floor(((l + 180) / 360) * n), out = [];
    for (let j = row(north); j <= row(south); j++) for (let i = col(Math.min(...lons)); i <= col(Math.max(...lons)); i++) out.push({ z, i, j, url: `${SAT}${z}/${j}/${((i % n) + n) % n}.jpg` });
    return out;
  },

  // Where one of them goes, in % of the map: it is Mercator's and the map is in km, so it is put where its corners are, and leans a little
  _mapTile([lat0, lon0], { cx, cy, R }, { z, i, j }) {
    const n = 2 ** z, top = (v) => Math.atan(Math.sinh(Math.PI * (1 - (2 * v) / n))) / RAD, a = top(j), b = top(j + 1), high = (a - b) * 111.2;
    const mid = ((i + 0.5) / n) * 360 - 180 - lon0, xa = mid * wide(a, lat0), xb = mid * wide(b, lat0), broad = (180 / n) * (wide(a, lat0) + wide(b, lat0)), pct = (km) => +((km / R) * 50).toFixed(3);
    return { left: pct(xa - broad / 2 - cx + R), top: pct(cy + R - (a - lat0) * 111.2), width: pct(broad), height: pct(high), lean: +(Math.atan((xb - xa) / high) / RAD).toFixed(3) };
  },

  // Puts them under the map. Those there are stay, and are moved with it; new ones are asked for when the scale stands still (`done`, or a drag), and lie over those of another scale
  _mapSat(svg, at, view, done) {
    const box = svg.previousElementSibling;
    if (!at || !box) return;
    if (!this._sat || this._sat.at !== at.join()) { this._sat = { at: at.join(), imgs: new Map(), R: 0, failed: 0 }; box.replaceChildren(); }
    const sat = this._sat, { imgs } = sat, want = this._mapTiles(at, view);
    const note = () => { const e = this.shadowRoot.getElementById("map-sat-failed"); if (e) e.hidden = !sat.failed; };
    if ((done || sat.R === view.R) && Date.now() - sat.failed > SAT_WAIT_MS) {
      for (const t of want) {
        const id = `${t.z} ${t.i} ${t.j}`, had = imgs.get(id);
        imgs.delete(id);                                   // (the last used are last)
        if (had) { imgs.set(id, had); continue; }
        const img = document.createElement("img");
        Object.assign(img, { alt: "", draggable: false, decoding: "async" });
        img.setAttribute("referrerpolicy", "no-referrer");  // (it is not told which Home Assistant asks)
        img.addEventListener("load", () => { sat.failed = 0; note(); });
        img.addEventListener("error", () => { sat.failed = Date.now(); imgs.delete(id); img.remove(); note(); });
        imgs.set(id, { ...t, img });
        img.src = t.url;
      }
      for (const [id, { img }] of [...imgs].slice(0, Math.max(0, imgs.size - Math.max(SAT_KEEP, want.length)))) { img.remove(); imgs.delete(id); }
    }
    sat.R = view.R;
    for (const t of imgs.values()) {
      const p = this._mapTile(at, view, t);
      t.img.style.cssText = `position:absolute;max-width:none;left:${p.left}%;top:${p.top}%;width:${(p.width * 1.004).toFixed(3)}%;height:${(p.height * 1.004).toFixed(3)}%;transform-origin:0 0;transform:skewX(${p.lean}deg);z-index:${t.z === want[0].z ? SAT_FINEST + 1 : t.z}`;
      if (t.img.parentNode !== box) box.append(t.img);
    }
    note();
  },

  // What has to be said with it: whose it is, and that it could not be had
  _mapSatText(at) {
    return at ? `<p class="hint" id="map-sat-failed" role="status" hidden>${_t("map.sat_failed")}</p><p class="hint">${_t("map.sat_credit", { link: `<a href="${SAT_SITE}" target="_blank" rel="noopener noreferrer">${SAT_SITE}</a>` })}</p>` : "";
  },

  _mapFrame(label, role, inner, more = "", style = "", sat = false) {
    if (sat) return `<div style="position:relative;max-width:720px;margin:12px auto 0"><div class="msat" aria-hidden="true" style="position:absolute;inset:0;overflow:hidden;isolation:isolate;border-radius:8px;background:#1b2b3a"></div>
      <svg viewBox="0 0 ${W} ${W}" role="${role}" aria-label="${label}" ${more} style="${style}display:block;position:relative;width:100%;border-radius:8px;--primary-text-color:#fff;--secondary-text-color:#e6edf2;--card-background-color:#10202c">${inner}</svg></div>`;
    return `<svg viewBox="0 0 ${W} ${W}" role="${role}" aria-label="${label}" ${more} style="${style}display:block;width:100%;max-width:720px;margin:12px auto 0;border-radius:8px;border:1px solid var(--divider-color);background:color-mix(in srgb,var(--hp-auto) 7%,var(--card-background-color))">${inner}</svg>`;
  },
  };
};
