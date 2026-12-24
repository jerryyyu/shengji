// A figure stands in its shadow on the felt, its own parts follow a jump, a
// lost trick shows on its face, and it turns before it walks.
// The table is drawn with the phone's measured rects and a recorded
// `Element.animate` on a fake clock.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AuthState } from "../auth";
import type { GameState, StatePlayer } from "../protocol";
import { DRAWINGS } from "./kinds";
import type { Rect } from "./seatZones";
import { TABLES } from "./seatZones.fixtures";

vi.mock("../ws", () => ({ conn: { send: () => {}, reconnect: () => {} } }));
vi.mock("../auth", async (importOriginal) => {
  const real = await importOriginal<typeof import("../auth")>();
  const out = { status: "out", clientId: "cid", user: null, collection: true } as AuthState;
  return { ...real, useAuth: () => out, auth: { updated: () => {}, get state() { return out; } } };
});

import TableCompanions from "./TableCompanions";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const m = TABLES["phone-land-w2"];
const LOOKS = ["bun/plain", "sparrow/tree", "chick/yellow", "tractor/red"];
const player = (seat: number, look = LOOKS[seat]): StatePlayer => ({
  seat, name: `P${seat}`, is_bot: false, look, connected: true, team: (seat % 2) as 0 | 1, cards_left: 25, is_banker: false,
  takeover_in: null, controller: "human", reserved_for: null, reserved_secs: null });
const state = (over: Partial<GameState> = {}): GameState => ({
  you: 0, room: "R", phase: "play", levels: ["2", "2"], players: [0, 1, 2, 3].map((s) => player(s)), turn: 1, banker: 1,
  trick: { leader: 1, plays: [] }, last_trick: null, round_result: null, ...over } as unknown as GameState);

interface Rec { seat: string | null; box: string; frames: Keyframe[]; ms: number; delay: number; iters: number; at: number }
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let anims: Rec[];
let reduced = false;
const proto = Element.prototype as unknown as { animate?: unknown };
const real = { animate: proto.animate, media: window.matchMedia };
const RECTS: Record<string, Rect> = { felt: { x: 0, y: 0, ...m.felt }, "pos-left": m.plates.left!, "pos-top": m.plates.top!, "pos-right": m.plates.right!,
  "you-row": m.row!, hand: m.hand, "hand-slot": m.firstCard };
beforeEach(() => {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  window.localStorage.clear();
  window.sessionStorage.clear();
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const r = Object.entries(RECTS).find(([c]) => this.classList.contains(c))?.[1] ?? { x: 0, y: 0, w: 0, h: 0 };
    return new DOMRect(r.x, r.y, r.w, r.h);
  });
  vi.spyOn(Math, "random").mockReturnValue(0.5);
  vi.useFakeTimers();
  anims = [];
  proto.animate = function (this: Element, frames: Keyframe[], opts: KeyframeAnimationOptions) {
    const rec: Rec = { seat: this.closest(".tc-seat")?.getAttribute("data-seat") ?? null, box: (this.getAttribute("class") ?? "").split(" ")[0], frames,
      ms: Number(opts.duration), delay: Number(opts.delay ?? 0), iters: Number(opts.iterations ?? 1), at: Date.now() };
    anims.push(rec);
    let timer = 0;
    const finished = new Promise<void>((r) => { timer = window.setTimeout(r, rec.delay + rec.ms * rec.iters); });
    return { finished, cancel: () => window.clearTimeout(timer) };
  };
  reduced = false;
  window.matchMedia = ((q: string) => ({ matches: reduced && q.includes("reduce"), addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  proto.animate = real.animate;
  window.matchMedia = real.media;
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const render = async (s: GameState) => {
  await act(async () => { root.render(
    <div className="felt">
      <div className="opponent pos-left" /><div className="opponent pos-top" /><div className="opponent pos-right" />
      <div className="you-row" /><div className="hand"><div className="hand-slot" /></div>
      <TableCompanions state={s} />
    </div>); });
};
const advance = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
const el = (seat: number, part: "walk" | "move") => host.querySelector<HTMLElement>(`.tc-seat[data-seat="${seat}"] .tc-${part}`)!;
const on = (seat: number, part: "walk" | "move", from = 0) => anims.slice(from).filter((a) => a.seat === String(seat) && a.box === `tc-${part}`);

describe("how a move looks", () => {
  const taken = (winner: number, points: number) => state({ last_trick: { winner, points, plays: [] } } as unknown as Partial<GameState>);
  const fig = (seat: number) => host.querySelector<SVGSVGElement>(`.tc-seat[data-seat="${seat}"] svg.cmp`)!;
  const shade = (seat: number) => host.querySelector<HTMLElement>(`.tc-seat[data-seat="${seat}"] .tc-shade`)!;

  it("the shadow stays on the felt in a hop: it is outside the boxes that move, and shrinks and softens as the body rises", async () => {
    await render(state());
    await render(taken(0, 5));
    const hop = on(0, "move").at(-1)!;
    expect(hop.ms).toBe(500);
    // no shadow is drawn inside the box that jumps, nor inside the one that turns
    expect(el(0, "move").querySelector(".cmp-shadow, [fill^='url(#shadow']")).toBeNull();
    expect(shade(0).closest(".tc-face, .tc-move")).toBeNull();
    expect(shade(0).parentElement).toBe(el(0, "walk"));
    const under = anims.filter((a) => a.seat === "0" && a.box === "tc-shade-box").at(-1)!;
    expect([under.ms, under.at, under.frames.map((k) => k.offset)]).toEqual([hop.ms, hop.at, hop.frames.map((k) => k.offset)]);
    for (const k of under.frames) expect(String(k.transform)).toMatch(/^scale\([\d.]+\)$/);
    const rise = hop.frames.map((k) => -Number(/translateY\((-?[\d.]+)/.exec(String(k.transform))![1]));
    const top = rise.indexOf(Math.max(...rise));
    const sizes = under.frames.map((k) => Number(/[\d.]+/.exec(String(k.transform))![0]));
    expect(sizes.indexOf(Math.min(...sizes))).toBe(top);
    expect(Math.min(...under.frames.map((k) => Number(k.opacity)))).toBe(under.frames[top].opacity);
    expect([sizes[0], sizes.at(-1), under.frames[0].opacity, under.frames.at(-1)!.opacity]).toEqual([1, 1, 1, 1]);
  });

  it("a cheer has no jump of one frame: the drawing takes the cheer where the figure stands, and its parts move from there", async () => {
    await render(state());
    await render(taken(0, 10));
    for (const seat of [0, 2]) {
      expect(fig(seat).getAttribute("data-pose")).toBe("cheer");
      // a drawing held still at the cheer's top carries the jump in a transform of its own
      expect(fig(seat).classList.contains("cmp-still")).toBe(false);
      const body = fig(seat).querySelector(".cmp-body")!;
      expect(body.parentElement).toBe(fig(seat));
      expect(body.hasAttribute("transform")).toBe(false);
      expect(fig(seat).classList.contains("cmp-tbl")).toBe(true);
    }
    expect(on(0, "move").at(-1)!.frames[0].transform).toBe("translateY(0) scale(1, 1)");
    await advance(1300);
    expect(fig(0).getAttribute("data-pose")).toBe("idle");
    expect(fig(0).classList.contains("cmp-still")).toBe(true);
  });

  it("the parts follow a hop and settle after it lands, then the drawing is still again", async () => {
    await render(state());
    await render(taken(0, 0));
    expect(fig(0).getAttribute("data-pose")).toBe("idle");
    await advance(50);
    expect(fig(0).getAttribute("data-pose")).toBe("hop");
    await advance(500);
    expect(el(0, "move").getAttribute("data-move")).toBe("idle");
    expect(fig(0).getAttribute("data-pose")).toBe("hop");
    await advance(200);
    expect([fig(0).getAttribute("data-pose"), fig(0).classList.contains("cmp-still")]).toEqual(["idle", true]);
  });

  it("a big trick lost shuts its eyes and drops its head, awake and undimmed, until it shakes itself", async () => {
    await render(state());
    await render(taken(0, 25));
    await advance(150);
    expect(fig(1).getAttribute("data-pose")).toBe("sad");
    expect(fig(1).classList.contains("cmp-sleep")).toBe(false);
    expect(fig(1).querySelector(".cmp-z, .cmp-eye")).toBeNull();
    await advance(1400);
    expect(fig(1).getAttribute("data-pose")).toBe("idle");
  });

  it("under Reduce Motion the loss is one still, sad drawing for a second, and nothing moves for a hop, a walk or a turn", async () => {
    reduced = true;
    await render(state());
    await render(taken(0, 25));
    await advance(1);
    expect([fig(1).getAttribute("data-pose"), fig(1).classList.contains("cmp-still")]).toEqual(["sad", true]);
    await advance(1000);
    expect(fig(1).getAttribute("data-pose")).toBe("idle");
    await render(taken(1, 5));
    await advance(200);
    expect(fig(1).getAttribute("data-pose")).toBe("idle");
    expect(anims).toHaveLength(0);
  });

  it("the Tractor's wheels roll as far as it goes, for as long as the walk", async () => {
    await render(state({ players: [player(0, "tractor/red"), player(1), player(2), player(3)] }));
    await advance(1000);
    const from = anims.length;
    act(() => { host.querySelector(".felt")!.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: 420, clientY: 200 })); });
    const walk = on(0, "walk", from)[0], wheels = anims.slice(from).filter((a) => a.box === "cmp-wheel");
    // the lugs and the bolts of each wheel
    expect(wheels).toHaveLength(4);
    expect(wheels.every((w) => w.ms === walk.ms && w.delay === walk.delay && w.iters === 1)).toBe(true);
    const at = walk.frames.map((k) => /translate\((-?[\d.]+)px, (-?[\d.]+)px\)/.exec(String(k.transform))!.slice(1).map(Number));
    const far = at.slice(1).reduce((n, p, i) => n + Math.hypot(p[0] - at[i][0], p[1] - at[i][1]), 0);
    const units = (far / Number(fig(0).getAttribute("width"))) * 400;
    const turns = wheels.map((w) => -Number(/rotate\((-?[\d.]+)rad/.exec(String(w.frames[0].transform))![1]));
    expect(turns[0]).toBeCloseTo(units / 72, 3);
    expect(turns[3]).toBeCloseTo(units / 46, 3);
  });

  /** The angle a wheel is drawn at: where the box keeps it, and what is left of the walk in flight. */
  const kept = (which: "b" | "f") => parseFloat(el(0, "move").style.getPropertyValue(`--wheel-${which}`));
  const round = (a: number) => Math.cos(a);
  const tap = (x: number) => act(() => { host.querySelector(".felt")!.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: x, clientY: 200 })); });
  const wheelsFrom = (from: number) => anims.slice(from).filter((a) => a.box === "cmp-wheel");
  const first = (a: Rec) => Number(/rotate\((-?[\d.]+)rad/.exec(String(a.frames[0].transform))![1]);

  it("the wheels stay at the angle they stopped at, and the next walk goes on from it", async () => {
    await render(state({ players: [player(0, "tractor/red"), player(1), player(2), player(3)] }));
    await advance(1000);
    tap(420);
    const out = wheelsFrom(0);
    // each walk ends turned by nothing past the angle kept, so nothing is left to snap back
    for (const w of out) expect(w.frames.at(-1)!.transform).toBe("rotate(0rad)");
    const stood = [kept("b"), kept("f")];
    expect(round(stood[0])).toBeCloseTo(round(-first(out[0])), 3);
    expect(Math.abs(Math.sin(stood[0]))).toBeGreaterThan(0.01);
    await advance(3500);
    // a cheer draws the figure anew; the angle is its box's
    await render(state({ players: [player(0, "tractor/red"), player(1), player(2), player(3)], last_trick: { winner: 0, points: 10, plays: [] } } as unknown as Partial<GameState>));
    await advance(1300);
    expect([kept("b"), kept("f")]).toEqual(stood);
    const from = anims.length;
    tap(150);
    const back = wheelsFrom(from);
    expect(back).toHaveLength(4);
    // it starts where it stood: the angle kept now, less the whole of this walk
    expect(round(kept("b") + first(back[0]))).toBeCloseTo(round(stood[0]), 3);
    expect(round(kept("f") + first(back[3]))).toBeCloseTo(round(stood[1]), 3);
  });

  it("a walk cut short leaves the wheels as far round as it got", async () => {
    await render(state({ players: [player(0, "tractor/red"), player(1), player(2), player(3)] }));
    await advance(1000);
    tap(420);
    const whole = -first(wheelsFrom(0)[0]), walk = on(0, "walk").at(-1)!;
    await advance(walk.ms / 2);
    const from = anims.length;
    tap(600);
    const next = wheelsFrom(from)[0];
    // half its time is half its way on an even ease
    expect(Math.abs(round(kept("b") + first(next)) - round(whole / 2))).toBeLessThan(0.05);
  });

  it("the table's shadow is the one each drawing stands in", () => {
    for (const [kind, d] of Object.entries(DRAWINGS)) {
      const [, cx, rx] = /class="cmp-shadow"><ellipse cx="([\d.]+)" cy="[\d.]+" rx="([\d.]+)"/.exec(d.markup("" as never, "t", {}))!;
      expect([Number(cx), Number(rx)], kind).toEqual([d.stand[0], Math.round(d.stand[1] * 12.2) / 10]);
    }
  });
});
