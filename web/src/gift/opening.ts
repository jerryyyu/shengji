// The opening: the letter lifts away, the ribbon is pulled off, the box
// squashes, the lid flies off in a burst of light and snow, and the board rises
// out with its snow globe. The pictures' moves are the browser's own (Web
// Animations on transform and opacity), so they play on when the page is busy;
// the ribbon, the lid in flight and the inside are drawn by the same clock
// (art/live.ts). Units are the scene's (scene.ts), but the letter's and the
// title's, which are px.
import { POP } from "./art/box/lid";
import type { Live } from "./art/live";
import { UNDONE } from "./art/ribbon/model";

/** How long the opening takes, and how long the slow flakes fall after it. */
export const OPENING_MS = 3200;
const SNOW_MS = 10_000;
/** Reduce Motion: the closed gift fades out, the open one in. */
const FADE_OUT_MS = 260;
const FADE_IN_MS = 340;
/** What is heard of the opening, by when: the very moments its solids are drawn
 *  by, so one that moves takes its sound along (sound.ts). */
export const HEARD = { ribbon: UNDONE, air: POP } as const;
/** Under Reduce Motion no ribbon is pulled: the air, as the open gift fades in. */
export const HEARD_STILL = { air: FADE_OUT_MS } as const;

/** Moved by x and y, turned by degrees, and grown across and (else as much) down. */
type Move = readonly [x: number, y: number, turn: number, wide: number, high?: number];
/** At `ms` the part stands moved so, as strong as `seen`. */
type Row = readonly [ms: number, move: Move, seen?: number];
interface Track { ease: string; rows: readonly Row[];
  /** Row by row, how far it leans back and turns aside in space, in degrees. */
  lean?: readonly (readonly [back: number, aside: number])[] }

const OUT = "cubic-bezier(.2,.8,.2,1)";
const FALL = "cubic-bezier(.45,0,.85,.6)";
const SMOOTH = "cubic-bezier(.45,0,.25,1)";
const REST: Move = [0, 0, 0, 1];
const BOX: Track = { ease: SMOOTH, rows: [[0, REST], [200, [0, 0, 0, 1.03, 0.96]], [330, [0, 0, 1.6, 1]], [560, [0, 0, 2.3, 1]], [720, [0, 0, 1.4, 1]], [820, [0, 0, -0.9, 1]], [900, REST],
  [POP, [0, 0, 0, 1.08, 0.88]], [1090, [0, -5, 0, 0.95, 1.08]], [1260, [0, 0, 0, 1.02, 0.98]], [1420, REST], [2350, [0, 9, 0, 0.88]]] };

/** One picture of thrown snow, from `at`: turned by `turn` at first, on by `spin`, drifting `aside`. */
const thrown = (at: number, [turn, spin, aside]: readonly [number, number, number], lift: number): Track => ({ ease: OUT, rows: [
  [0, [0, 0, turn, 0.1], 0], [at, [0, 0, turn, 0.1], 0], [at + 130, [0, -12, turn + 8 * spin, 0.46], 1], [at + 760, [aside * 0.5, -44 - lift * 0.5, turn + 34 * spin, 1.02], 0.95],
  [at + 1500, [aside, -30 - lift * 0.5, turn + 52 * spin, 1.3], 0.5], [at + 2050, [aside * 1.2, -4, turn + 60 * spin, 1.42], 0]] });

/** Each part's way through the opening, by its id. The board comes to rest
 *  `lift` higher where there is more sky over it. */
export const tracks = (lift: number): Readonly<Record<string, Track>> => ({
  card: { ease: SMOOTH, rows: [[0, [0, 0, -1.2, 1], 1], [150, [0, 3, -1.2, 1], 1], [520, [-10, -40, -8, 0.96], 0]] },
  // it stays where it falls, on the snow
  sprig: { ease: FALL, rows: [[0, REST], [330, REST], [420, [-3, 4, -16, 1]], [720, [-80, 121, -150, 1]], [770, [-86, 115, -163, 1]], [830, [-90, 121, -170, 1]]] },
  back: BOX, front: BOX,
  // the solid lid, drawn from here on, takes its place in one step
  lid: { ease: "linear", rows: [[0, REST, 1], [POP, REST, 1], [POP, REST, 0]] },
  lipShadow: { ease: "linear", rows: [[0, REST, 1], [POP, REST, 1], [1110, REST, 0]] },
  glow: { ease: SMOOTH, rows: [[0, [0, 0, 0, 0.4], 0], [POP, [0, 0, 0, 0.4], 0], [1110, [0, 0, 0, 1.08], 1], [1700, [0, 0, 0, 1.2], 0.78], [2600, [0, 10, 0, 1], 0.5]] },
  puff: { ease: OUT, rows: [[0, [0, 0, 0, 0.15], 0], [POP, [0, 0, 0, 0.15], 0], [1090, [0, -10, 0, 0.5], 0.85], [1700, [0, -40, 0, 1.05], 0]] },
  // each picture turns as one piece, so no two turn alike: together they read as loose flakes
  thrown1: thrown(1000, [0, 1, 14], lift), thrown2: thrown(1030, [40, -0.8, -18], lift), thrown3: thrown(1060, [-30, 0.35, 6], lift),
  thrown4: thrown(1090, [20, -0.3, 22], lift), thrown5: thrown(1115, [-50, 0.65, -10], lift), thrown6: thrown(1145, [10, -0.55, -26], lift),
  board: { ease: SMOOTH, rows: [[0, [3, 123, 0, 0.3], 0], [1130, [3, 123, 0, 0.3], 0], [1220, [3, 112, 0, 0.32], 1], [1560, [3, 58, -5, 0.42], 1],
    [1960, [1, 13 - lift * 0.7, 2, 0.85], 1], [2260, [0, -7 - lift, -3, 1.045], 1], [2640, [0, -lift, -2, 1], 1]],
    lean: [[0, 0], [0, 0], [26, -12], [22, -9], [11, -4], [3, 0], [0, 0]] },
  globe: { ease: SMOOTH, rows: [[0, [0, 8 - lift, 0, 0], 0], [2380, [0, 8 - lift, 0, 0], 0], [2640, [0, -2 - lift, -5, 1.14], 1], [2900, [0, -lift, 0, 1], 1]] },
  title: { ease: OUT, rows: [[0, [0, 6, 0, 1], 0], [2250, [0, 6, 0, 1], 0], [2700, REST, 1]] },
});

const styled = ([x, y, turn, wide, high = wide]: Move) => `translate(${x}px,${y}px) rotate(${turn}deg) scale(${wide},${high})`;
const leaning = (move: string, [back, aside]: readonly [number, number]) => `perspective(520px) ${move} rotateX(${back}deg) rotateY(${aside}deg)`;

/** `track` as key frames over the whole opening, its last row held to the end. */
export function framesOf({ rows, ease, lean }: Track): Keyframe[] {
  const frames = rows.map(([ms, move, opacity], n): Keyframe => ({
    offset: ms / OPENING_MS, easing: ease, transform: lean ? leaning(styled(move), lean[n]) : styled(move), ...(opacity === undefined ? {} : { opacity }) }));
  return [...frames, { ...frames[frames.length - 1], offset: 1 }];
}

const HELD = { fill: "forwards" } as const;
const canMove = typeof Element !== "undefined" && typeof Element.prototype.animate === "function";
const named = (gift: Element, name: string) => [...gift.querySelectorAll<HTMLElement>(`[data-${name}]`)];
const sized = (gift: Element, name: string) => parseFloat(getComputedStyle(gift).getPropertyValue(name)) || 0;
/** Changes when the gift is laid out another way: a phone turned, a window resized past a step. */
export const layoutOf = (gift: Element): string => [sized(gift, "--s"), sized(gift, "--lift")].join();

/** The parts on their way through the opening. */
function play(gift: Element): Animation[] {
  const plan = tracks(sized(gift, "--lift"));
  return named(gift, "part").flatMap((el) => {
    const track = plan[el.dataset["part"] ?? ""];
    return track ? [el.animate(framesOf(track), { duration: OPENING_MS, ...HELD })] : [];
  });
}
/** The viewer comes this much closer as the lid goes, to the board (in the scene's units). */
const [CLOSER, TOWARDS] = [1.035, [163, 196]] as const;
function comeCloser(gift: Element): Animation[] {
  const by = TOWARDS.map((at) => `${sized(gift, "--s") * at * (1 - CLOSER)}px`).join(" ");
  const far = { scale: "1", translate: "0px 0px" };
  return [...gift.querySelectorAll(".gift-scene")].map((el) => el.animate([far, { ...far, offset: 0.3 }, { scale: String(CLOSER), translate: by }],
    { duration: OPENING_MS, easing: "ease-in-out", ...HELD }));
}
const finish = (runs: readonly Animation[]) => { for (const run of runs) run.finish(); };

/** Stands the open gift as it is laid out now: as `closer` as the opening came, or as far as Reduce Motion leaves it. */
export function standOpen(gift: Element, closer: boolean): void {
  if (!canMove) return;
  const before = [...named(gift, "part"), ...gift.querySelectorAll(".gift-scene")].flatMap((el) => el.getAnimations());
  finish([...play(gift), ...(closer ? comeCloser(gift) : [])]);
  for (const run of before) run.cancel();
}

/** Opens the gift; `opened` once it is. When `still` (Reduce Motion), or with
 *  no canvas to be had (`live` null), it fades from closed to open. The answer
 *  stops waiting and stands it open. */
export function open(gift: Element, { live, still }: { live: Live | null; still: boolean }, opened: () => void): () => void {
  if (!canMove) { live?.stand(); opened(); return () => {}; }
  if (live && !still) {
    const runs = [...play(gift), ...comeCloser(gift)];
    live.run(() => Number(runs[0].currentTime ?? 0));
    const end = setTimeout(opened, OPENING_MS);
    return () => { clearTimeout(end); finish(runs); live.stand(); };
  }
  const fade = (from: number, duration: number) => named(gift, "fades").map((el) => el.animate([{ opacity: from }, { opacity: 1 - from }], { duration, ...HELD }));
  const stand = () => { standOpen(gift, false); live?.stand(); };
  fade(1, FADE_OUT_MS);
  let end = setTimeout(() => {
    stand();
    fade(0, FADE_IN_MS);
    end = setTimeout(opened, FADE_IN_MS);
  }, FADE_OUT_MS);
  return () => { clearTimeout(end); stand(); fade(0, 1); };
}

/** The slow flakes: two pictures drift down for SNOW_MS, then nothing moves. */
export function snowfall(gift: Element): void {
  if (!canMove) return;
  for (const el of named(gift, "slow")) {
    const [from, down, sway] = el.dataset["slow"] === "slow1" ? [0, 46, 9] : [-30, 62, -7];
    const at = (x: number, k: number) => `translate(${x}px,${from + down * k}px)`;
    for (const run of el.getAnimations()) run.cancel();
    el.animate([{ transform: at(0, 0), opacity: 0 }, { transform: at(sway, 0.12), opacity: 0.9, offset: 0.12 }, { transform: at(-sway * 0.6, 0.5), opacity: 0.9, offset: 0.5 },
      { transform: at(sway * 0.5, 0.9), opacity: 0.85, offset: 0.9 }, { transform: at(0, 1), opacity: 0 }], { duration: SNOW_MS });
  }
}
