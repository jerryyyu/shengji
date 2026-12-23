// Winter Pines: a snow globe laid in a wreath, four pines about it and a
// snowman. A shake turns the whole globe and its snow, which falls and lies a
// level deeper; the fifth throws it out over the table. The garland's lights run
// round the wreath, then up the pines.
// The centre is drawn about the middle of the trick cross, (0, 0).
import { apart, drawn, radial, round } from "../drawing";
import { fade, fadeOut, move, scale, turn } from "../moves";
import { WINDOW_BOX } from "../slots";
import { snowfall } from "./snow/live";
import { EMPTIES, LYING, SHAKE_MS, TURN, seeded, smearAt, turnedAt, turnsOf, wayOf } from "./snow/turn";
import type { Act, BoardArt, Box, Part, Pose, Row, Still, Widget, WidgetState, WindowId } from "../types";
import capsSrc from "./winter/dcaps.webp";
import capsBlurSrc from "./winter/dcblur.webp";
import discSrc from "./winter/disc.webp";
import discBlurSrc from "./winter/dblur.webp";
import pile1 from "./winter/pile1.webp";
import pile2 from "./winter/pile2.webp";
import pile3 from "./winter/pile3.webp";
import pile4 from "./winter/pile4.webp";

const WINDOWS = ["window-tl", "window-tr", "window-br", "window-bl"] as const satisfies readonly WindowId[];
const [DEEP, NEEDLE] = ["#183a2a", "#3f7754"];

// the pines and the snowman

const PINES: Readonly<Record<WindowId, string>> = {
  "window-tl": `<path d="M-13 20Q-5.2 13 0 17Q6.5 12 13 20Z" fill="#a4b6d0"/><path d="M-10.4 18Q-5.2 13.6 -0.65 16.8" fill="none" stroke="#dfe9f5" stroke-width="1.2" stroke-linecap="round"/><ellipse cx="3" cy="21" rx="15.5" ry="3" fill="#111c40"/><rect x="-1.6" y="13.6" width="3.2" height="7.4" fill="#5a4636"/><path d="M-12.5 15.2L0 -3.2L12.5 15.2Q0 18.2 -12.5 15.2Z" fill="#3f7754"/><path d="M0 -3.2L12.5 15.2Q6.25 17.2 1.5 17.4Z" fill="#2a573e"/><path d="M-12.5 15.2L0 -3.2L-3.75 9.7Z" fill="#4b805d"/><path d="M0 -3.2L7.75 8.2Q3.75 6 0 8.9Q-4.25 5.3 -8.25 8.9Z" fill="#c6d4e8"/><path d="M0 -3.2L-6.25 6Q-2.5 3.4 0 4.2Z" fill="#dfe9f5"/><path d="M-9.75 4.8L0 -13.6L9.75 4.8Q0 7.8 -9.75 4.8Z" fill="#3f7754"/><path d="M0 -13.6L9.75 4.8Q4.875 6.8 1.17 7Z" fill="#2a573e"/><path d="M-9.75 4.8L0 -13.6L-2.925 -0.7Z" fill="#4b805d"/><path d="M0 -13.6L6.045 -2.2Q2.925 -4.4 0 -1.5Q-3.3150000000000004 -5.1 -6.4350000000000005 -1.5Z" fill="#c6d4e8"/><path d="M0 -13.6L-4.875 -4.4Q-1.9500000000000002 -7 0 -6.2Z" fill="#dfe9f5"/><path d="M-6.75 -4.8L0 -20L6.75 -4.8Q0 -1.8 -6.75 -4.8Z" fill="#3f7754"/><path d="M0 -20L6.75 -4.8Q3.375 -2.8 0.8099999999999999 -2.6Z" fill="#2a573e"/><path d="M-6.75 -4.8L0 -20L-2.025 -9.4Z" fill="#4b805d"/><path d="M0 -20L4.185 -10.6Q2.025 -12.4 0 -10Q-2.2950000000000004 -13 -4.455 -10Z" fill="#c6d4e8"/><path d="M0 -20L-3.375 -12.4Q-1.35 -14.5 0 -13.9Z" fill="#dfe9f5"/>`,
  "window-tr": `<path d="M-12 20Q-4.2 13 1 17Q7.5 12 14 20Z" fill="#a4b6d0"/><path d="M-9.4 18Q-4.2 13.6 0.35 16.8" fill="none" stroke="#dfe9f5" stroke-width="1.2" stroke-linecap="round"/><ellipse cx="4" cy="21" rx="14.879999999999999" ry="3" fill="#111c40"/><rect x="-0.6000000000000001" y="14.08" width="3.2" height="6.92" fill="#5a4636"/><path d="M-11.0 15.6L1 -1.5L13.0 15.6Q1 18.6 -11.0 15.6Z" fill="#3f7754"/><path d="M1 -1.5L13.0 15.6Q7.0 17.6 2.44 17.8Z" fill="#2a573e"/><path d="M-11.0 15.6L1 -1.5L-2.5999999999999996 10.5Z" fill="#4b805d"/><path d="M1 -1.5L8.44 9.1Q4.6 7.1 1 9.8Q-3.08 6.4 -6.92 9.8Z" fill="#c6d4e8"/><path d="M1 -1.5L-5.0 7.1Q-1.4000000000000004 4.7 1 5.3Z" fill="#dfe9f5"/><path d="M-8.36 5.9L1 -11.1L10.36 5.9Q1 8.9 -8.36 5.9Z" fill="#3f7754"/><path d="M1 -11.1L10.36 5.9Q5.68 7.9 2.1231999999999998 8.1Z" fill="#2a573e"/><path d="M-8.36 5.9L1 -11.1L-1.8079999999999998 0.8Z" fill="#4b805d"/><path d="M1 -11.1L6.8031999999999995 -0.5Q3.808 -2.6 1 0.2Q-2.1824 -3.3 -5.1776 0.2Z" fill="#c6d4e8"/><path d="M1 -11.1L-3.6799999999999997 -2.6Q-0.8719999999999999 -5 1 -4.3Z" fill="#dfe9f5"/><path d="M-5.48 -2.9L1 -17L7.48 -2.9Q1 0.1 -5.48 -2.9Z" fill="#3f7754"/><path d="M1 -17L7.48 -2.9Q4.24 -0.9 1.7776 -0.7Z" fill="#2a573e"/><path d="M-5.48 -2.9L1 -17L-0.944 -7.2Z" fill="#4b805d"/><path d="M1 -17L5.0176 -8.3Q2.944 -10 1 -7.7Q-1.2032000000000003 -10.5 -3.2768000000000006 -7.7Z" fill="#c6d4e8"/><path d="M1 -17L-2.24 -10Q-0.29600000000000026 -11.9 1 -11.4Z" fill="#dfe9f5"/>`,
  "window-br": `<path d="M-13 20Q-5.2 13 0 17Q6.5 12 13 20Z" fill="#a4b6d0"/><path d="M-10.4 18Q-5.2 13.6 -0.65 16.8" fill="none" stroke="#dfe9f5" stroke-width="1.2" stroke-linecap="round"/><ellipse cx="3" cy="21" rx="15.5" ry="3" fill="#111c40"/><rect x="-1.6" y="13.6" width="3.2" height="7.4" fill="#5a4636"/><path d="M-12.5 15.2L0 -3.2L12.5 15.2Q0 18.2 -12.5 15.2Z" fill="#3f7754"/><path d="M0 -3.2L12.5 15.2Q6.25 17.2 1.5 17.4Z" fill="#2a573e"/><path d="M-12.5 15.2L0 -3.2L-3.75 9.7Z" fill="#4b805d"/><path d="M0 -3.2L7.75 8.2Q3.75 6 0 8.9Q-4.25 5.3 -8.25 8.9Z" fill="#c6d4e8"/><path d="M0 -3.2L-6.25 6Q-2.5 3.4 0 4.2Z" fill="#dfe9f5"/><path d="M-9.75 4.8L0 -13.6L9.75 4.8Q0 7.8 -9.75 4.8Z" fill="#3f7754"/><path d="M0 -13.6L9.75 4.8Q4.875 6.8 1.17 7Z" fill="#2a573e"/><path d="M-9.75 4.8L0 -13.6L-2.925 -0.7Z" fill="#4b805d"/><path d="M0 -13.6L6.045 -2.2Q2.925 -4.4 0 -1.5Q-3.3150000000000004 -5.1 -6.4350000000000005 -1.5Z" fill="#c6d4e8"/><path d="M0 -13.6L-4.875 -4.4Q-1.9500000000000002 -7 0 -6.2Z" fill="#dfe9f5"/><path d="M-6.75 -4.8L0 -20L6.75 -4.8Q0 -1.8 -6.75 -4.8Z" fill="#3f7754"/><path d="M0 -20L6.75 -4.8Q3.375 -2.8 0.8099999999999999 -2.6Z" fill="#2a573e"/><path d="M-6.75 -4.8L0 -20L-2.025 -9.4Z" fill="#4b805d"/><path d="M0 -20L4.185 -10.6Q2.025 -12.4 0 -10Q-2.2950000000000004 -13 -4.455 -10Z" fill="#c6d4e8"/><path d="M0 -20L-3.375 -12.4Q-1.35 -14.5 0 -13.9Z" fill="#dfe9f5"/>`,
  "window-bl": `<path d="M-14 20Q-6.2 13 -1 17Q5.5 12 12 20Z" fill="#a4b6d0"/><path d="M-11.4 18Q-6.2 13.6 -1.65 16.8" fill="none" stroke="#dfe9f5" stroke-width="1.2" stroke-linecap="round"/><ellipse cx="2" cy="21" rx="14.26" ry="3" fill="#111c40"/><rect x="-2.6" y="14.24" width="3.2" height="6.76" fill="#5a4636"/><path d="M-12.5 15.7L-1 -0.9L10.5 15.7Q-1 18.7 -12.5 15.7Z" fill="#3f7754"/><path d="M-1 -0.9L10.5 15.7Q4.75 17.7 0.3799999999999999 17.9Z" fill="#2a573e"/><path d="M-12.5 15.7L-1 -0.9L-4.449999999999999 10.7Z" fill="#4b805d"/><path d="M-1 -0.9L6.13 9.4Q2.4499999999999997 7.4 -1 10Q-4.91 6.7 -8.59 10Z" fill="#c6d4e8"/><path d="M-1 -0.9L-6.75 7.4Q-3.3000000000000003 5.1 -1 5.7Z" fill="#dfe9f5"/><path d="M-9.97 6.3L-1 -10.2L7.970000000000001 6.3Q-1 9.3 -9.97 6.3Z" fill="#3f7754"/><path d="M-1 -10.2L7.970000000000001 6.3Q3.4850000000000003 8.3 0.07640000000000002 8.5Z" fill="#2a573e"/><path d="M-9.97 6.3L-1 -10.2L-3.6910000000000003 1.4Z" fill="#4b805d"/><path d="M-1 -10.2L4.561400000000001 0Q1.6910000000000003 -2 -1 0.7Q-4.0498 -2.6 -6.9202 0.7Z" fill="#c6d4e8"/><path d="M-1 -10.2L-5.485 -2Q-2.7940000000000005 -4.3 -1 -3.6Z" fill="#dfe9f5"/><path d="M-7.210000000000001 -2.3L-1 -16L5.210000000000001 -2.3Q-1 0.7 -7.210000000000001 -2.3Z" fill="#3f7754"/><path d="M-1 -16L5.210000000000001 -2.3Q2.1050000000000004 -0.3 -0.2547999999999999 -0.1Z" fill="#2a573e"/><path d="M-7.210000000000001 -2.3L-1 -16L-2.8630000000000004 -6.4Z" fill="#4b805d"/><path d="M-1 -16L2.8502000000000005 -7.5Q0.8630000000000002 -9.2 -1 -7Q-3.1114000000000006 -9.7 -5.098600000000001 -7Z" fill="#c6d4e8"/><path d="M-1 -16L-4.105 -9.2Q-2.242 -11.1 -1 -10.5Z" fill="#dfe9f5"/>`,
};
/** Fresh snow on each, as it lies deeper: x, y, across, down; lit, then its shade. */
const FRESH: Readonly<Record<WindowId, readonly (readonly [number, number, number, number])[]>> = {
  "window-tl": [[0.0, -18.4, 3.2, 1.6], [0.6, -17.9, 2.1, 1.0], [-1.2, -4.0, 5.5, 1.6], [-0.1, -3.1, 3.6, 1.0], [1.2, 5.6, 7.5, 2.2], [2.8, 6.8, 5.0, 1.2], [0.0, 16.0, 10.0, 3.0], [2.0, 17.6, 6.6, 1.6]],
  "window-tr": [[1.0, -15.5, 3.1, 1.6], [1.6, -15.0, 2.1, 1.0], [-0.2, -2.2, 5.3, 1.6], [0.9, -1.4, 3.5, 1.0], [2.2, 6.7, 7.2, 2.2], [3.6, 7.8, 4.8, 1.2], [1.0, 16.3, 9.6, 2.9], [2.9, 17.8, 6.3, 1.5]],
  "window-br": [[0.0, -18.4, 3.2, 1.6], [0.6, -17.9, 2.1, 1.0], [-1.2, -4.0, 5.5, 1.6], [-0.1, -3.1, 3.6, 1.0], [1.2, 5.6, 7.5, 2.2], [2.8, 6.8, 5.0, 1.2], [0.0, 16.0, 10.0, 3.0], [2.0, 17.6, 6.6, 1.6]],
  "window-bl": [[-1.0, -14.6, 3.0, 1.6], [-0.4, -14.1, 2.0, 1.0], [-2.1, -1.6, 5.1, 1.6], [-1.1, -0.8, 3.3, 1.0], [0.1, 7.0, 6.9, 2.1], [1.5, 8.1, 4.6, 1.1], [-1.0, 16.4, 9.2, 2.8], [0.8, 17.9, 6.1, 1.5]],
};
/** And on the snowman. */
const ON_SNOWMAN = [[-208.0, -101.6, 5.8, 1.7], [-206.8, -100.7, 3.8, 1.0], [-208.0, -66.5, 14.9, 4.5], [-205.0, -64.1, 9.9, 2.4]] as const;
const heaps = (all: readonly (readonly number[])[]) => all.map(([x, y, rx, ry], n) => `<ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" fill="${n % 2 ? "#c6d4e8" : "#dfe9f5"}"/>`).join("");
const HALF = WINDOW_BOX / 2;
const WINDOW: Box = [-HALF, -HALF, WINDOW_BOX, WINDOW_BOX];
/** High enough to clear the left seat's card on an upright iPad. */
const SNOWMAN = `<g transform="translate(-208 -86) scale(1.15)"><ellipse cx="3" cy="19" rx="13" ry="3" fill="#111c40"/><path d="M-15 20Q-6.0 13 0 17Q7.5 12 15 20Z" fill="#a4b6d0"/><path d="M-12.0 18Q-6.0 13.6 -0.75 16.8" fill="none" stroke="#dfe9f5" stroke-width="1.2" stroke-linecap="round"/><circle cx="0" cy="9" r="10" fill="#c6d4e8"/><path d="M-9.4 6a10 10 0 0 1 9 -7a12 12 0 0 0 -6.4 10.6Z" fill="#dfe9f5"/><path d="M9.6 12a10 10 0 0 1 -8 7a12 12 0 0 0 6 -9Z" fill="#a4b6d0"/><circle cx="0" cy="-7" r="7" fill="#c6d4e8"/><path d="M-6.4 -9a7 7 0 0 1 6 -5a9 9 0 0 0 -4.4 7.6Z" fill="#dfe9f5"/><path d="M-6.6 -1.6Q0 2 6.6 -1.6L6 1.4Q0 4.6 -6 1.4Z" fill="#358174"/><path d="M4 1l3 8l-3.4 -.6Z" fill="#358174"/><circle cx="-2.4" cy="-8.6" r="1" fill="#1a2030"/><circle cx="2.6" cy="-8.6" r="1" fill="#1a2030"/><path d="M0 -6.4l6.6 1.6l-6.6 1Z" fill="#a66423"/><circle cx="0" cy="5" r="0.9" fill="#1a2030"/><circle cx="0" cy="9.4" r="0.9" fill="#1a2030"/><circle cx="0" cy="13.6" r="0.9" fill="#1a2030"/></g>`;
/** Specks of snow on the mat: x, y, radius, strength. */
const SPECKS = [[-245.5, -22.3, 1.1, 0.7], [-178.1, -9.1, 1.0, 0.5], [-221.5, 67.4, 1.0, 0.9], [160.3, 39.7, 1.5, 0.5], [-241.7, -85.7, 1.5, 0.9], [80.8, 98.2, 1.3, 0.9], [193.6, 14.1, 1.3, 0.5], [239.1, 36.0, 1.1, 0.7], [183.8, -20.1, 1.1, 0.7], [-133.0, -24.6, 1.3, 0.9], [-160.9, -21.1, 1.5, 0.5], [98.3, -90.6, 1.1, 0.7], [98.9, 74.8, 1.1, 0.5], [-159.7, 56.8, 1.1, 0.9], [-247.6, -43.8, 1.4, 0.7], [-160.9, 62.6, 1.3, 0.5], [59.8, 100.7, 1.6, 0.9], [-173.3, 89.4, 1.5, 0.9], [166.6, 31.2, 1.1, 0.9], [-227.9, -31.3, 1.5, 0.9], [-143.5, -40.4, 1.1, 0.9], [-249.1, -92.5, 1.3, 0.7], [210.8, 96.3, 1.4, 0.7], [-170.2, 41.1, 1.0, 0.5], [206.1, 10.1, 1.5, 0.7], [146.8, 45.5, 1.0, 0.7]] as const;
/** The snow it stands in and its shadow, its first three shapes, stay on the table. */
const standing = (_: string, n: number) => n < 3;
const [snowmanFoot, snowman] = apart(SNOWMAN, standing);
const MAN: Box = [-228, -106, 40, 50];
const mat = `<g fill="#858d9a">${SPECKS.map(([x, y, r, a]) => `<circle cx="${x}" cy="${y}" r="${r}" fill-opacity="${a}"/>`).join("")}</g>${snowmanFoot}<circle cx="2.5" cy="3.5" r="97" fill="#111c40"/>`;

// the garland along the top edge

const BERRIES = ["#7a7462", "#2f6a52", "#7a3a62", "#3a6a80", "#5a4a80"];
const rope = (d: string) => `<path d="${d}" stroke="${DEEP}" stroke-width="4.4"/><path d="${d}" stroke="${NEEDLE}" stroke-width="2.2" stroke-dasharray="3 2.4"/>`;
/** Swags from `from` to `to`, unlit berries in their dips. */
function swags(from: number, to: number, first: number): string {
  const count = Math.max(1, Math.round((to - from) / 34));
  const w = (to - from) / count;
  return Array.from({ length: count }, (_, n) => {
    const x = from + n * w;
    return `<g fill="none" stroke-linecap="round">${rope(`M${x} 0Q${x + w / 2} 12 ${x + w} 0`)}</g><circle cx="${x + w / 2}" cy="7.6" r="2.3" fill="${BERRIES[(n + first) % 5]}"/><ellipse cx="${x + w * 0.22}" cy="1.6" rx="3.4" ry="1.5" fill="#68768a"/>`;
  }).join("");
}

// the globe

const BALL: Box = [-112, -112, 224, 224];
const picture = (id: string, src: string, box: Box = BALL): Part => ({ id, box, src });
const GLASS = `<path d="M-17.6 61.5A64 64 0 0 1 -58.5 26" fill="none" stroke="#748eb6" stroke-width="3" stroke-linecap="round"/><path d="M-24.4 54.8A60 60 0 0 1 -47.3 36.9" fill="none" stroke="#7f8da1" stroke-width="1.4" stroke-linecap="round"/>`;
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
  return { ms: SHAKE_MS, ease: "linear", rows: {
    ball: turns(level), "E/bulbs": turns(level),
    sharp: times.map((ms, n): Row => [ms, null, Number((1 - 0.85 * smear[n]).toFixed(3))]), smear: times.map((ms, n): Row => [ms, null, Number(smear[n].toFixed(3))]),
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
/** The globe that is shaken: a small one on a stand. */
const PROP = `${radial("glass", [[0, "#dcebff", 0.3], [0.7, "#bcd4f4", 0.16], [1, "#a8c4ec", 0.26]], [0.36, 0.3, 0.8])}<path d="M13 49L16 41H36L39 49Z" fill="#2a573e"/><path d="M16.6 41.6H35.4" stroke="#c9a04a" stroke-opacity=".8"/><path d="M13 49L16 41H21L18.6 49Z" fill="${NEEDLE}"/><circle cx="26" cy="23" r="18" fill="url(#glass)"/>`
  + `<path d="M12 31Q19 25 26 28Q33 31 40 27A18 18 0 0 1 12 31Z" fill="#e8f0fb"/><path d="M12 31Q19 25 26 28Q20 27.4 14.6 33Z" fill="#fff"/><path d="M26 9l-6.4 10h3.4l-5 8h16l-5 -8h3.4Z" fill="${NEEDLE}"/><path d="M26 9l6.4 10h-3.4l5 8h-8Z" fill="#2a573e"/><path d="M26 9l-3.2 5q3.2 -1.6 6.4 0ZM21 19q5 -2.4 10 0l-1.6 -2.6h-6.8Z" fill="#fff"/><rect x="24.8" y="27" width="2.4" height="3" fill="#5a4636"/>`
  + `<circle cx="26" cy="23" r="18" fill="none" stroke="#fff" stroke-opacity=".7" stroke-width="1.2"/><path d="M13 16A16 16 0 0 1 22 8" fill="none" stroke="#fff" stroke-opacity=".8" stroke-width="2" stroke-linecap="round"/>`;
const globe: Widget = {
  slot: "R", names: { en: "Snow globe", zh: "水晶球", hant: "水晶球" }, plays: ["centre"],
  parts: [
    ...WINDOWS.map((at): Part => ({ id: `fresh-${at}`, at, ...drawn(WINDOW, heaps(FRESH[at])) })),
    { id: "snowmanTop", at: "centre", box: MAN, origin: [-208, -64], parts: [{ id: "onSnowman", ...drawn(MAN, heaps(ON_SNOWMAN)) }] },
    { id: "ball", at: "centre", box: BALL, parts: [
      { id: "sharp", box: BALL, parts: [picture("disc", discSrc), picture("caps", capsSrc)] },
      { id: "smear", box: BALL, parts: [picture("discBlur", discBlurSrc), picture("capsBlur", capsBlurSrc)] },
    ] },
    { id: "glass", at: "centre", ...drawn(inGlobe, GLASS) },
    { id: "felt", at: "centre", box: [0, 0, 0, 0] },
    ...[0, 1].map((n): Part => ({ id: `gust${n}`, at: "centre", ...drawn(round(150), gust(71 + n)) })),
    { id: "snow", at: "centre", box: inGlobe },
    ...PILES.map((src, n): Part => ({ ...picture(`pile${n + 1}`, src, inGlobe), at: "centre" })),
    { id: "glint", at: "centre", ...drawn(inGlobe, GLINT) },
    { id: "star", at: "centre", ...drawn([-76, -48, 24, 14], `<path d="M-74 -45L-58 -40" stroke="#7f8da1" stroke-width="1.6" stroke-linecap="round"/><circle cx="-58" cy="-40" r="2.2" fill="#fff"/>`) },
    { id: "shadow", ...drawn([8, 45, 38, 10], `<ellipse cx="27" cy="50" rx="17" ry="2.6" fill-opacity=".34"/>`) },
    { id: "prop", origin: [26, 48], ...drawn([4, 0, 44, 54], PROP) },
  ],
  start: "level0", states: Object.fromEntries(levels),
  acts: Object.fromEntries(LYING.flatMap((_, n) => [[`shake${n}`, shake(n)], [`star${n}`, starred(n)]])),
  lean: true, live: snowfall({ globe: "snow", felt: "felt" }), cooldown: 0, keepsTap: true,
};

// the lights

const LIT = ["#ff5a48", "#4fe08a", "#ffd052", "#5fd0ff", "#fff0d0"];
const lamp = ([x, y]: readonly number[], n: number, [halo, core]: readonly [number, number]) => {
  const colour = LIT[n % LIT.length];
  return `${radial(`h${n}`, [[0, colour, 0.6], [0.4, colour, 0.26], [1, colour, 0]])}<circle cx="${x}" cy="${y}" r="${halo}" fill="url(#h${n})"/><circle cx="${x}" cy="${y}" r="${core}" fill="${colour}"/>`;
};
const about = ([x, y]: readonly number[], r: number): Box => [x - r, y - r, 2 * r, 2 * r];
/** The wreath's twelve, clockwise from the top, as they light: from the right. */
const WREATH = Array.from({ length: 12 }, (_, n) => { const a = (n * Math.PI) / 6; return [Number((84 * Math.sin(a)).toFixed(1)), Number((-84 * Math.cos(a)).toFixed(1))]; });
const ORDER = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 0, 1];
/** Up each pine. */
const UP: Readonly<Record<WindowId, readonly (readonly [number, number])[]>> = {
  "window-tl": [[-7.5, 13.6], [6.5, 11.2], [-4.5, 4.0], [5.0, 0.8], [-1.5, -6.4], [0.5, -14.4]],
  "window-tr": [[-6.2, 14.1], [7.2, 11.9], [-3.3, 5.2], [5.8, 2.2], [-0.4, -4.4], [1.5, -11.8]],
  "window-br": [[-7.5, 13.6], [6.5, 11.2], [-4.5, 4.0], [5.0, 0.8], [-1.5, -6.4], [0.5, -14.4]],
  "window-bl": [[-7.9, 14.2], [5.0, 12.1], [-5.1, 5.6], [3.6, 2.7], [-2.4, -3.8], [-0.5, -11.0]],
};
const HUNG = [[5, 13.8], [12.5, 18.8], [20, 20.6], [27.5, 18.8], [35, 13.8]] as const;
const wire = `<g fill="none" stroke-linecap="round">${rope("M0 2Q20 24 40 2")}</g><ellipse cx="6" cy="5.4" rx="4" ry="1.7" fill="#68768a"/><ellipse cx="33" cy="6" rx="3.4" ry="1.5" fill="#68768a"/>`
  + HUNG.map(([x, y], n) => `<rect x="${x - 1.4}" y="${y - 5.4}" width="2.8" height="2.6" rx=".8" fill="#1a2030"/><circle cx="${x}" cy="${y}" r="3.3" fill="${BERRIES[n]}"/><path d="M${x - 2} ${y - 1}a2.4 2.4 0 0 1 2.2 -1.6" fill="none" stroke="#fff" stroke-opacity=".35" stroke-width=".8"/>`).join("");
const IDS = [...HUNG.map((_, n) => `hung${n}`), ...WREATH.map((_, n) => `bulb${n}`), ...WINDOWS.map((at) => `up-${at}`)];
const sway: Row[] = [[0, "translateY(0px)"], [100, "translateY(3px)"], [200, "translateY(0px)"]];
const each = (all: readonly unknown[], rows: (n: number) => [string, Row[]]) => Object.fromEntries(all.map((_, n) => rows(n)));
const light: Act = { ms: 1700, rows: { wire: sway,
  ...each(HUNG, (n) => [`hung${n}`, fade(150 + 90 * n, 120)]), ...each(ORDER, (n) => [`bulb${ORDER[n]}`, fade(700 + 70 * n, 130)]),
  // the pines light behind whatever comes next
  ...each(WINDOWS, (n) => [`up-${WINDOWS[n]}`, fade(1650 + 260 * n, 160)]) } };
const douse: Act = { ms: 1400, rows: { wire: sway,
  ...each(HUNG, (n) => [`hung${n}`, fadeOut(950 + 70 * (4 - n), 120)]), ...each(ORDER, (n) => [`bulb${ORDER[n]}`, fadeOut(250 + 50 * n, 120)]), ...each(WINDOWS, (n) => [`up-${WINDOWS[n]}`, fadeOut(60 * n, 120)]) } };
const lights: Widget = {
  slot: "E", names: { en: "Lights", zh: "彩灯", hant: "彩燈" },
  parts: [
    // they turn with the globe
    { id: "bulbs", at: "centre", box: BALL, parts: WREATH.map((at, n): Part => ({ id: `bulb${n}`, ...drawn(about(at, 15), `${lamp(at, n, [15, 5.4])}<circle cx="${at[0] - 1.2}" cy="${at[1] - 1.4}" r="2" fill="#fff" fill-opacity=".9"/>`) })) },
    ...WINDOWS.map((at, k): Part => ({ id: `up-${at}`, at, ...drawn(WINDOW, UP[at].map((p, n) => lamp(p, n + k, [7, 2.4])).join("")) })),
    { id: "garland", ...drawn([-110, 0, 190, 16], swags(-106, -4, 4) + swags(44, 74, 4)) },
    { id: "wire", ...drawn([-4, 0, 48, 28], wire), parts: HUNG.map((at, n): Part => ({ id: `hung${n}`, ...drawn(about(at, 10), `${lamp(at, n, [10, 3.3])}<circle cx="${at[0] - 0.8}" cy="${at[1] - 1}" r="1.3" fill="#fff" fill-opacity=".85"/>`) })) },
  ],
  start: "dark",
  states: {
    dark: { pose: Object.fromEntries(IDS.map((id) => [id, { opacity: 0 }])), on: { tap: { act: "light", to: "lit" }, won: { act: "light", to: "lit" } } },
    lit: { pose: {}, on: { tap: { act: "douse", to: "dark" }, deal: { act: "douse", to: "dark" } } },
  },
  acts: { light, douse },
  cooldown: 300,
};

const art: BoardArt = {
  still: [
    { at: "centre", ...drawn([-259, -106, 518, 218], mat) },
    { at: "centre", ...drawn(MAN, snowman), hop: { id: "prop-snowman", foot: [-208, -64], up: 6, over: "R/snowmanTop" } },
    ...WINDOWS.map((at): Still => {
      const [shadow, pine] = apart(PINES[at], standing).map((half) => drawn(WINDOW, half));
      return { at, ...pine, hop: { id: at, foot: [0, 21], up: 5, shadow: shadow.src } };
    }),
    { at: "top", ...drawn([-128, 0, 78, 16], swags(-124, -54, 3)) },
  ],
  // the wreath's lights lie over the globe
  widgets: [globe, lights],
};
export default art;
