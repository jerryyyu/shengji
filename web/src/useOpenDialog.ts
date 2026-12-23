import { useEffect } from "react";
import type { RefObject } from "react";
import { lastInputModality } from "./inputModality";

/** Opens the dialog in `ref` as a modal while it is mounted, `first` (a
 *  selector in it) focused; closing gives focus back to what had it. */
export function useOpenDialog(ref: RefObject<HTMLDialogElement | null>, first: string): void {
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const previous = document.activeElement;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    dialog.querySelector<HTMLElement>(first)?.focus({ focusVisible: lastInputModality() === "keyboard" });
    return () => {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  }, [ref, first]);
}
