// Your own play, drawn while its send is unanswered.
import { type Ordering, decompose, orderingFor, uniformSuit, validateFollow } from "./offline/engine";
import type { GameState, Trump } from "./protocol";

function trumpOrdering(trump: Trump): Ordering | null {
  const suit = trump.suit === "NT" ? null : trump.suit;
  if (suit === "S" || suit === "H" || suit === "D" || suit === "C" || suit === null) return orderingFor(suit, trump.rank);
  return null;
}

/** The cards' codes, or null when one is not in the hand or comes twice. */
function codesOf(hand: GameState["hand"], ids: readonly number[]): string[] | null {
  const held = new Map(hand.map((c) => [c.id, c.code]));
  const codes = [...new Set(ids)].flatMap((id) => held.get(id) ?? []);
  return codes.length === ids.length ? codes : null;
}

/** Whether the server is sure to take these cards as they are: a legal follow,
 *  or a lead of one component. A throw can be refused by another hand. */
function surelyTaken(cards: string[], hand: string[], lead: string[] | undefined, ordering: Ordering): boolean {
  try {
    if (!lead) return uniformSuit(cards, ordering) !== null && decompose(cards, ordering).components.length === 1;
    validateFollow(cards, hand, lead, ordering);
    return true;
  } catch {
    return false;
  }
}

/** The table as it stands once the server takes this play: your cards out of
 *  the hand and on the felt. null when the server could answer otherwise. The
 *  turn, the trick's winner and everything else stay as sent; only the server
 *  moves those. */
export function instantPlay(state: GameState, cardIds: readonly number[]): GameState | null {
  const { trick, trump, hand, you } = state;
  if (state.phase !== "play" || state.turn !== you || !trick || !trump) return null;
  const ordering = trumpOrdering(trump);
  const cards = codesOf(hand, cardIds);
  if (!ordering || !cards?.length) return null;
  if (!surelyTaken(cards, hand.map((c) => c.code), trick.plays[0]?.cards, ordering)) return null;
  return {
    ...state,
    hand: hand.filter((c) => !cardIds.includes(c.id)),
    trick: { ...trick, plays: [...trick.plays, { seat: you, cards }] },
  };
}
