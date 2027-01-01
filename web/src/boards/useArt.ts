import { useEffect, useState } from "react";
import type { TableBoard } from "./registry";
import type { BoardArt } from "./types";

const loaded = new Map<string, BoardArt>();

const ready = ({ id, drawn }: TableBoard): Promise<void> | null =>
  drawn.kind === "undrawn" || loaded.has(id) ? null : drawn.load().then((m) => { loaded.set(id, m.default); });

/** Asks for the pictures an art names that are files of their own, wherever in it they stand. Nothing waits on them. */
const askFor = (art: BoardArt | undefined): void => {
  for (const src of new Set(JSON.stringify(art ?? null).match(/[^"\\(]+\.webp/g))) new Image().src = src;
};

/** Loads what a table on `board` draws ahead of need: its art and its
 *  pictures, the layer that draws it and the other players' rings. */
export const loadAhead = (board: TableBoard): Promise<unknown> =>
  Promise.allSettled([Promise.resolve(ready(board)).then(() => { askFor(loaded.get(board.id)); }), import("./TableBoard"), import("./Rings")]);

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
