// The space the gift's ribbon, lid and snow are solid in, in scene units: x
// along the lid's front edge, y back into the picture, z up, from the lid's
// top front-left corner. The box is drawn obliquely, with no vanishing point.

export type V3 = readonly [x: number, y: number, z: number];
export type RGB = readonly [r: number, g: number, b: number];
/** Corners in the scene, x and y in turn. */
export type Outline = readonly number[];

export const add = (a: V3, b: V3): V3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const mul = (a: V3, k: number): V3 => [a[0] * k, a[1] * k, a[2] * k];
export const dot = (a: V3, b: V3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
export const len = (a: V3): number => Math.hypot(a[0], a[1], a[2]);
export const norm = (a: V3): V3 => { const l = len(a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
export const lerp = (a: V3, b: V3, t: number): V3 => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];

export const within = (v: number, least = 0, most = 1): number => Math.max(least, Math.min(most, v));
/** How far `v` is from `a` to `b`: evenly, and eased at both ends. */
export const part = (a: number, b: number, v: number): number => within((v - a) / (b - a));
export const eased = (a: number, b: number, v: number): number => { const x = part(a, b, v); return x * x * (3 - 2 * x); };

/** Towards the viewer, and towards the light. */
export const VIEW = norm([0.4495, -0.8772, 0.1689]);
export const LIGHT = norm([-0.42, -0.5, 0.76]);

/** Where a point of the space is in the scene. */
export const drawnAt = (p: V3): readonly [number, number] => [78 + 0.9934 * p[0] + 0.509 * p[1], 144 + 0.1143 * p[0] - 0.134 * p[1] - p[2]];
export const outline = (points: readonly V3[]): number[] => points.flatMap(drawnAt);
