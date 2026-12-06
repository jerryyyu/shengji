// @vitest-environment node
/// <reference types="node" />
// Holds the app's look to the tokens in tokens.css (docs/design/VISUAL.md
// section 2): no colour is written as a literal outside it, radii come from
// the --r-* scale, a drop shadow is a named elevation, a UI duration is a
// --dur-* token, every var() names a property something declares, and the
// guides' TS mirror equals the CSS.
import { describe, expect, it } from "vitest";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { cssTokens, resolveVars } from "./cssTokens";
import { TOK } from "./tokens";

const SRC = fileURLToPath(new URL(".", import.meta.url));
const walk = (dir: string): string[] => readdirSync(dir).flatMap((n) => {
  const p = join(dir, n);
  return statSync(p).isDirectory() ? walk(p) : [p];
});
const FILES = walk(SRC).map((p) => relative(SRC, p).split("\\").join("/"));
const read = (rel: string) => readFileSync(join(SRC, rel), "utf8");
const TOKENS_CSS = read("tokens.css");
const TOKENS = cssTokens(TOKENS_CSS);

// Files whose colours are art or a third party's, not the app's chrome: card
// faces and backs (drawn as SVG in TS), the companions and their palettes,
// Google's sign-in mark, and two developer-only pages that never ship a
// player-facing screen.
const ART = [/^companion\//, /(^|\/)cards\.ts$/, /^components\/GoogleSignIn\.tsx$/, /^nearbyDebug\.tsx$/, /^offline\/server\/nearby\/spike\.ts$/];
const isTest = (f: string) => /\.test\.tsx?$/.test(f) || f.includes("__");
const CSS = FILES.filter((f) => f.endsWith(".css") && f !== "tokens.css" && !ART.some((re) => re.test(f)));
const TS = FILES.filter((f) => /\.tsx?$/.test(f) && !isTest(f) && f !== "tokens.ts" && !ART.some((re) => re.test(f)));

const stripComments = (css: string) => css.replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, " "));
/** `css` with the forced-colors block blanked: it names system colours, never the app's. */
const withoutForced = (css: string) => {
  const at = css.indexOf("@media (forced-colors: active)");
  if (at < 0) return css;
  let depth = 0;
  for (let i = css.indexOf("{", at); i < css.length; i++) {
    if (css[i] === "{") depth++;
    else if (css[i] === "}" && --depth === 0) return css.slice(0, at) + css.slice(at, i + 1).replace(/[^\n]/g, " ") + css.slice(i + 1);
  }
  return css;
};
/** `value` split at top-level `sep` (outside parentheses). */
const split = (value: string, sep: RegExp) => {
  const out: string[] = [];
  let depth = 0, cur = "";
  for (const ch of value) {
    if (ch === "(") depth++;
    if (ch === ")") depth--;
    if (depth === 0 && sep.test(ch)) { if (cur.trim()) out.push(cur.trim()); cur = ""; } else cur += ch;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
};
const lineOf = (text: string, index: number) => text.slice(0, index).split("\n").length;
/** Every `prop: value` in `css` whose property matches `prop`, with its file line. */
const decls = (css: string, prop: RegExp) =>
  [...css.matchAll(/([\w-]+)\s*:\s*([^;{}]+)/g)].filter((m) => prop.test(m[1])).map((m) => ({ value: m[2].trim(), line: lineOf(css, m.index!) }));

/** A hex colour, or an rgb()/rgba() written with numbers rather than a token's triplet. */
const LITERAL = /#[0-9a-fA-F]{3,8}\b|rgba?\((?![^)]*var\()[^)]*\)/g;

describe("colours", () => {
  it.each(CSS)("%s writes every colour as a token", (f) => {
    const css = withoutForced(stripComments(read(f)));
    const found = [...css.matchAll(LITERAL)].map((m) => `${f}:${lineOf(css, m.index!)} ${m[0]}`);
    expect(found).toEqual([]);
  });

  it("no TS or TSX source outside the art writes a colour literal in a string", () => {
    const found: string[] = [];
    for (const f of TS) {
      const src = read(f);
      for (const m of src.matchAll(/["'`][^"'`\n]*?(#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|rgba?\(\s*\d)/g)) found.push(`${f}:${lineOf(src, m.index!)} ${m[1]}`);
    }
    expect(found).toEqual([]);
  });

  it("tokens.css is the one place a :root colour is declared", () => {
    for (const f of CSS) expect(stripComments(read(f)), f).not.toMatch(/:root\s*\{[^}]*#[0-9a-fA-F]{3,8}/);
  });
});

describe("radii", () => {
  // the scale, a circle, square, a corner that follows its box (calc), and
  // hairline details too small for a step (a grab bar's 3px, a 1px tick)
  const OK = /^(?:var\(--(?:r-[\w-]+|ctl-r)\)|calc\(.*\)|50%|0|inherit|1px|1\.5px|3px)$/;
  // corners within 2px of a step, kept as written so this change draws the
  // same pixels; a later change snaps them (VISUAL.md "Decisions")
  const SNAP_PENDING = new Set(["4px", "5px", "7px", "8px", "9px", "12px", "16px"]);
  it.each(CSS)("%s draws its corners from the --r-* scale", (f) => {
    const css = stripComments(read(f));
    const bad = decls(css, /^border(?:-[a-z]+)?-radius$/)
      .flatMap(({ value, line }) => split(value, /\s/).filter((v) => !OK.test(v) && !SNAP_PENDING.has(v)).map((v) => `${f}:${line} ${v}`));
    expect(bad).toEqual([]);
  });
});

describe("shadows", () => {
  it.each(CSS)("%s draws a drop shadow only as a named elevation", (f) => {
    const css = stripComments(read(f));
    const bad: string[] = [];
    for (const { value, line } of decls(css, /^box-shadow$/)) {
      const layers = split(value, /,/);
      // black under an offset is depth; insets are vignettes and the lobby
      // preview's calc() shadows are part of its scaled felt
      for (const l of layers) if (l.includes("--black-rgb") && !/^inset\b/.test(l) && !l.includes("calc(")) bad.push(`${f}:${line} ${l}`);
    }
    expect(bad).toEqual([]);
  });

  it("every elevation token is a black drop shadow", () => {
    for (const [n, v] of Object.entries(TOKENS).filter(([k]) => /^--(?:elev-|shadow-|knob)/.test(k) && !k.startsWith("--shadow-appcard"))) {
      expect(v, n).toMatch(/^0 -?\d+px \d+px rgba\(var\(--black-rgb\), 0?\.\d+\)$/);
    }
  });
});

describe("durations", () => {
  it.each(CSS)("%s times every UI transition with a --dur-* token", (f) => {
    const css = stripComments(read(f));
    const bad: string[] = [];
    for (const { value, line } of decls(css, /^(?:transition|animation)(?:-duration|-delay)?$/)) {
      // loops (a spinner, a pulse) keep their own period
      if (/\binfinite\b/.test(value)) continue;
      const bare = value.replace(/calc\([^()]*(?:\([^()]*\)[^()]*)*\)/g, "").replace(/var\([^()]*\)/g, "");
      for (const m of bare.matchAll(/(?<![\w.-])(\d*\.?\d+)(ms|s)\b/g)) {
        const ms = Number(m[1]) * (m[2] === "s" ? 1000 : 1);
        if (ms > 0.01 && ms < 1000) bad.push(`${f}:${line} ${m[0]}`);
      }
    }
    expect(bad).toEqual([]);
  });
});

describe("custom properties", () => {
  it("every var() in the app's CSS names a property declared somewhere", () => {
    const all = FILES.filter((f) => f.endsWith(".css")).map(read).join("\n");
    const declared = new Set([...all.matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]));
    // properties the code sets on elements at run time
    for (const f of FILES.filter((x) => /\.tsx?$/.test(x) && !isTest(x))) {
      for (const m of read(f).matchAll(/["'`](--[\w-]+)["'`]/g)) declared.add(m[1]);
    }
    const missing = new Set<string>();
    for (const f of [...CSS, "tokens.css"]) {
      for (const m of stripComments(read(f)).matchAll(/var\((--[\w-]+)\s*\)/g)) if (!declared.has(m[1])) missing.add(`${f} ${m[1]}`);
    }
    expect([...missing]).toEqual([]);
  });

  it("each token is declared once in tokens.css's :root", () => {
    const root = TOKENS_CSS.slice(TOKENS_CSS.indexOf(":root {"), TOKENS_CSS.indexOf("\n}\n"));
    const names = [...stripComments(root).matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]);
    expect(names.filter((n, i) => names.indexOf(n) !== i)).toEqual([]);
  });

  it("each -rgb triplet is three channels, and its role's hex where both exist", () => {
    for (const [n, v] of Object.entries(TOKENS).filter(([k]) => k.endsWith("-rgb"))) {
      expect(v, n).toMatch(/^\d{1,3}, \d{1,3}, \d{1,3}$/);
      const hex = TOKENS[n.slice(0, -4)];
      if (hex && /^#[0-9a-f]{6}$/i.test(hex)) {
        const rgb = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(", ");
        expect(v, n).toBe(rgb);
      }
    }
  });
});

describe("the guides' mirror", () => {
  it("tokens.ts holds each value equal to its token in tokens.css", () => {
    const kebab = (k: string) => `--${k.replace(/[A-Z]|\d+/g, (c) => `-${c.toLowerCase()}`)}`;
    for (const [k, v] of Object.entries(TOK)) {
      const css = TOKENS[kebab(k)];
      expect(css, kebab(k)).toBeDefined();
      expect(resolveVars(css!, TOKENS), kebab(k)).toBe(v);
    }
  });
});
