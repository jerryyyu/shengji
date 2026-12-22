import { describe, expect, it } from "vitest";
import { SLOTS, boardScale, edgeOf, hitArea } from "./slots";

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
    expect(hitArea(SLOTS.R.hit, [715, 60, 52, 52], 1)).toEqual([711, 56, 60, 60]);
  });

  it("a phone draws a board at its own size, a larger table up to 1.6", () => {
    expect([375, 430, 500, 761, 1100].map(boardScale)).toEqual([1, 1, 1, 1.6, 1.6]);
  });
});
