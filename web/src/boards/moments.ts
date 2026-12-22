// What a live table means to a board: when its widgets take taps, and which
// moments of the game they answer. Read from the frames every client gets.
import { trickTaken } from "../companion/beats";
import type { GameState } from "../protocol";
import type { Cue } from "./types";

/** A trick worth this many points is a `trick20`. */
const BIG_TRICK = 20;

/** Whether the table leaves you free to play with it: nothing is being
 *  dealt, no play, declaration or bury waits on you, and the round's result
 *  is not up. A watcher has no turn. */
export function widgetsOn(state: GameState, watching: boolean): boolean {
  if (state.phase === "round_end" || state.phase === "deal") return false;
  if (watching || state.joining_you === true) return true;
  if (state.phase === "declare") return state.passed.includes(state.you);
  return state.turn !== state.you && !(state.phase === "bury" && state.banker === state.you);
}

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
