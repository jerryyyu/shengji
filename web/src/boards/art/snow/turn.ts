// How the snow globe turns: one curve, for the parts that turn and for the
// water in it. It is drawn back, turns, runs a little past upright and comes
// back. Degrees; clockwise is positive.

export const TURN = { wind: 180, stop: 1400, settle: 1700, back: 14, over: 4 } as const;
/** An act of the globe, in ms, and the snow on the wreath and the pines at each level. */
export const SHAKE_MS = 3500;
export const LYING = [0, 0.3, 0.55, 0.8, 1] as const;
/** The fifth shake empties it, and turns three times in place of two. */
export const EMPTIES = 4;
export const turnsOf = (level: number): number => (level === EMPTIES ? 3 : 2);
/** Which way the globe goes from `level`: every other shake back the other way. */
export const wayOf = (level: number): 1 | -1 => (level % 2 ? -1 : 1);

export const clamp = (v: number, a: number, b: number): number => Math.min(b, Math.max(a, v));
export const lerp = (a: number, b: number, k: number): number => a + (b - a) * k;
/** From 0 at `a` to 1 at `b`, slow at both. */
export const smooth = (a: number, b: number, v: number): number => { const k = clamp((v - a) / (b - a), 0, 1); return k * k * (3 - 2 * k); };

/** Fastest a third of the way in, then a long ease to rest. */
const eased = (k: number): number => { const u = clamp(k, 0, 1); return u * u * (6 - 8 * u + 3 * u * u); };
/** Where the globe is `ms` into a shake of `turns` turns. */
export function turnedAt(ms: number, turns: number): number {
  const { wind, stop, settle, back, over } = TURN;
  if (ms <= 0) return 0;
  if (ms <= wind) return -back * Math.sin((Math.PI * ms) / (2 * wind)) ** 2;
  if (ms <= stop) return -back + (360 * turns + back + over) * eased((ms - wind) / (stop - wind));
  return ms <= settle ? 360 * turns + over * (1 - smooth(stop, settle, ms)) : 360 * turns;
}
/** Degrees a second. */
export const speedAt = (ms: number, turns: number): number => (turnedAt(ms + 2, turns) - turnedAt(ms - 2, turns)) * 250;
/** How much of the turning picture is its smeared copy: a sharp wreath at speed would strobe. */
export const smearAt = (ms: number, turns: number): number => clamp((Math.abs(speedAt(ms, turns)) - 240) / 600, 0, 1);

/** The same numbers every time for one seed. */
export function seeded(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
