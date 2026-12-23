import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";
import type { BoardId } from "../registry";
import type { TapId } from "../types";
import { onSoundHost, soundHost } from "./host";
import { hushSounds, loadSounds, playSound } from "./player";

/** Where a board is drawn: your own table, one you only watch, which makes no
 *  sound, or the Collection's stage. */
type Where = "table" | "watched" | "collection";

export interface BoardSound {
  /** Your own tap started that act there. */
  tapped: (spot: TapId, act: string) => void;
  won: () => void;
  /** Fetches the board's file ahead of its first sound. */
  load: () => void;
}
const nothing = () => {};
const SILENT: BoardSound = { tapped: nothing, won: nothing, load: nothing };

/** How long a table is left to settle before the file is asked for, and the
 *  longest a browser that says when it is idle is waited on. */
const SETTLE_MS = 1500;
const IDLE_MS = 5000;

/** `go`, once the table is up and the page idle; returns how to call it off. */
function whenIdle(go: () => void): () => void {
  let idle = 0;
  const timer = setTimeout(() => {
    if (typeof requestIdleCallback === "function") idle = requestIdleCallback(go, { timeout: IDLE_MS });
    else go();
  }, SETTLE_MS);
  return () => {
    clearTimeout(timer);
    if (idle) cancelIdleCallback(idle);
  };
}

/** What `board` sounds like, drawn `where`. A table fetches its file once it
 *  is up and idle, the Collection at the first tap, and nobody with Sound off. */
export function useBoardSound(board: BoardId, where: Where): BoardSound {
  const host = useSyncExternalStore(onSoundHost, soundHost);
  const muted = useSyncExternalStore(useCallback((cb) => host?.subscribeMuted(cb) ?? nothing, [host]), () => host?.isMuted() ?? true);
  const on = host !== null && where !== "watched";
  const ahead = on && !muted && where === "table";
  useEffect(() => (ahead ? whenIdle(() => { void loadSounds(board); }) : undefined), [ahead, board]);
  // a table left, or another board shown, takes its sound with it
  useEffect(() => (on ? hushSounds : undefined), [on, board]);
  return useMemo(() => (on ? {
    tapped: (spot, act) => { playSound(board, `${spot}/${act}`); },
    won: () => { playSound(board, "won"); },
    load: () => { void loadSounds(board); },
  } : SILENT), [on, board]);
}
