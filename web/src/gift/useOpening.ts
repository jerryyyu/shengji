import { useCallback, useEffect, useRef, useState } from "react";
import type { RefObject } from "react";
import { prefersReducedMotion } from "../motion";
import { liveIn } from "./art/live";
import type { Live } from "./art/live";
import { layoutOf, open, standOpen } from "./opening";
import { loadDrawn } from "./pictures";
import { loadGiftSound, openingHeard } from "./sound";

export type Phase = "closed" | "opening" | "open";

/** The gift in `gift`, closed until `press` opens it; pressed again on the way
 *  it stands open. So it does where the page is hidden or turned meanwhile:
 *  its moment is not played to nobody, nor by the wrong measures. */
export function useOpening(gift: RefObject<HTMLElement | null>): { phase: Phase; press: () => void } {
  const [phase, setPhase] = useState<Phase>("closed");
  const now = useRef<Phase>("closed");
  const live = useRef<Live | null>(null);
  const finish = useRef<(() => void) | null>(null);
  /** Whether it opens by its moves, which end closer to the board, or fades. */
  const moves = useRef(false);
  const go = useCallback((next: Phase) => { now.current = next; setPhase(next); }, []);
  const settle = useCallback(() => {
    if (now.current !== "opening") return;
    finish.current?.();
    finish.current = null;
    go("open");
  }, [go]);

  useEffect(() => {
    const el = gift.current;
    if (!el) return;
    const drawing = liveIn(el);
    live.current = drawing;
    // one that does not arrive leaves the lid to vanish in the snow it throws
    if (drawing) void loadDrawn().then(drawing.dress, () => {});
    loadGiftSound();
    let layout = layoutOf(el);
    const turned = () => {
      const next = layoutOf(el);
      if (next === layout) return;
      layout = next;
      settle();
      if (now.current === "open") standOpen(el, moves.current);
    };
    const seen = () => { if (document.visibilityState === "hidden") settle(); else drawing?.again(); };
    window.addEventListener("resize", turned);
    document.addEventListener("visibilitychange", seen);
    return () => {
      window.removeEventListener("resize", turned);
      document.removeEventListener("visibilitychange", seen);
      finish.current?.();
      drawing?.leave();
    };
  }, [gift, settle]);

  const press = useCallback(() => {
    if (now.current === "opening") { settle(); return; }
    if (now.current === "open" || !gift.current) return;
    go("opening");
    const still = prefersReducedMotion() || live.current === null;
    moves.current = !still;
    const hush = openingHeard(still);
    const stand = open(gift.current, { live: live.current, still }, () => { finish.current = null; go("open"); });
    finish.current = () => { hush(); stand(); };
  }, [gift, go, settle]);
  return { phase, press };
}
