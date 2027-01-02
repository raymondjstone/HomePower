/* HomePower panel: part of homepower-panel.js (loaded by it; methods are added to the panel class).
   What the maps of the Lightning and Power cuts tabs have in common (#1429, #1430): the coast, borders and towns the backend sends, in km
   east and north of the home, drawn in a square of 600. A view is {cx, cy, R}: its middle, and how far it reaches, in km. */
export default (U) => {
  const { esc } = U;
  const W = 600;
  return {
  _mapView({ cx = 0, cy = 0, R }) {
    const k = W / 2 / R;
    return { R, k, W, X: (x) => +(W / 2 + (x - cx) * k).toFixed(1), Y: (y) => +(W / 2 - (y - cy) * k).toFixed(1), inside: (x, y) => Math.abs(x - cx) <= R && Math.abs(y - cy) <= R };
  },

  _mapLines(outline, { X, Y }) {
    const path = (lines) => lines.map((l) => { let d = ""; for (let i = 0; i < l.length; i += 2) d += `${i ? "L" : "M"}${X(l[i])} ${Y(l[i + 1])}`; return d; }).join("");
    return `<g fill="none" stroke="var(--secondary-text-color)"><path class="mcoast" d="${path(outline.coast)}" stroke-width="1.3"/><path d="${path(outline.borders)}" stroke-width="1" stroke-dasharray="4 3"/></g>`;
  },

  // Towns: the biggest first, those whose name would lie over another's or over `taken` (boxes: left, top, right, bottom) left out
  _mapTowns(outline, { X, Y, inside }, taken) {
    const towns = [];
    for (const [name, x, y] of outline.places) {
      if (!inside(x, y) || towns.length >= 24) continue;
      const px = X(x), py = Y(y), w = name.length * 7 + 10, left = px + w > W, b = [left ? px - w : px - 4, py - 9, left ? px + 4 : px + w, py + 9];
      if (taken.some((t) => b[0] < t[2] && b[2] > t[0] && b[1] < t[3] && b[3] > t[1])) continue;
      taken.push(b);
      towns.push(`<circle cx="${px}" cy="${py}" r="2"/><text x="${left ? px - 6 : px + 6}" y="${py + 4}"${left ? ` text-anchor="end"` : ""}>${esc(name)}</text>`);
    }
    return `<g class="mtowns" fill="var(--primary-text-color)" font-size="12" stroke="var(--card-background-color)" stroke-width="3" stroke-opacity=".8" paint-order="stroke">${towns.join("")}</g>`;
  },

  // Shapes: each a list of rings [x, y, x, y...], one inside another being a hole
  _mapShape(rings, { X, Y }) {
    return rings.map((l) => { let d = ""; for (let i = 0; i < l.length; i += 2) d += `${i ? "L" : "M"}${X(l[i])} ${Y(l[i + 1])}`; return `${d}Z`; }).join("");
  },

  _mapHome(x, y) {
    return `<path class="mhome" d="M${x} ${y - 11}l12 11h-3v9h-18v-9h-3z" fill="var(--hp-auto)" stroke="var(--card-background-color)" stroke-width="1.5"/>`;
  },

  _mapFrame(label, role, inner) {
    return `<svg viewBox="0 0 ${W} ${W}" role="${role}" aria-label="${label}" style="display:block;width:100%;max-width:720px;margin:12px auto 0;border-radius:8px;border:1px solid var(--divider-color);background:color-mix(in srgb,var(--hp-auto) 7%,var(--card-background-color))">${inner}</svg>`;
  },
  };
};
