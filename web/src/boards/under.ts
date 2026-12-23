// What of a board a tap is for, at the table and in the Collection alike: a
// widget, or the one that plays the prop or the centre art under the finger.
import { ZONE, spotOf } from "./slots";
import type { BoardArt, Box, SlotId, Widget } from "./types";

type Point = readonly [number, number];
/** The board as drawn, in the px a tap is given in. */
export interface Drawn {
  /** Each widget's box, where it is drawn, and px to one of its units. */
  widget: (w: Widget) => { box: Box; k: number } | null;
  /** The boxes of what stands on the table. */
  props: readonly Box[];
  /** The middle of the centre art, and px to a unit there. */
  middle: Point;
  u: number;
  /** The least a touch area measures, in px. */
  least: number;
}

/** How far `at` is from the middle of `box`, as a share of a touch area `w` by `h`: over 1, outside. */
const share = ([x, y, bw, bh]: Box, at: Point, [w, h]: Point): number =>
  Math.max(Math.abs(at[0] - x - bw / 2) / (w / 2), Math.abs(at[1] - y - bh / 2) / (h / 2));

/** The widget a tap at `at` plays, of what a finger there covers the nearest; null for bare felt. */
export function playedAt(art: BoardArt, at: Point, { widget, props, middle, u, least }: Drawn): SlotId | null {
  const plays = (what: "centre" | "props") => art.widgets.find((w) => w.plays?.includes(what))?.slot ?? null;
  const area = (w: number, h: number): Point => [Math.max(w, least), Math.max(h, least)];
  const near = [
    ...art.widgets.flatMap((w): { slot: SlotId | null; far: number }[] => {
      const drawn = widget(w);
      const [hw, hh] = spotOf(w).hit;
      return drawn ? [{ slot: w.slot, far: share(drawn.box, at, area(hw * drawn.k, hh * drawn.k)) }] : [];
    }),
    ...props.map((box) => ({ slot: plays("props"), far: share(box, at, area(box[2], box[3])) })),
  ].sort((a, b) => a.far - b.far)[0];
  if (near && near.far <= 1) return near.slot;
  return Math.hypot(at[0] - middle[0], at[1] - middle[1]) <= ZONE.up * u ? plays("centre") : null;
}
