import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import art from "./art/standIn";
import { WidgetRunner, keyframes } from "./runner";
import type { Place, Spark, Widget } from "./types";

const [LAMP, BELL, GLOBE] = art.widgets;
const middleOf = (to: Spark["to"]) => (to === "R" ? [7, 9] as const : [0, 0] as const);
const PLACE: Place = { felt: [0, 0, 844, 390], centre: [-293, 90], window: () => [-165, 20] };
let els: Map<string, HTMLElement>;
let animate: ReturnType<typeof vi.fn>;
let cancel: ReturnType<typeof vi.fn>;
let spark: ReturnType<typeof vi.fn<(spark: Spark) => void>>;

function runner(widget: Widget, ids: string[]): WidgetRunner {
  els = new Map(ids.map((id) => {
    const el = document.createElement("span");
    el.animate = animate as unknown as typeof el.animate;
    return [id, el];
  }));
  return new WidgetRunner(widget, ids, { part: (id) => els.get(id) ?? null, place: () => PLACE, spark, middleOf });
}
const reduce = (on: boolean) => { window.matchMedia = ((q: string) => ({ matches: on && q.includes("reduce") })) as typeof window.matchMedia; };
const opacity = (id: string) => els.get(id)!.style.opacity;

beforeEach(() => {
  vi.useFakeTimers();
  cancel = vi.fn();
  spark = vi.fn<(spark: Spark) => void>();
  animate = vi.fn(() => ({ cancel }));
  reduce(false);
});
afterEach(() => vi.useRealTimers());

describe("a widget's acts", () => {
  it("rests on its state's still pose, plays on a tap, then rests on the next one with nothing running", () => {
    const r = runner(LAMP, ["glow", "lit"]);
    expect([opacity("glow"), opacity("lit")]).toEqual(["0", "0"]);
    expect(r.tap()).toBe(true);
    expect(animate).toHaveBeenCalledTimes(2);
    vi.advanceTimersByTime(600);
    expect([opacity("glow"), opacity("lit")]).toEqual(["", ""]);
    expect(cancel).toHaveBeenCalledTimes(2);
    vi.advanceTimersByTime(60_000);
    expect(animate).toHaveBeenCalledTimes(2);
  });

  it("ignores a tap during an act or its cooldown, so a double tap never switches a lamp on and off again", () => {
    const r = runner(LAMP, ["glow", "lit"]);
    expect([r.tap(), r.ready, r.tap()]).toEqual([true, false, false]);
    vi.advanceTimersByTime(601);
    expect([r.ready, r.tap()]).toEqual([false, false]);
    vi.advanceTimersByTime(60_000);
    expect([opacity("lit"), animate.mock.calls.length]).toEqual(["", 2]);
    expect([r.ready, r.tap()]).toEqual([true, true]);
  });

  describe("a widget that keeps a tap", () => {
    const KEEPS: Widget = { ...LAMP, keepsTap: true };

    it("keeps one made during an act or its cooldown, and plays it after both", () => {
      const r = runner(KEEPS, ["glow", "lit"]);
      expect([r.tap(), r.ready, r.tap(), r.ready, r.tap()]).toEqual([true, true, true, false, false]);
      vi.advanceTimersByTime(600 + LAMP.cooldown - 1);
      expect([opacity("lit"), animate.mock.calls.length]).toEqual(["", 2]);
      vi.advanceTimersByTime(1);
      expect([opacity("lit"), animate.mock.calls.length, r.ready]).toEqual(["0", 4, true]);
      vi.advanceTimersByTime(60_000);
      expect(animate).toHaveBeenCalledTimes(4);
      // one made in the cooldown waits it out too
      r.tap();
      vi.advanceTimersByTime(601);
      expect([r.tap(), opacity("lit")]).toEqual([true, ""]);
      vi.advanceTimersByTime(LAMP.cooldown);
      expect(opacity("lit")).toBe("0");
    });

    it("plays a moment of the game before it", () => {
      const r = runner(KEEPS, ["glow", "lit"]);
      r.tap();
      r.tap();
      r.cue("deal");
      vi.advanceTimersByTime(600);
      expect(opacity("lit")).toBe("0");
      vi.advanceTimersByTime(600 + LAMP.cooldown);
      expect(opacity("lit")).toBe("");
    });

    it.each([["the table moves on", (r: WidgetRunner) => r.forget()], ["the page hides", (r: WidgetRunner) => { r.settle(); }]])("drops it when %s, mid-act or in the cooldown", (_, drop) => {
      for (const into of [100, 700]) {
        animate.mockClear();
        const r = runner(KEEPS, ["glow", "lit"]);
        r.tap();
        vi.advanceTimersByTime(into);
        r.tap();
        drop(r);
        vi.advanceTimersByTime(60_000);
        expect([opacity("lit"), animate.mock.calls.length, vi.getTimerCount(), r.ready]).toEqual(["", 2, 0, true]);
      }
    });
  });

  it("plays a moment of the game once the act under way ends, and only one its state answers", () => {
    const r = runner(LAMP, ["glow", "lit"]);
    r.cue("deal");
    expect(animate).not.toHaveBeenCalled();
    r.tap();
    r.cue("deal");
    expect(animate).toHaveBeenCalledTimes(2);
    vi.advanceTimersByTime(600);
    expect(animate).toHaveBeenCalledTimes(4);
    vi.advanceTimersByTime(600);
    expect(opacity("lit")).toBe("0");
  });

  it("Reduce Motion: a toggle changes at once, another shows its still pose for a moment; nothing animates", () => {
    reduce(true);
    const lamp = runner(LAMP, ["glow", "lit"]);
    lamp.tap();
    expect(opacity("lit")).toBe("");
    const bell = runner(BELL, ["bell"]);
    bell.tap();
    expect(els.get("bell")!.style.transform).toBe("rotate(9deg)");
    vi.advanceTimersByTime(1000);
    expect(els.get("bell")!.style.transform).toBe("");
    expect(animate).not.toHaveBeenCalled();
  });

  it("settles at once when asked, whatever was waiting", () => {
    const r = runner(LAMP, ["glow", "lit"]);
    r.tap();
    r.cue("deal");
    r.settle();
    expect(cancel).toHaveBeenCalledTimes(2);
    expect(opacity("lit")).toBe("");
    vi.advanceTimersByTime(5000);
    expect(animate).toHaveBeenCalledTimes(2);
  });

  it("sets another widget off once, partway through its act; at once under Reduce Motion; settled first, it says which", () => {
    const r = runner(BELL, ["bell"]);
    r.tap();
    vi.advanceTimersByTime(399);
    expect(spark).not.toHaveBeenCalled();
    vi.advanceTimersByTime(5000);
    expect(spark.mock.calls).toMatchObject([[{ to: "R" }]]);
    r.tap();
    expect([r.settle(), r.settle()]).toMatchObject([[{ to: "R" }], []]);
    vi.advanceTimersByTime(5000);
    expect(spark).toHaveBeenCalledTimes(1);
    reduce(true);
    r.tap();
    vi.advanceTimersByTime(0);
    expect(spark).toHaveBeenCalledTimes(2);
  });

  it("sets off several, each in its own time, which may depend on where it stands", () => {
    const { rest } = BELL.states;
    const at = vi.fn(([x]: readonly [number, number]) => 50 * x);
    const many: Widget = { ...BELL, states: { rest: { ...rest, on: { tap: { act: "ring", to: "rest", sparks: [{ to: "fixture-a", at: 100 }, { to: "R", at }, { to: "fixture-b", at: 700 }] } } } } };
    const r = runner(many, ["bell"]);
    r.tap();
    expect(at).toHaveBeenCalledWith([7, 9], PLACE);
    vi.advanceTimersByTime(350);
    expect(spark.mock.calls).toMatchObject([[{ to: "fixture-a" }], [{ to: "R" }]]);
    expect(r.settle()).toMatchObject([{ to: "fixture-b" }]);
    vi.advanceTimersByTime(5000);
    expect(spark).toHaveBeenCalledTimes(2);
  });

  it("one set off sets off no other, so two that name each other cannot run on", () => {
    const { tap } = BELL.states.rest.on;
    // @ts-expect-error an answer to a spark has none of its own
    const ring: Widget = { ...BELL, states: { rest: { pose: {}, on: { sparked: tap } } } };
    const r = runner(ring, ["bell"]);
    r.cue("sparked");
    expect(animate).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(5000);
    expect(spark).not.toHaveBeenCalled();
  });

  it("set off mid-act and then settled, it still ends lit, with nothing started", () => {
    const lamp = runner(LAMP, ["glow", "lit"]);
    lamp.tap();
    vi.advanceTimersByTime(600 + LAMP.cooldown);
    lamp.tap();
    lamp.cue("sparked");
    lamp.settle();
    expect(opacity("lit")).toBe("");
    expect(animate).toHaveBeenCalledTimes(4);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("a widget set off answers in the state it is in: dark it lights, lit it stays", () => {
    const lamp = runner(LAMP, ["glow", "lit"]);
    lamp.cue("sparked");
    vi.advanceTimersByTime(600);
    expect(opacity("lit")).toBe("");
    lamp.cue("sparked");
    expect(animate).toHaveBeenCalledTimes(2);
  });

  it("in Spring Festival a festive widget opens lit, and stays lit through a new deal until it is tapped", () => {
    const festive: Widget = { ...LAMP, festive: "lit" };
    vi.setSystemTime(new Date("2027-02-04T12:00:00"));
    runner(festive, ["glow", "lit"]);
    expect(opacity("lit")).toBe("0");
    vi.setSystemTime(new Date("2027-02-06T12:00:00"));
    const r = runner(festive, ["glow", "lit"]);
    r.cue("deal");
    expect([opacity("lit"), animate.mock.calls.length]).toEqual(["", 0]);
    r.tap();
    vi.advanceTimersByTime(600);
    expect(opacity("lit")).toBe("0");
    runner(LAMP, ["glow", "lit"]);
    expect(opacity("lit")).toBe("0");
  });

  describe("a widget that fills in steps", () => {
    const IDS = ["globe", "level1", "level2", "level3", "level4"];
    /** How many of the centre's levels show. */
    const full = () => IDS.slice(1).filter((id) => opacity(id) !== "0").length;

    it("fills over four shakes, stays full, and the next shake empties it, round and round", () => {
      const r = runner(GLOBE, IDS);
      const after = Array.from({ length: 11 }, () => { expect(r.tap()).toBe(true); vi.advanceTimersByTime(500); return full(); });
      expect(after).toEqual([1, 2, 3, 4, 0, 1, 2, 3, 4, 0, 1]);
      vi.advanceTimersByTime(60_000);
      expect([full(), vi.getTimerCount()]).toEqual([1, 0]);
    });

    it("moves only the level it is on, and keeps its step when cut short", () => {
      const r = runner(GLOBE, IDS);
      r.tap();
      r.settle();
      animate.mockClear();
      r.tap();
      expect([full(), animate.mock.calls.length]).toEqual([2, 2]);
      r.settle();
      expect(full()).toBe(2);
    });

    it("two quick shakes raise it by two; of five quick ones, one is kept", () => {
      const quick = (n: number) => {
        const r = runner(GLOBE, IDS);
        const taken = Array.from({ length: n }, () => r.tap()).filter(Boolean).length;
        vi.advanceTimersByTime(5000);
        return [taken, full()];
      };
      expect(quick(2)).toEqual([2, 2]);
      expect(quick(5)).toEqual([2, 2]);
    });

    it("a new deal empties it from any step, and under Reduce Motion each step is there at once", () => {
      reduce(true);
      const r = runner(GLOBE, IDS);
      r.tap(); r.tap(); r.tap();
      expect(full()).toBe(3);
      r.cue("deal");
      expect([full(), animate.mock.calls.length]).toEqual([0, 0]);
    });
  });

  it("a part still playing out its last act is taken from where it stands: a light going out fades from there, one coming on never dims first, a swing starts from its angle", () => {
    const at = { opacity: "0.35", transform: "matrix(0.99, 0.02, -0.02, 0.99, 0, 0)" };
    vi.spyOn(window, "getComputedStyle").mockImplementation(() => at as CSSStyleDeclaration);
    animate = vi.fn(() => ({ cancel, playState: "running" }));
    const swing: [number, string][] = [[0, "rotate(0deg)"], [100, "rotate(0deg)"], [900, "rotate(3deg)"]];
    const w: Widget = { ...LAMP, cooldown: 0, acts: {
      on: { ms: 100, rows: { glow: [[0, null, 0], [50, null, 0, "ease-out"], [900, null, 0.7]], lit: swing } },
      off: { ms: 100, rows: { glow: [[0, null, 0.7], [400, null, 0.35], [900, null, 0]], lit: swing } } } };
    const r = runner({ ...w, states: { dark: { pose: {}, on: { tap: { act: "on", to: "lit" } } }, lit: { pose: {}, on: { tap: { act: "off", to: "dark" } } } }, start: "dark" }, ["glow", "lit"]);
    for (let n = 0; n < 3; n++) { r.tap(); vi.advanceTimersByTime(100); }
    const frames = animate.mock.calls.map(([f]) => f as Keyframe[]);
    expect(frames.map((f) => f.map((k) => k.opacity ?? k.transform))).toEqual([
      [0, 0, 0.7], ["rotate(0deg)", "rotate(0deg)", "rotate(3deg)"],
      [0.35, 0.175, 0], [at.transform, "rotate(0deg)", "rotate(3deg)"],
      [0.35, 0.35, 0.7], [at.transform, "rotate(0deg)", "rotate(3deg)"]]);
    expect(frames[4][1].easing).toBe("ease-out");
    vi.restoreAllMocks();
  });

  it("rows that cross the felt are worked out from the table as drawn", () => {
    const rows = vi.fn((at: Place) => [[0, `translate(${at.centre[0]}px, 0px)`], [100, "none"]] as const);
    const far: Widget = { ...BELL, acts: { ring: { ms: 100, rows: { bell: rows } } } };
    runner(far, ["bell"]).tap();
    expect(rows).toHaveBeenCalledWith(PLACE);
    expect((animate.mock.calls[0][0] as Keyframe[])[0].transform).toBe("translate(-293px, 0px)");
  });
});

it("keyframes hold the first row before it and the last after it", () => {
  expect(keyframes([[200, null, 0], [400, null, 1]], 1000).map((k) => [k.offset, k.opacity]))
    .toEqual([[0, 0], [0.2, 0], [0.4, 1], [1, 1]]);
  expect(keyframes([[0, "none", null]], 10)[0]).not.toHaveProperty("opacity");
});
