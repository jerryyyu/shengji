// Your own play, drawn while its send is unanswered.
import { decompose, orderingFor, uniformSuit, validateFollow } from "./offline/engine";
import type { GameState } from "./protocol";

/** The table as it stands once the server takes this play: your cards out of
 *  the hand and on the felt. null when the server could answer otherwise: an
 *  illegal play, or a lead of more than one component, which another hand can
 *  refuse. The turn, the trick's winner and everything else stay as sent;
 *  only the server moves those. */
export function instantPlay(state: GameState, cardIds: readonly number[]): GameState | null {
  const { trick, trump, hand, you } = state;
  if (state.phase !== "play" || state.turn !== you || !trick || !trump || cardIds.length === 0) return null;
  const suit = trump.suit === "NT" || trump.suit === null ? null : trump.suit;
  if (suit !== null && !"SHDC".includes(suit)) return null;
  const codes = new Map(hand.map((c) => [c.id, c.code]));
  const cards = cardIds.map((id) => codes.get(id));
  if (new Set(cardIds).size !== cardIds.length || !cards.every((c) => c !== undefined)) return null;
  try {
    const ordering = orderingFor(suit as "S" | "H" | "D" | "C" | null, trump.rank);
    if (trick.plays.length > 0) {
      validateFollow(cards, hand.map((c) => c.code), trick.plays[0].cards, ordering);
    } else if (uniformSuit(cards, ordering) === null || decompose(cards, ordering).components.length !== 1) {
      return null;
    }
  } catch {
    return null;
  }
  const played = new Set(cardIds);
  return {
    ...state,
    hand: hand.filter((c) => !played.has(c.id)),
    trick: { ...trick, plays: [...trick.plays, { seat: you, cards }] },
  };
}
