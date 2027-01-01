// @vitest-environment node
// The boards suite's reading of a play's edge and ring: one that read too
// little, or nothing, says so and never passes.
import { describe, expect, it } from "vitest";

type Readings = Record<"glass" | "rest", number[]>;
interface Play { cards: number; of: number; off: number; lamps: number; face: Readings; gold: Readings }
const { LEAST, faults } = await import(new URL("../e2e/readings.mjs", import.meta.url).href) as {
  LEAST: number; faults: (plays: Record<string, Play>, cards: number) => string[] };

const many = (contrast: number, n = LEAST) => Array.from({ length: n }, () => contrast);
const play = (over: Partial<Play> = {}): Play => ({ cards: 2, of: 80, off: 0, lamps: 0, face: { glass: many(6), rest: many(9) }, gold: { glass: many(4), rest: many(6) }, ...over });
const judged = (bottom: Partial<Play>) => faults({ "pos-top": play(), "pos-bottom": play(bottom) }, 2);

it("passes two plays read all round that keep their edge and ring", () => {
  expect(judged({})).toEqual([]);
});

describe("a play it could not read is a fault, however well the other was read", () => {
  it.each<[string, Partial<Play>, string]>([
    ["nothing over the glass", { face: { glass: [], rest: many(9) }, gold: { glass: [], rest: many(6) } }, "glass face: 0 readings"],
    ["no gold", { gold: { glass: [], rest: many(6) } }, "glass gold: 0 readings"],
    ["one reading too few", { face: { glass: many(6, LEAST - 1), rest: many(9) } }, `glass face: ${LEAST - 1} readings`],
    ["nothing round the glass", { face: { glass: many(6), rest: [] } }, "rest face: 0 readings"],
    ["readings that are no numbers", { face: { glass: many(Number.NaN), rest: many(9) } }, "glass face"],
    ["endless ones", { gold: { glass: many(Number.POSITIVE_INFINITY), rest: many(6) } }, "glass gold"],
    ["points off the picture", { off: 1 }, "off the picture"],
    ["too much of it beside lamps", { lamps: 40 }, "beside a lamp"],
    ["no points at all", { of: 0, lamps: Number.NaN }, "beside a lamp"],
    ["cards that are not there", { cards: 0 }, "0 cards"],
  ])("%s", (_, over, says) => {
    expect(judged(over).join("; ")).toContain(`pos-bottom: `);
    expect(judged(over).join("; ")).toContain(says);
  });

  it("a play that is not there", () => {
    expect(faults({ "pos-top": play() }, 2)).toEqual(["pos-bottom: not read"]);
  });
});

it("says where an edge is lost, or a ring, and lets a glint through", () => {
  expect(judged({ face: { glass: [...many(6), 2.9], rest: many(9) } })).toEqual(["pos-bottom: glass edge 2.90"]);
  expect(judged({ gold: { glass: many(4), rest: [...many(6, 9), ...many(2, 3)] } })).toEqual(["pos-bottom: rest ring 75%"]);
  expect(judged({ gold: { glass: [...many(4, 40), 2], rest: many(6) } })).toEqual([]);
});
