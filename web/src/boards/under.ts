// What of a board a tap is for, at the table and in the Collection alike: a
// widget, a small thing that hops, or the widget that plays the centre art.
import { hopsOf } from "./props";
import { WINDOW_BOX, ZONE, spotOf } from "./slots";
import type { BoardArt, Box, PropId, TapId, Widget } from "./types";

type Point = readonly [number, number];
/** The board as drawn, in the px a tap is given in. */
export interface Drawn {
  /** Each widget's box, where it is drawn, and px to one of its units. */
  widget: (w: Widget) => { box: Box; k: number } | null;
  /** The boxes of the things that hop. */
  hops: readonly { id: PropId; box: Box }[];
  /** The middle of the centre art, and px to a unit there. */
  middle: Point;
  u: number;
  /** The least a touch area measures, in px. */
  least: number;
}

/** The things of `art` that hop, as `root` has them, each box as `box` measures it. */
export const hopsIn = (root: Element, art: BoardArt, box: (el: Element) => Box): Drawn["hops"] => hopsOf(art).flatMap(({ id }) => {
  const el = root.querySelector(`[data-hop="${id}"]`);
  return el ? [{ id, box: box(el) }] : [];
});

/** How far `at` is from the middle of `box`, as a share of a touch area `w` by `h`: over 1, outside. */
const share = ([x, y, bw, bh]: Box, at: Point, [w, h]: Point): number =>
  Math.max(Math.abs(at[0] - x - bw / 2) / (w / 2), Math.abs(at[1] - y - bh / 2) / (h / 2));

/** What a tap at `at` plays: the widget a finger there covers the nearest,
 *  then a small thing that hops, then the centre art's; null for bare felt. */
export function playedAt(art: BoardArt, at: Point, { widget, hops, middle, u, least }: Drawn): TapId | null {
  const area = (w: number, h: number): Point => [Math.max(w, least), Math.max(h, least)];
  const nearest = (all: readonly { id: TapId; far: number }[]) => all.filter(({ far }) => far <= 1).sort((a, b) => a.far - b.far)[0]?.id ?? null;
  const toy = nearest(art.widgets.flatMap((w) => {
    const drawn = widget(w);
    const [hw, hh] = spotOf(w).hit;
    return drawn ? [{ id: w.slot, far: share(drawn.box, at, area(hw * drawn.k, hh * drawn.k)) }] : [];
  }));
  return toy ?? nearest(hops.map(({ id, box }) => ({ id, far: share(box, at, area(WINDOW_BOX * u, WINDOW_BOX * u)) })))
    ?? (Math.hypot(at[0] - middle[0], at[1] - middle[1]) <= ZONE.up * u ? art.widgets.find((w) => w.plays)?.slot ?? null : null);
}
