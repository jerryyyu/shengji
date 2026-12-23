// A person's picture at a seat, with their board's ring round it where they
// have one. The rings are loaded once somebody at the table has one.
import { Suspense, lazy } from "react";
import { Portrait } from "../companion/Companion";
import type { GameState } from "../protocol";

// a file that does not arrive leaves the picture without its ring, and the game as it was
const PlayerRing = lazy(() => import("./Rings").catch(() => ({ default: () => <></> })));

/** `state` and `team`, at a table in play: the ring answers that team's wins. */
export function SeatPortrait({ className, look, ring, size, state = null, team = 0 }: {
  className: string; look: string | null | undefined; ring: string | undefined; size: number; state?: GameState | null; team?: number;
}) {
  return (
    <span className={ring ? `${className} ringed` : className} aria-hidden="true">
      <Portrait look={look} size={size} />
      {ring ? <Suspense fallback={null}><PlayerRing board={ring} size={size} state={state} team={team} /></Suspense> : null}
    </span>
  );
}
