// The server (and the offline host) sends trump only once the declare window
// closes, but the standing declaration already names it: the declared suit,
// or NT for jokers, at the level the round opened on (the bankers' team, or
// the first team before any banker). The chip and the hand show that trump
// during the deal, so a declaration on the table never sits beside a chip
// that reads as no trump or a hand sorted as if nothing were declared.
import type { GameState, HandCard, Trump } from "./protocol";
import { type TrumpSuit, orderingFor } from "./offline/engine";

/** The trump to show: the fixed one, else the deal's standing declaration. */
export function shownTrump(state: GameState): Trump | null {
  if (state.trump) return state.trump;
  if (state.phase !== "deal" && state.phase !== "declare") return null;
  const first = state.current_declaration?.cards[0];
  if (!first || !state.current_declaration) return null;
  const rank = state.levels[state.banker === null ? 0 : state.banker % 2];
  const suit = first === "LJ" || first === "BJ" ? "NT" : first[0];
  return { suit, rank, declarer: state.current_declaration.seat };
}

const SUITS = new Map<string, TrumpSuit>([["S", "S"], ["H", "H"], ["D", "D"], ["C", "C"], ["NT", null]]);

/** The hand in display order. A fixed trump's order is the server's; a
 *  declaration during the deal sorts the hand the way that trump will once it
 *  is fixed: plain suits, then the trump suit, the off-suit level cards, the
 *  trump-suit level card and the jokers. Card ids are untouched. */
export function shownHand(state: GameState): HandCard[] {
  if (state.trump) return state.hand;
  const trump = shownTrump(state);
  if (!trump) return state.hand;
  const suit = SUITS.get(trump.suit ?? "NT");
  if (suit === undefined) return state.hand;
  try {
    const ordering = orderingFor(suit, trump.rank);
    return [...state.hand].sort((a, b) => ordering.compare(a.code, b.code));
  } catch {
    // a code the ordering does not know keeps the server's order
    return state.hand;
  }
}
