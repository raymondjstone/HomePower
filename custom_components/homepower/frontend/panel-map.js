/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   What the maps of the Lightning and Power cuts tabs have in common (#1429, #1430): the coast, borders and towns the backend sends, in km
   east and north of the home, drawn in a square of 600. A view is {cx, cy, R}: its middle, and how far it reaches, in km. */
export default (U) => {
  const { esc } = U;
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

  _mapLines(outline, V) {
    const path = (lines) => lines.map((l) => this._mapPath(l, V)).join("");
    return `<g fill="none" stroke="var(--secondary-text-color)"><path class="mcoast" d="${path(outline.coast)}" stroke-width="1.3"/><path d="${path(outline.borders)}" stroke-width="1" stroke-dasharray="4 3"/></g>`;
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

  _mapFrame(label, role, inner, more = "", style = "") {
    return `<svg viewBox="0 0 ${W} ${W}" role="${role}" aria-label="${label}" ${more} style="${style}display:block;width:100%;max-width:720px;margin:12px auto 0;border-radius:8px;border:1px solid var(--divider-color);background:color-mix(in srgb,var(--hp-auto) 7%,var(--card-background-color))">${inner}</svg>`;
  },
  };
};
