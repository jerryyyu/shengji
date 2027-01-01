// Draws the snow: the model's flakes and drifts on the globe's canvas, and the
// fall of snow over the felt while it is shaken.
import { COLUMNS, DRIFTS, In, R, surfaces } from "./model";
import type { Flake, Puff, Snow } from "./model";
import { SHAKE_MS, clamp, lerp, seeded, smooth, turnedAt } from "./turn";

type Pen = CanvasRenderingContext2D;
/** A drift's rim is its own outline; its body is the same a little right and down, cooler with depth. */
const RIM = [1.2, 2.6] as const;
const BODY = [[-4, "#d8e2f0"], [14, "#cad6e9"], [44, "#b5c5dd"], [90, "#a2b4d0"]] as const;
const POWDER = "#dfe9f8";
const FLAKE = "#f7fafe";
/** On each level's snow: where across, how far under its top, how large. */
const SPARKLES = [0, 1, 2, 3, 4].map((level) => { const rnd = seeded(40 + level); return Array.from({ length: 6 }, () => [-56 + 112 * rnd(), 2.5 + 8 * rnd(), 1.3 + 1.1 * rnd()] as const); });

/** Each kind of flake once, on a small canvas of its own. */
function pictures() {
  const picture = (size: number, draw: (g: Pen, n: number) => void) => {
    const img = document.createElement("canvas");
    img.width = size;
    img.height = size;
    const g = img.getContext("2d");
    if (g) draw(g, size);
    return img;
  };
  const faded = (colour: string, stops: readonly (readonly [number, string])[]) => (g: Pen, n: number) => {
    const fill = g.createRadialGradient(n / 2, n / 2, 0, n / 2, n / 2, n / 2);
    for (const [at, alpha] of stops) fill.addColorStop(at, colour + alpha);
    g.fillStyle = fill;
    g.fillRect(0, 0, n, n);
  };
  const dot = [[0, "ff"], [0.42, "f0"], [0.75, "55"], [1, "00"]] as const;
  const blob = [[0, "ff"], [0.3, "b4"], [0.6, "46"], [1, "00"]] as const;
  const rnd = seeded(7);
  const chip = (g: Pen, n: number) => {
    const sides = 6 + ((rnd() * 3) | 0);
    const turned = rnd() * 6.28;
    g.translate(n / 2, n / 2);
    g.beginPath();
    for (let i = 0; i < sides; i++) {
      const a = turned + (i / sides) * 6.283;
      const far = 9 + 6.5 * rnd();
      g.lineTo(Math.cos(a) * far, Math.sin(a) * far);
    }
    g.closePath();
    g.fillStyle = FLAKE;
    g.fill();
    g.lineJoin = "round";
    g.lineWidth = 3;
    g.strokeStyle = "rgba(247, 250, 254, 0.5)";
    g.stroke();
  };
  return { powder: picture(32, faded(POWDER, dot)), round: picture(32, faded(FLAKE, dot)), soft: picture(64, faded("#f2f6fc", blob)), veil: picture(64, faded("#e9f0fa", blob)),
    chips: [0, 1, 2, 3].map(() => picture(40, chip)) };
}
let drawn: ReturnType<typeof pictures> | null = null;
const PICTURES = () => (drawn ??= pictures());
/** Draws the flakes' pictures now, so the first shake does not wait for them. */
export const readyPictures = (): void => { PICTURES(); };

function outline(y: Float32Array): Path2D {
  const path = new Path2D();
  path.moveTo(-74, 80);
  path.lineTo(-74, y[0]);
  for (let c = 0; c < COLUMNS; c += 2) path.lineTo(c - R, y[c]);
  path.lineTo(74, y[COLUMNS - 1]);
  path.lineTo(74, 80);
  path.closePath();
  return path;
}
function drifts(g: Pen, ys: readonly Float32Array[], alpha: number): void {
  g.globalAlpha = alpha;
  for (const [n, y] of ys.entries()) {
    let top = Infinity;
    for (let c = 0; c < COLUMNS; c += 2) top = Math.min(top, y[c]);
    if (top > 72) continue;
    const { h, rim } = DRIFTS[n];
    const path = outline(y);
    const first = BODY[0][0];
    const last = BODY[BODY.length - 1][0];
    const body = g.createLinearGradient(0, top + first, 0, top + h + last);
    for (const [depth, colour] of BODY) body.addColorStop(clamp((depth + h - first) / (last + h - first), 0, 1), colour);
    g.save();
    g.fillStyle = rim;
    g.fill(path);
    g.clip(path);
    g.translate(RIM[0], RIM[1]);
    g.fillStyle = body;
    g.fill(path);
    g.restore();
  }
}
/** The sparkles come up on the new snow as the last of it lands. */
function sparkles(g: Pen, ys: readonly Float32Array[], level: number, t: number | null): void {
  g.fillStyle = "#ffffff";
  for (const [i, [x, under, r]] of SPARKLES[level].entries()) {
    const c = clamp(Math.round(x) + R, 0, COLUMNS - 1);
    const y = Math.min(...ys.map((s) => s[c])) + under;
    if (x * x + y * y > (R - 5) ** 2) continue;
    const a = t === null ? 0.7 : 0.7 * smooth(2.4 + 0.1 * i, 3.0 + 0.1 * i, t) + 0.3 * Math.exp(-(((t - 3.1 - 0.06 * i) / 0.12) ** 2));
    if (a <= 0.01) continue;
    const q = r * 0.26;
    g.globalAlpha = Math.min(1, a);
    g.beginPath();
    for (const [dx, dy] of [[0, -r], [q, -q], [r, 0], [q, q], [0, r], [-q, q], [-r, 0], [-q, -q]] as const) g.lineTo(x + dx, y + dy);
    g.closePath();
    g.fill();
  }
}

/** `level`'s settled snow about the globe's middle: what its still picture is made from. */
export function drawSettled(g: Pen, level: number): void {
  const ys = surfaces(level);
  drifts(g, ys, 1);
  sparkles(g, ys, level, null);
  g.globalAlpha = 1;
}

const put = (g: Pen, img: HTMLCanvasElement, [x, y, rx, ry]: readonly [number, number, number, number]): void => g.drawImage(img, x - rx, y - ry, 2 * rx, 2 * ry);

function veil(g: Pen, q: Puff, t: number, empties: boolean): void {
  const since = t - q.from;
  const clears = empties ? 1 - smooth(0.7, 1.5, t) : 1 - smooth(1.35, 2.75, t);
  const a = q.quick ? q.a * smooth(0, 0.07, since) * Math.exp(-Math.max(0, since - 0.07) / q.tau) : q.a * smooth(0, 0.22, since) * clears;
  if (a < 0.004) return;
  const r = lerp(q.r0, q.r1, smooth(0, 1.3, since));
  g.globalAlpha = a;
  put(g, PICTURES().veil, [q.x, q.y, r, r]);
}

/** A fast flake is a streak along its way. */
function streak(g: Pen, p: Flake, [a, length, width]: readonly [number, number, number]): void {
  const speed = Math.sqrt(p.dx * p.dx + p.dy * p.dy) + 0.001;
  const full = p.kind === 0 ? 1.6 : 2.2;
  g.globalAlpha = a * clamp(full / length + 0.15, 0.25, 1);
  g.strokeStyle = p.kind === 0 ? POWDER : FLAKE;
  g.lineWidth = width;
  g.beginPath();
  g.moveTo(p.x - (p.dx / speed) * length, p.y - (p.dy / speed) * length);
  g.lineTo(p.x, p.y);
  g.stroke();
}
function chip(g: Pen, p: Flake, tumbled: number): void {
  const k = p.r / 13;
  const flat = 0.4 + 0.6 * tumbled;
  const angle = p.angle + p.tumble * 0.35;
  g.save();
  g.transform(Math.cos(angle) * k, Math.sin(angle) * k, -Math.sin(angle) * k * flat, Math.cos(angle) * k * flat, p.x, p.y);
  g.drawImage(PICTURES().chips[p.chip], -20, -20);
  g.restore();
}
function flake(g: Pen, p: Flake, t: number): void {
  const length = Math.min(16, Math.sqrt(p.dx * p.dx + p.dy * p.dy) * 0.013);
  const tumbled = Math.abs(Math.cos(p.tumble));
  const a = p.a * p.left * smooth(0, p.slow ? 0.3 : 0.09, t - p.from);
  if (p.kind === 0) {
    const shown = a * (0.75 + 0.25 * tumbled);
    if (length > 1.6) { streak(g, p, [shown, length, p.r * 1.8]); return; }
    g.globalAlpha = shown;
    put(g, PICTURES().powder, [p.x, p.y, p.r * 1.7, p.r * 1.7]);
  } else if (p.kind === 1) {
    const shown = a * (0.5 + 0.5 * tumbled);
    if (length > 2.2) { streak(g, p, [shown, length, p.r * 1.6]); return; }
    g.globalAlpha = shown;
    if (p.round) put(g, PICTURES().round, [p.x, p.y, p.r * 1.5, p.r * 1.5 * (0.55 + 0.45 * tumbled)]);
    else chip(g, p, tumbled);
  } else {
    const r = p.r * (1.25 + clamp(length / 10, 0, 0.5));
    g.globalAlpha = a;
    put(g, PICTURES().soft, [p.x, p.y, r, r * (0.75 + 0.25 * tumbled)]);
  }
}

/** The old snow, carried up the wall by the glass and gone inside the first quarter turn. */
function oldSnow(g: Pen, snow: Snow): void {
  const deg = turnedAt(snow.t * 1000, snow.turns);
  const alpha = 1 - smooth(8, 78, deg);
  if (!snow.hadSnow || alpha <= 0.004) return;
  const thinned = 0.85 * smooth(4, 70, deg);
  const ys = snow.old.map((y) => Float32Array.from(y, (v, c) => v + (Math.max(v, Math.sqrt(Math.max(0, R * R - (c - R) ** 2))) - v) * thinned));
  g.save();
  g.rotate(snow.angle(snow.t));
  drifts(g, ys, alpha);
  if (alpha === 1) sparkles(g, ys, snow.level, null);
  g.restore();
}

/** One moment of the snow in the globe, `px` device px to a unit. */
export function drawSnow(g: Pen, snow: Snow, px: number): void {
  const { t } = snow;
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.clearRect(0, 0, g.canvas.width, g.canvas.height);
  g.setTransform(px, 0, 0, px, R * px, R * px);
  for (const q of snow.puffs) if (t >= q.from) veil(g, q, t, snow.empties);
  g.lineCap = "round";
  const pass = (kind: number) => { for (const p of snow.flakes) if (p.is === In.air && p.kind === kind) flake(g, p, t); };
  pass(0);
  pass(1);
  // the drifts lie before all but the near flakes: what falls, falls behind the snow line
  if (!snow.empties) {
    drifts(g, snow.rising, 1);
    sparkles(g, snow.rising, snow.next, t);
  }
  oldSnow(g, snow);
  pass(2);
  g.globalAlpha = 1;
}

/** The fall over the felt, in five depths: how many flakes, their radii and strengths, how far they fall, when they start and
 *  begin to fade, how far they sway, and whether they are soft. */
const DEPTHS = [
  { count: 34, r: [0.45, 0.9], a: [0.36, 0.6], falls: 70, from: 360, fades: 2750, sway: 5, soft: false }, { count: 30, r: [0.6, 1.2], a: [0.4, 0.66], falls: 105, from: 220, fades: 2600, sway: -7, soft: false },
  { count: 24, r: [0.8, 1.6], a: [0.42, 0.7], falls: 150, from: 480, fades: 2850, sway: 9, soft: false }, { count: 16, r: [1.2, 2.1], a: [0.38, 0.58], falls: 200, from: 300, fades: 2700, sway: -11, soft: true },
  { count: 8, r: [2.3, 3.3], a: [0.19, 0.3], falls: 270, from: 580, fades: 2550, sway: 13, soft: true },
] as const;
type Depth = (typeof DEPTHS)[number];
/** The phone's table, which the fall was drawn on. */
const [WIDE, HIGH] = [844, 390] as const;
interface Falling { x: number; y: number; r: number; ry: number; turned: number; a: number; colour: string }
const tenth = (v: number) => Number(v.toFixed(1));
const hundredth = (v: number) => Number(v.toFixed(2));
const above = (d: Depth) => d.falls * 1.6;
function falling(d: Depth, rnd: () => number): Falling[] {
  const high = HIGH + above(d);
  return Array.from({ length: Math.round((d.count * high) / HIGH) }, () => {
    const x = tenth((rnd() - 0.5) * WIDE);
    const y = tenth((rnd() - 0.5) * high);
    const r = d.r[0] + (d.r[1] - d.r[0]) * Math.pow(rnd(), 1.6);
    const a = hundredth(d.a[0] + (d.a[1] - d.a[0]) * rnd());
    if (d.soft) return { x, y, r: hundredth(r * 1.5), ry: hundredth(r * 1.5), turned: 0, a, colour: "" };
    if (r <= 0.75 || rnd() >= 0.65) return { x, y, r: hundredth(r), ry: hundredth(r), turned: 0, a, colour: r < 0.8 ? POWDER : FLAKE };
    const ry = hundredth(r * (0.38 + 0.45 * rnd()));
    return { x, y, r: hundredth(r), ry, turned: (((rnd() * 180) | 0) * Math.PI) / 180, a, colour: FLAKE };
  });
}
/** A depth's place at each moment: ms, across, down, strength. */
function way(d: Depth, far: number): readonly (readonly [number, number, number, number])[] {
  const down = (k: number) => d.falls * far * k;
  return [[d.from, 0, 0, 0], [d.from + 420, d.sway * 0.3, down(0.1), 1], [1400, d.sway, down(0.36), 1], [2150, -d.sway * 0.5, down(0.6), 1],
    [d.fades, d.sway * 0.6, down(0.6 + (0.4 * (d.fades - 2150)) / (SHAKE_MS - 2150)), 1], [SHAKE_MS, -d.sway * 0.2, down(1), 0]];
}
/** CSS's `ease-in`. */
function easeIn(p: number): number {
  let [lo, hi] = [0, 1];
  for (let n = 0; n < 22; n++) {
    const u = (lo + hi) / 2;
    if (3 * u * (1 - u) * (1 - u) * 0.42 + 3 * u * u * (1 - u) + u * u * u < p) lo = u;
    else hi = u;
  }
  const u = (lo + hi) / 2;
  return 3 * u * u * (1 - u) + u * u * u;
}

export class Fall {
  private readonly depths: { d: Depth; flakes: Falling[]; way: ReturnType<typeof way> }[];
  /** Where the last moment drew. */
  private last: [number, number, number, number][] = [];

  /** `far`: how much further than one shake's it falls. */
  constructor(far: number) {
    const rnd = seeded(5);
    this.depths = DEPTHS.map((d) => ({ d, flakes: falling(d, rnd), way: way(d, far) }));
  }

  /** The moment `ms` into the shake, on a felt `w` by `h` units, `px` device px to one. */
  draw(g: Pen, ms: number, [w, h, px]: readonly [number, number, number]): void {
    g.setTransform(px, 0, 0, px, 0, 0);
    for (const box of this.last) g.clearRect(...box);
    this.last = [];
    for (const depth of this.depths) this.drawDepth(g, ms, depth, [w / WIDE, h / HIGH]);
    g.globalAlpha = 1;
  }

  private drawDepth(g: Pen, ms: number, { d, flakes, way: moments }: Fall["depths"][number], [kx, ky]: readonly [number, number]): void {
    const n = moments.findIndex(([at]) => at > ms);
    if (n < 1) return;
    const [a, b] = [moments[n - 1], moments[n]];
    const k = easeIn((ms - a[0]) / (b[0] - a[0]));
    const [dx, dy, strength] = [lerp(a[1], b[1], k), lerp(a[2], b[2], k), lerp(a[3], b[3], k)];
    if (strength <= 0.002) return;
    const top = (HIGH + above(d)) / 2 - above(d);
    for (const f of flakes) {
      const [x, y] = [(f.x + WIDE / 2 + dx) * kx, (f.y + top + dy) * ky];
      if (y < -8 || y > HIGH * ky + 8) continue;
      g.globalAlpha = strength * f.a;
      if (d.soft) put(g, PICTURES().soft, [x, y, f.r, f.r]);
      else {
        g.fillStyle = f.colour;
        g.beginPath();
        g.ellipse(x, y, f.r, f.ry, f.turned, 0, 2 * Math.PI);
        g.fill();
      }
      this.last.push([x - f.r - 1.5, y - f.r - 1.5, 2 * f.r + 3, 2 * f.r + 3]);
    }
  }
}
