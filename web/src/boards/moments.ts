// What a live table means to a board: when its widgets take taps, and which
// moments of the game they answer. Read from the frames every client gets.
import { trickTaken } from "../companion/beats";
import type { GameState } from "../protocol";
import type { Cue } from "./types";

/** A trick worth this many points is a `trick20`. */
const BIG_TRICK = 20;

/** Whether a board's widgets take taps: in every phase, on anyone's turn and
 *  for a watcher, but not under the round's result. */
export const widgetsOn = (state: GameState): boolean => state.phase !== "round_end";

/** A moment a `quiet` board lets pass: the deal, and your turn. */
export const busy = (state: GameState): boolean => state.phase === "deal" || state.turn === state.you;

const yourTeam = (state: GameState) => state.players.find((p) => p.seat === state.you)?.team;

/** Your team took a trick worth 20 or more on this frame. */
function bigTrick(state: GameState, prev: GameState): boolean {
  const last = state.last_trick;
  return !!last && last.points >= BIG_TRICK && trickTaken(state, prev)
    && state.players.find((p) => p.seat === last.winner)?.team === yourTeam(state);
}

/** What the game did on this frame that a widget may answer. A round won
 *  shows once its result has closed, in place of the new deal that closes it. */
export function cueOf(state: GameState, prev: GameState | null): Cue | null {
  if (prev?.room !== state.room) return null;
  if (prev.phase === "round_end" && state.phase !== "round_end") {
    return prev.round_result?.winner_team === yourTeam(state) ? "won" : "deal";
  }
  if (state.phase === "deal" && prev.phase !== "deal") return "deal";
  return bigTrick(state, prev) ? "trick20" : null;
}
