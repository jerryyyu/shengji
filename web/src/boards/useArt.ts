import { useEffect, useState } from "react";
import type { TableBoard } from "./registry";
import type { BoardArt } from "./types";

const loaded = new Map<string, BoardArt>();

const ready = ({ id, drawn }: TableBoard): Promise<void> | null =>
  drawn.kind === "undrawn" || loaded.has(id) ? null : drawn.load().then((m) => { loaded.set(id, m.default); });

/** Loads what a table on `board` draws ahead of need: its art, the layer
 *  that draws it and the other players' rings. */
export const loadAhead = (board: TableBoard): Promise<unknown> =>
  Promise.allSettled([ready(board), import("./TableBoard"), import("./Rings")]);

/** `board`'s art once it has loaded; null before, and for a board with none
 *  (or whose art could not be read: its mat is a whole table by itself). */
export function useArt(board: TableBoard): BoardArt | null {
  const [, setN] = useState(0);
  useEffect(() => {
    let live = true;
    ready(board)?.then(() => { if (live) setN((n) => n + 1); }, () => {});
    return () => { live = false; };
  }, [board]);
  return loaded.get(board.id) ?? null;
}
