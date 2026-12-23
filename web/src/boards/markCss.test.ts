// @vitest-environment node
/// <reference types="node" />
// Classic Felt's mark, 升级, is its board's centre art: painted once about the
// centre every board's art stands about, lit by the lamp as far as one number
// says, with no rule that moves, hides or resizes it.
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import classic from "./art/classic";
import type { Row } from "./types";

const css = readFileSync(new URL("./boards.css", import.meta.url), "utf8");
const lamp = classic.widgets.find((w) => w.slot === "E")!;
const part = (id: string) => lamp.parts.find((p) => p.id === id)!;
const last = (rows: unknown) => (rows as readonly Row[]).at(-1)![2];

it("is painted twice in one box about the board's centre, in each script: faint, and warm over it", () => {
  const [mark, warm] = [part("mark"), part("warm")];
  expect([mark.at, warm.at, warm.box]).toEqual(["centre", "centre", mark.box]);
  const [x, y, w, h] = mark.box;
  expect([x + w / 2, y + h / 2]).toEqual([0, 0]);
  expect([mark.words?.text, warm.words?.text]).toEqual([{ en: "升级", zh: "升级", hant: "升級" }, mark.words?.text]);
  expect([mark.words?.glow, typeof warm.words?.glow]).toEqual([undefined, "string"]);
});

it("is as bright under the lit lamp as one number says, which the lamp's acts end and begin on, and unlit shows only the faint one", () => {
  const { lit, dark } = lamp.states;
  const strength = lit.pose["warm"]?.opacity;
  expect(strength).toBeGreaterThan(0);
  expect(strength).toBeLessThanOrEqual(1);
  expect([last(lamp.acts["on"].rows["warm"]), (lamp.acts["off"].rows["warm"] as readonly Row[])[0][2], last(lamp.acts["off"].rows["warm"])]).toEqual([strength, strength, 0]);
  expect([dark.pose["warm"]?.opacity, lit.pose["mark"], dark.pose["mark"]]).toEqual([0, undefined, undefined]);
});

it("stands about the centre every board's art does, at every size, with no rule of its own for a phase, a seat or the lamp", () => {
  for (const table of [".table-screen { --board-mid:", ".phone-landscape .table-screen {\n", ".tablet-table .table-screen { --board-mid:"]) expect(css).toContain(table);
  expect(css).not.toMatch(/\.table-screen(\[data-board\]|:not\(\[data-board\]\))[^{]*\{[^}]*--board-mid/);
  expect(css).not.toMatch(/data-lamp|data-mark|phase-|\.declaration/);
});

it("takes the place of the plain mark a table without a board draws, which comes back where the board is not drawn", () => {
  const hides = ".board-host ~ .trick-area .table-emblem { opacity: 0; }";
  const back = ".board-host ~ .trick-area .table-emblem { opacity: 1; }";
  expect(css).toContain(hides);
  for (const media of ["@media (prefers-contrast: more) {", "@media (forced-colors: active) {"]) {
    const at = css.indexOf(media);
    expect(at).toBeGreaterThan(css.indexOf(hides));
    expect(css.slice(at, css.indexOf("\n}", at))).toContain(`.board-host { display: none; }\n  ${back}`);
  }
});

it("lies under Classic Felt's tags, which are solid there as a phone's are", () => {
  for (const tag of [".lead-tag", ".declare-tag"]) {
    expect(css).toContain(`.table-screen:not([data-board]) .board-host ~ .trick-area ${tag} { background: rgba(var(--felt-ink-rgb), 0.78);`);
  }
});
