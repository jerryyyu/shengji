// The gift's solids as it waits, opens and stands open: the ribbon tied on the
// box, a loop while it opens, and the open box after. At rest nothing runs.
import { LID_END } from "./box/lid";
import type { Drawn } from "./cut";
import { painterOn } from "./painter";

/** A phone that shows this many frames in a row so far apart, in ms, cannot keep
 *  up: from there on it has a plainer lid and less powder. A longer gap is a stall. */
const SLOW = { frames: 5, gap: 24, stall: 200 } as const;
let little = false;

export interface Live {
  /** The pictures the lid and its snow are cut from have arrived. */
  dress: (drawn: Drawn) => void;
  /** Draws the opening by `clock`, ms into it, to its end. */
  run: (clock: () => number) => void;
  /** The open box, at once. */
  stand: () => void;
  /** The picture at rest again: a phone may drop a canvas's while the app is away. */
  again: () => void;
  /** Stops, and gives back every canvas. */
  leave: () => void;
}

/** The solids of `gift`, the ribbon drawn; null where no canvas can be had. */
export function liveIn(gift: Element): Live | null {
  const painter = painterOn(gift);
  if (!painter) return null;
  let frame = 0;
  let open = false;
  let gone = false;
  const leave = () => {
    gone = true;
    cancelAnimationFrame(frame);
    painter.leave();
  };
  /** A canvas that fails takes the solids with it, never the gift. */
  const attempt = (go: () => void) => {
    if (gone) return;
    try { go(); } catch { leave(); }
  };
  const rest = () => { painter.still(open ? LID_END : 0); };
  const stand = () => {
    cancelAnimationFrame(frame);
    frame = 0;
    open = true;
    painter.spare();
    rest();
  };
  const run = (clock: () => number) => {
    let [slow, before] = [0, performance.now()];
    const next = () => { frame = requestAnimationFrame((now) => { attempt(() => { step(now); }); }); };
    const step = (now: number) => {
      const [ms, gap] = [clock(), now - before];
      before = now;
      if (ms > 100 && gap < SLOW.stall) slow = gap > SLOW.gap ? slow + 1 : 0;
      little ||= slow >= SLOW.frames;
      if (ms >= LID_END) { stand(); return; }
      painter.draw(ms, little);
      next();
    };
    next();
  };
  attempt(rest);
  return {
    dress: (drawn) => { attempt(() => { if (!open) painter.dress(drawn); }); },
    run, stand: () => { attempt(stand); }, again: () => { attempt(() => { if (frame === 0) rest(); }); }, leave,
  };
}
