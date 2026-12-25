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
console.log(bad.length || n < 80 ? `FAILED (${n} inputs): ${bad.join(", ")}` : `OK: ${n} inputs, all styled`);
process.exit(bad.length || n < 80 ? 1 : 0);
