// @vitest-environment node
/// <reference types="node" />
// Classic Felt's mark where a rule of its own places it: large and under the
// plays on a tablet held sideways and on desktop, with nothing of it that would
// look wrong beside a card, and through a phone's deal and declaring.
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { TABLET_UPRIGHT } from "../phoneLayout";

const read = (rel: string) => readFileSync(new URL(rel, import.meta.url), "utf8");
/** The body of the first rule for `selector` after `from` in `css`. */
const rule = (css: string, selector: string, from = 0) => {
  const at = css.indexOf(`${selector} {`, from);
  return at < 0 ? "" : css.slice(css.indexOf("{", at) + 1, css.indexOf("}", at));
};

it("is 90 units tall there whatever lies on it, and the upright tablet takes the same size from that rule", () => {
  const css = read("../index.css");
  const tablet = css.indexOf("\n.tablet-table {");
  const upright = css.indexOf("orientation: portrait", tablet);
  expect(tablet).toBeGreaterThan(0);
  expect(rule(css, ".table-emblem", tablet)).toMatch(/font-size: calc\(90 \* var\(--u\)\);\s*$/);
  expect(rule(css, ".table-emblem", upright)).not.toContain("font-size");
});

it("glows only at its own edges there, as bright as a phone's, and the tags that lie over it are solid, on Classic Felt alone", () => {
  const css = read("./boards.css");
  // every tablet table but the upright one, by the layout's own words for that: a shorter upright window has the wide cross
  const at = css.indexOf(`@media not all and ${TABLET_UPRIGHT} {`);
  const sideways = css.slice(at, css.indexOf("\n}", at));
  expect(at).toBeGreaterThan(0);
  // one shadow, a thirtieth of the mark's height or so: a phone's reaches half an em, past a card's edge
  expect(sideways).toMatch(/\.tablet-table \.board-host\[data-lamp\] ~ \.trick-area \.table-emblem::after \{ text-shadow: 0 0 0\.0\d+em rgba\(var\(--lamp-glow-rgb\), [\d.]+\); \}/);
  expect(sideways).toContain('.tablet-table .board-host[data-lamp="lit"] ~ .trick-area .table-emblem::after { opacity: 1; }');
  for (const tag of [".lead-tag", ".declare-tag"]) {
    expect(sideways).toContain(`.tablet-table .board-host[data-lamp] ~ .trick-area ${tag} { background: rgba(var(--felt-ink-rgb), 0.78);`);
  }
});

it("stays through a phone's deal and declaring on Classic Felt, either side of the deck, and goes for a declaration that takes the middle", () => {
  const css = read("./boards.css");
  // a table with the lamp on it, lit or dark: no other table is given a mark in these phases
  const lamp = ".board-host[data-lamp] ~ .trick-area";
  // the table alone draws none there: without the lamp's styles nothing stands under the deck
  expect(read("../index.css")).toContain(":is(.phase-deal, .phase-declare) .table-emblem { display: none; }");
  expect(rule(css, `.phone-landscape :is(.phase-deal, .phase-declare) ${lamp} .table-emblem`)).toContain("display: block;");
  const dealt = rule(css, `.phone-landscape .phase-deal ${lamp} .table-emblem`);
  // as far apart as the deck is wide and a gap each side, about the same middle, on one line
  expect(dealt).toContain("letter-spacing: calc(var(--trick-cw) + 28px); text-indent: calc(var(--trick-cw) + 28px); white-space: nowrap;");
  const gone = css.indexOf(`.phone-landscape ${lamp}:has(.declaration:is(.pos-top, .pos-bottom)) .table-emblem { display: none; }`);
  expect(gone).toBeGreaterThan(css.indexOf(`.phone-landscape :is(.phase-deal, .phase-declare) ${lamp} .table-emblem`));
  expect(css).not.toMatch(/:not\(\[data-board\]\)[^{]*\.(table-emblem|lead-tag|declare-tag)/);
});
