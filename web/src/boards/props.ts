// The window stills of a board that move when they are poked.
import { WINDOWS } from "./slots";
import type { BoardArt, Part, Poke, Still, WindowId } from "./types";

export type Prop = Still & { at: WindowId; poke: Poke };

export const propsOf = (art: BoardArt): Prop[] => art.still.filter((s): s is Prop => s.poke !== undefined && s.at in WINDOWS);

/** A prop as moving parts: its picture, `prop`, and what is drawn over it. */
export const propParts = ({ box, src, poke: { origin, parts } }: Prop): Part[] =>
  [{ id: "prop", box, src, ...(origin ? { origin } : {}), ...(parts ? { parts } : {}) }];
