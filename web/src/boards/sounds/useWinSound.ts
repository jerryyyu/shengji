// The sound of a round your side won, and the longer one of a game: the same at
// every table, with a board on it or none. The player comes in its own file,
// so a table with no sound to make asks for neither.
import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";
import type { GameState } from "../../protocol";
import { onSoundHost, soundHost } from "./host";
import { whenIdle } from "./whenIdle";

const player = () => import("./player");
const nothing = () => {};

/** Heard once, as the result arrives: `live` says the socket that brought it
 *  had brought the round too, so a result found by opening the table or by
 *  reconnecting makes none. A loss, and a newcomer still waiting for a seat, hear nothing. */
export function useWinSound(state: GameState, live: boolean): void {
  const host = useSyncExternalStore(onSoundHost, soundHost);
  const muted = useSyncExternalStore(useCallback((cb) => host?.subscribeMuted(cb) ?? nothing, [host]), () => host?.isMuted() ?? true);
  const on = host !== null && !muted;
  useEffect(() => (on ? whenIdle(() => { void player().then((p) => p.loadSounds("round")).catch(nothing); }) : undefined), [on]);

  const result = state.round_result;
  const over = result !== null;
  const mine = state.players.find((p) => p.seat === state.you)?.team;
  const won = over && !state.joining_you && result.winner_team === mine;
  const kind = result?.point_scored ? "game" : "won";
  const sound = won ? kind : null;
  const wasOver = useRef(over);
  /** Fades out what this table has played. */
  const hush = useRef(nothing);
  useEffect(() => {
    const arrived = over && !wasOver.current;
    wasOver.current = over;
    if (!arrived || !live || !on || sound === null) return undefined;
    const since = performance.now();
    let callOff = nothing;
    let gone = false;
    player().then((p) => {
      if (gone) return;
      hush.current = p.hushSounds;
      callOff = p.playAfterCalls("round", sound, since);
    }).catch(nothing);
    return () => { gone = true; callOff(); };
  }, [over, live, on, sound]);
  // a table left takes its sound with it
  useEffect(() => () => { hush.current(); }, []);
}
