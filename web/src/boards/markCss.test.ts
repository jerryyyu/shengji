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

it("is painted about the board's centre in each script, and each character again, warm, over its own", () => {
  const [mark, ...warm] = [part("mark"), part("warm0"), part("warm1")];
  expect([mark, ...warm].map((p) => p.at)).toEqual(["centre", "centre", "centre"]);
  const [x, y, w, h] = mark.box;
  expect([x + w / 2, y + h / 2]).toEqual([0, 0]);
  expect(mark.words).toMatchObject({ text: { en: "升级", zh: "升级", hant: "升級" } });
  expect(warm.map((p) => [p.box, p.words?.text, p.words?.only])).toEqual([[mark.box, mark.words?.text, 0], [mark.box, mark.words?.text, 1]]);
});

it("is as bright under the lit lamp as one number says, which the lamp's acts end and begin on, and unlit shows only the faint one", () => {
  const { lit, dark } = lamp.states;
  const strength = lit.pose["warm0"]?.opacity;
  expect(strength).toBeGreaterThan(0);
  expect(strength).toBeLessThanOrEqual(1);
  for (const id of ["warm0", "warm1"]) {
    const [on, off] = [lamp.acts["on"].rows[id], lamp.acts["off"].rows[id]] as (readonly Row[])[];
    expect([lit.pose[id]?.opacity, last(on), off[0][2], last(off), dark.pose[id]?.opacity]).toEqual([strength, strength, strength, 0, 0]);
  }
  expect([lit.pose["mark"], dark.pose["mark"]]).toEqual([undefined, undefined]);
});

it("lies on felt that is the table's own, with a weave pressed in and no colour or shade of its own; none under Increase Contrast", () => {
  const index = readFileSync(new URL("../index.css", import.meta.url), "utf8");
  const felt = /\n\.felt \{[^}]*background:\s*(radial-gradient[^;]*);\s*box-shadow: ([^;]*);/.exec(index)!;
  const cloth = /\.board\[data-cloth\] \{\s*background: var\(--board-cloth\)[^,]*,\s*(radial-gradient[^;]*);\s*background-blend-mode: soft-light, normal;\s*box-shadow: ([^;]*);/.exec(css)!;
  expect(cloth.slice(1)).toEqual(felt.slice(1));
  expect(css).toMatch(/@media \(prefers-contrast: more\), \(forced-colors: active\) \{\s*\.board\[data-cloth\] \{ background: none; box-shadow: none; \}\s*\.board-cloth \{ display: none; \}/);
});

it("stands about the centre every board's art does, at every size, with no rule of its own for a phase, a seat or the lamp", () => {
  for (const table of [".table-screen { --board-mid:", ".phone-landscape .table-screen {\n", ".tablet-table .table-screen { --board-mid:"]) expect(css).toContain(table);
  expect(css).not.toMatch(/\.table-screen(\[data-board\]|:not\(\[data-board\]\))[^{]*\{[^}]*--board-mid/);
  expect(css).not.toMatch(/data-lamp|data-mark|phase-|\.declaration/);
});

it("is the only mark on its table: the styles hide and restore no plain one, which a table with a board never draws (TrickArea)", () => {
  expect(css).not.toMatch(/\.table-emblem \{[^}]*(opacity|display|visibility)/);
});

it("lies under Classic Felt's tags, which are solid there as a phone's are", () => {
  for (const tag of [".lead-tag", ".declare-tag"]) {
    expect(css).toContain(`.table-screen:not([data-board]) .board-host ~ .trick-area ${tag} { background: rgba(var(--felt-ink-rgb), 0.78);`);
  }
});
