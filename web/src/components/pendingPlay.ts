// A move sent and not yet answered: what the table draws and says meanwhile.
import { useEffect, useMemo, useState } from "react";
import { instantPlay } from "../instantPlay";
import type { GameState } from "../protocol";

/** How late a move's answer is before Play says Sending…, with the play
 *  already drawn or at a nearby table. */
export const SENDING_AFTER_MS = 1500;

// Timers and covering bots can change the hand without a local send.
export function sameSelectionContext(before: GameState, after: GameState): boolean {
  if (before.room !== after.room || before.you !== after.you || before.phase !== after.phase) return false;
  if (before.hand.length !== after.hand.length) return false;
  const cards = new Map(before.hand.map((c) => [c.id, c.code]));
  return after.hand.every((c) => cards.get(c.id) === c.code);
}

/** The table with the play in flight already made, or null when it must wait
 *  for the server. `pending`: the send `state` has not answered, if any. */
export function usePlayAhead(state: GameState, pending: { kind: "play" | "bury"; cardIds: number[] } | null): GameState | null {
  return useMemo(() => (pending?.kind === "play" ? instantPlay(state, pending.cardIds) : null), [state, pending]);
}

/** Whether the send in flight has waited SENDING_AFTER_MS. */
export function useLate(pending: object | null): boolean {
  const [late, setLate] = useState(false);
  useEffect(() => {
    setLate(false);
    if (pending === null) return;
    const timer = window.setTimeout(() => setLate(true), SENDING_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, [pending]);
  return late;
}
