// The snow in the globe through one shake: a model of loose flakes in turning
// water, in fixed steps from a fixed seed, so a level and a time always give
// the same snow. The old snow is carried up the wall and breaks up, is churned
// round with the water, and falls and fills as the turn dies. Coordinates are
// from the globe's middle, y down.
import { EMPTIES, TURN, clamp, lerp, seeded, smooth, speedAt, turnedAt, turnsOf, wayOf } from "./turn";

/** The globe's radius, a step in seconds, and how many columns the snow's surface is kept in. */
export const R = 71;
export const DT = 1 / 60;
export const COLUMNS = 2 * R + 1;
const FOOT = R + 2;
const RAD = Math.PI / 180;

/** The settled snow: a base across the full width and three drifts before it.
 *  At level n a drift's shoulder is at `y[n]`, moved aside by `x[n]`. */
export interface Drift { base?: true; c: number; w: number; h: number; tilt: number; waves: readonly [number, number]; x: readonly number[]; y: readonly number[]; rim: string }
export const DRIFTS: readonly Drift[] = [
  { base: true, c: 0, w: 60, h: 0, tilt: 0.04, waves: [0.4, 2.1], x: [0, 0, 8, -6, 5], y: [100, 46, 22, -3, -27], rim: "#dce5f2" },
  { c: -44, w: 30, h: 14, tilt: 0.03, waves: [1.9, 0.3], x: [0, 0, 6, -8, 4], y: [100, 48, 25, 1, -24], rim: "#e0e8f4" },
  { c: 45, w: 31, h: 17, tilt: -0.03, waves: [3.3, 4.0], x: [0, 0, -9, 6, -5], y: [100, 50, 24, 3, -22], rim: "#e0e8f4" },
  { c: 4, w: 22, h: 7, tilt: 0.02, waves: [5.1, 1.2], x: [0, 0, 12, -14, 8], y: [100, 50, 27, 3, -25], rim: "#e2eaf6" },
];
function driftAt(d: Drift, x: number): number {
  const u = ((x - d.c) / d.w) ** 2;
  const body = d.base ? 2.6 * Math.sin(0.045 * x + d.waves[1]) : -d.h * Math.exp(-u) + 22 * (1 - Math.exp(-u / 5));
  return d.tilt * x + body + 1.0 * Math.sin(0.17 * x + d.waves[0]) + 0.5 * Math.sin(0.39 * x + d.waves[1]);
}
/** The tops of the four drifts at `level`, by column. */
export const surfaces = (level: number): Float32Array[] => DRIFTS.map((d) => Float32Array.from({ length: COLUMNS }, (_, c) => d.y[level] + driftAt(d, c - R - d.x[level])));
const highest = (ys: readonly Float32Array[], c: number): number => Math.min(...ys.map((y) => y[c]));

/** Where a flake is in its life. */
export const In = { waiting: 0, air: 1, gone: 2 } as const;
/** Powder, a flake, or one near the eye. */
export type Kind = 0 | 1 | 2;
export interface Flake {
  kind: Kind; is: (typeof In)[keyof typeof In]; x: number; y: number; vx: number; vy: number;
  /** How fast it crosses the screen, for its streak. */
  dx: number; dy: number;
  /** Radius, strength, how fast it falls, its flutter, and what it adds where it lands. */
  r: number; a: number; fall: number; flutter: number; mass: number;
  /** When it is loose, when it starts to fade, and how much is left of it. */
  from: number; fades: number; left: number;
  /** When the glass lets it go, on the shake that empties the globe. */
  out: number;
  tumble: number; tumbles: number; angle: number; phase: number; beat: number; chip: number; round: boolean;
  /** It was loose in the water already and shows slowly. */
  slow: boolean; tucked: boolean;
  /** Where in the old snow it lay. */
  lay: readonly [number, number] | null;
  kick: readonly [number, number];
  /** Its own distance from the middle as it is churned, and as it settles. */
  held: number; rest: number;
  /** How fast it takes up the water's motion: at first, and then. */
  early: number; later: number;
}
export interface Puff { x: number; y: number; lay: readonly [number, number] | null; on: boolean; quick: boolean; held: number; rest: number; r0: number; r1: number; a: number; from: number; tau: number }

const takeUp = (seconds: number) => 1 - Math.exp(-DT / seconds);
type Random = () => number;

/** What makes each kind what it is, drawn from the same numbers in the same order. */
function sized(kind: Kind, q: number, rnd: Random) {
  if (kind === 0) return { r: 0.32 + 0.5 * q * q, a: 0.42 + 0.45 * rnd(), fall: 14 + 20 * rnd(), lag: 0.05, flutter: 5 + 6 * rnd(), fades: 2.45 + 0.8 * rnd(), mass: 0.3, round: false };
  if (kind === 1) {
    const r = 0.8 + 0.95 * Math.pow(q, 1.6);
    return { r, a: 0.62 + 0.36 * rnd(), fall: 32 + 22 * rnd() + 8 * r, lag: 0.11, flutter: 10 + 14 * rnd(), fades: 3.05 + 0.3 * rnd(), mass: 1, round: rnd() < 0.45 };
  }
  return { r: 2.3 + 1.5 * q, a: 0.2 + 0.14 * rnd(), fall: 48 + 26 * rnd(), lag: 0.18, flutter: 14 + 12 * rnd(), fades: 3.1 + 0.1 * rnd(), mass: 2.5, round: false };
}
const kindOf = (u: number): Kind => { if (u < 0.62) return 0; return u < 0.96 ? 1 : 2; };

export class Snow {
  t = 0;
  readonly level: number;
  readonly next: number;
  readonly empties: boolean;
  readonly turns: number;
  readonly flakes: Flake[] = [];
  readonly puffs: Puff[] = [];
  /** The old snow in the glass's own frame, and the new as it rises. */
  readonly old: readonly Float32Array[];
  readonly rising: readonly Float32Array[] = DRIFTS.map(() => new Float32Array(COLUMNS).fill(FOOT));
  readonly top = new Float32Array(COLUMNS).fill(FOOT);
  readonly hadSnow: boolean;
  private readonly way: 1 | -1;
  private readonly filled: readonly Float32Array[];
  private readonly landed = new Float32Array(COLUMNS);
  private readonly grown = new Float32Array(COLUMNS);
  private readonly target = new Float32Array(COLUMNS);
  private readonly eddies: readonly { kx: number; ky: number; phase: number; w: number; a: number }[];
  /** The water's own turn, radians a second: quick to follow the glass, slow to let go. */
  private water = 0;
  private churned: [number, number] = [0, 0];

  constructor(level: number) {
    this.level = level;
    this.empties = level === EMPTIES;
    this.next = this.empties ? 0 : level + 1;
    this.turns = turnsOf(level);
    this.way = wayOf(level);
    const rnd = seeded(9001 + 131 * level + (this.empties ? 7 : 0));
    this.eddies = [0, 1, 2, 3].map((n) => {
      const across = 44 + 24 * n + 10 * rnd();
      const angle = rnd() * 6.283;
      const k = 6.283 / across;
      return { kx: k * Math.cos(angle), ky: k * Math.sin(angle), phase: rnd() * 6.283, w: (rnd() - 0.5) * 5, a: (50 + 30 * rnd()) / k };
    });
    this.old = surfaces(level);
    this.filled = surfaces(this.next);
    const top = Float32Array.from({ length: COLUMNS }, (_, c) => highest(this.old, c));
    const deep = (c: number) => Math.max(0, Math.sqrt(Math.max(0, R * R - (c - R) ** 2)) - top[c]);
    let most = 0;
    for (let c = 3; c < COLUMNS - 3; c++) most = Math.max(most, deep(c));
    this.hadSnow = most > 2;
    const bed: Bed = { top, deep, most, lets: this.letsGo() };
    const count = this.empties ? 600 : [240, 300, 360, 420][level];
    const share = this.empties ? 0.92 : [0, 0.5, 0.67, 0.75][level];
    for (let n = 0; n < count; n++) this.flakes.push(this.flake(rnd, bed, share));
    this.veil(rnd, bed);
  }

  /** The glass's angle at `t` seconds, in radians. */
  angle(t: number): number { return this.way * turnedAt(t * 1000, this.turns) * RAD; }

  /** When the old snow lets go: between 8 and 80 degrees of the turn. */
  private letsGo(): readonly [number, number] {
    let first = 0;
    for (let ms: number = TURN.wind; ms < TURN.stop; ms += 2) {
      const deg = turnedAt(ms, this.turns);
      if (!first && deg >= 8) first = ms / 1000;
      if (deg >= 80) return [first, ms / 1000];
    }
    return [first, 0];
  }

  private flake(rnd: Random, bed: Bed, share: number): Flake {
    const kind = kindOf(rnd());
    const q = rnd();
    const tumble = rnd() * 6.28;
    const phase = rnd() * 6.28;
    const chip = (rnd() * 4) | 0;
    const angle = rnd() * 3.14;
    const kick = [rnd(), rnd()] as const;
    const held = R * (0.3 + 0.64 * rnd());
    const rest = (R - 5) * Math.sqrt(rnd());
    const { lag, ...of } = sized(kind, q, rnd);
    rnd();
    const beat = 6.283 * (0.85 + 1.1 * rnd());
    const tumbles = 3 + 6 * rnd();
    const out = this.empties ? 0.34 + 0.9 * Math.pow(rnd(), 1.3) : Infinity;
    const p: Flake = { ...of, kind, is: In.waiting, x: 0, y: 0, vx: 0, vy: 0, dx: 0, dy: 0, from: 0, left: 1, out, tumble, tumbles, angle, phase, beat, chip,
      slow: false, tucked: false, lay: null, kick, held, rest, early: takeUp(lag * 3), later: takeUp(lag) };
    if (this.empties) p.fades = 9;
    if (!(this.hadSnow && rnd() < share && this.bury(p, rnd, bed))) this.scatter(p, rnd);
    return p;
  }

  /** Somewhere in the old snow, more of them where it is deep. */
  private bury(p: Flake, rnd: Random, { top, deep, most, lets: [first, last] }: Bed): boolean {
    for (let tries = 0; tries < 30; tries++) {
      const c = 3 + ((rnd() * 137) | 0);
      const depth = deep(c);
      if (rnd() * most >= depth) continue;
      p.lay = [c - R, top[c] + rnd() * depth * 0.92];
      p.from = first + (last - first) * Math.pow(rnd(), 0.8);
      return true;
    }
    return false;
  }

  /** New snow: some is flung in off the glass, the rest is loose already. */
  private scatter(p: Flake, rnd: Random): void {
    p.from = 0.2 + (p.kind === 0 ? 1.3 * Math.pow(rnd(), 1.6) : 0.75 * Math.pow(rnd(), 1.5));
    const a = rnd() * 6.283;
    if (rnd() < 0.45) {
      const speed = 30 + 80 * rnd();
      p.x = Math.cos(a) * (R - 2.5);
      p.y = Math.sin(a) * (R - 2.5);
      p.vx = -Math.cos(a) * speed;
      p.vy = -Math.sin(a) * speed;
      return;
    }
    const far = (R - 6) * (0.35 + 0.65 * Math.sqrt(rnd()));
    p.x = far * Math.cos(a);
    p.y = far * Math.sin(a);
    p.vx = (rnd() - 0.5) * 60;
    p.vy = (rnd() - 0.5) * 60;
    p.slow = true;
  }

  /** Wide slow puffs of powder that ride the water, and quick bright ones where the old snow lets go. */
  private veil(rnd: Random, { top, lets: [first, last] }: Bed): void {
    const wide = this.empties ? 14 : 7 + this.level;
    for (let n = 0; n < wide; n++) {
      const a = rnd() * 6.283;
      const far = 26 + 26 * rnd();
      const held = 30 + 18 * rnd();
      const rest = 34 * Math.sqrt(rnd());
      const r0 = 20 + 10 * rnd();
      const r1 = 38 + 14 * rnd();
      const strength = (this.empties ? 0.3 : 0.16 + 0.03 * this.level) * (0.7 + 0.6 * rnd());
      this.puffs.push({ x: far * Math.cos(a), y: far * Math.sin(a), lay: null, on: true, quick: false, held, rest, r0, r1, a: strength, from: 0.22 + 0.35 * rnd(), tau: 0.8 });
    }
    for (let n = 0; this.hadSnow && n < 8; n++) {
      const c = 10 + n * 17 + ((rnd() * 8) | 0);
      const held = 34 + 16 * rnd();
      const rest = 30 * rnd();
      const r0 = 9 + 4 * rnd();
      const r1 = 22 + 8 * rnd();
      this.puffs.push({ x: 0, y: 0, lay: [c - R, Math.min(60, top[c] + 3)], on: false, quick: true, held, rest, r0, r1, a: 0.3 + 0.12 * rnd(), from: first + (last - first) * (n / 8), tau: 0.45 });
    }
  }

  /** On by one step. */
  step(): void {
    const t = this.t + DT;
    const glass = this.way * speedAt(t * 1000, this.turns) * RAD;
    this.t = t;
    this.water += (glass - this.water) * takeUp(Math.abs(glass) > Math.abs(this.water) ? 0.1 : 0.4);
    const now: Now = { t, glass,
      churn: (0.12 + 0.95 * Math.min(1, Math.abs(this.water) / 9)) * smooth(0, 0.15, t),
      // nothing settles while the water turns fast
      settles: (1 - smooth(2, 6, Math.abs(this.water))) * smooth(0.3, 0.6, t) * (this.empties ? 0.3 : 1),
      spin: Math.min(1, Math.abs(this.water) / 8),
      // held out toward the glass while it turns; as the turn dies the cloud fills the globe
      hold: 4.5 * smooth(0.2, 0.4, t) * (1 - smooth(2.0, 2.6, t)) };
    this.rise(t);
    for (const p of this.flakes) {
      if (p.is === In.waiting && t >= p.from) this.loose(p, t);
      if (p.is === In.air) this.fly(p, now);
    }
    for (const q of this.puffs) if (t >= q.from) this.drift(q, now);
  }

  /** The new drifts come from nothing at the foot of the glass and only rise, sooner where flakes land. */
  private rise(t: number): void {
    const { target, grown } = this;
    const ramp = this.empties ? 0 : Math.pow(smooth(1.15, 3.3, t), 1.2);
    for (let c = 0; c < COLUMNS; c++) target[c] = this.empties ? 0 : ramp + (1 - ramp) * Math.min(0.5, 1 - Math.exp(-this.landed[c] / 10));
    const at = (c: number) => target[clamp(c, 0, COLUMNS - 1)];
    for (let c = 0; c < COLUMNS; c++) {
      // neighbours grow together: mounds, not spikes
      const near = (at(c - 8) + at(c - 4) + 2 * target[c] + at(c + 4) + at(c + 8)) / 6;
      grown[c] = Math.max(grown[c], grown[c] + (near - grown[c]) * (t > 3.35 ? 0.3 : 0.09));
      let top = Infinity;
      for (let n = 0; n < DRIFTS.length; n++) {
        const y = FOOT + (this.filled[n][c] - FOOT) * Math.pow(grown[c], n ? 0.72 : 1.25);
        this.rising[n][c] = y;
        if (y < top) top = y;
      }
      this.top[c] = top;
    }
  }

  private land(c: number, mass: number): void {
    for (let d = -20; d <= 20; d++) if (c + d >= 0 && c + d < COLUMNS) this.landed[c + d] += mass * Math.exp(-(d * d) / 128);
  }

  /** The four eddies' push at (x, y), into `churned`. */
  private churn(x: number, y: number, { t, churn }: Now): void {
    let ux = 0;
    let uy = 0;
    for (const e of this.eddies) {
      const c = Math.cos(e.kx * x + e.ky * y + e.phase + e.w * t) * e.a * churn;
      ux += e.ky * c;
      uy -= e.kx * c;
    }
    this.churned[0] = ux;
    this.churned[1] = uy;
  }

  /** `lay` in the glass's frame, where the glass has carried it by `t`. */
  private carried([x, y]: readonly [number, number], t: number): [number, number] {
    const a = this.angle(t);
    const [ca, sa] = [Math.cos(a), Math.sin(a)];
    return [x * ca - y * sa, x * sa + y * ca];
  }

  private loose(p: Flake, t: number): void {
    p.is = In.air;
    if (!p.lay) return;
    [p.x, p.y] = this.carried(p.lay, t);
    const r = Math.sqrt(p.x * p.x + p.y * p.y) + 0.001;
    const kick = 30 + 150 * p.kick[0];
    const side = (p.kick[1] - 0.5) * 120;
    p.vx = (-p.x / r) * kick - (p.y / r) * side;
    p.vy = (-p.y / r) * kick + (p.x / r) * side;
  }

  /** Radians a second the water turns at `r`: at the glass, the glass's own. */
  private turning(r: number, glass: number): number { return this.water + (glass - this.water) * Math.pow(Math.min(1, r / R), 3); }

  private fly(p: Flake, now: Now): void {
    const { t, glass } = now;
    const open = t > p.out;
    const turning = this.turning(Math.sqrt(p.x * p.x + p.y * p.y) + 0.001, glass);
    const far = this.carry(p, turning, now);
    this.steer(p, far, now, open);
    p.x += p.vx * DT;
    p.y += p.vy * DT;
    const r = Math.sqrt(p.x * p.x + p.y * p.y) + 0.001;
    if (!open && r > R - 1) {
      p.x *= (R - 1) / r;
      p.y *= (R - 1) / r;
    }
    if (open && r > R + 8) { p.is = In.gone; return; }
    p.dx = p.vx - turning * p.y;
    p.dy = p.vy + turning * p.x;
    p.tumble += p.tumbles * DT * (1 + Math.min(4, Math.sqrt(p.dx * p.dx + p.dy * p.dy) / 110));
    if (!this.empties && this.settle(p, r, now)) return;
    if (t > p.fades) {
      p.left = 1 - (t - p.fades) / 0.38;
      if (p.left <= 0) p.is = In.gone;
    }
  }

  /** Turned about the middle exactly, so the step itself throws nothing outward. Its distance from the middle as it was. */
  private carry(p: Flake, turning: number, now: Now): number {
    const r = Math.sqrt(p.x * p.x + p.y * p.y) + 0.001;
    const a = turning * DT;
    const [ca, sa, x] = [Math.cos(a), Math.sin(a), p.x];
    p.x = x * ca - p.y * sa;
    p.y = x * sa + p.y * ca;
    this.churn(p.x, p.y, now);
    return r;
  }

  private steer(p: Flake, r: number, { t, settles, spin, hold }: Now, open: boolean): void {
    const beat = p.beat * t + p.phase;
    const sway = Math.cos(beat);
    const out = clamp((lerp(p.rest, p.held, spin) - r) * hold, -90, 90);
    const toX = this.churned[0] + (p.x / r) * out + p.flutter * Math.sin(beat) * settles;
    const toY = this.churned[1] + (p.y / r) * out + p.fall * settles * (0.6 + 0.8 * sway * sway);
    const k = t - p.from < 0.16 ? p.early : p.later;
    p.vx += (toX - p.vx) * k;
    p.vy += (toY - p.vy) * k;
    if (open) {
      // let go: it leaves along the radius, still turning
      const leaves = 260 * smooth(0, 0.25, t - p.out);
      p.vx += (p.x / r) * leaves * k;
      p.vy += (p.y / r) * leaves * k;
    } else if (r > R - 10) this.wall(p, r);
  }

  /** The glass takes what of its speed is outward. */
  private wall(p: Flake, r: number): void {
    const [nx, ny] = [p.x / r, p.y / r];
    const outward = p.vx * nx + p.vy * ny;
    if (outward <= 0) return;
    const s = smooth(R - 10, R - 2, r) * outward;
    p.vx -= nx * s;
    p.vy -= ny * s;
  }

  /** Lands it if it has reached the snow; one at the glass low down tucks in there. True once it has landed. */
  private settle(p: Flake, r: number, { t, settles }: Now): boolean {
    const c = clamp(Math.round(p.x) + R, 0, COLUMNS - 1);
    if (settles > 0.5 && r > R - 2.5 && p.y > 8) this.tuck(p, c, t);
    const falling = settles > 0.25 && p.dy > 0 && t - p.from > 0.3;
    if (!falling || p.y <= this.top[c] + (p.kind === 2 ? 3 : 1.5)) return false;
    p.is = In.gone;
    if (!p.tucked) this.land(c, p.mass);
    return true;
  }

  private tuck(p: Flake, c: number, t: number): void {
    if (p.tucked) return;
    p.tucked = true;
    p.fades = Math.min(p.fades, t - 0.12);
    this.land(c, p.mass * 0.3);
  }

  private drift(q: Puff, now: Now): void {
    if (q.lay && !q.on) [q.x, q.y] = this.carried(q.lay, now.t);
    q.on = true;
    const r = Math.sqrt(q.x * q.x + q.y * q.y) + 0.001;
    const a = this.turning(r, now.glass) * 0.92 * DT;
    const [ca, sa, x] = [Math.cos(a), Math.sin(a), q.x];
    q.x = x * ca - q.y * sa;
    q.y = x * sa + q.y * ca;
    this.churn(q.x, q.y, now);
    const out = this.empties && now.t > 0.5 ? 150 : clamp((lerp(q.rest, q.held, now.spin) - r) * now.hold * 0.6, -50, 50);
    q.x += (this.churned[0] * 0.6 + (q.x / r) * out) * DT;
    q.y += (this.churned[1] * 0.6 + (q.y / r) * out + 8 * now.settles) * DT;
    const far = Math.sqrt(q.x * q.x + q.y * q.y);
    if (!this.empties && far > R - 14) {
      q.x *= (R - 14) / far;
      q.y *= (R - 14) / far;
    }
  }
}

/** The old snow: its top and depth by column, the most of it, and when it lets go. */
interface Bed { top: Float32Array; deep: (c: number) => number; most: number; lets: readonly [number, number] }
/** The water at this step. */
interface Now { t: number; glass: number; churn: number; settles: number; spin: number; hold: number }
