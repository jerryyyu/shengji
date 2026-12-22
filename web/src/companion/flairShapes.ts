import type { Piece } from "./flair";

const TURN = 2 * Math.PI;
type Point = readonly [number, number];

const polar = (r: number, a: number): Point => [r * Math.cos(a), r * Math.sin(a)];

// Keep the petals' and pearl's unit control points to avoid trigonometry on each paint.
const petalsAt = (turn: number, length: number) => Array.from({ length: 4 }, (_, i) => {
  const a = turn + i * Math.PI / 2;
  return [polar(length, a - 0.78), polar(length, a + 0.78)] as const;
});
const BACK_PETALS = petalsAt(0, 1.8);
const FRONT_PETALS = petalsAt(Math.PI / 4, 1.45);
const PEARL_TONGUES = Array.from({ length: 3 }, (_, i) => {
  const a = -Math.PI / 2 + i * TURN / 3;
  return [polar(0.6, a - 0.3), polar(0.8, a - 0.2), polar(0.9, a + 0.3), polar(0.68, a + 0.22), polar(0.6, a + 0.3)] as const;
});

function osmanthus(ctx: CanvasRenderingContext2D, p: Piece) {
  const r = Math.min(p.w, p.h) / 2;
  const petals = (points: typeof BACK_PETALS, ink: string) => {
    ctx.beginPath();
    for (const [[x0, y0], [x1, y1]] of points) {
      ctx.moveTo(0, 0);
      ctx.bezierCurveTo(x0 * r, y0 * r, x1 * r, y1 * r, 0, 0);
    }
    ctx.fillStyle = ink;
    ctx.fill();
  };
  petals(BACK_PETALS, p.c2);
  petals(FRONT_PETALS, p.c1);
  ctx.beginPath();
  ctx.arc(0, 0, r * 0.2, 0, TURN);
  ctx.fillStyle = p.c2;
  ctx.fill();
}

// These dips and tips trace the same silhouette as the Fox's held leaf.
const MAPLE_EDGE = [[0.2, -0.34, 0.78, -0.64], [0.4, -0.1, 0.98, 0.12], [0.42, 0.3, 0.5, 0.62], [0.2, 0.34, 0.07, 0.4]] as const;

function maple(ctx: CanvasRenderingContext2D, p: Piece) {
  const r = Math.min(p.w, p.h) / 2;
  const half = (side: number, ink: string) => {
    ctx.beginPath();
    ctx.moveTo(0, -r);
    for (const [cx, cy, x, y] of MAPLE_EDGE) ctx.quadraticCurveTo(side * cx * r, cy * r, side * x * r, y * r);
    ctx.lineTo(0, 0.4 * r);
    ctx.closePath();
    ctx.fillStyle = ink;
    ctx.fill();
  };
  half(-1, p.c1);
  half(1, p.c2);
  ctx.beginPath();
  ctx.moveTo(0, 0.3 * r);
  ctx.lineTo(0, r);
  ctx.strokeStyle = p.c2;
  ctx.lineWidth = Math.max(0.75, r * 0.1);
  ctx.stroke();
}

const PUFFS = [[-0.5, 0.2, 0.5], [-0.04, -0.2, 0.66], [0.54, 0.26, 0.44]] as const;

function cloud(ctx: CanvasRenderingContext2D, p: Piece) {
  const w = p.w / 2, h = p.h / 2;
  const puffs = (dy: number, ink: string) => {
    ctx.beginPath();
    ctx.moveTo(-w * 0.5, h * 0.2 + dy);
    ctx.lineTo(w * 0.54, h * 0.2 + dy);
    ctx.lineTo(w * 0.54, h * 0.7 + dy);
    ctx.lineTo(-w * 0.5, h * 0.7 + dy);
    ctx.closePath();
    for (const [x, y, r] of PUFFS) {
      ctx.moveTo(w * x + h * r, h * y + dy);
      ctx.arc(w * x, h * y + dy, h * r, 0, TURN);
    }
    ctx.fillStyle = ink;
    ctx.fill();
  };
  puffs(h * 0.14, p.c2);
  puffs(-h * 0.14, p.c1);
  ctx.beginPath();
  ctx.arc(-w * 0.04, -h * 0.3, h * 0.34, Math.PI * 0.05, Math.PI * 1.5);
  ctx.strokeStyle = p.c2;
  ctx.lineWidth = Math.max(0.75, h * 0.2);
  ctx.lineCap = "round";
  ctx.stroke();
  ctx.lineCap = "butt";
}

const CRESCENT_START = 1.262;
const CRESCENT_EDGE: Point = polar(0.72, CRESCENT_START);

function moon(ctx: CanvasRenderingContext2D, p: Piece) {
  const w = p.w / 2;
  ctx.beginPath();
  ctx.strokeStyle = p.c1;
  ctx.lineWidth = Math.max(1, w * 0.07);
  ctx.lineCap = "round";
  ctx.arc(0, 0, w * 0.86, 0, TURN);
  ctx.moveTo(w * (0.3 + CRESCENT_EDGE[0]), w * CRESCENT_EDGE[1]);
  ctx.arc(w * 0.3, 0, w * 0.72, CRESCENT_START, 5.021);
  ctx.stroke();
  ctx.lineCap = "butt";
}

const FIRES = [[-0.7, 0.04], [0.7, 0.04], [0, -0.56]] as const;

function foxfire(ctx: CanvasRenderingContext2D, p: Piece) {
  const w = p.w / 2;
  ctx.beginPath();
  ctx.strokeStyle = p.c1;
  ctx.lineWidth = Math.max(1.25, w * 0.06);
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  for (const [fx, fy] of FIRES) {
    const x = fx * w, y = fy * w;
    ctx.moveTo(x + w * 0.05, y - w * 0.36);
    ctx.bezierCurveTo(x + w * 0.26, y - w * 0.08, x + w * 0.2, y + w * 0.18, x, y + w * 0.18);
    ctx.bezierCurveTo(x - w * 0.2, y + w * 0.18, x - w * 0.24, y - w * 0.06, x + w * 0.05, y - w * 0.36);
    ctx.moveTo(x, y - w * 0.06);
    ctx.lineTo(x, y + w * 0.05);
  }
  ctx.stroke();
  ctx.lineJoin = "miter";
  ctx.lineCap = "butt";
}

function pearl(ctx: CanvasRenderingContext2D, p: Piece) {
  const w = p.w / 2;
  ctx.beginPath();
  ctx.strokeStyle = p.c1;
  ctx.lineWidth = Math.max(1.25, w * 0.08);
  ctx.lineJoin = "round";
  ctx.arc(0, 0, w * 0.6, 0, TURN);
  for (const [[x0, y0], [cx, cy], [tx, ty], [dx, dy], [x1, y1]] of PEARL_TONGUES) {
    ctx.moveTo(x0 * w, y0 * w);
    ctx.quadraticCurveTo(cx * w, cy * w, tx * w, ty * w);
    ctx.quadraticCurveTo(dx * w, dy * w, x1 * w, y1 * w);
  }
  ctx.stroke();
  ctx.lineJoin = "miter";
}

export const FLAIR_SHAPES = { osmanthus, maple, cloud, moon, foxfire, pearl };
