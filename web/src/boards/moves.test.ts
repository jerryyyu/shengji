import { describe, expect, it } from "vitest";
import koi from "./art/koi";
import { fade, heldAt, move, scale } from "./moves";
import type { Place, Row } from "./types";

describe("an act held still for Reduce Motion", () => {
  it("stands its parts where the act has them at that moment", () => {
    const { ms, pose } = heldAt({ a: [[0, move(0, 0), 0], [100, move(10, -20, 90), 1]], b: fade(200, 100), c: fade(0, 50), d: [[0, scale(1)], [50, scale(2)], [100, scale(1)]] }, 75, 900);
    expect(ms).toBe(900);
    expect(pose).toEqual({ a: { transform: "translate(7.5px, -15px) rotate(67.5deg)", opacity: 0.75 }, b: { opacity: 0 }, c: { opacity: 1 }, d: { transform: "scale(1.5)" } });
  });

  it("leaves out a part whose way depends on the table", () => {
    expect(heldAt({ far: () => [[0, move(0, 0)]] }, 10, 100).pose).toEqual({});
  });
});

describe("the koi's lap", () => {
  const { rows } = koi.widgets[0].acts.lap;
  /** Where a koi is at each row, from home, and its heading. */
  const path = (id: string, at: Place) => {
    const r = rows[id];
    if (typeof r !== "function") throw new Error(`${id} swims the same way on every table`);
    return r(at).map(([ms, t]: Row) => [ms, ...(String(t).match(/-?[\d.]+/g) ?? []).map(Number)]);
  };
  const PHONE: Place = { felt: [-715, -60, 844, 390], centre: [-293, 90] };
  /** A sideways iPad: narrower across and taller. */
  const IPAD: Place = { felt: [-655, -60, 737, 480], centre: [-287, 150] };

  it("swims the drawn path on the phone, and as far round the middle on a larger table", () => {
    const most = (at: Place, k: number) => Math.max(...path("red", at).map((p) => p[k]));
    expect(path("red", PHONE)[10].slice(1, 3)).toEqual([-225.9, 142.5]);
    expect(most(PHONE, 2) / 70).toBeCloseTo(most(IPAD, 2) / 130, 2);
  });

  it.each(["red", "black"])("%s ends where it started, at rest", (id) => {
    for (const at of [PHONE, IPAD]) {
      const all = path(id, at);
      const [first, last] = [all[0], all[all.length - 1]];
      expect(last.slice(1, 3)).toEqual([0, 0]);
      expect((last[3] - first[3]) % 360).toBe(0);
    }
  });

  it("faces the way it swims", () => {
    const all = path("red", IPAD);
    for (let i = 6; i < all.length - 6; i++) {
      const way = (Math.atan2(all[i + 1][2] - all[i - 1][2], all[i + 1][1] - all[i - 1][1]) * 180) / Math.PI;
      expect(Math.abs(((all[i][3] - way + 540) % 360) - 180)).toBeLessThan(15);
    }
  });
});
