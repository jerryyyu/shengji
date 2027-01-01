import type { Box } from "./types";

/** A drawing of `box` as a picture address: `body` is the SVG inside it, in
 *  the box's own coordinates, with any gradients it uses. */
export function svg([x, y, w, h]: Box, body: string): string {
  return `data:image/svg+xml,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${x} ${y} ${w} ${h}" width="${w}" height="${h}">${body}</svg>`)}`;
}

/** A drawing with the box it fills, for a `Part` or a `Still`. */
export const drawn = (box: Box, body: string): { box: Box; src: string } => ({ box, src: svg(box, body) });

/** The box `r` round the middle of the trick cross. */
export const round = (r: number): Box => [-r, -r, 2 * r, 2 * r];

type Stop = readonly [offset: number, color: string, opacity?: number];
const stops = (all: readonly Stop[]): string => all.map(([at, color, opacity]) =>
  `<stop offset="${at}" stop-color="${color}"${opacity === undefined ? "" : ` stop-opacity="${opacity}"`}/>`).join("");

type Circle = readonly [x: number, y: number, r: number];
/** A radial gradient, `url(#id)`, over a circle given in shares of what it fills. */
export const radial = (id: string, all: readonly Stop[], [cx, cy, r]: Circle = [0.5, 0.5, 0.5]): string =>
  `<radialGradient id="${id}" cx="${cx}" cy="${cy}" r="${r}">${stops(all)}</radialGradient>`;

/** A radial gradient over a circle in the drawing's own px. */
export const radialAt = (id: string, all: readonly Stop[], [cx, cy, r]: Circle): string =>
  `<radialGradient id="${id}" gradientUnits="userSpaceOnUse" cx="${cx}" cy="${cy}" r="${r}">${stops(all)}</radialGradient>`;

/** A linear gradient from top to bottom. */
export const downward = (id: string, all: readonly Stop[]): string =>
  `<linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1">${stops(all)}</linearGradient>`;

/** A round thing lit from the upper left: highlight, body, shade, core. */
export const ball = (id: string, [hi, body, lo, core]: readonly [string, string, string, string]): string =>
  radial(id, [[0, hi], [0.45, body], [0.8, lo], [1, core]], [0.36, 0.3, 0.78]);

const SHAPE = /<(?!\/?g\b)[^>]*\/>/g;
/** A drawing in two, laid one over the other as it was: the shapes that are its shadow, and the rest. */
export function apart(body: string, isShadow: (shape: string, n: number) => boolean): readonly [shadow: string, rest: string] {
  const only = (kept: boolean) => { let n = 0; return body.replace(SHAPE, (shape) => (isShadow(shape, n++) === kept ? shape : "")); };
  return [only(true), only(false)];
}
