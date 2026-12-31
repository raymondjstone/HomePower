// Moves the panel's shown text into the translation file: every piece of text a person sees (in HTML templates, and labels,
// hints and messages in plain strings) becomes t("key", {values}), and its English goes into frontend/i18n/en.js.
//
//   node tools/i18n_extract.mjs            rewrite the panel files and update en.js (keys already there are kept)
//   node tools/i18n_extract.mjs --check    change nothing; list text still written in English in the panel (exit 1 if any)
//
// For English, t() gives back exactly the text that was there before, so the panel works as it did; the panel tests prove it.
// Needs acorn (npm install --no-save --prefix tests/panel_dom acorn@8.14.0 acorn-walk@8.3.4).
import fs from "fs";
import path from "path";
import { createRequire } from "module";
import { fileURLToPath } from "url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const FRONT = path.join(ROOT, "custom_components", "homepower", "frontend");
const require = createRequire(path.join(ROOT, "tests", "panel_dom", "package.json"));
const acorn = require("acorn");
const walk = require("acorn-walk");

const CHECK = process.argv.includes("--check");
const FILES = fs.readdirSync(FRONT).filter((f) => /^panel-.*\.js$/.test(f) && f !== "panel-util.js").concat(["homepower-panel.js", "homepower-card.js"]);
const EN_FILE = path.join(FRONT, "i18n", "en.js");

// ------------------------------------------------------------------ what counts as shown text
const INLINE = new Set(["b", "i", "strong", "em", "a", "span", "code", "small", "sup", "sub", "u", "abbr", "br", "kbd", "wbr"]);
const TEXT_ATTRS = new Set(["title", "aria-label", "placeholder", "alt", "label"]);
// calls whose string arguments are names, selectors, events, URLs or keys, never shown text
const NOT_TEXT_CALLS = new Set(["includes", "startsWith", "endsWith", "indexOf", "lastIndexOf", "split", "replace", "replaceAll", "match",
  "matchAll", "test", "querySelector", "querySelectorAll", "getElementById", "getAttribute", "setAttribute", "removeAttribute",
  "hasAttribute", "toggleAttribute", "addEventListener", "removeEventListener", "callWS", "callService", "get", "has", "set", "delete",
  "closest", "matches", "toggle", "add", "remove", "contains", "fetch", "getItem", "setItem", "removeItem", "dispatchEvent",
  "createElement", "define", "whenDefined", "t", "_t", "esc", "localeCompare", "toLocaleString", "toLocaleTimeString", "toLocaleDateString",
  "DateTimeFormat", "NumberFormat", "_tzOpt", "padStart", "padEnd", "join", "_csvLink", "importNode", "subscribeMessage",
  "subscribeEvents", "_ws", "_call", "_send", "postMessage", "_entityOptions", "slug", "go", "navigate", "open", "now", "parse",
  "stringify", "log", "warn", "error", "debug", "info", "assign", "freeze", "keys", "values", "entries", "fromEntries"]);
const NOT_TEXT_NEW = new Set(["Event", "CustomEvent", "URL", "URLSearchParams", "Blob", "RegExp", "Date", "Intl", "Error"]);
const NOT_TEXT_PROPS = new Set(["k", "key", "type", "t", "dom", "act", "icon", "color", "unit", "id", "entity", "kind", "role", "mode",
  "source", "device_class", "value", "domain", "cls", "class", "className", "style", "href", "src", "tag", "fmt", "tab", "view",
  "name_key", "field", "attr", "event", "action", "service", "path", "url", "status", "state", "dir", "sort", "align",
  "download"]);       // (download: a file name, the same in every language)

function looksLikeText(s) {
  if (!/[A-Za-z]{2,}/.test(s)) return false;
  const v = s.trim();
  if (!v || /^(mdi:|#|\.(?![.\s])|\/|https?:|data:|--|\[)/.test(v)) return false;   // ("...but never below": text, not a class)
  if (/^[a-z0-9_.\-:/]+$/.test(v)) return false;                                  // an id, key, path or class
  if (/^\((prefers|min|max|orientation|hover|pointer)-?[a-z-]*\s*:[^()]*\)$/.test(v)) return false;   // a CSS media query
  if (!/[A-Z]/.test(v) && !/\s/.test(v)) return false;                            // one lowercase word: a key or value
  if (/^\s*([a-z-]+\s*:\s*[^;:]+;?\s*)+$/.test(v)) return false;                  // CSS: nothing but declarations
  const tokens = v.split(/\s+/);
  if (!/[A-Z]/.test(v) && tokens.every((x) => /[-.#:\[\]=_]/.test(x) || x.length <= 2)) return false;   // selectors, class lists
  if (/^[0-9a-z-]+(\s+[0-9a-z-]+)*$/.test(v) && tokens.every((x) => /^(\d|[a-z]+-|.*-\d)/.test(x))) return false;
  return true;
}

function isCssTemplate(raw) {
  const plain = raw.replace(/\u0001\d+\u0001/g, "");
  return (plain.match(/[a-z-]+\s*:\s*[^;{}<>]+;/g) || []).length >= 3 && !/<(div|p|span|table|h\d|button|label|td)\b/.test(plain);
}

// ------------------------------------------------------------------ keys
// i18n/en.js: `export default {texts};` then `export const LANGS = [...]` (the translations shipped, read by the panel and card)
const EN_SRC = fs.existsSync(EN_FILE) ? fs.readFileSync(EN_FILE, "utf8") : "";
const en = EN_SRC ? JSON.parse(EN_SRC.match(/export default (\{[\s\S]*?\n\});/)[1]) : {};
const LANGS_LINE = (EN_SRC.match(/^export const LANGS = .*$/m) || ["export const LANGS = [];"])[0];
const byText = new Map();
for (const [k, v] of Object.entries(en)) byText.set(`${k.split(".")[0]}\u0000${v}`, k);

function keyFor(prefix, text) {
  const hit = byText.get(`${prefix}\u0000${text}`);
  if (hit) return hit;
  const words = text.replace(/<[^>]*>/g, " ").replace(/\{[a-z0-9_]+\}/gi, " ").toLowerCase().match(/[a-z0-9]+/g) || ["text"];
  const base = `${prefix}.${words.slice(0, 6).join("_").slice(0, 48)}`;
  let k = base, n = 2;
  while (k in en && en[k] !== text) k = `${base}_${n++}`;
  en[k] = text;
  byText.set(`${prefix}\u0000${text}`, k);
  return k;
}

const cook = (raw) => Function(`return \`${raw}\`;`)();       // the text a template's raw source stands for (our own files only)
const jsStr = (s) => JSON.stringify(s);

// ------------------------------------------------------------------ one file
function transform(file) {
  // (worked on with LF: a template literal's raw text is LF by the language's rule, so a CRLF checkout (Windows,
  // core.autocrlf) read as changed everywhere; the file keeps its own line endings when written)
  const read = fs.readFileSync(path.join(FRONT, file), "utf8"), crlf = read.includes("\r\n");
  const src = crlf ? read.replace(/\r\n/g, "\n") : read;
  const ast = acorn.parse(src, { ecmaVersion: "latest", sourceType: "module" });
  const prefix = file.replace(/^panel-|\.js$/g, "").replace("homepower-", "");
  const parents = new Map();
  walk.fullAncestor(ast, (node, _st, anc) => { if (anc.length > 1) parents.set(node, anc[anc.length - 2]); });

  function excluded(node) {
    const p = parents.get(node);
    if (!p) return true;
    // inside pre(...) (shown before any translation can have loaded) or en(...) (written for the maintainer, e.g. an issue
    // report sent to GitHub): kept in English
    for (let a = p; a; a = parents.get(a)) {
      if (a.type === "CallExpression" && a.callee.type === "Identifier" && (a.callee.name === "pre" || a.callee.name === "en")) return true;
    }
    if (p.type === "Property" && p.key === node) return true;
    if (p.type === "Property" && p.value === node) {
      const kn = p.key.name ?? p.key.value;
      if (NOT_TEXT_PROPS.has(kn)) return true;
      // units: {power: "W", energy: "kWh"}: units asked of Home Assistant's recorder, never text (a translated one breaks the call)
      const obj = parents.get(p), holder = obj && parents.get(obj);
      if (holder && holder.type === "Property" && holder.value === obj && (holder.key.name ?? holder.key.value) === "units") return true;
    }
    if (/Import|Export/.test(p.type) && p.source === node) return true;
    if (p.type === "BinaryExpression" && /^[!=]==?$/.test(p.operator)) return true;
    if (p.type === "SwitchCase") return true;
    if (p.type === "MemberExpression" && p.property === node) return true;
    if (p.type === "TaggedTemplateExpression") return true;
    if (p.type === "AssignmentExpression" && p.right === node && p.left.type === "MemberExpression") {
      const pn = p.left.property.name ?? p.left.property.value;
      if (NOT_TEXT_PROPS.has(pn) || /^(type|id|className|textContent_key)$/.test(pn)) return true;
    }
    if ((p.type === "CallExpression" || p.type === "NewExpression") && p.arguments.includes(node)) {
      const c = p.callee;
      const name = c.type === "MemberExpression" ? (c.property.name ?? c.property.value) : c.name;
      if (p.type === "NewExpression" && (NOT_TEXT_NEW.has(name) || (c.type === "MemberExpression" && NOT_TEXT_NEW.has(c.object.name)))) return true;
      // (a collection's methods only when called on something: the panel's own set(html) helper is given text)
      if (NOT_TEXT_CALLS.has(name) && !(c.type === "Identifier" && /^(get|has|set|delete|add|remove|toggle|contains|matches|test)$/.test(name))
          && !(name === "esc" && node.type === "TemplateLiteral")) return true;      // (esc(`silent for ${n} s`): text, escaped)
    }
    // an array that is a list of keys or [key, label] pairs: the key (first) is not text
    if (p.type === "ArrayExpression" && p.elements[0] === node && p.elements.length === 2 && /^[a-z0-9_:.-]+$/.test(node.value ?? "")) return true;
    // [value, _t(...)]: the first is what the code matches (a value the backend sends, in English), the second its label
    if (p.type === "ArrayExpression" && p.elements[0] === node && p.elements[1] && p.elements[1].type === "CallExpression"
        && p.elements[1].callee.name === "_t") return true;
    return false;
  }

  // a message from a run of template raw text with expression markers: the t() call's source
  function message(raw, exprCode) {
    const vars = [], names = new Set();
    let n = 0;
    const text = raw.replace(/\u0001(\d+)\u0001/g, (_m, i) => {
      let name = exprCode[i].name || `p${n++}`;
      while (names.has(name)) name = `p${n++}`;
      names.add(name);
      vars.push([name, exprCode[i].code]);
      return `{${name}}`;
    });
    const cooked = cook(text.replace(/\\\$\{/g, "\\${"));
    const key = keyFor(prefix, cooked);
    return vars.length ? `_t(${jsStr(key)}, { ${vars.map(([k, c]) => (k === c ? k : `${k}: ${c}`)).join(", ")} })` : `_t(${jsStr(key)})`;
  }

  // the pieces of a template's raw text (expressions as markers): HTML tags kept, text runs (with inline tags) made messages
  function rewriteRaw(raw, exprCode, wholeIsValue) {
    if (isCssTemplate(raw)) return null;
    const out = [];
    let i = 0, run = "", changed = false, inStyle = false;
    const attrs = (tag) => tag.replace(/([a-zA-Z-]+)="([^"]*)"/g, (all, attr, val) => {
      const plain = val.replace(/\u0001\d+\u0001/g, " ");
      if (!TEXT_ATTRS.has(attr.toLowerCase()) || !looksLikeTextRun(plain)) return all;
      changed = true;
      return `${attr}="\${${message(val, exprCode)}}"`;
    });
    const flush = () => {
      if (!run) return;
      out.push(runOut(run));
      run = "";
    };
    // a run's pieces at its top level: inline elements (balanced), expression markers, and the text between them
    function topLevel(body) {
      const parts = [];
      let k = 0, text = "";
      const push = (kind, s) => { if (text) { parts.push({ kind: "text", s: text }); text = ""; } parts.push({ kind, s }); };
      while (k < body.length) {
        const mk = body.slice(k).match(/^\u0001\d+\u0001/);
        if (mk) { push("mark", mk[0]); k += mk[0].length; continue; }
        const op = body.slice(k).match(/^<([a-zA-Z0-9]+)\b[^>]*>/);
        if (op && !/^(br|wbr)$/i.test(op[1])) {
          const re = new RegExp(`<(/?)${op[1]}\\b[^>]*>`, "g");
          re.lastIndex = k;
          let depth = 0, mm, end = -1;
          while ((mm = re.exec(body))) { depth += mm[1] ? -1 : 1; if (depth === 0) { end = mm.index + mm[0].length; break; } }
          if (end > 0) { push("el", body.slice(k, end)); k = end; continue; }
        }
        text += body[k++];
      }
      if (text) parts.push({ kind: "text", s: text });
      return parts;
    }
    const letters = (s) => /[A-Za-z]{2,}/.test(s.replace(/\u0001\d+\u0001/g, " ").replace(/<[^>]*>/g, " ").replace(/&[a-z]+;/g, " "));
    function runOut(r) {
      if (inStyle) return r;
      const m = r.match(/^(\s*)([\s\S]*?)(\s*)$/);
      let body = m[2], pre = "", post = "";
      // only attributes (a piece of a tag built elsewhere): just the text of its title / aria-label
      if (/="/.test(body) && /^(\s*[a-zA-Z-]+(="[^"]*")?)+\s*$/.test(body.replace(/\u0001\d+\u0001/g, "x"))) return m[1] + attrs(body) + m[3];
      // a row of separate pieces (badges, values) with no words between them: each piece is a message of its own
      const parts = topLevel(body);
      if (parts.length > 1 && !parts.some((p) => p.kind === "text" && letters(p.s))) {
        return m[1] + parts.map((p) => (p.kind === "el" ? runOut(p.s) : p.s)).join("") + m[3];
      }
      // inline tags at the edges that wrap the text (or close / open something outside it) stay out of the message
      for (;;) {
        const first = topLevel(body)[0], last = topLevel(body).at(-1);
        // an element with an id is found by the code: never inside a text a translator could change (its own text is one)
        const hasId = (p) => p && p.kind === "el" && /^<[^>]*\bid="/.test(p.s) && topLevel(body).length > 1;
        if (hasId(last)) { post = runOut(last.s) + post; body = body.slice(0, -last.s.length).replace(/\s+$/, (ws) => { post = ws + post; return ""; }); continue; }
        if (hasId(first)) { pre += runOut(first.s); body = body.slice(first.s.length).replace(/^\s+/, (ws) => { pre += ws; return ""; }); continue; }
        if (first && first.kind === "el" && !letters(first.s) && topLevel(body).length > 1) { pre += first.s; body = body.slice(first.s.length); continue; }
        if (last && last.kind === "el" && !letters(last.s) && topLevel(body).length > 1) { post = last.s + post; body = body.slice(0, -last.s.length); continue; }
        const dot = body.match(/^(·|-|–|•)\s+/) || body.match(/^\s+/);
        if (dot) { pre += dot[0]; body = body.slice(dot[0].length); continue; }
        const tdot = body.match(/\s+(·|-|–|•)?$/);
        if (tdot && tdot[0]) { post = tdot[0] + post; body = body.slice(0, -tdot[0].length); continue; }
        const open = body.match(/^<([a-zA-Z0-9]+)\b[^>]*>/), close = body.match(/<\/([a-zA-Z0-9]+)>$/);
        const lead = body.match(/^<\/[a-zA-Z0-9]+>\s*/), trail = body.match(/\s*<[a-zA-Z0-9]+\b[^>]*>$/);
        if (lead) { pre += lead[0]; body = body.slice(lead[0].length); continue; }
        if (trail && !/^\s*<br/.test(trail[0])) { post = trail[0] + post; body = body.slice(0, -trail[0].length); continue; }
        if (open && close && open[1] === close[1] && balancedInside(body, open[1], open[0].length, body.length - close[0].length)) {
          pre += attrs(open[0]); post = close[0] + post;
          body = body.slice(open[0].length, body.length - close[0].length);
          continue;
        }
        if (close && !body.slice(0, -close[0].length).includes(`<${close[1]}`)) {      // a close tag whose opening is outside the run
          post = close[0] + post; body = body.slice(0, -close[0].length); continue;
        }
        if (open && open[1] !== "br" && !body.includes(`</${open[1]}>`)) {             // an opening whose close is outside the run
          pre += attrs(open[0]); body = body.slice(open[0].length); continue;
        }
        break;
      }
      const plain = body.replace(/\u0001\d+\u0001/g, " ").replace(/<[^>]*>/g, " ").replace(/&[a-z]+;/g, " ");
      // ("${n} days", "up to ${n}%": a figure next to a word is text, though the word alone would pass for a key)
      // (any space between them: a tag round the figure, "lowest <b>${n}</b>", leaves two once it is taken out)
      const nextTo = (b) => /\u0001\d+\u0001\s+[a-z]{3,}\b(?!['"=:(-])/.test(b) || /(^|[\s(·])[a-z]{2,}( [a-z]{2,})*:?\s+\u0001\d+\u0001/.test(b);
      const bare = body.replace(/<[^>]*>/g, " ");
      if (looksLikeTextRun(plain) || nextTo(bare)) {
        changed = true;
        return m[1] + pre + "${" + message(body, exprCode) + "}" + post + m[3];
      }
      // a word whose figure sat in a tag at the edge ("lowest <b>${n}</b>"): taken off above, the word alone passed for a key,
      // but with its figure it is text: the whole run is the message
      const whole = m[2];
      if (whole !== body && /^[a-z]+( [a-z]+)*:?$/.test(plain.trim()) && nextTo(whole.replace(/<[^>]*>/g, " "))) {
        changed = true;
        return m[1] + "${" + message(whole, exprCode) + "}" + m[3];
      }
      return m[1] + pre + body + post + m[3];
    }
    function balancedInside(b, name, from, to) {
      // the opening tag at the start is closed only by the close tag at the end (not one in the middle)
      let depth = 0, mm;
      const re = new RegExp(`<(/?)${name}\\b[^>]*>`, "g");
      re.lastIndex = from;
      while ((mm = re.exec(b)) && mm.index < to) {
        depth += mm[1] ? -1 : 1;
        if (depth < 0) return false;
      }
      return depth === 0;
    }
    while (i < raw.length) {
      if (raw[i] === "<" && /[a-zA-Z/!]/.test(raw[i + 1] || "")) {
        const end = findTagEnd(raw, i);
        const tag = raw.slice(i, end + 1);
        const name = (tag.match(/^<\/?([a-zA-Z0-9-]+)/) || [])[1]?.toLowerCase() || "";
        if (INLINE.has(name) && !inStyle) { run += tag; i = end + 1; continue; }
        flush();
        if (name === "style") inStyle = !tag.startsWith("</");
        out.push(attrs(tag));          // text in attributes (title, aria-label, placeholder, alt)
        i = end + 1;
        continue;
      }
      run += raw[i++];
    }
    flush();
    return changed ? out.join("") : null;
  }

  function looksLikeTextRun(plain) {
    const v = plain.trim();
    if (!/[A-Za-z]{3,}/.test(v) && !/\b[A-Z][A-Za-z]\b/.test(v)) return false;     // a word, or a short one like "No", "OK"
    if (/^https?:\/\//.test(v)) return false;                                         // a link
    if (/^[a-z0-9_.\-:/]+$/.test(v)) return false;
    if (/^\s*([a-z-]+\s*:\s*[^;:]+;?\s*)+$/.test(v)) return false;                // CSS: nothing but declarations
    if (/^[\d.\s]*(W|kW|kWh|Wh|h|min|s|V|A|%|°C|gCO2\/kWh)$/.test(v)) return false;     // a unit on its own
    return true;
  }

  function findTagEnd(raw, i) {
    let q = null;
    for (let j = i + 1; j < raw.length; j++) {
      const c = raw[j];
      if (q) { if (c === q) q = null; continue; }
      if (c === '"' || c === "'") q = c;
      else if (c === ">") return j;
    }
    return raw.length - 1;
  }

  // ---- code generation over source ranges (replacements spliced in, innermost first through recursion)
  const targets = [];
  // A lowercase word ("never", "import", "idle") is usually a key or a value, so it is text only where it reaches the page: a
  // ?: / || branch put into a template's text (not into a tag), the value of a [label, value] row, or a value given to _t().
  function shownWord(node) {
    if (!/^\s*[a-z]{2,}(\s[a-z]+)*\s*$/.test(node.value)) return false;
    let child = node, up = parents.get(node);
    while (up && (up.type === "ConditionalExpression" && up.test !== child || up.type === "LogicalExpression" && up.right === child)) {
      child = up; up = parents.get(up);
    }
    if (!up) return false;
    if (up.type === "TemplateLiteral") {
      const k = up.expressions.indexOf(child);
      if (k < 0) return false;
      const before = up.quasis.slice(0, k + 1).map((q) => q.value.raw).join("|");
      return before.lastIndexOf("<") <= before.lastIndexOf(">");
    }
    if (child !== node && up.type === "ArrayExpression" && up.elements.length === 2 && up.elements[1] === child) return true;
    if (up.type === "AssignmentExpression" && up.right === child && up.left.type === "MemberExpression"
        && /^(textContent|innerText|innerHTML|title|placeholder|ariaLabel)$/.test(up.left.property.name || "")) return true;
    const obj = parents.get(up), call = obj && parents.get(obj);
    return up.type === "Property" && up.value === child && call && call.type === "CallExpression" && call.callee.name === "_t";
  }
  walk.full(ast, (node) => {
    if (node.type === "TemplateLiteral" && !excluded(node)) targets.push(node);
    else if (node.type === "Literal" && typeof node.value === "string" && !excluded(node) && (looksLikeText(node.value) || shownWord(node))) targets.push(node);
  });
  targets.sort((a, b) => a.start - b.start || b.end - a.end);

  function gen(start, end) {
    let s = "", pos = start;
    for (const n of targets) {
      if (n.start < pos || n.end > end || n.start < start) continue;
      s += src.slice(pos, n.start) + codeFor(n);
      pos = n.end;
    }
    return s + src.slice(pos, end);
  }

  function exprName(e) {
    if (e.type === "Identifier") return e.name;
    if (e.type === "MemberExpression" && !e.computed) return e.property.name;
    return null;
  }

  function codeFor(n) {
    if (n.type === "Literal") {
      if (n.value.includes("<") || /^\s*[a-zA-Z-]+="/.test(n.value)) {          // markup (or a bit of a tag): only its words
        const r = rewriteRaw(src.slice(n.start + 1, n.end - 1).replace(/`/g, "\\`").replace(/\$\{/g, "\\${"), [], false);
        return r === null ? src.slice(n.start, n.end) : "`" + r + "`";
      }
      return `_t(${jsStr(keyFor(prefix, n.value))})`;
    }
    // template literal
    const exprCode = n.expressions.map((e) => ({ code: gen(e.start, e.end), name: exprName(e) }));
    let raw = "";
    n.quasis.forEach((q, i) => { raw += q.value.raw; if (i < n.expressions.length) raw += `\u0001${i}\u0001`; });
    const r = rewriteRaw(raw, exprCode, true);
    if (r === null) {
      // nothing to translate in its own text: still rewrite its expressions
      let s = "`";
      n.quasis.forEach((q, i) => { s += q.value.raw; if (i < n.expressions.length) s += "${" + exprCode[i].code + "}"; });
      return s + "`";
    }
    const whole = r.match(/^\$\{(_t\([\s\S]*\))\}$/);
    if (whole && !/\$\{/.test(whole[1].replace(/^_t\(/, ""))) return whole[1];
    return "`" + r.replace(/\u0001(\d+)\u0001/g, (_m, i) => "${" + exprCode[i].code + "}") + "`";
  }

  const out = gen(0, src.length);
  return { out: crlf ? out.replace(/\r?\n/g, "\r\n") : out, changed: out !== src };
}

// English joined in by the code (#1268): an "s" for several, or a joining word, handed to a text as one of its values. A
// translation would show it as it is: such a text needs one for "one", one for "several", and the word as a text of its own.
function joinedIn(f) {
  const src = fs.readFileSync(path.join(FRONT, f), "utf8"), found = [];
  walk.full(acorn.parse(src, { ecmaVersion: "latest", sourceType: "module" }), (n) => {
    if (n.type !== "CallExpression" || !/^_?t$/.test(n.callee.name || "") || !n.arguments[1]) return;
    walk.full(n.arguments[1], (x) => {
      const word = (y) => y && y.type === "Literal" && typeof y.value === "string" && /[a-z]/i.test(y.value);
      if (x.type === "ConditionalExpression" && [x.consequent, x.alternate].some((y) => word(y) && /^e?s$/.test(y.value))) found.push(src.slice(x.start, x.end));
      if (x.type === "CallExpression" && (x.callee.property || {}).name === "join" && word(x.arguments[0])) found.push(src.slice(x.arguments[0].start, x.arguments[0].end));
    });
  });
  return found;
}

let left = 0;
const ONLY = process.argv.find((a) => a.startsWith("--only="))?.slice(7);
for (const f of FILES) {
  if (ONLY && f !== ONLY) continue;
  const before = new Set(Object.keys(en));
  const { out, changed } = transform(f);
  if (CHECK) {
    for (const x of joinedIn(f)) { left++; console.log(`${f}: English joined into a text: ${x}`); }
    if (changed) {      // (text already in en.js under a key is reused, so a change is reported even without a new key)
      const fresh = Object.keys(en).filter((x) => !before.has(x));
      left += Math.max(1, fresh.length);
      for (const k of fresh) console.log(`${f}: ${JSON.stringify(en[k])}`);
      if (!fresh.length) console.log(`${f}: English text that en.js already has, written into the panel`);
    }
    continue;
  }
  if (changed) fs.writeFileSync(path.join(FRONT, f), out);
}
if (!CHECK) {
  fs.mkdirSync(path.dirname(EN_FILE), { recursive: true });
  const sorted = Object.fromEntries(Object.entries(en).sort(([a], [b]) => a.localeCompare(b)));
  fs.writeFileSync(EN_FILE, "// HomePower panel: the English texts (the source for every translation). Generated and kept up to date by\n"
    + "// tools/i18n_extract.mjs; a translation is a copy of this file named for its language (de.js, nl.js...), see README.md.\n"
    + "export default " + JSON.stringify(sorted, null, 1) + ";\n"
    + "// The translations shipped beside this file (their file names without .js); add a language here when adding its file.\n"
    + LANGS_LINE + "\n");
  console.log(`${Object.keys(sorted).length} texts in ${path.relative(ROOT, EN_FILE)}`);
}
if (CHECK && left) { console.log(`${left} English texts written into the panel: run node tools/i18n_extract.mjs to move them`); process.exit(1); }
