// New Year Courtyard: a carved lacquer tray with 春 in the middle and, round
// it, a wheel of eight petals and eight lanterns, on red silk. A window's
// lattice of light lies across the table, faint until the three lanterns in the
// corner are lit: they bring it up and light the centre, one lantern after another,
// then the four props and the gilding of the corners. The string of firecrackers
// sets the wheel turning, lit or dark, as it is, and its paper stays on the table
// until the next string or the next deal.
// The centre is drawn about the middle of the trick cross, (0, 0). Its 春 is the outline
// of Noto Serif SC Black (NOTO_SERIF_SC_LICENSE.txt).
import { ball, drawn, radial, round } from "../drawing";
import { fade, fadeOut, heldAt, move, scale, turn } from "../moves";
import { LIT_IDS, PAPER_LIGHT, goDark, lightUp, litProps, windowProp } from "./lit";
import type { Act, BoardArt, Box, Part, Pose, Row, Step, Widget } from "../types";
import bigLitSrc from "./newyear/big_lit.webp";
import bigSilkSrc from "./newyear/big_silk.webp";
import cornerSrc from "./newyear/corner.webp";
import discSrc from "./newyear/disc.webp";
import discLitSrc from "./newyear/disc_lit.webp";
import groundSrc from "./newyear/ground.webp";
import heartSrc from "./newyear/heart.webp";
import heartLitSrc from "./newyear/heart_lit.webp";
import petal0 from "./newyear/petal0.webp";
import petal1 from "./newyear/petal1.webp";
import petal2 from "./newyear/petal2.webp";
import petal3 from "./newyear/petal3.webp";
import petal4 from "./newyear/petal4.webp";
import petal5 from "./newyear/petal5.webp";
import petal6 from "./newyear/petal6.webp";
import petal7 from "./newyear/petal7.webp";
import ringSrc from "./newyear/ring_lit.webp";
import scrap0 from "./newyear/scrap0.webp";
import scrap1 from "./newyear/scrap1.webp";
import scrap2 from "./newyear/scrap2.webp";
import scrap3 from "./newyear/scrap3.webp";
import scrap4 from "./newyear/scrap4.webp";
import scrap5 from "./newyear/scrap5.webp";
import scrap6 from "./newyear/scrap6.webp";
import scrap7 from "./newyear/scrap7.webp";
import "./newyear/newyear.css";
import shineSrc from "./newyear/shine.webp";
import shineLargeSrc from "./newyear/shine_tablet.webp";
import wheelSrc from "./newyear/wheel.webp";

const GOLD = "#e0b050";
const EIGHT = [0, 1, 2, 3, 4, 5, 6, 7];
const ink = (color: string, width: number, opacity: number) =>
  `fill="none" stroke="${color}" stroke-opacity="${opacity}" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round"`;
const gold = (width: number, opacity = 0.55) => ink(GOLD, width, opacity);

/** How bright the lattice lies with the lanterns out, as a share of how bright it is with them lit. */
export const LIGHT_AT_REST = 0.45;

// the centre: every picture of it is painted, about its own middle

const WHEEL: Box = round(112);
const BOSS: Box = round(32);
/** The ring's lanterns, clockwise from the upper right. */
const RING = EIGHT.map((n) => {
  const a = (Math.PI / 4) * (n + 1);
  return [Number((89 * Math.sin(a)).toFixed(1)), Number((-89 * Math.cos(a)).toFixed(1))] as const;
});
/** The play each of the ring's lanterns lies beside, by its place in the ring. */
const BESIDE: Readonly<Partial<Record<number, NonNullable<Part["beside"]>>>> = { 6: "top wide", 7: "top", 0: "top wide", 2: "yours wide", 3: "yours", 4: "yours wide" };
const PETALS = [petal0, petal1, petal2, petal3, petal4, petal5, petal6, petal7];
/** The middle of each lit petal, clockwise from the top, on a whole px of its picture (3 to a unit), where it was cut from. */
const PETAL_AT = EIGHT.map((n) => [Math.sin((Math.PI / 4) * n), -Math.cos((Math.PI / 4) * n)].map((v) => Math.round(156 * v) / 3));

// the rest of the mat

/** A corner's gilding: how bright, then how much the lanterns add over it, and which way the picture is turned. */
const GILT = [["tl", 0.5, 1, [1, 1]], ["tr", 0.5, 1, [-1, 1]], ["br", 0.28, 0.45, [-1, -1]], ["bl", 0.28, 0.45, [1, -1]]] as const;
const gilding = GILT.map(([at, dim, , flip]) => ({ at, opacity: dim, src: cornerSrc, flip, box: [flip[0] > 0 ? 0 : -60, flip[1] > 0 ? 0 : -60, 60, 60] as const }));
const LIT_GILT = GILT.map(([at]) => `gilt-${at}`);
/** The lattice of light, in the zone's px: wider than the zone, with gaps where the seats' names stand through the deal and in
 *  play, and dimmer about the plays. A larger table's names are cards, taller and further in, so its gaps are its own. */
const SHINE: Box = [-163, -44, 844, 300];
const SHINE_LARGE: Box = [-85, 0, 690, 218];

const isShade = (shape: string) => shape.includes(`fill="#45090f" fill-opacity=".55"`);
const orange = ([x, y]: readonly number[], r: number, body: string) =>
  `<ellipse cx="${x + 2.5}" cy="${y + 3.5}" rx="${r}" ry="${r * 0.95}" fill="#45090f" fill-opacity=".55"/><circle cx="${x}" cy="${y}" r="${r}" fill="#8f4f16"/>${body}<circle cx="${x + 1}" cy="${y - 2}" r="1.2" fill="#36582a"/>`;
const oranges = orange([-7, 2], 12, `<path d="M-17.4 2a10.4 10.4 0 0 1 11 -10.2a15 15 0 0 0 -8.6 11.6Z" fill="#ab631b"/><path d="M4 3a11 11 0 0 1 -12 10a16 16 0 0 0 10 -9Z" fill="#693a12"/>`)
  + orange([9, -3], 10, `<path d="M.6 -3a8.4 8.4 0 0 1 9 -8.2a13 13 0 0 0 -6.6 9.6Z" fill="#ab631b"/><path d="M18 -2a9 9 0 0 1 -10 8a14 14 0 0 0 8 -7Z" fill="#693a12"/>`)
  + `<path d="M9 -6C7.6 -11 14.5 -15.3 20.3 -12.5C19.7 -6.1 12.7 -2.3 9 -6Z" fill="#4f7a3a"/><path d="M9 -6l10 -6" stroke="#36582a" stroke-width=".8"/>`;
const envelope = `<g transform="rotate(14)"><rect x="-11" y="-17" width="26" height="38" rx="3" fill="#45090f" fill-opacity=".55"/><rect x="-13" y="-20" width="26" height="38" rx="3" fill="#86201c"/><path d="M-13 -17q0 -3 3 -3h20q3 0 3 3v6q-13 9 -26 0Z" fill="#a8301a"/><rect x="8" y="-11" width="5" height="29" fill="#5e1014"/><path d="M0 -5l7 7l-7 7l-7 -7Z" ${gold(1.2)}/><circle cy="-12" r="2" fill="${GOLD}" fill-opacity=".6"/></g>`;
/** A blossom about (x, y), petals of `r` out at `reach`: lit from the left, dark hearts on the right; `lit`, with a glow about its own heart. */
const bloom = (lit: boolean) => (x: number, y: number, r: number, reach: number) => {
  const petalAt = (n: number, [out, size, by]: readonly [number, number, number], fill: string) => {
    const a = (2 * Math.PI * n) / 5;
    return `<circle cx="${(x + out * Math.sin(a) + by * 0.7).toFixed(1)}" cy="${(y - out * Math.cos(a) + by).toFixed(1)}" r="${size.toFixed(1)}" ${fill}/>`;
  };
  const five = [0, 1, 2, 3, 4];
  return five.map((n) => petalAt(n, [reach, r, 2], `fill="#45090f" fill-opacity=".55"`)).join("")
    + five.map((n) => petalAt(n, [reach, r, 0], `fill="${n < 3 ? "#8c4460" : "#ae5977"}"`)).join("")
    + [1, 2].map((n) => petalAt(n, [r, r * 0.4, 0], `fill="#643048"`)).join("")
    + (lit ? `<circle cx="${x}" cy="${y}" r="${(r * 1.763).toFixed(1)}" fill="url(#heart)"/>` : "")
    + `<circle cx="${x}" cy="${y}" r="${(r * 0.43).toFixed(1)}" fill="${GOLD}" fill-opacity=".7"/>`;
};
const branch = (flower: ReturnType<typeof bloom>) => `<path d="M-24 14Q-6 8 4 -4T24 -16M-2 3Q6 10 18 10" fill="none" stroke="#4a2a22" stroke-width="2.6" stroke-linecap="round"/>`
  + flower(-10, 4, 4.2, 4.4) + flower(12, -9, 3.7, 3.85) + flower(16, 11, 3.2, 3.35);
const coin = ([x, y]: readonly number[], r: number, inner: number, shine: string) =>
  `<circle cx="${x + 2.2}" cy="${y + 3.2}" r="${r}" fill="#45090f" fill-opacity=".55"/><circle cx="${x}" cy="${y}" r="${r}" fill="#80682c"/><circle cx="${x}" cy="${y}" r="${inner}" fill="none" stroke="#5a491f" stroke-width="1.2"/>`
  + `<path d="${shine}" fill="none" stroke="#8a7130" stroke-width="1.8" stroke-linecap="round"/><rect x="${x - 3}" y="${y - 3}" width="6" height="6" fill="#45090f"/><path d="M${x - 3} ${y + 3}v-6h6" fill="none" stroke="#5a491f" stroke-width=".9"/>`;
const coins = coin([-7, -3], 12.5, 9.9, "M-18.1 -4a11.1 11.1 0 0 1 11.5 -10.3") + coin([9, 5], 11, 8.4, "M-.6 4a9.6 9.6 0 0 1 10 -8.8");

/** The four lit from within: amber through the persimmons' skin, the envelope's paper round its seal,
 *  the coins from the square hole outward, each blossom from its heart. */
const lit = litProps({
  "window-tl": { body: oranges, light: radial("skin", [[0, "#fff3c4"], [0.4, "#ffbd4a"], [1, "#e9801f"]]),
    colours: { "#8f4f16": "url(#skin)", "#ab631b": "#ffd98a", "#693a12": "#d9701a", "#36582a": "#5c8a3c", "#4f7a3a": "#7fae4e" } },
  "window-tr": { body: envelope, light: radial("sheet", [[0, "#ffc48a"], [0.4, "#f25a34"], [1, "#b52a20"]], [0.5, 0.42, 0.72]),
    colours: { "#86201c": "url(#sheet)", "#a8301a": "#f2673c", "#5e1014": "#93201a", [GOLD]: "#fff3b0" } },
  "window-br": { body: coins, light: radial("metal", [[0, "#fffbe0"], [0.3, "#ffe37a"], [0.7, "#f2b436"], [1, "#cc8e1e"]]),
    colours: { "#80682c": "url(#metal)", "#5a491f": "#b8801c", "#8a7130": "#ffe9a0" } },
  "window-bl": { body: branch(bloom(true)), light: radial("heart", [[0, "#fff8d8", 0.95], [0.45, "#ffd9b0", 0.55], [1, "#ffb0c8", 0]]),
    colours: { "#8c4460": "#f58ab0", "#ae5977": "#ffa8c8", "#643048": "#c8507c", [GOLD]: "#fff6c8" } },
}, isShade);

// the lanterns in the corner

const RED_SILK = ball("silk", ["#ff8272", "#e2474a", "#b3212b", "#6d0f1c"]);
const small = (x: number) => `<rect x="${x - 2.5}" y="-2.5" width="5" height="1.6" fill="#3a2026"/><ellipse cx="${x}" cy="4" rx="5" ry="6" fill="url(#silk)"/><path d="M${x} -2V10" stroke="#f2d27c" stroke-opacity=".5" stroke-width=".6"/><rect x="${x - 2}" y="9.6" width="4" height="1.4" fill="#3a2026"/><path d="M${x - 0.7} 11h1.4l.4 4h-2.2z" fill="#b3212b"/>`;
const smallLit = (id: string, x: number): Part => ({ id, ...drawn([x - 6, -3, 12, 14], `${PAPER_LIGHT}<ellipse cx="${x}" cy="4" rx="5" ry="6" fill="url(#paper)"/><path d="M${x} -2V10" stroke="#ffe9a8" stroke-opacity=".6" stroke-width=".6"/>`) });
/** The big lantern between its cord and its tassel. */
const BIG: Box = [4, 0, 44, 36];
const CAPS = `<rect x="18" y="1" width="16" height="4" rx="1.5" fill="#3a2026"/><rect x="19" y="31" width="14" height="4" rx="1.5" fill="#3a2026"/>`;
/** The cords the three hang by, from the table's top edge, this far above the slot. */
const EDGE = -46;
const cords = [-10, 66].map((x) => `<path d="M${x} ${EDGE - 4}V-2" stroke="#3a2026"/>`).join("")
  + `<path d="M26 ${EDGE - 4}V2" stroke="#2a1a1a" stroke-width="2.6"/><path d="M25.4 ${EDGE - 4}V2" stroke="#4a2e2a" stroke-width=".8"/><circle cx="26" cy="${EDGE + 1.5}" r="2.6" fill="#c9a04a"/>`;

const on = (id: string, src: string, box: Box): Part => ({ id, at: "centre", box, src });
const centreLights: Part[] = [
  // the window's light lies over the tray and under what stands in it
  { id: "shine", at: "zone", box: SHINE, src: shineSrc, large: { box: SHINE_LARGE, src: shineLargeSrc } },
  ...gilding.map(({ at, box, src, flip }): Part => ({ id: `gilt-${at}`, at, box, src, flip })),
  { id: "rim", at: "centre", ...drawn(round(106), `${radial("rim", [[0, "#ffc878", 0], [0.815, "#ffc878", 0], [0.905, "#ffc878", 0.22], [1, "#ffc878", 0]])}<circle r="106" fill="url(#rim)"/>`) },
  on("floor", discLitSrc, round(98)),
  { id: "wheel", at: "centre", box: WHEEL, parts: [
    { id: "unlit", box: WHEEL, src: wheelSrc },
    ...PETAL_AT.map(([x, y], n): Part => ({ id: `petal${n}`, box: [x - 24, y - 24, 48, 48], src: PETALS[n] })),
    ...RING.map(([x, y], n): Part => ({ id: `ring${n}`, box: [x - 11, y - 11, 22, 28], src: ringSrc, ...(BESIDE[n] ? { beside: BESIDE[n] } : {}) })),
  ] },
  on("roundel", heartLitSrc, BOSS),
];
const LIGHTS = ["rim", "floor", ...EIGHT.map((n) => `petal${n}`), ...EIGHT.map((n) => `ring${n}`), "roundel", "lit", "left", "right", ...LIT_IDS, ...LIT_GILT];
const DARK: Pose = { ...Object.fromEntries(LIGHTS.map((id) => [id, { opacity: 0 }])), shine: { opacity: LIGHT_AT_REST } };
const GILDED: Pose = Object.fromEntries(GILT.map(([at, , more]) => [`gilt-${at}`, { opacity: more }]));
const swing: Row[] = [[0, turn(0)], [200, turn(5)], [480, turn(-3)], [800, turn(0)]];
const light: Act = { ms: 1700, rows: {
  lantern: swing, lit: fade(0, 250), left: fade(250, 250), right: fade(500, 250),
  ...Object.fromEntries(EIGHT.map((n) => [`ring${n}`, fade(350 + 80 * n, 150)])),
  ...Object.fromEntries(EIGHT.map((n) => [`petal${n}`, fade(1200 + 40 * n, 160)])),
  roundel: fade(1040, 160), floor: fade(1150, 350), rim: fade(1400, 250),
  // the lattice falls across the table as the big lantern comes on
  shine: fade(150, 900, LIGHT_AT_REST, 1),
  // the props light behind whatever comes next, and each corner's gilding after its prop
  ...lightUp(1750, 210, 300), ...Object.fromEntries(GILT.map(([at, , more], n) => [`gilt-${at}`, fade(1840 + 210 * n, 320, 0, more)])) } };
const douse: Act = { ms: 1500, rows: {
  lantern: swing, right: fadeOut(1050, 150), left: fadeOut(1150, 150), lit: fadeOut(1250, 250),
  ...Object.fromEntries(EIGHT.map((n) => [`ring${n}`, fadeOut(600 + 55 * n, 130)])),
  ...Object.fromEntries(EIGHT.map((n) => [`petal${n}`, fadeOut(100 + 35 * n, 140)])),
  rim: fadeOut(0, 200), floor: fadeOut(100, 300), roundel: fadeOut(520, 140), shine: fade(1000, 450, 1, LIGHT_AT_REST),
  ...goDark(50, 160), ...Object.fromEntries(GILT.map(([at, , more], n) => [`gilt-${at}`, fade(60 * n, 220, more, 0)])) } };
/** Two whole turns, fast first with a long ease out, a little past and back: it rests as it was. */
const spin: Act = { ms: 2600, ease: "cubic-bezier(0.12, 0.7, 0.2, 1)", rows: { wheel: [[0, turn(0)], [2150, turn(732)], [2600, turn(720)]] } };
const lanterns: Widget = {
  slot: "R", names: { en: "Lanterns", zh: "灯笼", hant: "燈籠" }, heroCentre: true,
  parts: [
    ...centreLights, ...lit,
    { id: "cords", ...drawn([-18, EDGE - 4, 104, 22 - EDGE], RED_SILK + cords + small(-10) + small(66)) },
    smallLit("left", -10), smallLit("right", 66),
    { id: "lantern", origin: [26, 0], ...drawn([4, -8, 44, 56], `<path d="M26 -8V4" stroke="#3a2026" stroke-width="1.2"/><circle cx="26" cy="36.5" r="1.6" fill="#b3212b"/><path d="M24.5 37h3l1 9h-5z" fill="#b3212b"/>`),
      parts: [{ id: "silk", box: BIG, src: bigSilkSrc }, { id: "lit", box: BIG, src: bigLitSrc }, { id: "caps", ...drawn(BIG, CAPS) }] },
  ],
  start: "dark",
  festive: "lit",
  states: {
    dark: { pose: DARK, on: { tap: { act: "light", to: "lit" }, won: { act: "light", to: "lit" }, sparked: { act: "spin", to: "dark" } } },
    lit: { pose: GILDED, on: { tap: { act: "douse", to: "dark" }, deal: { act: "douse", to: "dark" }, sparked: { act: "spin", to: "lit" } } },
  },
  acts: { light, douse, spin },
  cooldown: 300,
};

// the string of firecrackers

const STRING = "M22 -9V1.8L14.8 21.6L29.2 36L14.8 50.4L29.2 64.8L25.6 75.6";
/** The crackers, top to bottom, and which way each leans. */
const CRACKERS = [[14.8, 21.6, -28], [29.2, 36, 28], [14.8, 50.4, -28], [29.2, 64.8, 28]] as const;
const [TOP, FOOT] = [[22, 1.8], [29.2, 64.8]] as const;
/** Four pops 334 ms apart, under three a second; the last one's spark lands on 春 at `HIT` and sets the wheel turning. */
const popAt = (n: number) => 40 + 334 * n;
const HIT = popAt(3) + 170;
const END = 2750;
const cracker = `<rect x="-3" y="-5.5" width="6" height="11" rx="1" fill="#c22a2f"/><rect x="-3" y="-5.5" width="2" height="11" rx="1" fill="#e2474a"/><path d="M-3 -3.6h6M-3 3.6h6" stroke="#f2c14e" stroke-opacity=".85" stroke-width=".8"/>`;
const star = Array.from({ length: 16 }, (_, i) => [i % 2 ? 4.2 : 10, (Math.PI * i) / 8]).map(([r, a]) => `${(r * Math.sin(a)).toFixed(1)} ${(-r * Math.cos(a)).toFixed(1)}`).join("L");
const burst = `<path d="M${star}Z" fill="#fff7d6"/>${Array.from({ length: 7 }, (_, i) => {
  const a = (2 * Math.PI * i) / 7 + 0.4;
  const r = 17 - (i % 2) * 3;
  return `<g transform="translate(${(r * Math.sin(a)).toFixed(1)} ${(-r * Math.cos(a)).toFixed(1)}) rotate(${Math.round(a * 57 + 30)})"><rect x="-2.4" y="-1.6" width="4.8" height="3.2" rx=".6" fill="${i % 2 ? "#f2c14e" : "#e2474a"}"/></g>`;
}).join("")}`;
const about = ([x, y]: readonly [number, number], r: number): Box => [x - r, y - r, 2 * r, 2 * r];
const placed = ([x, y]: readonly [number, number], body: string) => `<g transform="translate(${x} ${y})">${body}</g>`;
const dot = (r: number, halo: number) => `${radial("spark", [[0, "#fff7d6", 0.7], [1, "#fff7d6", 0]])}<circle r="${halo}" fill="url(#spark)"/><circle r="${r}" fill="#fff7d6"/>`;
type Place = readonly [x: number, y: number, turn: number];
/** Where the paper of one string comes to rest, clear of the props and the corners, and of the next one's: so no two strings
 *  leave the same litter. The first two scraps fall from the first two bangs, the next two show either side of 春 between the
 *  top and bottom plays, and the rest are flung out by the wheel. */
const LITTER: readonly Place[] = [[109.6, -56.1, -10], [117.4, -46.6, 301], [-114.8, -3.4, -72], [115.9, 8.6, -113], [152.2, -10.6, 353], [-109.3, -67.2, -235], [104.2, -11.3, 522], [-112, -37.9, -323], [105.5, -35.8, -447], [-184.6, -97.7, 574], [104.9, -74.3, -584], [-181.8, -63.1, 286], [111.4, -34.1, -527], [-115.4, -48, -493]];
const NEXT_LITTER: readonly Place[] = [[157.3, -56.9, -92], [131, -50.1, -100], [-113.8, -5.2, -278], [129.8, -2.4, -43], [125.6, -36.6, -299], [-104.5, 67.2, -318], [107.6, 23.2, 374], [-112.1, 46.3, -388], [105.6, 23.9, 364], [-106.2, -63.9, 567], [175.1, -49, 366], [-110.7, 69.6, -597], [104, 33.5, -411], [-149.3, -97.8, -264]];
const NEAR = 2;
const PAPERS = [scrap0, scrap1, scrap2, scrap3, scrap4, scrap5, scrap6, scrap7];
const SIZES = [1.1, 0.66, 1.18, 0.78, 1, 0.72, 0.95, 0.84];
const scraps = LITTER.map((_, i): Part => on(`scrap${i}`, PAPERS[(i * 3 + 1) % 8], round(8)));
const lie = (i: number, [x, y, a]: Place) => `${move(x, y, a)} ${scale(SIZES[i % 8])}`;
const lying = (litter: readonly Place[]): Pose => Object.fromEntries(litter.map((at, i) => [`scrap${i}`, { transform: lie(i, at), opacity: 1 }]));

const spent: Act["rows"] = {
  string: [[0, turn(0)], [150, turn(3)], [420, turn(-3)], [720, turn(2.5)], [1040, turn(-1.5)], [1300, turn(0)]],
  ...Object.fromEntries(CRACKERS.flatMap((_, n) => {
    const t = popAt(n);
    return [
      [`cracker${n}`, [[0, scale(1)], [t, scale(1)], [t + 100, scale(1.45)], [t + 240, scale(0)], [END - 350, scale(0)], [END - 100, scale(1)]]],
      [`burst${n}`, [[0, scale(0.3), 0], [t + 40, scale(0.3), 0], [t + 80, scale(0.75), 1], [t + 200, scale(1.15), 1], [t + 330, scale(1.4), 0]]],
    ] satisfies [string, Row[]][];
  })),
  fuse: [[0, move(0, 0), 1], ...CRACKERS.map(([x, y], n): Row => [popAt(n), move(x - TOP[0], y - TOP[1]), 1]), [popAt(3) + 30, move(FOOT[0] - TOP[0], FOOT[1] - TOP[1]), 0]],
};
const held = heldAt(spent, HIT + 450, 1000);
const spark: Act["rows"][string] = ({ centre: [cx, cy] }) => {
  const there = move(cx - FOOT[0], cy - FOOT[1]);
  return [[0, move(0, 0), 0], [popAt(3) + 40, move(0, 0), 0], [popAt(3) + 60, move(0, 0), 1], [HIT, there, 1], [HIT + 50, there, 0]];
};
/** What lies there already goes as the next string does: what fell beside it at once, the rest with the first three bangs. */
function blown(i: number, [x, y, a]: Place): Row[] {
  const was = lie(i, [x, y, a]);
  if (i < NEAR) return [[0, was, 1, "ease-out"], [90, lie(i, [x + 4, y + 7, a + 24]), 0]];
  const t = popAt(i % 3);
  return [[0, was, 1], [t + 20, was, 1, "ease-out"], [t + 300, lie(i, [x * 1.1 - 14, y * 1.1 + 10, a + 70]), 0]];
}
/** One scrap thrown from the string by the bang that tore it. */
const torn = (i: number, to: Place, gone: Row[]): Act["rows"][string] => ({ centre: [cx, cy] }) => {
  const [x, y] = CRACKERS[i];
  const from = lie(i, [x - cx, y - cy, 0]);
  const t = popAt(i) + 70;
  return [...(gone.length ? gone : [[0, from, 0] as const]), [t, from, 0], [t + 30, from, 1, "cubic-bezier(.2, .7, .3, 1)"], [t + 460, lie(i, to), 1]];
};
/** One flung from 春 as the wheel turns: out along a curve, and down. */
function flung(i: number, to: Place, gone: Row[]): Row[] {
  const [x, y, a] = to;
  const from = lie(i, [0, 0, 0]);
  const t = HIT + 20 + 15 * (i % 4);
  const [cos, sin] = [Math.cos(-0.42) / 2, Math.sin(-0.42) / 2];
  return [...(gone.length ? gone : [[0, from, 0] as const]), [t, from, 0], [t + 40, from, 1, "linear"],
    [t + 250, lie(i, [x * cos - y * sin, x * sin + y * cos, a * 0.45]), 1, "cubic-bezier(.2, .65, .3, 1)"], [t + 840, lie(i, to), 1]];
}
/** One string going off, from the paper lying as `from`, or none, to lying as `to`. */
const goes = (from: readonly Place[] | null, to: readonly Place[]): Act => ({
  ms: END,
  still: { ...held, pose: { ...held.pose, spark: { opacity: 0 }, ...lying(to) } },
  rows: { ...spent, spark, ...Object.fromEntries(to.map((at, i) => [`scrap${i}`, (i < NEAR ? torn : flung)(i, at, from ? blown(i, from[i]) : [])])) },
});
/** A new deal: the paper fades, drifting a little way off. */
const swept = (litter: readonly Place[]): Act => ({ ms: 450, rows: Object.fromEntries(litter.map(([x, y, a], i) => {
  const was = lie(i, [x, y, a]);
  return [`scrap${i}`, [[0, was, 1], [40 * (i % 5), was, 1, "ease-in"], [40 * (i % 5) + 260, lie(i, [x * 1.04, y * 1.04 + 3, a + 12]), 0]]];
})) });
const UNSEEN: Pose = Object.fromEntries(["fuse", "spark", ...CRACKERS.map((_, n) => `burst${n}`)].map((id) => [id, { opacity: 0 }]));
const off = (act: string, to: string): { tap: Step; won: Step } => {
  const step: Step = { act, to, sparks: [{ to: "R", at: HIT }] };
  return { tap: step, won: { ...step, passing: true } };
};
const firecrackers: Widget = {
  slot: "E", names: { en: "Firecrackers", zh: "鞭炮", hant: "鞭炮" }, plays: ["centre"],
  // beside the centre art, on the widest free column on that side, and clear of the lanterns on an
  // upright iPad, where that column is gone; its cord runs up to the table's edge
  spot: { side: "centre", x: 180, inFrom: 100, y: 45, draw: [44, 76], hit: [56, 90], spark: [49, 28], solid: true },
  parts: [
    ...scraps,
    { id: "string", origin: TOP, ...drawn([0, -10, 44, 88], `<circle cx="22" cy=".8" r="2.4" fill="#8a6a3a"/><path d="${STRING}" stroke="#5e0d18" stroke-width="2" fill="none" stroke-linejoin="round"/>`),
      parts: CRACKERS.map(([x, y, lean], n) => ({ id: `cracker${n}`, ...drawn(about([x, y], 13), placed([x, y], `<g transform="rotate(${lean}) scale(1.8)">${cracker}</g>`)) })) },
    ...CRACKERS.map(([x, y], n) => ({ id: `burst${n}`, ...drawn(about([x, y], 22), placed([x, y], burst)) })),
    { id: "fuse", ...drawn(about(TOP, 7), placed(TOP, dot(2.2, 6))) },
    { id: "spark", ...drawn(about(FOOT, 8), placed(FOOT, dot(2.6, 7.5))) },
  ],
  start: "hung",
  states: {
    hung: { pose: { ...UNSEEN, ...Object.fromEntries(scraps.map(({ id }) => [id, { opacity: 0 }])) }, on: off("go", "littered") },
    littered: { pose: { ...UNSEEN, ...lying(LITTER) }, on: { ...off("again", "relittered"), deal: { act: "sweep", to: "hung" } } },
    relittered: { pose: { ...UNSEEN, ...lying(NEXT_LITTER) }, on: { ...off("once", "littered"), deal: { act: "sweepNext", to: "hung" } } },
  },
  acts: { go: goes(null, LITTER), again: goes(LITTER, NEXT_LITTER), once: goes(NEXT_LITTER, LITTER), sweep: swept(LITTER), sweepNext: swept(NEXT_LITTER) },
  cooldown: 1200,
};

const art: BoardArt = {
  // the silk's twill, finer than a picture could keep it, over its slow sheen
  ground: `repeating-linear-gradient(45deg, rgba(255, 214, 196, 0.05) 0 0.7px, rgba(30, 0, 6, 0.06) 0.7px 1.4px, transparent 1.4px 2.1px), url("${groundSrc}") 50% 0 / 256px 256px`,
  still: [
    { at: "centre", box: round(106), src: discSrc }, { at: "centre", box: BOSS, src: heartSrc },
    ...gilding,
    windowProp("window-tl", oranges, isShade, [11, 7]), windowProp("window-tr", envelope, isShade, [15, 7]),
    windowProp("window-bl", branch(bloom(false)), isShade, [12, 7]), windowProp("window-br", coins, isShade, [12, 8]),
  ],
  // the paper flies over the wheel and lies on whatever is there, so the lanterns are drawn first
  widgets: [lanterns, firecrackers],
};
export default art;
