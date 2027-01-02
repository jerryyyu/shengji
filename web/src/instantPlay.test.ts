import { describe, expect, it } from "vitest";
import { instantPlay } from "./instantPlay";
import type { GameState, Trump } from "./protocol";

const SPADES_7 = { suit: "S", rank: "7" } as Trump;
const hand = ["D9", "D9", "DJ", "S3", "HA", "HK", "HK", "HQ", "HQ"].map((code, i) => ({ id: i + 1, code }));
const table = (led: string[] | null, over: Partial<GameState> = {}) => ({
  phase: "play", you: 0, turn: 0, hand, trump: SPADES_7,
  trick: { leader: led ? 1 : 0, plays: led ? [{ seat: 1, cards: led }] : [] }, ...over,
}) as GameState;

describe("instantPlay", () => {
  it("puts a legal follow on the felt and takes it out of the hand", () => {
    const before = table(["DQ", "DQ"]);
    const after = instantPlay(before, [1, 2])!;
    expect(after.trick!.plays[1]).toEqual({ seat: 0, cards: ["D9", "D9"] });
    expect(after.hand.map((c) => c.id)).toEqual([3, 4, 5, 6, 7, 8, 9]);
    expect(after.turn).toBe(0);
    expect(before.hand).toHaveLength(9);
    expect(before.trick!.plays).toHaveLength(1);
  });

  it("leaves a play the server would refuse", () => {
    expect(instantPlay(table(["DQ", "DQ"]), [1, 3])).toBeNull();   // holds a pair
    expect(instantPlay(table(["DQ"]), [4])).toBeNull();            // holds diamonds
    expect(instantPlay(table(["DQ"]), [1, 2])).toBeNull();         // one card was led
    expect(instantPlay(table(["DQ"]), [99])).toBeNull();
    expect(instantPlay(table(["DQ", "DQ"]), [1, 1])).toBeNull();
  });

  it("draws a single, a pair or a tractor led, and leaves a throw to the server", () => {
    expect(instantPlay(table(null), [5])!.trick!.plays).toEqual([{ seat: 0, cards: ["HA"] }]);
    expect(instantPlay(table(null), [1, 2])).not.toBeNull();
    expect(instantPlay(table(null), [6, 7, 8, 9])).not.toBeNull();
    expect(instantPlay(table(null), [5, 6])).toBeNull();
    expect(instantPlay(table(null), [1, 5])).toBeNull();           // two suits
  });

  it("does nothing off your turn, outside play, or with a trump it cannot read", () => {
    expect(instantPlay(table(["DQ"], { turn: 1 }), [1])).toBeNull();
    expect(instantPlay(table(["DQ"], { phase: "bury" }), [1])).toBeNull();
    expect(instantPlay(table(["DQ"], { trump: null }), [1])).toBeNull();
    expect(instantPlay(table(["DQ"], { trump: { suit: "?", rank: "7" } as unknown as Trump }), [1])).toBeNull();
  });
});
