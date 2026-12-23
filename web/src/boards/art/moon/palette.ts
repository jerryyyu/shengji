// The tones Moon Rooftop's drawings take from its night sky. Each is the
// sky's own hue, a little bluer, at the strength and lightness given here, so
// another `MOON.mat` in palettes.ts takes the roof, the eave, the cloud and
// the shadows with it. No picture file holds one. moon.test.ts holds them, and
// the table's own colours, to their contrast.
import { MOON } from "../palettes";

const channels = (hex: string): number[] => [1, 3, 5].map((n) => parseInt(hex.slice(n, n + 2), 16) / 255);
/** The hue of `hex`, in degrees. */
function hueOf(hex: string): number {
  const [r, g, b] = channels(hex);
  const [most, range] = [Math.max(r, g, b), Math.max(r, g, b) - Math.min(r, g, b)];
  if (range === 0) return 0;
  // which of the three it is nearest, then how far round from it
  const turn = { [b]: 4 + (r - g) / range, [g]: 2 + (b - r) / range, [r]: (g - b) / range }[most];
  return (turn * 60 + 360) % 360;
}
const HUE = hueOf(MOON.mat[2]) - 11;
/** The night at `strong` and `light` percent, as saturation and lightness. */
function tone(strong: number, light: number): string {
  const l = light / 100;
  const a = (strong / 100) * Math.min(l, 1 - l);
  return `#${[0, 8, 4].map((n) => {
    const k = (n + HUE / 30) % 12;
    return Math.round(255 * (l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1)))).toString(16).padStart(2, "0");
  }).join("")}`;
}

export const NIGHT = {
  /** Thin cloud across the sky, the cloud over the moon and its silver edge. */
  haze: tone(12, 51), cloud: tone(13, 53), silver: tone(13, 70),
  /** The roof: its slope top and bottom, the seams down it, the gutter, the tile ends and their edge, the ridge's line. */
  slope: tone(36, 10), foot: tone(41, 7), seam: tone(32, 16), gutter: tone(27, 17), tile: tone(37, 14), tileEdge: tone(25, 22), ridge: tone(14, 41),
  /** The eave the rabbit sits on, top and bottom, and the middle of a tile's end. */
  eave: tone(25, 22), under: tone(38, 8), boss: tone(25, 21),
  /** A shadow on the tiles, and the mooncakes' plate: its rim, its face, its well. */
  shade: tone(50, 3), plateRim: tone(20, 16), plate: tone(17, 27), well: tone(22, 20),
} as const;
