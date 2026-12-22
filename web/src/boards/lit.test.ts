// The window props that light with the lanterns or the sign.
import { describe, expect, it } from "vitest";
import market from "./art/market";
import newyear from "./art/newyear";
import { LIT_IDS } from "./art/lit";
import type { BoardArt, Row } from "./types";

const lights = (art: BoardArt) => {
  const widget = art.widgets.find((w) => "light" in w.acts);
  if (!widget) throw new Error("nothing lights here");
  return widget;
};
const span = (rows: unknown) => { const r = rows as readonly Row[]; return [r[0][0], r[r.length - 1][0], r[0][2], r[r.length - 1][2]]; };

describe.each([
  ["New Year Courtyard", newyear, [[1750, 2050], [1960, 2260], [2170, 2470], [2380, 2680]], [[0, 160], [50, 210], [100, 260], [150, 310]]],
  ["Night Market", market, [[2050, 2310], [2280, 2540], [2510, 2770], [2740, 3000]], [[0, 150], [60, 210], [120, 270], [180, 330]]],
] as const)("%s", (_, art, on, off) => {
  const { acts, parts, states } = lights(art);
  it("lights its four props one after another, clockwise, once the middle is lit", () => {
    expect(LIT_IDS.map((id) => span(acts.light.rows[id]))).toEqual(on.map((t) => [...t, 0, 1]));
    expect(LIT_IDS.map((id) => span(acts.douse.rows[id]))).toEqual(off.map((t) => [...t, 1, 0]));
  });

  it("keeps them dark or lit with the rest, each over the still prop in its window", () => {
    expect(LIT_IDS.map((id) => [states.dark.pose[id].opacity, states.lit.pose[id]])).toEqual(LIT_IDS.map(() => [0, undefined]));
    const boxes = LIT_IDS.map((id) => parts.find((p) => p.id === id)?.box.slice(0, 2));
    expect(boxes).toEqual([[-152, -108], [104, -108], [104, 66], [-152, 66]]);
  });
});
