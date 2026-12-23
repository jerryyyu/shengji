import { useEffect, useRef } from "react";

/** Whether a sheet or a dialog is open. */
export function modalOpen(): boolean {
  return document.querySelector("[aria-modal='true']") !== null;
}

/** Calls `due` once the page has stayed calm for `delay`: `watching`, with no
 *  sheet open. Each change to the page while it is calm starts the delay
 *  again once no sheet is open, so a sheet that was open when it ran out
 *  hands the moment on when it closes. It stops for good once `due` says so. */
export function useCalmMoment(watching: boolean, delay: number, due: () => boolean): void {
  const ask = useRef(due);
  ask.current = due;
  useEffect(() => {
    if (!watching) return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const arm = () => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
      if (modalOpen()) return;
      timer = setTimeout(() => {
        timer = null;
        if (!modalOpen() && ask.current()) watch.disconnect();
      }, delay);
    };
    const watch = new MutationObserver(() => { if (timer === null || modalOpen()) arm(); });
    watch.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["aria-modal"] });
    arm();
    return () => {
      watch.disconnect();
      if (timer !== null) clearTimeout(timer);
    };
  }, [watching, delay]);
}
