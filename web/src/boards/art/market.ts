// Night Market: a bowl of noodles on an octagonal plate, under a cup of
// bubble tea to shake and a string of bulbs that switches the sign on: the
// neon runs round, sixteen lamps light, the plate warms, the steam rises, then
// the four dishes glow. It has rained: the neon and the dishes lie in four
// puddles round the plate, and a cup set down sends a ripple through each.
// The centre is drawn about the middle of the trick cross, (0, 0).
import { downward, drawn, radial, round } from "../drawing";
import { down, fade, fadeOut, heldAt, scale, turn } from "../moves";
import { LIT_IDS, goDark, lightUp, litProps, windowProp } from "./lit";
import type { Act, BoardArt, Box, Part, Pose, Row, Still, Widget, WidgetState } from "../types";
import bulbsSrc from "./market/bulbs.webp";
import cornerBl from "./market/corner_bl.webp";
import cornerBr from "./market/corner_br.webp";
import cornerTl from "./market/corner_tl.webp";
import cornerTr from "./market/corner_tr.webp";
import sweatSrc from "./market/cupwet.webp";
import grainSrc from "./market/grain.webp";
import lampSrc from "./market/lamp.webp";
import neonSrc from "./market/neon.webp";
import puffSrc from "./market/puff.webp";
import reflBl from "./market/refl_bl.webp";
import reflBr from "./market/refl_br.webp";
import reflTl from "./market/refl_tl.webp";
import reflTr from "./market/refl_tr.webp";
import ringSrc from "./market/ring.webp";
import steamL from "./market/steamL.webp";
import steamM from "./market/steamM.webp";
import steamR from "./market/steamR.webp";
import traySrc from "./market/tray.webp";
import warmSrc from "./market/warm.webp";
import wash0 from "./market/wash0.webp";
import wash1 from "./market/wash1.webp";
import wash2 from "./market/wash2.webp";
import wash3 from "./market/wash3.webp";
import wetB from "./market/wet_b.webp";
import wetC from "./market/wet_c.webp";
import wetL from "./market/wet_l.webp";
import wetR from "./market/wet_r.webp";

const at = (id: string, src: string, box: Box): Part => ({ id, at: "centre", box, src });

// the centre

/** The sixteen lamps round the plate, clockwise from the upper right. */
const LAMPS = Array.from({ length: 16 }, (_, i) => (Math.PI * (i + 2)) / 8)
  .map((a) => [Number((79 * Math.sin(a)).toFixed(1)), Number((-79 * Math.cos(a)).toFixed(1))] as const);

const BOWL = `<g transform="translate(-422 -146)"><ellipse cx="425" cy="199" rx="45" ry="5.5" fill="#0e2630"/><path d="M404 193h36v5.5q0 1.5 -1.5 1.5h-33q-1.5 0 -1.5 -1.5Z" fill="#2d5561"/><path d="M364 150Q367 187 403 194H441Q477 187 480 150Z" fill="#44717e"/><path d="M480 150Q477 187 441 194H424Q462 186 468 150Z" fill="#2d5561"/><path d="M480 150Q478 178 462 188Q474 176 475 150Z" fill="#17343f"/><path d="M369 154Q372 178 392 188Q380 174 378 155Z" fill="#577a84"/><path d="M367 164Q422 180 477 164" fill="none" stroke="#17343f" stroke-width="2.4"/><path d="M370 170Q422 185 474 170" fill="none" stroke="#17343f" stroke-width="1"/><ellipse cx="422" cy="150" rx="58" ry="9" fill="#2d5561"/><ellipse cx="422" cy="151.2" rx="52" ry="7" fill="#80551f"/><path d="M376 152Q398 158 430 157.6Q400 155 384 150Z" fill="#996a2a"/><path d="M446 156Q464 154 472 150Q468 156 452 157.6Z" fill="#5c3c16"/><path d="M378 151Q382 132 422 131Q462 132 466 151Q446 156 422 156Q398 156 378 151Z" fill="#8c7035"/><path d="M436 134Q462 136 466 151Q452 155 436 155.6Q452 146 436 134Z" fill="#6a5326"/><path d="M386 143q9 -6 18 0t18 0t18 0t14 0" fill="none" stroke="#8a7039" stroke-width="1.6" stroke-linecap="round"/><path d="M386 148q9 6 18 0t18 0t18 0t14 0" fill="none" stroke="#6a5326" stroke-width="1.6" stroke-linecap="round"/><path d="M386 153q9 -6 18 0t18 0t18 0t14 0" fill="none" stroke="#8a7039" stroke-width="1.6" stroke-linecap="round"/><g transform="rotate(-14 402 141)"><ellipse cx="403" cy="143" rx="11.5" ry="8.4" fill="#6a5326"/><ellipse cx="402" cy="141" rx="11.5" ry="8.4" fill="#6e7673"/><path d="M392 138a11.5 8.4 0 0 1 14 -5a12 9 0 0 0 -12 8Z" fill="#707572"/><ellipse cx="403" cy="141.4" rx="5.6" ry="4.6" fill="#8f5a14"/><ellipse cx="401.6" cy="140" rx="2.6" ry="1.8" fill="#a16918"/></g><ellipse cx="436" cy="139" rx="3" ry="1.5" transform="rotate(20 436 139)" fill="#3f7440"/><ellipse cx="444" cy="143" rx="3" ry="1.5" transform="rotate(-30 444 143)" fill="#3f7440"/><ellipse cx="451" cy="139" rx="3" ry="1.5" transform="rotate(50 451 139)" fill="#4c8148"/><ellipse cx="441" cy="135" rx="3" ry="1.5" transform="rotate(-10 441 135)" fill="#4c8148"/><ellipse cx="456" cy="145" rx="3" ry="1.5" transform="rotate(10 456 145)" fill="#3f7440"/><path d="M448 148L500 107M455 150L506 113" stroke="#521f1e" stroke-width="3.2" stroke-linecap="round"/><path d="M448 148L500 107M455 150L506 113" stroke="#782e2a" stroke-width="2" stroke-linecap="round"/><path d="M449 146.4L499.4 105.8M456 148.4L505.4 111.8" stroke="#a2423a" stroke-width=".8" stroke-linecap="round"/><path d="M364 150A58 9 0 0 0 480 150" fill="none" stroke="#577a84" stroke-width="1.6"/></g>`;
/** Each wisp of steam off it: its picture, where that lies, the point it rises from, and how it shows unlit and lit. */
const STEAM: readonly { src: string; box: Box; from: readonly [number, number]; dark: number; lit: number }[] = [
  { src: steamL, box: [-80, -94, 64, 78], from: [-26, -16], dark: 0.17, lit: 0.62 },
  { src: steamM, box: [-20, -88, 40, 72], from: [0, -16], dark: 0.2, lit: 0.7 },
  { src: steamR, box: [16, -90, 60, 74], from: [24, -16], dark: 0.17, lit: 0.6 },
];

// round it

/** The puddles as they lie on the street, at rest. */
const WET: readonly Still[] = [
  { at: "centre", box: [-152, -34, 56, 94], src: wetL }, { at: "centre", box: [93, -32, 58, 73], src: wetR },
  { at: "centre", box: [-70, 102, 196, 47], src: wetB }, { at: "centre", box: [180, -97, 86, 45], src: wetC },
];
/** The pitch marks: worn paint. */
const MARKS: readonly Still[] = [
  { at: "tl", box: [0, 0, 40, 40], src: cornerTl }, { at: "tr", box: [-40, 0, 40, 40], src: cornerTr },
  { at: "bl", box: [0, -40, 40, 40], src: cornerBl, opacity: 0.6 }, { at: "br", box: [-40, -40, 40, 40], src: cornerBr, opacity: 0.6 },
];
const SHADE = "#0e2630";
const isShade = (shape: string) => shape.includes(SHADE);
const bun = (x: number, y: number) => `<g transform="translate(${x} ${y})"><circle cx="1.2" cy="1.6" r="8" fill="#594a2a"/><circle r="8" fill="#6e7673"/><path d="M-6.6 1a7 7 0 0 1 8 -7.6a8 8 0 0 0 -5 8.6Z" fill="#6f7572"/><path d="M6.8 -2a8 8 0 0 1 -9 9.6a8.4 8.4 0 0 0 7 -6Z" fill="#5d6665"/><path d="M-2 -1q2 -2 4 0M0 -3v3" fill="none" stroke="#5d6665" stroke-width=".9" stroke-linecap="round"/></g>`;
const buns = `<ellipse cx="3" cy="4" rx="24" ry="23" fill="${SHADE}"/><circle r="23" fill="#594a2a"/><circle r="23" fill="none" stroke="#7c683c" stroke-width="4"/><path d="M-21 -4A21.5 21.5 0 0 1 4 -21" fill="none" stroke="#857344" stroke-width="2" stroke-linecap="round"/>${bun(4.8, -8.2)}${bun(4.8, 8.2)}${bun(-9.5, 0)}`;
const chilli = `<ellipse cx="3" cy="4" rx="18" ry="17" fill="#0e2630"/><circle cx="0" cy="0" r="17" fill="#44717e"/><circle cx="0" cy="0" r="12.5" fill="#7e2a1e"/><path d="M-15.6 -3A16 16 0 0 1 2 -15.8" fill="none" stroke="#577a84" stroke-width="2" stroke-linecap="round"/><path d="M15 6A16 16 0 0 1 -4 15.6" fill="none" stroke="#17343f" stroke-width="2" stroke-linecap="round"/><path d="M-8 -2a9 9 0 0 1 9 -8a11 11 0 0 0 -6 9Z" fill="#a84020"/><circle cx="3" cy="3" r="1" fill="#8a7039"/><circle cx="-3" cy="5" r="1" fill="#8a7039"/><circle cx="6" cy="-2" r="1" fill="#8a7039"/><circle cx="0" cy="8" r="1" fill="#8a7039"/><path d="M6 5L25 21" stroke="#17343f" stroke-width="5.4" stroke-linecap="round"/><path d="M6 5L25 21" stroke="#577a84" stroke-width="3.2" stroke-linecap="round"/>`;
const skewered = (x: number, y: number) => `<rect x="${x}" y="${y}" width="8.6" height="7.2" rx="2" fill="#782e2a"/><rect x="${x}" y="${y}" width="8.6" height="2.6" rx="1.3" fill="#a2423a"/><rect x="${x}" y="${y + 5}" width="8.6" height="2.2" rx="1.1" fill="#521f1e"/>`;
const skewer = (y: number) => `<path d="M-26 ${y}H30" stroke="#857344" stroke-width="1.4" stroke-linecap="round"/>${[-18, -7, 4, 15].map((x) => skewered(x, y - 3.6)).join("")}`;
const skewers = `<g transform="rotate(-10)"><rect x="-23" y="-10" width="50" height="26" rx="6" fill="${SHADE}"/><rect x="-25" y="-13" width="50" height="26" rx="6" fill="#44717e"/><rect x="-22" y="-10" width="44" height="20" rx="4" fill="#2d5561"/><path d="M-23 -2v-5q0 -4 4 -4h22" fill="none" stroke="#577a84" stroke-width="1.6" stroke-linecap="round"/>${skewer(-4.4)}${skewer(4.6)}</g>`;
const tea = `<ellipse cx="3" cy="4" rx="20" ry="19" fill="#0e2630"/><circle cx="0" cy="0" r="19" fill="#2d5561"/><circle cx="0" cy="0" r="19" fill="none" stroke="#44717e" stroke-width="2.4"/><circle cx="1.4" cy="2" r="12.4" fill="#17343f"/><circle cx="0" cy="0" r="12" fill="#577a84"/><circle cx="0" cy="0" r="9.4" fill="#666d2e"/><path d="M-7 -1a8 8 0 0 1 8 -7a10 10 0 0 0 -5 8Z" fill="#727934"/><path d="M-17.4 -4A18 18 0 0 1 3 -17.6" fill="none" stroke="#577a84" stroke-width="1.6" stroke-linecap="round"/>`;

const WISPS = `<path d="M-5 -9q-3 -4 0 -8q2.4 -3 0 -6q4 3 1.6 7q-2.4 4 -1.6 7ZM4 -10q-2.4 -3 0 -6q2.4 -2.4 0 -5q3 2.4 1.6 5.6q-1.6 3 -1.6 5.4Z" fill="#fff3dc" fill-opacity=".42"/>`;
/** The four lit from within: the buns steaming hot, the sauce, the tea, the meat like embers. */
const lit = litProps({
  "window-tl": { body: buns, over: WISPS, light: radial("bun", [[0, "#fffdf0"], [0.5, "#ffe9bc"], [1, "#f0c080"]]),
    colours: { "#6e7673": "url(#bun)", "#6f7572": "#fff8e4", "#5d6665": "#e9b874", "#594a2a": "#8a6a34", "#7c683c": "#b89050", "#857344": "#c8a058" } },
  "window-tr": { body: chilli, light: radial("sauce", [[0, "#ffc878"], [0.45, "#f4602c"], [1, "#b8341c"]]),
    colours: { "#7e2a1e": "url(#sauce)", "#a84020": "#ff9450", "#8a7039": "#fff0b0" } },
  "window-br": { body: tea, over: WISPS, light: radial("brew", [[0, "#fff8b8"], [0.45, "#e6d24c"], [1, "#9ea02c"]]),
    colours: { "#666d2e": "url(#brew)", "#727934": "#f6ea80" } },
  "window-bl": { body: skewers, light: radial("ember", [[0, "#ffe08a"], [0.5, "#ff7c2c"], [1, "#c2361c"]]),
    colours: { "#782e2a": "url(#ember)", "#a2423a": "#ffb060", "#521f1e": "#a8281a", "#857344": "#d8b060" } },
}, isShade);

// the bubble tea

/** The cup: its rim and foot, half as wide each, the tea's surface, and a pearl. */
const CUP = { x: 26, rim: 12, foot: 47, halfRim: 14.5, halfFoot: 10.5, tea: 19.5, pearl: 3 };
type Spots = readonly (readonly [number, number])[];
/** The three ways the pearls settle; each shake ends on the next. */
const PILES: readonly [Spots, Spots, Spots] = [
  [[19.6, 43.2], [26, 43.4], [32.4, 43.2], [22.8, 37.9], [29.2, 37.9], [19.6, 32.7], [26, 32.5], [32.4, 32.9]],
  [[26, 37.5], [19.6, 43.2], [23, 31.6], [32.4, 43.2], [29.2, 31.8], [26, 43.4], [19.9, 37.3], [32.1, 37.3]],
  [[32.4, 32.9], [22.8, 37.9], [19.6, 43.2], [26, 32.5], [26, 43.4], [29.3, 27.3], [29.2, 37.9], [32.4, 43.2]],
];
const HOME = PILES[0];
const halfAt = (y: number) => CUP.halfFoot + ((CUP.halfRim - CUP.halfFoot) * (CUP.foot - y)) / (CUP.foot - CUP.rim);
/** Pearl `i`, moved from home to (x, y), kept inside the glass. */
const shift = (x: number, y: number) => `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
const pearlAt = (i: number, x: number, y: number) => {
  const room = halfAt(y) - CUP.pearl - 1.2;
  return shift(Math.max(CUP.x - room, Math.min(CUP.x + room, x)) - HOME[i][0], Math.min(y, CUP.foot - CUP.pearl - 0.8) - HOME[i][1]);
};
const settled = (pile: Spots, i: number) => shift(pile[i][0] - HOME[i][0], pile[i][1] - HOME[i][1]);
/** The same numbers every time: a shake is drawn once, not rolled. */
const scatter = (seed: number) => { let s = seed; return () => ((s = (s * 1664525 + 1013904223) % 4294967296) / 4294967296); };
const tilted = (deg: number) => `translate(${(deg / 5).toFixed(1)}px, 0px) rotate(${deg}deg)`;
const lean = (deg: number) => `skewY(${deg.toFixed(1)}deg)`;
/** The cup's swings and how far the pearls still fly at each; the surface leans the other way. */
const SWINGS = [[130, -12, 1], [330, 11, 0.9], [530, -9, 0.72], [730, 7, 0.5], [930, -4, 0.3]] as const;

// the ripples

/** The puddles' middles and half sizes, nearest the cup first, and how far each is from it. */
const POOLS = [[224, -72, 34, 14], [123, 5, 20, 35], [18, 126, 78, 13], [-122, 11, 21, 39]]
  .map(([x, y, rx, ry]) => ({ box: [x - 1.25 * rx, y - 1.25 * ry, 2.5 * rx, 2.5 * ry] satisfies Box, far: Math.hypot(x - 319, y + 54) }));
/** Two rings to a puddle, and a set for each of the three shakes: a shake can begin while the last one's are still spreading. */
const RINGS = PILES.map((_, set) => POOLS.flatMap(({ box, far }, n) => [0, 1].map((late) => ({ id: `ring${set}-${n}-${late}`, box, late, from: Math.round(1235 + 0.78 * far) + 230 * late }))));
const CALM: Pose = Object.fromEntries(RINGS.flat().map(({ id }) => [id, { opacity: 0 }]));
/** Set down, the cup sends them out: they play on past the shake, and are gone before anything can start them again. */
const ripples = (set: number): Act["rows"] => Object.fromEntries(RINGS[set].map(({ id, late, from }): [string, Row[]] =>
  [id, [[from, scale(0.12), 0], [from + 110, scale(0.28), late ? 0.28 : 0.5, "ease-out"], [from + 780, scale(1), 0]]]));
/** An act held still, on calm water. */
const heldCalm = (rows: Act["rows"], ms: number, length: number): NonNullable<Act["still"]> => { const { pose } = heldAt(rows, ms, length); return { ms: length, pose: { ...CALM, ...pose } }; };

function shake(n: number): Act {
  const next = PILES[(n + 1) % 3];
  const roll = scatter(977 * (n + 1));
  const pearls = HOME.map((_, i): [string, Row[]] => {
    const lag = 40 + Math.round(110 * roll());
    const flight = SWINGS.map(([at, deg, left]): Row => {
      const y = CUP.foot - CUP.pearl - 1 - (2 + 19 * roll()) * left;
      return [at + lag, pearlAt(i, CUP.x + (deg < 0 ? -1 : 1) * (2 + 9 * roll()), y)];
    });
    return [`pearl${i}`, [[0, settled(PILES[n], i)], ...flight,
      [1090 + lag, shift(next[i][0] - HOME[i][0], next[i][1] - 2.6 - HOME[i][1])], [1220 + lag, settled(next, i)]]];
  });
  const rows: Act["rows"] = {
    cup: [[0, tilted(0)], ...SWINGS.map(([at, deg]): Row => [at, tilted(deg)]), [1100, tilted(1.5)], [1250, tilted(0)]],
    surface: [[0, lean(0)], ...SWINGS.map(([at, deg]): Row => [at + 50, lean(-1.3 * deg)]), [1150, lean(-2.5)], [1300, lean(0)]],
    ...Object.fromEntries(pearls),
  };
  return { ms: 1400, rows: { ...rows, ...ripples(n) }, still: heldCalm(rows, 370, 1000) };
}

/** A small jig for a big trick; the pearls lie as they lay. */
function jig(n: number): Act {
  const roll = scatter(31 * (n + 1));
  const pearls = PILES[n].map(([x, y], i): [string, Row[]] => {
    const lag = Math.round(70 * roll());
    const home = settled(PILES[n], i);
    return [`pearl${i}`, [[0, home], [120 + lag, pearlAt(i, x - 2, y - 2 - 5 * roll())], [290 + lag, pearlAt(i, x + 1.5, y - 1 - 2 * roll())], [470, home]]];
  });
  const rows: Act["rows"] = {
    cup: [[0, tilted(0)], [110, tilted(-6)], [260, tilted(5)], [450, tilted(0)]],
    surface: [[0, lean(0)], [150, lean(7)], [300, lean(-5)], [500, lean(0)]],
    ...Object.fromEntries(pearls),
  };
  return { ms: 520, rows, still: heldCalm(rows, 150, 800) };
}

const { x: MID, rim, foot, halfRim, halfFoot, tea: LEVEL } = CUP;
const WALL = `M${MID - halfRim} ${rim}L${MID - halfFoot} ${foot - 2}Q${MID - halfFoot} ${foot} ${MID - halfFoot + 2} ${foot}H${MID + halfFoot - 2}Q${MID + halfFoot} ${foot} ${MID + halfFoot} ${foot - 2}L${MID + halfRim} ${rim}`;
const wide = halfAt(LEVEL);
const [LEFT, RIGHT] = [MID - wide + 1.7, MID + wide - 1.7].map((v) => v.toFixed(1));
const BRIM = `M${LEFT} ${LEVEL - 1}Q${MID} ${LEVEL + 2.4} ${RIGHT} ${LEVEL - 1}`;
const CUP_BOX: Box = [6, -10, 40, 62];
const glass = `<path d="${WALL}Z" fill="#fff" fill-opacity=".14"/><path d="M30.5 -5L25 40" stroke="#e2474a" stroke-width="3.4" stroke-linecap="round"/>${downward("tea", [[0, "#f6d6ae"], [1, "#e2ac78"]])}`
  + `<path d="M${(MID - wide + 1).toFixed(1)} ${LEVEL + 3}L${MID - halfFoot + 1} ${foot - 2}Q${MID - halfFoot + 1} ${foot - 1} ${MID - halfFoot + 2.5} ${foot - 1}H${MID + halfFoot - 2.5}Q${MID + halfFoot - 1} ${foot - 1} ${MID + halfFoot - 1} ${foot - 2}L${(MID + wide - 1).toFixed(1)} ${LEVEL + 3}Z" fill="url(#tea)" fill-opacity=".93"/>`;
const surface = `<path d="${BRIM}V${LEVEL + 8}H${LEFT}Z" fill="#f6d6ae" fill-opacity=".93"/><path d="${BRIM}" fill="none" stroke="#fff6e6" stroke-width="2.2" stroke-linecap="round"/>`;
const front = `<path d="${WALL}" fill="none" stroke="#fff" stroke-opacity=".6"/><path d="M${MID - halfRim + 2.6} ${rim + 4}L${MID - halfFoot + 2.4} ${foot - 7}" stroke="#fff" stroke-opacity=".45" stroke-width="1.4" stroke-linecap="round"/>`
  + `<path d="M${MID - halfRim - 1} ${rim}A${halfRim + 1} 8.5 0 0 1 ${MID + halfRim + 1} ${rim}Z" fill="#fff" fill-opacity=".2" stroke="#fff" stroke-opacity=".6"/><rect x="${MID - halfRim - 1.5}" y="${rim - 1.2}" width="${2 * halfRim + 3}" height="2.6" rx="1.3" fill="#fffaf0" fill-opacity=".85"/>`
  + `<path d="M30.5 -5L29.2 5.2" stroke="#e2474a" stroke-width="3.4" stroke-linecap="round"/><path d="M29.9 -4.4L28.8 4.6" stroke="#ff9a8a"/>`;

const pile = (n: number): WidgetState => ({
  pose: { ...CALM, ...Object.fromEntries(HOME.map((_, i) => [`pearl${i}`, { transform: settled(PILES[n], i) }])) },
  on: { tap: { act: `shake${n}`, to: `pile${(n + 1) % 3}` }, trick20: { act: `jig${n}`, to: `pile${n}` } },
});
const bubbleTea: Widget = {
  slot: "R", names: { en: "Bubble tea", zh: "珍珠奶茶", hant: "珍珠奶茶" },
  parts: [
    ...RINGS.flat().map(({ id, box }) => at(id, ringSrc, box)),
    { id: "shadow", ...drawn([10, 46, 32, 7], `<ellipse cx="26" cy="49.5" rx="15" ry="2.4" fill-opacity=".3"/>`) },
    { id: "cup", origin: [MID, foot], ...drawn(CUP_BOX, glass), parts: [
      { id: "surface", origin: [MID, LEVEL + 1], ...drawn(CUP_BOX, surface) },
      ...HOME.map(([x, y], i): Part => ({ id: `pearl${i}`, ...drawn([x - 4, y - 4, 8, 8], `<circle cx="${x}" cy="${y}" r="${CUP.pearl}" fill="#3b2130"/><circle cx="${x - 1}" cy="${y - 1}" r=".9" fill="#9a7a8a"/>`) })),
      { id: "sweat", box: CUP_BOX, src: sweatSrc },
      { id: "front", ...drawn(CUP_BOX, front) },
    ] },
  ],
  start: "pile0",
  states: { pile0: pile(0), pile1: pile(1), pile2: pile(2) },
  acts: { shake0: shake(0), shake1: shake(1), shake2: shake(2), jig0: jig(0), jig1: jig(1), jig2: jig(2) },
  cooldown: 300,
};

// the lights

const BULBS = [[10, 22, 10.4], [20, 31, 13.5], [30, 18, 10.4]] as const;
const wire = `<path d="M0 1Q20 26 40 1" stroke="#3a3038" stroke-width="1.2" fill="none"/>${BULBS.map(([x, y, hung]) =>
  `<path d="M${x} ${hung}V${y - 5}" stroke="#3a3038"/><rect x="${x - 2}" y="${y - 6.5}" width="4" height="3" rx="1" fill="#2a2228"/><circle cx="${x}" cy="${y}" r="4" fill="#7a6a5a"/><path d="M${x - 2} ${y - 1}q.6-2 2.4-2.2" stroke="#fff" stroke-opacity=".3" fill="none"/>`).join("")}`;
const bulb = ([x, y]: readonly number[], n: number): Part => ({ id: `bulb${n}`, ...drawn([x - 5, y - 5, 10, 10],
  `${radial("glass", [[0, "#fffdf2"], [0.3, "#ffe9a8"], [0.75, "#ffc45c"], [1, "#e89a34"]])}<circle cx="${x}" cy="${y}" r="4" fill="url(#glass)"/>`
  + `<path d="M${x - 1.7} ${y + 0.8}q.85 -2.6 1.7 0q.85 2.6 1.7 0" fill="none" stroke="#fff" stroke-width=".9" stroke-linecap="round"/><path d="M${x - 2.4} ${y - 1.6}q.7 -1.6 2.2 -1.9" stroke="#fff" stroke-opacity=".7" stroke-width=".7" fill="none"/>`) });
/** One side of the sign, lit: a picture of the upper one, turned about the plate's middle for each. The turn is in both
 *  states, since a light only fades. The tube runs on the plate's very edge: on a tablet or a desktop your play ends just
 *  inside it, and further in its light would lie along the cards. */
const TUBE = 92.4;
const SIDES = Array.from({ length: 8 }, (_, n) => 45 * (n + 1));
const TURNED: Pose = Object.fromEntries(SIDES.map((deg, n) => [`neon${n}`, { transform: turn(deg % 360) }]));
const neon = SIDES.map((_, n): Part => ({ id: `neon${n}`, origin: [0, 0], box: [-53.3, -TUBE - 14, 106.6, 39], src: neonSrc }));
/** The sign on the street beside it and in the puddles there: two sides of it to a picture, clockwise from the upper right. */
const WASHES = [at("wash0", wash0, [35, -128, 113, 191]), at("wash1", wash1, [-68, 35, 192, 110]), at("wash2", wash2, [-148, -60, 113, 174]), at("wash3", wash3, [-112, -128, 155, 93])];
/** Each lit dish in the end of the puddle beside it, clockwise as they light. */
const REFLECTED = [at("refl-tl", reflTl, [-135, -30, 31, 21]), at("refl-tr", reflTr, [110, -29, 28, 18]), at("refl-br", reflBr, [111, 21, 28, 17]), at("refl-bl", reflBl, [-137, 32, 35, 22])];
const IDS = ["bulb0", "bulb1", "bulb2", "bulbpool", "warm", ...neon.map((p) => p.id), ...LAMPS.map((_, n) => `lamp${n}`), ...LIT_IDS, ...WASHES.map((p) => p.id), ...REFLECTED.map((p) => p.id)];
const steaming = (how: "dark" | "lit"): Pose => ({ puff: { opacity: 0 }, ...Object.fromEntries(STEAM.map((s, n) => [`steam${n}`, { opacity: s[how] }])) });
const DARK: Pose = { ...steaming("dark"), ...Object.fromEntries(IDS.map((id) => [id, { ...TURNED[id], opacity: 0 }])) };
const LIT: Pose = { ...steaming("lit"), ...TURNED };
const each = <T>(all: readonly T[], id: string, rows: (n: number, one: T) => Row[]) => Object.fromEntries(all.map((one, n) => [`${id}${n}`, rows(n, one)]));
const sway: Row[] = [[0, down(0)], [100, down(3)], [200, down(0)]];
/** One flicker once the whole sign is on. */
const FLICKER: readonly Row[] = [[1120, null, 1], [1200, null, 0.35], [1300, null, 1]];
const drift = (x: number, y: number, k: number) => `translate(${x}px, ${y}px) scale(${k})`;
const light: Act = { ms: 2400, rows: {
  wire: sway, ...each(BULBS, "bulb", (n) => fade(200 + 100 * n, 130)), bulbpool: fade(260, 420),
  ...each(SIDES, "neon", (n) => fade(520 + 60 * n, 110)),
  sign: FLICKER, ...each(WASHES, "wash", (n) => [...fade(540 + 100 * n, 240), ...FLICKER]),
  ...each(LAMPS, "lamp", (n) => fade(1250 + 40 * n, 130)),
  warm: fade(1500, 500),
  // the steam is there unlit: it dips, then thickens
  ...each(STEAM, "steam", (n, { dark, lit: full }) => [[1900 + 110 * n, "translateY(0px) scale(1, 1)", dark], [1990 + 110 * n, "translateY(3px) scale(.94, .86)", dark + 0.1], [2180 + 110 * n, "translateY(0px) scale(1, 1)", full]]),
  // the last dishes light behind whatever comes next, each in the water a moment after; and one breath of steam leaves the bowl
  ...lightUp(2050, 230, 260),
  ...Object.fromEntries(REFLECTED.map(({ id }, n) => [id, fade(2190 + 230 * n, 420)])),
  puff: [[1950, drift(0, 6, 0.6), 0], [2300, drift(-6, -6, 0.95), 0.8, "ease-out"], [2950, drift(-30, -26, 1.5), 0.42, "linear"], [3600, drift(-58, -40, 2.1), 0, "ease-out"]] } };
const douse: Act = { ms: 1500, rows: {
  wire: sway, warm: fadeOut(0, 300), ...each(STEAM, "steam", (_, { dark, lit: full }) => fade(0, 420, full, dark)),
  ...each(LAMPS, "lamp", (n) => fadeOut(150 + 40 * n, 130)),
  ...each(SIDES, "neon", (n) => fadeOut(800 + 50 * n, 110)), ...each(WASHES, "wash", (n) => fadeOut(800 + 100 * n, 160)),
  ...each(BULBS, "bulb", (n) => fadeOut(1350 - 100 * n, 130)), bulbpool: fadeOut(1150, 320),
  ...goDark(60, 150), ...Object.fromEntries(REFLECTED.map(({ id }, n) => [id, fadeOut(60 * n, 200)])) } };
const lights: Widget = {
  slot: "E", names: { en: "Lights", zh: "灯串", hant: "燈串" }, plays: ["centre"], heroCentre: true,
  parts: [
    ...WASHES, ...REFLECTED, at("bulbpool", bulbsSrc, [207, -84, 38, 26]),
    // a copy of the bowl stands on the glow, so the light is behind it
    { ...at("warm", warmSrc, [-79, -61, 158, 141]), parts: [{ id: "bowl", ...drawn(round(100), BOWL) }] },
    ...STEAM.map(({ src, box, from }, n): Part => ({ ...at(`steam${n}`, src, box), origin: from })),
    { ...at("puff", puffSrc, [-28, -74, 56, 56]), origin: [0, -18] },
    { id: "sign", at: "centre", box: round(100), parts: neon },
    { id: "wire", ...drawn([-2, 0, 44, 40], wire) },
    ...BULBS.map(bulb), ...lit,
    ...LAMPS.map(([x, y], n) => at(`lamp${n}`, lampSrc, [x - 12, y - 12, 24, 24])),
  ],
  start: "dark",
  states: {
    dark: { pose: DARK, on: { tap: { act: "light", to: "lit" }, won: { act: "light", to: "lit" } } },
    lit: { pose: LIT, on: { tap: { act: "douse", to: "dark" }, deal: { act: "douse", to: "dark" } } },
  },
  acts: { light, douse },
  cooldown: 300,
};

const art: BoardArt = {
  // the wet asphalt. Its size is px on every table, so its stones stay as fine and as sharp on a large one
  ground: `url("${grainSrc}") 0 0 / 128px 128px`,
  still: [
    ...MARKS, ...WET,
    { at: "centre", box: round(100), src: traySrc }, { at: "centre", ...drawn(round(100), BOWL) },
    windowProp("window-tl", buns, isShade, [16, 6]), windowProp("window-tr", chilli, isShade, [13, 6]),
    windowProp("window-bl", skewers, isShade, [12, 6]), windowProp("window-br", tea, isShade, [14, 6]),
  ],
  widgets: [bubbleTea, lights],
};
export default art;
