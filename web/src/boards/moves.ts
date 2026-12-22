// The moves the boards' acts are written with: rows of time, transform, opacity.
import type { Act, Pose, Row } from "./types";

const fixed = (n: number): number => Number(n.toFixed(1));
export const move = (x: number, y: number, turn = 0): string => `translate(${fixed(x)}px, ${fixed(y)}px) rotate(${fixed(turn)}deg)`;
export const turn = (deg: number): string => `rotate(${deg}deg)`;
export const down = (y: number): string => `translateY(${y}px)`;
export const scale = (k: number): string => `scale(${Number(k.toFixed(3))})`;

/** From opacity `from` to `to`, `ms` long, starting at `at`. */
export const fade = (at: number, ms: number, from = 0, to = 1): Row[] => [[at, null, from], [at + ms, null, to]];
export const fadeOut = (at: number, ms: number): Row[] => fade(at, ms, 1, 0);

const NUMBER = /-?\d+(\.\d+)?(?=px|deg|\))/g;

/** `a` moved `k` of the way to `b`, the same functions with other numbers. */
function between(a: string, b: string, k: number): string {
  const to = b.match(NUMBER) ?? [];
  let i = 0;
  return a.replace(NUMBER, (n) => String(Number((Number(n) + (Number(to[i++]) - Number(n)) * k).toFixed(2))));
}

function rowAt(rows: readonly Row[], ms: number): { transform?: string; opacity?: number } {
  const n = rows.findIndex(([at]) => at > ms);
  const b = rows[n === -1 ? rows.length - 1 : n];
  const a = rows[n === -1 ? rows.length - 1 : Math.max(0, n - 1)];
  const k = b[0] === a[0] ? 0 : Math.min(1, Math.max(0, (ms - a[0]) / (b[0] - a[0])));
  const [, ta, oa] = a;
  const [, tb, ob] = b;
  return {
    ...(ta === null || tb === null ? {} : { transform: between(ta, tb, k) }),
    ...(typeof oa === "number" && typeof ob === "number" ? { opacity: oa + (ob - oa) * k } : {}),
  };
}

/** An act held still, for Reduce Motion: how its parts stand at `at` ms, for `ms`.
 *  Parts whose rows need the table's places are left as they rest. */
export const heldAt = (rows: Act["rows"], at: number, ms: number): NonNullable<Act["still"]> => ({
  ms, pose: Object.fromEntries(Object.entries(rows).flatMap(([id, r]): [string, Pose[string]][] => (typeof r === "function" ? [] : [[id, rowAt(r, at)]]))),
});
