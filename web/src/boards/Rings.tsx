// The rings round players' pictures: loaded once one drawn has one.
import { useEffect, useRef, useState } from "react";
import type { GameState } from "../protocol";
import { RingArt } from "./art/rings";

/** `team`'s rounds won since this was first drawn, each counted as its result closes. */
function useRoundsWon(state: GameState | null, team: number): number {
  const [won, setWon] = useState(0);
  const before = useRef(state);
  useEffect(() => {
    const prev = before.current;
    before.current = state;
    const closed = prev?.phase === "round_end" && state?.phase !== "round_end" && prev.room === state?.room;
    if (closed && prev.round_result?.winner_team === team) setWon((n) => n + 1);
  }, [state, team]);
  return won;
}

interface RingProps { board: string; size: number; state?: GameState | null; team?: number; still?: boolean }

function OneRing({ board, size, state = null, team = 0, still = false }: RingProps) {
  const won = useRoundsWon(state, team);
  return <RingArt key={won} board={board} size={size} act={still ? "rest" : won > 0 ? "win" : "sit"} />;
}

/** A player's ring round their picture. It plays as they sit down, as they put
 *  another board in use, and for each round their team wins at `state`'s table; a `still` one never does. */
export default function PlayerRing(props: RingProps) {
  return <OneRing key={props.board} {...props} />;
}
