// Pictures made once from the drawn lid and its snow, so that a frame of the
// opening only places them: the lid's three faces unrolled flat, its printed
// lining, and each chunk of snow with a crumbled edge where it broke.
import { LINING, LID_PICTURES } from "./box/lid";
import { CHUNKS } from "./box/snow";
import type { Matrix } from "./box/shapes";
import { HEAPS, LID, dice } from "./scene";
import type { Drawing } from "./scene";
import type { Outline } from "./space";

export type Pen = CanvasRenderingContext2D;
/** A chunk's picture, and where it lies in the scene at rest. */
export interface Piece { picture: HTMLCanvasElement; x: number; y: number; w: number; h: number }
/** `faces`: the lid's top, front and side, and its lining. */
export interface Cut { faces: readonly HTMLCanvasElement[]; chunks: readonly Piece[] }
/** The drawn lid and its two heaps, decoded. */
export interface Drawn { lid: HTMLImageElement; heaps: readonly [HTMLImageElement, HTMLImageElement] }

/** Device px to a unit, in what is made here. */
const SHARP = 2;

function canvasOf(w: number, h: number): readonly [HTMLCanvasElement, Pen] {
  const canvas = document.createElement("canvas");
  canvas.width = Math.ceil(w * SHARP);
  canvas.height = Math.ceil(h * SHARP);
  const pen = canvas.getContext("2d");
  if (!pen) throw new Error("no canvas");
  pen.scale(SHARP, SHARP);
  return [canvas, pen];
}
const lay = (pen: Pen, picture: HTMLImageElement, { box: [x, y, w, h] }: Drawing) => { pen.drawImage(picture, x, y, w, h); };

/** What undoes `m`. */
function undone([a, b, c, d, e, f]: Matrix): Matrix {
  const k = a * d - b * c;
  return [d / k, -b / k, -c / k, a / k, (c * f - d * e) / k, (b * e - a * f) / k];
}
function faceOf(lid: HTMLImageElement, { size: [w, h], m }: typeof LID_PICTURES[number]): HTMLCanvasElement {
  const [face, pen] = canvasOf(w, h);
  pen.transform(...undone(m));
  lay(pen, lid, LID);
  return face;
}

/** The lining's print: two stars and two berries, over and over. */
function print(on: Pen): CanvasPattern | null {
  const [tile, pen] = canvasOf(20, 18);
  pen.strokeStyle = "rgb(190,140,52)";
  pen.lineWidth = 0.9;
  pen.lineCap = "round";
  for (const [x, y, r] of [[5, 5, 2.6], [15, 14, 2]]) {
    for (const turn of [0, 1, 2]) {
      const [dx, dy] = [Math.cos(turn * Math.PI / 3 + Math.PI / 2) * r, Math.sin(turn * Math.PI / 3 + Math.PI / 2) * r];
      pen.beginPath();
      pen.moveTo(x - dx, y - dy);
      pen.lineTo(x + dx, y + dy);
      pen.stroke();
    }
  }
  pen.fillStyle = "rgb(176,60,72)";
  for (const [x, y, r] of [[15, 4, 0.9], [5, 14, 0.7]]) {
    pen.beginPath();
    pen.arc(x, y, r, 0, Math.PI * 2);
    pen.fill();
  }
  return on.createPattern(tile, "repeat");
}
function lining(): HTMLCanvasElement {
  const [w, h] = LINING;
  const [face, pen] = canvasOf(w, h);
  pen.fillStyle = "rgb(236,220,190)";
  pen.fillRect(0, 0, w, h);
  const printed = print(pen);
  if (printed) {
    pen.save();
    // the tile is SHARP times its size
    pen.scale(1 / SHARP, 1 / SHARP);
    pen.globalAlpha = 0.55;
    pen.fillStyle = printed;
    pen.fillRect(0, 0, w * SHARP, h * SHARP);
    pen.restore();
  }
  for (const [x0, y0, x1, y1] of [[0, 0, w * 0.2, 0], [w, 0, w * 0.8, 0], [0, 0, 0, h * 0.2], [0, h, 0, h * 0.8]]) {
    const dark = pen.createLinearGradient(x0, y0, x1, y1);
    dark.addColorStop(0, "rgba(40,24,6,.3)");
    dark.addColorStop(1, "rgba(40,24,6,0)");
    pen.fillStyle = dark;
    pen.fillRect(0, 0, w, h);
  }
  return face;
}

/** `p` with each side broken into steps of about 2 units, every one but the corners knocked aside. */
function crumbled(p: Outline, rnd: () => number): (readonly [number, number])[] {
  const out: (readonly [number, number])[] = [];
  for (let n = 0; n < p.length; n += 2) {
    const [x, y, x1, y1] = [p[n], p[n + 1], p[(n + 2) % p.length], p[(n + 3) % p.length]];
    const long = Math.hypot(x1 - x, y1 - y);
    const steps = Math.max(1, Math.round(long / 2.2));
    for (let k = 0; k < steps; k++) {
      const [u, aside] = [k / steps, k > 0 ? (rnd() - 0.5) * 3 / long : 0];
      out.push([x + (x1 - x) * u - (y1 - y) * aside, y + (y1 - y) * u + (x1 - x) * aside]);
    }
  }
  return out;
}
/** Around each chunk, so that no crumb is cut off. */
const MARGIN = 3;
function pieces(heaps: Drawn["heaps"]): Piece[] {
  const rnd = dice(5);
  return CHUNKS.map(({ heap, p }) => {
    const [xs, ys] = [p.filter((_, n) => n % 2 === 0), p.filter((_, n) => n % 2 === 1)];
    const [x, y] = [Math.min(...xs) - MARGIN, Math.min(...ys) - MARGIN];
    const [w, h] = [Math.max(...xs) + MARGIN - x, Math.max(...ys) + MARGIN - y];
    const [picture, pen] = canvasOf(w, h);
    pen.translate(-x, -y);
    pen.beginPath();
    for (const [px, py] of crumbled(p, rnd)) pen.lineTo(px, py);
    pen.closePath();
    pen.clip();
    lay(pen, heaps[heap], HEAPS[heap]);
    return { picture, x, y, w, h };
  });
}

export const cutFrom = ({ lid, heaps }: Drawn): Cut => ({ faces: [...LID_PICTURES.map((face) => faceOf(lid, face)), lining()], chunks: pieces(heaps) });
/** Gives their memory back at once: a phone keeps a dropped canvas's for a while. */
export function dropCut({ faces, chunks }: Cut): void {
  for (const c of [...faces, ...chunks.map((p) => p.picture)]) { c.width = 0; c.height = 0; }
}
