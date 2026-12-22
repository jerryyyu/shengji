// The four places a widget can sit, the same on every board: distances are
// in board units from the table's safe edge and the felt's top, scaled
// together with the board (`boardScale`).
import type { Box, SlotId, WindowId } from "./types";

export interface Slot {
  /** The side it is measured from, and its middle's distance from that side's safe edge. */
  side: "left" | "right";
  x: number;
  /** Its middle, from the felt's top. */
  y: number;
  /** The drawing's width and height, and the area a tap may land in. */
  draw: readonly [number, number];
  hit: readonly [number, number];
  /** Companions walk round it; the others are low or on the wall, and one may stand before them. */
  solid: boolean;
}

export const SLOTS: Record<SlotId, Slot> = {
  E: { side: "right", x: 147, y: 22, draw: [40, 44], hit: [56, 44], solid: true },
  R: { side: "right", x: 56, y: 86, draw: [52, 52], hit: [60, 60], solid: true },
  F: { side: "right", x: 77, y: 244, draw: [44, 36], hit: [56, 44], solid: false },
  L: { side: "left", x: 71, y: 102, draw: [44, 40], hit: [56, 56], solid: false },
};

/** The table a board's units are px of. */
export const FRAME = { w: 844, h: 390 } as const;
/** The centre art zone round the middle of the trick cross: its width, and how far it reaches above and below. */
export const ZONE = { w: 518, up: 106, down: 112 } as const;
/** The free windows' middles, from the middle of the trick cross. A prop is a
 *  picture `WINDOW_BOX` square about one, everything in it within `WINDOW_R`. */
export const WINDOWS: Record<WindowId, readonly [number, number]> = {
  "window-tl": [-128, -84], "window-tr": [128, -84], "window-bl": [-128, 90], "window-br": [128, 90],
};
export const WINDOW_IDS = ["window-tl", "window-tr", "window-bl", "window-br"] as const satisfies readonly WindowId[];
export const WINDOW_R = 22;
export const WINDOW_BOX = 48;
/** A felt this tall or shorter is a phone's, where a board is drawn at its own size. */
const PHONE_FELT = 500;

export const isPhoneFelt = (height: number): boolean => height <= PHONE_FELT;

/** Px to a board unit on a felt `height` px tall. */
export const boardScale = (height: number): number =>
  isPhoneFelt(height) ? 1 : Math.min(1.6, Math.max(1, height / FRAME.h));

export const isSlot = (raw: string | undefined): raw is SlotId => raw !== undefined && raw in SLOTS;

/** The area of the felt a tap may land in for the widget in `slot` drawn at `drawn`, `u` px to a unit. */
export function hitArea(slot: SlotId, [x, y, w, h]: Box, u: number): Box {
  const [hw, hh] = SLOTS[slot].hit;
  return [x + w / 2 - (hw * u) / 2, y + h / 2 - (hh * u) / 2, hw * u, hh * u];
}

export const meets = (a: Box, b: Box): boolean =>
  a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3];
