// What the box's solid parts are drawn as, and how their faces are lit: by the
// ribbon's light, and by a warm one in the box's mouth once the lid has gone.
import { LIGHT, add, dot, len, mul, outline, sub, within } from "../space";
import type { Outline, RGB, V3 } from "../space";

export type RGBA = readonly [r: number, g: number, b: number, a: number];
/** A face's own space to the scene, as a canvas takes it. */
export type Matrix = readonly [number, number, number, number, number, number];
export type Shape =
  | { is: "flat"; p: Outline; c: RGB }
  /** From one colour at (x0, y0) to another at (x1, y1). */
  | { is: "blend"; p: Outline; along: readonly [x0: number, y0: number, x1: number, y1: number]; c: RGBA; to: RGBA }
  | { is: "line"; p: Outline; c: RGBA; wide: number }
  /** A picture of the lid's (`LID_PICTURES`) laid on a face, with a tone over it. */
  | { is: "picture"; of: number; m: Matrix; size: readonly [number, number]; tone: RGBA | null }
  /** A chunk of the snow (`CHUNKS`), moved by x and y, turned and grown. */
  | { is: "chunk"; of: number; x: number; y: number; turn: number; size: number }
  | { is: "dot"; x: number; y: number; r: number };

const MOUTH: V3 = [57, 56, -44];
const WARM: RGB = [255, 186, 96];
/** What the box is lined with. */
export const CARD: RGB = [236, 220, 190];

/** How much of the light a face looking `way` has. */
export const litBy = (way: V3): number => 0.34 + 0.72 * Math.max(0, dot(way, LIGHT)) + 0.1 * Math.max(0, way[2]);
/** And of the mouth's, which falls off with distance. */
function warmth(p: V3, way: V3): number {
  const to = sub(MOUTH, p);
  const far = len(to);
  return Math.max(0, dot(way, to) / (far || 1)) * 9000 / (far * far + 3000);
}

export interface Paper { way: V3; colour: RGB; glow: number; dim?: number }
/** The colour at `p` of paper that looks `way`. */
export function shadeAt(p: V3, { way, colour, glow, dim = 1 }: Paper): RGB {
  const [light, warm] = [litBy(way) * dim, glow * warmth(p, way)];
  const mix = (k: 0 | 1 | 2) => Math.round(within(colour[k] * light / 255 + WARM[k] * warm / 255) * 255);
  return [mix(0), mix(1), mix(2)];
}
export const solid = ([r, g, b]: RGB, a = 1): RGBA => [r, g, b, a];

const apart = (a: readonly number[], b: readonly number[]) => a.reduce((sum, v, n) => sum + Math.abs(v - b[n]), 0);
/** The corner least like the first. */
const farthest = (values: readonly (readonly number[])[]) => values.reduce((best, v, n) => (apart(v, values[0]) > apart(values[best], values[0]) ? n : best), 0);

/** One flat face, the light seen to cross it between its two most different corners. */
export function lit(corners: readonly V3[], paper: Paper): Shape {
  const [p, colours] = [outline(corners), corners.map((c) => shadeAt(c, paper))];
  const to = farthest(colours);
  return apart(colours[0], colours[to]) < 5 ? { is: "flat", p, c: colours[0] }
    : { is: "blend", p, along: [p[0], p[1], p[to * 2], p[to * 2 + 1]], c: solid(colours[0]), to: solid(colours[to]) };
}
/** Only the mouth's light, across a face. */
export function warmed(corners: readonly V3[], way: V3, glow: number): Shape {
  const [p, warm] = [outline(corners), corners.map((c) => [within(glow * warmth(c, way) * 0.8, 0, 0.7)])];
  const to = farthest(warm) || 1;
  return { is: "blend", p, along: [p[0], p[1], p[to * 2], p[to * 2 + 1]], c: solid(WARM, warm[0][0]), to: solid(WARM, warm[to][0]) };
}
/** A colour that thins out from the side of corners 0 and 1 to that of 2 and 3. */
export function shaded(corners: readonly V3[], c: RGB, [from, to]: readonly [number, number]): Shape {
  const p = outline(corners);
  return { is: "blend", p, along: [p[0], p[1], p[6], p[7]], c: solid(c, from), to: solid(c, to) };
}
export const middleOf = (corners: readonly V3[]): V3 => mul(corners.reduce(add), 1 / corners.length);
