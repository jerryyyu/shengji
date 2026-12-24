/** How long a table is left to settle before a sound's file is asked for, and
 *  the longest a browser that says when it is idle is waited on. */
const SETTLE_MS = 1500;
const IDLE_MS = 5000;

/** `go`, once the table is up and the page idle; returns how to call it off. */
export function whenIdle(go: () => void): () => void {
  let idle = 0;
  const timer = setTimeout(() => {
    if (typeof requestIdleCallback === "function") idle = requestIdleCallback(go, { timeout: IDLE_MS });
    else go();
  }, SETTLE_MS);
  return () => {
    clearTimeout(timer);
    if (idle) cancelIdleCallback(idle);
  };
}
