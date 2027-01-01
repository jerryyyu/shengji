import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LEARNED_TABLES, LEARNED_TAPS, satAt, sparked, tapped } from "./cues";

beforeEach(() => localStorage.clear());
afterEach(() => vi.restoreAllMocks());
const times = (n: number, f: (i: number) => void) => { for (let i = 0; i < n; i++) f(i); };

describe("a widget's spark", () => {
  it("goes after a few taps on that widget, and on no other", () => {
    times(LEARNED_TAPS - 1, () => tapped("koi", "R"));
    expect(sparked("koi", "R")).toBe(true);
    tapped("koi", "R");
    expect([sparked("koi", "R"), sparked("koi", "E"), sparked("market", "R")]).toEqual([false, true, true]);
  });

  it("goes from the whole board after ten tables, one drawn again counting once", () => {
    times(LEARNED_TABLES, (i) => times(3, () => satAt("market", `T${i}`)));
    expect(sparked("market", "E")).toBe(true);
    satAt("market", "another");
    expect([sparked("market", "E"), sparked("market", "R"), sparked("koi", "R")]).toEqual([false, false, true]);
  });

  it("stays where the device keeps nothing, or something unreadable", () => {
    localStorage.setItem("shengji.boardCues", "null");
    expect(sparked("koi", "R")).toBe(true);
    localStorage.setItem("shengji.boardCues", "{");
    expect(sparked("koi", "R")).toBe(true);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    times(LEARNED_TAPS, () => tapped("koi", "R"));
    expect(sparked("koi", "R")).toBe(true);
  });
});
