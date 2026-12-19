import { useEffect, useRef, useState } from "react";
import type { GameState } from "../protocol";
import { kittyCapture } from "./beats";

export type WatchReactions = { quiet: boolean; fast?: boolean; cardShown?: boolean; cheer?: number | null };

/** Whether the page is shown, re-read as it is hidden and shown again. */
export function usePageShown(): boolean {
  const [shown, setShown] = useState(() => document.visibilityState !== "hidden");
  useEffect(() => {
    const seen = () => setShown(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", seen);
    return () => document.removeEventListener("visibilitychange", seen);
  }, []);
  return shown;
}

/** What each team's companions owe a round's end, counted once its sheet
 *  has closed and the table is in view (as a level gained is shown): a
 *  special for your team's round won and for the team that took the kitty
 *  on the last trick, and a droop (`onDroop`) for the team it was taken
 *  from when that team lost the round with it. */
export function useRoundEnds(state: GameState, ours: 0 | 1, watch: WatchReactions | null, onDroop: (team: 0 | 1) => void): readonly [number, number] {
  const [specials, setSpecials] = useState<readonly [number, number]>([0, 0]);
  const pending = useRef<{ special: [boolean, boolean]; droop: 0 | 1 | null }>({ special: [false, false], droop: null });
  const droop = useRef(onDroop);
  droop.current = onDroop;
  const pageShown = usePageShown();
  const covered = (watch?.cardShown ?? (state.phase === "round_end")) || !pageShown;
  const quiet = !!watch?.quiet;
  useEffect(() => {
    if (quiet) pending.current = { special: [false, false], droop: null };
    else if (watch ? watch.cardShown : covered) rememberEnd(pending.current, state, ours, watch);
  }, [covered, quiet, state, ours, watch]);
  useEffect(() => {
    if (covered) return;
    const { special, droop: lost } = pending.current;
    pending.current = { special: [false, false], droop: null };
    if (quiet) return;
    if (special[0] || special[1]) setSpecials((n) => [n[0] + (special[0] ? 1 : 0), n[1] + (special[1] ? 1 : 0)]);
    if (lost !== null) droop.current(lost);
  }, [covered, quiet]);
  return specials;
}

function rememberEnd(pending: { special: [boolean, boolean]; droop: 0 | 1 | null }, state: GameState, ours: 0 | 1, watch: WatchReactions | null) {
  const result = state.round_result;
  if (state.phase !== "round_end" || !result) return;
  if (!watch && result.winner_team === ours) pending.special[ours] = true;
  const took = kittyCapture(state);
  if (took !== null) {
    pending.special[took] = true;
    const other = took === 0 ? 1 : 0;
    pending.droop = !watch?.fast && result.winner_team === took ? other : null;
  }
}
