// The inside of the box, seen through its mouth: two walls, the rim, and
// tissue paper in folds that parts as the board comes up between its leaves.
import { lerp, outline } from "../space";
import type { RGB, V3 } from "../space";
import { CARD, lit, shadeAt, shaded, solid } from "./shapes";
import type { Shape } from "./shapes";

/** The mouth: left, right, front and back; how high its rim is and the walls' foot; the walls' thickness. */
const [LEFT, RIGHT, FRONT, BACK, RIM, FOOT, WALL] = [4, 110, 4, 108, -22, -78, 2.6];
const [TISSUE, DARK]: readonly RGB[] = [[240, 226, 200], [22, 12, 3]];

/** A wall from `a` to `b`, dimmer by `dim`, darker into its corners by `corners`. */
function wall(a: V3, b: V3, { way, dim, corners: [first, last], glow }: { way: V3; dim: number; corners: readonly (readonly [reach: number, dark: number])[]; glow: number }): Shape[] {
  const down = (p: V3): V3 => [p[0], p[1], FOOT];
  const [p, low] = [outline([a, b, down(b), down(a)]), [b[0], b[1], RIM - 50] as const];
  const corner = (from: V3, to: V3, [reach, dark]: readonly [number, number]): Shape => { const end = lerp(from, to, reach); return shaded([from, down(from), down(end), end], DARK, [dark, 0]); };
  return [
    { is: "blend", p, along: [p[0], p[1], p[0], p[1] + 50], c: solid(shadeAt(a, { way, colour: CARD, glow: glow * 0.3, dim: 0.3 * dim })), to: solid(shadeAt(low, { way, colour: CARD, glow: glow * 3.2, dim: 0.26 * dim })) },
    corner(a, b, first), corner(b, a, last),
  ];
}
const rim = (x0: number, x1: number, y0: number, y1: number) => (glow: number): Shape => (
  lit([[x0, y0, RIM], [x1, y0, RIM], [x1, y1, RIM], [x0, y1, RIM]], { way: [0, 0, 1], colour: [176, 208, 180], glow: glow * 1.4 }));
const [BACK_RIM, LEFT_RIM] = [rim(LEFT, RIGHT, BACK - WALL, BACK), rim(LEFT, LEFT + WALL, FRONT, BACK)];

/** A sheet from `from` to `to`, its edge `high` with folds of `folds`, down to `foot`; one that `parts` opens in its middle. */
interface Leaf { from: V3; to: V3; high: number; folds: number; phase: number; way: V3; foot: number; parts: boolean }
const LEAVES: readonly Leaf[] = [
  { from: [LEFT + 8, BACK - 9, 0], to: [RIGHT - 8, BACK - 12, 0], high: -17.6, folds: 1.7, phase: 0.4, way: [0, -1, 0.2], foot: RIM - 30, parts: false },
  { from: [LEFT + 9, FRONT + 16, 0], to: [LEFT + 12, BACK - 14, 0], high: -18, folds: 1.6, phase: 2.1, way: [1, 0, 0.2], foot: RIM - 30, parts: false },
  { from: [LEFT + 18, BACK - 36, 0], to: [RIGHT - 14, BACK - 42, 0], high: -19, folds: 2, phase: 1.2, way: [0, -1, 0.3], foot: RIM - 30, parts: true },
];
const NEAREST: Leaf = { from: [LEFT + 14, FRONT + 9, 0], to: [RIGHT - 12, FRONT + 9, 0], high: -18.6, folds: 1.8, phase: 3, way: [0, -1, 0.3], foot: RIM + 0.2, parts: true };
const FOLDS = 22;

/** The leaf's edge at `u` along it, drawn aside and down as it opens by `open`. */
function edgeAt({ from, to, high, folds, phase }: Leaf, u: number, open: number): V3 {
  const p = lerp(from, to, u);
  const off = Math.abs(u - 0.5);
  const z = high + folds * (0.62 * Math.sin(u * 9.4 + phase) + 0.38 * Math.sin(u * 21 + phase * 2.3)) - open * 4 * (1 - off * 2);
  return [p[0] + (u < 0.5 ? -1 : 1) * open * 22 * (1 - off * 0.6), p[1] + open * 3, z];
}
/** One piece of it, by its edge: the sheet, and a soft crease at every fourth fold. */
function sheet(edge: readonly V3[], { way, foot }: Leaf, glow: number): Shape[] {
  const middle = edge[edge.length >> 1];
  const p = outline([...edge, ...[...edge].reverse().map((e): V3 => [e[0], e[1], foot])]);
  const tone = (at: V3, warm: number, dim: number) => solid(shadeAt(at, { way, colour: TISSUE, glow: glow * warm, dim }), 0.97);
  const creases = edge.flatMap((a, n): Shape[] => {
    if (n < 2 || n >= edge.length - 2 || (n - 2) % 4 !== 0) return [];
    const b = edge[n + 1];
    const c = outline([a, b, [b[0], b[1], Math.max(foot, b[2] - 12)], [a[0], a[1], Math.max(foot, a[2] - 12)]]);
    return [{ is: "blend", p: c, along: [c[0], c[1], c[2], c[3]], c: [120, 92, 50, 0.16], to: [120, 92, 50, 0] }];
  });
  return [{ is: "blend", p, along: [p[0], p[1] - 4, p[0], p[1] + Math.max(8, middle[2] - foot) + 2], c: tone(middle, 0.5, 0.58), to: tone([middle[0], middle[1], foot], 2.4, 0.5) }, ...creases];
}
function tissue(leaf: Leaf, glow: number, parted: number): Shape[] {
  const open = leaf.parts ? parted : 0;
  const split = open > 0.12;
  const edge = Array.from({ length: FOLDS + 1 }, (_, n) => n / FOLDS).filter((u) => !split || Math.abs(u - 0.5) >= 0.07).map((u) => edgeAt(leaf, u, open));
  const half = edge.length / 2;
  return (split ? [edge.slice(0, half), edge.slice(half)] : [edge]).flatMap((piece) => sheet(piece, leaf, glow));
}

/** All of it behind the board, the tissue opened by `parted`. */
export const insideShapes = (glow: number, parted: number): Shape[] => {
  const [left, right, back] = [LEFT + WALL, RIGHT - WALL, BACK - WALL];
  const behind = wall([left, back, RIM], [right, back, RIM], { way: [0, -1, 0], dim: 1, corners: [[0.2, 0.55], [0.16, 0.5]], glow });
  const beside = wall([left, FRONT + WALL, RIM], [left, back, RIM], { way: [1, 0, 0], dim: 0.7, corners: [[0.2, 0.5], [0.24, 0.55]], glow });
  // the walls first, then their corners, where one's dark falls over the other
  return [behind[0], beside[0], behind[1], beside[2], behind[2], beside[1], BACK_RIM(glow), LEFT_RIM(glow), ...LEAVES.flatMap((leaf) => tissue(leaf, glow, parted))];
};
/** The leaf in front of the board. */
export const nearestTissue = (glow: number, parted: number): Shape[] => tissue(NEAREST, glow, parted);
/** The rim's near edge, caught by the light. */
export const rimLight = (glow: number): Shape => ({ is: "line", p: outline([[LEFT, FRONT, RIM], [RIGHT, FRONT, RIM], [RIGHT, BACK, RIM]]), c: [255, 226, 160, 0.7 * glow], wide: 1.2 });
