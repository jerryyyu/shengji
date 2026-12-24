// Ink-wash Mountains: the brush lets its drops go where they are drawn, however small its slot is.
import { describe, expect, it } from "vitest";
import art from "./art/inkwash";
import { WINDOWS } from "./slots";
import type { Place } from "./types";

const brush = art.widgets.find((w) => w.slot === "R")!;
const partOf = (id: string) => brush.parts.find((p) => p.id === id)!;
/** A phone's table, its middle where it is from the brush's slot, whose own px are `k` of the table's. */
const placeAt = (k: number): Place => {
  const [cx, cy] = [-293, 104];
  return { felt: [-715 / k, -46 / k, 844 / k, 390 / k], centre: [cx / k, cy / k], window: (id) => [(cx + WINDOWS[id][0]) / k, (cy + WINDOWS[id][1]) / k] };
};
/** Where the brush's tip is `ms` into the act, from the middle of the table in the table's own px. */
function tipAt(ms: number, k: number): number[] {
  const rows = brush.acts["paint"].rows["brush"];
  const place = placeAt(k);
  const row = (typeof rows === "function" ? rows(place) : rows).find(([at]) => at === ms);
  const by = row?.[1]?.match(/^translate\((-?[\d.]+)px, (-?[\d.]+)px\)/);
  if (!by) throw new Error(`no row at ${ms}`);
  return [0, 1].map((n) => (partOf("brush").origin![n] + Number(by[n + 1]) - place.centre[n]) * k);
}

describe.each([1, 0.75, 0.63])("with its slot drawn at %s of its size", (k) => {
  it("the tip is over the summit, straight above the drop it lets go", () => {
    const [x, y] = partOf("drop").origin!;
    // a drop swells 270 ms before it lands, and is let go at 150
    for (const [ms, above] of [[680, 5], [710, 5], [830, 2.4], [1570, 5], [1690, 2.4], [2450, 5], [2570, 2.4]]) {
      const [tx, ty] = tipAt(ms, k);
      expect([ms, Math.abs(tx - x) < 0.1, Math.abs(y - ty - above) < 0.1]).toEqual([ms, true, true]);
    }
  });

  it("it leaves from the inkstone and comes back to it", () => {
    const rows = brush.acts["paint"].rows["brush"];
    const all = typeof rows === "function" ? rows(placeAt(k)) : rows;
    expect([all[0][1], all[all.length - 1][1]]).toEqual(Array(2).fill(brush.states["painted"].pose["brush"].transform));
  });
});
