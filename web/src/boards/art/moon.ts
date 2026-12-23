// Moon Rooftop: a roof ridge at night, a rabbit on the eave at the upper right
// and an osmanthus branch from the top edge. The rabbit rises, the cloud leaves
// the moon and the light goes round what stands on the table; it stays lit
// until the next tap, which brings the cloud back. The branch springs in a gust
// that carries its florets across the table, under the cards.
// The middle is drawn about the middle of the trick cross, (0, 0).
import { drawn } from "../drawing";
import { fade, fadeOut, move, turn } from "../moves";
import { WINDOW_BOX } from "../slots";
import { dice } from "./moon/draw";
import { CLUSTERS, MOON_R, THINGS, branch, branchLit, cloud, eave, eaveLit, glow, petal, rim, roof, roofLit, sky } from "./moon/scene";
import type { Act, BoardArt, Box, Fixture, FixtureId, Live, Part, Pose, Row, Spark, Step, Widget } from "../types";
import moonSrc from "./moon/moon.webp";
import rabbitSrc from "./moon/rabbit.webp";
import rabbitLitSrc from "./moon/rabbit-lit.webp";
import veilSrc from "./moon/veil.webp";
import "./moon/moon.css";

// the four small things

const LIT_MS = 420;
const OUT_MS = 500;
/** A light comes or goes behind whatever its thing does next, so a tap on it is answered at once. */
const light = (id: string): Act => ({ ms: 1, rows: { [id]: fade(0, LIT_MS) } });
const dark = (id: string): Act => ({ ms: 1, rows: { [id]: fadeOut(0, OUT_MS) } });
const lean = (x: number, deg: number) => move(x, 0, deg);
/** What floats leans with the gust and rights itself; what stands on the roof does not stir. */
const LEAN: readonly Row[] = [[0, lean(0, 0)], [390, lean(-3, -7)], [806, lean(1, 3.5)], [1300, lean(0, 0)]];
function thing(name: keyof typeof THINGS, x: number, y: number, up: number): Fixture {
  const half = WINDOW_BOX / 2;
  const box: Box = [x - half, y - half, WINDOW_BOX, WINDOW_BOX];
  const { draw, shadow } = THINGS[name];
  const placed = (body: string) => drawn(box, `<g transform="translate(${box[0]} ${box[1]})">${body}</g>`);
  const stands = shadow !== undefined;
  const stir = { act: "stir", to: "dark" };
  return {
    id: `fixture-${name}` satisfies FixtureId, at: "centre", start: "dark",
    hop: { id: `prop-${name}`, foot: [x, y + (stands ? 22 : 15)], up, ...(stands ? { shadow: placed(shadow).src } : { floats: true }) },
    parts: [{ id: "body", origin: [x, y + 15], ...placed(draw(false)), parts: [{ id: "light", ...placed(draw(true)) }] }],
    states: {
      dark: { pose: { light: { opacity: 0 } }, on: { sparked: stir, glow: { act: "light", to: "lit" } } },
      lit: { pose: {}, on: { sparked: { ...stir, to: "lit" }, dim: { act: "dark", to: "dark" } } },
    },
    acts: { light: light("light"), dark: dark("light"), stir: stands ? { ms: 1, rows: {} } : { ms: 1300, rows: { body: LEAN } } },
  };
}
const THINGS_OUT: readonly Fixture[] = [thing("lantern", -128, -84, 6), thing("far", 128, -84, 6), thing("tea", -128, 90, 5), thing("cakes", 128, 90, 5)];

// the rabbit

const FRAMES = 9;
const SIDE = 52;
/** The strip of the rabbit's frames, sitting to risen, `n` along: one shows at a time. */
const frame = (n: number) => `translateX(${-n * SIDE}px)`;
const STEPS = `steps(${FRAMES - 1}, end)`;
/** It rises at once, stands from 480 ms to `down`, and sits again. */
const rising = (down: number): readonly Row[] => [[60, frame(0), null, STEPS], [480, frame(FRAMES - 1), null, "linear"], [down, frame(FRAMES - 1), null, STEPS], [down + 500, frame(0)]];
/** How far the cloud is drawn off the moon, to the right and, before it comes back, to the left. */
const OFF = 265;
const SLIDE = "cubic-bezier(0.45, 0.05, 0.3, 1)";
const aside = (x: number) => `translateX(${x}px)`;
/** How much of the cloud's streaks still show off to the side. */
const THIN = 0.3;
/** What of the rabbit's own turns warm in the moonlight, with when each does and how long it takes. */
const WARMS = [["glow", 700, 1300], ["roofLit", 1000, 900], ["eaveLit", 1250, 600], ["rabbitLit", 1300, 700]] as const;
const COOLS = [["glow", 400, 1300], ["roofLit", 700, 900], ["eaveLit", 1300, 600], ["rabbitLit", 1250, 600]] as const;
const pose = (lit: boolean): Pose => ({
  ...Object.fromEntries(WARMS.map(([id]) => [id, { opacity: lit ? 1 : 0 }])), rim: { opacity: lit ? 0 : 1 },
  veil: { transform: aside(lit ? OFF : 0) }, cloud: { transform: aside(lit ? OFF : 0), opacity: lit ? THIN : 1 }, frames: { transform: frame(0) },
});
type Lit = readonly (readonly [to: Spark["to"], at: number])[];
/** The light reaches them in turn. */
const ON: Lit = [["fixture-tea", 900], ["fixture-lantern", 1080], ["fixture-cakes", 1460], ["E", 1500], ["fixture-far", 1640]];
const OFF_AGAIN: Lit = [["fixture-lantern", 820], ["fixture-tea", 940], ["E", 1100], ["fixture-far", 1380], ["fixture-cakes", 1500]];
const reached = (all: Lit, how: "glow" | "dim"): Spark[] => all.map(([to, at]) => ({ to, how, at }));
/** Says on the table whether the moon is lit, for the cards that lie on it (moon.css). */
const tellsTable: Live = ({ part }) => ({
  play: () => {},
  rest: (state) => { part("disc")?.closest(".board-host")?.setAttribute("data-moon", state); },
});
/** A round won: it rises, and a gust follows, so one frame does not start it all; the light stays as it is. */
const won = (to: string): Step => ({ act: "rise", to, sparks: [{ to: "E", at: 250 }, { to: "fixture-far", at: 630 }, { to: "fixture-lantern", at: 1150 }] });
const rabbit: Widget = {
  slot: "R", names: { en: "Rabbit", zh: "玉兔", hant: "玉兔" }, plays: ["centre"], hero: "lit", heroCentre: true,
  parts: [
    { id: "glow", at: "centre", ...glow },
    // the moon is drawn clear; what covers it is cut to its disc
    { id: "disc", at: "centre", clip: "round", box: [-MOON_R, -MOON_R, 2 * MOON_R, 2 * MOON_R], parts: [{ id: "veil", box: [-276, -120, 560, 240], src: veilSrc }] },
    { id: "rim", at: "centre", ...rim },
    { id: "cloud", at: "centre", ...cloud },
    { id: "roofLit", at: "centre", ...roofLit },
    // its feet are at (15..54, 45), on the eave
    { id: "eave", box: [-11, 34.8, 108, 31.7], src: eave.src }, { id: "eaveLit", box: [-11, 34.8, 108, 31.7], src: eaveLit.src },
    { id: "rabbit", clip: "box", box: [0, 0, SIDE, SIDE], parts: [{ id: "frames", box: [0, 0, FRAMES * SIDE, SIDE], src: rabbitSrc, parts: [{ id: "rabbitLit", box: [0, 0, FRAMES * SIDE, SIDE], src: rabbitLitSrc }] }] },
  ],
  start: "cloudy",
  states: {
    cloudy: { pose: pose(false), on: { tap: { act: "clear", to: "lit", sparks: reached(ON, "glow") }, won: won("cloudy") } },
    lit: { pose: pose(true), on: { tap: { act: "cover", to: "cloudy", sparks: reached(OFF_AGAIN, "dim") }, won: won("lit") } },
  },
  acts: {
    clear: { ms: 2760, rows: {
      frames: rising(2200), rim: fadeOut(300, 500), ...Object.fromEntries(WARMS.map(([id, at, ms]) => [id, fade(at, ms)])),
      veil: [[350, aside(0), null, SLIDE], [1950, aside(OFF)]], cloud: [[350, aside(0), 1, SLIDE], [1950, aside(OFF), THIN]],
    } },
    cover: { ms: 2560, rows: {
      frames: rising(2000), rim: fade(1500, 700), ...Object.fromEntries(COOLS.map(([id, at, ms]) => [id, fadeOut(at, ms)])),
      // unseen, it goes round to the left and comes in from there
      veil: [[300, aside(-OFF - 20), null, SLIDE], [1900, aside(0)]],
      cloud: [[0, aside(OFF), THIN, "linear"], [280, aside(OFF), 0, "linear"], [281, aside(-OFF), 0, SLIDE], [1900, aside(0), 1]],
    } },
    rise: { ms: 1800, rows: { frames: rising(1200) } },
  },
  live: tellsTable,
  cooldown: 300,
};

// the branch

/** The branch's drawing hangs from (44, 0) of its own px, this far left of its slot. */
const IN = -14;
const SWINGS = [[0, 0], [153, -10], [442, 6.5], [782, -3.6], [1122, 1.8], [1428, -0.6], [1700, 0]] as const;
const swing: readonly Row[] = SWINGS.map(([ms, deg]): Row => [ms, turn(deg)]);
const FLORETS = 26;
const FLORET = petal([0, 0, 7, 7]);
const GUST_MS = 3700;
/** Where one floret sets out from, in its slot, and its way down across the table. */
function drift(n: number, roll: () => number): { part: Part; rows: readonly Row[]; held: Pose[string] } {
  const [x, y] = CLUSTERS[n % CLUSTERS.length];
  const box: Box = [IN + x + (roll() - 0.5) * 8 - 3.5, y + (roll() - 0.5) * 6 - 3.5, 7, 7];
  const [size, dx, dy, sway, spin] = [0.8 + roll() * 0.7, -(190 + roll() * 380), 110 + roll() * 150, 14 + roll() * 22, (roll() < 0.5 ? -1 : 1) * (300 + roll() * 520)];
  const [from, ms] = [90 + roll() * 700, 2000 + roll() * 850];
  const rows = Array.from({ length: 7 }, (_, j): Row => {
    const k = j / 6;
    const [across, down] = [dx * (1 - (1 - k) ** 1.6), dy * (0.25 * k + 0.75 * k * k) + Math.sin(k * 9 + n) * sway * k];
    return [Math.round(from + ms * k), `${move(across, down, spin * k)} scale(${(size * (1 - 0.25 * Math.abs(Math.sin(k * 7 + n)))).toFixed(2)}, ${size.toFixed(2)})`, [0, 1, 1, 1, 1, 0.7, 0][j]];
  });
  return { part: { id: `floret${n}`, box, src: FLORET }, rows, held: { transform: move(dx * 0.7, dy * 0.6, spin), opacity: n < 7 ? 1 : 0 } };
}
const roll = dice(29);
const DRIFTS = Array.from({ length: FLORETS }, (_, n) => drift(n, roll));
const still: Pose = Object.fromEntries(DRIFTS.map(({ part }) => [part.id, { opacity: 0 }]));
const LIT = { opacity: 1 };
const DARK = { opacity: 0 };
/** A gust, the blossom as bright as it is: what floats leans as it passes. */
const gust = (to: string): Step => ({ act: to === "lit" ? "gustLit" : "gust", to, sparks: [{ to: "fixture-far", at: 380 }, { to: "fixture-lantern", at: 900 }] });
/** Under Reduce Motion seven florets show for a moment on their way, and nothing swings. */
const gusting = (bloom: Pose[string]): Act => ({ ms: GUST_MS, ease: "linear",
  rows: { swing: swing.map(([ms, how]): Row => [ms, how, null, "ease-out"]), ...Object.fromEntries(DRIFTS.map(({ part, rows }) => [part.id, rows])) },
  still: { ms: 1200, pose: { ...Object.fromEntries(DRIFTS.map(({ part, held }) => [part.id, held])), bloom } } });
const osmanthus: Widget = {
  slot: "E", names: { en: "Osmanthus", zh: "桂花", hant: "桂花" },
  spot: { side: "centre", x: 177, inFrom: 100, y: 45, draw: [44, 90], hit: [56, 90], spark: [44, 78], solid: true },
  parts: [
    { id: "swing", box: [IN, 0, 72, 96], origin: [IN + 44, 0], src: branch.src, parts: [{ id: "bloom", box: [IN, 0, 72, 96], src: branchLit.src }] },
    ...DRIFTS.map(({ part }) => part),
  ],
  start: "dark",
  states: {
    dark: { pose: { ...still, bloom: DARK }, on: { tap: gust("dark"), sparked: { act: "gust", to: "dark" }, trick20: { act: "stir", to: "dark" }, glow: { act: "light", to: "lit" } } },
    lit: { pose: { ...still, bloom: LIT }, on: { tap: gust("lit"), sparked: { act: "gustLit", to: "lit" }, trick20: { act: "stir", to: "lit" }, dim: { act: "dark", to: "dark" } } },
  },
  acts: { gust: gusting(DARK), gustLit: gusting(LIT), stir: { ms: 1700, ease: "ease-out", rows: { swing } }, light: light("bloom"), dark: dark("bloom") },
  cooldown: 200,
};

const MOON_HALF = 100;
const art: BoardArt = {
  still: [
    { at: "ground", ...sky }, { at: "ground", ...roof },
    { at: "centre", box: [-MOON_HALF, -MOON_HALF, 2 * MOON_HALF, 2 * MOON_HALF], src: moonSrc },
  ],
  fixtures: THINGS_OUT,
  widgets: [rabbit, osmanthus],
};
export default art;
