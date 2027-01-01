// A tap on the table's felt: where it landed in the table's own frame, and
// what it is not. The companions and the board's widgets read it alike.
import type { Rect, Spot } from "./seatZones";

/** What a tap on the felt is not: a card, a played trick, a seat, a
 *  control, a panel, or a companion. */
export const NOT_FELT = "button, a, input, textarea, select, label, [role='button'], [role='switch'], .card, .hand, .hand-line, "
  + ".trick-play, .opponent, .hud, .you-row, .action-bar, .deal-deck, .chat-panel, .modal, .panel, .last-trick-panel, .tc-walk";

/** An open panel: while one is up a tap on the felt is not for your companion. */
export const PANELS = ".hud-menu, .last-trick-panel, .chat-panel";

/** A box as the screen has it, in the table's own frame: a portrait phone
 *  draws the table turned a quarter turn clockwise (`.app.rotated`), so a
 *  screen box there is turned back. */
export function framed(el: Element, b: { left: number; top: number; width: number; height: number }): Rect {
  if (!el.closest(".app.rotated")) return { x: b.left, y: b.top, w: b.width, h: b.height };
  const W = window.innerWidth;
  return { x: b.top, y: W - (b.left + b.width), w: b.height, h: b.width };
}

/** A tap's point in the table's own frame. */
export function framedPoint(el: Element, x: number, y: number): Spot {
  return el.closest(".app.rotated") ? { x: y, y: window.innerWidth - x } : { x, y };
}

/** The played and declared cards and their labels. The trick area lets a touch
 *  through to the felt, so one on them is told by where they are drawn. */
const PLAYED = ".trick-play .card, .trick-play .trick-tag > *";
export const onPlayed = (felt: Element, { clientX: x, clientY: y }: MouseEvent): boolean => [...felt.querySelectorAll(PLAYED)].some((el) => {
  const b = el.getBoundingClientRect();
  return x >= b.left && x <= b.right && y >= b.top && y <= b.bottom;
});
