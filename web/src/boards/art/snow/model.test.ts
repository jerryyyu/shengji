// The snow is the approved prototype's: its state at a level and a time is one
// number there and here, whatever draws it.
import { describe, expect, it } from "vitest";
import { COLUMNS, DT, In, Snow } from "./model";

/** By level: the prototype's state at each of `AT` ms into the shake. */
const AT = [100, 300, 400, 600, 900, 1200, 1700, 2400, 3000, 3490];
const PROTOTYPE = [
  [4216635461, 2218476572, 469115348, 3759679987, 1080596037, 4239304750, 1420296281, 2565939160, 2513899399, 4187887934],
  [3726949621, 50347135, 577195290, 1760009400, 2352716916, 943402742, 3173805036, 834062909, 561040205, 212340959],
  [1568878757, 3788088206, 524848434, 2357401298, 2408587343, 1993923154, 1985110401, 2280251034, 2029589668, 2531572505],
  [1847215957, 1587559404, 2609723606, 2300397670, 2724751462, 982896257, 2195639133, 3645208447, 2493446589, 369127498],
  [543408485, 2748973390, 2738277309, 451132262, 2370281843, 1506388925, 4138005091, 624088421, 624088421, 624088421],
];

/** The state as one number. */
function state(snow: Snow): number {
  let h = 2166136261;
  const mix = (v: number) => { h = Math.imul(h ^ (Math.round(v * 1000) | 0), 16777619) >>> 0; };
  for (const p of snow.flakes) {
    mix(p.is);
    if (p.is === In.air) for (const v of [p.x, p.y, p.left]) mix(v);
  }
  for (let c = 0; c < COLUMNS; c += 3) mix(snow.top[c]);
  return h;
}

describe("the snow in the globe", () => {
  it.each(PROTOTYPE.map((numbers, level) => [level, numbers] as const))("from level %i goes as the prototype's does", (level, numbers) => {
    const snow = new Snow(level);
    expect(AT.map((ms) => {
      while (snow.t + DT <= ms / 1000 + 1e-6) snow.step();
      return state(snow);
    })).toEqual(numbers);
  });

  it("only ever rises, and is all gone after the shake that empties it", () => {
    const [fills, empties] = [new Snow(2), new Snow(4)];
    let lowest = Infinity;
    for (let n = 0; n < 210; n++) {
      fills.step();
      empties.step();
      const top = Math.min(...fills.top);
      expect(top).toBeLessThanOrEqual(lowest);
      lowest = top;
    }
    expect([empties.next, empties.flakes.filter((p) => p.is === In.air).length]).toEqual([0, 0]);
  });
});
