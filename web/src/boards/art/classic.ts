// Classic Felt: fine wool felt with the table's mark, 升级, in its middle, a
// brass-lipped lamp over the table's edge, off until a tap lights it and with it
// the middle, the felt's nap, the mark and the top of the deck, and a deck that
// shuffles. Every
// player has this board, so nothing here moves unless it is tapped: neither
// answers anything the game does.
import { ball, drawn, radial } from "../drawing";
import { fade, fadeOut, heldAt, move, turn } from "../moves";
import type { Act, BoardArt, Box, Names, Part, Pose, Row, Widget } from "../types";
import grain from "./classic/grain.webp";
// in the module itself, so the lit nap comes with the lamp and not after it
import nap from "./classic/nap.webp?inline";

// the lamp

const LAMP: Box = [0, 0, 40, 14];
const shade = `<linearGradient id="sh" x2="0" y2="1"><stop stop-color="#3f9166"/><stop offset=".55" stop-color="#2b6b49"/><stop offset="1" stop-color="#1a4430"/></linearGradient><path d="M0 0H40V6Q40 12 32 12H8Q0 12 0 6Z" fill="url(#sh)"/>`
  + `<path d="M37.4 1.6Q37.4 9 30.5 10.6H25.5Q32 8.4 33.4 1.6Z" fill="#000" fill-opacity=".2"/><path d="M3 1.6Q3 9 9.5 10.6H15Q8.5 8.4 7.5 1.6Z" fill="#fff" fill-opacity=".1"/>`
  + `<path d="M4.6 3Q5 7.6 8.8 9.6" stroke="#fff" stroke-opacity=".42" stroke-width="1.1" stroke-linecap="round" fill="none"/><path d="M13.5 3.4V7.4" stroke="#fff" stroke-opacity=".1" stroke-width="2.2" stroke-linecap="round"/>`
  + `<linearGradient id="br" x2="1" y2="0"><stop stop-color="#8a6a34"/><stop offset=".3" stop-color="#e2c07c"/><stop offset=".6" stop-color="#b08a4a"/><stop offset="1" stop-color="#6e5226"/></linearGradient><path d="M0 0H40V1.7H0Z" fill="url(#br)"/><path d="M0 1.9H40" stroke="#0e2a1c" stroke-opacity=".5" stroke-width=".5"/>`
  + `<ellipse cx="20" cy="11.2" rx="12" ry="1.4" fill="#0e2a1c"/><path d="M.9 8.4Q2.4 12 8 12H32Q37.6 12 39.1 8.4" stroke="url(#br)" stroke-width=".9" fill="none"/>`;
/** The shade's glass, lit from inside. */
const GLASS = `<linearGradient id="gl" x2="0" y2="1"><stop offset=".1" stop-color="#58c08c" stop-opacity="0"/><stop offset=".6" stop-color="#6fd79f" stop-opacity=".42"/><stop offset="1" stop-color="#d6ffd9" stop-opacity=".7"/></linearGradient><path d="M.8 1.9H39.2V6Q39.2 11.3 32 11.3H8Q.8 11.3 .8 6Z" fill="url(#gl)"/>`;
const WARM = "#ffe6b8";
/** A soft ellipse over the middle of the table, `rx` by `ry` about a point `dy` under the mark, fading out from `stops`. */
const over = (id: string, [rx, ry, dy]: readonly [number, number, number], color: string, stops: readonly (readonly [number, number])[]) => ({
  id, ...drawn([-rx, dy - ry, 2 * rx, 2 * ry],
    `${radial(id, stops.map(([at, a]) => [at, color, a] as const))}<rect x="${-rx}" y="${dy - ry}" width="${2 * rx}" height="${2 * ry}" fill="url(#${id})"/>`) }) satisfies Part;
/** How bright the table is at the heart of the lamp's light: with the nap's fibres over it, 0.02 on average, as bright as a
 *  smooth felt at 0.17, so cards and the winning ring stand out from it as well. */
const PEAK = 0.15;
/** The light on the table, and the shade that takes its place with the lamp off. */
const TABLE = over("light", [360, 200, -12], WARM, [[0, PEAK], [0.3, PEAK * 0.7], [0.62, PEAK * 0.26], [1, 0]]);
const NIGHT = over("night", [420, 240, 0], "#04140c", [[0, 0.26], [0.55, 0.17], [1, 0]]);
const HALO = `${radial("halo", [[0, "#fff0cf", 0.42], [0.4, WARM, 0.16], [1, WARM, 0]])}<ellipse cx="20" cy="12" rx="62" ry="50" fill="url(#halo)"/>`;
const BULB = `${radial("bloom", [[0, "#fff4d8", 0.8], [1, WARM, 0]])}<ellipse cx="20" cy="12.4" rx="17" ry="4.6" fill="url(#bloom)"/><ellipse cx="20" cy="11.2" rx="12" ry="1.5" fill="#fff6de"/>`;
/** The table's mark, 升级, is this board's centre art as the lotus is Koi Garden's: painted on the felt about the
 *  middle of the trick cross, one size, and everything on the table lies over it. */
const MARK: Names = { en: "升级", zh: "升级", hant: "升級" };
/** Its height. */
const TALL = 72;
/** How bright the lamp makes it, of the warm mark at its fullest, and how far it brings up the nap. */
const LIT = 0.7;
const NAP = 0.28;
const MARKED: Box = [-1.6 * TALL, -TALL / 2, 3.2 * TALL, TALL];
/** The mark's `only`th character, warmed by the lamp over the faint one: a glow close in, and a fainter one about it. */
const warmed = (only: 0 | 1): Part => ({ id: `warm${only}`, at: "centre", box: MARKED,
  words: { text: MARK, only, ink: "rgba(255, 238, 204, 0.3)", glow: "0 0 7px rgba(255, 214, 150, 0.4), 0 0 24px rgba(255, 196, 120, 0.22)" } });
/** Faint always, with the barest dark lip on the lamp's side, as if pressed into the felt. */
const mark: Part = { id: "mark", at: "centre", box: MARKED, words: { text: MARK, ink: "rgba(255, 255, 255, 0.085)", glow: "-0.4px -0.8px 0 rgba(3, 18, 10, 0.07)" } };
/** The bulb catches: bright, a dip, then steady. */
const catches: Row[] = [[0, null, 0], [70, null, 0.85], [150, null, 0.55], [400, null, 1]];
const dimmed = (rows: readonly Row[], most: number): Row[] => rows.map(([at, to, opacity, ...ease]) => [at, to, typeof opacity === "number" ? Number((opacity * most).toFixed(3)) : null, ...ease]);
/** A character takes the light, from `from`; and lets go of it, holding it until `holds`, gone at `gone`. */
const takes = (from: number): Row[] => dimmed([[0, null, 0], [from, null, 0, "ease-out"], [from + 340, null, 1]], LIT);
const cools = (holds: number, gone: number): Row[] => dimmed([[0, null, 1], [holds, null, 0.8, "ease-out"], [gone, null, 0]], LIT);
const CORD = `${ball("bead", ["#d9b47a", "#a3824e", "#6a4f2a", "#4a361c"])}${Array.from({ length: 9 }, (_, n) => `<circle cx="30" cy="${13 + n * 3}" r=".9" fill="#8a6a3a"/>`).join("")}<circle cx="30" cy="41" r="3" fill="url(#bead)"/>`;
/** The pull sets the lamp swinging on its flex, `k` degrees at first, and it comes to rest. */
const SWING = [[0, 0], [100, 0], [260, 1], [560, -0.72], [860, 0.44], [1150, -0.2], [1420, 0]] as const;
const swings = (k: number): Row[] => SWING.map(([at, a]) => [at, turn(Number((a * k).toFixed(1)))]);
/** The light on the table goes with it, the other way. */
const sways = (k: number): Row[] => SWING.map(([at, a]) => [at, `translateX(${(a * k * -2.6).toFixed(1)}px)`]);
/** The cord pulled, and then swinging after the lamp. */
const pulled = (k: number): Row[] => ([[0, 0, 0], [100, 7, 0], [240, -2, -1.6], [420, 0, -2.4], [700, 0, 1.9], [1000, 0, -1.1], [1290, 0, 0.5], [1500, 0, 0]] as const)
  .map(([at, y, a]) => [at, `translateY(${y}px) ${turn(Number((a * k).toFixed(1)))}`]);
const lamp: Widget = {
  slot: "E", names: { en: "Lamp", zh: "吊灯", hant: "吊燈" }, hero: "lit", heroCentre: true,
  parts: [
    mark,
    { ...NIGHT, at: "centre" },
    warmed(0), warmed(1),
    { id: "pool", at: "centre", box: TABLE.box, parts: [TABLE, { id: "nap", box: TABLE.box, cloth: nap }] },
    // everything of the lamp hangs from one point, well above the table's edge
    { id: "hangs", box: [0, 0, 40, 44], origin: [20, -60], parts: [
      { id: "halo", ...drawn([-42, -38, 124, 100], HALO) },
      { id: "shade", ...drawn(LAMP, shade) },
      { id: "glass", ...drawn(LAMP, GLASS) },
      { id: "bulb", ...drawn([0, 6, 40, 12], BULB) },
      { id: "cord", origin: [30, 11], ...drawn([26, 11, 8, 34], CORD) },
    ] },
  ],
  start: "dark",
  states: {
    lit: { pose: { night: { opacity: 0 }, warm0: { opacity: LIT }, warm1: { opacity: LIT }, nap: { opacity: NAP }, "R/warm": { opacity: 1 } }, on: { tap: { act: "off", to: "dark" } } },
    dark: { pose: Object.fromEntries(["light", "nap", "warm0", "warm1", "halo", "glass", "bulb", "R/warm"].map((id) => [id, { opacity: 0 }])), on: { tap: { act: "on", to: "lit" } } },
  },
  // each is over, and a tap answered, as soon as the light has changed: the swing, the nap and the mark play on behind it
  acts: {
    on: { ms: 400, rows: { hangs: swings(3.2), pool: sways(3.2), cord: pulled(3), light: catches, halo: catches, bulb: catches, glass: fade(70, 330), night: fadeOut(0, 400),
      nap: dimmed([[0, null, 0], [120, null, 0, "ease-out"], [760, null, 1]], NAP), "R/warm": [[0, null, 0], [160, null, 0], [520, null, 1]], warm0: takes(300), warm1: takes(440) } },
    off: { ms: 400, rows: { hangs: swings(2), pool: sways(2), cord: pulled(2), light: fadeOut(60, 180), halo: fadeOut(60, 180), bulb: fadeOut(60, 180), glass: fadeOut(60, 260), night: fade(60, 240),
      nap: dimmed(fadeOut(60, 180), NAP), "R/warm": fadeOut(60, 180), warm1: cools(200, 950), warm0: cools(330, 1200) } },
  },
  cooldown: 300,
};

// the deck

const CARD: Box = [9, 3, 34, 49];
const blue = `<linearGradient id="dk" x2="1" y2="1"><stop stop-color="#33538b"/><stop offset="1" stop-color="#253d67"/></linearGradient>`;
const card = (y: number, fill: string) => `<rect x="10" y="${y}" width="32" height="42" rx="3.5" fill="${fill}"/>`;
const edge = (y: number) => card(y, y % 2 ? "#e9e6da" : "#c9c4b4");
const BACK = `${card(4, "url(#dk)")}<rect x="10.5" y="4.5" width="31" height="41" rx="3" fill="none" stroke="#4a679c"/><rect x="13.5" y="7.5" width="25" height="35" rx="2" fill="none" stroke="#fff" stroke-opacity=".2"/><path d="M26 18l6 7l-6 7l-6 -7Z" fill="#fff" fill-opacity=".16"/>`;
const LIGHT = `<path d="M11 6.5q0 -2.5 2.5 -2.5H27L15.5 19H11Z" fill="#fff" fill-opacity=".08"/><path d="M41 44.5q0 1.5 -1.5 1.5H24L37 30h4Z" fill="#000" fill-opacity=".1"/>`;
/** The lamp's light on the top card, from the lamp's side. */
const LAMPLIT = `<linearGradient id="dw" x2="1" y2="1"><stop stop-color="${WARM}" stop-opacity=".34"/><stop offset=".55" stop-color="${WARM}" stop-opacity=".07"/><stop offset="1" stop-color="${WARM}" stop-opacity="0"/></linearGradient><rect x="10" y="4" width="32" height="42" rx="3.5" fill="url(#dw)"/><path d="M13.5 4.4H38.5" stroke="#fff1d2" stroke-opacity=".5" stroke-width=".8" stroke-linecap="round"/>`;
const SHADOW = `<ellipse cx="29" cy="50" rx="19" ry="3" fill-opacity=".22"/><ellipse cx="26" cy="49.5" rx="18" ry="2.6" fill-opacity=".3"/><ellipse cx="27.5" cy="49" rx="13.5" ry="1.5" fill-opacity=".3"/>`;
/** Loose cards that riffle in, the last nine of which then fan out: across, down, turned. */
const LOOSE = 12;
const FAN = [[-26, 11.6, -48], [-20.6, 6.7, -36], [-14.2, 3, -24], [-7.3, 0.8, -12], [0, 0, 0], [7.3, 0.8, 12], [14.2, 3, 24], [20.6, 6.7, 36], [26, 11.6, 48]] as const;
const TILT = -8;
const half = (x: number, y: number, deg: number, tall = 1) => `${move(x, y, deg)} scale(1, ${tall})`;
const [HOME, SQUARE] = [half(0, 0, TILT), move(0, 0, TILT)];
/** The two halves of the deck part and come together under the loose cards. */
const halves: Act["rows"] = {
  top: [[0, HOME], [170, half(17, -2, 6)], [560, half(17, -2, 6)], [690, HOME], [770, half(0, -3, TILT)], [870, HOME]],
  under: [[0, HOME], [170, half(-17, 1, -22)], [560, half(-17, 1, -22)], [690, HOME], [770, half(0, 0, TILT, 0.94)], [870, HOME]],
  arch: [[0, "scaleY(0.4)", 0], [690, "scaleY(0.4)", 0], [770, "scaleY(1)", 0.8], [870, "scaleY(0.4)", 0]],
};
/** Loose card `n`: off its half, onto the deck, up with the bridge, then in the fan. */
function loose(n: number): Row[] {
  const [from, at] = [n % 2 === 0 ? move(-17, -7, -22) : move(17, -9, 6), 190 + 32 * n];
  const lands = move(0, 2.5 - 0.45 * n, TILT);
  const riffled: Row[] = [[0, from, 0], [at, from, 0], [at + 20, from, 1], [at + 110, lands, 1], [690, lands, 1], [770, move(0, -3, TILT), 1], [870, SQUARE, 1]];
  const k = n - (LOOSE - FAN.length);
  if (k < 0) return [...riffled, [880, SQUARE, 1], [900, SQUARE, 0]];
  const [x, y, deg] = FAN[k];
  const [opens, shuts] = [900 + 30 * k, 1400 + 14 * (FAN.length - 1 - k)];
  const spread = move(x, y, deg);
  return [...riffled, [opens, SQUARE, 1], [opens + 130, spread, 1], [shuts, spread, 1], [shuts + 150, SQUARE, 1], [1690, SQUARE, 1], [1700, SQUARE, 0]];
}
const cards = Array.from({ length: LOOSE }, (_, n) => `card${n}`);
const shuffle: Act["rows"] = { ...halves, ...Object.fromEntries(cards.map((id, n) => [id, loose(n)])) };
const rest: Pose = { top: { transform: HOME }, under: { transform: HOME }, arch: { opacity: 0 }, ...Object.fromEntries(cards.map((id) => [id, { transform: SQUARE, opacity: 0 }])) };
const about = (y: number) => ({ origin: [26, y] }) satisfies Partial<Part>;
const deck: Widget = {
  slot: "R", names: { en: "Deck", zh: "牌堆", hant: "牌堆" },
  parts: [
    { id: "shadow", ...drawn([8, 46, 40, 8], SHADOW) },
    { id: "under", ...about(28), ...drawn(CARD, `${blue}${edge(9)}${edge(8)}${edge(7)}${card(6, "url(#dk)")}`) },
    { id: "top", ...about(28), ...drawn(CARD, `${blue}${edge(6)}${edge(5)}${BACK}${LIGHT}`), parts: [{ id: "warm", ...drawn(CARD, LAMPLIT) }] },
    // a pale lip under each, so stacked and fanned cards part from each other
    ...cards.map((id): Part => ({ id, ...about(25), ...drawn(CARD, `${blue}${card(4.8, "#e9e6da")}${BACK}`) })),
    { id: "arch", ...about(30), ...drawn([8, 18, 36, 18], `<path transform="rotate(-8 26 28)" d="M11 30Q26 18 41 30" stroke="#fffaf0" stroke-width="3" fill="none" stroke-linecap="round"/>`) },
  ],
  start: "rest",
  states: { rest: { pose: rest, on: { tap: { act: "shuffle", to: "rest" } } } },
  acts: { shuffle: { ms: 1700, rows: shuffle, still: heldAt(shuffle, 1330, 700) } },
  cooldown: 1000,
};

const art: BoardArt = { cloth: grain, still: [], widgets: [deck, lamp] };
export default art;
