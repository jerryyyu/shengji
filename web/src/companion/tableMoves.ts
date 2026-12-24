// The moves a figure makes at the table and how one is played: Web
// Animations of the box round its drawing and, under it, of its shadow's own
// box on the felt. What the game asks for is `beats.ts`; who plays what and
// when is `TableCompanions.tsx`.
import type { RefObject } from "react";
import { prefersReducedMotion } from "../motion";
import { shadeFrames, timed } from "./beats";
import type { Beat, TableMove } from "./beats";
import type { Pose } from "./Companion";
import { LIFT, clear } from "./seatZones";
import type { Layout, Spot } from "./seatZones";

/** The fidget's length. */
export const FIDGET_MS = 600;

/** A hop's peak, as a share of the figure's height: the highest of these
 *  whose rise stays clear where it stands (`hopPeak`). */
export const HOP_PEAKS = [0.28, 0.2, 0.13] as const;
/** How far a figure stretches at a hop's top: the lowest hop's fits the headroom every standing figure keeps (`LIFT`). */
const hopStretch = (peak: number): number => (peak > LIFT ? 0.06 : 0.02);
/** A hop: a deep crouch, a stretch in the air, and a landing that gives and settles. */
export function hopFrames(peak: number): Keyframe[] {
  return timed([
    { transform: "translateY(0%) scale(1, 1)" }, { transform: "translateY(0%) scale(1.08, 0.89)", offset: 0.17 },
    { transform: `translateY(-${Math.round(peak * 100)}%) scale(0.96, ${1 + hopStretch(peak)})`, offset: 0.46 },
    { transform: "translateY(0%) scale(1.08, 0.9)", offset: 0.73 }, { transform: "translateY(-1.5%) scale(0.985, 1.025)", offset: 0.87 },
    { transform: "translateY(0%) scale(1, 1)" }]);
}
/** The highest hop a figure `px` wide standing at `s` has room for: its
 *  box raised by the rise and stretch past the zone's own headroom (`LIFT`) stays
 *  clear of the table, the nameplates and the felt's top edge. */
export function hopPeak(s: Spot | null, px: number, tag: boolean, layout: Layout): number {
  const low = HOP_PEAKS[HOP_PEAKS.length - 1];
  if (!s) return low;
  return HOP_PEAKS.find((k) => clear({ x: s.x, y: s.y - Math.max(0, Math.ceil((k + hopStretch(k) - LIFT) * px)) }, px, tag, layout)) ?? low;
}

/** The moves at the table, as Web Animations of the box round the drawing,
 *  so the compositor plays them. */
export const MOVES: Record<"fidget" | "nudge" | "hop" | "cheer", { frames: Keyframe[]; ms: number; easing: string }> = {
  fidget: { ms: FIDGET_MS, easing: "ease-in-out", frames: [
    { transform: "rotate(0)" }, { transform: "rotate(-3deg)", offset: 0.35 }, { transform: "rotate(2deg)", offset: 0.7 }, { transform: "rotate(0)" }] },
  nudge: { ms: 420, easing: "linear", frames: timed([
    { transform: "translateY(0) scale(1, 1)" }, { transform: "translateY(-7%) scale(0.99, 1.02)", offset: 0.45 },
    { transform: "translateY(0) scale(1.02, 0.98)", offset: 0.8 }, { transform: "translateY(0) scale(1, 1)" }]) },
  hop: { ms: 500, easing: "linear", frames: hopFrames(HOP_PEAKS[HOP_PEAKS.length - 1]) },
  cheer: { ms: 1200, easing: "linear", frames: timed([
    { transform: "translateY(0) scale(1, 1)" }, { transform: "translateY(0) scale(1.09, 0.89)", offset: 0.08 },
    { transform: "translateY(-9%) scale(0.95, 1.05)", offset: 0.26 }, { transform: "translateY(0) scale(1.1, 0.88)", offset: 0.44 },
    { transform: "translateY(-6%) scale(0.97, 1.04)", offset: 0.62 }, { transform: "translateY(0) scale(1.06, 0.93)", offset: 0.8 },
    { transform: "translateY(0) scale(1, 1)" }]) },
};

/** A level gained: the figure pops from its old size (`from`, old over new)
 *  past its new one and settles, then cheers; one animation of the box. */
export const POP_MS = 500;
export const LEVEL_UP_MS = POP_MS + MOVES.cheer.ms;
export function levelUpFrames(from: number): Keyframe[] {
  const pop = POP_MS / LEVEL_UP_MS;
  const cheer = MOVES.cheer.frames;
  return [
    { transform: `translateY(0) scale(${from.toFixed(3)})`, offset: 0, easing: "cubic-bezier(0.3, 0.7, 0.3, 1)" },
    { transform: "translateY(0) scale(1.22)", offset: pop * 0.5 },
    { transform: "translateY(0) scale(0.95)", offset: pop * 0.78 },
    ...cheer.map((f, i) => ({ ...f, offset: pop + (1 - pop) * (f.offset ?? i / (cheer.length - 1)) })),
  ];
}

/** When the drawing's parts follow a move of the box: how long after it starts, and for how long. A hop's settle
 *  after the landing. */
export const PARTS_HOP = { hop: [40, 660], chug: [40, 760], ready: [60, 700] } as const;
/** A trick lost: when after it starts its eyes shut and its head drops, and for how long. */
export const SAD = [110, 1310] as const;

/** The two boxes a move plays on: the figure's, and its shadow's under it. */
export interface Boxes { box: RefObject<HTMLSpanElement | null>; shade: RefObject<HTMLSpanElement | null> }
/** Play `frames` on the figure's box, and what they mean for its shadow on the shadow's. */
export function animate({ box, shade }: Boxes, frames: Keyframe[], opts: KeyframeAnimationOptions): Animation[] {
  const el = box.current, under = shade.current;
  if (!el || typeof el.animate !== "function") return [];
  const ground = under ? shadeFrames(frames) : null;
  return [el.animate(frames, opts), ...(under && ground ? [under.animate(ground, opts)] : [])];
}

/** How long a move's held pose stands under Reduce Motion. */
export const STILL_BEAT_MS = 1000;

/** A move by its name, or a beat given whole. */
type Name = keyof typeof MOVES | "levelup" | Beat;
interface Played { done: Promise<void>; stop: () => void }

function moveOf(name: Name, from: number, frames: Keyframe[] | null): { frames: Keyframe[]; ms: number; easing: string } {
  if (typeof name !== "string") return name;
  if (name === "levelup") return { frames: levelUpFrames(from), ms: LEVEL_UP_MS, easing: "linear" };
  return frames ? { ...MOVES[name], frames } : MOVES[name];
}

/** How long a move takes with nothing moving: a level gained holds its badge for the whole of it, a held pose stands
 *  for its still length, and any other is over within a fidget. */
function stillMs(name: Name, ms: number, held: boolean): number {
  if (name === "levelup") return ms;
  return held ? STILL_BEAT_MS : Math.min(ms, FIDGET_MS);
}

/** A move with nothing moving: one with a held pose (the droop) stands in it for its still length. */
function standStill(el: HTMLElement | null, name: Name, ms: number): Played {
  const held = typeof name !== "string" && el ? name.still : undefined;
  const was = el?.style.transform ?? "";
  const pose = (css: string) => { if (held && el) el.style.transform = css; };
  if (held) pose(held);
  let timer = 0;
  const done = new Promise<void>((r) => { timer = window.setTimeout(r, stillMs(name, ms, !!held)); }).then(() => pose(was));
  return { done, stop: () => { window.clearTimeout(timer); pose(was); } };
}

/** Play one move on a figure's boxes, or a level gained from `from` (old size over new);
 *  resolves when it ends (at once where the element cannot animate, or under
 *  Reduce Motion, after the move's length: a level gained holds its still
 *  badge as long as the move would have taken). */
export function play(on: Boxes, name: Name, from = 1, frames: Keyframe[] | null = null): Played {
  const m = moveOf(name, from, frames);
  const el = on.box.current;
  if (!el || typeof el.animate !== "function" || prefersReducedMotion()) return standStill(el, name, m.ms);
  const all = animate(on, m.frames, { duration: m.ms, easing: m.easing });
  return { done: all[0].finished.then(() => undefined, () => undefined), stop: () => { for (const a of all) a.cancel(); } };
}

/** The Tractor's wheels and their radii, in its drawing's units. */
const WHEELS = [[".cmp-wheel-b", 72], [".cmp-wheel-f", 46]] as const;
/** Turn the Tractor's wheels in the drawing under `el` as far as it goes: `far` in figures, over the walk's own time. */
export const rollWheels = (el: HTMLElement | null, far: number, opts: KeyframeAnimationOptions): Animation[] =>
  WHEELS.flatMap(([cls, r]) => [...el?.querySelectorAll(cls) ?? []].map((g) =>
    g.animate([{ transform: "rotate(0rad)" }, { transform: `rotate(${(far * 400) / r}rad)` }], opts)));

/** What a figure's drawing does under a move of its box: its parts follow a hop, or it is sad. */
export type Parts = "hop" | "sad" | null;
/** What a figure's drawing does now: asleep while its person is away, else what is asked of it, the largest first. */
export function drawnPose({ away, up, playing, move, parts }: { away: boolean; up: boolean; playing: boolean; move: TableMove; parts: Parts }): Pose | "sad" {
  if (away) return "sleep";
  if (up) return "cheer";
  if (playing) return "react";
  if (move === "big" || move === "cheer") return "cheer";
  return parts ?? (move === "sleep" || move === "react" ? move : "idle");
}
