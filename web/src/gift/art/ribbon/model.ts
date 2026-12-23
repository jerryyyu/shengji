// The gift's ribbon as cloth: two loops, a knot, two tails and the bands round
// the box, all drawn out through the right tail. What it looks like at a moment
// is worked out from that moment alone (`frameAt`), nearest last.
import { VIEW, add, cross, dot, drawnAt, eased, lerp, mul, norm, part, sub, within } from "../space";
import type { Outline, V3 } from "../space";
import { HALF, addShadow, addStrip } from "./cloth";
import type { Drawing, Face, Quad, Shadow } from "./cloth";
import { laid, lay } from "./lay";
import type { Path } from "./lay";

/** When the right tail is taken up, and when the last of the cloth has gone, in ms. */
export const UNDONE = 150;
export const RIBBON_END = 905;

const [UP, FRONT, RIGHT]: readonly V3[] = [[0, 0, 1], [0, -1, 0], [1, 0, 0]];
const KNOT: V3 = [56.9, 56, 3];
const FRONT_BAND = lay([[[56.9, 56, 0.8], UP], [[56.9, 1.6, 0.8], UP], [[56.9, -0.9, -1.6], FRONT], [[56.9, -0.9, -23], FRONT], [[57.2, 4.2, -30], FRONT], [[57.6, 4.2, -108], FRONT]]);
const RIGHT_BAND = lay([[[56.9, 56, 0.8], UP], [[112.1, 56, 0.8], UP], [[114.6, 56, -1.6], RIGHT], [[114.6, 56, -23], RIGHT], [[110.6, 56.4, -30], RIGHT], [[110.6, 57, -110], RIGHT]]);
const BACK_BAND = lay([[[56.9, 56, 0.8], UP], [[56.9, 111.4, 0.8], UP]]);
const LEFT_BAND = lay([[[56.9, 56, 0.8], UP], [[0.6, 56, 0.8], UP]]);
const LEFT_TAIL = lay([[[55, 54, 3.2], UP], [[49, 43, 2.6], UP], [[40, 22, 1.8], UP], [[34, 4, 1.6], UP], [[32, -2.6, -2.4], FRONT], [[30, -3.4, -15], [-0.12, -1, 0.1]], [[27, -3.2, -32], [0.1, -1, 0]], [[25.5, -3, -47], [-0.1, -1, 0.06]]], 3.5);
const RIGHT_TAIL = lay([[[58.8, 54, 3.2], UP], [[68, 43, 2.6], UP], [[82, 23, 1.8], UP], [[91, 4.4, 1.6], UP], [[93.6, -2.6, -2.4], FRONT], [[96, -3.4, -13], [0.14, -1, 0.1]], [[98.4, -3.2, -27], [-0.08, -1, 0]], [[99.6, -3, -36], [0.1, -1, 0.05]]], 3.5);

/** The outlines of the box's faces, which its shadows keep to. */
const LIP = [78, 144, 191, 157, 191, 181, 78, 168];
export const FACES: Readonly<Record<Face, readonly Outline[]>> = {
  top: [[78, 144, 191, 157, 248, 142, 135, 129]], lip: [LIP], front: [LIP, [84, 168, 190, 181, 190, 266, 84, 248]],
  side: [[191, 157, 248, 142, 248, 166, 242, 166, 242, 246, 190, 266, 190, 181, 191, 181]],
};

/** One of the bow's loops, `long` round: the way it stands, and the way its edge faces. */
const LOOPS = { right: { side: 1, stands: norm([0.84, -0.08, 0.54]), edge: [-0.2, -0.95, 0] }, left: { side: -1, stands: norm([-0.9, -0.02, 0.44]), edge: [0.2, -0.95, 0] } } as const;
function addLoop(to: Drawing, { side, stands, edge }: typeof LOOPS[keyof typeof LOOPS], long: number): void {
  if (long < 4) return;
  const reach = long / 2.42;
  const across = norm(sub(edge, mul(stands, dot(edge, stands))));
  const over = cross(across, stands);
  const from = add(KNOT, [side * 3.5, -0.5, 1.5]);
  const middle = add(from, mul(stands, reach * 0.56));
  const count = Math.max(10, Math.round(long / (to.fine ? 1.35 : 2.7)));
  const steps = Array.from({ length: count + 1 }, (_, n) => n / count);
  const at = steps.map((v) => {
    const open = Math.sin(Math.PI * v);
    const [x, y] = [reach * (1 - Math.cos(2 * Math.PI * v)) / 2, reach * 0.56 * Math.sin(2 * Math.PI * v) * Math.sqrt(open)];
    return add(add(add(from, mul(stands, x)), mul(over, y * side)), mul(UP, reach * 0.16 * open));
  });
  const out = at.map((p) => { const way = norm(sub(p, middle)); return norm(sub(way, mul(across, dot(way, across)))); });
  const turned = out.map((way, n) => { const turn = 0.9 * Math.sin(Math.PI * n / count); return norm(add(mul(across, Math.cos(turn)), mul(way, -Math.sin(turn)))); });
  const cloth = { at, across: turned, half: (n: number) => HALF * (0.5 + 0.5 * Math.pow(Math.sin(Math.PI * steps[n]), 0.45)) };
  addStrip(to, cloth, { near: 1.5, out });
  addShadow(to, cloth, "top", 0.2);
}

const [KNOT_AXIS, KNOT_SLIPS] = [norm([0.97, -0.2, 0.1]), norm([0.86, -0.42, 0.28])];
const KNOT_SIDE = norm(cross(KNOT_AXIS, UP));
const KNOT_UP = cross(KNOT_SIDE, KNOT_AXIS);
/** The band round the middle of the bow: drawn tight, then slipping off along the pull. */
function addKnot(to: Drawing, ms: number): void {
  const slip = eased(540, 650, ms);
  const size = 1 - 0.14 * eased(170, 520, ms) - 0.86 * slip;
  if (size < 0.06) return;
  const middle = add(add(KNOT, [0, -1.5, 4.2 * size]), mul(KNOT_SLIPS, 26 * slip));
  const count = to.fine ? 44 : 22;
  const round = Array.from({ length: count + 1 }, (_, n) => (n / count) * Math.PI * 2 + 0.4);
  const from = round.map((a) => add(mul(KNOT_SIDE, 8.6 * size * Math.cos(a)), mul(KNOT_UP, 6.2 * size * Math.sin(a))));
  const out = from.map(norm);
  addStrip(to, { at: from.map((r) => add(middle, r)), across: out.map((r, n) => norm(add(KNOT_AXIS, mul(r, 0.18 * Math.sin(round[n] * 2))))), half: () => 6.8 * size },
    { near: 4, out, extra: (n) => -0.2 * Math.max(0, Math.cos((n / count) * Math.PI * 6 + 1)) ** 6 + 0.03 });
}

/** How long the drawn-out length may be, and how far along it cloth from the loops twists over. */
const LONGEST = 300;
const TWISTS = [-34, -128, -214, -300, -382];
/** The pull at `ms`: `taken` up from the tail's lie, `run` cloth past the knot, and `gone` once the last has left it. */
function pullAt(ms: number) {
  const [taken, gone] = [eased(UNDONE, 330, ms), within((ms - 770) / 130)];
  const run = 190 * eased(170, 560, ms) + 250 * part(560, 790, ms);
  return { taken, gone, run, from: 330 * gone * gone, to: Math.min(LONGEST, RIGHT_TAIL.long + run) };
}
type Pull = ReturnType<typeof pullAt>;

/** The line it is drawn along: from the knot up the pull, sagging, then whipping free. */
function lineAt(ms: number, { taken, gone, from }: Pull): (s: number) => V3 {
  const pull = norm(lerp([0.58, -0.42, 0.7], [0.8, -0.42, 0.54], eased(240, 520, ms)));
  const aside = norm(cross(pull, UP));
  const sag = 96 - 34 * eased(380, 520, ms) + 46 * eased(585, 670, ms) - 26 * eased(690, 770, ms) + 44 * gone;
  const sways = 1.5 + 7 * eased(585, 640, ms) * (1 - eased(660, 790, ms));
  const [b1, b2, b3] = [add(KNOT, mul(norm([pull[0], pull[1], 0.3 + 0.25 * taken]), 70)), add(add(KNOT, mul(pull, 170)), [0, 0, -sag]), add(KNOT, mul(pull, LONGEST))];
  const whip = (p: V3, s: number): V3 => {
    if (gone <= 0) return p;
    const k = within(1 - (s - from) / 80);
    return add(p, add(mul(aside, 20 * k * k * Math.sin((ms - 770) * 0.042 + 0.4)), mul(UP, 12 * k * k * Math.sin((ms - 770) * 0.05))));
  };
  /** Over the lid it lies on it. */
  const above = (p: V3): V3 => (p[0] > -2 && p[0] < 115 && p[1] > -2 && p[1] < 113 && p[2] < 2 ? [p[0], p[1], 2] : p);
  return (s) => {
    const u = s / LONGEST;
    const m = 1 - u;
    const p = add(add(mul(KNOT, m * m * m), mul(b1, 3 * m * m * u)), add(mul(b2, 3 * m * u * u), mul(b3, u * u * u)));
    return above(whip(add(p, mul(aside, sways * Math.sin(s * 0.07 - ms * 0.03) * eased(0, 60, s))), s));
  };
}
/** The way its width lies at `s`, before the pull has all of it: `flat` across it, `rise` out of it. */
function twistAt(s: number, { taken, gone, run, from }: Pull): number {
  const curl = 1.05 * eased(4, 60, s) * taken + (gone > 0 ? 1.7 * within(1 - (s - from) / 80) : 0);
  return TWISTS.reduce((sum, m) => sum + Math.PI * eased(m + 20, m - 20, s - run), curl);
}
/** Where the right tail lies, `k` of the way down it, and the way its width does. */
function tailAt({ at, face }: Pick<Path, "at" | "face">, k: number): readonly [V3, V3] {
  const f = within(k) * (at.length - 1);
  const n = Math.min(at.length - 2, Math.floor(f));
  return [lerp(at[n], at[n + 1], f - n), norm(cross(norm(lerp(face[n], face[n + 1], f - n)), norm(sub(at[n + 1], at[n]))))];
}
/** The length the pull draws out: the right tail at first, then all the rest after it. */
function addPulled(to: Drawing, ms: number): void {
  const pull = pullAt(ms);
  const line = lineAt(ms, pull);
  const tail = to.fine ? RIGHT_TAIL.fine : RIGHT_TAIL;
  const [at, across, ahead]: [V3[], V3[], number[]] = [[], [], []];
  for (let s = pull.from; s <= pull.to + 0.01; s += to.fine ? 1.5 : 3) {
    const p = line(s);
    const along = norm(sub(line(s + 1.5), p));
    const flat = norm(cross(UP, along));
    const twist = twistAt(s, pull);
    const width = norm(add(mul(flat, Math.cos(twist)), mul(cross(along, flat), Math.sin(twist))));
    const [lies, wide] = pull.taken < 1 ? tailAt(tail, s / pull.to) : [p, width];
    const here = pull.taken < 1 ? lerp(lies, p, pull.taken) : p;
    at.push(here);
    across.push(pull.taken < 1 ? norm(lerp(wide, width, pull.taken)) : width);
    ahead.push(Math.max(0, dot(sub(here, KNOT), VIEW) - 72) * pull.taken);
  }
  const cloth = { at, across, half: () => HALF };
  addStrip(to, cloth, { near: 3, ahead, cutLast: pull.to < 299, cutFirst: pull.gone > 0 });
  for (const on of ["top", "lip"] as const) addShadow(to, cloth, on, 0.36);
}

/** A band that runs from the knot over the box, and what is left of it: `loose` ones lift as their end nears the lid. */
const BANDS = [
  { path: FRONT_BAND, goes: [540, 750], loose: true, below: "front" }, { path: RIGHT_BAND, goes: [560, 780], loose: true, below: "side" },
  { path: BACK_BAND, goes: [640, 750], loose: false, below: "side" }, { path: LEFT_BAND, goes: [660, 780], loose: false, below: "side" },
] as const;
function addBand(to: Drawing, { path, goes: [first, last], loose, below }: typeof BANDS[number], ms: number): void {
  const kept = 1 - Math.pow(part(first, last, ms), 1.25);
  const keep = path.long * kept;
  if (keep < 3) return;
  const free = loose && kept < 1 ? eased(86, 112, keep) : 0;
  const { at, across, along } = laid(to.fine ? path.fine : path, keep, free);
  addStrip(to, { at, across, half: () => HALF }, { near: -2, extra: (n) => 0.11 * Math.sin(along[n] * 0.05 + 1.2), cutLast: free > 0.5 });
  const edge = (n: number, k: number) => { const [x, y] = drawnAt(add(at[n], mul(across[n], HALF * k))); return [x + 1.7, y + 2.1]; };
  for (let n = 0; n < at.length - 1; n++) {
    to.shadows.push({ on: at[n][2] > 0 ? "top" : below, p: [...edge(n, -1.12), ...edge(n, 1.12), ...edge(n + 1, 1.12), ...edge(n + 1, -1.12)], a: 0.3 });
  }
}
function addLeftTail(to: Drawing, ms: number): void {
  const keep = LEFT_TAIL.long * (1 - eased(330, 610, ms));
  if (keep <= 3) return;
  const { at, across } = laid(to.fine ? LEFT_TAIL.fine : LEFT_TAIL, keep, 1);
  addStrip(to, { at, across, half: () => HALF * 0.96 }, { near: 0.5, cutLast: true });
  for (const on of ["top", "lip"] as const) addShadow(to, { at, across, half: () => HALF }, on, 0.24);
}

/** The ribbon `ms` into the opening, the farthest piece first; `fine` for the picture of it at rest. */
export function ribbonAt(ms: number, fine = false): { quads: readonly Quad[]; shadows: readonly Shadow[] } {
  const to: Drawing = { quads: [], shadows: [], fine };
  if (ms >= RIBBON_END) return to;
  for (const band of BANDS) addBand(to, band, ms);
  addLeftTail(to, ms);
  addLoop(to, LOOPS.right, 88 * (1 - eased(170, 490, ms)));
  addLoop(to, LOOPS.left, 98 * (1 - eased(240, 560, ms)));
  addPulled(to, ms);
  addKnot(to, ms);
  to.quads.sort((a, b) => a.z - b.z);
  return to;
}
