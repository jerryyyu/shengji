// The deal's standing declaration names the trump the chip shows and the
// order the hand is drawn in, on the online frame and the offline host's alike.
import { describe, expect, it } from "vitest";
import type { GameState, HandCard } from "./protocol";
import { shownHand, shownTrump } from "./dealTrump";
import { declare, dealNext, finalizeDeclare, makeDeck, newRound, sortedHand } from "./offline/engine";
import { newGame } from "./offline/engine/game";
import { DeckRng } from "./offline/server/rng";
import { LocalRoom, Seat, stateFor } from "./offline/server/server";

const cards = (codes: string[]): HandCard[] => codes.map((code, i) => ({ id: 100 + i, code }));

function dealState(overrides: Partial<GameState>): GameState {
  return {
    type: "state", room: "T", you: 0, phase: "deal", players: [], hand: [], levels: ["2", "2"],
    games_won: [0, 0], banker: null, trump: null, turn: null, declare_options: [], current_declaration: null,
    passed: [], trick: null, last_trick: null, attacker_points: 0, kitty_count: 8, round_result: null,
    message: null, notice: null, ...overrides,
  };
}

describe("shownTrump", () => {
  it("is null before any declaration and the fixed trump once there is one", () => {
    expect(shownTrump(dealState({}))).toBeNull();
    const fixed = { suit: "S", rank: "7", declarer: 1 };
    expect(shownTrump(dealState({ phase: "play", trump: fixed, current_declaration: { seat: 2, cards: ["H7"] } }))).toBe(fixed);
  });

  it("reads the round's level from the bankers' team, or the first team before a banker", () => {
    const decl = { seat: 3, cards: ["BJ", "BJ"] };
    expect(shownTrump(dealState({ levels: ["4", "9"], current_declaration: decl }))).toEqual({ suit: "NT", rank: "4", declarer: 3 });
    expect(shownTrump(dealState({ levels: ["4", "9"], banker: 3, current_declaration: decl }))).toEqual({ suit: "NT", rank: "9", declarer: 3 });
  });
});

describe("shownHand", () => {
  const hand = cards(["SA", "H3", "C2", "C5", "D2", "D9", "LJ", "BJ"]);

  it("keeps the server's hand before any declaration and once trump is fixed", () => {
    const before = dealState({ hand });
    expect(shownHand(before)).toBe(before.hand);
    const fixed = dealState({ phase: "bury", hand, trump: { suit: "C", rank: "2", declarer: 0 } });
    expect(shownHand(fixed)).toBe(fixed.hand);
  });

  it("sorts a suit declaration's trumps last: the suit, off-suit level cards, the suit's level card, jokers", () => {
    const shown = shownHand(dealState({ hand, current_declaration: { seat: 3, cards: ["C2", "C2"] } }));
    expect(shown.map((c) => c.code)).toEqual(["SA", "H3", "D9", "C5", "D2", "C2", "LJ", "BJ"]);
    // ids travel with their cards
    expect(shown.find((c) => c.code === "D2")!.id).toBe(104);
  });

  it("sorts a joker declaration's level cards and jokers last", () => {
    const shown = shownHand(dealState({ hand, current_declaration: { seat: 1, cards: ["LJ", "LJ"] } }));
    const codes = shown.map((c) => c.code);
    expect(codes.slice(0, 4)).toEqual(["SA", "H3", "C5", "D9"]);
    expect(new Set(codes.slice(4, 6))).toEqual(new Set(["C2", "D2"]));
    expect(codes.slice(6)).toEqual(["LJ", "BJ"]);
  });

  it("draws an offline host's mid-deal hand in the order trump will fix", () => {
    const rnd = newRound(makeDeck(), "2", null);
    while (rnd.phase === "deal") dealNext(rnd);
    const seat = [1, 2, 3].find((s) => rnd.hands[s].some((c) => c[1] === "2" && c.length === 2))!;
    expect(seat).toBeDefined();
    declare(rnd, seat, [rnd.hands[seat].find((c) => c[1] === "2" && c.length === 2)!]);
    const room = new LocalRoom("DEAL", "2", new DeckRng(1));
    room.seats = ["You", "Robin", "Sam", "Kim"].map((name, s) => new Seat(name, s !== 0, `t${s}`));
    room.game = { ...newGame({ startLevel: "2" }), banker: null, round: rnd };
    const frame = stateFor(room, 0) as unknown as GameState;
    expect(frame.trump).toBeNull();
    expect(shownTrump(frame)?.suit).toBe(rnd.declaration!.cards[0][0]);
    const drawn = shownHand(frame).map((c) => c.code);
    finalizeDeclare(rnd);
    expect(drawn).toEqual(sortedHand(rnd, 0));
  });
});
