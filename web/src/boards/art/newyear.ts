// New Year Courtyard: a lacquer disc with 春 in the middle and, round it, a
// wheel of eight petals and eight lanterns. The three lanterns in the corner
// light the centre, one lantern after another, then the four props; the string of firecrackers
// sets the wheel turning, lit or dark, as it is.
// The centre is drawn about the middle of the trick cross, (0, 0).
import { ball, drawn, radial, radialAt, round } from "../drawing";
import { fade, fadeOut, heldAt, move, scale, turn } from "../moves";
import { WINDOW_BOX } from "../slots";
import { LIT_IDS, PAPER_LIGHT, goDark, inWindow, lightUp, litProps } from "./lit";
import type { Act, BoardArt, Box, Part, Pose, Row, Still, Widget, WindowId } from "../types";

const GOLD = "#e0b050";
const EIGHT = [0, 1, 2, 3, 4, 5, 6, 7];
const ink = (color: string, width: number, opacity: number) =>
  `fill="none" stroke="${color}" stroke-opacity="${opacity}" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round"`;
const gold = (width: number, opacity = 0.55) => ink(GOLD, width, opacity);

// the centre

const DISC = 97;
const PETAL = "M0 -34C-13.2 -37.6 -13.8 -59.9 0 -70C13.8 -59.9 13.2 -37.6 0 -34Z";
const PETAL_LIGHT = "M0 -42C-6.2 -44.2 -6.5 -57.8 0 -64C6.5 -57.8 6.2 -44.2 0 -42Z";
const PETAL_SHADE = `<path d="${PETAL}" fill="#45090f"/>`;
const petal = (base: string, light: string, vein: string, edge: string) =>
  `<path d="${PETAL}" fill="${base}"/><path d="${PETAL_LIGHT}" fill="${light}"/><path d="M0 -38V-66" stroke="${vein}"/><path d="${PETAL}" ${edge}/>`;
/** The petals shade once round the wheel, deepest at the top, so a turn can be seen. */
const UNLIT = [["#6a1219", "#8c221a"], ["#731619", "#90241a"], ["#7c1b19", "#94271a"], ["#851f19", "#98281a"],
  ["#8d231a", "#9c2a1a"], ["#96271a", "#a02c1a"], ["#9f2c1a", "#a42e1a"], ["#a8301a", "#a8301a"]].map(([base, light]) => petal(base, light, "#45090f", gold(1.2)));
const LIT = petal("#c62e16", "#dc341a", "#b42a12", `fill="none" stroke="#5e0d12" stroke-opacity=".8"`);
const rotated = (n: number, body: string) => `<g transform="rotate(${45 * n})">${body}</g>`;

/** The ring's lanterns, clockwise from the upper right. */
const RING = EIGHT.map((n) => {
  const a = (Math.PI / 4) * (n + 1);
  return [Number((89 * Math.sin(a)).toFixed(1)), Number((-89 * Math.cos(a)).toFixed(1))] as const;
});
const RIBS = [5.4, 2.1];
const TASSEL = "M-1.8 12v3.6M0 12v4.6M1.8 12v3.6";
const LANTERN = `<ellipse cx="2.5" cy="3.5" rx="8.5" ry="9" fill="#45090f"/><path d="M0 -10.9v-2.2" ${gold(1)}/><ellipse rx="8.5" ry="9" fill="url(#silk)"/><ellipse rx="8.5" ry="9" ${gold(1)}/>`
  + RIBS.map((r) => `<ellipse rx="${r}" ry="9" ${gold(0.8)}/>`).join("")
  + `<rect x="-4.2" y="-10.9" width="8.4" height="2.6" rx=".9" fill="#38161a"/><rect x="-3.6" y="8.4" width="7.2" height="2.4" rx=".9" fill="#38161a"/>`
  + `<path d="M-3.4 -10.3h5" stroke="#4a1a1e" stroke-width=".9" stroke-linecap="round"/><circle cy="11.4" r="1.3" fill="${GOLD}" fill-opacity=".55"/><path d="${TASSEL}" ${gold(0.9)}/>`;
const LIT_LANTERN = `<ellipse rx="8.5" ry="9" fill="url(#paper)"/>`
  + RIBS.map((r) => `<ellipse rx="${r}" ry="9" fill="none" stroke="#8a1a12" stroke-opacity=".55" stroke-width=".8"/>`).join("")
  + `<path d="${TASSEL}" stroke="#ff7438" fill="none"/>`;
const SILK = radial("silk", [[0, "#a02c1c"], [0.55, "#86201c"], [1, "#5e1014"]], [0.36, 0.3, 0.8]);

/** 春, 24 px, the outline of Noto Serif SC Black (NOTO_SERIF_SC_LICENSE.txt), about its own middle. */
const SPRING = `<path transform="translate(-12.05 9.16)" d="M9.38 1.25Q9.38 1.37 9.04 1.61Q8.69 1.85 8.04 2.05Q7.39 2.26 6.46 2.26H5.78V-7.97L6.43 -8.81L9.72 -7.63H9.38ZM16.03 -10.87Q16.78 -9.74 18.05 -9.06Q19.32 -8.38 20.82 -8.05Q22.32 -7.73 23.71 -7.66L23.66 -7.3Q22.63 -6.6 22.03 -5.77Q21.43 -4.94 21.34 -3.96Q19.37 -4.87 17.95 -6.64Q16.54 -8.4 15.7 -10.58ZM16.78 -0.1V0.58H7.32V-0.1ZM16.78 -7.63V-6.96H7.32V-7.63ZM16.78 -4.01V-3.34H7.32V-4.01ZM14.18 -7.63 15.72 -9.24 18.74 -6.96Q18.67 -6.86 18.53 -6.77Q18.38 -6.67 18.12 -6.62V1.25Q18.12 1.34 17.6 1.57Q17.09 1.8 16.38 1.98Q15.67 2.16 15.05 2.16H14.38V-7.63ZM13.9 -19.75Q13.85 -19.49 13.63 -19.32Q13.42 -19.15 12.96 -19.13Q12.53 -16.7 11.72 -14.42Q10.92 -12.14 9.52 -10.1Q8.11 -8.06 5.93 -6.41Q3.74 -4.75 0.55 -3.6L0.38 -3.79Q2.83 -5.47 4.43 -7.5Q6.02 -9.53 6.98 -11.74Q7.94 -13.94 8.4 -16.2Q8.86 -18.46 9.02 -20.57ZM19.18 -19.39Q19.18 -19.39 19.5 -19.15Q19.82 -18.91 20.32 -18.53Q20.81 -18.14 21.35 -17.72Q21.89 -17.3 22.32 -16.92Q22.22 -16.54 21.62 -16.54H1.99L1.8 -17.21H17.45ZM19.99 -13.2Q19.99 -13.2 20.33 -12.95Q20.66 -12.7 21.18 -12.31Q21.7 -11.93 22.26 -11.48Q22.82 -11.04 23.28 -10.66Q23.26 -10.46 23.05 -10.37Q22.85 -10.27 22.58 -10.27H1.06L0.86 -10.94H18.19ZM17.76 -16.13Q17.76 -16.13 18.06 -15.9Q18.36 -15.67 18.82 -15.32Q19.27 -14.98 19.78 -14.58Q20.28 -14.18 20.69 -13.82Q20.59 -13.44 20.02 -13.44H2.93L2.74 -14.11H16.15Z"/>`;
const ROUNDEL = 29.4;
const LIT_ROUNDEL = `${radial("warm", [[0, "#dc341a"], [1, "#b42a12"]])}<circle r="${ROUNDEL}" fill="url(#warm)"/>`;
const LIT_SPRING = `<g fill="#fff0c0">${SPRING}</g>`;

const centre = `${radialAt("disc", [[0, "#681019"], [1, "#4a0a11"]], [-22, -26, 131])}<circle r="${DISC}" fill="url(#disc)"/><circle r="${DISC}" ${gold(1.5)}/>`
  + `<circle cx="1" cy="1.6" r="30" fill="#45090f"/><circle r="30" fill="#38161a"/><path d="M-27 -6a28 28 0 0 1 22 -21.6a34 34 0 0 0 -17 22.6Z" fill="#4a1a1e"/>`
  + `<circle r="30" ${gold(1.2)}/><circle r="25.5" ${gold(0.8, 0.3)}/><g fill="${GOLD}" fill-opacity=".42">${SPRING}</g>`;

/** The wheel unlit: petals, the dots between them, large and small by turns, and the ring's lanterns. */
const wheel = SILK
  + EIGHT.map((n) => `<g transform="translate(2 3)">${rotated(n, PETAL_SHADE)}</g>${rotated(n, UNLIT[n])}${rotated(n + 0.5, `<circle cy="-60" r="${n % 2 ? 2.6 : 3.4}" fill="${GOLD}" fill-opacity=".3"/>`)}`).join("")
  + RING.map(([x, y]) => `<g transform="translate(${x} ${y})">${LANTERN}</g>`).join("");

// the rest of the mat

/** Specks of gold paper across the zone: x, y, size, turn. */
const SPECKS = [[472, 95.5, 2, 53], [100.7, 104.2, 2.2, 71], [55.2, 65, 1.5, 73], [356.1, 15.9, 2.6, 87], [87.1, 10.8, 2, 5], [103.5, 53.5, 1.4, 42], [166.3, 51.2, 1.7, 6], [392.7, 83.3, 2.4, 35], [465, 96.4, 2.6, 36], [44.7, 126.3, 2.3, 24], [51.7, 70.5, 2.6, 68], [67.2, 54.3, 1.5, 5], [408.1, 41.4, 2.1, 40], [103.7, 145.6, 1.6, 58], [66.5, 87.1, 1.7, 24], [495.4, 159, 1.8, 80], [113.8, 82.1, 2.4, 58], [58.4, 194, 1.7, 23], [395.9, 69.8, 1.8, 7], [53.2, 117.6, 1.7, 54], [489.5, 98.9, 2.1, 78], [99.8, 37, 2.5, 74], [133.2, 43.7, 2.3, 85], [106.7, 186.6, 2.5, 54], [137, 162.9, 2.1, 26], [96.1, 143.4, 1.5, 21], [96.5, 77.3, 2.1, 12], [500.2, 131.5, 2.2, 53], [78.5, 14.6, 1.4, 82], [359.9, 189, 1.4, 57]];
const ZONE: Box = [0, 0, 518, 218];
const specks = `<g fill="${GOLD}" fill-opacity=".24">${SPECKS.map(([x, y, s, a]) => `<path transform="translate(${x} ${y}) rotate(${a})" d="M0 0h${s}v${s}h-${s}Z"/>`).join("")}</g>`;

const FAN = "M19.9 12.6C22.8 8.8 32 11.6 34.7 17.3C29.1 20.5 20 17.3 19.9 12.6ZM17.1 17.1C21.4 15.1 28.3 21.7 28.1 28.1C21.7 28.3 15.1 21.4 17.1 17.1ZM12.6 19.9C17.3 20 20.5 29.1 17.3 34.7C11.6 32 8.8 22.8 12.6 19.9Z";
const CORNER = `<path d="M9 9H16A7 7 0 0 1 9 16Z${FAN}" fill="${GOLD}" fill-opacity=".24"/><path d="M56 6H6V56M40 6A34 34 0 0 1 6 40M35.5 9A29.5 29.5 0 0 1 9 35.5L9 9Z${FAN}" ${gold(1.2, 0.38)}/>`;
const corner = (at: "tl" | "tr" | "bl" | "br", x: 1 | -1, y: 1 | -1, opacity: number): Still => ({
  at, opacity, ...drawn([x > 0 ? 0 : -60, y > 0 ? 0 : -60, 60, 60], `<g transform="scale(${x} ${y})">${CORNER}</g>`) });

const prop = (at: WindowId, body: string): Still => ({
  at, ...drawn([-WINDOW_BOX / 2, -WINDOW_BOX / 2, WINDOW_BOX, WINDOW_BOX], inWindow(body)) });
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
});

// the lanterns in the corner

const RED_SILK = ball("silk", ["#ff8272", "#e2474a", "#b3212b", "#6d0f1c"]);
const small = (x: number) => `<rect x="${x - 2.5}" y="-2.5" width="5" height="1.6" fill="#3a2026"/><ellipse cx="${x}" cy="4" rx="5" ry="6" fill="url(#silk)"/><path d="M${x} -2V10" stroke="#f2d27c" stroke-opacity=".5" stroke-width=".6"/><rect x="${x - 2}" y="9.6" width="4" height="1.4" fill="#3a2026"/><path d="M${x - 0.7} 11h1.4l.4 4h-2.2z" fill="#b3212b"/>`;
const smallLit = (id: string, x: number): Part => ({ id, ...drawn([x - 6, -3, 12, 14], `${PAPER_LIGHT}<ellipse cx="${x}" cy="4" rx="5" ry="6" fill="url(#paper)"/><path d="M${x} -2V10" stroke="#ffe9a8" stroke-opacity=".6" stroke-width=".6"/>`) });
const CAPS = `<rect x="18" y="1" width="16" height="4" rx="1.5" fill="#3a2026"/><rect x="19" y="31" width="14" height="4" rx="1.5" fill="#3a2026"/>`;
const bigRibs = (stroke: string, opacity: number) => [4.5, 10, 15, 19].map((r) => `<ellipse cx="26" cy="18" rx="${r}" ry="14" fill="none" stroke="${stroke}" stroke-opacity="${opacity}" stroke-width=".8"/>`).join("");
/** The cords the three hang by, from the table's top edge, this far above the slot. */
const EDGE = -46;
const cords = [-10, 66].map((x) => `<path d="M${x} ${EDGE - 4}V-2" stroke="#3a2026"/>`).join("")
  + `<path d="M26 ${EDGE - 4}V2" stroke="#2a1a1a" stroke-width="2.6"/><path d="M25.4 ${EDGE - 4}V2" stroke="#4a2e2a" stroke-width=".8"/><circle cx="26" cy="${EDGE + 1.5}" r="2.6" fill="#c9a04a"/>`;

const on = (id: string, body: string, box: Box = round(DISC)): Part => ({ id, at: "centre", ...drawn(box, body) });
const centreLights: Part[] = [
  on("rim", `${radial("rim", [[0, "#ffc878", 0], [0.815, "#ffc878", 0], [0.905, "#ffc878", 0.22], [1, "#ffc878", 0]])}<circle r="106" fill="url(#rim)"/>`, round(106)),
  on("floor", `${radial("floor", [[0, "#b42a12", 0.92], [0.55, "#b42a12", 0.74], [1, "#b42a12", 0]])}<circle r="${DISC}" fill="url(#floor)"/>`),
  { id: "wheel", at: "centre", box: round(110), parts: [
    { id: "unlit", ...drawn(round(110), wheel) },
    ...EIGHT.map((n): Part => ({ id: `petal${n}`, ...drawn(round(72), rotated(n, LIT)) })),
    ...RING.map(([x, y], n): Part => ({ id: `ring${n}`, ...drawn([x - 10, y - 10, 20, 28], `${PAPER_LIGHT}<g transform="translate(${x} ${y})">${LIT_LANTERN}</g>`) })),
  ] },
  on("roundel", LIT_ROUNDEL, round(30)),
  on("spring", LIT_SPRING, round(16)),
];
const LIGHTS = ["rim", "floor", ...EIGHT.map((n) => `petal${n}`), ...EIGHT.map((n) => `ring${n}`), "roundel", "spring", "lit", "left", "right", ...LIT_IDS];
const DARK: Pose = Object.fromEntries(LIGHTS.map((id) => [id, { opacity: 0 }]));
const swing: Row[] = [[0, turn(0)], [200, turn(5)], [480, turn(-3)], [800, turn(0)]];
const light: Act = { ms: 1700, rows: {
  lantern: swing, lit: fade(0, 250), left: fade(250, 250), right: fade(500, 250),
  ...Object.fromEntries(EIGHT.map((n) => [`ring${n}`, fade(350 + 80 * n, 150)])),
  ...Object.fromEntries(EIGHT.map((n) => [`petal${n}`, fade(1200 + 40 * n, 160)])),
  roundel: fade(1040, 160), spring: fade(1100, 160), floor: fade(1150, 350), rim: fade(1400, 250),
  // the props light behind whatever comes next
  ...lightUp(1750, 210, 300) } };
const douse: Act = { ms: 1500, rows: {
  lantern: swing, right: fadeOut(1050, 150), left: fadeOut(1150, 150), lit: fadeOut(1250, 250),
  ...Object.fromEntries(EIGHT.map((n) => [`ring${n}`, fadeOut(600 + 55 * n, 130)])),
  ...Object.fromEntries(EIGHT.map((n) => [`petal${n}`, fadeOut(100 + 35 * n, 140)])),
  rim: fadeOut(0, 200), floor: fadeOut(100, 300), spring: fadeOut(480, 120), roundel: fadeOut(520, 140),
  ...goDark(50, 160) } };
/** Two whole turns, fast first with a long ease out, a little past and back: it rests as it was. */
const spin: Act = { ms: 2600, ease: "cubic-bezier(0.12, 0.7, 0.2, 1)", rows: { wheel: [[0, turn(0)], [2150, turn(732)], [2600, turn(720)]] } };
const lanterns: Widget = {
  slot: "R", names: { en: "Lanterns", zh: "灯笼", hant: "燈籠" }, plays: ["props"], hero: "lit",
  parts: [
    ...centreLights, ...lit,
    { id: "cords", ...drawn([-18, EDGE - 4, 104, 22 - EDGE], RED_SILK + cords + small(-10) + small(66)) },
    smallLit("left", -10), smallLit("right", 66),
    { id: "lantern", origin: [26, 0], ...drawn([4, -8, 44, 56], `${RED_SILK}<path d="M26 -8V4" stroke="#3a2026" stroke-width="1.2"/><ellipse cx="26" cy="18" rx="21" ry="14" fill="url(#silk)"/>${bigRibs("#f2d27c", 0.55)}${CAPS}<circle cx="26" cy="36.5" r="1.6" fill="#b3212b"/><path d="M24.5 37h3l1 9h-5z" fill="#b3212b"/>`),
      parts: [{ id: "lit", ...drawn([4, 0, 44, 36], `${PAPER_LIGHT}<ellipse cx="26" cy="18" rx="21" ry="14" fill="url(#paper)"/>${bigRibs("#ffe9a8", 0.6)}${CAPS}`) }] },
  ],
  start: "dark",
  festive: "lit",
  states: {
    dark: { pose: DARK, on: { tap: { act: "light", to: "lit" }, won: { act: "light", to: "lit" }, sparked: { act: "spin", to: "dark" } } },
    lit: { pose: {}, on: { tap: { act: "douse", to: "dark" }, deal: { act: "douse", to: "dark" }, sparked: { act: "spin", to: "lit" } } },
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
/** The paper that flies from 春 to the lanterns: where each lands, its turn, width and height; red, then gold. */
const PAPER = [[28.5, -79.4, -276, 14.2, 7], [56.4, -51.3, 220, 12.4, 7.6], [74.2, 1.3, -211, 12.1, 8.2], [69.8, 47.9, -171, 13.7, 6.8], [36.4, 78.1, -266, 14.9, 6.8],
  [-18.1, 76.3, -231, 13.9, 6.9], [-72.6, 41.6, 195, 12.8, 6.8], [-74.6, 6.5, 273, 13.6, 7.7], [-58.3, -47.1, 273, 13.2, 7.1], [-26.3, -79.6, -188, 14.8, 8.4]];
const paper = ([, , , w, h]: number[], n: number) => `<rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="1.2" fill="${n % 2 ? "#956e1d" : "#dc341a"}"/><rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${(h * 0.4).toFixed(1)}" rx="1.2" fill="#fff" fill-opacity=".1"/>`;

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
  ...Object.fromEntries(PAPER.map(([x, y, a], n) => {
    const t = HIT + 20 + 15 * (n % 4);
    return [`paper${n}`, [[0, move(0, 0), 0], [t, move(0, 0), 0], [t + 40, move(0, 0), 1], [t + 480, move(x * 0.9, y * 0.9, Math.round(a * 0.8)), 1], [t + 1000, move(x, y, a), 0]] satisfies Row[]];
  })),
};
const held = heldAt(spent, HIT + 450, 1000);
const go: Act = {
  ms: END,
  still: { ...held, pose: { ...held.pose, spark: { opacity: 0 } } },
  rows: { ...spent,
    spark: ({ centre: [cx, cy] }) => {
      const there = move(cx - FOOT[0], cy - FOOT[1]);
      return [[0, move(0, 0), 0], [popAt(3) + 40, move(0, 0), 0], [popAt(3) + 60, move(0, 0), 1], [HIT, there, 1], [HIT + 50, there, 0]];
    } },
};
const UNSEEN = ["fuse", "spark", ...CRACKERS.map((_, n) => `burst${n}`), ...PAPER.map((_, n) => `paper${n}`)];
const off = { act: "go", to: "hung", sparks: [{ to: "R", at: HIT }] } as const;
const firecrackers: Widget = {
  slot: "E", names: { en: "Firecrackers", zh: "鞭炮", hant: "鞭炮" }, plays: ["centre"],
  // beside the centre art, on the widest free column on that side, and clear of the lanterns on an
  // upright iPad, where that column is gone; its cord runs up to the table's edge
  spot: { side: "centre", x: 180, inFrom: 100, y: 45, draw: [44, 76], hit: [56, 90], spark: [49, 28], solid: true },
  parts: [
    ...PAPER.map((p, n) => on(`paper${n}`, paper(p, n), round(9))),
    { id: "string", origin: TOP, ...drawn([0, -10, 44, 88], `<circle cx="22" cy=".8" r="2.4" fill="#8a6a3a"/><path d="${STRING}" stroke="#5e0d18" stroke-width="2" fill="none" stroke-linejoin="round"/>`),
      parts: CRACKERS.map(([x, y, lean], n) => ({ id: `cracker${n}`, ...drawn(about([x, y], 13), placed([x, y], `<g transform="rotate(${lean}) scale(1.8)">${cracker}</g>`)) })) },
    ...CRACKERS.map(([x, y], n) => ({ id: `burst${n}`, ...drawn(about([x, y], 22), placed([x, y], burst)) })),
    { id: "fuse", ...drawn(about(TOP, 7), placed(TOP, dot(2.2, 6))) },
    { id: "spark", ...drawn(about(FOOT, 8), placed(FOOT, dot(2.6, 7.5))) },
  ],
  start: "hung",
  states: { hung: { pose: Object.fromEntries(UNSEEN.map((id) => [id, { opacity: 0 }])), on: { tap: off, won: off } } },
  acts: { go },
  cooldown: 1200,
};

const art: BoardArt = {
  still: [
    { at: "zone", ...drawn(ZONE, specks) },
    { at: "centre", ...drawn([-105, -106, 210, 212], centre) },
    corner("tl", 1, 1, 1), corner("tr", -1, 1, 1), corner("bl", 1, -1, 0.5), corner("br", -1, -1, 0.5),
    prop("window-tl", oranges), prop("window-tr", envelope), prop("window-bl", branch(bloom(false))), prop("window-br", coins),
  ],
  // the paper flies out under the wheel, so the firecrackers are drawn first
  widgets: [firecrackers, lanterns],
};
export default art;
