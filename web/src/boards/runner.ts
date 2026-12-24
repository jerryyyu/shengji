// Plays a widget: one state at a time, each cue it answers an act of
// transforms and opacities on its parts, then the next state's still pose.
// At rest it holds inline styles only, so a table at rest asks for no frame.
import { prefersReducedMotion } from "../motion";
import { springFestival } from "./festival";
import type { Act, Cue, Live, Place, Poke, Pose, Row, SetOff, Spark, Step, Widget } from "./types";

/** An act's rows for one part as keyframes: held before the first and after the last. */
export function keyframes(rows: readonly Row[], ms: number, ease = "ease-in-out"): Keyframe[] {
  const [, fromTransform, fromOpacity = null] = rows[0];
  const [until, toTransform, toOpacity = null] = rows[rows.length - 1];
  const all: Row[] = [...rows];
  if (rows[0][0] > 0) all.unshift([0, fromTransform, fromOpacity]);
  if (until < ms) all.push([ms, toTransform, toOpacity]);
  return all.map(([at, transform, opacity, own = ease]) => ({
    offset: Math.min(1, at / ms), easing: own,
    ...(transform === null ? {} : { transform }), ...(typeof opacity === "number" ? { opacity } : {}),
  }));
}

/** Rows as an animation of their own length, as `Widget.lean` has it: it waits
 *  as its first row stands, and at no opacity it is hidden. */
function lean(rows: readonly Row[], ease?: string): [Keyframe[], KeyframeAnimationOptions] {
  const from = rows[0][0];
  const ms = rows[rows.length - 1][0] - from;
  const frames = keyframes(rows.map(([at, ...rest]): Row => [at - from, ...rest]), ms, ease);
  return [frames.map((f) => (f["opacity"] === undefined ? f : { ...f, visibility: f["opacity"] === 0 ? "hidden" : "visible" })), { delay: from, duration: ms, fill: "backwards" }];
}

export interface RunnerDeps {
  /** The element of one of the widget's parts. */
  part: (id: string) => HTMLElement | null;
  place: () => Place;
  /** This widget set off another, or a fixture. */
  spark: (spark: Spark) => void;
  /** Where the middle of one stands, in board units from this widget's slot box. */
  middleOf: (to: Spark["to"]) => readonly [number, number];
  /** The player's own tap has started this act; nothing else that starts one says so. */
  tapped?: (act: string) => void;
}

/** What a runner plays: a widget's states and acts, or a prop's one move. */
export type Moves = Pick<Widget, "start" | "festive" | "states" | "acts" | "cooldown" | "keepsTap" | "lean" | "live">;

/** A prop's poke as the one state and act it is. */
export const movesOf = ({ act, pose = {} }: Poke): Moves => ({
  start: "still", states: { still: { pose, on: { tap: { act: "poke", to: "still" } } } }, acts: { poke: act }, cooldown: 0,
});

/** `measure`, asked once and only if it is wanted: an act moves nothing it measures. */
function once<T extends object>(measure: () => T): () => T {
  let got: T | undefined;
  return () => (got ??= measure());
}

const setOff = (cue: Cue): cue is SetOff => cue === "sparked" || cue === "glow" || cue === "dim";

export class WidgetRunner {
  private readonly widget: Moves;
  private readonly deps: RunnerDeps;
  private readonly ids: readonly string[];
  private readonly festive: boolean;
  private readonly live: ReturnType<Live> | undefined;
  private state: string;
  private running: Animation[] = [];
  /** Parts still playing out rows that outlast the act they were in. */
  private readonly trailing = new Map<string, Animation>();
  private timer: ReturnType<typeof setTimeout> | undefined;
  /** The sparks this act has still to send, and their timers. */
  private owed: { spark: Spark; timer: ReturnType<typeof setTimeout> }[] = [];
  private playing = false;
  /** Ms after this act before the next tap is answered, and when that is. */
  private rest = 0;
  private readyAt = 0;
  /** A tap made too soon is kept, to play once the act and its cooldown are over. */
  private again = false;
  /** The latest cue that came mid-act; it plays when the act ends. */
  private waiting: Cue | null = null;

  constructor(widget: Moves, ids: readonly string[], deps: RunnerDeps) {
    this.widget = widget;
    this.ids = ids;
    this.deps = deps;
    this.festive = widget.festive !== undefined && springFestival();
    this.state = this.festive && widget.festive ? widget.festive : widget.start;
    this.live = widget.live?.({ part: deps.part, place: deps.place });
    this.pose(widget.states[this.state].pose);
    this.live?.rest(this.state);
  }

  /** Whether a tap would be taken now: it plays at once, or is kept until it can. */
  get ready(): boolean {
    return this.free || (this.widget.keepsTap === true && !this.again);
  }

  /** Between acts, with the last one's cooldown over and no tap waiting. */
  private get free(): boolean {
    return !this.playing && !this.again && Date.now() >= this.readyAt;
  }

  /** A tap: true when it was taken. During an act or its cooldown it is
   *  ignored, or, by a widget that keeps one (`keepsTap`), played after them. */
  tap(): boolean {
    if (!this.ready) return false;
    if (this.free) return this.answer("tap");
    this.again = true;
    if (!this.playing) this.tapWhenFree();
    return true;
  }

  /** Lets go of a tap that was kept: the table has moved on. */
  forget(): void {
    this.again = false;
    if (!this.playing) clearTimeout(this.timer);
  }

  /** Something in the game, or set off by another widget: played now or, if it
   *  changes something that lasts, once the act playing ends. */
  cue(name: Cue): void {
    if (this.festive && name === "deal") return;
    if (!this.playing) this.answer(name);
    else if (this.keeps(name)) this.waiting = name;
  }

  /** Whether `name`, come mid-act, waits for its end, in the place of any that
   *  does already. A flourish of the game's does not: played late it would
   *  answer something long over. Nor does what changes nothing that lasts take
   *  the place of what does, or a light going out that of any change, which
   *  sees to the light. */
  private keeps(name: Cue): boolean {
    if (this.lasts(name)) return name !== "dim" || !this.waiting;
    return setOff(name) && !(this.waiting && this.lasts(this.waiting));
  }

  /** Whether `name` leaves this in another state than the one it is going to. */
  private lasts(name: Cue): boolean {
    const step: Step | undefined = this.widget.states[this.state].on[name];
    return step !== undefined && step.to !== this.state && !step.passing;
  }

  /** Ends any act at once, on its next state's still pose, and starts nothing.
   *  Returns what its act had still to set off: `settleAll` sees to it. */
  settle(): Spark[] {
    const { owed, waiting } = this;
    clearTimeout(this.timer);
    for (const { timer } of owed) clearTimeout(timer);
    this.owed = [];
    this.waiting = null;
    this.again = false;
    this.stopTrailing();
    if (this.playing) this.end();
    if (waiting && setOff(waiting)) this.sparkStill(waiting);
    return owed.map(({ spark }) => spark);
  }

  /** Set off while the board settles: straight to the state that act ends on. */
  sparkStill(how: SetOff = "sparked"): void {
    const step = this.widget.states[this.state].on[how];
    if (!step) return;
    this.state = step.to;
    this.pose(this.widget.states[step.to].pose);
  }

  private answer(name: Cue): boolean {
    const step: Step | undefined = this.widget.states[this.state].on[name];
    if (!step) return false;
    clearTimeout(this.timer);
    this.state = step.to;
    const place = once(this.deps.place);
    // one set off sets off no other, so no ring of widgets can run on
    if (!setOff(name)) this.sparkLater(step, place);
    // a tap is still answered at once after an act the player did not ask for
    this.play(this.widget.acts[step.act], setOff(name) ? 0 : this.widget.cooldown, place);
    if (this.playing && !prefersReducedMotion()) this.live?.play(step.act);
    if (name === "tap") this.deps.tapped?.(step.act);
    return true;
  }

  private sparkLater({ sparks = [] }: Step, place: () => Place): void {
    const after = ({ to, at }: Spark): number => {
      if (prefersReducedMotion()) return 0;
      return typeof at === "number" ? at : at(this.deps.middleOf(to), place());
    };
    this.owed = sparks.map((spark) => {
      const one = { spark, timer: setTimeout(() => {
        this.owed = this.owed.filter((o) => o !== one);
        this.deps.spark(spark);
      }, after(spark)) };
      return one;
    });
  }

  private play(act: Act, cooldown: number, place: () => Place): void {
    this.playing = true;
    this.rest = cooldown;
    const rest = this.widget.states[this.state].pose;
    if (prefersReducedMotion()) {
      this.stopTrailing();
      this.pose(act.still?.pose ?? rest);
      this.endAfter(act.still?.ms ?? 0);
      return;
    }
    this.pose(rest);
    this.animate(act, place);
    this.endAfter(act.ms);
  }

  private animate(act: Act, place: () => Place): void {
    for (const [id, rows] of Object.entries(act.rows)) {
      const list = this.takenOver(id, typeof rows === "function" ? rows(place()) : rows);
      const ms = Math.max(act.ms, list[list.length - 1][0]);
      const [frames, timing] = this.widget.lean ? lean(list, act.ease) : [keyframes(list, ms, act.ease), ms];
      const move = this.deps.part(id)?.animate?.(frames, timing);
      if (!move) continue;
      if (ms > act.ms) this.trailing.set(id, move);
      else this.running.push(move);
    }
  }

  /** `rows` for a part that may still be playing out an earlier act: that stops,
   *  and these start from where it stood and as bright as it was, so nothing jumps
   *  and one not yet lit stays dark. */
  private takenOver(id: string, rows: readonly Row[]): readonly Row[] {
    const trail = this.trailing.get(id);
    const el = this.deps.part(id);
    if (!trail || !el) return rows;
    this.trailing.delete(id);
    if (trail.playState === "finished") return rows;
    const now = getComputedStyle(el);
    const bright = Number(now.opacity);
    const stood = now.transform;
    trail.cancel();
    const lights = rows.flatMap(([, , opacity]) => (typeof opacity === "number" ? [opacity] : []));
    const [first = 1, last = 1] = [lights[0], lights[lights.length - 1]];
    const from = (opacity: number) => (last < first ? (opacity * bright) / first : Math.max(opacity, bright));
    return rows.map(([ms, transform, opacity = null, ...ease], n): Row => [ms, n === 0 && transform !== null ? stood : transform, opacity === null ? null : from(opacity), ...ease]);
  }

  private stopTrailing(): void {
    for (const move of this.trailing.values()) move.cancel();
    this.trailing.clear();
  }

  private endAfter(ms: number): void {
    if (ms === 0) this.end();
    else this.timer = setTimeout(() => this.end(), ms);
  }

  private end(): void {
    for (const a of this.running) a.cancel();
    this.running = [];
    this.playing = false;
    // an act with no length still sets off what it was going to
    const { owed } = this;
    this.owed = [];
    for (const { spark, timer } of owed) {
      clearTimeout(timer);
      this.deps.spark(spark);
    }
    this.readyAt = Date.now() + this.rest;
    this.pose(this.widget.states[this.state].pose);
    this.live?.rest(this.state);
    const next = this.waiting;
    this.waiting = null;
    if (next && this.answer(next)) return;
    if (this.again) this.tapWhenFree();
  }

  private tapWhenFree(): void {
    const play = () => { this.again = false; this.answer("tap"); };
    const wait = this.readyAt - Date.now();
    if (wait > 0) this.timer = setTimeout(play, wait);
    else play();
  }

  private pose(pose: Pose): void {
    for (const id of this.ids) {
      const el = this.deps.part(id);
      if (!el) continue;
      el.style.transform = pose[id]?.transform ?? "";
      el.style.opacity = pose[id]?.opacity === undefined ? "" : String(pose[id].opacity);
      if (this.widget.lean) el.style.visibility = pose[id]?.opacity === 0 ? "hidden" : "";
    }
  }
}

/** Settles every widget of a board: all of them stop first, then each one a
 *  stopped act had still to set off takes its end state, so nothing is started
 *  whatever order they stand in. */
export function settleAll(runners: ReadonlyMap<string, WidgetRunner>): void {
  const owed = [...runners.values()].map((r) => r.settle());
  for (const { to, how } of owed.flat()) runners.get(to)?.sparkStill(how);
}
