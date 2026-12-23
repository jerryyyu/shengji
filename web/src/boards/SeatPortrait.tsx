// A person's picture, at a seat or beside their name on a page, with their
// board's ring round it where they have one. The rings are loaded once
// somebody drawn has one, over a picture already there and in no space of
// their own, so nothing waits for them or moves as they arrive.
import { Suspense, lazy } from "react";
import { Portrait } from "../companion/Companion";
import type { GameState } from "../protocol";

// a file that does not arrive leaves the picture without its ring, and the game as it was
const PlayerRing = lazy(() => import("./Rings").catch(() => ({ default: () => <></> })));

/** `state` and `team`, at a table in play: the ring answers that team's wins.
 *  `still`, off a table: it is at rest from the first. */
export function SeatPortrait({ className, look, ring, size, state = null, team = 0, still = false }: {
  className: string; look: string | null | undefined; ring: string | undefined; size: number; state?: GameState | null; team?: number; still?: boolean;
}) {
  return (
    <span className={ring ? `${className} ringed` : className} aria-hidden="true">
      <Portrait look={look} size={size} />
      {ring ? <Suspense fallback={null}><PlayerRing board={ring} size={size} state={state} team={team} still={still} /></Suspense> : null}
    </span>
  );
}
