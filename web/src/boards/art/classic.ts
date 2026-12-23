// Classic Felt's two things: a lamp over the table's edge, lit, and a deck
// that shuffles. The lamp lights the middle of the table and its mark; the
// rest of the table is as it is without them. Every player
// has this board, so nothing here moves unless it is tapped: neither answers
// anything the game does.
import { ball, drawn, radial } from "../drawing";
import { fade, fadeOut, heldAt, move } from "../moves";
import type { Act, BoardArt, Box, Names, Part, Pose, Row, Widget } from "../types";

// the lamp

const LAMP: Box = [0, 0, 40, 14];
const shade = `<linearGradient id="sh" x2="0" y2="1"><stop stop-color="#3f8f63"/><stop offset="1" stop-color="#1f4a33"/></linearGradient><path d="M0 0H40V6Q40 12 32 12H8Q0 12 0 6Z" fill="url(#sh)"/><path d="M2 1.5H38" stroke="#fff" stroke-opacity=".16"/><ellipse cx="20" cy="11.2" rx="12" ry="1.4" fill="#0e2a1c"/>`
  + `<path d="M3 1.6Q3 9 9.5 10.6H15Q8.5 8.4 7.5 1.6Z" fill="#fff" fill-opacity=".13"/><path d="M37.4 1.6Q37.4 9 30.5 10.6H25.5Q32 8.4 33.4 1.6Z" fill="#000" fill-opacity=".18"/>`;
const WARM = "#ffe6b8";
/** A soft ellipse over the middle of the table, `rx` by `ry` about a point `dy` under the mark, fading out from `stops`. */
const over = (id: string, [rx, ry, dy]: readonly [number, number, number], color: string, stops: readonly (readonly [number, number])[]): Part => ({
  id, at: "centre", ...drawn([-rx, dy - ry, 2 * rx, 2 * ry],
    `${radial(id, stops.map(([at, a]) => [at, color, a] as const))}<rect x="${-rx}" y="${dy - ry}" width="${2 * rx}" height="${2 * ry}" fill="url(#${id})"/>`) });
/** How bright the table is at the heart of the lamp's light. */
const PEAK = 0.17;
/** The light on the table, and the shade that takes its place with the lamp off. */
const TABLE = over("light", [360, 200, -12], WARM, [[0, PEAK], [0.3, PEAK * 0.7], [0.62, PEAK * 0.26], [1, 0]]);
const NIGHT = over("night", [420, 240, 0], "#04140c", [[0, 0.26], [0.55, 0.17], [1, 0]]);
const HALO = `${radial("halo", [[0, "#fff0cf", 0.42], [0.4, WARM, 0.16], [1, WARM, 0]])}<ellipse cx="20" cy="12" rx="62" ry="50" fill="url(#halo)"/>`;
const BULB = `${radial("bloom", [[0, "#fff4d8", 0.8], [1, WARM, 0]])}<ellipse cx="20" cy="12.4" rx="17" ry="4.6" fill="url(#bloom)"/><ellipse cx="20" cy="11.2" rx="12" ry="1.5" fill="#fff6de"/>`;
// TEMP (design sheet only): the mark's height and how bright it is lit.
const pick = (key: string, otherwise: number) => Number((globalThis as { localStorage?: Storage }).localStorage?.getItem(key) ?? otherwise);
/** The table's mark, 升级, is this board's centre art as the lotus is Koi Garden's: painted on the felt about the
 *  middle of the trick cross, one size, and everything on the table lies over it. */
const MARK: Names = { en: "升级", zh: "升级", hant: "升級" };
/** Its height. */
const TALL = pick("mark.tall", 48);
/** How bright the lamp makes it, of the warm mark at its fullest. */
const LIT = pick("mark.lit", 1);
const MARKED: Box = [-1.6 * TALL, -TALL / 2, 3.2 * TALL, TALL];
/** Faint on the felt always, and over it the same words as the lamp warms them: a glow close in, and a fainter one about them. */
const marks: Part[] = [
  { id: "mark", at: "centre", box: MARKED, words: { text: MARK, ink: "rgba(255, 255, 255, 0.06)" } },
  { id: "warm", at: "centre", box: MARKED, words: { text: MARK, ink: "rgba(255, 238, 204, 0.3)", glow: "0 0 7px rgba(255, 214, 150, 0.4), 0 0 24px rgba(255, 196, 120, 0.22)" } },
];
/** The bulb catches: bright, a dip, then steady. */
const catches: Row[] = [[0, null, 0], [70, null, 0.85], [150, null, 0.55], [400, null, 1]];
const dimmed = (rows: readonly Row[]): Row[] => rows.map(([at, move, opacity]) => [at, move, typeof opacity === "number" ? Number((opacity * LIT).toFixed(3)) : null]);
const CORD = `${ball("bead", ["#d9b47a", "#a3824e", "#6a4f2a", "#4a361c"])}${Array.from({ length: 9 }, (_, n) => `<circle cx="30" cy="${13 + n * 3}" r=".9" fill="#8a6a3a"/>`).join("")}<circle cx="30" cy="41" r="3" fill="url(#bead)"/>`;
const pull: Row[] = [[0, "translateY(0px)"], [100, "translateY(7px)"], [240, "translateY(-2px)"], [400, "translateY(0px)"]];
const lamp: Widget = {
  slot: "E", names: { en: "Lamp", zh: "吊灯", hant: "吊燈" },
  parts: [
    NIGHT,
    TABLE,
    ...marks,
    { id: "halo", ...drawn([-42, -38, 124, 100], HALO) },
    { id: "shade", ...drawn(LAMP, shade) },
    { id: "bulb", ...drawn([0, 6, 40, 12], BULB) },
    { id: "cord", ...drawn([26, 11, 8, 34], CORD) },
  ],
  start: "lit",
  states: {
    lit: { pose: { night: { opacity: 0 }, warm: { opacity: LIT } }, on: { tap: { act: "off", to: "dark" } } },
    dark: { pose: { light: { opacity: 0 }, warm: { opacity: 0 }, halo: { opacity: 0 }, bulb: { opacity: 0 } }, on: { tap: { act: "on", to: "lit" } } },
  },
  acts: {
    on: { ms: 400, rows: { cord: pull, light: catches, warm: dimmed(catches), halo: catches, bulb: catches, night: fadeOut(0, 400) } },
    off: { ms: 400, rows: { cord: pull, light: fadeOut(60, 180), warm: dimmed(fadeOut(60, 180)), halo: fadeOut(60, 180), bulb: fadeOut(60, 180), night: fade(60, 240) } },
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
    { id: "top", ...about(28), ...drawn(CARD, `${blue}${edge(6)}${edge(5)}${BACK}${LIGHT}`) },
    // a pale lip under each, so stacked and fanned cards part from each other
    ...cards.map((id): Part => ({ id, ...about(25), ...drawn(CARD, `${blue}${card(4.8, "#e9e6da")}${BACK}`) })),
    { id: "arch", ...about(30), ...drawn([8, 18, 36, 18], `<path transform="rotate(-8 26 28)" d="M11 30Q26 18 41 30" stroke="#fffaf0" stroke-width="3" fill="none" stroke-linecap="round"/>`) },
  ],
  start: "rest",
  states: { rest: { pose: rest, on: { tap: { act: "shuffle", to: "rest" } } } },
  acts: { shuffle: { ms: 1700, rows: shuffle, still: heldAt(shuffle, 1330, 700) } },
  cooldown: 1000,
};

const art: BoardArt = { still: [], widgets: [deck, lamp] };
export default art;
