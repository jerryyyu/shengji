import { useEffect, useState } from "react";
import type { TableBoard } from "./registry";
import type { BoardArt } from "./types";

const loaded = new Map<string, BoardArt>();

/** `board`'s art once it has loaded; null before, and for a board with none
 *  (or whose art could not be read: its mat is a whole table by itself). */
export function useArt({ id, drawn }: TableBoard): BoardArt | null {
  const [, setN] = useState(0);
  useEffect(() => {
    if (drawn.kind !== "art" || loaded.has(id)) return;
    let live = true;
    drawn.load().then((m) => { loaded.set(id, m.default); if (live) setN((n) => n + 1); }, () => {});
    return () => { live = false; };
  }, [id, drawn]);
  return drawn.kind === "art" ? loaded.get(id) ?? null : null;
}
