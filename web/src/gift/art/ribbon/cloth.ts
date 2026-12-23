// One length of ribbon: a curve with a width that turns along it, cut into short
// pieces, each shaded from its own normal, satin on one side and duller on the other.
import { LIGHT, VIEW, add, cross, dot, drawnAt, lerp, mul, norm, sub, within } from "../space";
import type { Outline, RGB, V3 } from "../space";

/** Four corners in the scene, and the colour at its two ends (one where they are alike). */
export interface Quad { z: number; p: Outline; c: RGB; to?: RGB }
/** The part of the box a shadow falls on. */
export type Face = "top" | "lip" | "front" | "side";
export interface Shadow { on: Face; p: Outline; a: number }
/** What is drawn so far; `fine` for the picture that stays. */
export interface Drawing { quads: Quad[]; shadows: Shadow[]; fine: boolean }

/** Centres, the way the width lies at each, and half of it. */
export interface Length { at: readonly V3[]; across: readonly V3[]; half: (n: number) => number }
interface Hang {
  /** Drawn this much nearer. */
  near: number;
  /** The satin side's way at each point; the curve's own when absent. */
  out?: readonly V3[];
  /** Light it has besides the light's. */
  extra?: (n: number) => number;
  /** How far it is from the box, towards the viewer. */
  ahead?: readonly number[];
  /** An end cut to a swallowtail. */
  cutFirst?: boolean;
  cutLast?: boolean;
}

export const HALF = 7.4;
const SHINE = norm(add(LIGHT, VIEW));
type Stop = readonly [at: number, colour: RGB];
const SATIN: readonly Stop[] = [[0, [104, 68, 18]], [0.34, [176, 128, 46]], [0.6, [226, 182, 92]], [0.82, [246, 220, 150]], [1, [255, 247, 218]]];
const BACK: readonly Stop[] = [[0, [96, 64, 18]], [0.5, [158, 114, 42]], [1, [204, 160, 78]]];
/** Across the width: where its four lanes meet, and the tilt of each, which rounds it. */
const EDGES = [-1, -0.5, 0.08, 0.58, 1];
const TILTS = [-0.62, -0.14, 0.2, 0.66];
const middle = (lane: number) => lane === 1 || lane === 2;

function toned(stops: readonly Stop[], shade: number): RGB {
  const v = within(shade);
  let n = 1;
  while (n < stops.length - 1 && stops[n][0] < v) n++;
  const [[from, a], [to, b]] = [stops[n - 1], stops[n]];
  const t = (v - from) / (to - from);
  const mix = (k: 0 | 1 | 2) => Math.round(a[k] + (b[k] - a[k]) * t);
  return [mix(0), mix(1), mix(2)];
}

/** Where cloth `ahead` of the box is drawn: it grows as it nears the viewer, which nothing on the box does. */
function nearer(p: V3, ahead: number): readonly [number, number] {
  const [x, y] = drawnAt(p);
  if (ahead <= 0) return [x, y];
  const f = 1 / (1 - ahead / 430);
  return [163 + (x - 163) * f, 150 + (y - 150) * f];
}

/** The way each point's satin side faces. */
function normals({ at, across }: Length, out?: readonly V3[]): V3[] {
  const last = at.length - 1;
  return at.map((_, n) => {
    const way = norm(cross(norm(sub(at[Math.min(last, n + 1)], at[Math.max(0, n - 1)])), across[n]));
    return out && dot(way, out[n]) < 0 ? mul(way, -1) : way;
  });
}

export function addStrip(to: Drawing, cloth: Length, hang: Hang): void {
  const { at, across, half } = cloth;
  const last = at.length - 2;
  if (last < 0) return;
  const facing = normals(cloth, hang.out);
  const tilted = (n: V3, w: V3, tilt: number) => add(mul(n, Math.cos(tilt)), mul(w, Math.sin(tilt)));
  const shade = (n: number, tilt: number, back: boolean) => {
    const way = norm(tilted(facing[n], across[n], tilt));
    const lit = back ? mul(way, -1) : way;
    const [flat, shine, extra] = [Math.max(0, dot(lit, LIGHT)), Math.pow(Math.max(0, dot(lit, SHINE)), 14), hang.extra?.(n) ?? 0];
    return Math.max(0, back ? 0.26 + 0.5 * flat + 0.1 * shine + extra * 0.5 : 0.36 + 0.42 * flat + 0.5 * shine + extra);
  };
  /** Each point's shades by lane and side: two pieces share the ones between them. */
  const kept = new Float32Array(at.length * 8).fill(-1);
  const shadeAt = (n: number, lane: number, back: boolean) => {
    const key = n * 8 + lane * 2 + (back ? 1 : 0);
    if (kept[key] < 0) kept[key] = shade(n, TILTS[lane], back);
    return kept[key];
  };
  const edge = (n: number, k: number) => nearer(add(at[n], mul(across[n], half(n) * k)), hang.ahead?.[n] ?? 0);
  /** Every point's five edges between lanes, which the pieces on both sides of it share. */
  const edges = at.map((_, n) => EDGES.map((k) => edge(n, k)));
  const cut = (n: number) => (hang.cutFirst === true && n === 0) || (hang.cutLast === true && n === last);
  const least = to.fine ? 0.008 : 0.03;
  for (let n = 0; n <= last; n++) {
    const depth = dot(lerp(at[n], at[n + 1], 0.5), VIEW) + hang.near;
    const [facingBoth, acrossBoth] = [add(facing[n], facing[n + 1]), add(across[n], across[n + 1])];
    for (let lane = 0; lane < TILTS.length; lane++) {
      if (middle(lane) && cut(n)) continue;
      const back = dot(tilted(facingBoth, acrossBoth, TILTS[lane]), VIEW) < 0;
      const stops = back ? BACK : SATIN;
      const [s0, s1] = [shadeAt(n, lane, back), shadeAt(n + 1, lane, back)];
      const z = depth + (middle(lane) ? 0.01 : 0);
      const [a, b, c, d] = [edges[n][lane], edges[n][lane + 1], edges[n + 1][lane + 1], edges[n + 1][lane]];
      const p = [a[0], a[1], b[0], b[1], c[0], c[1], d[0], d[1]];
      to.quads.push(Math.abs(s0 - s1) > least ? { z, p, c: toned(stops, s0), to: toned(stops, s1) } : { z, p, c: toned(stops, (s0 + s1) / 2) });
    }
  }
}

/** The length as a shadow thrown along the light onto the lid's top, or its front. */
export function addShadow(to: Drawing, { at, across, half }: Length, on: "top" | "lip", dark: number): void {
  const thrown = (p: V3): V3 | null => {
    const far = on === "top" ? (p[2] - 0.9) / LIGHT[2] : (p[1] + 0.8) / LIGHT[1];
    return far < 0 ? null : sub(p, mul(LIGHT, far));
  };
  const side = (n: number, k: number) => thrown(add(at[n], mul(across[n], half(n) * k)));
  for (let n = 0; n < at.length - 1; n++) {
    const away = on === "top" ? at[n][2] : -(at[n][1] + 0.8);
    const corners = [side(n, -1), side(n, 1), side(n + 1, 1), side(n + 1, -1)].filter((c) => c !== null);
    if (corners.length === 4 && away <= 70) to.shadows.push({ on, p: corners.flatMap(drawnAt), a: dark * (1 - 0.6 * within(away / 70)) });
  }
}
