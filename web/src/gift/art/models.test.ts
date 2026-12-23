// The ribbon, the lid and the snow are the approved prototype's: what is drawn
// at a moment is one number there and here, whatever draws it.
import { describe, expect, it } from "vitest";
import { LID_END, POP } from "./box/lid";
import { boxAt } from "./box/model";
import { RIBBON_END, UNDONE, ribbonAt } from "./ribbon/model";

/** Every number in `of`, in order, but how deep a piece lies. */
function numbers(of: unknown): number[] {
  if (typeof of === "number") return [of];
  if (Array.isArray(of)) return of.flatMap(numbers);
  return of && typeof of === "object" ? Object.entries(of).flatMap(([name, v]) => (name === "z" ? [] : numbers(v))) : [];
}
function asOne(of: unknown): number {
  let h = 2166136261;
  for (const v of numbers(of)) h = Math.imul(h ^ (Math.round(v * 100) | 0), 16777619) >>> 0;
  return h;
}
const steps = (from: number, to: number, by: number) => Array.from({ length: Math.ceil((to - from) / by) }, (_, n) => from + n * by);

describe("the ribbon", () => {
  it.each([[0, 4226981647], [200, 740180169], [300, 1126698853], [450, 2142672225], [600, 1846066662], [700, 1240156822], [750, 3110833337], [850, 4136110922]])(
    "%i ms in is the prototype's", (ms, number) => { const { quads, shadows } = ribbonAt(ms); expect(asOne([quads, shadows])).toBe(number); });

  it("tied, is the prototype's finer picture, and stays so until its tail is taken up", () => {
    const { quads, shadows } = ribbonAt(0, true);
    expect(asOne([quads, shadows])).toBe(648130849);
    expect(quads.length).toBeGreaterThan(1.5 * ribbonAt(0).quads.length);
    const tied = ribbonAt(0).quads.length;
    expect(steps(0, UNDONE + 1, 25).map((ms) => ribbonAt(ms).quads.length)).toEqual(steps(0, UNDONE + 1, 25).map(() => tied));
  });

  it("is drawn nearest last, every point somewhere, and is gone at its end", () => {
    for (const ms of steps(0, RIBBON_END, 37)) {
      const { quads, shadows } = ribbonAt(ms);
      expect(numbers([quads, shadows]).every(Number.isFinite), String(ms)).toBe(true);
      expect(quads.every((q, n) => n === 0 || quads[n - 1].z <= q.z), String(ms)).toBe(true);
    }
    expect(ribbonAt(RIBBON_END)).toMatchObject({ quads: [], shadows: [] });
  });
});

describe("the box", () => {
  it.each([[0, 4140593452], [POP, 3251618464], [1000, 242787381], [1100, 1134080316], [1250, 2468744801], [1400, 1110206008], [1600, 1753350841], [1800, 2512814873], [1950, 2240207773], [3200, 4163734565]])(
    "%i ms in is the prototype's", (ms, number) => { const { back, front, lid } = boxAt(ms); expect(asOne([back(), front, lid?.shapes ?? []])).toBe(number); });

  it("has its solid lid only in flight, whose open side never faces us square", () => {
    expect([boxAt(POP - 1).lid, boxAt(POP - 1).front, boxAt(LID_END).lid]).toEqual([null, [], null]);
    for (const ms of steps(1200, LID_END, 50)) {
      const shapes = boxAt(ms).lid?.shapes ?? [];
      // each inner wall has a shade under its top edge; the lining is the fourth picture
      expect(shapes.filter((s) => s.is === "blend" && s.c[0] === 40), String(ms)).toHaveLength(2);
      expect(shapes.some((s) => s.is === "picture" && s.of === 3), String(ms)).toBe(true);
    }
  });

  it("drops every chunk of snow behind the box, and stands still once the lid has gone", () => {
    expect(boxAt(1100).front.filter((s) => s.is === "chunk")).toHaveLength(5);
    expect(boxAt(1520).front.filter((s) => s.is === "chunk")).toEqual([]);
    expect(new Set(steps(LID_END, 3300, 100).map((ms) => asOne([boxAt(ms).key.length, boxAt(ms).back(), boxAt(ms).front])))).toHaveLength(1);
  });

  it("has a third of the powder where the phone cannot keep up", () => {
    const [all, few] = [false, true].map((little) => boxAt(1200, little).front.filter((s) => s.is === "dot").length);
    expect(few).toBeGreaterThan(0);
    expect(few).toBeLessThan(all / 2);
  });
});
