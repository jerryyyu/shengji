import { describe, expect, it } from "vitest";
import { PARTS, pictureOf } from "./art/scene";
import { OPENING_MS, framesOf, tracks } from "./opening";

describe("the opening", () => {
  const plans = [0, 30].map(tracks);
  it("moves each part in order, from the start to the end, and nothing after", () => {
    for (const plan of plans) for (const [id, track] of Object.entries(plan)) {
      const at = framesOf(track).map((f) => f.offset as number);
      expect(at[0], id).toBe(0);
      expect(at.at(-1), id).toBe(1);
      expect(track.rows.at(-1)![0], id).toBeLessThanOrEqual(OPENING_MS);
      expect(at, id).toEqual([...at].sort((a, b) => a - b));
    }
  });

  it("moves only parts that are drawn, and brings every hidden one but the slow snow", () => {
    const drawn = new Set([...PARTS.map((p) => p.id), "board", "card", "title", "back", "front"]);
    for (const id of Object.keys(plans[0])) expect(drawn, id).toContain(id);
    for (const p of PARTS) if (p.hidden && !p.id.startsWith("slow")) expect(Object.keys(plans[0]), p.id).toContain(p.id);
  });
});

it("a picture carries every colour it paints with, and no other", () => {
  for (const p of PARTS) {
    const svg = decodeURIComponent(pictureOf(p));
    const [used, defined] = [/url\(#(\w+)\)/g, /<(?:linear|radial|pattern)\w* id="(\w+)"/g].map((re) => new Set([...svg.matchAll(re)].map((m) => m[1])));
    expect([...defined].sort(), p.id).toEqual([...used].sort());
  }
});
