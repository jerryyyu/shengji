// What stands still on Moon Rooftop, dark and lit: the sky, the roof we sit on,
// the cloud, the branch, the eave and the four small things. Everything is
// measured from the middle of the trick cross but the branch and the eave, which
// are in their own px.
import { downward, drawn, radial, radialAt } from "../../drawing";
import { at, dice, leaf, px, smooth } from "./draw";
import type { Point } from "./draw";
import { NIGHT } from "./palette";
import type { Box } from "../../types";

/** Half as wide as the widest table, how far the sky is drawn above the middle, and the roof below it. */
const WIDE = 800;
const UP = 420;
const LOW = 560;
export const MOON_R = 96;
/** The ridge at the middle, where the lower two small things have their feet. */
const RIDGE = 112;

/** How far down the ridge is at `x`: level under the cards, rising to the sides, a little higher at the left. */
export function ridgeAt(x: number): number {
  const out = Math.abs(x - 8) - 190;
  if (out <= 0) return RIDGE;
  // past the phone's table it levels off again, however wide the table is
  const near = Math.min(out, 240);
  return RIDGE - (x < 8 ? 19 : 14) * ((near / 240) ** 1.7 + 0.85 * (1 - Math.exp((near - out) / 120)));
}
const RIDGE_LINE = [-WIDE, ...Array.from({ length: (2 * WIDE) / 16 }, (_, n) => 16 * (n + 1) - WIDE)].map((x) => at([x, ridgeAt(x)])).join("L");
/** `one` drawn at each tile along the ridge. */
const tiles = (one: (x: number, y: number) => string): string =>
  Array.from({ length: Math.floor((2 * WIDE) / 11) }, (_, n) => { const x = 11 * n + 3 - WIDE; return one(x, ridgeAt(x)); }).join("");

// the sky

/** Dots as one line a size: far cheaper than a circle each. */
const dots = (all: readonly Point[], wide: number, colour: string, opacity: number) =>
  `<path d="${all.map((p) => `M${at(p)}h0`).join("")}" stroke="${colour}" stroke-width="${wide}" stroke-opacity="${opacity}" stroke-linecap="round"/>`;
function stars(): string {
  const roll = dice(41);
  const all = Array.from({ length: 170 }, (): Point => [(roll() * 2 - 1) * WIDE, roll() * (UP + 82) - UP]).filter(([x, y]) => Math.hypot(x, y) > MOON_R + 16);
  return [[1, 0.24], [1.5, 0.34], [1.1, 0.44], [2.3, 0.26]].map(([wide, opacity], n) => dots(all.filter((_, i) => i % 9 % 4 === n), wide, "#f0dfc4", opacity)).join("");
}
/** Thin cloud: long, low and soft to its edge. */
const wisp = (id: string, [x, y, rx, ry]: readonly number[], opacity: number) => `<ellipse cx="${x}" cy="${y}" rx="${px(rx * 1.15)}" ry="${px(ry * 1.9)}" fill="url(#${id})" opacity="${opacity}"/>`;
const soft = (id: string, colour: string) => radial(id, [[0, colour, 0.92], [0.35, colour, 0.68], [0.7, colour, 0.2], [1, colour, 0]]);
const WISPS = [[-252, 56, 130, 5.5, 0.2], [-186, 64, 70, 3.5, 0.16], [246, 78, 120, 5, 0.18], [-172, -54, 96, 4.5, 0.13], [190, -110, 70, 3.5, 0.1], [-560, -20, 130, 5, 0.14], [560, 30, 120, 5, 0.14], [-240, -230, 130, 5, 0.12], [330, -250, 120, 5, 0.12]];
/** The town's lanterns far below, gathered at the two sides. */
function town(): string {
  const roll = dice(43);
  const all = Array.from({ length: 46 }, (_, n): Point => {
    const x = n % 5 === 0 ? (roll() * 2 - 1) * 240 : (n % 2 ? -1 : 1) * (270 + roll() ** 1.6 * (WIDE - 270));
    return [x, ridgeAt(x) - 3 - roll() * (n % 5 === 0 ? 9 : 20)];
  });
  return [["#e8904a", 1.8, 0.5], ["#d9584a", 2.2, 0.5], ["#e8904a", 3.2, 0.42]].map(([colour, wide, opacity], n) => dots(all.filter((_, i) => i % 3 === n), Number(wide), String(colour), Number(opacity))).join("");
}
export const sky = drawn([-WIDE, -UP, 2 * WIDE, UP + 120], `${soft("w", NIGHT.haze)}<radialGradient id="h" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="1" gradientTransform="translate(0 ${RIDGE + 60}) scale(600 260)"><stop offset="0" stop-color="#c4684a" stop-opacity=".2"/><stop offset=".55" stop-color="#a04a52" stop-opacity=".07"/><stop offset="1" stop-color="#a04a52" stop-opacity="0"/></radialGradient>`
  + `<rect x="${-WIDE}" y="${-UP}" width="${2 * WIDE}" height="${UP + 120}" fill="url(#h)"/>${stars()}${WISPS.map((w) => wisp("w", w, w[4])).join("")}${town()}`);

// the roof

export const roof = drawn([-WIDE, 60, 2 * WIDE, LOW - 60], `<linearGradient id="f" gradientUnits="userSpaceOnUse" x1="0" y1="90" x2="0" y2="240"><stop offset="0" stop-color="${NIGHT.slope}"/><stop offset="1" stop-color="${NIGHT.foot}"/></linearGradient><g fill="none"><path d="M${RIDGE_LINE}V${LOW}H${-WIDE}Z" fill="url(#f)"/>`
  + `<path d="${tiles((x, y) => `M${at([x + 5.5, y + 6.5])}L${at([(x + 5.5) * 1.12, LOW])}`)}" stroke="${NIGHT.seam}" stroke-width="1.1" stroke-opacity=".62"/><path d="M${RIDGE_LINE}" transform="translate(0 3.2)" stroke="${NIGHT.gutter}" stroke-width="6.4"/>`
  + `<path d="${tiles((x, y) => `M${at([x - 4, y + 6.4])}a4 3.4 0 0 1 8 0`)}" fill="${NIGHT.tile}" stroke="${NIGHT.tileEdge}" stroke-width=".7"/><path d="M${RIDGE_LINE}" stroke="${NIGHT.ridge}" stroke-width="1.2" stroke-opacity=".85"/></g>`);
/** The moonlight along it. */
export const roofLit = drawn([-WIDE, 66, 2 * WIDE, 56], `<g fill="none"><path d="M${RIDGE_LINE}" stroke="#e6d3ad" stroke-width="1.5" stroke-opacity=".9"/><path d="${tiles((x, y) => `M${at([x - 3.6, y + 5.2])}a3.8 3.2 0 0 1 4.6-2.9`)}" stroke="#bfa98e" stroke-width=".8" stroke-opacity=".55"/></g>`);

// about the moon

/** Moonlight on the sky once the cloud has gone: wide and faint, and none of it over the moon itself. */
const GLOW = 330;
const GLOW_BOX: Box = [-GLOW, -GLOW, 2 * GLOW, 2 * GLOW];
export const glow = drawn(GLOW_BOX, `${radialAt("g", [[0.285, "#f3d9a6", 0], [0.295, "#f3d9a6", 0.12], [0.6, "#c89a86", 0.055], [1, "#c89a86", 0]], [0, 0, GLOW])}<circle r="${GLOW}" fill="url(#g)"/>`);
/** The moon's edge while the cloud lies over it: a thin line of light, so the disc still reads as a moon. */
export const rim = drawn([-100, -100, 200, 200], `<linearGradient id="g" gradientUnits="userSpaceOnUse" x1="-90" y1="30" x2="30" y2="-94"><stop offset="0" stop-color="#a48450" stop-opacity="0"/><stop offset=".3" stop-color="#a48450"/><stop offset=".75" stop-color="#a48450"/><stop offset="1" stop-color="#a48450" stop-opacity="0"/></linearGradient><path d="M-82 47.6A95.2 95.2 0 0 1 47.6-82.4" fill="none" stroke="url(#g)" stroke-width="2" stroke-linecap="round"/>`);
const STREAKS = [[0, 24, 200, 6.5, 0.5], [-80, 42, 120, 5, 0.42], [88, 8, 110, 4.5, 0.36], [32, 54, 150, 4.2, 0.34], [-140, 16, 70, 3.6, 0.26], [142, 38, 74, 3.6, 0.28]];
/** Streaks across the moon that run on well past it, so what covers it reads as cloud. */
export const cloud = drawn([-240, -20, 480, 100], `${soft("c", NIGHT.cloud)}${soft("s", NIGHT.silver)}${STREAKS.map((w) => wisp("c", w, w[4])).join("")}`
  + STREAKS.slice(0, 4).map(([x, y, rx, ry, opacity]) => wisp("s", [x - 6, y - ry * 0.55, rx * 0.72, 1.1], opacity * 0.55)).join(""));

// the osmanthus branch, 72 x 96, which hangs from (44, 0)

const BRANCH: Box = [0, 0, 72, 96];
const TWIGS: readonly (readonly [number, readonly Point[]])[] = [[2.2, [[44, -2], [41, 14], [35, 30], [31, 46], [24, 62], [20, 76]]], [1.4, [[38, 22], [50, 30], [57, 42]]], [1.4, [[32, 42], [20, 44], [11, 52]]]];
const LEAVES = [[42, 8, 30, 16, 6], [40, 16, 158, 15, 5.7], [36, 28, 196, 16, 6], [50, 30, 20, 14.1, 5.4], [57, 42, 70, 14.1, 5.4], [31, 46, 30, 15, 5.7], [20, 44, 205, 12.2, 4.8], [11, 52, 110, 13.2, 5.1], [24, 62, 168, 15, 5.7], [26, 60, 28, 14.1, 5.4], [20, 76, 112, 16, 6], [21, 74, 60, 11.3, 4.5]]
  .map(([x, y, deg, long, wide]) => leaf([x, y], deg, long, wide));
/** The seven clusters, which the florets leave. */
export const CLUSTERS: readonly Point[] = [[39, 19], [35, 33], [51, 33], [29, 49], [16, 48], [23, 66], [56, 45]];
/** A floret: two crossed petals, `r` long. */
const floret = ([x, y]: Point, deg: number, r: number) => `<g transform="translate(${at([x, y])})rotate(${px(deg)})"><ellipse rx="${px(r)}" ry="${px(r * 0.55)}"/><ellipse rx="${px(r * 0.55)}" ry="${px(r)}"/></g>`;
const florets = (k: number) => {
  const roll = dice(77);
  return CLUSTERS.flatMap(([x, y]) => Array.from({ length: 12 }, () => {
    const [a, far, r, deg] = [roll() * 6.28, roll() * 4.6, 1.05 + roll() * 0.55, roll() * 90];
    return floret([x + Math.cos(a) * far, y + Math.sin(a) * far * 0.8], deg, r * k);
  })).join("");
};
const edges = LEAVES.map((l) => l.edge).join("");
export const branch = drawn(BRANCH, `<g fill="none" stroke="#2a1c26" stroke-linecap="round">${TWIGS.map(([wide, line]) => `<path d="${smooth(line)}" stroke-width="${wide}"/>`).join("")}</g><path d="${LEAVES.map((l) => l.shape).join("")}" fill="#2b4638"/><path d="${LEAVES.map((l) => l.rib).join("")}" stroke="#1c3028" stroke-width=".6"/><path d="${edges}" fill="none" stroke="#5f7f66" stroke-width=".7" stroke-opacity=".8"/><g fill="#c1903a">${florets(1)}</g>`);
export const branchLit = drawn(BRANCH, `<path d="${edges}" fill="none" stroke="#c9d2a8" stroke-width=".8" stroke-opacity=".7"/><g fill="#ffd27a">${florets(1)}</g><g fill="#fff3c4" fill-opacity=".7">${florets(0.5)}</g>`);
export const petal = (box: Box): string => drawn(box, `<g transform="translate(${box[0] + 3.5} ${box[1] + 3.5})" fill="#aa7c34"><ellipse rx="3.1" ry="1.5"/><ellipse rx="1.5" ry="3.1"/><circle r=".9" fill="#7d5a22"/></g>`).src;

// the eave, 132 x 44: the rabbit sits at (16..70, 14)

const EAVE: Box = [0, 0, 132, 44];
const TOP: readonly Point[] = [[2, 3], [8, 9.5], [18, 13], [34, 14.2], [60, 14.2], [90, 13.2], [134, 10]];
const BOTTOM: readonly Point[] = [[134, 34], [96, 30], [62, 27], [36, 24.5], [18, 21], [7, 15]];
/** It runs out into the dark at the right. */
const fading = (from: number, body: string) => `<linearGradient id="f"><stop offset="${from}" stop-color="#fff"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient><mask id="m"><rect width="132" height="44" fill="url(#f)"/></mask><g mask="url(#m)" fill="none">${body}</g>`;
export const eave = drawn(EAVE, `${downward("g", [[0, NIGHT.eave], [1, NIGHT.under]])}${fading(0.6, `<path d="${smooth([...TOP, ...BOTTOM], true, 1 / 7)}" fill="url(#g)"/>${Array.from({ length: 10 }, (_, n) => { const where = `cx="${px(21 + n * 11.5)}" cy="${px(19 + n * 0.95)}"`; return `<circle ${where} r="3.5" fill="${NIGHT.tile}" stroke="${NIGHT.tileEdge}" stroke-width=".8"/><circle ${where} r="1.3" fill="${NIGHT.boss}"/>`; }).join("")}`
  + `<path d="${smooth(TOP)}" transform="translate(0 2.6)" stroke="${NIGHT.gutter}" stroke-width="4.6" stroke-linecap="round"/><path d="${smooth(TOP)}" stroke="${NIGHT.ridge}" stroke-width="1.2" stroke-linecap="round"/>`)}`);
export const eaveLit = drawn(EAVE, fading(0.62, `<path d="${smooth(TOP)}" stroke="#e6d3ad" stroke-width="1.5" stroke-linecap="round"/><path d="${Array.from({ length: 9 }, (_, n) => `M${at([22 + n * 11.5, 20.4 + n * 0.9])}a3.6 3.2 0 0 1 4.4-2.6`).join("")}" stroke="#c9b394" stroke-width=".8" stroke-opacity=".7"/>`));

// the four small things, 48 x 48, each about its own middle (24, 24)

const PAPER = smooth([[-9, -14], [0, -16.5], [9, -14], [10.5, -4], [8, 8], [5.5, 14], [-5.5, 14], [-8, 8], [-10.5, -4]], true);
/** Paper lanterns afloat, as `[size, tilt, x, y]`, their flame low or up. */
const afloat = (lit: boolean, ...all: readonly (readonly [number, number, number, number])[]) =>
  `${radial("p", lit ? [[0, "#fff6cf"], [0.35, "#ffd58a"], [0.8, "#f29a44"], [1, "#d9743a"]] : [[0, "#f2aa58"], [0.32, "#cf7440"], [0.7, "#9c4a38"], [1, "#743638"]], [0.5, lit ? 0.9 : 0.98, lit ? 0.95 : 1])}`
  + all.map(([size, tilt, x, y]) => `<g transform="translate(${x} ${y})rotate(${tilt})scale(${size})" fill="none"><path d="${PAPER}" fill="url(#p)"/><path d="M-5.5 14H5.5" stroke="${lit ? "#8a4a22" : "#3a1c1c"}" stroke-width="1.2"/><path d="M0-16.5Q-1.5 0-2 14M-9-14Q-5-2-5.5 14M9-14Q5.5-2 5.5 14" stroke="${lit ? "#e48a3c" : "#6a3430"}" stroke-width=".6" stroke-opacity=".7"/>`
    + `<ellipse cy="12.4" rx="2.3" ry="${lit ? 3.2 : 2}" fill="${lit ? "#fffbe6" : "#ffd58a"}" fill-opacity="${lit ? 1 : 0.85}"/></g>`).join("");
const lantern = (lit: boolean) => afloat(lit, [1.12, -7, 24, 23]);
const far = (lit: boolean) => afloat(lit, [0.56, 6, 14, 30], [0.44, -5, 30, 15], [0.34, 4, 39, 31]);
const STEAM = "M38 31q-2.6-4 .4-7.6q2.6-3.4 0-7";
const tea = (lit: boolean) => (lit
  ? `<g fill="none" stroke-linecap="round"><path d="M13.5 26.5Q17 22.6 23 22.6" stroke="#f0cfa0" stroke-width="1.6" stroke-opacity=".9"/><path d="${STEAM}" stroke="#f3e2c0" stroke-width="2" stroke-opacity=".28"/><path d="${STEAM}" stroke="#f3e2c0" stroke-opacity=".6"/><path d="M33.4 37.5q0 6 5 6" stroke="#e9f3ea" stroke-width=".9" stroke-opacity=".7"/></g><ellipse cx="38.5" cy="36.6" rx="4.6" ry="1.6" fill="#d9c28a"/><circle cx="38" cy="36.5" r="1.25" fill="#fff8de"/>`
  : `<linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#9a5a48"/><stop offset=".5" stop-color="#70392f"/><stop offset="1" stop-color="#3f1f22"/></linearGradient><linearGradient id="c" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#b9d2c2"/><stop offset="1" stop-color="#5f8274"/></linearGradient>`
    + `<g fill="none" stroke-linecap="round"><path d="M30 27q7-4 9-9" stroke="#5a2e28" stroke-width="2.6"/><path d="M11 27q-6 0-6 6t6 5" stroke="#6a352c" stroke-width="2.2"/></g><path d="${smooth([[10, 34], [10.5, 27], [15, 22.5], [22, 21.5], [28.5, 23.5], [31, 29], [30, 36], [26, 41], [15, 41]], true)}" fill="url(#g)"/><ellipse cx="20.5" cy="21.6" rx="6.4" ry="1.8" fill="#57291f"/><circle cx="20.5" cy="19.2" r="1.9" fill="#7c4436"/>`
    + `<path d="M13.5 26.5Q17 22.6 23 22.6" stroke="#c98f74" stroke-width="1.2" fill="none" stroke-linecap="round" stroke-opacity=".65"/><path d="M33 36.4h11l-1.3 6.2q-.4 1.6-2 1.6h-4.4q-1.6 0-2-1.6z" fill="url(#c)"/><ellipse cx="38.5" cy="36.5" rx="5.5" ry="1.9" fill="#c9ddd0"/><ellipse cx="38.5" cy="36.6" rx="4.6" ry="1.5" fill="#6b4a26"/><path d="${STEAM}" stroke="#b9a6b8" stroke-width="1.2" fill="none" stroke-linecap="round" stroke-opacity=".26"/>`);
/** A mooncake's pressed edge. */
const pressed = ([x, y]: Point, rx: number, ry: number) => smooth(Array.from({ length: 24 }, (_, n): Point => { const [a, k] = [(n / 24) * 2 * Math.PI, n % 2 ? 1 : 0.93]; return [x + Math.cos(a) * rx * k, y + Math.sin(a) * ry * k]; }), true, 1 / 5);
const FLOWER = pressed([17.5, 30.5], 5.2, 2.5);
const cakes = (lit: boolean) => (lit
  ? `${radial("y", [[0, "#fff6c8"], [0.6, "#ffcf5a"], [1, "#f0a030"]], [0.45, 0.4, 0.6])}<circle cx="33.6" cy="36" r="3.5" fill="url(#y)"/><path d="M8.5 30.5Q14 26 23 27" stroke="#f3cf8c" stroke-width="1.4" fill="none" stroke-linecap="round" stroke-opacity=".85"/><path d="${FLOWER}" fill="none" stroke="#f0c784" stroke-width=".7" stroke-opacity=".7"/>`
  : `${downward("g", [[0, "#b17a36"], [1, "#6b4020"]])}<linearGradient id="t" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#c08a42"/><stop offset="1" stop-color="#8a5a28"/></linearGradient><ellipse cx="24" cy="42.6" rx="20.5" ry="3.4" fill="${NIGHT.plateRim}"/><ellipse cx="24" cy="41.8" rx="20.5" ry="3.2" fill="${NIGHT.plate}"/><ellipse cx="24" cy="41.6" rx="17" ry="2.3" fill="${NIGHT.well}"/>`
    + `<path d="M6.5 31v7.2q0 3.4 11 3.4t11-3.4V31z" fill="url(#g)"/><path d="${pressed([17.5, 30.8], 11.2, 4.4)}" fill="url(#t)"/><path d="${FLOWER}" fill="none" stroke="#7a4d22" stroke-width=".8"/><path d="M12.3 30.5h10.4M17.5 28v5" stroke="#7a4d22" stroke-width=".7"/>`
    + `<path d="M28.5 33.2L40.5 31.6L41.5 39.5Q36 42.6 29 41z" fill="#5a3320"/><path d="M28.5 33.2L40.5 31.6L39 29Q33 28 28.5 30.6z" fill="url(#t)"/><path d="M29.6 34.4L40.4 33L41 38.8Q36 41.3 29.9 40.2z" fill="#7d4a2a"/><circle cx="33.6" cy="36" r="3.5" fill="#c98a2e"/><circle cx="32.8" cy="35.2" r="1.3" fill="#e0a848" fill-opacity=".7"/>`);
/** What stands on the roof throws this on it; what floats throws nothing. */
const onRoof = `<ellipse cx="24" cy="45.4" rx="19.5" ry="1.5" fill="${NIGHT.shade}" fill-opacity=".55"/>`;

export const THINGS = {
  lantern: { draw: lantern, shadow: undefined }, far: { draw: far, shadow: undefined },
  tea: { draw: tea, shadow: onRoof }, cakes: { draw: cakes, shadow: onRoof },
} as const;
