// Koi Garden: a lotus on a round pool among lily pads, in clear water. A pull on
// the willow turns the flower once about; the two koi in the corner swim once
// round the middle, under the cards, and come home. Four of the pads have a
// flower, open or closed: the koi change each as they pass it, and the willow
// all four in a wave. What the willow opens lights from within, and the lotus
// with it, from its heart outward; what the koi open does not.
// Every drawing is a painted picture in ./koi; the lotus and the lilies are the
// shapes they were, petal for petal.
// The centre is drawn about the middle of the trick cross, (0, 0).
import { round } from "../drawing";
import { fade, fadeOut, heldAt, move, scale, turn } from "../moves";
import type { Act, BoardArt, Box, Fixture, Floor, FixtureId, Part, Place, Pose, Row, Spark, Step, Widget } from "../types";
import pondSrc from "./koi/pond.webp";
import pondRingsSrc from "./koi/pond_rings.webp";
import padSmallSrc from "./koi/pad_small.webp";
import ringSrc from "./koi/ring.webp";
import wakeSrc from "./koi/wake.webp";
import "./koi.css";
import netSrc from "./koi/net.webp";
import lightSrc from "./koi/light.webp";
import glowSrc from "./koi/lotus_glow.webp";
import outerSrc from "./koi/lotus_outer.webp";
import outerLitSrc from "./koi/lotus_outer_lit.webp";
import innerSrc from "./koi/lotus_inner.webp";
import innerLitSrc from "./koi/lotus_inner_lit.webp";
import shadeSrc from "./koi/lotus_shade.webp";
import strand0 from "./koi/willow_strand0.webp";
import strand1 from "./koi/willow_strand1.webp";
import strand2 from "./koi/willow_strand2.webp";
import leaf0 from "./koi/willow_leaf0.webp";
import leaf1 from "./koi/willow_leaf1.webp";
import afloatSrc from "./koi/willow_float.webp";
import poolSrc from "./koi/koi_pool.webp";
import koiWakeSrc from "./koi/koi_wake.webp";
import redBody from "./koi/koi_red_body.webp";
import redTail from "./koi/koi_red_tail.webp";
import blackBody from "./koi/koi_black_body.webp";
import blackTail from "./koi/koi_black_tail.webp";
import padLowerRight from "./koi/pad_lowerRight.webp";
import shadeLowerRight from "./koi/padshade_lowerRight.webp";
import lilyLowerRight from "./koi/lily_lowerRight.webp";
import lilyLitLowerRight from "./koi/lily_lowerRight_lit.webp";
import padLowerLeft from "./koi/pad_lowerLeft.webp";
import shadeLowerLeft from "./koi/padshade_lowerLeft.webp";
import lilyLowerLeft from "./koi/lily_lowerLeft.webp";
import lilyLitLowerLeft from "./koi/lily_lowerLeft_lit.webp";
import padUpperLeft from "./koi/pad_upperLeft.webp";
import shadeUpperLeft from "./koi/padshade_upperLeft.webp";
import lilyUpperLeft from "./koi/lily_upperLeft.webp";
import lilyLitUpperLeft from "./koi/lily_upperLeft_lit.webp";
import padUpperRight from "./koi/pad_upperRight.webp";
import shadeUpperRight from "./koi/padshade_upperRight.webp";
import lilyUpperRight from "./koi/lily_upperRight.webp";
import lilyLitUpperRight from "./koi/lily_upperRight_lit.webp";

/** How bright the brightest line of the net of light on the still water is: this alone makes the whole net fainter or stronger. */
const NET = 0.235;
/** The net, repeated beside and below itself; the middle of the trick cross stands on its left edge, 150 down it. Where a table keeps the water bare is koi.css's. */
const net: Floor = { src: netSrc, tile: [880, 440], from: [0, 150], strength: NET };
/** The light that crosses the floor while the water is stirred: between the plays, so it reaches no hand, header or name on any table. */
const LIGHT_BOX: Box = [-260, -120, 520, 270];

// the lilies
const CLOSED = `${scale(0.3)} ${turn(-50)}`;
const OPEN = `${scale(1)} ${turn(0)}`;
/** The pad dips as a koi reaches it, this far into its act; then the flower turns. */
const TOUCH = 140;
const dip = (y: number, k: number) => `translateY(${y}px) ${scale(k)}`;
const stirred: Record<string, Row[]> = {
  pad: [[0, dip(0, 1)], [TOUCH + 60, dip(2, 0.9)], [TOUCH + 320, dip(-0.6, 1.03)], [TOUCH + 600, dip(0, 1)]],
  rings: [[0, scale(0.5), 0], [TOUCH - 1, scale(0.5), 0], [TOUCH, scale(0.5), 0.85], [TOUCH + 950, scale(1.75), 0]],
};
const flower = (...rows: [number, string][]): Row[] => rows.map(([ms, how]) => [TOUCH + ms, how]);
const open: Act = { ms: TOUCH + 1150, ease: "linear", rows: { ...stirred, flower: flower([120, CLOSED], [820, `${scale(1.1)} ${turn(8)}`], [1150, OPEN]) } };
/** The lily's light comes up as the flower turns, and is out in a moment, wherever the flower is. */
const openLit: Act = { ...open, rows: { ...open.rows, light: fade(TOUCH + 300, 700) } };
const OUT_MS = 450;
const dimmed: Act = { ms: 1, rows: { light: fadeOut(0, OUT_MS) } };
const close: Act = { ms: TOUCH + 950, ease: "linear", rows: { ...stirred, flower: flower([120, OPEN], [520, `${scale(0.5)} ${turn(-30)}`], [900, CLOSED]) } };
const closeLit: Act = { ...close, rows: { ...close.rows, light: fadeOut(0, OUT_MS) } };
/** One pad of radius `r` about (x, y), measured from the corner or middle it stands by: the leaf, its shade on the floor, its flower shut and lit. */
function lily(id: FixtureId, at: Fixture["at"], { x, y, r, art, pad, shade, flower, lit }: { x: number; y: number; r: number; art: string; pad: string; shade: string; flower: string; lit: string }): Fixture {
  const middle = [x, y] as const;
  const about = (w: number, h: number): Box => [x - w, y - h, 2 * w, 2 * h];
  const pose = (turned: string, light: number) => ({ rings: { opacity: 0 }, flower: { transform: turned }, light: { opacity: light } });
  return {
    id, at, start: "closed",
    hop: { id: `prop-${art}`, foot: [x, y + r], up: 6, shadow: shade },
    parts: [
      { id: "pad", origin: middle, box: about(r + 8, r + 8), src: pad, parts: [{ id: "flower", origin: middle, box: about(15, 15), src: flower, parts: [{ id: "light", origin: middle, box: about(15, 15), src: lit }] }] },
      { id: "rings", origin: middle, box: about(r + 8, r + 6), src: ringSrc },
    ],
    states: {
      closed: { pose: pose(CLOSED, 0), on: { sparked: { act: "open", to: "open" }, glow: { act: "openLit", to: "lit" } } },
      open: { pose: pose(OPEN, 0), on: { sparked: { act: "close", to: "closed" }, glow: { act: "close", to: "primed" } } },
      lit: { pose: pose(OPEN, 1), on: { sparked: { act: "closeLit", to: "closed" }, glow: { act: "closeLit", to: "primed" }, dim: { act: "dimmed", to: "open" } } },
      // the willow's light came while it was still to be opened by the koi: they open it lit
      primed: { pose: pose(CLOSED, 0), on: { sparked: { act: "openLit", to: "lit" }, glow: { act: "openLit", to: "lit" }, dim: { act: "dimmed", to: "closed" } } },
    },
    acts: { open, openLit, close, closeLit, dimmed },
  };
}
const LILIES: readonly Fixture[] = [
  lily("fixture-lower-right", "br", { x: -29, y: -30, r: 20, art: "lowerRight", pad: padLowerRight, shade: shadeLowerRight, flower: lilyLowerRight, lit: lilyLitLowerRight }),
  // clear of the WINS tag and an upright iPad's plays
  lily("fixture-lower-left", "centre", { x: -128, y: 91, r: 16, art: "lowerLeft", pad: padLowerLeft, shade: shadeLowerLeft, flower: lilyLowerLeft, lit: lilyLitLowerLeft }),
  lily("fixture-upper-left", "tl", { x: 29, y: 32, r: 19, art: "upperLeft", pad: padUpperLeft, shade: shadeUpperLeft, flower: lilyUpperLeft, lit: lilyLitUpperLeft }),
  lily("fixture-upper-right", "centre", { x: 138, y: -78, r: 15, art: "upperRight", pad: padUpperRight, shade: shadeUpperRight, flower: lilyUpperRight, lit: lilyLitUpperRight }),
];
/** The four from left to right, as the willow's wave reaches them. */
const ACROSS = [2, 1, 3, 0].map((n) => LILIES[n].id);

// the lotus

const smooth = (k: number) => { const t = Math.min(1, Math.max(0, k)); return t * t * (3 - 2 * t); };
const EASE = "cubic-bezier(0.12, 0.7, 0.2, 1)";
/** The two rings turn as one flower, a whole turn, a little past and back, so it rests as it was: the heart goes less far past. */
const spin = (past: number): Row[] => [[160, turn(0)], [1320, turn(-360 - past)], [1700, turn(-360)]];
const flare = (k: number, at: number, ms: number): Row[] => [[160, scale(1)], [at, scale(k)], [ms, scale(1)]];
const tug = (n: number): Row[] => {
  const at = 60 * n;
  const pull = (y: number, deg: number) => `translateY(${y}px) rotate(${deg}deg)`;
  return [[0, pull(0, 0)], [at + 150, pull(5, -2)], [at + 370, pull(-1.5, 6)], [at + 600, pull(0, -4)], [at + 820, pull(0, 2)], [at + 1020, pull(0, 0)]];
};
const STRANDS = [[10, strand0], [20, strand1], [30, strand2]] as const;
const pulled: Act["rows"] = {
  outerFlare: flare(1.13, 520, 1500), outer: spin(18), innerFlare: flare(1.12, 480, 1400), inner: spin(11),
  // a ring goes out from inside the pool's rim, over the water
  ring: [[560, scale(0.74), 0], [620, scale(0.76), 0.9], [1050, scale(1.12), 0.5], [1500, scale(1.5), 0]],
  // the light crosses the floor from the willow's side of the pond to the far one, as the wave over the lilies does
  sweep: [[0, move(-26, -7), 0], [200, move(-23, -6), 0], [560, move(-12, -3), 0.6], [1150, move(10, 3), 0.55], [1800, move(26, 7), 0]],
  strand0: tug(0), strand1: tug(1), strand2: tug(2),
  leaf0: [[0, move(0, 0), 0], [220, move(0, 0), 0], [280, move(0, 0), 1], [1050, move(-6, 24, 150), 0.9], [1250, move(-7, 28, 180), 0]],
  leaf1: [[0, move(0, 0), 0], [400, move(0, 0), 0], [460, move(0, 0), 1], [1250, move(5, 26, -160), 0.9], [1450, move(6, 30, -190), 0]],
};
/** A fade's own soft start and end, in an act whose moves are thrown and slow. */
const softly = (from: number, to: number): Row[] => Array.from({ length: 9 }, (_, n): Row => [from + ((to - from) * n) / 8, null, smooth(n / 8)]);
/** The light starts in the heart and goes out through the petals to the water; the two leaves that fell lie where they came down. */
const lights = { innerLight: softly(420, 1150), outerLight: softly(640, 1400), glow: softly(820, 1750), afloat: [[0, null, 0], [1240, null, 0], [1520, null, 1]] as Row[] };
const out = { innerLight: fadeOut(0, OUT_MS), outerLight: fadeOut(0, OUT_MS), glow: fadeOut(0, OUT_MS), afloat: fadeOut(0, 300) };
const turned = heldAt(pulled, 560, 1000);
const held = (light: number): NonNullable<Act["still"]> => ({ ...turned, pose: { ...turned.pose, outerLight: { opacity: light }, innerLight: { opacity: light }, sweep: { opacity: 0 }, glow: { opacity: light }, afloat: { opacity: light } } });
/** The willow's wave over the lilies, each changed as `how` says; one that closes them puts their light out first. */
const wave = (how: "sparked" | "glow"): Spark[] => [
  ...(how === "sparked" ? ACROSS.map((to): Spark => ({ to, how: "dim", at: 0 })) : []),
  ...ACROSS.map((to, n): Spark => ({ to, how, at: 480 - TOUCH + 170 * n })),
];
const waiting = (light: number): Pose => ({ ring: { opacity: 0 }, leaf0: { opacity: 0 }, leaf1: { opacity: 0 }, outerLight: { opacity: light }, innerLight: { opacity: light }, sweep: { opacity: 0 }, glow: { opacity: light }, afloat: { opacity: light } });
const FLOWER = round(110);
const ringOf = (id: string, src: string, lit: string): Part => ({ id: `${id}Flare`, box: FLOWER, parts: [{ id, box: FLOWER, src, parts: [{ id: `${id}Light`, box: FLOWER, src: lit }] }] });
const willow: Widget = {
  slot: "E", names: { en: "Willow", zh: "柳枝", hant: "柳枝" }, plays: ["centre"], heroCentre: true,
  parts: [
    { id: "sweep", at: "centre", box: LIGHT_BOX, src: lightSrc },
    // the lit lotus's light on the water round it
    { id: "glow", at: "centre", box: round(150), src: glowSrc },
    // the whole flower as one part, which only the koi's lap moves; the shade under the heart stands still between its rings
    { id: "bob", at: "centre", box: FLOWER, parts: [ringOf("outer", outerSrc, outerLitSrc), { id: "shadow", box: round(70), src: shadeSrc }, ringOf("inner", innerSrc, innerLitSrc)] },
    { id: "ring", at: "centre", box: round(122), src: ringSrc },
    ...STRANDS.map(([x, src], n): Part => ({ id: `strand${n}`, origin: [x, 0], box: [x - 8, 0, 16, 48], src })),
    { id: "leaf0", box: [6, 24, 12, 12], src: leaf0 }, { id: "leaf1", box: [23, 19, 12, 12], src: leaf1 },
    // the two leaves, where they came down, until the next tap
    { id: "afloat", box: [-3, 44, 48, 24], src: afloatSrc },
  ],
  start: "shut",
  // what the lilies are, or will be once the koi have been round: a lap flips
  // them all, so it tells the willow as it sets out
  states: {
    shut: { pose: waiting(0), on: { tap: { act: "light", to: "lit", sparks: wave("glow") }, sparked: { act: "none", to: "open" } } },
    open: { pose: waiting(0), on: { tap: { act: "pull", to: "shut", sparks: wave("sparked") }, sparked: { act: "none", to: "shut" } } },
    lit: { pose: waiting(1), on: { tap: { act: "douse", to: "shut", sparks: wave("sparked") }, sparked: { act: "dim", to: "shut" } } },
  },
  acts: {
    pull: { ms: 1800, ease: EASE, rows: { ...pulled, afloat: fadeOut(0, 300) }, still: held(0) },
    light: { ms: 1800, ease: EASE, rows: { ...pulled, ...lights }, still: held(1) },
    douse: { ms: 1800, ease: EASE, rows: { ...pulled, ...out }, still: held(0) },
    dim: { ms: 1, rows: out },
    none: { ms: 1, rows: {} },
  },
  cooldown: 1000,
};

// the koi

type Koi = { at: readonly [number, number]; body: string; tail: string; wake: Box; facing: 1 | -1 };
const SIZE = 1.4;
/** Each with the box of the V it draws behind it, whose point is at its tail. */
const RED: Koi = { at: [17, 17], body: redBody, tail: redTail, wake: [-78, -5, 70, 44], facing: 1 };
const BLACK: Koi = { at: [35, 37], body: blackBody, tail: blackTail, wake: [60, 15, 70, 44], facing: -1 };
/** One koi: the part that swims, its wake, the body that sways in it, the tail that beats. */
const koiPart = (id: string, koi: Koi): Part => {
  const box: Box = [koi.at[0] - 30, koi.at[1] - 30, 60, 60];
  return { id, box, origin: koi.at, parts: [
    { id: `${id}Wake`, box: koi.wake, src: koiWakeSrc },
    { id: `${id}Body`, origin: koi.at, box, src: koi.body, parts: [{ id: `${id}Tail`, origin: [koi.at[0] - 10.5 * SIZE * koi.facing, koi.at[1]], box, src: koi.tail }] }] };
};

/** The lap: ms, how far from home and the heading there, on the phone's table. */
const LAP = [
  [0, 0, 0, 18.5], [150, 28.2, 21, 72.8], [300, 32, 57.8, 93], [450, 21.1, 92.7, 127], [600, -7, 116.6, 149.9], [750, -41.2, 130.9, 163.6],
  [900, -77.6, 138.2, 172.5], [1050, -114.6, 141.6, 176.3], [1200, -151.7, 143.4, 178.1], [1350, -188.8, 144.1, 180.6], [1500, -225.9, 142.5, 183.6], [1650, -262.9, 140, 183.8],
  [1800, -300, 138.2, 181.4], [1950, -337.2, 138.6, 177.5], [2100, -374.2, 140.9, 175.9], [2250, -411.3, 143.3, 176.9], [2400, -448.4, 144.2, 181], [2550, -485.5, 142.5, 183.7],
  [2700, -522.5, 139.1, 187], [2850, -559, 132.8, 193.8], [3000, -593.5, 119.4, 210], [3150, -621.7, 95.5, 231.7], [3300, -634, 61.4, 272.1], [3450, -620.5, 27.6, 311.7],
  [3600, -589.6, 7.5, 337], [3750, -554.3, -3.8, 346.2], [3900, -517.8, -10.6, 353], [4050, -480.8, -13.6, 357.2], [4200, -443.7, -14.9, 358.5], [4350, -406.5, -15.9, 358.2],
  [4500, -369.4, -16.9, 359], [4650, -332.3, -17.4, 359.4], [4800, -295.1, -17.7, 359.7], [4950, -258, -17.9, 359.7], [5100, -220.9, -18.1, 359.2], [5250, -183.7, -18.8, 358.8],
  [5400, -146.6, -19.4, 359.7], [5550, -109.5, -18.8, 362.4], [5700, -72.5, -15.7, 367.2], [5850, -35.9, -9.5, 371.9], [6000, 0, 0, 378.5],
] as const;
const REST = LAP[0][3];
const LAP_MS = 6000;
/** The black koi follows this far behind, then circles into place. */
const LAG = 700;
const HOME = [20, 20] as const;
/** The koi's middle on the phone's table when home, from the cross's middle. */
const HOME_FROM_MIDDLE = [313, -70] as const;
/** Half the phone's table between its safe edges, and how far home stands in from the right one. */
const HALF = 375;
const HOME_IN = 62;
/** Where the lap is, from home, on this table. It keeps its distance above and
 *  below the middle, so it runs under the same cards and over the pads, and is
 *  as wide as the table; `x` and `y` are from home on the phone's. The way
 *  out of the corner and back into it bends to wherever home stands. */
function lapAt([ms, x, y]: readonly [ms: number, x: number, y: number, ...rest: number[]], { centre: [cx, cy] }: Place): readonly [number, number] {
  const wide = (HOME[0] - cx + HOME_IN) / HALF;
  const from = ([dx, dy]: readonly [number, number]) => [cx + (HOME_FROM_MIDDLE[0] + dx) * wide - HOME[0], cy + HOME_FROM_MIDDLE[1] + dy - HOME[1]] as const;
  const [px, py] = from([x, y]);
  const [hx, hy] = from([0, 0]);
  // on a narrow table the first pad and the last stand nearer home, so the way out is over sooner and the way back begins later
  const bend = 750 - 500 * Math.max(0, 1 - wide);
  const near = 1 - smooth(ms / (bend + 100)) + smooth((ms - LAP_MS + bend) / bend);
  return [px - hx * near, py - hy * near];
}
const wrap = (deg: number) => ((((deg % 360) + 540) % 360) - 180);
type Lap = readonly (readonly [ms: number, x: number, y: number, deg: number])[];
/** The laps worked out, by the measure of the table each was asked with: one lap asks six times. */
const laps = new WeakMap<Place, Lap>();
/** The lap on this table: ms, from home, and the heading, turned from the phone's as the path is. */
function lapOn(place: Place): Lap {
  const known = laps.get(place);
  if (known) return known;
  const path = LAP.map((row) => lapAt(row, place));
  const way = (a: readonly number[], b: readonly number[]) => (Math.atan2(b[1] - a[1], b[0] - a[0]) * 180) / Math.PI;
  const lap = LAP.map(([ms, , , deg], n): Lap[number] => {
    const [x, y] = path[n];
    if (n === 0 || n === LAP.length - 1) return [ms, x, y, deg];
    const turned = wrap(way(path[n - 1], path[n + 1]) - way(LAP[n - 1].slice(1), LAP[n + 1].slice(1)));
    return [ms, x, y, deg + turned];
  });
  laps.set(place, lap);
  return lap;
}
/** When the red koi is nearest `to`, which is measured from the slot's corner. */
export function passes(to: readonly [number, number], place: Place): number {
  const path = lapOn(place);
  let nearest = Infinity;
  let when = 0;
  for (let n = 1; n < path.length; n++) {
    const [ms0, x0, y0] = path[n - 1];
    const [ms1, x1, y1] = path[n];
    for (let k = 0; k < 1; k += 0.1) {
      const far = Math.hypot(HOME[0] + (x0 + (x1 - x0) * k) - to[0], HOME[1] + (y0 + (y1 - y0) * k) - to[1]);
      if (far < nearest) {
        nearest = far;
        when = ms0 + (ms1 - ms0) * k;
      }
    }
  }
  return when;
}
const swim = (at: Place): Row[] => lapOn(at).map(([ms, x, y, deg]): Row => [ms, move(x, y, deg)]);
const follow = (at: Place): Row[] => [[0, move(0, 0)], ...lapOn(at).map(([ms, x, y, deg]): Row => {
  // off to the side of the first one's path, but at both ends
  const w = Math.min(1, ms / 600, (LAP_MS - ms) / 600);
  return [ms + LAG, move(x - 12 * w, y - 14 * w, deg - 180)];
}), [LAP_MS + LAG + 500, move(0, 0, 360)]];
/** A beat of 150 ms a side between `from` and `to`, growing into the lap and out of it. */
function wag(from: number, to: number, deg: number, grow: number): Row[] {
  const sway = (a: number, k: number) => `rotate(${a.toFixed(1)}deg) ${scale(k)}`;
  const beats = Array.from({ length: Math.floor((to - from) / 150) + 1 }, (_, n): Row => {
    const t = from + 150 * n;
    const k = Math.min(1, (t - from) / 450, (to - t) / 450);
    return [t, sway((n % 2 ? -1 : 1) * deg * Math.min(1, k * 2), 1 + grow * k)];
  });
  return [[0, sway(0, 1)], ...beats, [to + 1, sway(0, 1)]];
}
/** Rings the koi leave: ms, and where from home. */
const WAKE = [[766, -45, 132], [1294, -175, 144], [2427, -455, 144], [2917, -575, 128], [3830, -535, -8], [5043, -235, -18]] as const;
const wake = (ms: number, x: number, y: number) => (at: Place): Row[] => {
  const [wx, wy] = lapAt([ms, x, y], at);
  const there = (k: number) => `translate(${wx.toFixed(1)}px, ${wy.toFixed(1)}px) ${scale(k)}`;
  return [[0, there(0.3), 0], [ms - 1, there(0.3), 0], [ms, there(0.3), 0.7], [ms + 900, there(1.6), 0]];
};
/** The splash they set out with. */
const RING: Row[] = [[0, scale(0.25), 0.95], [700, scale(1.9), 0]];
/** The black koi's wake is the red one's, turned about. */
const FLIP = "scaleX(-1)";
const CALM: Pose = { shimmer: { opacity: 0 }, redWake: { opacity: 0 }, blackWake: { opacity: 0, transform: FLIP } };
const wakeRows = (lag: number): Row[] => [[0, null, 0], [lag + 250, null, 0], [lag + 800, null, 0.95], [lag + LAP_MS - 900, null, 0.95], [lag + LAP_MS - 150, null, 0]];
const NO_WAKE: Pose = Object.fromEntries(WAKE.map((_, n) => [`wake${n}`, { opacity: 0 }]));
const lap: Act = { ms: LAP_MS + LAG + 500, ease: "linear",
  rows: {
    red: swim, black: follow, redBody: wag(0, LAP_MS, 5, 0.3), redTail: wag(0, LAP_MS, -22, 0),
    blackBody: wag(LAG, LAP_MS + LAG, 5, 0.3), blackTail: wag(LAG, LAP_MS + LAG, -22, 0), ring: RING,
    redWake: wakeRows(0), blackWake: wakeRows(LAG),
    // the light drifts the way they go round, and is strongest while they are under the cards
    shimmer: [[0, move(24, -7), 0], [500, move(21, -6), 0.4], [1800, move(7, -1), 0.62], [3400, move(-13, 6), 0.62], [5200, move(-26, 1), 0.5], [6400, move(-19, -5), 0.25], [7200, move(-15, -6), 0]],
    // as they come home the swell they made reaches the lotus, which rocks once and is still
    "E/bob": [[5150, "rotate(0deg) scale(1)"], [5700, "rotate(-4.5deg) scale(1.025)"], [6300, "rotate(2.4deg) scale(0.995)"], [6800, "rotate(-0.9deg) scale(1.004)"], [7200, "rotate(0deg) scale(1)"]],
    ...Object.fromEntries(WAKE.map(([ms, x, y], n) => [`wake${n}`, wake(ms, x, y)])),
  },
  // Reduce Motion: they turn where they are
  still: { ms: 1000, pose: { ...NO_WAKE, ...CALM, red: { transform: move(-14, 10, REST - 30) }, black: { transform: move(12, -8, 25) }, ring: { transform: scale(1.14), opacity: 0.18 } } } };
/** A lap puts out what is lit, then changes each lily as the red koi reaches it. */
const aLap: Step = { act: "lap", to: "home", sparks: [
  { to: "E", at: 0 }, ...LILIES.map(({ id }): Spark => ({ to: id, how: "dim", at: 0 })),
  ...LILIES.map(({ id }): Spark => ({ to: id, at: (middle, place) => Math.max(0, passes(middle, place) - TOUCH) })),
] };
const koi: Widget = {
  slot: "R", names: { en: "Koi", zh: "锦鲤", hant: "錦鯉" },
  parts: [
    { id: "shimmer", at: "centre", box: LIGHT_BOX, src: lightSrc },
    { id: "pool", box: [-20, -12, 92, 78], src: poolSrc },
    ...WAKE.map((_, n): Part => ({ id: `wake${n}`, box: [4, 10, 32, 20], src: wakeSrc })),
    { id: "ring", origin: [26, 27], box: [2, 3, 48, 48], src: ringSrc },
    koiPart("black", BLACK), koiPart("red", RED),
  ],
  start: "home",
  states: { home: {
    pose: { red: { transform: move(0, 0, REST) }, ring: { opacity: 0 }, ...NO_WAKE, ...CALM },
    on: { tap: aLap, won: aLap, trick20: { act: "ripple", to: "home" } },
  } },
  acts: { lap, ripple: { ms: 700, rows: { ring: RING } } },
  cooldown: 800,
};

/** On its Collection tile a koi swims under the lotus as that opens. */
const crossing: NonNullable<BoardArt["passes"]> = { under: true,
  parts: [{ id: "passer", at: "centre", box: round(49), parts: [{ id: "passerTail", box: round(49), src: redTail }, { id: "passerBody", box: round(49), src: redBody }] }],
  rows: { passer: [[0, move(252, -36, 143), 1], [375, move(114, 44, 160), 1], [650, move(3, 62, 186), 1], [925, move(-108, 31, 208), 1], [1249, move(-255, -53, 216), 1], [1250, move(-255, -53, 216), 0]] },
};

const art: BoardArt = {
  passes: crossing,
  floor: net,
  still: [
    // the deep round pool and its three rings
    { at: "centre", box: round(107), src: pondSrc },
    { at: "centre", box: round(107), src: pondRingsSrc },
    { at: "tl", box: [44, 4, 34, 32], src: padSmallSrc },
  ],
  fixtures: LILIES,
  widgets: [koi, willow],
};
export default art;
