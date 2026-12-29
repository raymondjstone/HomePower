// Every box typed into has the panel's own style (#783): one of a type the style does not name keeps the browser's, a small
// white box in a dark theme. And no text keeps one theme's dark amber, red, green or blue on both (#785): var(--hp-warn) and
// the others follow the theme. usage: node input_styles.mjs
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
const FRONT = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "custom_components", "homepower", "frontend");
const css = fs.readFileSync(path.join(FRONT, "panel-util.js"), "utf8").split("\n").find((l) => l.startsWith("input[type=text],")) || "";
const own = ["checkbox", "radio", "range", "file", "hidden"];       // (drawn by the browser on purpose, or not at all)
const bad = [];
let n = 0;
for (const f of fs.readdirSync(FRONT).filter((x) => x.endsWith(".js"))) {
  for (const [i, line] of fs.readFileSync(path.join(FRONT, f), "utf8").split("\n").entries()) {
    if (/^\s*\/\//.test(line)) continue;
    if (/[";]color:#(b45309|b91c1c|166534|15803d|1d4ed8)|style\.color = [^;]*"#(b45309|b91c1c|166534)/.test(line)) bad.push(`${f}:${i + 1} fixed text colour`);
    for (const [tag] of line.matchAll(/<input\b[^>]*/g)) {
      n++;
      const type = (/type="([a-z]+)"/.exec(tag) || [])[1];
      if (!/type="\$\{/.test(tag) && (!type || !(own.includes(type) || css.includes(`input[type=${type}]`)))) bad.push(`${f}:${i + 1} ${type || "no type"}`);
    }
  }
}
// the small grey notes have their style wherever they stand, not only inside a form field or a tile (#956)
const sheet = fs.readFileSync(path.join(FRONT, "panel-util.js"), "utf8");
if (!/:host\{color-scheme:light;/.test(sheet) || !/:host\(\[dark\]\)\{color-scheme:dark;/.test(sheet)) bad.push("the browser's own parts (the clock icon) are not told the theme");      // (#959)
for (const sel of [".hint", "p.sub", "div.sub"]) {
  const rule = [...sheet.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find((m) => m[1].split(",").map((x) => x.trim()).includes(sel));
  if (!rule || !/font-size:12px/.test(rule[2]) || !/--secondary-text-color/.test(rule[2])) bad.push(`${sel} has no style of its own`);
}
if (!/,textarea\{/.test(css)) bad.push("textarea has not the boxes' style");      // (a white box in a dark theme, #959)
if (!/\.empty \.btn ha-icon\{--mdc-icon-size:20px;opacity:1\}/.test(sheet)) bad.push("a button on an empty page has the page's big faded icon");      // (#961)
if (!/button\.btn,a\.btn\{[^}]*vertical-align:middle\}/.test(sheet)) bad.push("a button with an icon sits higher than one without");      // (#967)
// Home Assistant (2026.12) paints a theme's background once, behind every panel: one of our own on the host would cover it (#1176)
for (const f of ["homepower-panel.js", "panel-util.js"]) {
  const hosts = [...fs.readFileSync(path.join(FRONT, f), "utf8").matchAll(/:host\{([^}]*)\}/g)].map((m) => m[1]);
  if (!hosts.some((r) => r.includes("min-height:100vh")) || hosts.some((r) => /(^|;)background/.test(r))) bad.push(`${f}: the panel paints its own background`);
}
console.log(bad.length || n < 80 ? `FAILED (${n} inputs): ${bad.join(", ")}` : `OK: ${n} inputs, all styled`);
process.exit(bad.length || n < 80 ? 1 : 0);
