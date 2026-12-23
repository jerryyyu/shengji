// The lid as a solid, open underneath: it wears the drawn lid's own faces
// outside and a printed paper inside, and turns its open side to the viewer as
// it flies, never square on.
import { VIEW, add, dot, drawnAt, eased, len, lerp, outline, sub, within } from "../space";
import type { Outline, V3 } from "../space";
import { CARD, litBy, lit, middleOf, shaded, warmed } from "./shapes";
import type { Matrix, RGBA, Shape } from "./shapes";

/** When the lid leaves the box, and when it has gone, in ms. */
export const POP = 985;
export const LID_END = 1960;

/** Half the lid across, deep and high; its walls' thickness; its middle at rest. */
const [HX, HY, HZ, WALL] = [56.875, 56, 12, 2.6];
const [IX, IY, IZ] = [HX - WALL, HY - WALL, HZ - WALL];
const MIDDLE: V3 = [56.875, 56, -12];
/** The lining's picture, across and deep. */
export const LINING: readonly [number, number] = [IX * 2, IY * 2];
const LINED = 3;

type Corners = readonly [V3, V3, V3, V3];
/** An outer face wears one of the drawn lid's: 0 its top, 1 its front, 2 its side. */
type Side = { way: V3; at: Corners } & ({ is: "wall" | "roof" | "rim" } | { is: "outside"; wears: 0 | 1 | 2 });
const SIDES: readonly Side[] = [
  { is: "roof", way: [0, 0, -1], at: [[-IX, -IY, IZ], [IX, -IY, IZ], [IX, IY, IZ], [-IX, IY, IZ]] },
  { is: "wall", way: [0, 1, 0], at: [[-IX, -IY, IZ], [IX, -IY, IZ], [IX, -IY, -HZ], [-IX, -IY, -HZ]] }, { is: "wall", way: [0, -1, 0], at: [[IX, IY, IZ], [-IX, IY, IZ], [-IX, IY, -HZ], [IX, IY, -HZ]] },
  { is: "wall", way: [1, 0, 0], at: [[-IX, IY, IZ], [-IX, -IY, IZ], [-IX, -IY, -HZ], [-IX, IY, -HZ]] }, { is: "wall", way: [-1, 0, 0], at: [[IX, -IY, IZ], [IX, IY, IZ], [IX, IY, -HZ], [IX, -IY, -HZ]] },
  { is: "rim", way: [0, 0, -1], at: [[-HX, -HY, -HZ], [HX, -HY, -HZ], [IX, -IY, -HZ], [-IX, -IY, -HZ]] }, { is: "rim", way: [0, 0, -1], at: [[HX, -HY, -HZ], [HX, HY, -HZ], [IX, IY, -HZ], [IX, -IY, -HZ]] },
  { is: "rim", way: [0, 0, -1], at: [[HX, HY, -HZ], [-HX, HY, -HZ], [-IX, IY, -HZ], [IX, IY, -HZ]] }, { is: "rim", way: [0, 0, -1], at: [[-HX, HY, -HZ], [-HX, -HY, -HZ], [-IX, -IY, -HZ], [-IX, IY, -HZ]] },
  { is: "outside", wears: 0, way: [0, 0, 1], at: [[-HX, -HY, HZ], [HX, -HY, HZ], [HX, HY, HZ], [-HX, HY, HZ]] }, { is: "outside", wears: 1, way: [0, -1, 0], at: [[-HX, -HY, HZ], [HX, -HY, HZ], [HX, -HY, -HZ], [-HX, -HY, -HZ]] },
  { is: "outside", wears: 2, way: [1, 0, 0], at: [[HX, -HY, HZ], [HX, HY, HZ], [HX, HY, -HZ], [HX, -HY, -HZ]] }, { is: "outside", wears: 1, way: [0, 1, 0], at: [[HX, HY, HZ], [-HX, HY, HZ], [-HX, HY, -HZ], [HX, HY, -HZ]] },
  { is: "outside", wears: 2, way: [-1, 0, 0], at: [[-HX, HY, HZ], [-HX, -HY, HZ], [-HX, -HY, -HZ], [-HX, HY, -HZ]] },
];

/** The matrix that lays a picture `w` by `h` on a face, by its first corner and its two sides. */
function laidOn(at: readonly V3[], [w, h]: readonly [number, number]): Matrix {
  const [x, y, x1, y1, x3, y3] = outline([at[0], at[1], at[3]]);
  return [(x1 - x) / w, (y1 - y) / w, (x3 - x) / h, (y3 - y) / h, x, y];
}
/** The three faces of the drawn lid: each one's size, where it lies in the scene at rest, and how lit it is there. */
export const LID_PICTURES = ([9, 10, 11] as const).map((n) => {
  const { at, way } = SIDES[n];
  const size = [len(sub(at[1], at[0])), len(sub(at[3], at[0]))] as const;
  return { size, m: laidOn(at.map((p) => add(MIDDLE, p)), size), light: litBy(way) };
});

/** The way it flies: at `ms`, moved by `by` and turned about x, y and z, in degrees. */
const FLIGHT: readonly { ms: number; by: V3; turn: V3 }[] = [{ ms: POP, by: [0, 0, 0], turn: [0, 0, 0] }, { ms: 1080, by: [2, -2, 44], turn: [9, -4, -2] }, { ms: 1330, by: [26, -14, 150], turn: [-56, 15, 12] },
  { ms: 1600, by: [98, -34, 196], turn: [-112, 27, 30] }, { ms: 1900, by: [268, -60, 170], turn: [-166, 36, 52] }];

function turned([ax, ay, az]: V3): (p: V3) => V3 {
  const [cx, sx, cy, sy, cz, sz] = [ax, ay, az].flatMap((deg) => { const a = deg * (Math.PI / 180); return [Math.cos(a), Math.sin(a)]; });
  return (p) => {
    const [y, z] = [p[1] * cx - p[2] * sx, p[1] * sx + p[2] * cx];
    const [x, deep] = [p[0] * cy + z * sy, -p[0] * sy + z * cy];
    return [x * cz - y * sz, x * sz + y * cz, deep];
  };
}
export interface Pose { by: V3; turn: (p: V3) => V3 }
export function lidPose(ms: number): Pose {
  let n = 0;
  while (n < FLIGHT.length - 2 && ms > FLIGHT[n + 1].ms) n++;
  const [a, b] = [FLIGHT[n], FLIGHT[n + 1]];
  const far = within((ms - a.ms) / (b.ms - a.ms));
  const t = n === 0 ? 1 - (1 - far) * (1 - far) : far;
  return { by: lerp(a.by, b.by, t), turn: turned(lerp(a.turn, b.turn, t)) };
}

/** The drawn face darker or brighter than it was at rest, as it turns from the light. */
function toneOf(light: number): RGBA | null {
  if (light < 0.97) return [3, 14, 9, within((1 - light) * 0.85)];
  return light > 1.03 ? [226, 250, 236, within((light - 1) * 0.4, 0, 0.3)] : null;
}
/** Drawn after what is behind it: the inside, the rim, then the outside. */
const OVER = { wall: 0, roof: 0, rim: 5e3, outside: 1e4 } as const;

function faceShapes(side: Side, at: readonly V3[], way: V3, glow: number): Shape[] {
  switch (side.is) {
    case "outside": {
      const { size, light } = LID_PICTURES[side.wears];
      return [{ is: "picture", of: side.wears, m: laidOn(at, size), size, tone: toneOf(litBy(way) / light) }];
    }
    case "rim": return [lit(at, { way, colour: [196, 214, 190], glow: glow * 1.6 })];
    case "wall": return [lit(at, { way, colour: CARD, glow: glow * 2.4, dim: 0.96 }),
      shaded([at[0], at[1], lerp(at[1], at[2], 0.5), lerp(at[0], at[3], 0.5)], [40, 24, 6], [0.34, 0])];
    case "roof": {
      const light = litBy(way);
      return [{ is: "picture", of: LINED, m: laidOn(at, LINING), size: LINING, tone: light < 1 ? [40, 26, 8, within((1 - light) * 0.7)] : null }, warmed(at, way, glow * 2.4)];
    }
  }
}

/** The lid as it stands so, and where its middle is in the scene. */
export function lidShapes(pose: Pose, glow: number): { shapes: Shape[]; middle: Outline } {
  const middle = add(MIDDLE, pose.by);
  const seen = SIDES.map((side) => {
    const [way, at] = [pose.turn(side.way), side.at.map((p) => add(middle, pose.turn(p)))];
    return { side, way, at, z: dot(middleOf(at), VIEW) + OVER[side.is] };
  }).filter(({ way }) => dot(way, VIEW) > 0.001);
  seen.sort((a, b) => a.z - b.z);
  return { shapes: seen.flatMap(({ side, way, at }) => faceShapes(side, at, way, glow)), middle: drawnAt(middle) };
}

/** How strong the light in the box's mouth is. */
export const glowAt = (ms: number): number => eased(POP, 1110, ms) * (1 - 0.3 * eased(1400, 1900, ms));
/** Where the snow lies on the lid at rest. */
export const onLid = (x: number, y: number): V3 => add(MIDDLE, [x, y, HZ]);
