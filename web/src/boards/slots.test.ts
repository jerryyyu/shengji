import { describe, expect, it } from "vitest";
import { SLOTS, boardScale, edgeOf, fitAmong, hitArea } from "./slots";
import type { Box } from "./types";

describe("where a widget stands", () => {
  it("from a safe edge, or from the middle of the trick cross at any width", () => {
    expect(edgeOf(SLOTS.R, 52, 1)).toEqual({ edge: "right", at: "calc(var(--safe-r, 0px) + 30px)" });
    expect(edgeOf(SLOTS.L, 44, 1.5)).toEqual({ edge: "left", at: "calc(var(--safe-l, 0px) + 73.5px)" });
    expect(edgeOf({ ...SLOTS.E, side: "centre", x: 177 }, 44, 1)).toEqual({ edge: "left", at: "calc(50% + 155px)" });
  });

  it("one placed from the middle stays clear of the right edge on a narrow table", () => {
    expect(edgeOf({ ...SLOTS.E, side: "centre", x: 177, inFrom: 100 }, 44, 1.5)).toEqual({ edge: "left", at: "min(50% + 232.5px, 100% - var(--safe-r, 0px) - 216px)" });
  });

  it("its touch area is about the same middle as its drawing", () => {
    expect(hitArea(SLOTS.R.hit, [715, 46, 52, 52], 1)).toEqual([711, 44, 60, 56]);
  });

  it("a phone draws a board at its own size, a larger table up to 1.6", () => {
    expect([375, 430, 500, 761, 1100].map(boardScale)).toEqual([1, 1, 1, 1.6, 1.6]);
  });
});

describe("among the table's controls", () => {
  const { x, y, hit: [w, h] } = SLOTS.R;
  /** The top right slot's touch area on a phone `wide`, `safe` in from its right edge. */
  const area = (wide: number, safe: number): Box => [wide - safe - x - w / 2, y - h / 2, w, h];
  const header = (wide: number, safe: number): Box[] => [[wide - safe - 88, 6, 40, 32], [wide - safe - 40, 6, 36, 32]];

  it.each([
    [844, 47, 104], [844, 59, 104], [844, 0, 101], [852, 59, 106], [874, 62, 110], [932, 59, 120], [667, 0, 104],
  ])("on a %i px phone the top right slot fits between the header and the name card while a hand is dealt", (wide, safe, card) => {
    const seat: Box = [wide - safe - 108, card, 100, 32];
    expect(fitAmong(area(wide, safe), [...header(wide, safe), seat])).toEqual({ k: 1, y: y - h / 2 });
  });

  it("where a browser's toolbar takes the height it shrinks to the room there is, before it is left out", () => {
    const at = area(852, 59);
    expect(fitAmong(at, [...header(852, 59), [687, 80, 98, 32]])).toEqual({ k: 0.75, y: 38 });
    expect(fitAmong(at, [...header(852, 59), [687, 60, 98, 200]])).toBeNull();
  });

  it("moves aside at its full size where it can, by its own height at most", () => {
    const at: Box = [500, 0, 56, 90];
    expect(fitAmong(at, [[400, 12, 130, 36]])).toEqual({ k: 1, y: 48 });
    expect(fitAmong(at, [[400, 12, 130, 36], [540, 60, 40, 400]])).toBeNull();
    expect(fitAmong(at, [[0, 0, 499, 400]])).toEqual({ k: 1, y: 0 });
  });
});
