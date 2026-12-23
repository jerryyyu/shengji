/** What Tab can reach inside a box. */
const FOCUSABLE =
  "a[href], button:not([disabled]), input:not([disabled]):not([type='hidden']), select:not([disabled]), " +
  "textarea:not([disabled]), [tabindex]:not([tabindex='-1']), [contenteditable]:not([contenteditable='false'])";

/** Whether `el` is held back by something inside `box`. What holds the box's
 *  own page back does not count: the open box is over it, as a native modal
 *  dialog is outside its page's inertness. */
export function heldIn(box: HTMLElement, el: Element, by = "[inert], [hidden], [aria-hidden='true']"): boolean {
  const holder = el.closest(by);
  return holder !== null && box.contains(holder);
}

/** What Tab stops at inside `box`. */
export function focusables(box: HTMLElement): HTMLElement[] {
  return Array.from(box.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => !heldIn(box, el));
}
