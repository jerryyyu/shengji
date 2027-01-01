// Winter Pines: a snow globe laid in a wreath, four pines about it and a
// snowman. A shake turns the whole globe and its snow, which falls and lies a
// level deeper; the fifth throws it out over the table. The garland's lights run
// round the wreath, then up the pines; frost creeps over the glass behind them
// and the crystal on it takes the light.
// The centre is drawn about the middle of the trick cross, (0, 0).
import { drawn, radial, round } from "../drawing";
import { fade, fadeOut, move, scale, turn } from "../moves";
import { WINDOW_BOX } from "../slots";
import { snowfall } from "./snow/live";
import { EMPTIES, LYING, SHAKE_MS, TURN, seeded, smearAt, turnedAt, turnsOf, wayOf } from "./snow/turn";
import type { Act, BoardArt, Box, Part, Pose, Row, Still, Widget, WidgetState, WindowId } from "../types";
import bankSrc from "./winter/bank.webp";
import capsSrc from "./winter/dcaps.webp";
import capsBlurSrc from "./winter/dcblur.webp";
import crystalSrc from "./winter/crystal.webp";
import discSrc from "./winter/disc.webp";
import discBlurSrc from "./winter/dblur.webp";
import driftsSrc from "./winter/drifts.webp";
import frost1 from "./winter/frost1.webp";
import frost2 from "./winter/frost2.webp";
import frost3 from "./winter/frost3.webp";
import garlandSrc from "./winter/garland.webp";
import garlandTopSrc from "./winter/garland_top.webp";
import glassSrc from "./winter/glassarc.webp";
import glintsSrc from "./winter/glints.webp";
import globeSrc from "./winter/globe.webp";
import grainSrc from "./winter/grain.webp";
import litArms from "./winter/cr_arms.webp";
import litCore from "./winter/cr_core.webp";
import pile1 from "./winter/pile1.webp";
import pile2 from "./winter/pile2.webp";
import pile3 from "./winter/pile3.webp";
import pile4 from "./winter/pile4.webp";
import snowmanSrc from "./winter/snowman.webp";
import snowmanFootSrc from "./winter/snowman_foot.webp";
import snowmanFreshSrc from "./winter/snowman_fresh.webp";
import wireSrc from "./winter/wire.webp";
import pineTl from "./winter/pine_tl.webp";
import pineTr from "./winter/pine_tr.webp";
import pineBl from "./winter/pine_bl.webp";
import footTl from "./winter/foot_tl.webp";
import footTr from "./winter/foot_tr.webp";
import footBl from "./winter/foot_bl.webp";
import freshTl from "./winter/fresh_tl.webp";
import freshTr from "./winter/fresh_tr.webp";
import freshBl from "./winter/fresh_bl.webp";
import upTl from "./winter/up_tl.webp";
import upTr from "./winter/up_tr.webp";
import upBr from "./winter/up_br.webp";
import upBl from "./winter/up_bl.webp";
import bulb0 from "./winter/bulb0.webp";
import bulb1 from "./winter/bulb1.webp";
import bulb2 from "./winter/bulb2.webp";
import bulb3 from "./winter/bulb3.webp";
import bulb4 from "./winter/bulb4.webp";
import bulb5 from "./winter/bulb5.webp";
import bulb6 from "./winter/bulb6.webp";
import bulb7 from "./winter/bulb7.webp";
import bulb8 from "./winter/bulb8.webp";
import bulb9 from "./winter/bulb9.webp";
import bulb10 from "./winter/bulb10.webp";
import bulb11 from "./winter/bulb11.webp";
import hung0 from "./winter/hung0.webp";
import hung1 from "./winter/hung1.webp";
import hung2 from "./winter/hung2.webp";
import hung3 from "./winter/hung3.webp";
import hung4 from "./winter/hung4.webp";

const WINDOWS = ["window-tl", "window-tr", "window-br", "window-bl"] as const satisfies readonly WindowId[];

// the pines and the snowman: each a picture of what hops, one of what stays (its shadow and the snow it stands in), one of
// the snow a shake lays on it and one of its lights. The lower right pine is the upper left one.

interface Pine { pine: string; foot: string; fresh: string; up: string }
const PINES: Readonly<Record<WindowId, Pine>> = {
  "window-tl": { pine: pineTl, foot: footTl, fresh: freshTl, up: upTl },
  "window-tr": { pine: pineTr, foot: footTr, fresh: freshTr, up: upTr },
  "window-br": { pine: pineTl, foot: footTl, fresh: freshTl, up: upBr },
  "window-bl": { pine: pineBl, foot: footBl, fresh: freshBl, up: upBl },
};
const HALF = WINDOW_BOX / 2;
const WINDOW: Box = [-HALF, -HALF, WINDOW_BOX, WINDOW_BOX];
/** On an upright iPad it stands higher, clear of the left seat's card (boards.css). */
const MAN: Box = [-228, -106, 40, 50];

// the globe

const BALL: Box = [-112, -112, 224, 224];
const picture = (id: string, src: string, box: Box = BALL): Part => ({ id, box, src });
const GLINT = `<g fill="none" stroke="#fff" stroke-linecap="round"><path d="M-58.6 -20.2A62 62 0 0 1 -31 -53.7" stroke-opacity=".85" stroke-width="2.6"/><path d="M-50.8 -23.7A56 56 0 0 1 -39.6 -39.6" stroke-opacity=".5" stroke-width="1.2"/></g>`;
/** What the fifth shake throws out: short arcs, as off a turning thing. */
function gust(seed: number): string {
  const rnd = seeded(seed);
  const arcs = Array.from({ length: 120 }, () => {
    const a = rnd() * 2 * Math.PI;
    const r = 62 + 82 * Math.pow(rnd(), 0.8);
    const wide = (0.9 + 2.6 * Math.pow(rnd(), 2)).toFixed(1);
    const b = a + ((0.18 + 0.2 * rnd()) * 14) / r;
    const at = (t: number) => `${(r * Math.cos(t)).toFixed(1)} ${(r * Math.sin(t)).toFixed(1)}`;
    return `<path d="M${at(a)}A${r.toFixed(0)} ${r.toFixed(0)} 0 0 1 ${at(b)}" stroke-width="${wide}" stroke-opacity="${(0.3 + 0.4 * rnd()).toFixed(1)}"/>`;
  });
  return `${radial("mist", [[0.3, "#e9f0fa", 0], [0.62, "#e9f0fa", 0.2], [1, "#e9f0fa", 0]])}<circle r="150" fill="url(#mist)"/><g fill="none" stroke="#f1f6fd" stroke-linecap="round">${arcs.join("")}</g>`;
}
const PILES = [pile1, pile2, pile3, pile4];
const inGlobe = round(71);

/** The turn as rows, every 20 ms: no one ease draws it. */
const EVERY = 20;
const times = Array.from({ length: TURN.settle / EVERY + 1 }, (_, n) => n * EVERY);
const LYING_ON = ["caps", "capsBlur", "onSnowman", ...WINDOWS.map((at) => `fresh-${at}`)];
const [OUT, SOFT] = ["cubic-bezier(0.16, 0.84, 0.3, 1)", "cubic-bezier(0.4, 0, 0.5, 1)"];
const turns = (level: number): Row[] => times.map((ms) => [ms, turn(Number((wayOf(level) * turnedAt(ms, turnsOf(level))).toFixed(2)))]);
/** Two gusts cross the felt, still turning. */
function gusts(level: number): Act["rows"] {
  if (level !== EMPTIES) return {};
  const at = (deg: number, k: number) => `${turn(deg)} ${scale(k)}`;
  return Object.fromEntries([0, 1].map((n): [string, Row[]] => {
    const from = 380 + 420 * n;
    return [`gust${n}`, [[from, at(0, 0.6), 0, OUT], [from + 240, at(40, 0.86), 0.95 - 0.2 * n, "cubic-bezier(0.1, 0.6, 0.3, 1)"], [from + 1700, at(150, 2.7), 0.42], [from + 2350, at(175, 3.3), 0]]];
  }));
}
function shake(level: number): Act {
  const [was, next] = [LYING[level], LYING[(level + 1) % LYING.length]];
  const lies = (from: number, to: number): Row[] => [[from, null, was], [to, null, next]];
  const empties = level === EMPTIES;
  const smear = times.map((ms) => smearAt(ms, turnsOf(level)));
  const sharp = times.map((ms, n): Row => [ms, null, Number((1 - 0.85 * smear[n]).toFixed(3))]);
  return { ms: SHAKE_MS, ease: "linear", rows: {
    ball: turns(level), "E/bulbs": turns(level),
    // the crystal and the frost lie on the glass and turn with the lights: sharp at speed they would strobe, so they fade as the sharp picture does
    sharp, "E/ice": sharp, smear: times.map((ms, n): Row => [ms, null, Number(smear[n].toFixed(3))]),
    // thrown off the wreath as it turns, later off the pines; else it settles heavier
    ...Object.fromEntries(LYING_ON.map((id) => { const onWreath = id.startsWith("caps"); return [id, empties ? lies(onWreath ? 330 : 1300, onWreath ? 1250 : 3000) : lies(1750, 3300)]; })),
    ...gusts(level),
    // a reflection: it stays where the light is and flickers as the glass goes round
    glint: [[0, turn(-6), 0, OUT], [240, turn(0), 0.6, SOFT], [520, turn(4), 0.28, SOFT], [820, turn(-2), 0.5, SOFT], [1150, turn(2), 0.24, SOFT], [1700, turn(0), 0]],
    prop: [[0, turn(0)], [110, turn(-13)], [280, turn(12)], [450, turn(-10)], [620, turn(8)], [780, turn(-4)], [920, turn(0)]],
    // the still picture waits for the snow to lie
    ...(empties ? {} : { [`pile${level + 1}`]: [[0, null, 0], [SHAKE_MS, null, 0]] satisfies Row[] }),
  } };
}
const star: Act = { ms: 700, ease: "linear", rows: { star: [[0, move(0, 0), 0], [80, move(0, 0), 1], [520, move(98, 32), 1], [640, move(98, 32), 0]] }, still: { ms: 800, pose: {} } };
const lying = (level: number): Pose => ({
  ...Object.fromEntries(LYING_ON.map((id) => [id, { opacity: LYING[level] }])), ...Object.fromEntries(PILES.map((_, n) => [`pile${n + 1}`, { opacity: n + 1 === level ? 1 : 0 }])),
  smear: { opacity: 0 }, gust0: { opacity: 0 }, gust1: { opacity: 0 }, glint: { opacity: 0 }, star: { opacity: 0 },
});
const levels = LYING.map((_, n): [string, WidgetState] => [`level${n}`, { pose: lying(n), on: { tap: { act: `shake${n}`, to: `level${(n + 1) % LYING.length}` }, trick20: { act: `star${n}`, to: `level${n}` } } }]);
const starred = (level: number): Act => ({ ...star, still: { ms: 800, pose: { ...lying(level), star: { transform: move(50, 16), opacity: 1 } } } });
const globe: Widget = {
  slot: "R", names: { en: "Snow globe", zh: "水晶球", hant: "水晶球" }, plays: ["centre"],
  parts: [
    ...WINDOWS.map((at): Part => ({ id: `fresh-${at}`, at, box: WINDOW, src: PINES[at].fresh })),
    { id: "snowmanTop", at: "centre", on: "prop-snowman", box: MAN, origin: [-208, -64], parts: [{ id: "onSnowman", box: MAN, src: snowmanFreshSrc }] },
    { id: "ball", at: "centre", box: BALL, parts: [
      { id: "sharp", box: BALL, parts: [picture("disc", discSrc), picture("caps", capsSrc)] },
      { id: "smear", box: BALL, parts: [picture("discBlur", discBlurSrc), picture("capsBlur", capsBlurSrc)] },
    ] },
    { id: "glass", at: "centre", box: inGlobe, src: glassSrc },
    { id: "felt", at: "centre", box: [0, 0, 0, 0] },
    ...[0, 1].map((n): Part => ({ id: `gust${n}`, at: "centre", ...drawn(round(150), gust(71 + n)) })),
    { id: "snow", at: "centre", box: inGlobe },
    ...PILES.map((src, n): Part => ({ ...picture(`pile${n + 1}`, src, inGlobe), at: "centre" })),
    { id: "glint", at: "centre", ...drawn(inGlobe, GLINT) },
    { id: "star", at: "centre", ...drawn([-76, -48, 24, 14], `<path d="M-74 -45L-58 -40" stroke="#7f8da1" stroke-width="1.6" stroke-linecap="round"/><circle cx="-58" cy="-40" r="2.2" fill="#fff"/>`) },
    { id: "shadow", ...drawn([8, 45, 38, 10], `<ellipse cx="27" cy="50" rx="17" ry="2.6" fill-opacity=".34"/>`) },
    { id: "prop", origin: [26, 48], box: [4, 0, 44, 54], src: globeSrc },
  ],
  start: "level0", states: Object.fromEntries(levels),
  acts: Object.fromEntries(LYING.flatMap((_, n) => [[`shake${n}`, shake(n)], [`star${n}`, starred(n)]])),
  lean: true, live: snowfall({ globe: "snow", felt: "felt" }), cooldown: 0, keepsTap: true,
};

// the lights

const about = ([x, y]: readonly number[], r: number): Box => [x - r, y - r, 2 * r, 2 * r];
/** The wreath's twelve, clockwise from the top, as they light: from the right. Each picture is its bulb lit from within and its colour on the needles about it. */
const WREATH = Array.from({ length: 12 }, (_, n) => { const a = (n * Math.PI) / 6; return [Number((84 * Math.sin(a)).toFixed(1)), Number((-84 * Math.cos(a)).toFixed(1))]; });
const BULBS = [bulb0, bulb1, bulb2, bulb3, bulb4, bulb5, bulb6, bulb7, bulb8, bulb9, bulb10, bulb11];
const ORDER = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 0, 1];
const HUNG = [[5, 13.8], [12.5, 18.8], [20, 20.6], [27.5, 18.8], [35, 13.8]] as const;
const HUNGS = [hung0, hung1, hung2, hung3, hung4];
/** What the lights bring to the glass, in the order it comes: frost from the rim in, then the crystal's arms and its core. */
const ICE = ["frost1", "frost2", "frost3", "litArms", "litCore"];
const IDS = [...HUNG.map((_, n) => `hung${n}`), ...WREATH.map((_, n) => `bulb${n}`), ...WINDOWS.map((at) => `up-${at}`), ...ICE];
const sway: Row[] = [[0, "translateY(0px)"], [100, "translateY(3px)"], [200, "translateY(0px)"]];
const each = (all: readonly unknown[], rows: (n: number) => [string, Row[]]) => Object.fromEntries(all.map((_, n) => rows(n)));
const CREEP = "cubic-bezier(0.2, 0.7, 0.3, 1)";
/** How bright the lit arms rest: they pass close under the edges of the top play and yours, which keep their edge. */
const ARMS = 0.6;
/** And the two further reaches of the frost, which lie beside those plays. The pictures are painted lower there too, all but the
 *  band between the plays; `readable` in e2e/boards.mjs holds the bar. */
const [FROST2, FROST3] = [0.85, 0.7];
const light: Act = { ms: 1700, rows: { wire: sway,
  ...each(HUNG, (n) => [`hung${n}`, fade(150 + 90 * n, 120)]), ...each(ORDER, (n) => [`bulb${ORDER[n]}`, fade(700 + 70 * n, 130)]),
  // the pines light behind whatever comes next
  ...each(WINDOWS, (n) => [`up-${WINDOWS[n]}`, fade(1650 + 260 * n, 160)]),
  // and the glass: the frost, then the crystal, its core as the last pine lights. They only fade, and are over 1200 ms after the act
  frost1: [[900, null, 0], [1500, null, 1, CREEP]], frost2: [[1350, null, 0], [2050, null, FROST2, CREEP]], frost3: [[1800, null, 0], [2550, null, FROST3, CREEP]],
  litArms: [[2250, null, 0], [2750, null, ARMS, CREEP]], litCore: [[2600, null, 0], [2900, null, 1, "ease-out"]] } };
const douse: Act = { ms: 1400, rows: { wire: sway,
  ...each(HUNG, (n) => [`hung${n}`, fadeOut(950 + 70 * (4 - n), 120)]), ...each(ORDER, (n) => [`bulb${ORDER[n]}`, fadeOut(250 + 50 * n, 120)]), ...each(WINDOWS, (n) => [`up-${WINDOWS[n]}`, fadeOut(60 * n, 120)]),
  litCore: fadeOut(0, 220), litArms: [[60, null, ARMS], [380, null, 0]], frost3: [[160, null, FROST3], [540, null, 0]], frost2: [[320, null, FROST2], [700, null, 0]], frost1: fadeOut(480, 420) } };
const lights: Widget = {
  slot: "E", names: { en: "Lights", zh: "彩灯", hant: "彩燈" }, heroCentre: true,
  parts: [
    // they turn with the globe; under them, on the glass, the crystal and what the lights bring to it
    { id: "bulbs", at: "centre", box: BALL, parts: [
      { id: "ice", box: inGlobe, parts: [picture("crystal", crystalSrc, inGlobe), picture("frost1", frost1, inGlobe), picture("frost2", frost2, inGlobe), picture("frost3", frost3, inGlobe),
        picture("litArms", litArms, inGlobe), picture("litCore", litCore, inGlobe)] },
      ...WREATH.map((at, n): Part => ({ id: `bulb${n}`, box: about(at, 15), src: BULBS[n] })),
    ] },
    ...WINDOWS.map((at): Part => ({ id: `up-${at}`, at, box: WINDOW, src: PINES[at].up })),
    { id: "garland", box: [-110, 0, 190, 16], src: garlandSrc },
    { id: "wire", box: [-4, 0, 48, 28], src: wireSrc, parts: HUNG.map((at, n): Part => ({ id: `hung${n}`, box: about(at, 10), src: HUNGS[n] })) },
  ],
  start: "dark",
  states: {
    dark: { pose: Object.fromEntries(IDS.map((id) => [id, { opacity: 0 }])), on: { tap: { act: "light", to: "lit" }, won: { act: "light", to: "lit" } } },
    lit: { pose: { litArms: { opacity: ARMS }, frost2: { opacity: FROST2 }, frost3: { opacity: FROST3 } }, on: { tap: { act: "douse", to: "dark" }, deal: { act: "douse", to: "dark" } } },
  },
  acts: { light, douse },
  cooldown: 300,
};

/** On its Collection tile a little snow comes down as the lights catch. */
const FLAKES = [-152, -101, -46, 12, 70, 117, 157, -126].map((x, n) => ({ id: `flake${n}`, x, lands: (n % 3 - 1) * 16, from: 35 * n }));
const passes: NonNullable<BoardArt["passes"]> = {
  parts: FLAKES.map(({ id, x }): Part => ({ id, at: "centre", ...drawn([x - 4, -118, 8, 8], `<circle cx="${x}" cy="-114" r="3.9" fill="#fff"/>`) })),
  rows: Object.fromEntries(FLAKES.map(({ id, lands, from }): [string, Row[]] => [id, [[from, move(0, 0), 0, "linear"], [from + 150, move(lands * 0.15, 32), 0.95, "linear"], [from + 800, move(lands * 0.8, 170), 0.9, "linear"], [from + 1000, move(lands, 213), 0]]])),
};

const art: BoardArt = {
  passes,
  // crystals that catch the moon (157 px, sharing no factor with the grain's 64, so no pattern shows), the grain, and the
  // drifts stretched over the whole mat. Sizes are px on every table.
  ground: `url("${glintsSrc}") 0 0 / 157px 157px, url("${grainSrc}") 0 0 / 64px 64px, url("${driftsSrc}") 50% 50% / 100% 100% no-repeat`,
  still: [
    // the wreath's shadow on the snow and the lip of snow about it; the globe turns over them
    { at: "centre", box: [-112, -106, 224, 218], src: bankSrc },
    { at: "centre", box: MAN, src: snowmanSrc, hop: { id: "prop-snowman", foot: [-208, -64], up: 6, shadow: snowmanFootSrc, over: "R/snowmanTop" } },
    ...WINDOWS.map((at): Still => ({ at, box: WINDOW, src: PINES[at].pine, hop: { id: at, foot: [0, 21], up: 5, shadow: PINES[at].foot } })),
    { at: "top", box: [-128, 0, 78, 16], src: garlandTopSrc },
  ],
  // the wreath's lights lie over the globe
  widgets: [globe, lights],
};
export default art;
