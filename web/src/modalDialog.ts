import { focusables, heldIn } from "./tabStops";

/** Makes every element outside `keep` inert, up to the body, other modal
 *  layers included: nothing behind can take focus or a tap. `hide` also takes
 *  them from a screen reader, where the WebView does not know `inert` (before
 *  iOS 15.5). Returns the undo. */
export function inertAllOutside(keep: HTMLElement, hide = false): () => void {
  const undo: (() => void)[] = [];
  const mark = (el: HTMLElement, name: string, value: string) => {
    if (el.hasAttribute(name)) return;
    el.setAttribute(name, value);
    undo.push(() => el.removeAttribute(name));
  };
  for (let n: HTMLElement | null = keep; n && n !== document.body; n = n.parentElement) {
    for (const sib of Array.from(n.parentElement?.children ?? [])) {
      if (sib === n || !(sib instanceof HTMLElement)) continue;
      mark(sib, "inert", "");
      if (hide) mark(sib, "aria-hidden", "true");
    }
  }
  return () => { for (const u of undo) u(); };
}

/** Whether another modal layer is open inside `dialog`: a confirm, or a sheet
 *  drawn in it to stand over it (modalHosts.ts). One sliding out is inert. */
function covered(dialog: HTMLElement): boolean {
  return [...dialog.querySelectorAll("[aria-modal='true']")].some((el) => !heldIn(dialog, el, "[inert]"));
}

/** The keys a native modal dialog answers itself: Tab stays inside, both
 *  ways, and Escape is its `cancel` event. A key pressed in a layer over it
 *  comes up through it too, and is that layer's alone. */
function dialogKeys(dialog: HTMLElement): (e: KeyboardEvent) => void {
  return (e) => {
    if (covered(dialog)) return;
    if (e.key === "Escape" && !e.isComposing) {
      e.preventDefault();
      dialog.dispatchEvent(new Event("cancel", { cancelable: true }));
    }
    if (e.key !== "Tab") return;
    const stops = focusables(dialog);
    // -1 on the heading the dialog opens on: the way forward is the browser's
    const at = stops.indexOf(document.activeElement as HTMLElement);
    if (e.shiftKey ? at > 0 : at !== stops.length - 1) return;
    e.preventDefault();
    stops[e.shiftKey ? stops.length - 1 : 0]?.focus();
  };
}

/** What a dialog opened without `showModal` takes back when it closes. */
const standIns = new WeakMap<HTMLElement, () => void>();

/** Opens `dialog` as a modal. A WebView without `showModal` (iOS 15.0 to 15.3,
 *  which the app allows) knows no top layer: the dialog is shown where it
 *  stands, by its own fixed box, and what `showModal` would do is done here:
 *  its role, the page behind it held still and, with `keys`, Tab and Escape.
 *  A dialog that answers those two keys itself leaves `keys` out.
 *  `data-modal` marks one in the top layer, as `:modal` does from iOS 15.6. */
export function openModal(dialog: HTMLDialogElement, keys = false): void {
  if (typeof dialog.showModal === "function") {
    dialog.showModal();
    dialog.dataset.modal = "";
    return;
  }
  dialog.setAttribute("open", "");
  if (!dialog.hasAttribute("role")) dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  const free = inertAllOutside(dialog, true);
  const onKey = dialogKeys(dialog);
  if (keys) dialog.addEventListener("keydown", onKey);
  standIns.set(dialog, () => { free(); dialog.removeEventListener("keydown", onKey); });
}

export function closeModal(dialog: HTMLDialogElement): void {
  if (typeof dialog.close === "function") dialog.close();
  else dialog.removeAttribute("open");
  standIns.get(dialog)?.();
  standIns.delete(dialog);
}
