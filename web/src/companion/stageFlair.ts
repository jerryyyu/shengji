// The Collection's stage shows a companion as the table will: it comes in
// its own way as its tile is tapped, a tap on the felt walks it there in
// its own gait, and at rest it takes the table's own moments in turn (a
// stroll, its habit, ready for a turn, a lean to watch, the droop of a big
// trick lost). A store character's material plays with each as at the
// table (its trail on the stroll, its cue at rest, its burst on Big play,
// its accent on its special, one piece falling as it droops, its shower on
// a round won), whole on every device, so the stage shows what the game
// has and what a store character adds with no words. Nothing moves under Reduce Motion, where a
// store character has three still pieces at its feet, or while the stage is
// off screen.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { MouseEvent, RefObject } from "react";
import { prefersReducedMotion } from "../motion";
import { BIG, DROOPS, GROW, LOOK_BACK_MS, LOOK_MS, LUNGE_BACK, LUNGE_REACH, PERKS, RELAX, TURN_BLINK_MS, TURN_FIRST_MS, lookFrames, lungeFrames, reachOfFrames, shadeFrames, turnFrames } from "./beats";
import type { Pose } from "./Companion";
import { DRAWINGS } from "./kinds";
import type { DrawnKind } from "./kinds";
import { ARRIVES, GAITS, LUNGERS, PLAIN_GAIT, QUIRKS, accentPieces, burstPieces, cuePieces, droopPiece, entrancePieces, fitted, gaitFrames, grow, materialOf, restPieces, showerPieces,
  trailPieces, walkAt } from "./flair";
import type { Beat } from "./beats";
import type { Gait, Stance } from "./flair";
import type { Spot } from "./seatZones";
import { useCue, useFlairLayer } from "./flairHooks";
import { FullTier } from "./flairLayer";
import type { TierSampler } from "./flairLayer";
import { shadeAside } from "./shadeAside";
import { animate } from "./tableMoves";
import { Wheels } from "./wheels";

/** The stage's stroll is the table's: half a second a figure's width, 1.2 s at least for a tap, 3 s at most. */
const STROLL_MS_PER_FIGURE = 500;
const TAP_MS: readonly [number, number] = [1200, 3000];
const TRAIL_STEP_MS = 520;
/** What a figure at rest on the stage does by itself, in turn: the table's own moments, so the stage shows what
 *  the game has. A stroll (its gait, and a store character's trail), its habit, getting ready as a turn
 *  arrives, a lean to watch a card, the droop of a big trick lost, and for a store character a round won (its
 *  special under its shower). */
export const STAGE_MOMENTS = ["stroll", "habit", "ready", "stroll", "watch", "loss", "win"] as const;
export type StageMoment = (typeof STAGE_MOMENTS)[number];
/** The least time between two of them, and how soon after it is selected the first comes. */
export const STAGE_MOMENT_MS = 4000;
const FIRST_MOMENT_MS = 2200;
/** How long it stands ready, and leans to watch, before it settles. */
const HELD_MS = 1100;
/** The longest a way in and its entrance run. */
const ENTRANCE_MS = 1400;
/** How long it stands where a tap or a stroll left it before it walks back to its spot (the stage's middle). */
export const STAGE_RETURN_MS = 3000;
const OWNER = "stage";
/** The stage paints a store character whole on every device (`FullTier`). */
const WHOLE = new FullTier();
/** The least a piece's flight is on the stage, however close the figure stands to the felt's edge. */
const LEAST_FLY = 20;

/** A felt the figure walks across, not only along: where it rests, its walks and its steps, each in px from where
 *  it stands untranslated (`origin`, its feet, in px from the felt's corner). */
export interface Roam {
  origin: Spot;
  rest: Spot;
  /** A walk toward `to`, as the points it turns at: first `from`, last where it stops. */
  route: (from: Spot, to: Spot) => Spot[];
  /** The nearest point to `p` it may stand at. */
  near: (p: Spot) => Spot;
  /** How far it may step across from `p` toward `dir`. */
  room: (p: Spot, dir: 1 | -1) => number;
  /** Where its `k`th stroll by itself goes from its spot. */
  stroll: (k: number) => Spot;
}

/** How a felt other than the Collection's plays its figure: the moments it takes at rest, in turn; where it
 *  stands at rest and the span its middle keeps to (every walk, stroll and lunge), in px from the felt's
 *  middle, or the area it roams; the tier its pieces are painted at. */
export interface StageOptions {
  moments?: readonly StageMoment[];
  rest?: number;
  range?: readonly [number, number];
  roam?: Roam | undefined;
  sampler?: TierSampler;
}

/** Where a walk through `pts` has the figure at `share` of its time, on the walk's own ease-in-out (`walkAt`'s),
 *  at that share of the walk's whole length. */
export function alongAt(pts: readonly Spot[], share: number): Spot {
  const e = walkAt({ x: 0, y: 0 }, { x: 1, y: 0 }, share).x;
  const lens = pts.slice(1).map((p, i) => Math.hypot(p.x - pts[i].x, p.y - pts[i].y));
  let left = e * lens.reduce((a, b) => a + b, 0);
  for (let i = 0; i < lens.length; i++) {
    if (left <= lens[i] || i === lens.length - 1) {
      const t = lens[i] > 0 ? Math.min(1, left / lens[i]) : 1;
      return { x: pts[i].x + (pts[i + 1].x - pts[i].x) * t, y: pts[i].y + (pts[i + 1].y - pts[i].y) * t };
    }
    left -= lens[i];
  }
  return pts[pts.length - 1];
}

const at2 = (p: Spot) => `translate(${p.x}px, ${p.y}px)`;

export interface StageRefs {
  felt: RefObject<HTMLDivElement | null>; walk: RefObject<HTMLSpanElement | null>; face: RefObject<HTMLSpanElement | null>;
  move: RefObject<HTMLSpanElement | null>;
  /** Its shadow's box on the felt, and the box that keeps it to its side (`Shade`). */
  shade: RefObject<HTMLSpanElement | null>; shadeSide: RefObject<HTMLSpanElement | null>;
  back: RefObject<HTMLCanvasElement | null>; front: RefObject<HTMLCanvasElement | null>;
}

/** The stage's walks and pieces for `kind` drawn `size` px wide, in `pose`
 *  (`poseKey` tells one play of a pose from the next), `paused` while off
 *  screen; `arrives` counts the taps that selected it (0 for the page's
 *  first figure, which is drawn settled): each plays its way in once.
 *  `special` plays the drawing's special (a round won, in the stage's own turn of moments). `onFelt` is the felt's tap; `big()` is Big play's burst;
 *  `material` says whether its two canvases are drawn. */
export function useStageFlair(kind: string, colour: string, size: number, pose: Pose, poseKey: number, paused: boolean, refs: StageRefs, arrives: number,
  special: () => void = () => {}, { moments = STAGE_MOMENTS, rest = 0, range, roam, sampler = WHOLE }: StageOptions = {}) {
  const material = materialOf(kind);
  const [box, setBox] = useState<{ w: number; h: number } | undefined>(undefined);
  useLayoutEffect(() => {
    const el = refs.felt.current;
    if (!el || !material) return;
    const read = () => setBox({ w: el.clientWidth, h: el.clientHeight });
    read();
    window.addEventListener("resize", read);
    return () => window.removeEventListener("resize", read);
  }, [material, refs.felt, size]);
  const layer = useFlairLayer(material !== null, refs.back, refs.front, box, false, false, sampler);
  // where it stands, in px from the stage's middle, the way it faces, and the walk in flight
  // its spot is a whole px, as every walk's goal is
  // (a roaming figure's spot is its area's, as every point of its walks is)
  const spot = roam ? roam.rest.x : Math.round(rest);
  const spotY = roam ? roam.rest.y : 0;
  const at = useRef(spot);
  const atY = useRef(spotY);
  const dir = useRef<1 | -1>(1);
  // the Tractor's wheels, and its eyes shut for a moment as it turns
  const wheels = useRef(new Wheels());
  const [blink, setBlink] = useState(false);
  const eyes = useRef(0);
  useEffect(() => () => window.clearTimeout(eyes.current), []);
  const boxes = { box: refs.move, shade: refs.shade };
  const flight = useRef<{ pts: Spot[]; t0: number; ms: number; anims: Animation[]; timers: number[] } | null>(null);
  // its spot at rest, kept whole-px as every walk's goal is
  const home = useRef(spot);
  const homeY = useRef(spotY);
  const roamer = useRef(roam);
  roamer.current = roam;
  const dropped = useRef(0);
  // the special's lunge in flight, ended where it is if the felt is laid out anew
  const lunging = useRef<Animation | null>(null);
  // the taps whose way in has been played, and when the last one started
  const entered = useRef(0);
  const enteredAt = useRef(-Infinity);
  const taps = useRef(arrives);
  taps.current = arrives;
  // when it last came to a stand, for its walk back to its spot
  const stood = useRef(0);
  const still = () => prefersReducedMotion() || document.visibilityState === "hidden";
  const here = (): Spot => {
    const f = flight.current;
    return f ? alongAt(f.pts, Math.min(1, Math.max(0, (performance.now() - f.t0) / f.ms))) : { x: at.current, y: atY.current };
  };
  /** The figure as a moment sees it, standing `dx` from the stage's middle. */
  const stance = (dx: number): Stance | null => {
    const felt = refs.felt.current, walk = refs.walk.current;
    if (!felt || !walk) return null;
    const f = felt.getBoundingClientRect();
    // a flight is as long as the felt beside the figure has room for, so no piece leaves the stage: a burst
    // reaches 0.6 of the figure and 1.055 flights from its middle, a shower half the figure and the rest in flights
    const room = f.width / 2 - Math.abs(dx);
    const fly = Math.max(LEAST_FLY, 0.97 * Math.min(size, (room - size * 0.6) / 1.055, (room - size * 0.5) / (0.8 + (24 * grow(size)) / size)));
    return { x: f.width / 2 + dx, y: walk.getBoundingClientRect().bottom - f.top, px: size, dir: dir.current, colour, gold: false, fly };
  };
  /** The span its middle keeps to: the felt less a little more than half the figure each side, unless given. */
  const span = (felt: HTMLElement): readonly [number, number] => {
    if (range) return range;
    const half = Math.max(0, felt.clientWidth / 2 - size * 0.6);
    return [-half, half];
  };
  const stop = () => {
    const f = flight.current;
    if (!f) return;
    wheels.current.stop();
    for (const a of f.anims) a.cancel();
    for (const t of f.timers) window.clearTimeout(t);
    flight.current = null;
  };
  /** End a walk in flight where the figure is drawn now, so what follows starts from there, not from the walk's goal;
   *  `stand` (it is left there, as out of view) puts a roaming figure on the nearest place it may stand instead. */
  const halt = (stand = false): Spot => {
    const h = here();
    // a roaming figure stops where it is (any point of its walk is clear), or where it may stand; one on a line,
    // to a tenth of a px
    const r = roamer.current;
    const p = r ? (stand ? r.near(h) : h) : { x: Math.round(h.x * 10) / 10, y: 0 };
    stop();
    at.current = p.x;
    atY.current = p.y;
    stood.current = performance.now();
    if (refs.walk.current) refs.walk.current.style.transform = at2(p);
    return p;
  };
  const walkTo = (to: Spot, tap: boolean) => {
    const walk = refs.walk.current, face = refs.face.current, felt = refs.felt.current;
    if (!walk || !face || !felt || typeof walk.animate !== "function" || still()) return;
    const from = here();
    stop();
    const r = roamer.current;
    let pts: Spot[];
    if (r) pts = r.route(from, to);
    else {
      const [lo, hi] = span(felt);
      pts = [from, { x: Math.round(Math.max(lo, Math.min(hi, to.x))), y: 0 }];
    }
    const goal = pts[pts.length - 1];
    const dist = pts.slice(1).reduce((n, p, i) => n + Math.hypot(p.x - pts[i].x, p.y - pts[i].y), 0);
    at.current = goal.x;
    atY.current = goal.y;
    walk.style.transform = at2(goal);
    if (dist < 1) return;
    const ms = Math.max(tap ? TAP_MS[0] : 0, Math.min(TAP_MS[1], (dist / size) * STROLL_MS_PER_FIGURE));
    const d = goal.x < from.x ? -1 : goal.x > from.x ? 1 : dir.current;
    // it turns first, its eyes shut for a moment, and then goes, as at the table
    const turn = d === dir.current ? 0 : TURN_FIRST_MS;
    const facing = (to: 1 | -1) => ({ dir: to, lean: 0, up: false });
    const turning = turn ? [face.animate(turnFrames(facing(dir.current), facing(d), -3), { duration: turn })] : [];
    if (turn) {
      window.clearTimeout(eyes.current);
      setBlink(true);
      eyes.current = window.setTimeout(() => setBlink(false), TURN_BLINK_MS);
    }
    dir.current = d;
    face.style.transform = `scaleX(${d})`;
    if (refs.shadeSide.current) refs.shadeSide.current.style.transform = shadeAside(kind as DrawnKind, d);
    const gait = (GAITS as Record<string, Gait | undefined>)[kind] ?? PLAIN_GAIT;
    const hops = Math.max(1, Math.round(ms / gait.step));
    // each turn of the walk keyed at its share of the whole length, so the walk's one ease runs over all of it
    let run = 0;
    const frames = pts.map((p, i) => {
      if (i > 0) run += Math.hypot(p.x - pts[i - 1].x, p.y - pts[i - 1].y);
      return { transform: at2(p), offset: run / dist };
    });
    const steps = gaitFrames(gait, d), ground = shadeFrames(steps), each = { duration: ms / hops, iterations: hops, delay: turn };
    const anims = [walk.animate(frames, { duration: ms, easing: "ease-in-out", delay: turn, fill: "backwards" }), ...turning, face.animate(steps, each)];
    if (ground && refs.shade.current) anims.push(refs.shade.current.animate(ground, each));
    if (kind === "tractor" && refs.move.current) anims.push(...wheels.current.go(refs.move.current, dist / size, { ms, delay: turn }));
    const timers: number[] = [];
    const base = stance(0);
    if (material && layer && base) {
      const drops = Math.max(1, Math.round(ms / TRAIL_STEP_MS));
      for (let k = 1; k <= drops; k++) {
        timers.push(window.setTimeout(() => {
          const p = alongAt(pts, k / drops);
          const n = k === drops || k % 2 ? 3 : 2;
          layer.spawn(OWNER, true, "trail", fitted(trailPieces(material, { ...base, x: base.x + p.x, y: base.y + p.y - from.y, dir: d }, { x: d, y: 0 }, n, dropped.current), 0, felt.clientWidth));
          dropped.current += n;
        }, turn + (k * ms) / drops));
      }
    }
    const mine = { pts, t0: performance.now() + turn, ms, anims, timers };
    flight.current = mine;
    void anims[0].finished.then(() => { if (flight.current === mine) { flight.current = null; stood.current = performance.now(); } }, () => {});
  };
  useEffect(() => stop, []);
  // a stage that leaves view rests at once: the walk ends where it is drawn, the pieces still to drop are
  // forgotten and what is in the air is taken off, so nothing is painted out of sight
  useEffect(() => {
    if (!paused) return;
    // it is left where it stops until it is seen again, so it stops where it may stand, never on the cards
    halt(true);
    settle();
    layer?.clear();
    // an entrance cut short as the stage left view (a tile tapped further down the page is out of view before
    // the page says so) is owed again, to be played once the stage is seen
    if (performance.now() - enteredAt.current < ENTRANCE_MS) entered.current = Math.max(0, entered.current - 1);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paused]);

  const emit = (tag: "cue" | "burst" | "entrance" | "shower", make: (s: Stance) => ReturnType<typeof cuePieces>) => {
    const s = stance(here().x);
    // whatever the flight, no piece's path leaves the felt: the figure may stand by its edge
    if (material && layer && s && !paused) layer.spawn(OWNER, true, tag, fitted(make(s), 0, refs.felt.current?.clientWidth ?? Infinity));
  };
  // its way in as it is selected, and a store character's entrance with it. A tap taken while the stage is out
  // of view (a tile further down the page, before the page scrolls back up) is owed until it is seen, then
  // played once
  useEffect(() => {
    if (arrives <= entered.current || (material && !layer) || paused) return;
    entered.current = arrives;
    enteredAt.current = performance.now();
    const el = refs.move.current;
    if (!el || typeof el.animate !== "function" || still()) return;
    // the fullest way in the stage has room over the figure for, as the table picks one; a chip or a tap on
    // the figure while it plays ends it (`yield`)
    const felt = refs.felt.current;
    const up = felt ? Math.max(0, el.getBoundingClientRect().top - felt.getBoundingClientRect().top) : 0;
    const ways = (ARRIVES as Record<string, readonly Beat[] | undefined>)[kind];
    const beat = ways?.find((b) => reachOfFrames(b.frames, size).up <= up) ?? ways?.[ways.length - 1];
    const way = beat ? animate(boxes, beat.frames, { duration: beat.ms, easing: beat.easing }) : [];
    acts.current.anims.push(...way);
    if (material) emit("entrance", (s) => entrancePieces(material, s, 8));
    return () => { for (const a of way) a.cancel(); };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layer, arrives, paused]);
  // at rest: its cue on its own clock, and a stroll by itself now and then, so the trail shows
  const calm = useRef(false);
  calm.current = pose === "idle" && !paused && flight.current === null;
  useCue(material !== null, calm, () => { if (material) emit("cue", (s) => cuePieces(material, s)); });
  // at rest it takes the table's moments in turn, each from the table's own beats
  const turn = useRef(0);
  const order = useRef(moments);
  order.current = moments;
  const lastMoment = useRef(0);
  const acts = useRef<{ anims: Animation[]; timers: number[] }>({ anims: [], timers: [] });
  const settle = () => {
    for (const a of acts.current.anims) a.cancel();
    for (const id of acts.current.timers) window.clearTimeout(id);
    acts.current = { anims: [], timers: [] };
  };
  useEffect(() => settle, []);
  const moment = () => {
    const what = order.current[turn.current++ % order.current.length];
    if (what === "stroll") {
      const r = roamer.current;
      walkTo(r ? r.stroll(turn.current) : { x: at.current > home.current ? home.current - size * 1.1 : home.current + size * 1.1, y: 0 }, false);
      return;
    }
    const move = refs.move.current, face = refs.face.current, felt = refs.felt.current;
    if (!move || !face || !felt || typeof move.animate !== "function" || still()) return;
    settle();
    const play = (b: { frames: Keyframe[]; ms: number; easing: string }, hold = false, on = boxes) => {
      const all = animate(on, b.frames, { duration: b.ms, easing: b.easing, ...(hold ? { fill: "forwards" as const } : {}) });
      acts.current.anims.push(...all);
      return { cancel: () => { for (const a of all) a.cancel(); } };
    };
    // a lean is the face's alone: the shadow keeps still under it
    const looks = { box: refs.face, shade: { current: null } };
    const after = (ms: number, fn: () => void) => { acts.current.timers.push(window.setTimeout(fn, ms)); };
    if (what === "habit") {
      const own = (QUIRKS as Record<string, Beat | undefined>)[kind];
      if (own) play(own);
    } else if (what === "ready") {
      // the highest jump the stage has room over the figure for; then it stands larger a moment and settles
      const up = Math.max(0, move.getBoundingClientRect().top - felt.getBoundingClientRect().top);
      const perk = PERKS.find((b) => reachOfFrames(b.frames, size).up <= up) ?? GROW;
      const held = play(perk, true);
      after(perk.ms + HELD_MS, () => { held.cancel(); play(RELAX); });
    } else if (what === "watch") {
      const d = dir.current, straight = { dir: d, lean: 0, up: false }, lean = { dir: d, lean: 8, up: false };
      const held = play({ frames: lookFrames(straight, lean, true), ms: LOOK_MS, easing: "ease-out" }, true, looks);
      after(LOOK_MS + HELD_MS, () => { held.cancel(); play({ frames: lookFrames(lean, straight, false), ms: LOOK_BACK_MS, easing: "ease-out" }, false, looks); });
    } else if (what === "loss") {
      play(DROOPS[0]);
      if (material) emit("burst", (s) => droopPiece(material, s));
    } else if (material) {
      special();
      emit("shower", (s) => showerPieces(material, s, 6));
    } else moment();
  };
  // the felt laid out anew (a resize, its figure drawn again after it had no room): whatever it was doing ends
  // where it is drawn now, and it stands inside its new span, at its new spot if it stood at the old one
  const lo = range?.[0], hi = range?.[1];
  const drawn = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const was = home.current, wasY = homeY.current;
    home.current = spot;
    homeY.current = spotY;
    const walk = refs.walk.current;
    // a figure drawn afresh (it had no room a moment ago) starts at its spot
    const fresh = walk !== drawn.current;
    drawn.current = walk;
    if (!walk) return;
    const resting = fresh || (flight.current === null && at.current === was && atY.current === wasY);
    if (fresh) { stop(); at.current = spot; atY.current = spotY; }
    lunging.current?.cancel();
    // a walk in flight ends where it is drawn; one at a stand is left as it is, so a stage at its middle keeps no transform
    if (flight.current !== null) halt();
    settle();
    const felt = refs.felt.current;
    let p: Spot;
    if (resting) p = { x: spot, y: spotY };
    else if (roamer.current) p = roamer.current.near({ x: at.current, y: atY.current });
    else {
      const [a, b] = felt ? span(felt) : [spot, spot];
      p = { x: Math.round(Math.max(a, Math.min(b, at.current))), y: 0 };
    }
    at.current = p.x;
    atY.current = p.y;
    if (p.x !== 0 || p.y !== 0 || walk.style.transform) walk.style.transform = at2(p);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spot, spotY, lo, hi, size, roam]);
  /** Whether a roaming figure stands where it may not (where cards lie): only a halt leaves it there. */
  const shortOfGround = () => {
    const r = roamer.current;
    if (!r || (at.current === home.current && atY.current === homeY.current)) return false;
    const q = r.near({ x: at.current, y: atY.current });
    return q.x !== at.current || q.y !== atY.current;
  };
  const next = useRef(moment);
  next.current = moment;
  const back = useRef(walkTo);
  back.current = walkTo;
  useEffect(() => {
    // the first comes soon after it is selected; one due mid-move waits for the figure to be at rest
    lastMoment.current = performance.now() - STAGE_MOMENT_MS + FIRST_MOMENT_MS;
  }, [kind, size]);
  useEffect(() => {
    // out of view nothing is due, so no clock runs
    if (paused) return;
    const timer = window.setInterval(() => {
      const now = performance.now();
      const last = lastMoment.current;
      // a roaming figure stopped short of a walk's end where it may not stand (its special)
      // sets off back at once, whatever pose it is in, unless a walk or a lunge is already moving it
      if (shortOfGround() && flight.current === null && lunging.current?.playState !== "running") {
        lastMoment.current = now; back.current({ x: home.current, y: homeY.current }, false); return;
      }
      // a walk under way is never at rest, whether or not the page has drawn anew since it began
      if (!calm.current || flight.current !== null) return;
      // off the middle (a tap walked it there, or its own stroll): after a moment it walks back, at the same pace,
      // and its moments go on from there
      const away = at.current !== home.current || atY.current !== homeY.current;
      if (away && now - stood.current >= STAGE_RETURN_MS) { lastMoment.current = now; back.current({ x: home.current, y: homeY.current }, false); return; }
      if (away || now - last < STAGE_MOMENT_MS) return;
      lastMoment.current = now;
      next.current();
    }, 400);
    return () => window.clearInterval(timer);
  }, [kind, size, paused]);
  // its special: the charge is the stage's as it is the table's, and a store character's accent rides on it
  useEffect(() => {
    if (pose !== "react" || still()) return;
    const felt = refs.felt.current, walk = refs.walk.current;
    const from = halt();
    let lunge: Animation | null = null;
    lunging.current = null;
    let reach = 0;
    // a roaming figure tapped as it crosses where cards lie walks off them as its special plays, in place of a lunge
    const off = shortOfGround();
    if (off) back.current({ x: home.current, y: homeY.current }, false);
    if (!off && LUNGERS.has(kind) && felt && walk && typeof walk.animate === "function") {
      // both ways of its travel keep to its span (or its area): the reach ahead and the step back first
      const r = roamer.current;
      const [lo, hi] = span(felt);
      const room = r ? r.room(from, dir.current) : dir.current > 0 ? hi - from.x : from.x - lo;
      const behind = Math.max(0, r ? r.room(from, dir.current > 0 ? -1 : 1) : dir.current > 0 ? from.x - lo : hi - from.x);
      reach = (LUNGE_REACH.find((k) => k * size <= room) ?? 0) * size;
      const back = Math.min(LUNGE_BACK * size, behind);
      if (reach > 0) lunge = lunging.current = walk.animate(lungeFrames(from, dir.current, { reach, back }), { duration: DRAWINGS[kind as DrawnKind].reactMs });
    }
    // the accent fans ahead of the figure (a two-sided one to both sides): its flight is the felt left
    // where it starts, on the narrower side it flies to
    const ahead = (s: Stance) => {
      const room = (dir: number) => {
        const x = s.x + dir * ((material!.accent.at[0] - 0.5) * s.px + reach);
        return (dir > 0 ? (felt?.clientWidth ?? 0) - x : x) - s.px * 0.12;
      };
      const left = material!.accent.both ? Math.min(room(1), room(-1)) : room(s.dir);
      return { ...s, fly: Math.max(LEAST_FLY, Math.min(size, left / 1.05)) };
    };
    if (material) for (const t of material.accent.times) emit("burst", (s) => accentPieces(material, ahead(s), reach, t));
    return () => lunge?.cancel();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pose, poseKey]);
  // under Reduce Motion a store character's material is three still pieces at its feet
  useEffect(() => {
    const s = stance(at.current);
    if (!material || !layer || !s || !prefersReducedMotion()) return;
    layer.rest(OWNER, restPieces(material, s));
    return () => layer.rest(OWNER, null);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [material, layer, box, colour, size]);

  return {
    material: material !== null,
    /** Its eyes are shut for a moment, as it turns. */
    blink,
    /** The way it faces. */
    dir: dir.current,
    /** A chip or a tap on the figure is the player's: a moment in flight ends at once, so the move the player
     *  asked for starts from the figure at rest, the next moment waits its full time, and a way in still owed
     *  (the stage was out of view) is let go rather than played over what the player asked for. */
    yield: () => { settle(); lastMoment.current = performance.now(); entered.current = Math.max(entered.current, taps.current); },
    /** A tap on the felt (not on the figure, whose tap is its special) walks it there. */
    onFelt: (e: MouseEvent<HTMLDivElement>) => {
      const felt = refs.felt.current;
      if (!felt || (e.target as Element).closest(".coll-figure")) return;
      const f = felt.getBoundingClientRect();
      const r = roamer.current;
      // a roaming figure walks so its middle comes to the tap
      walkTo(r ? { x: e.clientX - f.left - r.origin.x, y: e.clientY - f.top - r.origin.y + size / 2 } : { x: e.clientX - f.left - f.width / 2, y: 0 }, true);
    },
    /** Big play: a store character's burst as the jump leaves the ground. */
    big: () => { if (material && !still()) emit("burst", (s) => burstPieces(material, s, 7, BIG.ms * 0.2)); },
  };
}
