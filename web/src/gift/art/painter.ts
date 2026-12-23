// The gift's three canvases (scene.ts), and a moment of the opening on them:
// the inside of the box, behind the board; the ribbon, then the snow and what
// else is before the board; and a small one that goes where the lid goes.
import { boxAt } from "./box/model";
import type { BoxFrame } from "./box/model";
import { cutFrom, dropCut } from "./cut";
import type { Cut, Drawn, Pen } from "./cut";
import { covered, drawRibbon, drawShapes, softCanvas } from "./draw";
import { RIBBON_END } from "./ribbon/model";
import { PARTS } from "./scene";

/** The most device px to a unit. */
const SHARP = 2;
/** How far into the lid's canvas its middle is kept, across and down. */
const HELD = [95, 96] as const;

/** One canvas and its pen, sized to so many px a unit from the scene's (`x`, `y`). */
interface Layer { canvas: HTMLCanvasElement; pen: Pen; size: (px: number) => void; from: (x: number, y: number) => void; clear: () => void }
function layerIn(gift: Element, id: string): Layer | null {
  const canvas = gift.querySelector<HTMLCanvasElement>(`canvas[data-canvas="${id}"]`);
  const pen = canvas?.getContext("2d") ?? null;
  const part = PARTS.find((p) => p.id === id);
  if (!canvas || !pen || !part) return null;
  const [left, top, w, h] = part.box;
  let sharp = 0;
  const from = (x: number, y: number) => { pen.setTransform(sharp, 0, 0, sharp, -x * sharp, -y * sharp); };
  return {
    canvas, pen, from,
    size: (px) => {
      sharp = px;
      canvas.width = Math.round(w * px);
      canvas.height = Math.round(h * px);
      from(left, top);
    },
    clear: () => {
      pen.save();
      pen.setTransform(1, 0, 0, 1, 0, 0);
      pen.clearRect(0, 0, canvas.width, canvas.height);
      pen.restore();
    },
  };
}
const empty = (canvas: HTMLCanvasElement) => { canvas.width = 0; canvas.height = 0; };

export interface Painter {
  /** Cuts the solid lid and its snow from their pictures; without them neither is drawn. */
  dress: (drawn: Drawn) => void;
  /** A frame of the opening; for a phone that cannot keep up, `little` detail. */
  draw: (ms: number, little: boolean) => void;
  /** A picture that stays, on canvases sized again: that clears them, and brings back any a phone took away. */
  still: (ms: number) => void;
  /** Gives back what only the opening needs. */
  spare: () => void;
  /** Gives back every canvas. */
  leave: () => void;
}
/** Null where a canvas cannot be had. */
export function painterOn(gift: Element): Painter | null {
  const [cloth, flying, inside] = ["cloth", "flying", "inside"].map((id) => layerIn(gift, id));
  const soft = softCanvas();
  const softPen = soft.getContext("2d");
  if (!cloth || !flying || !inside || !softPen) return null;
  const sharp = Math.min(SHARP, window.devicePixelRatio || 1);
  let cut: Cut | null = null;
  /** Px to a unit on the lid's canvas; none while it is not in flight. */
  let lidSharp = 0;
  /** Which inside is drawn, and what the last frame's pieces cover once the ribbon has gone. */
  let key = "";
  let last: ReturnType<typeof covered> = null;

  const drawInside = (box: BoxFrame) => {
    if (box.key === key) return;
    inside.clear();
    drawShapes(inside.pen, box.back(), null);
    key = box.key;
  };
  const drawFront = ({ front }: BoxFrame, ms: number) => {
    if (last) cloth.pen.clearRect(...last);
    else cloth.clear();
    drawShapes(cloth.pen, front, cut);
    last = ms >= RIBBON_END ? covered(front, cut) : null;
  };
  const drawLid = ({ lid }: BoxFrame, px: number) => {
    if (!lid || !cut) return;
    if (lidSharp === px) flying.clear();
    else flying.size(px);
    lidSharp = px;
    const [x, y] = [Math.round(lid.middle[0] - HELD[0]), Math.round(lid.middle[1] - HELD[1])];
    flying.canvas.style.transform = `translate(${x}px,${y}px)`;
    flying.from(x, y);
    drawShapes(flying.pen, lid.shapes, cut);
  };
  const paint = (ms: number, { little, fine }: { little: boolean; fine: boolean }) => {
    const box = boxAt(ms, little);
    drawInside(box);
    drawFront(box, ms);
    drawLid(box, little ? 1 : sharp);
    if (ms < RIBBON_END) drawRibbon(cloth.pen, softPen, ms, fine);
  };
  const spare = () => {
    if (cut) dropCut(cut);
    cut = null;
    lidSharp = 0;
    empty(flying.canvas);
  };
  return {
    spare,
    dress: (drawn) => { cut ??= cutFrom(drawn); },
    draw: (ms, little) => { paint(ms, { little, fine: false }); },
    still: (ms) => {
      for (const layer of [cloth, inside]) layer.size(sharp);
      key = "";
      last = null;
      paint(ms, { little: false, fine: true });
    },
    leave: () => { spare(); for (const c of [cloth.canvas, inside.canvas, soft]) empty(c); },
  };
}
