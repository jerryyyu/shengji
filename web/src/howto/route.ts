// "How to play" lives in the URL hash like My games: `#/howto` opens the
// stepped guide at its first step and `#/howto/<n>` at step n, so the
// browser's back button walks the steps. Any other hash is not this page.
import { useEffect, useState } from "react";
import { pageOpened } from "../tapHaptic";

export type HowtoRoute = { step: number };

/** The step the hash asks for (at least 1; the guide clamps the top end);
 *  null when the hash is not a How to play route. */
export function parseHowto(hash: string): HowtoRoute | null {
  const m = /^#\/howto(?:\/(\d{1,6}))?\/?$/.exec(hash);
  if (!m) return null;
  return { step: Math.max(m[1] ? Number(m[1]) : 1, 1) };
}

function currentHash(): string {
  try {
    return window.location.hash ?? "";
  } catch {
    return "";
  }
}

// Count only entries pushed by this guide. A deep link starts at depth
// zero, and a browser Back restores the depth of the step it returns to.
function depth(): number {
  const n = window.history.state?.howtoDepth;
  return parseHowto(currentHash()) && Number.isSafeInteger(n) && n > 0 && n < window.history.length ? n : 0;
}

let closing = false;

export function openHowto(step = 1): void {
  try {
    const hash = step > 1 ? `#/howto/${step}` : "#/howto";
    if (closing || currentHash() === hash) return;
    const inside = parseHowto(currentHash()) !== null;
    window.history.pushState({ howtoDepth: depth() + 1 }, "", hash);
    if (!inside) pageOpened();
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  } catch {
    /* a sandboxed location */
  }
}

function leaveGuide(practice: boolean): boolean {
  if (closing || !parseHowto(currentHash())) return false;
  const landed = () => {
    closing = false;
    const play = window.location.pathname + window.location.search;
    // A direct link has no opener. Practice always needs Play, even from Me.
    if (parseHowto(currentHash())) window.history.replaceState(null, "", play);
    else if (practice && currentHash()) window.history.pushState(null, "", play);
  };
  try {
    const steps = depth();
    if (steps) {
      closing = true;
      // Resolve the destination before the route listeners read the URL.
      window.addEventListener("popstate", landed, { once: true, capture: true });
      window.history.go(-steps);
    } else {
      landed();
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    }
    return true;
  } catch {
    closing = false;
    window.removeEventListener("popstate", landed, true);
    return false;
  }
}

export function closeHowto(): void {
  leaveGuide(false);
}

export function leaveForPractice(): boolean {
  return leaveGuide(true);
}

export function useHowtoRoute(): HowtoRoute | null {
  const [route, setRoute] = useState(() => parseHowto(currentHash()));
  useEffect(() => {
    const on = () => setRoute(parseHowto(currentHash()));
    window.addEventListener("hashchange", on);
    window.addEventListener("popstate", on);
    return () => {
      window.removeEventListener("hashchange", on);
      window.removeEventListener("popstate", on);
    };
  }, []);
  return route;
}
