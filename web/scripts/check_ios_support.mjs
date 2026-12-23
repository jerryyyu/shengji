// Fails when the built page uses CSS or JavaScript newer than the oldest iOS the
// app installs on. The app shows this page, so its WebView must read it.
//   node scripts/check_ios_support.mjs [dist]
//
// Versions are MDN's browser-compat-data; the oldest iOS is the Xcode project's
// IPHONEOS_DEPLOYMENT_TARGET. CSS passes when it has a way out in the file: an
// @supports around it, an older declaration of the same property before it, or a
// -webkit- twin. ALLOWED names the rest, each with what an old iPhone loses.
// JavaScript is read for syntax, regular expressions, globals, and the language's
// own methods; a DOM method is seen only when it is in DOM_CALLS, since a member's
// name alone does not say what object it is on.
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as acorn from "acorn";
import { full } from "acorn-walk";
import * as csstree from "css-tree";

const bcd = createRequire(import.meta.url)("@mdn/browser-compat-data");
const WEB = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");

/** What may stay though the oldest iOS lacks it, and why. A property's entry
 *  covers its values. `max` caps the uses; `in` holds them to one kind of file. */
const ALLOWED = {
  "css :has()": { why: "small layout differences before 15.4; nothing a game needs hangs on one" },
  "css :focus-visible": { why: "no keyboard focus ring before 15.4" },
  "css ::backdrop": { why: "goes with showModal; a dialog without it draws its own scrim" },
  "css ::marker": { why: "a list number's colour", in: ".html" },
  "css outline": { why: "drawn since the first iOS; 16.4 rounds it with the box" },
  "css align-self": { why: "WebKit 15.0 takes start and end; MDN dates their use in a flex row" },
  "css overflow-wrap": { why: "WebKit 15.0 takes anywhere" },
  "css rect()": { why: "MDN dates the shape; clip: rect() is older than iOS" },
  "css justify-content": { why: "without safe, the older rule under it still centres the row" },
  "css overflow": { why: "without clip, a swiped page may show past its edge" },
  "css overflow-x": { why: "without clip, a long strip may show past its edge" },
  "css overscroll-behavior": { why: "the page bounces past its end" },
  "css overscroll-behavior-x": { why: "the row bounces past its end" },
  "css scrollbar-width": { why: "a scrollbar shows" },
  "css scroll-behavior": { why: "a jump in place of a glide", in: ".html" },
  "css cursor": { why: "a mouse's pointer" },
  "css resize": { why: "a mouse's handle on the message box" },
  "css text-wrap": { why: "line breaks only" },
  "css text-autospace": { why: "spacing only", in: ".html" },
  "css accent-color": { why: "a progress bar's colour" },
  "css contain": { why: "speed only" },
  "css container-type": { why: "goes with @container" },
  "css @container": { why: "the gift and the result's mark keep their base size" },
  "css cqw": { why: "the Play preview has a fixed size under @supports not" },
  "css cqh": { why: "the Play preview has a fixed size under @supports not" },
  "css forced-colors": { why: "a Windows setting" },
  "css forced-color-adjust": { why: "a Windows setting" },
  "css prefers-reduced-transparency": { why: "a setting older versions lack" },
  "css appearance": { why: "the site's static pages draw their own buttons; the app's build adds -webkit-", in: ".html" },
  "css color-mix()": { why: "tints in the report's charts", in: ".html" },
  "js .showModal()": { why: "modalDialog.ts asks first", max: 1 },
};
const DOM_CALLS = { showModal: "HTMLDialogElement", showPopover: "HTMLElement", requestIdleCallback: "Window", replaceChildren: "Element", checkVisibility: "Element", startViewTransition: "Document" };

/** The iOS version a feature came in, or null when MDN does not follow it. */
function since(compat) {
  if (!compat) return null;
  let best = Infinity;
  for (const s of [compat.support.safari_ios ?? []].flat()) {
    if (s.prefix || s.alternative_name || s.flags || s.version_removed) continue;
    if (typeof s.version_added === "string") best = Math.min(best, parseFloat(s.version_added.replace("≤", "")));
  }
  return best;
}

export function deploymentTarget(pbxproj) {
  const found = new Set([...pbxproj.matchAll(/IPHONEOS_DEPLOYMENT_TARGET = ([\d.]+);/g)].map((m) => m[1]));
  if (found.size !== 1) throw new Error(`expected one IPHONEOS_DEPLOYMENT_TARGET, found ${[...found].join(", ") || "none"}`);
  return parseFloat([...found][0]);
}

const { properties, selectors, types, "at-rules": atRules } = bcd.css;
const FUNCTIONS = new Map();
(function collect(node) {
  for (const [key, child] of Object.entries(node)) {
    if (key === "__compat" || typeof child !== "object") continue;
    if (child.__compat && !FUNCTIONS.has(key)) FUNCTIONS.set(key, child.__compat);
    collect(child);
  }
})(types);
function unitCompat(unit) {
  const lengths = types.length;
  const page = /^([dsl])v/.exec(unit);
  if (page) return lengths[`viewport_percentage_units_${{ d: "dynamic", s: "small", l: "large" }[page[1]]}`]?.__compat;
  if (/^cq/.test(unit)) return lengths.container_query_length_units?.__compat;
  return lengths[unit]?.__compat;
}

/** What in one declaration's value may be new, as [name, compat]. */
function valueParts(decl) {
  const out = [];
  csstree.walk(decl.value, (n) => {
    if (n.type === "Dimension") out.push([n.unit.toLowerCase(), unitCompat(n.unit.toLowerCase())]);
    if (n.type === "Function") out.push([`${n.name}()`, FUNCTIONS.get(n.name)]);
    if (n.type === "Identifier") out.push([`${decl.property}: ${n.name}`, properties[decl.property]?.[n.name]?.__compat]);
  });
  return out;
}

/** What a declaration needs that nothing in its rule stands in for. */
function declarationParts(decl, decls) {
  const own = decl.property;
  const parts = decls.some((d) => d.property === `-webkit-${own}`) ? [] : [[own, properties[own]?.__compat]];
  // a custom property is never dropped, so an earlier one is no way out
  const older = own.startsWith("--") ? [] : decls.slice(0, decls.indexOf(decl)).filter((d) => d.property === own);
  return { parts, value: valueParts(decl), older };
}

function mediaParts(prelude) {
  const parts = [...prelude.matchAll(/\(\s*([a-z-]+)/g)].map((m) => [m[1], atRules.media[m[1]]?.__compat]);
  return /[<>]/.test(prelude) ? [["@media range", atRules.media.range_syntax.__compat], ...parts] : parts;
}

/** Every use in `text` newer than `least`, as { name, at, since }. */
export function scanCss(text, least) {
  const found = [];
  const isNew = ([, compat]) => (since(compat) ?? 0) > least;
  const add = (parts, at) => {
    for (const p of parts.filter(isNew)) found.push({ name: `css ${p[0]}`, at: at.slice(0, 120), since: since(p[1]) });
  };
  // css-tree cannot read an @supports with a nested "or"; those are not read here anyway
  const unread = (e) => {
    if (!/@supports[^{}]*$/.test(text.slice(0, e.offset))) found.push({ name: `css unread: ${e.message}`, at: text.slice(e.offset, e.offset + 80), since: 0 });
  };
  const visit = {
    Atrule(node) {
      const prelude = node.prelude ? csstree.generate(node.prelude) : "";
      add([[`@${node.name}`, atRules[node.name]?.__compat]], prelude);
      if (node.name === "media") add(mediaParts(prelude), prelude);
    },
    NestingSelector() { add([["nesting", selectors.nesting.__compat]], "&"); },
    PseudoClassSelector(node) { add([[`:${node.name}${node.children ? "()" : ""}`, selectors[node.name]?.__compat]], csstree.generate(node)); },
    PseudoElementSelector(node) { add([[`::${node.name}`, selectors[node.name]?.__compat]], csstree.generate(node)); },
    Rule(node) {
      const at = csstree.generate(node.prelude);
      const decls = node.block.children.toArray().filter((d) => d.type === "Declaration");
      for (const decl of decls) {
        const { parts, value, older } = declarationParts(decl, decls);
        add(parts, at);
        if (!older.some((d) => !valueParts(d).some(isNew))) add(value, `${at} { ${csstree.generate(decl)} }`);
      }
    },
  };
  csstree.walk(csstree.parse(text, { parseCustomProperty: true, onParseError: unread }), {
    enter(node) {
      if (node.type === "Atrule" && (node.name === "supports" || node.name === "font-face")) return this.skip;
      visit[node.type]?.(node);
      return undefined;
    },
  });
  return found;
}

const { builtins, classes, regular_expressions: regex } = bcd.javascript;
/** The language's own methods whose name no older builtin has: name -> version. */
const METHODS = new Map();
for (const owner of ["Array", "TypedArray", "String", "Object", "Map", "Set", "Promise", "RegExp", "Date"].map((name) => builtins[name])) {
  for (const [name, m] of Object.entries(owner)) {
    if (name === "__compat" || !m.__compat || name.includes("_")) continue;
    METHODS.set(name, Math.min(METHODS.get(name) ?? Infinity, since(m.__compat)));
  }
}

const own = (table, name) => (Object.hasOwn(table, name) ? table[name] : undefined);

/** What a regular expression needs, as [name, compat]. */
function regexParts({ pattern, flags }) {
  return [
    [/\(\?<[=!]/.test(pattern), "lookbehind", regex.lookbehind_assertion],
    [flags.includes("v"), "regex flag v", builtins.RegExp.unicodeSets],
    [flags.includes("d"), "regex flag d", builtins.RegExp.hasIndices],
  ].filter(([uses]) => uses).map(([, name, feature]) => [name, since(feature.__compat)]);
}

/** What a call or a `new` needs. */
function callParts({ callee: c }) {
  if (c.type === "Identifier") return [[`${c.name}()`, since((own(builtins, c.name) ?? own(bcd.api, c.name))?.__compat)]];
  if (c.type !== "MemberExpression" || c.computed) return [];
  const { name } = c.property;
  const fixed = c.object.type === "Identifier" && own(own(builtins, c.object.name) ?? {}, name);
  if (fixed) return [[`${c.object.name}.${name}()`, since(fixed.__compat)]];
  const dom = own(DOM_CALLS, name);
  return [[`.${name}()`, dom ? since(bcd.api[dom][name].__compat) : METHODS.get(name)]];
}

const JS_PARTS = {
  StaticBlock: () => [["static block", since(classes.static.initialization_blocks?.__compat ?? classes.static.__compat)]],
  Literal: (n) => (n.regex ? regexParts(n.regex) : []),
  CallExpression: callParts,
  NewExpression: callParts,
};

export function scanJs(text, least) {
  const found = [];
  full(acorn.parse(text, { ecmaVersion: "latest", sourceType: "module" }), (n) => {
    for (const [name, v] of JS_PARTS[n.type]?.(n) ?? []) {
      if ((v ?? 0) > least) found.push({ name: `js ${name}`, at: text.slice(n.start, n.start + 100).replace(/\s+/g, " "), since: v });
    }
  });
  return found;
}

/** The uses ALLOWED does not cover, and its entries nothing needs any more. */
export function judge(found, allowed = ALLOWED) {
  const uses = new Map();
  for (const f of found) uses.set(f.name, [...(uses.get(f.name) ?? []), f]);
  const entry = (name) => name.replace(/: .*$/, "");
  const covered = (name, u) => {
    const a = own(allowed, entry(name));
    return a !== undefined && u.length <= (a.max ?? Infinity) && u.every((f) => !a.in || (f.file ?? "").endsWith(a.in));
  };
  const used = new Set([...uses.keys()].map(entry));
  return { refused: [...uses].filter(([name, u]) => !covered(name, u)), unused: Object.keys(allowed).filter((name) => !used.has(name)) };
}

/** What one built file holds that is too new; an .html page's own styles and scripts. */
function scanFile(name, text, least) {
  if (name.endsWith(".css")) return scanCss(text, least);
  if (name.endsWith(".js")) return scanJs(text, least);
  const inside = (re) => [...text.matchAll(re)].map((m) => m[1]);
  return [...inside(/<style[^>]*>([\s\S]*?)<\/style>/g).flatMap((css) => scanCss(css, least)),
    ...inside(/<script(?![^>]*(?:src=|json))[^>]*>([\s\S]*?)<\/script>/g).flatMap((js) => scanJs(js, least))];
}

function report({ refused, unused }, least) {
  for (const [name, uses] of refused) {
    const from = uses[0].since === Infinity ? "in no iOS yet" : `new in iOS ${uses[0].since}`;
    console.error(`${name}: ${from}, used ${uses.length} time(s); the app installs on ${least}`);
    for (const u of uses.slice(0, 3)) console.error(`    ${u.file}: ${u.at}`);
  }
  for (const name of unused) console.error(`${name}: allowed, but nothing uses it; take it off the list`);
}

function main() {
  const dist = path.resolve(process.argv[2] ?? path.join(WEB, "dist"));
  const least = deploymentTarget(fs.readFileSync(path.join(WEB, "ios/App/App.xcodeproj/project.pbxproj"), "utf8"));
  const files = fs.readdirSync(dist, { recursive: true }).filter((name) => /\.(css|js|html)$/.test(name));
  if (files.length === 0) throw new Error(`no built files in ${dist}: run npm run build`);
  const verdict = judge(files.flatMap((file) => scanFile(file, fs.readFileSync(path.join(dist, file), "utf8"), least).map((f) => ({ ...f, file }))));
  report(verdict, least);
  if (verdict.refused.length + verdict.unused.length > 0) process.exit(1);
  console.log(`${files.length} built files hold nothing iOS ${least} cannot do without`);
}
if (process.argv[1] === fileURLToPath(import.meta.url)) main();
