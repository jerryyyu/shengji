// The small still things on a board: a tap makes one hop where it stands, and
// nothing else. Its shadow stays on the table, and whatever lies over it (snow,
// its light) goes up with it.
import type { BoardArt, Hop, Part, Poke, Row } from "./types";

/** Every one of them, stills and lily pads alike. */
export const hopsOf = (art: BoardArt): Hop[] => [...art.still, ...(art.fixtures ?? [])].flatMap(({ hop }) => (hop ? [hop] : []));

/** The names of `parts` and of all inside them. */
export const idsOf = (parts: readonly Part[]): string[] => parts.flatMap((p) => [p.id, ...idsOf(p.parts ?? [])]);

const HOP_MS = 350;
const at = (y: number, wide: number, tall: number) => `translateY(${y}px) scale(${wide}, ${tall})`;
/** One hop `up` px high: a dip, up, and a touch of squash on landing. The
 *  runner lets a second tap pass while it plays and drops it under Reduce Motion. */
export function hopping(up: number): Poke {
  const rows: readonly Row[] = [[0, at(0, 1, 1), null, "ease-in"], [50, at(0, 1.04, 0.95), null, "ease-out"], [180, at(-up, 0.98, 1.03), null, "ease-in"],
    [290, at(0, 1.05, 0.93), null, "ease-out"], [HOP_MS, at(0, 1, 1)]];
  return { act: { ms: HOP_MS, rows: { prop: rows, over: rows } } };
}
