// The trump chip names the fixed trump, or mid-deal the standing declaration's,
// and says plainly when nothing is declared yet.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it } from "vitest";
import type { GameState } from "../protocol";
import { TrumpChip } from "./Hud";

function chip(over: Partial<GameState>) {
  const state: GameState = {
    type: "state", room: "T", you: 0, phase: "deal", players: [], hand: [], levels: ["2", "2"],
    games_won: [0, 0], banker: null, trump: null, turn: null, declare_options: [], current_declaration: null,
    passed: [], trick: null, last_trick: null, attacker_points: 0, kitty_count: 8, round_result: null,
    message: null, notice: null, ...over,
  };
  const host = document.createElement("div");
  const root = createRoot(host);
  act(() => root.render(<TrumpChip state={state} />));
  const el = host.querySelector(".trump-chip");
  const out = { none: el?.classList.contains("none"), text: el?.textContent, suit: el?.querySelector(".trump-suit")?.className ?? null };
  act(() => root.unmount());
  return out;
}

describe("the trump chip", () => {
  it("says no trump is declared yet before any declaration, with no placeholder mark", () => {
    expect(chip({})).toEqual({ none: true, text: "No trump yet", suit: null });
  });

  it("names a pending suit declaration's suit and the round's level during the deal", () => {
    expect(chip({ levels: ["3", "5"], current_declaration: { seat: 3, cards: ["C3", "C3"] } }))
      .toEqual({ none: false, text: "♣3", suit: "trump-suit black" });
    expect(chip({ phase: "declare", banker: 1, levels: ["3", "5"], current_declaration: { seat: 1, cards: ["H5"] } }))
      .toEqual({ none: false, text: "♥5", suit: "trump-suit red" });
  });

  it("names a pending joker declaration NT", () => {
    expect(chip({ current_declaration: { seat: 2, cards: ["BJ", "BJ"] } }))
      .toEqual({ none: false, text: "NT2", suit: "trump-suit nt" });
  });

  it("shows the fixed trump once the host sends it", () => {
    expect(chip({ phase: "play", banker: 0, trump: { suit: "D", rank: "4", declarer: 0 }, current_declaration: { seat: 0, cards: ["D4"] } }))
      .toEqual({ none: false, text: "♦4", suit: "trump-suit red" });
  });
});
