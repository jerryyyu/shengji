// The Tractor's wheels as it goes: they turn as far as it does, and stand at
// the angle it stopped at until it goes on from there. The angle is kept on
// the figure's own box, so it outlives the drawing in it (a cheer, a
// special); the lugs and the bolts turn inside it.
import { walkAt } from "./flair";

/** Each wheel: its part, the box's property its angle stands in, and its radius in the drawing's units. */
const WHEELS = [[".cmp-wheel-b", "--wheel-b", 72], [".cmp-wheel-f", "--wheel-f", 46]] as const;
const TURN = 2 * Math.PI;
/** How far a wheel of radius `r` has turned, in radians within one turn, after the figure has gone `far` figures. */
const angleAt = (far: number, r: number): number => ((far * 400) / r) % TURN;
const NOWHERE = { x: 0, y: 0 }, THERE = { x: 1, y: 0 };

export class Wheels {
  /** How far it has gone in all, in figures: where the walk in flight ends. */
  private gone = 0;
  private roll: { box: HTMLElement; far: number; t0: number; ms: number } | null = null;

  /** Turn the wheels of the drawing in `box` through a walk of `far` figures, on the walk's own ease: `ms` long, from
   *  `delay` on. The animations are the walk's to cancel, with `stop`. */
  go(box: HTMLElement, far: number, { ms, delay }: { ms: number; delay: number }): Animation[] {
    this.gone += far;
    this.roll = { box, far, t0: performance.now() + delay, ms };
    this.stand(box);
    return WHEELS.flatMap(([part, , r]) => [...box.querySelectorAll(part)].map((g) =>
      g.animate([{ transform: `rotate(${(-far * 400) / r}rad)` }, { transform: "rotate(0rad)" }],
        { duration: ms, easing: "ease-in-out", delay, fill: "backwards" })));
  }

  /** The walk ends where the figure is now: the wheels stand as far round as it got. */
  stop(): void {
    const w = this.roll;
    this.roll = null;
    if (!w) return;
    const share = Math.min(1, Math.max(0, (performance.now() - w.t0) / w.ms));
    this.gone -= w.far * (1 - walkAt(NOWHERE, THERE, share).x);
    this.stand(w.box);
  }

  private stand(box: HTMLElement): void {
    for (const [, name, r] of WHEELS) box.style.setProperty(name, `${angleAt(this.gone, r).toFixed(4)}rad`);
  }
}
