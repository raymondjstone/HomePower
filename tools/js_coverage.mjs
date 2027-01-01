/* How much of the panel's own JavaScript the panel tests run: node's V8 coverage of each test, merged (#1271).
     NODE_V8_COVERAGE=v8cov node tests/panel_dom/<test>.mjs      (each test)
     node tools/js_coverage.mjs v8cov [--lines]                   (--lines: also the lines no test ran)
   A line counts when any test ran any of it; lines with no code on them are left out. Texts and the change list are data. */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const FRONTEND = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "custom_components", "homepower", "frontend");
const args = process.argv.slice(2), dir = args.find((a) => !a.startsWith("--")), ran = new Map();
if (!dir || !fs.existsSync(dir)) {
  console.error("usage: node tools/js_coverage.mjs <the folder NODE_V8_COVERAGE named> [--lines]");
  process.exit(1);
}
const src = (name) => fs.readFileSync(path.join(FRONTEND, name), "utf8");
for (const f of fs.readdirSync(dir).filter((x) => x.endsWith(".json"))) {
  for (const s of JSON.parse(fs.readFileSync(path.join(dir, f), "utf8")).result) {
    const name = /\/homepower\/frontend\/([\w-]+\.js)(?:\?.*)?$/.exec(s.url)?.[1];
    if (!name || name === "changes.js") continue;
    const size = src(name).length, hit = new Uint8Array(size);
    // a function's ranges come outermost first: each one inside says how often its own part ran
    for (const fn of s.functions) for (const r of fn.ranges) hit.fill(r.count ? 1 : 0, r.startOffset, Math.min(r.endOffset, size));
    const all = ran.get(name) || ran.set(name, new Uint8Array(size)).get(name);
    for (let i = 0; i < size; i++) all[i] |= hit[i];
  }
}
const spans = (lines) => lines.reduce((out, n) => {
  if (out.length && out[out.length - 1][1] === n - 1) out[out.length - 1][1] = n; else out.push([n, n]);
  return out;
}, []).map(([a, b]) => a === b ? `${a}` : `${a}-${b}`).join(", ");
let total = 0, missed = 0;
console.log("| File | Lines | Not run | Run |\n|---|---:|---:|---:|");
const row = (name, n, m) => console.log(`| ${name} | ${n} | ${m} | ${(n ? 100 * (n - m) / n : 100).toFixed(1)} % |`);
const gaps = [];
for (const name of fs.readdirSync(FRONTEND).filter((x) => x.endsWith(".js") && x !== "changes.js").sort()) {
  const text = src(name), all = ran.get(name) || new Uint8Array(text.length), miss = [];
  let at = 0, n = 0, comment = false;
  text.split("\n").forEach((line, i) => {
    const t = line.trim(), was = comment;
    if (!comment && t.startsWith("/*")) comment = true;
    const words = was || comment || t.startsWith("//") || !/[\w$]/.test(t);
    if (comment && t.includes("*/")) comment = false;
    if (!words) {
      n++;
      let any = false;
      for (let c = at; c < at + line.length && !any; c++) any = !!all[c] && /\S/.test(text[c]);
      if (!any) miss.push(i + 1);
    }
    at += line.length + 1;
  });
  total += n; missed += miss.length;
  row(name, n, miss.length);
  if (miss.length) gaps.push(`${name}: ${spans(miss)}`);
}
row("**All**", total, missed);
if (args.includes("--lines")) console.log("\nNot run:\n" + gaps.join("\n"));
