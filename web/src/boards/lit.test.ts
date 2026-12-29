// The window props that light with the lanterns or the sign.
import { afterEach, describe, expect, it, vi } from "vitest";
import market from "./art/market";
import newyear from "./art/newyear";
import { LIT_IDS } from "./art/lit";
import { WidgetRunner } from "./runner";
import type { BoardArt, Part, Row } from "./types";

const lights = (art: BoardArt) => {
  const widget = art.widgets.find((w) => "light" in w.acts);
  if (!widget) throw new Error("nothing lights here");
  return widget;
};
const span = (rows: unknown) => { const r = rows as readonly Row[]; return [r[0][0], r[r.length - 1][0], r[0][2], r[r.length - 1][2]]; };

describe.each([
  ["New Year Courtyard", newyear, { middle: 1700, on: [[1750, 2050], [1960, 2260], [2170, 2470], [2380, 2680]], off: [[0, 160], [50, 210], [100, 260], [150, 310]] }],
  ["Night Market", market, { middle: 2400, on: [[2050, 2310], [2280, 2540], [2510, 2770], [2740, 3000]], off: [[0, 150], [60, 210], [120, 270], [180, 330]] }],
] as const)("%s", (_, art, { middle, on, off }) => {
  const { acts, parts, states } = lights(art);
  it("lights its four props one after another, clockwise, once the middle is lit", () => {
    expect(LIT_IDS.map((id) => span(acts.light.rows[id]))).toEqual(on.map((t) => [...t, 0, 1]));
    expect(LIT_IDS.map((id) => span(acts.douse.rows[id]))).toEqual(off.map((t) => [...t, 1, 0]));
  });

  it("keeps them dark or lit with the rest, each over the still prop in its window", () => {
    expect(LIT_IDS.map((id) => [states.dark.pose[id].opacity, states.lit.pose[id]])).toEqual(LIT_IDS.map(() => [0, undefined]));
    expect(LIT_IDS.map((id) => parts.find((p) => p.id === id)?.at)).toEqual(["window-tl", "window-tr", "window-br", "window-bl"]);
  });

  describe("once the middle is lit", () => {
    afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });
    const flat = (all: readonly Part[]): string[] => all.flatMap((p) => [p.id, ...flat(p.parts ?? [])]);
    /** The widget with every animation it starts, and how bright each part looks. */
    const played = () => {
      vi.useFakeTimers();
      const moves: { id: string; last: number; from: unknown; ms: number; stopped: boolean }[] = [];
      const bright: Record<string, string> = {};
      const els = new Map(flat(parts).map((id) => {
        const el = document.createElement("span");
        el.dataset.id = id;
        el.animate = ((frames: Keyframe[], ms: number) => {
          const move = { id, ms, from: frames[0].opacity, last: Number(frames[frames.length - 1].opacity), stopped: false };
          moves.push(move);
          return { playState: "running", cancel: () => { move.stopped = true; } };
        }) as unknown as typeof el.animate;
        return [id, el];
      }));
      vi.spyOn(window, "getComputedStyle").mockImplementation((el) => ({ opacity: bright[(el as HTMLElement).dataset.id ?? ""] ?? "1" }) as CSSStyleDeclaration);
      const runner = new WidgetRunner(lights(art), [...els.keys()], { part: (id) => els.get(id) ?? null, place: () => ({ felt: [0, 0, 844, 390], centre: [0, 0], window: () => [0, 0] }), middleOf: () => [0, 0], spark: () => {} });
      return { runner, moves, bright, look: (id: string) => els.get(id)?.style.opacity };
    };

    it("a tap switches it off: a prop still to light stays dark, one half lit goes off from there", () => {
      const { runner, moves, bright, look } = played();
      expect(runner.tap()).toBe(true);
      vi.advanceTimersByTime(middle + 299);
      expect(runner.tap()).toBe(false);
      vi.advanceTimersByTime(1);
      Object.assign(bright, Object.fromEntries(LIT_IDS.map((id, n) => [id, ["1", "0.4", "0", "0"][n]])));
      const before = moves.length;
      expect(runner.tap()).toBe(true);
      // only a breath of steam already off the bowl drifts on
      expect(moves.slice(0, before).every((m) => m.stopped || m.id === "puff")).toBe(true);
      expect(LIT_IDS.map((id) => moves.slice(before).find((m) => m.id === id)?.from)).toEqual([1, 0.4, 0, 0]);
      vi.advanceTimersByTime(10_000);
      expect([LIT_IDS.map(look), moves.every((m) => m.stopped || m.id === "puff")]).toEqual([["0", "0", "0", "0"], true]);
    });

    it("the props light on behind the next move, and a board put away stops them lit", () => {
      const { runner, moves, look } = played();
      runner.tap();
      vi.advanceTimersByTime(middle);
      const lighting = moves.filter((m) => !m.stopped).map((m) => m.id);
      expect(lighting.filter((id) => LIT_IDS.includes(id))).toEqual(LIT_IDS.filter((id) => span(acts.light.rows[id])[1]! > middle));
      const before = moves.length;
      runner.cue("sparked");
      vi.advanceTimersByTime(100);
      expect(moves.slice(0, before).filter((m) => !m.stopped).map((m) => m.id)).toEqual(lighting);
      runner.settle();
      expect([moves.every((m) => m.stopped), LIT_IDS.map(look)]).toEqual([true, ["", "", "", ""]]);
    });
  });
});
