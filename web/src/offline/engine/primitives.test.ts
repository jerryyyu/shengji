// @vitest-environment node
/// <reference types="node" />
// The randomized and edge-case inputs of server/tests/test_fast_parity.py,
// with the pure Python engine's outputs, replayed through the TS port.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { type Card, type EffSuit, type TrumpSuit, Ordering, makeDeck } from "./cards";
import { type Decomposition, type Shape, decompose, decomposeMatching, findTractorRuns, pairCount } from "./combos";
import { EngineAssertion, IllegalPlay, beats, checkInHand, matchingTrickTop, uniformSuit, validateFollow, validateLead } from "./legal";
import { applyPlay, newRound } from "./round";

const DIR = process.env.OFFLINE_ENGINE_FIXTURES ?? fileURLToPath(new URL("../fixtures", import.meta.url));

type Cfg = [TrumpSuit, string];
type Comp = [string, Card[], number, number];
interface Primitives {
  format: number;
  decompose: [Cfg, Card[], Comp[], Card[][][]][];
  beats: [Cfg, Card[], Card[], EffSuit, number, boolean, number][];
  matching: [Cfg, Card[], Shape, Comp[] | null][];
  follow: [Cfg, Card[], Card[], Card[], string | null, string | null, EffSuit | null, number][];
  lead: [Cfg, Card[], Card[], Card[][], { err?: string; forced?: Card[]; msg?: string }][];
}

const prim = JSON.parse(gunzipSync(readFileSync(join(DIR, "primitives.json.gz"))).toString("utf8")) as Primitives;
const ord = (cfg: Cfg): Ordering => new Ordering(cfg[0], cfg[1]);
const dec = (d: Decomposition | null): Comp[] | null =>
  d === null ? null : d.components.map((c) => [c.kind, c.cards, c.top, c.pairLen]);

function errorOf(fn: () => void): string | null {
  try {
    fn();
    return null;
  } catch (e) {
    if (e instanceof IllegalPlay) return e.message;
    if (e instanceof EngineAssertion) return "AssertionError";
    throw e;
  }
}

function diffs<T>(rows: T[], check: (row: T) => unknown | null): unknown[] {
  const out: unknown[] = [];
  for (const row of rows) {
    const d = check(row);
    if (d !== null && out.length < 10) out.push(d);
  }
  return out;
}

describe("trump overruffs", () => {
  it.each([
    { plays: ["CA CA CK CQ", "D2 D3 D4 D6", "H6 H6 HJ HA", "H2 H2 H8 H8"], winner: 3, points: 10 },
    { plays: ["CA CA CK CQ", "H2 H2 H8 H8", "H5 H5 H3 H4", "D2 D3 D4 D6"], winner: 1, points: 20 },
    { plays: ["C9 C9 C10 C10 CJ CQ CK CA", "D2 D3 D4 D5 D6 D8 D9 D10",
              "H5 H5 H6 H6 HJ HQ HK HA", "H2 H2 H3 H3 H8 H8 H9 H9"], winner: 3, points: 65 },
  ])("gives seat $winner the matching throw and the next lead", ({ plays, winner, points }) => {
    const rnd = newRound(makeDeck(), "7", 0);
    rnd.phase = "play";
    rnd.turn = 0;
    rnd.trumpSuit = "H";
    rnd.trick = { leader: 0, plays: [], winner: null, points: 0 };
    const cards = plays.map((play) => play.split(" ") as Card[]);
    const fillers = ["S2", "S3", "S4", "S5"] as const;
    rnd.hands = cards.map((play, seat) => [...play, fillers[seat]]);
    for (const [seat, play] of cards.entries()) expect(applyPlay(rnd, seat, play)).toEqual(play);
    expect(rnd.lastTrick).toMatchObject({ winner, points });
    expect(rnd.turn).toBe(winner);
    expect(rnd.attackerPoints).toBe(points);
  });

  it("matches the highest window when a longer tractor also fits", () => {
    const cards = ["H3", "H3", "H4", "H4", "H5", "H5"] as const;
    const ordering = new Ordering("H", "7");
    const shape: Shape = [[2], 2];
    expect(matchingTrickTop(cards, ordering, shape)).toBe(ordering.level("H5"));
    expect(decomposeMatching(cards, ordering, shape)?.components[0].cards).toEqual(["H3", "H3", "H4", "H4"]);
  });
  it("rejects higher windows that cannot match the rest of the shape", () => {
    const ordering = new Ordering("H", "7");
    const cards = ["HQ", "HQ", "HK", "HK", "HA", "HA", "S7", "S7", "C7", "C7", "H7", "H7", "LJ", "LJ"] as const;
    expect(matchingTrickTop(cards, ordering, [[4, 3], 0])).toBe(ordering.level("S7"));
  });
});

describe("offline engine primitives vs the Python engine", () => {
  it("decompose and tractor runs", () => {
    expect(prim.decompose.length).toBeGreaterThan(5000);
    const bad = diffs(prim.decompose, ([cfg, cards, want, runs]) => {
      const o = ord(cfg);
      const got = dec(decompose(cards, o));
      const gotRuns = [1, 2, 3, 4, 5, 6].map((k) => findTractorRuns(cards, o, k));
      return JSON.stringify([got, gotRuns]) === JSON.stringify([want, runs]) ? null : { cfg, cards, got, want };
    });
    expect(bad).toEqual([]);
  });

  it("beats", () => {
    expect(prim.beats.length).toBeGreaterThan(10000);
    const bad = diffs(prim.beats, ([cfg, ch, lead, suit, top, won, wtop]) => {
      const got = beats(ch, lead, suit, top, ord(cfg));
      return got[0] === won && got[1] === wtop ? null : { cfg, ch, lead, suit, top, got, want: [won, wtop] };
    });
    expect(bad).toEqual([]);
  });

  it("decompose_matching", () => {
    expect(prim.matching.length).toBeGreaterThan(10000);
    const bad = diffs(prim.matching, ([cfg, cards, shape, want]) => {
      const got = dec(decomposeMatching(cards, ord(cfg), shape));
      return JSON.stringify(got) === JSON.stringify(want) ? null : { cfg, cards, shape, got, want };
    });
    expect(bad).toEqual([]);
  });

  it("validate_follow, check_in_hand, uniform_suit, pair_count", () => {
    expect(prim.follow.length).toBeGreaterThan(10000);
    const bad = diffs(prim.follow, ([cfg, play, hand, lead, vf, cih, us, pc]) => {
      const o = ord(cfg);
      const got = [
        errorOf(() => validateFollow(play, hand, lead, o)),
        errorOf(() => checkInHand(hand, play)),
        play.length ? uniformSuit(play, o) : null,
        pairCount(play),
      ];
      const want = [vf, cih, us, pc];
      return JSON.stringify(got) === JSON.stringify(want) ? null : { cfg, play, hand, lead, got, want };
    });
    expect(bad).toEqual([]);
  });

  it("validate_lead and the throw penalty", () => {
    expect(prim.lead.length).toBeGreaterThan(500);
    let fired = 0;
    const bad = diffs(prim.lead, ([cfg, play, hand, others, want]) => {
      let got: { err?: string; forced?: Card[]; msg?: string };
      try {
        const v = validateLead(play, hand, others, ord(cfg));
        got = v.message === null ? {} : { forced: v.actual, msg: v.message };
      } catch (e) {
        if (!(e instanceof IllegalPlay)) throw e;
        got = { err: e.message };
      }
      if (want.forced) fired += 1;
      return JSON.stringify(got) === JSON.stringify(want) ? null : { cfg, play, hand, others, got, want };
    });
    expect(bad).toEqual([]);
    expect(fired).toBeGreaterThan(100);
  });
});
