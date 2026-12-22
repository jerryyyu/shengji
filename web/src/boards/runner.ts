// Plays a widget: one state at a time, each cue it answers an act of
// transforms and opacities on its parts, then the next state's still pose.
// At rest it holds inline styles only, so a table at rest asks for no frame.
import { prefersReducedMotion } from "../motion";
import type { Act, Cue, Place, Pose, Row, SlotId, Step, Widget } from "./types";

/** An act's rows for one part as keyframes: held before the first and after the last. */
export function keyframes(rows: readonly Row[], ms: number, ease = "ease-in-out"): Keyframe[] {
  const [, fromTransform, fromOpacity = null] = rows[0];
  const [until, toTransform, toOpacity = null] = rows[rows.length - 1];
  const all: Row[] = [...rows];
  if (rows[0][0] > 0) all.unshift([0, fromTransform, fromOpacity]);
  if (until < ms) all.push([ms, toTransform, toOpacity]);
  return all.map(([at, transform, opacity]) => ({
    offset: Math.min(1, at / ms), easing: ease,
    ...(transform === null ? {} : { transform }), ...(typeof opacity === "number" ? { opacity } : {}),
  }));
}

export interface RunnerDeps {
  /** The element of one of the widget's parts. */
  part: (id: string) => HTMLElement | null;
  place: () => Place;
  /** This widget set off the one in `slot`. */
  spark: (slot: SlotId) => void;
}

export class WidgetRunner {
  private readonly widget: Widget;
  private readonly deps: RunnerDeps;
  private readonly ids: readonly string[];
  private state: string;
  private running: Animation[] = [];
  private timer: ReturnType<typeof setTimeout> | undefined;
  /** The spark this act has still to send, and its timer. */
  private spark: { slot: SlotId; timer: ReturnType<typeof setTimeout> } | null = null;
  private playing = false;
  /** When the next tap is answered. */
  private readyAt = 0;
  /** The latest cue that came mid-act; it plays when the act ends. */
  private waiting: Cue | null = null;

  constructor(widget: Widget, ids: readonly string[], deps: RunnerDeps) {
    this.widget = widget;
    this.ids = ids;
    this.deps = deps;
    this.state = widget.start;
    this.pose(widget.states[widget.start].pose);
  }

  /** A tap: true when it played something. One during an act or its cooldown is not answered. */
  tap(): boolean {
    if (this.playing || Date.now() < this.readyAt) return false;
    return this.answer("tap");
  }

  /** Something in the game: played now, or once the act playing ends. */
  cue(name: Cue): void {
    if (this.playing) this.waiting = name;
    else this.answer(name);
  }

  /** Ends any act at once, on its next state's still pose. */
  settle(): void {
    clearTimeout(this.timer);
    this.waiting = null;
    if (this.playing) this.end();
  }

  private answer(name: Cue): boolean {
    const step = this.widget.states[this.state].on[name];
    if (!step) return false;
    this.state = step.to;
    this.sparkLater(step);
    this.play(this.widget.acts[step.act]);
    return true;
  }

  private sparkLater({ sparks }: Step): void {
    if (!sparks) return;
    const at = prefersReducedMotion() ? 0 : sparks.at;
    this.spark = { slot: sparks.slot, timer: setTimeout(() => this.sparkNow(), at) };
  }

  private sparkNow(): void {
    if (!this.spark) return;
    const { slot, timer } = this.spark;
    clearTimeout(timer);
    this.spark = null;
    this.deps.spark(slot);
  }

  private play(act: Act): void {
    this.playing = true;
    const rest = this.widget.states[this.state].pose;
    if (prefersReducedMotion()) {
      this.pose(act.still?.pose ?? rest);
      this.endAfter(act.still?.ms ?? 0);
      return;
    }
    this.pose(rest);
    this.animate(act);
    this.endAfter(act.ms);
  }

  private animate(act: Act): void {
    const place = this.deps.place();
    for (const [id, rows] of Object.entries(act.rows)) {
      const list = typeof rows === "function" ? rows(place) : rows;
      const move = this.deps.part(id)?.animate?.(keyframes(list, act.ms, act.ease), act.ms);
      if (move) this.running.push(move);
    }
  }

  private endAfter(ms: number): void {
    if (ms === 0) this.end();
    else this.timer = setTimeout(() => this.end(), ms);
  }

  private end(): void {
    for (const a of this.running) a.cancel();
    this.running = [];
    this.playing = false;
    // an act cut short still sets off what it was going to
    this.sparkNow();
    this.readyAt = Date.now() + this.widget.cooldown;
    this.pose(this.widget.states[this.state].pose);
    const next = this.waiting;
    this.waiting = null;
    if (next) this.answer(next);
  }

  private pose(pose: Pose): void {
    for (const id of this.ids) {
      const el = this.deps.part(id);
      if (!el) continue;
      el.style.transform = pose[id]?.transform ?? "";
      el.style.opacity = pose[id]?.opacity === undefined ? "" : String(pose[id].opacity);
    }
  }
}
