import { describe, expect, it } from "vitest";
import { fade, heldAt, move, scale } from "./moves";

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
