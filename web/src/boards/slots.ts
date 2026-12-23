// The four places a widget can sit, the same on every board: distances are
// in board units from the table's safe edge and the felt's top, scaled
// together with the board (`boardScale`).
import type { Box, SlotId, Spot, Widget, WindowId } from "./types";

export const SLOTS: Record<SlotId, Spot> = {
  E: { side: "right", x: 147, y: 22, draw: [40, 44], hit: [56, 44], spark: [37, 39], solid: true },
  // between the header's buttons and the right seat's name card, which stands highest while a phone deals
  R: { side: "right", x: 56, y: 72, draw: [52, 52], hit: [60, 56], spark: [50, 2], solid: true },
  F: { side: "right", x: 77, y: 244, draw: [44, 36], hit: [56, 44], spark: [42, 2], solid: false },
  L: { side: "left", x: 71, y: 102, draw: [44, 40], hit: [56, 56], spark: [42, 2], solid: false },
};

/** The table a board's units are px of. */
export const FRAME = { w: 844, h: 390 } as const;
/** The centre art zone round the middle of the trick cross: its width, and how far it reaches above and below. */
export const ZONE = { w: 518, up: 106, down: 112 } as const;
/** The free windows' middles, from the middle of the trick cross. A prop is a
 *  picture `WINDOW_BOX` square about one, everything in it within `WINDOW_R`.
 *  On a phone's table the upper two stand a little lower (boards.css). */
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

/** The CSS edge a spot is placed by and its distance from it, for a box `w` units wide at `u` px to a unit. */
export function edgeOf({ side, x, inFrom }: Spot, w: number, u: number): { edge: "left" | "right"; at: string } {
  const px = `${(x - w / 2) * u}px`;
  if (side === "centre") {
    const here = `50% + ${px}`;
    return { edge: "left", at: inFrom === undefined ? `calc(${here})` : `min(${here}, 100% - var(--safe-r, 0px) - ${(inFrom + w) * u}px)` };
  }
  return { edge: side, at: `calc(var(--safe-${side === "left" ? "l" : "r"}, 0px) + ${px})` };
}

/** Where `w` stands. */
export const spotOf = (w: Widget): Spot => w.spot ?? SLOTS[w.slot];

/** The area of the felt a tap may land in, `hit` units wide and high about the middle of what is drawn there, `u` px to a unit. */
export function hitArea([hw, hh]: Spot["hit"], [x, y, w, h]: Box, u: number): Box {
  return [x + w / 2 - (hw * u) / 2, y + h / 2 - (hh * u) / 2, hw * u, hh * u];
}

/** How a widget is drawn where its own place is taken: `k` of its size, its touch area's top at `y`. */
export interface Fit { k: number; y: number }
/** The smallest a widget is drawn before it is left out. */
const LEAST = 0.6;
/** The room for a touch area among `controls`, which it moves up or down for,
 *  by its own height at most, before it shrinks; null where there is none. */
export function fitAmong([x, y, w, h]: Box, controls: readonly Box[]): Fit | null {
  const over = controls.filter(([cx, , cw]) => cx < x + w && x < cx + cw).sort((a, b) => a[1] - b[1]);
  const fits: Fit[] = [];
  let top = 0;
  for (const [, cy, , ch] of [...over, [0, y + 2 * h, 0, 0] as const]) {
    const k = Math.min(1, (cy - top) / h);
    if (k >= LEAST) fits.push({ k, y: Math.min(Math.max(y, top), cy - h * k) });
    top = Math.max(top, cy + ch);
  }
  const near = fits.filter((f) => Math.abs(f.y - y) <= h);
  return near.sort((a, b) => b.k - a.k || Math.abs(a.y - y) - Math.abs(b.y - y))[0] ?? null;
}

export const meets = (a: Box, b: Box): boolean =>
  a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3];
