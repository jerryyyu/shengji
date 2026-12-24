// Teahouse: a celadon tray with a bowl on it, a clay pot, a caged bird and four
// things to drink from. The pot pours: the bowl fills and lights from within,
// the light runs out through the cracks in the glaze, and the four take tea in
// turn, as a host goes round. It stays so until the pot is tapped again. The
// bird flies down to the upper right cup, drinks twice and goes home.
// The centre is drawn about the middle of the trick cross, (0, 0).
// Nothing here takes a colour from the mat: that is all in palettes.ts.
import { downward, drawn, radial, radialAt } from "../drawing";
import { fade, fadeOut, scale, turn } from "../moves";
import { WINDOW_BOX } from "../slots";
import type { Act, BoardArt, Box, Part, Place, Pose, Row, Still, Widget, WindowId } from "../types";
import traySrc from "./teahouse/tray.webp";
import vein0 from "./teahouse/vein0.webp";
import vein1 from "./teahouse/vein1.webp";
import vein2 from "./teahouse/vein2.webp";
import vein3 from "./teahouse/vein3.webp";
import wispA from "./teahouse/wispa.webp";
import wispB from "./teahouse/wispb.webp";
import wispC from "./teahouse/wispc.webp";

const f = (n: number): number => Number(n.toFixed(2));
/** A linear gradient from `x1` to `x2`, in the drawing's own px. */
const across = (id: string, x1: number, x2: number, [from, middle, to]: readonly [string, string, string]): string =>
  `<linearGradient id="${id}" gradientUnits="userSpaceOnUse" x1="${x1}" y1="0" x2="${x2}" y2="0"><stop stop-color="${from}"/><stop offset=".45" stop-color="${middle}"/><stop offset="1" stop-color="${to}"/></linearGradient>`;
/** A soft shadow on the table under something about (cx, cy), `rx` by `ry` from its middle, 2 px right and 3 down of it. */
const shadow = ([cx, cy, rx, ry]: Box, dark: number): string =>
  `${radial("shade", [[0, "#000", dark], [0.72, "#000", dark * 0.94], [1, "#000", 0]])}<ellipse cx="${cx + 2}" cy="${cy + 3}" rx="${rx + 2}" ry="${ry + 1.6}" fill="url(#shade)"/>`;

// the tray and its bowl

const TRAY: Box = [-104, -104, 208, 208];
const BASIN = `<clipPath id="basin"><circle r="86.5"/></clipPath>`;
const VEINS = [vein0, vein1, vein2, vein3];
/** Warm light on the glaze round the bowl. */
const SPILL = `${BASIN}${radialAt("spill", [[0, "#ffb060", 0.36], [0.4, "#f08a3c", 0.17], [1, "#f08a3c", 0]], [0, 8, 78])}<g clip-path="url(#basin)"><circle r="90" fill="url(#spill)"/></g>`;
const RIM = `<g fill="none" stroke="#ffd094" stroke-linecap="round"><path d="M-91.5 -24A94.6 94.6 0 0 1 -18 -92.8" stroke-width="1.6"/><path d="M79 36A87 87 0 0 1 30 81.6" stroke-width="1.2" opacity=".8"/><circle r="87" stroke-width=".8" opacity=".45"/></g>`;
const TEA = `${radialAt("tea", [[0, "#a04c16"], [1, "#7a3410"]], [-4, -1, 36])}<ellipse cy=".4" rx="34.2" ry="11.6" fill="url(#tea)"/><path d="M-27 -3.4A34 11.6 0 0 1 -4 -9.6" fill="none" stroke="#f0c090" stroke-width="1.1" stroke-linecap="round" opacity=".5"/>`;
/** The bowl with its light in it: the tea hottest, the porcelain as it shines through, two petals afloat. */
const LIT = `${radialAt("tea", [[0, "#ffd08a"], [0.3, "#ffb347"], [0.74, "#e7741f"], [1, "#b9501a"]], [-3, 0, 36])}${radialAt("clay", [[0, "#ffd08a"], [0.45, "#f6a552"], [0.85, "#d07a34"], [1, "#b0602a"]], [-2, 4, 44])}${downward("wall", [[0, "#e9a25c", 0.85], [1, "#b9642a", 0.5]])}`
  + `<ellipse cy="27" rx="15" ry="4.2" fill="#9a5226"/><path d="M-40 -1C-39.5 13 -26 24.5 -15 27H15C26 24.5 39.5 13 40 -1Z" fill="url(#clay)"/><path d="M-33 9C-31 16 -24 21.5 -17 24" fill="none" stroke="#ffe2b0" stroke-width="2" stroke-linecap="round" opacity=".55"/><path d="M-38.6 6.5A40 15 0 0 0 38.6 6.5" fill="none" stroke="#c9742e" stroke-width=".9" opacity=".6"/>`
  + `<ellipse cy="-.4" rx="37.6" ry="13.3" fill="url(#wall)"/><ellipse cy=".4" rx="34.2" ry="11.6" fill="url(#tea)"/><path d="M-27 -3.4A34 11.6 0 0 1 -4 -9.6" fill="none" stroke="#fff3d0" stroke-width="1.2" stroke-linecap="round" opacity=".75"/><ellipse cy="-1" rx="39.4" ry="14.5" fill="none" stroke="#ffe2b0" opacity=".8"/>`
  + `<path d="M9 2.6q3.2 -2 5.6 0q-2.6 1.7 -5.6 0Z" fill="#fff6dc" opacity=".9"/><path d="M-15 4.2q2.4 -1.7 4.4 -.2q-2 1.5 -4.4 .2Z" fill="#fff6dc" opacity=".75"/>`;
const ripple = (k: number, [cx, cy]: readonly [number, number] = [0, 0.4]) => drawn([cx - 30 * k, cy - 11 * k, 60 * k, 22 * k],
  `<g transform="translate(${cx} ${cy}) scale(${k})" fill="none" stroke="#ffe2b0"><ellipse rx="13" ry="4.4" stroke-width=".9"/><ellipse rx="22" ry="7.4" stroke-width=".7" opacity=".7"/></g>`);

// what tea is drunk from

interface Vessel { defs: string; rest: string; tea: string; lit: string }
/** A porcelain vessel, its mouth `rx` by `ry` about (cx, y) and `deep` to its foot: as it stands, its tea, and itself lit from within. */
function vessel({ cx, y, rx, ry, deep, foot, id = "" }: { cx: number; y: number; rx: number; ry: number; deep: number; foot: number; id?: string }): Vessel {
  const body = `M${cx - rx} ${y}C${cx - rx} ${y + deep * 0.62} ${cx - foot - 1.5} ${y + deep} ${cx - foot} ${y + deep}H${cx + foot}C${cx + foot + 1.5} ${y + deep} ${cx + rx} ${y + deep * 0.62} ${cx + rx} ${y}Z`;
  const oval = (cy: number, w: number, h: number, paint: string) => `<ellipse cx="${cx}" cy="${f(cy)}" rx="${f(w)}" ry="${f(h)}" ${paint}/>`;
  const inside = (paint: string) => oval(y + ry * 0.07, rx - Math.max(0.9, rx * 0.085), ry - Math.max(0.5, ry * 0.14), paint);
  const surface = (paint: string) => oval(y + ry * 0.16, rx * 0.8, ry * 0.72, paint);
  const hot = [cx - rx * 0.1, y + ry * 0.16] as const;
  return {
    defs: across(`body${id}`, cx - rx, cx + rx, ["#e4f3ea", "#bcddcd", "#7daf9b"]) + downward(`in${id}`, [[0, "#a9d2c0"], [1, "#5f9682"]]),
    rest: oval(y + deep, foot, Math.max(1, foot * 0.28), `fill="#6a9f8c"`) + `<path d="${body}" fill="url(#body${id})"/>`
      + `<path d="M${f(cx - rx + 1.4)} ${y + 1.5}C${f(cx - rx + 1.5)} ${f(y + deep * 0.55)} ${cx - foot} ${y + deep - 1} ${cx - foot + 0.5} ${f(y + deep - 0.6)}" fill="none" stroke="#fff" stroke-width="${f(Math.max(0.8, rx * 0.11))}" stroke-linecap="round" opacity=".55"/>`
      + oval(y, rx, ry, `fill="#eef8f2"`) + inside(`fill="url(#in${id})"`),
    tea: radialAt(`tea${id}`, [[0, "#a8521a"], [1, "#7a3410"]], [...hot, rx]) + surface(`fill="url(#tea${id})"`),
    lit: radialAt(`glow${id}`, [[0, "#fff2cc", 0.98], [0.5, "#ffc978", 0.9], [1, "#ee9040", 0.55]], [cx, y + deep * 0.5, f(Math.max(rx, deep) * 1.05)]) + radialAt(`hot${id}`, [[0, "#ffe6a8"], [0.4, "#ffbc55"], [1, "#e8791f"]], [...hot, f(rx * 0.86)])
      + `<path d="${body}" fill="url(#glow${id})"/>${inside(`fill="#f2b877" opacity=".75"`)}${surface(`fill="url(#hot${id})"`)}${oval(y, rx - 0.4, ry - 0.3, `fill="none" stroke="#fff6e0" stroke-width=".7" opacity=".85"`)}`,
  };
}
const saucer = (y: number, rx: number, ry: number) => `${across("plate", -19, 19, ["#cfe8dc", "#a5cfbc", "#79ad98"])}<ellipse cy="${y + 1.2}" rx="${rx}" ry="${ry}" fill="#4f8f7c"/><ellipse cy="${y}" rx="${rx}" ry="${ry}" fill="url(#plate)"/><ellipse cy="${y + 0.3}" rx="${f(rx * 0.62)}" ry="${f(ry * 0.6)}" fill="none" stroke="#5f9785" stroke-width=".7" opacity=".7"/>`
  + `<path d="M${-rx + 1.5} ${y - 1}A${rx} ${ry} 0 0 1 ${f(-rx * 0.2)} ${f(y - ry + 0.4)}" fill="none" stroke="#f4fbf7" stroke-width=".8" stroke-linecap="round" opacity=".8"/>`;

const cup = vessel({ cx: 0, y: -3, rx: 12.5, ry: 4.6, deep: 12.5, foot: 6 });
const gaiwan = vessel({ cx: 0, y: -1, rx: 13.5, ry: 5, deep: 11, foot: 6.2 });
const [tall, low] = [vessel({ cx: -8, y: -12, rx: 5.6, ry: 2.1, deep: 18, foot: 4.4 }), vessel({ cx: 7.5, y: 1, rx: 9, ry: 3.3, deep: 7.5, foot: 4.6, id: "2" })];
const blossom = (x: number, y: number, r: number) => Array.from({ length: 5 }, (_, k) => `<circle cx="${f(x + Math.cos(k * 1.257 - 1.2) * r)}" cy="${f(y + Math.sin(k * 1.257 - 1.2) * r)}" r="${f(r * 0.72)}" fill="#c8453f"/>`).join("") + `<circle cx="${x}" cy="${y}" r="${f(r * 0.45)}" fill="#f6d27a"/>`;
const PAINTED = `<path d="M-9.5 3.6Q-4 5.4 1.5 3.4M-4.6 4.6Q-3.4 6.6 -3.6 8.2" fill="none" stroke="#3f5a50" stroke-width=".7" stroke-linecap="round"/>${blossom(-6.4, 3.9, 1.25)}${blossom(-0.6, 4.9, 1.05)}<circle cx="-3.5" cy="7.6" r=".8" fill="#c8453f"/>`;
const LID = `${across("lid", -12, 12, ["#ecf7f0", "#c3e1d3", "#82b39f"])}<path d="M-12.4 -3.4C-11 -9.6 -4.6 -11.6 0 -11.6C4.6 -11.6 11 -9.6 12.4 -3.4A12.4 4.3 0 0 1 -12.4 -3.4Z" fill="url(#lid)"/><path d="M-12.4 -3.4A12.4 4.3 0 0 0 12.4 -3.4" fill="none" stroke="#6a9f8c" stroke-width=".8"/><path d="M-9.6 -5.6C-8 -8.6 -4.6 -10 -1.6 -10.4" fill="none" stroke="#fff" stroke-width="1.1" stroke-linecap="round" opacity=".7"/>`
  + `<ellipse cy="-12" rx="4" ry="1.7" fill="#9cc9b6"/><ellipse cy="-13.2" rx="4.2" ry="1.7" fill="#e6f4ec"/><ellipse cy="-13.1" rx="2.5" ry=".9" fill="#8fbfa9"/>`;
const SLIP = `${across("slip", -21, 21, ["#c5d48a", "#aec076", "#97ab62"])}<path d="M-21 7.5L13 3L21.5 9.5L-12 15Z" fill="#6f8a4a"/><path d="M-21 6L13 1.5L21.5 8L-12 13.5Z" fill="url(#slip)"/><path d="M-15.3 7.6L16.4 3.4M-10.4 10.1L19 5.9" stroke="#7f9a55" stroke-width=".7" fill="none"/><path d="M-20 6.1L12.8 1.9" stroke="#e3edb0" stroke-width=".7" opacity=".8" fill="none"/>`;
const DISH = `${across("dish", -19, 19, ["#5fa38f", "#498c7b", "#2f6f61"])}<ellipse cy="12.4" rx="19" ry="6.2" fill="#2f6b5f"/><ellipse cy="11" rx="19" ry="6.2" fill="url(#dish)"/><ellipse cy="11.2" rx="15" ry="4.6" fill="#1f574d"/><path d="M-17.6 9.6A19 6.2 0 0 1 -4 5" fill="none" stroke="#a9d8c6" stroke-width=".8" stroke-linecap="round" opacity=".8"/><ellipse cx="1" cy="9.6" rx="13" ry="3" fill="#0b2e2a" opacity=".5"/>`;
/** Tea in the dish round the toad's feet. */
const pool = (hot: string, cool: string) => `${radialAt("pool", [[0, hot], [1, cool]], [0, 11, 15])}<ellipse cy="11.4" rx="14.6" ry="4.3" fill="url(#pool)"/>`;
interface Clay { light: string; body: string; shade: string; dark: string; line: string; bump: string; eye: string; coin: string; shine: string }
const COLD: Clay = { light: "#e99a78", body: "#c8603f", shade: "#a8452f", dark: "#7c2c22", line: "#5a1c16", bump: "#c97657", eye: "#dd8362", coin: "#e8c05a", shine: "#d79a80" };
const WARM: Clay = { light: "#fff3b8", body: "#ffcb58", shade: "#f0902e", dark: "#c8582a", line: "#8a3a1c", bump: "#fff0b4", eye: "#fff6d0", coin: "#fff0a8", shine: "#fff8dc" };
/** The tea pet: a clay toad with a coin in its mouth. Its light sits in the middle of it, the cold clay's at its upper left. */
const toad = (c: Clay) => `${radialAt("clay", [[0, c.light], [0.38, c.body], [0.78, c.shade], [1, c.dark]], c === WARM ? [0, 1, 19] : [-5, -5, 19])}<ellipse cx="9.5" cy="6.5" rx="6.4" ry="4.6" fill="${c.dark}"/><ellipse cx="9" cy="5.6" rx="5.6" ry="3.8" fill="${c.shade}"/><path d="M-14 4.5C-15.5 -3 -9 -9.5 -1 -9.5C8 -9.5 14.5 -4 13.5 4C12.8 9.5 -12 10.5 -14 4.5Z" fill="url(#clay)"/>`
  + `<circle cx="-10.4" cy="-8.2" r="3.5" fill="${c.eye}"/><circle cx="-3" cy="-10" r="3.5" fill="${c.eye}"/><ellipse cx="-10.8" cy="-8.4" rx="1.9" ry="1.5" fill="#241512"/><ellipse cx="-3.4" cy="-10.2" rx="1.9" ry="1.5" fill="#241512"/><circle cx="-11.5" cy="-9" r=".6" fill="#fff"/><circle cx="-4.1" cy="-10.8" r=".6" fill="#fff"/>`
  + `<path d="M-14.6 -1.2Q-8.4 3.4 -0.6 0.2" fill="none" stroke="${c.line}" stroke-width=".9" stroke-linecap="round"/><circle cx="-12.6" cy="2.6" r="3" fill="#b8892c"/><circle cx="-12.9" cy="2.2" r="3" fill="${c.coin}"/><path d="M-13.9 1.2h2v2h-2Z" fill="#8a6420"/><ellipse cx="-7.4" cy="8.6" rx="3.6" ry="1.9" fill="${c.shade}"/><ellipse cx="2.6" cy="9.6" rx="3.6" ry="1.9" fill="${c.shade}"/>`
  + `<g fill="${c.bump}"><circle cx="4" cy="-5.4" r="1.2"/><circle cx="8.4" cy="-1.6" r="1"/><circle cx="1.4" cy="-1.4" r=".9"/><circle cx="6.2" cy="2.6" r=".8"/></g><path d="M-6 -5.6Q-1 -8.2 4.6 -7" fill="none" stroke="${c.shine}" stroke-width="1.1" stroke-linecap="round"/>`;

const HALF = WINDOW_BOX / 2;
const WINDOW: Box = [-HALF, -HALF, WINDOW_BOX, WINDOW_BOX];
type Corner = "tr" | "br" | "bl" | "tl";
/** The four, in the order the tea goes round. What stands under each stays on
 *  the table and is its board's still art; the thing itself is drawn over it,
 *  moves as it is filled, and hops with it (`Hop`). */
interface Drinks { under: string; shade: string; foot: number; up: number; lift: number; thing: string; tea: string; lit: string; mouth: readonly [number, number]; steam: readonly [number, number]; wisp: string; rest: number }
const DRINKS: Readonly<Record<Corner, Drinks>> = {
  tr: { under: saucer(11, 18.5, 5.8), shade: shadow([0, 11, 18.5, 5.6], 0.36), foot: 15, up: 7, lift: 1.5, thing: cup.defs + cup.rest, tea: cup.tea, lit: cup.lit, mouth: [0, -2.3], steam: [0, -5], wisp: wispB, rest: 0.4 },
  br: { under: SLIP, shade: shadow([0, 9, 20, 5.5], 0.3), foot: 14, up: 6, lift: 1.5, thing: tall.defs + low.defs + tall.rest + low.rest, tea: tall.tea + low.tea, lit: tall.lit + low.lit, mouth: [7.5, 1.5], steam: [-1, -10], wisp: wispA, rest: 0.36 },
  bl: { under: DISH, shade: shadow([0, 12, 19, 6], 0.36), foot: 16, up: 8, lift: 5, thing: toad(COLD), tea: pool("#b65e1e", "#7a3410"), lit: pool("#ffd88a", "#d06a1c") + toad(WARM), mouth: [0, 11.4], steam: [2, -12], wisp: wispC, rest: 0.34 },
  tl: { under: saucer(12, 19, 6), shade: shadow([0, 12, 19, 5.8], 0.36), foot: 16, up: 6, lift: 1.5, thing: gaiwan.defs + gaiwan.rest + PAINTED, tea: gaiwan.tea, lit: gaiwan.lit + PAINTED, mouth: [0, -0.2], steam: [3, -6], wisp: wispA, rest: 0.4 },
};
const ROUND = ["tr", "br", "bl", "tl"] as const satisfies readonly Corner[];
const windowOf = (at: Corner): WindowId => `window-${at}`;
/** Where the bird stands on the cup's rim, from its window's middle. */
const PERCHED = [11.5, -3.6] as const;

function drinkParts(at: Corner): Part[] {
  const { foot, thing, tea, lit, mouth, steam: [sx, sy], wisp } = DRINKS[at];
  const origin = [0, foot] as const;
  const place = windowOf(at);
  const inIt: Part = { id: `${at}Tea`, origin: mouth, ...drawn(WINDOW, tea) };
  // the pet sits in its tea
  const own: Part = { id: at, origin, box: WINDOW, ...(at === "bl" ? {} : drawn(WINDOW, thing)), parts: [
    inIt, ...(at === "bl" ? [{ id: "pet", ...drawn(WINDOW, thing) }] : []),
    // in the light of the tea, so there is none to see where there is no tea
    { id: `${at}Lit`, ...drawn(WINDOW, lit), ...(at === "tr" ? { parts: [{ id: "trRipple", ...ripple(0.3, mouth) }] } : {}) },
    ...(at === "tl" ? [{ id: "lid", origin: [0, -4] as const, ...drawn(WINDOW, LID) }] : []),
  ] };
  // the bird rocks the cup it lands on, whatever the pot is doing to it
  const moved: Part = at === "tr" ? { id: "trRock", at: place, origin, box: WINDOW, parts: [own] } : { ...own, at: place };
  return [moved, { id: `${at}Steam`, at: place, origin: [sx, sy], box: [sx - 7, sy - 26, 14, 26], src: wisp }];
}

// the pot

const POT_BOX: Box = [0, 0, 64, 58];
const small = vessel({ cx: 12.5, y: 40, rx: 7.6, ry: 2.8, deep: 8.2, foot: 4.2 });
const [CLAY_HI, CLAY_A, CLAY_B, CLAY_C, CLAY_D] = ["#f3a886", "#d86a48", "#b5523a", "#8f3a2b", "#6e261e"];
const POT_TRAY = `${radial("shade", [[0, "#000", 0.32], [0.75, "#000", 0.3], [1, "#000", 0]])}${across("wood", 2, 62, ["#3f8a79", "#317668", "#1f5a50"])}${small.defs}<ellipse cx="34" cy="53" rx="30" ry="5" fill="url(#shade)"/><ellipse cx="32" cy="50.6" rx="30" ry="6.6" fill="#123f39"/><ellipse cx="32" cy="49" rx="30" ry="6.6" fill="url(#wood)"/><ellipse cx="32" cy="49.2" rx="26.5" ry="5.1" fill="#103a35"/><path d="M2.6 47.4A30 6.6 0 0 1 6 45.4" fill="none" stroke="#8fc4b0" stroke-width=".9" stroke-linecap="round" opacity=".7"/><ellipse cx="41" cy="49.6" rx="17" ry="3.6" fill="url(#shade)"/>${small.rest}`;
const HANDLE = "M50.5 25.5C60.5 23.5 62.5 37.5 51.5 40.6";
const POT = `${radialAt("clay", [[0, CLAY_HI], [0.3, CLAY_A], [0.72, CLAY_B], [1, CLAY_C]], [32.5, 26, 22])}${downward("spout", [[0, CLAY_A], [1, CLAY_C]])}${across("lid", 30, 47, ["#e88562", "#d06c4c", CLAY_B])}<g fill="none" stroke-linecap="round"><path d="${HANDLE}" stroke="${CLAY_D}" stroke-width="3.8"/><path d="${HANDLE}" stroke="${CLAY_B}" stroke-width="2.5"/><path d="M52 25.6C58.6 25 60 32 57.4 36" stroke="${CLAY_HI}" stroke-width=".8" opacity=".8"/></g>`
  + `<path d="M27.5 37.5C21 37 20.5 29 14.2 24.6L16.8 22.4C22.5 25.5 25.5 27.5 29.5 30Z" fill="url(#spout)"/><ellipse cx="15.5" cy="23.5" rx="1.9" ry="1" transform="rotate(-40 15.5 23.5)" fill="${CLAY_D}"/><ellipse cx="38" cy="45.2" rx="8.5" ry="1.9" fill="${CLAY_D}"/><ellipse cx="38" cy="33.4" rx="14.8" ry="12.2" fill="url(#clay)"/><path d="M25.6 39.5A14.8 12.2 0 0 0 51.6 38.2" fill="none" stroke="${CLAY_D}" stroke-width="1.6" opacity=".35"/>`
  + `<path d="M29.2 23.6C30 19.2 46 19.2 46.8 23.6A8.8 2.5 0 0 1 29.2 23.6Z" fill="url(#lid)"/><path d="M29.2 23.6A8.8 2.5 0 0 0 46.8 23.6" fill="none" stroke="${CLAY_D}" stroke-width=".8" opacity=".8"/><ellipse cx="38" cy="19.6" rx="1.6" ry="1" fill="${CLAY_C}"/><ellipse cx="38" cy="18" rx="2.8" ry="2.3" fill="${CLAY_A}"/><circle cx="37.2" cy="17.3" r=".9" fill="${CLAY_HI}"/>`
  + `<ellipse cx="31.6" cy="29.4" rx="2.6" ry="4.6" transform="rotate(28 31.6 29.4)" fill="#fff" opacity=".42"/><circle cx="29.6" cy="35.4" r=".9" fill="#fff" opacity=".3"/><path d="M37 37.6q4 -4.4 9 -4.2q-3.2 4 -9 4.2Zm1.6 -6.2q2 -3.2 5.4 -3.8q-1.6 3.2 -5.4 3.8Z" fill="${CLAY_D}" opacity=".5"/>`;
const STREAM = `<path d="M9.8 25.8C9.4 30 10.8 35 11.8 40" fill="none" stroke="#c0601a" stroke-width="1.9" stroke-linecap="round"/><path d="M9.9 26.4C9.7 30.4 11 35 11.9 39.4" fill="none" stroke="#ffcf7a" stroke-width=".7" stroke-linecap="round"/>`;

// the pot's acts

const POUR_MS = 5200;
const CLEAR_MS = 2200;
/** When each of the four is poured for. */
const SERVED: Readonly<Record<Corner, number>> = { tr: 2600, br: 2900, bl: 3200, tl: 3500 };
const AJAR = "translate(6px, -4px) rotate(14deg)";
const SHUT = "translate(0px, 0px) rotate(0deg)";
/** How faint each wisp stands once the tea is served: nothing moves at rest, so it hangs there. */
const HANGS: Readonly<Record<string, number>> = { steam0: 0.34, steam1: 0.42, steam2: 0.3, potSteam: 0.4, ...Object.fromEntries(ROUND.map((at) => [`${at}Steam`, DRINKS[at].rest])) };
const LIGHTS = ["spill", ...VEINS.map((_, n) => `vein${n}`), "rim", "tea", "lit", "potTea", "potLit", ...ROUND.flatMap((at) => [`${at}Tea`, `${at}Lit`])];
const NEVER_STILL = ["ripple0", "ripple1", "trRipple", "stream"];

const lifted = (y: number, k: number) => `translateY(${y}px) ${scale(k)}`;
const fills = (at: number, from = 2): Row[] => [[at, lifted(from, 0.4), 0], [at + 90, lifted(from, 0.4), 1, "ease-out"], [at + 560, lifted(0, 1), 1]];
const drains = (at: number, to = 2): Row[] => [[at, lifted(0, 1), 1, "ease-in"], [at + 500, lifted(to, 0.4), 0]];
/** `times` puffs that rise and thin, then the faint wisp it stands as. */
function puffs(at: number, rest: number, { rise = 16, aside = 3, times = 1 } = {}): Row[] {
  const how = (x: number, y: number, k: number) => `translate(${f(x)}px, ${f(y)}px) ${scale(k)}`;
  const puff = (from: number, way: number, bright: number): Row[] => [[from, how(0, rise * 0.3, 0.75), 0], [from + 380, how(way * 0.3, -rise * 0.2, 1), bright], [from + 1000, how(way, -rise, 1.18), 0]];
  const end = at + 1010 * times;
  return [...Array.from({ length: times }, (_, n) => puff(at + 1010 * n, n % 2 ? -aside : aside, 0.85 - 0.15 * n)).flat(), [end, how(0, 3, 0.9), 0], [end + 390, how(0, 0, 1), rest]];
}
const spreads = (at: number, bright: number): Row[] => [[at, scale(0.3), 0], [at + 100, scale(0.4), bright, "ease-out"], [at + 900, scale(1.5), 0]];
const tipped = (x: number, y: number, deg: number) => `translate(${x}px, ${y}px) rotate(${deg}deg)`;

const pour: Act = { ms: POUR_MS, rows: {
  pot: [[0, tipped(0, 0, 0), null, "ease-out"], [420, tipped(-3, -12, -30)], [1230, tipped(-3, -12, -32)], [1640, tipped(0, 1, 2.5)], [1820, tipped(0, 0, 0)]],
  stream: [[410, lifted(0, 0.05), 0], [440, lifted(0, 0.1), 1, "ease-in"], [570, lifted(0, 1), 1], [1190, lifted(0, 1), 1], [1290, lifted(8, 0.4), 0]],
  potTea: fills(560, 1.5), potLit: fade(900, 600), potSteam: puffs(1300, HANGS["potSteam"], { rise: 14, aside: 2, times: 2 }),
  tea: [[900, lifted(5, 0.3), 0], [1000, lifted(5, 0.3), 1, "ease-out"], [1900, lifted(0, 1), 1]],
  ripple0: spreads(1000, 0.9), ripple1: spreads(1350, 0.7),
  lit: fade(1500, 900), spill: fade(1700, 1000),
  // outward through the glaze, band by band, and last the rim
  ...Object.fromEntries(VEINS.map((_, n) => [`vein${n}`, fade(2000 + 250 * n, 560)])), rim: fade(2950, 650),
  steam0: puffs(2300, HANGS["steam0"], { rise: 22, aside: -9, times: 2 }), steam1: puffs(2450, HANGS["steam1"], { rise: 26, aside: 4, times: 2 }), steam2: puffs(2600, HANGS["steam2"], { rise: 22, aside: 10, times: 2 }),
  ...Object.fromEntries(ROUND.flatMap((at): [string, Row[]][] => {
    const ms = SERVED[at];
    const { lift, rest } = DRINKS[at];
    return [[`${at}Tea`, fills(ms)], [`${at}Lit`, fade(ms + 250, 650)], [`${at}Steam`, puffs(ms + 300, rest)],
      [at, [[ms, "translateY(0px) scale(1, 1)"], [ms + 130, "translateY(0px) scale(1.05, 0.95)"], [ms + 330, `translateY(${-lift}px) scale(0.98, 1.03)`], [ms + 540, "translateY(0px) scale(1, 1)"]]]];
  })),
  lid: [[SERVED.tl - 60, SHUT, null, "ease-out"], [SERVED.tl + 420, AJAR]],
} };
/** The tea is drunk: the light goes back the way it came. */
const clear: Act = { ms: CLEAR_MS, rows: {
  pot: [[0, tipped(0, 0, 0)], [170, tipped(0, -2, -5)], [390, tipped(0, 0, 2)], [540, tipped(0, 0, 0)]],
  potLit: fadeOut(0, 500), potTea: drains(150, 1.5), spill: fadeOut(600, 700), lit: fadeOut(900, 700),
  tea: [[1250, lifted(0, 1), 1, "ease-in"], [2000, lifted(5, 0.3), 0]],
  ...Object.fromEntries(Object.entries(HANGS).map(([id, rest]): [string, Row[]] => [id, [[0, "translateY(0px)", rest], [420, "translateY(-6px)", 0]]])),
  ...Object.fromEntries(VEINS.map((_, n) => [`vein${n}`, fadeOut(300 + 180 * (3 - n), 520)])), rim: fadeOut(150, 500),
  ...Object.fromEntries([...ROUND].reverse().flatMap((at, n): [string, Row[]][] => [[`${at}Lit`, fadeOut(160 * n, 500)], [`${at}Tea`, drains(160 * n + 200)]])),
  lid: [[300, AJAR, null, "ease-in"], [720, SHUT]],
} };

const stands = (served: boolean): Pose => ({
  ...Object.fromEntries(LIGHTS.map((id) => [id, { opacity: served ? 1 : 0 }])),
  ...Object.fromEntries(Object.entries(HANGS).map(([id, rest]) => [id, { opacity: served ? rest : 0 }])),
  ...Object.fromEntries(NEVER_STILL.map((id) => [id, { opacity: 0 }])),
  lid: { transform: served ? AJAR : SHUT },
});
const centred = (id: string, body: string, box: Box = TRAY): Part => ({ id, at: "centre", ...drawn(box, body) });
const steam = (id: string, src: string, x: number, y: number): Part => ({ id, at: "centre", origin: [x + 13, y + 50], box: [x, y, 26, 50], src });
const pot: Widget = {
  slot: "R", names: { en: "Teapot", zh: "茶壶", hant: "茶壺" }, plays: ["centre"], hero: "served", heroCentre: true,
  spot: { side: "right", x: 54, y: 82, draw: [64, 58], hit: [64, 60], spark: [61, 4], solid: true },
  parts: [
    centred("spill", SPILL), ...VEINS.map((src, n): Part => ({ id: `vein${n}`, at: "centre", box: TRAY, src })), centred("rim", RIM),
    { ...centred("tea", TEA, [-40, -14, 80, 28]), origin: [0, 0.4] }, centred("lit", LIT, [-46, -20, 92, 54]),
    { id: "ripple0", at: "centre", ...ripple(1) }, { id: "ripple1", at: "centre", ...ripple(1) },
    steam("steam0", wispA, -34, -56), steam("steam1", wispB, -13, -62), steam("steam2", wispC, 10, -55),
    ...ROUND.flatMap(drinkParts),
    { id: "tray", ...drawn(POT_BOX, POT_TRAY) }, { id: "potTea", origin: [12.5, 40.4], ...drawn(POT_BOX, small.tea) }, { id: "potLit", ...drawn(POT_BOX, small.lit) },
    { id: "stream", origin: [10, 25.6], ...drawn(POT_BOX, STREAM) }, { id: "potSteam", origin: [12.5, 36], box: [5.5, 10, 14, 26], src: wispC },
    { id: "pot", origin: [40, 36], ...drawn(POT_BOX, POT) },
  ],
  start: "empty",
  states: {
    empty: { pose: stands(false), on: { tap: { act: "pour", to: "served" }, won: { act: "pour", to: "served" } } },
    served: { pose: stands(true), on: { tap: { act: "clear", to: "empty" } } },
  },
  acts: { pour, clear },
  lean: true, cooldown: 350,
};

// the bird

const CAGE_BOX: Box = [0, 0, 44, 52];
const [GOLD_HI, GOLD_A, GOLD_B, GOLD_LO] = ["#f4e2a4", "#dcc27a", "#b39a52", "#7f6c36"];
/** The cage's bars, by how far round its foot each stands, in half turns. */
const bars = (round: readonly number[]) => round.map((k) => {
  const [x, y] = [22 + 15 * Math.cos(k * Math.PI), 40 + 4.2 * Math.sin(k * Math.PI)];
  return `M${f(x)} ${f(y)}C${f(x)} ${f(y - 21)} ${f(22 + (x - 22) * 0.62)} 11.5 22 9`;
}).join("");
const CAGE_BACK = `<path d="M22 0V6.4" stroke="${GOLD_B}"/><g fill="none"><circle cx="22" cy="7.4" r="1.9" stroke="${GOLD_A}"/><path d="${bars([1.12, 1.3, 1.5, 1.7, 1.88])}M8.6 25.2A13.6 3.4 0 0 1 35.4 25.2" stroke="${GOLD_LO}" stroke-width=".8" opacity=".9"/></g><ellipse cx="22" cy="40" rx="15" ry="4.2" fill-opacity=".42"/><path d="M10 31.5H34" stroke="${GOLD_B}" stroke-width="1.5" stroke-linecap="round"/>`;
const CAGE_FRONT = `${across("gold", 7, 37, [GOLD_HI, GOLD_A, GOLD_B])}<path d="${bars([0.04, 0.2, 0.38, 0.62, 0.8, 0.96])}M8.6 25.2A13.6 3.4 0 0 0 35.4 25.2" fill="none" stroke="url(#gold)" stroke-linecap="round"/><path d="M7 40A15 4.2 0 0 0 37 40V42.6A15 4.2 0 0 1 7 42.6Z" fill="url(#gold)"/><path d="M7 40A15 4.2 0 0 0 37 40" fill="none" stroke="${GOLD_HI}" stroke-width=".7"/><path d="M7 42.6A15 4.2 0 0 0 37 42.6" fill="none" stroke="${GOLD_LO}" stroke-width=".7"/>`
  + `<circle cx="22" cy="8.8" r="1.7" fill="${GOLD_A}"/><circle cx="21.5" cy="8.3" r=".6" fill="#fff8dc"/><path d="M22 46.6V48" stroke="#b83a36" stroke-width=".9"/><circle cx="22" cy="48.4" r="1.2" fill="#d24a44"/><path d="M21 49.2L20.6 52M22 49.4V52M23 49.2L23.4 52" stroke="#d24a44" stroke-width=".7" stroke-linecap="round"/>`;
const DOOR = `<path d="M17.4 43V30.6A4.6 4.6 0 0 1 26.6 30.6V43.2" fill="none" stroke="${GOLD_HI}" stroke-width="1.1"/><path d="M17.4 36.5H26.6" stroke="${GOLD_HI}" stroke-width=".8"/>`;
/** A white Java sparrow, its feet at (0, 0), and its near wing. */
const BIRD = `${downward("down", [[0, "#ffffff"], [1, "#d3d9d7"]])}<path d="M5 -7.6L14.6 -3.6L13.4 -1.2L4.4 -3.8Z" fill="#7f8b92"/><path d="M6.4 -5.6L13.6 -2.6" stroke="#5f6b72" stroke-width=".5"/><path d="M-1.4 -1.4L-1.9 0M1.6 -1.2L1.6 0" stroke="#e08a7c" stroke-width=".9" stroke-linecap="round"/><ellipse cx=".6" cy="-5.9" rx="7.2" ry="5.4" transform="rotate(-13 .6 -5.9)" fill="url(#down)"/><circle cx="-5.4" cy="-10.2" r="4.1" fill="#fdfdfb"/><circle cx="-4.4" cy="-8.8" r="1.6" fill="#f6b3ae" opacity=".85"/>`
  + `<path d="M-8.6 -12L-13.4 -9.8L-8.8 -8Z" fill="#e8607a"/><path d="M-8.8 -9.9L-12.8 -9.8" stroke="#b83a58" stroke-width=".45"/><circle cx="-6.6" cy="-11.1" r="1.35" fill="#e8607a"/><circle cx="-6.6" cy="-11.1" r=".85" fill="#231a1c"/><circle cx="-6.9" cy="-11.4" r=".3" fill="#fff"/>`;
const WING = `<path d="M-2.2 -8.6C2 -10.4 5.8 -8.6 7.4 -5.2C4.6 -3.2 .6 -3.4 -2.2 -5.8Z" fill="#aab4b9"/><path d="M-.4 -6.8C2 -7.4 4.2 -6.6 5.8 -5.2M.6 -5.4C2.2 -5.6 3.6 -5.2 4.6 -4.4" fill="none" stroke="#7f8b92" stroke-width=".55" stroke-linecap="round"/>`;
/** Where the bird stands in the cage. */
const HOME = [22, 31] as const;
const at = (x: number, y: number, body: string) => drawn([x - 16, y - 18, 32, 22], `<g transform="translate(${x} ${y})">${body}</g>`);

type Point = readonly [number, number];
/** The bird on its way: how far from its perch, its lean and its stretch; facing left, or right (`-1` across). */
const flies = ([x, y]: Point, deg = 0, wide = 1, high = 1): string => `translate(${f(x)}px, ${f(y)}px) rotate(${f(deg)}deg) scale(${wide}, ${high})`;
/** From one place to another in an arc, beating its wings: smoothly off, over and down. */
function arc([fx, fy]: Point, [tx, ty]: Point, [from, to]: Point, facing: 1 | -1): Row[] {
  return [1, 2, 3, 4, 5].map((n): Row => {
    const s = n / 5;
    const e = s * s * (3 - 2 * s);
    const lean = n === 5 ? 0 : facing * (s < 0.5 ? 16 : -12);
    return [from + (to - from) * s, flies([fx + (tx - fx) * e, fy + (ty - fy) * e - 17 * Math.sin(Math.PI * s)], lean, 1.12 * facing, 1.12), null, "linear"];
  });
}
/** The cage's sill, from the perch. */
const SILL: Point = [-5, 5];
function visit({ window }: Place): Row[] {
  const [wx, wy] = window("window-tr");
  const cupAt: Point = [wx + PERCHED[0] - HOME[0], wy + PERCHED[1] - HOME[1]];
  const there = (deg = 0, wide = 1, high = 1) => flies(cupAt, deg, wide, high);
  const sip = (from: number, head: number): Row[] => [[from, there()], [from + 180, there(-50)], [from + 320, there(-50)], [from + 430, there(head)]];
  return [
    [0, flies([0, 0])], [200, flies([0, 0])], [330, flies([-3, -3], -8)], [450, flies(SILL)], [520, flies(SILL, 0, 1.06, 0.9)],
    ...arc(SILL, cupAt, [560, 1300], 1), [1380, there(0, 1.07, 0.9)], [1470, there()],
    ...sip(1560, 4), ...sip(2150, 6), [2700, there(16)], [2840, there(16)], [2960, there()], [3038, there()], [3040, there(0, -1), null, "linear"], [3080, there(0, -1.05, 0.9)],
    ...arc(cupAt, SILL, [3090, 3800], -1), [3860, flies(SILL, 0, -1.05, 0.92)], [3960, flies([-2, -2], 0, -1)], [4060, flies([0, 0], 0, -1)], [4062, flies([0, 0]), null, "linear"], [4160, flies([0, 0], 0, 1.05, 0.93)], [4260, flies([0, 0])],
  ];
}
const beat = (deg: number, wide: number, high: number) => `rotate(${deg}deg) scale(${wide}, ${high})`;
const beats = (from: number, to: number): Row[] => [[from - 1, beat(0, 1, 1)],
  ...Array.from({ length: Math.ceil((to - from) / 75) }, (_, n): Row => [from + 75 * n, n % 2 ? beat(28, 1.15, 0.9) : beat(-78, 1.3, 1.6), null, "linear"]), [to, beat(0, 1, 1)]];
const swings = (from: number, k: number): Row[] => [[from, turn(0)], [from + 210, turn(4 * k)], [from + 500, turn(-3 * k)], [from + 800, turn(1.6 * k)], [from + 1100, turn(0)]];
const swinging = [...swings(520, 1), ...swings(3880, -1)];
const [DOOR_SHUT, DOOR_OPEN] = ["scaleX(1) skewY(0deg)", "scaleX(0.22) skewY(-10deg)"];
const sipped = (from: number): Row[] => [[from, scale(0.3), 0], [from + 1, scale(0.3), 0.9, "ease-out"], [from + 560, scale(1.25), 0]];
const cage: Widget = {
  slot: "E", names: { en: "Bird cage", zh: "鸟笼", hant: "鳥籠" },
  spot: { side: "right", x: 147, y: 26, draw: [44, 52], hit: [56, 52], spark: [46, 40], solid: true },
  parts: [
    { id: "back", origin: [22, 0], ...drawn(CAGE_BOX, CAGE_BACK) },
    { id: "bird", origin: HOME, ...at(...HOME, BIRD), parts: [{ id: "wing", origin: [HOME[0] - 1, HOME[1] - 7.5], ...at(...HOME, WING) }] },
    { id: "front", origin: [22, 0], ...drawn(CAGE_BOX, CAGE_FRONT), parts: [{ id: "door", origin: [17.4, 37], ...drawn(CAGE_BOX, DOOR) }] },
    // the same bird on the cup, for Reduce Motion: it is there, and then it is home
    { id: "guest", at: "window-tr", ...at(...PERCHED, BIRD + WING) },
  ],
  start: "home",
  states: { home: { pose: { guest: { opacity: 0 } }, on: { tap: { act: "visit", to: "home" } } } },
  acts: { visit: { ms: 4980,
    rows: {
      door: [[0, DOOR_SHUT, null, "ease-out"], [230, DOOR_OPEN], [4000, DOOR_OPEN], [4230, DOOR_SHUT]],
      back: swinging, front: swinging, bird: visit, wing: [...beats(540, 1300), ...beats(3085, 3800)],
      "R/trRipple": [...sipped(1759), ...sipped(2329)],
      "R/trRock": [[1300, turn(0)], [1380, turn(2.5)], [1560, turn(-1)], [1700, turn(0)], [3060, turn(0)], [3140, turn(-2)], [3320, turn(0)]],
    },
    still: { ms: 1500, pose: { bird: { opacity: 0 }, guest: { opacity: 1 } } } } },
  lean: true, cooldown: 300,
};

const art: BoardArt = {
  still: [
    { at: "centre", box: TRAY, src: traySrc },
    ...ROUND.map((corner): Still => {
      const { under, shade, foot, up } = DRINKS[corner];
      return { at: windowOf(corner), ...drawn(WINDOW, under), hop: { id: windowOf(corner), foot: [0, foot], up, shadow: drawn(WINDOW, shade).src } };
    }),
  ],
  // the bird lands on what the pot fills
  widgets: [pot, cage],
};
export default art;
