// Reads design tokens out of tokens.css text, for the tests that check CSS
// source without a browser: contrast from the token values, a rule's colour
// after its var() references are filled in, the TS mirrors held equal.

/** Every `--name: value;` declared in the first `:root { … }` block of `css`. */
export function cssTokens(css: string): Record<string, string> {
  const text = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const start = text.indexOf(":root {");
  if (start < 0) throw new Error("no :root block");
  let depth = 0;
  let end = start;
  for (let i = text.indexOf("{", start); i < text.length; i++) {
    if (text[i] === "{") depth++;
    else if (text[i] === "}" && --depth === 0) { end = i; break; }
  }
  const out: Record<string, string> = {};
  for (const m of text.slice(start, end).matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) out[m[1]] = m[2].trim().replace(/\s+/g, " ");
  return out;
}

/** `css` with each `var(--name)` that `tokens` defines replaced by its value,
 *  repeatedly, so a token built from another token resolves too. A var()
 *  with a fallback, or of a name `tokens` lacks, is left as written. */
export function resolveVars(css: string, tokens: Record<string, string>): string {
  let out = css;
  for (let i = 0; i < 8; i++) {
    const next = out.replace(/var\((--[\w-]+)\)/g, (all, name: string) => tokens[name] ?? all);
    if (next === out) return out;
    out = next;
  }
  return out;
}
