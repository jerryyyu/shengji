// Koi Garden: a lotus on a round pond among lily pads. A pull on the willow
// turns the flower once about; the two koi in the corner swim once round the
// middle, under the cards, and come home. Four of the pads have a flower, open
// or closed: the koi change each as they pass it,
// and the willow all four in a wave. What the willow opens lights from
// within, and the lotus with it; what the koi open does not.
// The centre is drawn about the middle of the trick cross, (0, 0).
import { apart, drawn, radial, radialAt, round } from "../drawing";
import { fade, fadeOut, heldAt, move, scale, turn } from "../moves";
import { INNER, LILY_ART, OUTER, SHADE } from "./lotus";
import type { Act, BoardArt, Box, Fixture, FixtureId, Part, Place, Pose, Row, Spark, Step, Widget } from "../types";

/** Art drawn on the 844 x 390 frame, whose cross has its middle at (422, 150). */
const framed = (body: string, x = -422, y = -150) => `<g transform="translate(${x} ${y})">${body}</g>`;

// the pond

const PADS = {
  upperLeft: `<path d="M195.5 80.5L203.2 63.1A19 19 0 1 0 211.3 69.9Z" fill="#083a58"/><path d="M192 76L199.7 58.6A19 19 0 1 0 207.8 65.4Z" fill="#2c7a55"/><path d="M175.7 72.2A17.1 17.1 0 0 1 193.9 59.3A23.8 23.8 0 0 0 175.7 72.2Z" fill="#358159"/><path d="M208.7 79.8A17.1 17.1 0 0 1 190.1 92.7A24.7 24.7 0 0 0 208.7 79.8Z" fill="#1d5a41"/><path d="M192 76L199.8 89.5M192 76L190.6 91.5M192 76L182 87.9M192 76L177 80M192 76L177.4 70.7" stroke="#1d5a41" stroke-width=".8"/>`,
  small: `<path d="M225.5 64.5L224.8 74.5A10 10 0 1 0 219.6 72.6Z" fill="#083a58"/><path d="M222 60L221.3 70A10 10 0 1 0 216.1 68.1Z" fill="#2c7a55"/><path d="M213.4 58A9 9 0 0 1 223 51.2A12.5 12.5 0 0 0 213.4 58Z" fill="#358159"/><path d="M230.8 62A9 9 0 0 1 221 68.8A13 13 0 0 0 230.8 62Z" fill="#1d5a41"/><path d="M222 60L215.7 54.7M222 60L219.9 52.1M222 60L224.8 52.3M222 60L228.7 55.3M222 60L230.2 60" stroke="#1d5a41" stroke-width=".8"/>`,
  upperRight: `<path d="M563.5 76.5L549.8 70.4A15 15 0 1 0 555.1 64.1Z" fill="#083a58"/><path d="M560 72L546.3 65.9A15 15 0 1 0 551.6 59.6Z" fill="#2c7a55"/><path d="M547.1 69A13.5 13.5 0 0 1 561.5 58.8A18.8 18.8 0 0 0 547.1 69Z" fill="#358159"/><path d="M573.2 75A13.5 13.5 0 0 1 558.5 85.2A19.5 19.5 0 0 0 573.2 75Z" fill="#1d5a41"/><path d="M560 72L570.7 65.8M560 72L572.3 73.1M560 72L569.4 79.9M560 72L563.2 83.9M560 72L555.8 83.6" stroke="#1d5a41" stroke-width=".8"/>`,
  lowerLeft: `<path d="M287.5 230.5L303 234.4A16 16 0 1 0 298.6 242Z" fill="#083a58"/><path d="M284 226L299.5 229.9A16 16 0 1 0 295.1 237.5Z" fill="#2c7a55"/><path d="M270.2 222.8A14.4 14.4 0 0 1 285.6 211.9A20 20 0 0 0 270.2 222.8Z" fill="#358159"/><path d="M298.1 229.2A14.4 14.4 0 0 1 282.4 240.1A20.8 20.8 0 0 0 298.1 229.2Z" fill="#1d5a41"/><path d="M284 226L273.9 234.4M284 226L270.9 227.1M284 226L272.6 219.4M284 226L278.5 214.1M284 226L286.3 213.1" stroke="#1d5a41" stroke-width=".8"/>`,
  lowerRight: `<path d="M655.5 236.5L639.3 248.3A20 20 0 1 0 635.5 237.9Z" fill="#083a58"/><path d="M652 232L635.8 243.8A20 20 0 1 0 632 233.4Z" fill="#2c7a55"/><path d="M634.8 228A18 18 0 0 1 654 214.4A25 25 0 0 0 634.8 228Z" fill="#358159"/><path d="M669.6 236A18 18 0 0 1 650 249.6A26 26 0 0 0 669.6 236Z" fill="#1d5a41"/><path d="M652 232L652 215.6M652 232L661.4 218.6M652 232L667.4 226.4M652 232L667.8 236.2M652 232L662.5 244.6" stroke="#1d5a41" stroke-width=".8"/>`,
};
const ripple = (r: number) => `<circle r="${r}" fill="none" stroke="#4998a7" stroke-width="1.2"/>`;
const pond = `${radialAt("deep", [[0.35, "#083a58"], [1, "#0c4a6e"]], [0, 0, 98])}${ripple(102)}${ripple(106)}<circle r="98" fill="url(#deep)"/>${ripple(98)}`;

// lit from within

type Rgb = readonly [number, number, number];
const ROSE: Rgb = [226, 84, 140];
/** How pale the palest petal is lit: a lily's, and the big lotus's, which lies under the cards and stops well short of a card's face. */
const CREAM: Rgb = [255, 240, 208];
const PEACH: Rgb = [255, 208, 186];
const POD: Readonly<Record<string, string>> = { "#6f7030": "#fff0b0", "#78782d": "#fff8d6" };
/** The veins and shadows, which take no light. */
const DARK = ["#552b45", "#083a58", "#0a4466"];
const at = (hex: string, i: number) => parseInt(hex.slice(i, i + 2), 16);
const rgb = (hex: string): Rgb => [at(hex, 1), at(hex, 3), at(hex, 5)];
const bright = ([r, g, b]: Rgb) => 0.2126 * r + 0.7152 * g + 0.0722 * b;
const [DEEPEST, PALEST] = [bright(rgb("#5a2a48")), bright(rgb("#a35f88"))];
/** A flower's own drawing lit: the darker a petal's tone, the rosier, so the light sits inside the petals. */
const relit = (body: string, to: Rgb): string => body.replace(/(fill|stroke)="(#[0-9a-f]{6})"/g, (all, paint: string, hex: string) => {
  if (DARK.includes(hex)) return all;
  const k = Math.min(1, Math.max(0, (bright(rgb(hex)) - DEEPEST) / (PALEST - DEEPEST))) ** 0.85;
  const lit = ROSE.map((v, i) => Math.round(v + (to[i] - v) * k).toString(16).padStart(2, "0")).join("");
  return `${paint}="${POD[hex] ?? `#${lit}`}"`;
});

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
/** One pad of radius `r` about (x, y), measured from the corner or middle it stands by. */
function lily(id: FixtureId, at: Fixture["at"], { x, y, r, pad, art }: { x: number; y: number; r: number; pad: string; art: keyof typeof LILY_ART }): Fixture {
  const middle = [x, y] as const;
  const about = (w: number, h: number): Box => [x - w, y - h, 2 * w, 2 * h];
  const placed = (body: string) => `<g transform="translate(${x} ${y})">${body}</g>`;
  const { at: [fx, fy], shadow, petals } = LILY_ART[art];
  const flower = (body: string) => drawn(about(15, 15), framed(body, x - fx, y - fy));
  const pose = (turned: string, light: number) => ({ rings: { opacity: 0 }, flower: { transform: turned }, light: { opacity: light } });
  const [shade, leaf] = apart(pad, (shape) => shape.includes("#083a58"));
  return {
    id, at, start: "closed",
    hop: { id: `prop-${art}`, foot: [x, y + r], up: 6, shadow: drawn(about(r + 8, r + 8), shade).src },
    parts: [
      { id: "pad", origin: middle, ...drawn(about(r + 8, r + 8), leaf), parts: [{ id: "flower", origin: middle, ...flower(shadow + petals), parts: [{ id: "light", origin: middle, ...flower(relit(petals, CREAM)) }] }] },
      { id: "rings", origin: middle, ...drawn(about(r + 8, r + 6), placed(`<g fill="none" stroke="#4998a7"><ellipse rx="${r + 6}" ry="${r + 2}" stroke-width="1.6"/><ellipse rx="${r - 4}" ry="${r - 7}"/></g>`)) },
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
  lily("fixture-lower-right", "br", { x: -29, y: -30, r: 20, pad: framed(PADS.lowerRight, -681, -262), art: "lowerRight" }),
  // clear of the WINS tag and an upright iPad's plays
  lily("fixture-lower-left", "centre", { x: -128, y: 91, r: 16, pad: framed(PADS.lowerLeft, -412, -135), art: "lowerLeft" }),
  lily("fixture-upper-left", "tl", { x: 29, y: 32, r: 19, pad: framed(PADS.upperLeft, -163, -44), art: "upperLeft" }),
  lily("fixture-upper-right", "centre", { x: 138, y: -78, r: 15, pad: framed(PADS.upperRight), art: "upperRight" }),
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
const STRANDS = [[10, 34], [20, 42], [30, 30]] as const;
const strand = (x: number, long: number) => `<path d="M${x} 0Q${x + 2} ${long / 2} ${x} ${long}" stroke="#2e6f4b" stroke-width="1.2" fill="none"/>${Array.from({ length: Math.floor(long / 6) }, (_, n) =>
  `<ellipse cx="${x + (n % 2 ? 2.4 : -2)}" cy="${5 + n * 6}" rx="1.6" ry="3.4" fill="#6fb388" fill-opacity=".8" transform="rotate(${n % 2 ? 24 : -24} ${x} ${5 + n * 6})"/>`).join("")}`;
const leaf = (x: number, y: number, deg: number) => `<ellipse cx="${x}" cy="${y}" rx="1.8" ry="3.8" fill="#8fd0a0" transform="rotate(${deg} ${x} ${y})"/>`;
const pulled: Act["rows"] = {
  outerFlare: flare(1.13, 520, 1500), outer: spin(18), innerFlare: flare(1.12, 480, 1400), inner: spin(11),
  ring: [[560, scale(1), 0], [620, scale(1), 0.85], [1500, scale(109 / 98), 0]],
  strand0: tug(0), strand1: tug(1), strand2: tug(2),
  leaf0: [[0, move(0, 0), 0], [220, move(0, 0), 0], [280, move(0, 0), 1], [1050, move(-6, 24, 150), 0.9], [1250, move(-7, 28, 180), 0]],
  leaf1: [[0, move(0, 0), 0], [400, move(0, 0), 0], [460, move(0, 0), 1], [1250, move(5, 26, -160), 0.9], [1450, move(6, 30, -190), 0]],
};
/** A fade's own soft start and end, in an act whose moves are thrown and slow. */
const softly = (from: number, to: number): Row[] => Array.from({ length: 9 }, (_, n): Row => [from + ((to - from) * n) / 8, null, smooth(n / 8)]);
const lights = { outerLight: softly(420, 1150), innerLight: softly(640, 1400) };
const out = { outerLight: fadeOut(0, OUT_MS), innerLight: fadeOut(0, OUT_MS) };
const turned = heldAt(pulled, 560, 1000);
const held = (light: number): NonNullable<Act["still"]> => ({ ...turned, pose: { ...turned.pose, outerLight: { opacity: light }, innerLight: { opacity: light } } });
/** The willow's wave over the lilies, each changed as `how` says; one that closes them puts their light out first. */
const wave = (how: "sparked" | "glow"): Spark[] => [
  ...(how === "sparked" ? ACROSS.map((to): Spark => ({ to, how: "dim", at: 0 })) : []),
  ...ACROSS.map((to, n): Spark => ({ to, how, at: 480 - TOUCH + 170 * n })),
];
const waiting = (light: number): Pose => ({ ring: { opacity: 0 }, leaf0: { opacity: 0 }, leaf1: { opacity: 0 }, outerLight: { opacity: light }, innerLight: { opacity: light } });
const FLOWER = round(110);
const ringOf = (id: string, body: string): Part => ({ id: `${id}Flare`, at: "centre", box: FLOWER, parts: [{ id, ...drawn(FLOWER, framed(body)), parts: [{ id: `${id}Light`, ...drawn(FLOWER, framed(relit(body, PEACH))) }] }] });
const willow: Widget = {
  slot: "E", names: { en: "Willow", zh: "柳枝", hant: "柳枝" }, plays: ["centre"],
  parts: [
    ringOf("outer", OUTER),
    // the shade under the heart stands still between them
    { id: "shadow", at: "centre", ...drawn(round(66), framed(SHADE)) },
    ringOf("inner", INNER),
    { id: "ring", at: "centre", ...drawn(round(100), `<circle r="98" fill="none" stroke="#4998a7" stroke-width="1.8"/>`) },
    ...STRANDS.map(([x, long], n): Part => ({ id: `strand${n}`, origin: [x, 0], ...drawn([x - 8, 0, 16, 48], strand(x, long)) })),
    { id: "leaf0", ...drawn([6, 24, 12, 12], leaf(12, 30, -20)) }, { id: "leaf1", ...drawn([23, 19, 12, 12], leaf(29, 25, 25)) },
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
    pull: { ms: 1800, ease: EASE, rows: pulled, still: held(0) },
    light: { ms: 1800, ease: EASE, rows: { ...pulled, ...lights }, still: held(1) },
    douse: { ms: 1800, ease: EASE, rows: { ...pulled, ...out }, still: held(0) },
    dim: { ms: 1, rows: out },
    none: { ms: 1, rows: {} },
  },
  cooldown: 1000,
};

// the koi

const BODY = "M-10.5 0Q-6.5 -6 1.5 -5Q7.5 -4 10.5 0Q7.5 4 1.5 5Q-6.5 6 -10.5 0Z";
const SIZE = 1.4;
type Facing = 1 | -1;
type Koi = { at: readonly [number, number]; facing: Facing; mark: string; shade: string; tail: string };
const RED: Koi = { at: [17, 17], facing: 1, mark: "#e2474a", shade: "#a82a30", tail: "#f6f1e6" };
const BLACK: Koi = { at: [35, 37], facing: -1, mark: "#23252e", shade: "#0e1016", tail: "#2b2d36" };
const posed = ({ at: [x, y], facing }: Koi, body: string) => `<g transform="translate(${x} ${y}) scale(${SIZE * facing} ${SIZE})">${body}</g>`;
const fish = (koi: Koi) => posed(koi, `<path d="${BODY}" transform="translate(${2.2 * koi.facing} 3.2)" fill="#02182a" fill-opacity=".4"/><path d="M3 -4.2l-3.6 -4.6l5.8 2.4ZM3 4.2l-3.6 4.6l5.8 -2.4Z" fill="#f6f1e6" fill-opacity=".72"/><path d="${BODY}" fill="#f6f1e6"/>`
  + `<path d="M-10.5 0Q-6.5 6 1.5 5Q7.5 4 10.5 0Q3 2.4 -10.5 0Z" fill="#b5ad9c" fill-opacity=".62"/><path d="M-6 -2.6Q-1.5 -5.2 2 -3.2Q0 1.2 -4.6 0.2Z" fill="${koi.mark}"/><path d="M-4.6 0.2Q0 1.2 2 -3.2Q1.2 0.2 -1.4 1Z" fill="${koi.shade}"/>`
  + `<ellipse cx="7" rx="2.7" ry="3" fill="${koi.mark}"/><path d="M5 1.6a2.7 3 0 0 0 4.6 -0.6a3.6 3.2 0 0 1 -4.6 0.6Z" fill="${koi.shade}"/><path d="M-3.4 2.2q1.3 1.2 2.6 0M-0.2 2.6q1.3 1.2 2.6 0M-6.4 1.6q1.1 1 2.2 0" fill="none" stroke="#3a3428" stroke-opacity=".3" stroke-width=".5"/>`
  + `<path d="M-7.4 -1Q0 -3.6 8.4 -0.8" fill="none" stroke="#fff" stroke-opacity=".62" stroke-linecap="round"/><circle cx="8.3" cy="-2" r=".7" fill="#16181e"/><circle cx="8.3" cy="2" r=".7" fill="#16181e"/>`);
const tail = (koi: Koi) => posed(koi, `<path d="M-10.5 0L-17.6 -5.6Q-15 0 -17.6 5.6Z" transform="translate(${2.2 * koi.facing} 3.2)" fill="#02182a" fill-opacity=".4"/><path d="M-10.5 0L-17.6 -5.6Q-15 0 -17.6 5.6Z" fill="${koi.tail}"/><path d="M-10.5 0L-17.6 5.6Q-15.4 2 -15.2 0Z" fill-opacity=".16"/>`
  + `<path d="M-11.5 0L-16.6 -3.6M-11.5 0L-16 0M-11.5 0L-16.6 3.6" stroke="#3a3428" stroke-opacity=".28" stroke-width=".5"/>`);
/** One koi: the part that swims, the body that sways in it, the tail that beats. */
const koiPart = (id: string, koi: Koi): Part => {
  const box: Box = [koi.at[0] - 30, koi.at[1] - 30, 60, 60];
  return { id, box, origin: koi.at, parts: [
    { id: `${id}Body`, origin: koi.at, ...drawn(box, fish(koi)), parts: [{ id: `${id}Tail`, origin: [koi.at[0] - 10.5 * SIZE * koi.facing, koi.at[1]], ...drawn(box, tail(koi)) }] }] };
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
const RING: Row[] = [[0, scale(0.3), 0.6], [700, scale(1.5), 0]];
const NO_WAKE: Pose = Object.fromEntries(WAKE.map((_, n) => [`wake${n}`, { opacity: 0 }]));
const lap: Act = { ms: LAP_MS + LAG + 500, ease: "linear",
  rows: {
    red: swim, black: follow, redBody: wag(0, LAP_MS, 5, 0.3), redTail: wag(0, LAP_MS, -22, 0),
    blackBody: wag(LAG, LAP_MS + LAG, 5, 0.3), blackTail: wag(LAG, LAP_MS + LAG, -22, 0), ring: RING,
    ...Object.fromEntries(WAKE.map(([ms, x, y], n) => [`wake${n}`, wake(ms, x, y)])),
  },
  // Reduce Motion: they turn where they are
  still: { ms: 1000, pose: { ...NO_WAKE, red: { transform: move(-14, 10, REST - 30) }, black: { transform: move(12, -8, 25) }, ring: { transform: scale(1.14), opacity: 0.18 } } } };
/** A lap puts out what is lit, then changes each lily as the red koi reaches it. */
const aLap: Step = { act: "lap", to: "home", sparks: [
  { to: "E", at: 0 }, ...LILIES.map(({ id }): Spark => ({ to: id, how: "dim", at: 0 })),
  ...LILIES.map(({ id }): Spark => ({ to: id, at: (middle, place) => Math.max(0, passes(middle, place) - TOUCH) })),
] };
const koi: Widget = {
  slot: "R", names: { en: "Koi", zh: "锦鲤", hant: "錦鯉" },
  parts: [
    { id: "pool", ...drawn([-20, -12, 92, 78], `${radial("pool", [[0, "#0b302c", 0.55], [0.7, "#0b302c", 0.4], [1, "#0b302c", 0]])}<ellipse cx="26" cy="27" rx="46" ry="39" fill="url(#pool)"/>`) },
    ...WAKE.map((_, n): Part => ({ id: `wake${n}`, ...drawn([4, 10, 32, 20], `<g fill="none" stroke="#e9efe6"><ellipse cx="20" cy="20" rx="13" ry="8" stroke-opacity=".8" stroke-width="1.2"/><ellipse cx="20" cy="20" rx="7" ry="4.2" stroke-opacity=".5"/></g>`) })),
    { id: "ring", origin: [26, 27], ...drawn([8, 14, 36, 26], `<path d="M12 27A14 9 0 0 1 40 27M15 33A12 6 0 0 0 30 36" stroke="#e9efe6" stroke-opacity=".75" fill="none" stroke-linecap="round"/>`) },
    koiPart("black", BLACK), koiPart("red", RED),
  ],
  start: "home",
  states: { home: {
    pose: { red: { transform: move(0, 0, REST) }, ring: { opacity: 0 }, ...NO_WAKE },
    on: { tap: aLap, won: aLap, trick20: { act: "ripple", to: "home" } },
  } },
  acts: { lap, ripple: { ms: 700, rows: { ring: RING } } },
  cooldown: 800,
};

const art: BoardArt = {
  still: [
    { at: "centre", ...drawn(round(107), pond) },
    { at: "tl", ...drawn([44, 4, 34, 32], framed(PADS.small, -163, -44)) },
  ],
  fixtures: LILIES,
  widgets: [koi, willow],
};
export default art;
