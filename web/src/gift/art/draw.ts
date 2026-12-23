// Draws the gift's solids: the ribbon's pieces over their soft shadows, and the
// shapes of the box, its lid and the snow. A pen is set to the scene's units.
import type { RGBA, Shape } from "./box/shapes";
import type { Cut, Pen } from "./cut";
import { FACES, ribbonAt } from "./ribbon/model";
import type { Quad, Shadow } from "./ribbon/cloth";
import type { Outline, RGB } from "./space";

const plain = ([r, g, b]: RGB) => `rgb(${r},${g},${b})`;
const clear = ([r, g, b, a]: RGBA) => `rgba(${r},${g},${b},${a})`;

function follow(pen: Pen, p: Outline): void {
  pen.moveTo(p[0], p[1]);
  for (let n = 2; n < p.length; n += 2) pen.lineTo(p[n], p[n + 1]);
}
function outlined(pen: Pen, p: Outline): void { follow(pen, p); pen.closePath(); }

/** The shadows are drawn this much smaller and grown again, which softens them. */
const SOFT = 3;
/** Where they are drawn: the ribbon's canvas (scene.ts), and a row more than a third of it holds. */
const [LEFT, TOP, WIDE, HIGH] = [56, 30, 270, 255];
/** Shadows of one strength are one shape, so those that lie over each other do not add up. */
const STRENGTHS = [[0, 0.16, 0.12], [0.16, 0.27, 0.22], [0.27, 1, 0.34]] as const;
export function softCanvas(): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = WIDE / SOFT;
  canvas.height = HIGH / SOFT;
  return canvas;
}
function shadeFace(pen: Pen, soft: Pen, shadows: readonly Shadow[], face: readonly Outline[]): void {
  soft.setTransform(1, 0, 0, 1, 0, 0);
  soft.clearRect(0, 0, WIDE / SOFT, HIGH / SOFT);
  soft.setTransform(1 / SOFT, 0, 0, 1 / SOFT, -LEFT / SOFT, -TOP / SOFT);
  for (const [over, most, dark] of STRENGTHS) {
    soft.beginPath();
    for (const { a, p } of shadows) if (a > over && a <= most) outlined(soft, p);
    soft.fillStyle = `rgba(4,16,10,${dark})`;
    soft.fill();
  }
  pen.save();
  pen.beginPath();
  for (const p of face) outlined(pen, p);
  pen.clip();
  pen.drawImage(soft.canvas, LEFT, TOP, WIDE, HIGH);
  pen.restore();
}
function drawQuad(pen: Pen, { p, c, to }: Quad): void {
  let paint: string | CanvasGradient = plain(c);
  if (to) {
    paint = pen.createLinearGradient((p[0] + p[2]) / 2, (p[1] + p[3]) / 2, (p[4] + p[6]) / 2, (p[5] + p[7]) / 2);
    paint.addColorStop(0, plain(c));
    paint.addColorStop(1, plain(to));
  }
  pen.fillStyle = paint;
  pen.strokeStyle = paint;
  pen.beginPath();
  outlined(pen, p);
  pen.fill();
  pen.stroke();
}
/** The ribbon `ms` into the opening; `fine` for the picture that stays. */
export function drawRibbon(pen: Pen, soft: Pen, ms: number, fine: boolean): void {
  const { quads, shadows } = ribbonAt(ms, fine);
  for (const [on, face] of Object.entries(FACES)) {
    const here = shadows.filter((s) => s.on === on);
    if (here.length > 0) shadeFace(pen, soft, here, face);
  }
  // each piece's edge is drawn too, so no seam shows between two
  pen.lineWidth = 0.7;
  pen.lineJoin = "round";
  for (const quad of quads) drawQuad(pen, quad);
}

/** Past a picture's own edge, so none shows between two faces. */
const OVER = 0.3;
const drawers: { readonly [K in Shape["is"]]: (pen: Pen, shape: Extract<Shape, { is: K }>, cut: Cut | null) => void } = {
  flat: (pen, { p, c }) => fill(pen, p, plain(c), true),
  blend: (pen, { p, along, c, to }) => {
    const paint = pen.createLinearGradient(...along);
    paint.addColorStop(0, clear(c));
    paint.addColorStop(1, clear(to));
    fill(pen, p, paint, c[3] === 1 && to[3] === 1);
  },
  line: (pen, { p, c, wide }) => {
    pen.beginPath();
    follow(pen, p);
    pen.strokeStyle = clear(c);
    pen.lineWidth = wide;
    pen.lineJoin = "round";
    pen.stroke();
  },
  picture: (pen, { of, m, size: [w, h], tone }, cut) => {
    if (!cut) return;
    pen.save();
    pen.transform(...m);
    pen.drawImage(cut.faces[of], -OVER, -OVER, w + 2 * OVER, h + 2 * OVER);
    if (tone) {
      pen.fillStyle = clear(tone);
      pen.fillRect(-OVER, -OVER, w + 2 * OVER, h + 2 * OVER);
    }
    pen.restore();
  },
  chunk: (pen, { of, x, y, turn, size }, cut) => {
    if (!cut) return;
    const piece = cut.chunks[of];
    pen.save();
    pen.translate(x + piece.x + piece.w / 2, y + piece.y + piece.h / 2);
    pen.rotate(turn);
    pen.scale(size, size);
    pen.drawImage(piece.picture, -piece.w / 2, -piece.h / 2, piece.w, piece.h);
    pen.restore();
  },
  dot: (pen, { x, y, r }) => {
    pen.fillStyle = "rgb(244,247,252)";
    pen.beginPath();
    pen.arc(x, y, Math.max(0.2, r), 0, Math.PI * 2);
    pen.fill();
  },
};
/** An opaque face's edge is drawn too, so no seam shows between two. */
function fill(pen: Pen, p: Outline, paint: string | CanvasGradient, solid: boolean): void {
  pen.beginPath();
  outlined(pen, p);
  pen.fillStyle = paint;
  pen.fill();
  if (!solid) return;
  pen.strokeStyle = paint;
  pen.lineWidth = 0.6;
  pen.stroke();
}
function drawOne<K extends Shape["is"]>(pen: Pen, shape: Extract<Shape, { is: K }> & { is: K }, cut: Cut | null): void { drawers[shape.is](pen, shape, cut); }
export function drawShapes(pen: Pen, shapes: readonly Shape[], cut: Cut | null): void {
  for (const shape of shapes) drawOne(pen, shape, cut);
}

/** The left, top, width and height the shapes cover, with room for their edges; null for none. */
export function covered(shapes: readonly Shape[], cut: Cut | null): readonly [number, number, number, number] | null {
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
  const reach = (x: number, y: number, r: number) => { x0 = Math.min(x0, x - r); y0 = Math.min(y0, y - r); x1 = Math.max(x1, x + r); y1 = Math.max(y1, y + r); };
  for (const s of shapes) {
    if (s.is === "dot") reach(s.x, s.y, 4);
    else if (s.is === "chunk") {
      const piece = cut?.chunks[s.of];
      if (piece) reach(s.x + piece.x + piece.w / 2, s.y + piece.y + piece.h / 2, Math.hypot(piece.w, piece.h) / 2 + 2);
    } else if (s.is !== "picture") for (let n = 0; n < s.p.length; n += 2) reach(s.p[n], s.p[n + 1], 2);
  }
  return x1 < x0 ? null : [x0, y0, x1 - x0, y1 - y0];
}
