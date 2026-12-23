// Night Market: a bowl of noodles on an octagonal plate, under a cup of
// bubble tea to shake and a string of bulbs that switches the sign on: the
// neon runs round, sixteen lamps light, the plate warms, the steam rises, then
// the four dishes glow.
// The centre is drawn about the middle of the trick cross, (0, 0).
import { downward, drawn, radial, radialAt, round } from "../drawing";
import { down, fade, fadeOut, heldAt } from "../moves";
import { WINDOW_BOX } from "../slots";
import { LIT_IDS, goDark, inWindow, lightUp, litProps } from "./lit";
import type { Act, BoardArt, Box, Part, Pose, Row, Still, Widget, WidgetState, WindowId } from "../types";

const LINE = "#8fd0da";
const ink = (width: number, opacity: number) =>
  `fill="none" stroke="${LINE}" stroke-opacity="${opacity}" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round"`;
const on = (id: string, body: string, box: Box): Part => ({ id, at: "centre", ...drawn(box, body) });

// the centre

/** The plate's corners, clockwise from the upper right, and the sixteen lamps' places round it. */
const PLATE = [[38.3, -92.4], [92.4, -38.3], [92.4, 38.3], [38.3, 92.4], [-38.3, 92.4], [-92.4, 38.3], [-92.4, -38.3], [-38.3, -92.4]] as const;
const octagon = (k: number) => `M${PLATE.map(([x, y]) => `${(x * k).toFixed(1)} ${(y * k).toFixed(1)}`).join("L")}Z`;
const LAMPS = Array.from({ length: 16 }, (_, i) => (Math.PI * (i + 2)) / 8)
  .map((a) => [Number((79 * Math.sin(a)).toFixed(1)), Number((-79 * Math.cos(a)).toFixed(1))] as const);

const BOWL = `<g transform="translate(-422 -146)"><ellipse cx="425" cy="199" rx="45" ry="5.5" fill="#0e2630"/><path d="M404 193h36v5.5q0 1.5 -1.5 1.5h-33q-1.5 0 -1.5 -1.5Z" fill="#2d5561"/><path d="M364 150Q367 187 403 194H441Q477 187 480 150Z" fill="#44717e"/><path d="M480 150Q477 187 441 194H424Q462 186 468 150Z" fill="#2d5561"/><path d="M480 150Q478 178 462 188Q474 176 475 150Z" fill="#17343f"/><path d="M369 154Q372 178 392 188Q380 174 378 155Z" fill="#577a84"/><path d="M367 164Q422 180 477 164" fill="none" stroke="#17343f" stroke-width="2.4"/><path d="M370 170Q422 185 474 170" fill="none" stroke="#17343f" stroke-width="1"/><ellipse cx="422" cy="150" rx="58" ry="9" fill="#2d5561"/><ellipse cx="422" cy="151.2" rx="52" ry="7" fill="#80551f"/><path d="M376 152Q398 158 430 157.6Q400 155 384 150Z" fill="#996a2a"/><path d="M446 156Q464 154 472 150Q468 156 452 157.6Z" fill="#5c3c16"/><path d="M378 151Q382 132 422 131Q462 132 466 151Q446 156 422 156Q398 156 378 151Z" fill="#8c7035"/><path d="M436 134Q462 136 466 151Q452 155 436 155.6Q452 146 436 134Z" fill="#6a5326"/><path d="M386 143q9 -6 18 0t18 0t18 0t14 0" fill="none" stroke="#8a7039" stroke-width="1.6" stroke-linecap="round"/><path d="M386 148q9 6 18 0t18 0t18 0t14 0" fill="none" stroke="#6a5326" stroke-width="1.6" stroke-linecap="round"/><path d="M386 153q9 -6 18 0t18 0t18 0t14 0" fill="none" stroke="#8a7039" stroke-width="1.6" stroke-linecap="round"/><g transform="rotate(-14 402 141)"><ellipse cx="403" cy="143" rx="11.5" ry="8.4" fill="#6a5326"/><ellipse cx="402" cy="141" rx="11.5" ry="8.4" fill="#6e7673"/><path d="M392 138a11.5 8.4 0 0 1 14 -5a12 9 0 0 0 -12 8Z" fill="#707572"/><ellipse cx="403" cy="141.4" rx="5.6" ry="4.6" fill="#8f5a14"/><ellipse cx="401.6" cy="140" rx="2.6" ry="1.8" fill="#a16918"/></g><ellipse cx="436" cy="139" rx="3" ry="1.5" transform="rotate(20 436 139)" fill="#3f7440"/><ellipse cx="444" cy="143" rx="3" ry="1.5" transform="rotate(-30 444 143)" fill="#3f7440"/><ellipse cx="451" cy="139" rx="3" ry="1.5" transform="rotate(50 451 139)" fill="#4c8148"/><ellipse cx="441" cy="135" rx="3" ry="1.5" transform="rotate(-10 441 135)" fill="#4c8148"/><ellipse cx="456" cy="145" rx="3" ry="1.5" transform="rotate(10 456 145)" fill="#3f7440"/><path d="M448 148L500 107M455 150L506 113" stroke="#521f1e" stroke-width="3.2" stroke-linecap="round"/><path d="M448 148L500 107M455 150L506 113" stroke="#782e2a" stroke-width="2" stroke-linecap="round"/><path d="M449 146.4L499.4 105.8M456 148.4L505.4 111.8" stroke="#a2423a" stroke-width=".8" stroke-linecap="round"/><path d="M364 150A58 9 0 0 0 480 150" fill="none" stroke="#577a84" stroke-width="1.6"/><path d="M406 126q-7 -8 0 -16q5 -7 0 -13q9 6 3 14q-5 8 -3 15Z" fill="#6e7673" fill-opacity=".5"/><path d="M422 126q-7 -8 0 -16q5 -7 0 -13q9 6 3 14q-5 8 -3 15Z" fill="#6e7673" fill-opacity=".5"/><path d="M438 126q-7 -8 0 -16q5 -7 0 -13q9 6 3 14q-5 8 -3 15Z" fill="#6e7673" fill-opacity=".5"/></g>`;
const steam = (x: number) => `M${x} -20q-7 -8 0 -16q5 -7 0 -13q9 6 3 14q-5 8 -3 15Z`;
const STEAM = [-16, 0, 16];

const centre = `<path d="${octagon(1)}" fill="#0a1f28" fill-opacity=".55"/><path d="${octagon(1)}" ${ink(1.5, 0.46)}/><path d="${octagon(0.91)}" ${ink(1, 0.24)}/>`
  + LAMPS.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="2.8" fill="${LINE}" fill-opacity=".16"/><circle cx="${x}" cy="${y}" r="2.8" ${ink(1, 0.24)}/>`).join("")
  + BOWL + STEAM.map((x) => `<path d="${steam(x)}" fill="#6e7673" fill-opacity=".5"/>`).join("");

// round it

const corner = (at: "tl" | "tr" | "bl" | "br", x: 1 | -1, y: 1 | -1, opacity: number): Still => ({
  at, opacity, ...drawn([x > 0 ? 0 : -40, y > 0 ? 0 : -40, 40, 40], `<path transform="scale(${x} ${y})" d="M6 32V6H32M15 11l4 4l-4 4l-4 -4Z" ${ink(1.3, 0.26)}/>`) });
const prop = (at: WindowId, body: string): Still => ({
  at, ...drawn([-WINDOW_BOX / 2, -WINDOW_BOX / 2, WINDOW_BOX, WINDOW_BOX], inWindow(body)) });
const SHADE = "#0e2630";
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
});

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
  return { ms: 1400, rows, still: heldAt(rows, 370, 1000) };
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
  return { ms: 520, rows, still: heldAt(rows, 150, 800) };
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
  pose: Object.fromEntries(HOME.map((_, i) => [`pearl${i}`, { transform: settled(PILES[n], i) }])),
  on: { tap: { act: `shake${n}`, to: `pile${(n + 1) % 3}` }, trick20: { act: `jig${n}`, to: `pile${n}` } },
});
const bubbleTea: Widget = {
  slot: "R", names: { en: "Bubble tea", zh: "珍珠奶茶", hant: "珍珠奶茶" },
  parts: [
    { id: "shadow", ...drawn([10, 46, 32, 7], `<ellipse cx="26" cy="49.5" rx="15" ry="2.4" fill-opacity=".3"/>`) },
    { id: "cup", origin: [MID, foot], ...drawn(CUP_BOX, glass), parts: [
      { id: "surface", origin: [MID, LEVEL + 1], ...drawn(CUP_BOX, surface) },
      ...HOME.map(([x, y], i): Part => ({ id: `pearl${i}`, ...drawn([x - 4, y - 4, 8, 8], `<circle cx="${x}" cy="${y}" r="${CUP.pearl}" fill="#3b2130"/><circle cx="${x - 1}" cy="${y - 1}" r=".9" fill="#9a7a8a"/>`) })),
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
const CORE = radial("core", [[0, "#fffaf0"], [1, "#ffe9c9"]]);
const wire = `<path d="M0 1Q20 26 40 1" stroke="#3a3038" stroke-width="1.2" fill="none"/>${BULBS.map(([x, y, hung]) =>
  `<path d="M${x} ${hung}V${y - 5}" stroke="#3a3038"/><rect x="${x - 2}" y="${y - 6.5}" width="4" height="3" rx="1" fill="#2a2228"/><circle cx="${x}" cy="${y}" r="4" fill="#7a6a5a"/><path d="M${x - 2} ${y - 1}q.6-2 2.4-2.2" stroke="#fff" stroke-opacity=".3" fill="none"/>`).join("")}`;
const bulb = ([x, y]: readonly number[], n: number): Part => ({ id: `bulb${n}`, ...drawn([x - 5, y - 5, 10, 10],
  `${radial("glass", [[0, "#fffdf2"], [0.3, "#ffe9a8"], [0.75, "#ffc45c"], [1, "#e89a34"]])}<circle cx="${x}" cy="${y}" r="4" fill="url(#glass)"/>`
  + `<path d="M${x - 1.7} ${y + 0.8}q.85 -2.6 1.7 0q.85 2.6 1.7 0" fill="none" stroke="#fff" stroke-width=".9" stroke-linecap="round"/><path d="M${x - 2.4} ${y - 1.6}q.7 -1.6 2.2 -1.9" stroke="#fff" stroke-opacity=".7" stroke-width=".7" fill="none"/>`) });
const neon = PLATE.map(([x, y], n) => {
  const [tx, ty] = PLATE[(n + 1) % 8];
  const side = `<path d="M${x} ${y}L${tx} ${ty}" stroke="#e8409c" stroke-linecap="round"`;
  return { id: `neon${n}`, ...drawn(round(100), `${side} stroke-opacity=".28" stroke-width="7"/>${side} stroke-width="2.4"/>`) };
});
const GLOW = 76;
const IDS = ["bulb0", "bulb1", "bulb2", "warm", "steam0", "steam1", "steam2", ...neon.map((p) => p.id), ...LAMPS.map((_, n) => `lamp${n}`), ...LIT_IDS];
const DARK: Pose = Object.fromEntries(IDS.map((id) => [id, { opacity: 0 }]));
const each = (all: readonly unknown[], id: string, rows: (n: number) => Row[]) => Object.fromEntries(all.map((_, n) => [`${id}${n}`, rows(n)]));
const sway: Row[] = [[0, down(0)], [100, down(3)], [200, down(0)]];
const light: Act = { ms: 2400, rows: {
  wire: sway, ...each(BULBS, "bulb", (n) => fade(200 + 100 * n, 130)),
  ...each(PLATE, "neon", (n) => fade(520 + 60 * n, 110)),
  // one flicker once the whole sign is on
  sign: [[1120, null, 1], [1200, null, 0.35], [1300, null, 1]],
  ...each(LAMPS, "lamp", (n) => fade(1250 + 40 * n, 130)),
  warm: fade(1500, 500),
  ...each(STEAM, "steam", (n) => [[1900 + 110 * n, down(5), 0], [2180 + 110 * n, down(0), 1]]),
  // the last dishes light behind whatever comes next
  ...lightUp(2050, 230, 260) } };
const douse: Act = { ms: 1500, rows: {
  wire: sway, warm: fadeOut(0, 300), ...each(STEAM, "steam", () => fadeOut(0, 200)),
  ...each(LAMPS, "lamp", (n) => fadeOut(150 + 40 * n, 130)),
  ...each(PLATE, "neon", (n) => fadeOut(800 + 50 * n, 110)),
  ...each(BULBS, "bulb", (n) => fadeOut(1350 - 100 * n, 130)),
  ...goDark(60, 150) } };
const lights: Widget = {
  slot: "E", names: { en: "Lights", zh: "灯串", hant: "燈串" }, plays: ["centre", "props"],
  parts: [
    // a copy of the bowl stands on the glow, so the light is behind it
    on("warm", `${radialAt("plate", [[0, "#976c28"], [0.5, "#7a5a2a"], [0.82, "#3f4a3a"], [1, "#3f4a3a", 0]], [0, 14, GLOW])}<circle r="${GLOW}" fill="url(#plate)"/>${BOWL}`, round(100)),
    ...STEAM.map((x, n) => on(`steam${n}`, `<path d="${steam(x)}" fill="#707572"/>`, [x - 10, -54, 20, 38])),
    { id: "sign", at: "centre", box: round(100), parts: neon },
    { id: "wire", ...drawn([-2, 0, 44, 40], wire) },
    ...BULBS.map(bulb), ...lit,
    ...LAMPS.map(([x, y], n) => on(`lamp${n}`, `${CORE}<circle cx="${x}" cy="${y}" r="4" fill="url(#core)"/>`, [x - 5, y - 5, 10, 10])),
  ],
  start: "dark",
  states: {
    dark: { pose: DARK, on: { tap: { act: "light", to: "lit" }, won: { act: "light", to: "lit" } } },
    lit: { pose: {}, on: { tap: { act: "douse", to: "dark" }, deal: { act: "douse", to: "dark" } } },
  },
  acts: { light, douse },
  cooldown: 300,
};

const art: BoardArt = {
  still: [
    { at: "centre", ...drawn(round(100), centre) },
    corner("tl", 1, 1, 1), corner("tr", -1, 1, 1), corner("bl", 1, -1, 0.5), corner("br", -1, -1, 0.5),
    prop("window-tl", buns), prop("window-tr", chilli), prop("window-bl", skewers), prop("window-br", tea),
  ],
  widgets: [bubbleTea, lights],
};
export default art;
