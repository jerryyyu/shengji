// The hand Moon Rooftop is drawn with: a seeded die, smooth lines and leaves.

export type Point = readonly [number, number];
/** Px to a hundredth, as short as it is written. */
export const px = (n: number): string => String(Math.round(n * 100) / 100);
export const at = ([x, y]: Point): string => `${px(x)} ${px(y)}`;

/** Numbers from 0 to 1, the same ones each time for a `seed`. */
export function dice(seed: number): () => number {
  let a = seed;
  return () => {
    a = Math.trunc(a + 0x6d2b79f5);
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A smooth line through `points`, round to the first again where it is `closed`. */
export function smooth(points: readonly Point[], closed = false, k = 1 / 6): string {
  const n = points.length;
  const p = (i: number): Point => (closed ? points[(i + n) % n] : points[Math.max(0, Math.min(n - 1, i))]);
  const curve = (i: number) => {
    const [a, b, c, d] = [p(i - 1), p(i), p(i + 1), p(i + 2)];
    return `C${at([b[0] + (c[0] - a[0]) * k, b[1] + (c[1] - a[1]) * k])} ${at([c[0] - (d[0] - b[0]) * k, c[1] - (d[1] - b[1]) * k])} ${at(c)}`;
  };
  return `M${at(p(0))}${Array.from({ length: closed ? n : n - 1 }, (_, i) => curve(i)).join("")}${closed ? "Z" : ""}`;
}

/** A leaf from its stem at `from`, pointing `deg`: its shape, its rib and its upper edge. */
export function leaf([x, y]: Point, deg: number, long: number, wide: number): { shape: string; rib: string; edge: string } {
  const a = (deg * Math.PI) / 180;
  const [c, s] = [Math.cos(a), Math.sin(a)];
  const tip: Point = [x + c * long, y + s * long];
  const side = (k: number): Point => [x + c * long * 0.45 - s * wide * k, y + s * long * 0.45 + c * wide * k];
  const edge = `M${at([x, y])}Q${at(side(1))} ${at(tip)}`;
  return { shape: `${edge}Q${at(side(-1))} ${at([x, y])}Z`, rib: `M${at([x, y])}L${at(tip)}`, edge };
}
