// Ink-wash Mountains: a landscape in ink on pale paper. The brush leaves its
// inkstone, the painting is washed away and spreads again from three drops let
// fall on the summit; the seal is pressed on the paper, one of four prints.
// The centre is drawn about the middle of the trick cross, (0, 0).
import { drawn, radial, round } from "../drawing";
import { fade } from "../moves";
import { SLOTS, WINDOWS, WINDOW_BOX } from "../slots";
import { brushAt, dish, seal, stone } from "./inkwash/pieces";
import type { Act, BoardArt, Box, Part, Pose, Row, Rows, Still, Widget, WidgetState, WindowId } from "../types";
import bank from "./inkwash/bank.webp";
import boat from "./inkwash/boat.webp";
import detail0 from "./inkwash/detail0.webp";
import far0 from "./inkwash/far0.webp";
import far1 from "./inkwash/far1.webp";
import fibre from "./inkwash/fibre.webp";
import ghost from "./inkwash/ghost.webp";
import main0 from "./inkwash/main0.webp";
import main1 from "./inkwash/main1.webp";
import main2 from "./inkwash/main2.webp";
import main3 from "./inkwash/main3.webp";
import main4 from "./inkwash/main4.webp";
import mid0 from "./inkwash/mid0.webp";
import mid1 from "./inkwash/mid1.webp";
import mid2 from "./inkwash/mid2.webp";
import pavilion from "./inkwash/pavilion.webp";
import pine from "./inkwash/pine.webp";
import print0 from "./inkwash/print0.webp";
import print1 from "./inkwash/print1.webp";
import print2 from "./inkwash/print2.webp";
import print3 from "./inkwash/print3.webp";
import sun from "./inkwash/sun.webp";
import "./inkwash.css";

const INK = "#1d1e22";
const HALF = WINDOW_BOX / 2;
const WINDOW: Box = [-HALF, -HALF, WINDOW_BOX, WINDOW_BOX];

// the painting: each range in bands, by when ink spreading from the summit
// reaches them. Laid over one another they are the range as it was painted.

interface Band { id: string; src: string; box: Box; /** Ms into the act at which the ink comes and has come. */ wet: readonly [number, number] }
const BANDS: readonly Band[] = [
  { id: "far0", src: far0, box: [-290, -98, 482, 124], wet: [1080, 1330] },
  { id: "far1", src: far1, box: [-312, -80, 624, 108], wet: [1170, 1530] },
  { id: "mid0", src: mid0, box: [-260, -66, 442, 112], wet: [1980, 2160] },
  { id: "mid1", src: mid1, box: [-310, -52, 528, 106], wet: [2040, 2240] },
  { id: "mid2", src: mid2, box: [-312, -38, 622, 96], wet: [2100, 2370] },
  { id: "main0", src: main0, box: [-210, -108, 342, 128], wet: [2840, 3180] },
  { id: "main1", src: main1, box: [-286, -40, 478, 90], wet: [3040, 3310] },
  { id: "main2", src: main2, box: [-306, -28, 550, 92], wet: [3160, 3410] },
  { id: "main3", src: main3, box: [-312, -26, 596, 96], wet: [3240, 3520] },
  { id: "main4", src: main4, box: [-314, -14, 626, 84], wet: [3340, 3740] },
  { id: "detail0", src: detail0, box: [-256, -36, 464, 56], wet: [3990, 4150] },
];
/** The four small things, and when each is inked again: the sun last. */
const THINGS = [
  { id: "pine", at: "window-tr", src: pine, wet: 4000 }, { id: "pavilion", at: "window-br", src: pavilion, wet: 4230 },
  { id: "boat", at: "window-bl", src: boat, wet: 4460 }, { id: "sun", at: "window-tl", src: sun, wet: 4720 },
] as const satisfies readonly { id: string; at: WindowId; src: string; wet: number }[];

/** Washed away, the farthest from the summit first, then wet again. */
const washed = (n: number, of: number): Row[] => { const from = 60 + (240 * (of - n)) / of; return [[from, null, 1], [from + 380, null, 0]]; };
const painted = Object.fromEntries(BANDS.map(({ id, wet: [from, to] }, n): [string, Row[]] => [id, [...washed(n, BANDS.length), ...fade(from, to - from)]]));
const inkedAgain = Object.fromEntries(THINGS.map(({ id, wet }): [string, Row[]] => [`${id}Ink`, [
  [80, "scale(1)", 1], [500, "scale(1)", 0], [wet, "scale(0.86)", 0, "ease-out"], [wet + 320, "scale(1.05)", 0.85], [wet + 620, "scale(1)", 1]]]));

// the brush

/** Its tip on the inkstone, in the slot's px, and over the summit, from the middle of the table; then its lean and its
 *  size. It is held upright there, as a brush is, in the gap a phone's header leaves beside the top seat's name. */
const REST = { x: 19, y: 31, lean: -40, size: 0.82 };
const OVER = { x: -64, y: -120, lean: -100, size: 1.05 };
/** Where its drops land, from the same middle, and when. */
const SUMMIT = [-64, -104] as const;
const DROPS = [{ at: 980, size: 0.8, shade: 0.25, off: [-3, 6] }, { at: 1840, size: 1, shade: 0.4, off: [4, 5] }, { at: 2720, size: 1.35, shade: 0.7, off: [0, 3] }] as const;
const held = (x: number, y: number, lean: number, size: number): string =>
  `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) rotate(${lean.toFixed(1)}deg) scale(${size.toFixed(3)})`;
const AT_REST = held(0, 0, REST.lean, REST.size);
/** Up off the stone and over in an arc; a dip as it lets each drop go; then back, tip down in the ink. */
const brushed: Rows = ({ centre: [cx, cy], window }) => {
  // the slot's px to one of the painting's: more than one where a crowded header has the slot drawn smaller
  const k = (window("window-br")[0] - window("window-bl")[0]) / (WINDOWS["window-br"][0] - WINDOWS["window-bl"][0]);
  const [x, y] = [cx + OVER.x * k - REST.x, cy + OVER.y * k - REST.y];
  const over = (up = 0, tip = 0): string => held(x, y - up * k, OVER.lean + tip, OVER.size);
  return [
    [0, AT_REST, null, "ease-out"], [140, held(3, -12, REST.lean - 10, REST.size), null, "cubic-bezier(0.55, 0, 0.3, 1)"], [680, over()],
    ...DROPS.flatMap(({ at }): Row[] => [[at - 270, over()], [at - 150, over(-2.6, 3.5)], [at - 40, over(1.5)], [at + 60, over()]]),
    [3000, over(), null, "cubic-bezier(0.6, 0, 0.35, 1)"], [3660, held(3, -10, REST.lean - 8, REST.size + 0.04), null, "ease-out"], [3860, AT_REST],
  ];
};
/** One drop, three times over: it swells at the tip, lets go and lands. */
const FALL = 11;
const falling: Row[] = DROPS.flatMap(({ at, size }): Row[] => {
  const drop = (y: number, wide: number, tall: number) => `translateY(${y}px) scale(${(size * wide).toFixed(2)}, ${(size * tall).toFixed(2)})`;
  return [[at - 300, drop(0, 0.05, 0.05), 0], [at - 299, drop(0, 0.05, 0.05), 1, "ease-out"], [at - 150, drop(0, 1, 1), 1, "ease-in"], [at, drop(FALL, 1.25, 1.5), 1], [at + 30, drop(FALL, 1.25, 1.5), 0]];
});
/** What each leaves on the paper, which its ink then runs out of. */
const blots = DROPS.map(({ size, shade, off: [dx, dy] }, n): Part => {
  const r = 7.5 * size;
  const at: Box = [SUMMIT[0] + dx - r, SUMMIT[1] + dy - r, 2 * r, 2 * r];
  return { id: `blot${n}`, at: "centre", box: at, src: drawn(round(r), `${radial("b", [[0, INK, shade], [0.55, INK, shade * 0.7], [0.8, INK, shade * 0.85], [1, INK, 0]])}<circle r="${r}" fill="url(#b)"/>`).src };
});
const soaking = Object.fromEntries(DROPS.map(({ at }, n): [string, Row[]] => [`blot${n}`, [
  [at - 1, "scale(0.33)", 0], [at, "scale(0.33)", 1, "ease-out"], [at + 420, "scale(1)", 0.4], [at + 560, "scale(1)", 0]]]));

const TIP: Box = [SUMMIT[0] - 3, SUMMIT[1] - FALL - 6, 6, 9];
const DRY: Pose = { ghost: { opacity: 0 }, drop: { opacity: 0 }, blot0: { opacity: 0 }, blot1: { opacity: 0 }, blot2: { opacity: 0 }, brush: { transform: AT_REST } };
const brush: Widget = {
  slot: "R", spot: { ...SLOTS.R, spark: [5, 13] }, names: { en: "Brush", zh: "毛笔", hant: "毛筆" }, plays: ["centre"], heroCentre: true, heroFrom: 1535,
  parts: [
    // what a wash leaves of the old painting
    { id: "ghost", at: "centre", box: [-320, -128, 640, 232], src: ghost },
    ...BANDS.map(({ id, box, src }): Part => ({ id, at: "centre", box, src })),
    ...blots,
    { id: "drop", at: "centre", origin: [SUMMIT[0], SUMMIT[1] - FALL], box: TIP, src: drawn([-3, -6, 6, 9], `<path d="M0-6Q2.8-1.6 2.8.4A2.8 2.8 0 0 1-2.8.4Q-2.8-1.6 0-6Z" fill="#101013"/>`).src },
    ...THINGS.map(({ id, at, src }): Part => ({ id, at, box: WINDOW, origin: [0, 17], parts: [{ id: `${id}Ink`, box: WINDOW, origin: [0, 17], src }] })),
    { id: "stone", ...stone },
    { id: "brush", origin: [REST.x, REST.y], ...brushAt(REST.x, REST.y) },
  ],
  start: "painted",
  states: { painted: { pose: DRY, on: { tap: { act: "paint", to: "painted" } } } },
  acts: { paint: { ms: 5400, ease: "linear", rows: {
    ...painted, ...inkedAgain, ...soaking, brush: brushed, drop: falling, ghost: [...fade(80, 420), [2720, null, 1], [4220, null, 0]],
  }, still: { ms: 900, pose: { ...DRY, brush: { transform: held(3, -12, REST.lean - 10, REST.size) } } } } },
  // not lean: that hides each part by its visibility, which the main thread must then step every frame
  cooldown: 0,
};

// the seal

const PRINTS = [print0, print1, print2, print3];
/** No two are pressed quite square. */
const LEAN = [-4, 3, -2, 5];
const MARK: Box = [6, 62, 28, 28];
const printed = (n: number): Pose => ({ ripple: { opacity: 0 }, ...Object.fromEntries(PRINTS.map((_, k) => [`print${k}`, { transform: `rotate(${LEAN[k]}deg)`, opacity: k === n ? 1 : 0 }])) });
/** The table takes the knock: each thing hops, the nearest first. */
const jolt = (from: number): Row[] => [[from, "translateY(0px)", null, "ease-out"], [from + 190, "translateY(-4.5px)", null, "ease-in"], [from + 380, "translateY(0px)"]];
const LANDS = 430;
/** Lifted, pressed and rocked, lifted away. */
const pressed: Row[] = [
  [0, held(0, 0, 0, 1), null, "ease-in"], [170, held(-2, -6, -8, 1.05)], [LANDS, held(0, 55, 0, 0.92)], [520, held(0, 55, -4, 0.92)], [620, held(0, 55, 3.5, 0.92)],
  [720, held(0, 55, 0, 0.92)], [1010, held(1, -3, 3, 1.03), null, "ease-out"], [1160, held(0, 0, 0, 1)]];
const press = (n: number): Act => {
  const next = (n + 1) % PRINTS.length;
  return { ms: 1300, rows: {
    [`print${n}`]: [[100, null, 1], [400, null, 0]], [`print${next}`]: [[LANDS - 1, null, 0], [LANDS, null, 1]], seal: pressed,
    ripple: [[LANDS - 1, "scale(0.9)", 0], [LANDS, "scale(0.9)", 0.5, "ease-out"], [1050, "scale(2.4)", 0]],
    "R/pine": jolt(470), "R/pavilion": jolt(560), "R/sun": jolt(620), "R/boat": jolt(690),
  }, still: { ms: 500, pose: { ...printed(next), seal: { transform: held(0, 55, 0, 0.92) } } } };
};
const pressing = PRINTS.map((_, n): [string, WidgetState] => {
  const step = { act: `press${n}`, to: `print${(n + 1) % PRINTS.length}` };
  return [`print${n}`, { pose: printed(n), on: { tap: step, won: step } }];
});
const stamp: Widget = {
  slot: "E", spot: { ...SLOTS.E, spark: [39, 13] }, names: { en: "Seal", zh: "印章", hant: "印章" },
  parts: [
    ...PRINTS.map((src, n): Part => ({ id: `print${n}`, box: MARK, src })),
    { id: "ripple", ...drawn([5, 61, 30, 30], `<rect x="6" y="62" width="28" height="28" rx="6" fill="none" stroke="${INK}" stroke-width="1.5"/>`) },
    { id: "dish", ...dish },
    { id: "seal", origin: [20, 30], ...seal },
  ],
  start: "print0", states: Object.fromEntries(pressing), acts: Object.fromEntries(PRINTS.map((_, n) => [`press${n}`, press(n)])),
  cooldown: 0,
};

/** The damp each small thing leaves where it was painted, which stays as it hops. */
const damp = ([x, y, rx, ry]: readonly [number, number, number, number], colour = INK): string =>
  drawn(WINDOW, `${radial("d", [[0, colour, 0.1], [0.6, colour, 0.06], [1, colour, 0]])}<ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" fill="url(#d)"/>`).src;
const TRACES: Readonly<Record<WindowId, string>> = {
  "window-tl": damp([4, -4, 11, 11], "#c9421a"), "window-tr": damp([0, 2, 18, 17]), "window-bl": damp([0, 8, 19, 11]), "window-br": damp([0, 3, 17, 18]) };

/** On its Collection tile the brush crosses, and the ink comes after it. */
const passes: NonNullable<BoardArt["passes"]> = {
  parts: [{ id: "passer", at: "centre", origin: [0, 0], ...brushAt(0, 0) }],
  rows: { passer: [[0, held(-190, 26, -66, 1.5), 0], [105, held(-150, 14, -68, 1.5), 1], [370, held(-50, -4, -72, 1.5), 1], [680, held(88, 26, -64, 1.5), 1], [945, held(190, 6, -68, 1.5), 1], [1050, held(243, 0, -70, 1.5), 0]] },
};

const art: BoardArt = {
  passes,
  // the near bank in ink along the foot, where the hand lies, over the paper's fibres
  ground: `url(${bank}) 38% 100% / auto 32.8% repeat-x, url(${fibre}) 0 0 / 256px 256px`,
  // the four are the brush's to paint, so only what they leave is still
  still: THINGS.map(({ at }): Still => ({ at, ...drawn(WINDOW, ""), hop: { id: at, foot: [0, 17], up: 6, shadow: TRACES[at] } })),
  widgets: [brush, stamp],
};
export default art;
