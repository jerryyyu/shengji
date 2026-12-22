import type { Box } from "./types";

/** A drawing of `box` as a picture address: `body` is the SVG inside it, in
 *  the box's own coordinates, with any gradients it uses. */
export function svg([x, y, w, h]: Box, body: string): string {
  return `data:image/svg+xml,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${x} ${y} ${w} ${h}" width="${w}" height="${h}">${body}</svg>`)}`;
}
