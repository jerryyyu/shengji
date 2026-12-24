// Night Market as its drawing plays it: the sign's sides stay turned while
// they light, the puddles hold what is lit and nothing else, and a shake's
// ripples cross them, whatever comes next.
import { act, createRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import art from "./art/market";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import type { Part, Row, Step } from "./types";

const flat = (parts: readonly Part[]): Part[] => parts.flatMap((p) => [p, ...flat(p.parts ?? [])]);
/** Longer than any act and what trails it. */
const LONG = 6000;
const real = Object.getOwnPropertyDescriptor(Element.prototype, "animate");
interface Asked { of: Element; end: number; frames: Keyframe[] }
/** The moves asked for: the element each is of, its frames, and when it is over by itself. */
const asked = new Map<object, Asked>();
const running = (): Asked[] => [...asked.values()].filter(({ end }) => end > performance.now());
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let board: BoardHandle;
let ids: string[];

beforeEach(() => {
  asked.clear();
  Element.prototype.animate = function (frames, timing) {
    const ms = Number(typeof timing === "object" ? timing.duration : timing);
    const run = { get playState() { return asked.get(run)!.end > performance.now() ? "running" : "finished"; }, cancel: () => { asked.delete(run); } };
    asked.set(run, { of: this, end: performance.now() + ms, frames: frames as Keyframe[] });
    return run as unknown as Animation;
  };
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  const handle = createRef<BoardHandle>();
  act(() => root.render(<BoardArt art={art} u={1} handle={handle} boxOf={(el) => (el ? [0, 0, 844, 390] : [0, 0, 0, 0])} />));
  board = handle.current!;
  // the order the board draws them in: at the middle, in the windows, then each in its slot
  const { widgets } = art;
  const drawn = [...widgets.flatMap((w) => w.parts.filter((p) => p.at === "centre")),
    ...["window-tl", "window-tr", "window-bl", "window-br"].flatMap((at) => widgets.flatMap((w) => w.parts.filter((p) => p.at === at))),
    ...widgets.flatMap((w) => w.parts.filter((p) => p.at === undefined))];
  ids = flat(drawn).map((p) => p.id);
  vi.useFakeTimers();
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (real) Object.defineProperty(Element.prototype, "animate", real);
  else Reflect.deleteProperty(Element.prototype, "animate");
});

const el = (id: string) => host.querySelectorAll<HTMLElement>(".board-part")[ids.indexOf(id)];
const named = (start: string) => ids.filter((id) => id.startsWith(start));
const shown = (start: string) => named(start).map((id) => el(id).style.opacity);
const all = (n: number, value: string) => Array.from({ length: n }, () => value);
const moved = (start: string) => named(start).filter((id) => running().some(({ of }) => of === el(id)));
const wait = (ms: number) => { vi.advanceTimersByTime(ms); };
const TURNS = [45, 90, 135, 180, 225, 270, 315, 0].map((deg) => `rotate(${deg}deg)`);
const still = () => vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} }));

it("every part drawn is told by its name", () => {
  expect(host.querySelectorAll(".board-part")).toHaveLength(ids.length);
  expect(el("lamp3").style.left).toBe("61px");
});

it("the asphalt is laid by the board itself", () => {
  expect(host.querySelector<HTMLElement>(".board")!.style.background).toContain("128px 128px");
});

it("a picture that did not arrive leaves no broken frame", () => {
  const picture = el("puff").querySelector("img")!;
  act(() => { picture.dispatchEvent(new Event("error")); });
  expect(picture.style.visibility).toBe("hidden");
});

it("what moves on past its act is gone before anything can move it again", () => {
  const list = (rows: unknown) => rows as readonly Row[];
  const ends = (rows: unknown) => Math.max(...list(rows).map(([ms]) => ms));
  for (const { states, acts } of art.widgets) {
    /** What in `state`, asked at `ms`, moves `id` before it is over at `until`: a cue is answered as soon as the act before it ends. */
    const taken = (id: string, until: number, state: string, ms: number): string[] => (ms >= until ? [] : Object.values(states[state].on)
      .flatMap(({ act: name, to }) => [...(id in acts[name].rows ? [`${name} takes ${id} at ${ms} of ${until}`] : []), ...taken(id, until, to, ms + acts[name].ms)]));
    for (const { act: name, to } of Object.values(states).flatMap((s): Step[] => Object.values(s.on))) {
      const { ms, rows } = acts[name];
      const late = Object.entries(rows).filter(([, r]) => ends(r) > ms && list(r).some(([, t]) => t !== null));
      expect(late.flatMap(([id, r]) => taken(id, ends(r), to, ms))).toEqual([]);
      expect(late.every(([, r]) => list(r)[0][2] === 0 && list(r)[list(r).length - 1][2] === 0)).toBe(true);
    }
  }
});

describe("the lights", () => {
  const look = () => ({ neon: shown("neon"), wash: shown("wash"), refl: shown("refl-"), bulbs: shown("bulbpool"), steam: shown("steam"), puff: shown("puff") });
  const DARK = { neon: all(8, "0"), wash: all(4, "0"), refl: all(4, "0"), bulbs: ["0"], steam: ["0.17", "0.2", "0.17"], puff: ["0"] };
  const LIT = { neon: all(8, ""), wash: all(4, ""), refl: all(4, ""), bulbs: [""], steam: ["0.62", "0.7", "0.6"], puff: ["0"] };

  it("light the water with the street, and take it away", () => {
    expect(look()).toEqual(DARK);
    board.tap("E");
    wait(LONG);
    expect([look(), running()]).toEqual([LIT, []]);
    board.tap("E");
    wait(LONG);
    expect([look(), running()]).toEqual([DARK, []]);
  });

  it("each side of the sign stays turned at rest and as it fades", () => {
    const turned = () => named("neon").map((id) => el(id).style.transform);
    expect(turned()).toEqual(TURNS);
    for (let n = 0; n < 2; n++) {
      board.tap("E");
      expect(turned()).toEqual(TURNS);
      const sides = running().filter(({ of }) => named("neon").some((id) => of === el(id)));
      expect(sides).toHaveLength(8);
      // a fade that named a transform would take the turn's place
      expect(sides.flatMap(({ frames }) => frames).some((f) => "transform" in f)).toBe(false);
      wait(LONG);
      expect(turned()).toEqual(TURNS);
    }
  });

  it("change in place under Reduce Motion", () => {
    still();
    for (const want of [LIT, DARK]) {
      board.tap("E");
      wait(LONG);
      expect([look(), asked.size]).toEqual([want, 0]);
    }
  });
});

describe("a shake", () => {
  it("runs two rings through each puddle, then leaves calm water", () => {
    board.tap("R");
    wait(1500);
    expect(moved("ring")).toHaveLength(8);
    wait(LONG);
    expect([shown("ring"), running()]).toEqual([all(24, "0"), []]);
  });

  it("asked for again as soon as it can be sends out rings of its own, at full strength", () => {
    // the rings of the first are not yet out in the furthest puddle
    vi.spyOn(window, "getComputedStyle").mockReturnValue({ opacity: "0" } as CSSStyleDeclaration);
    board.tap("R");
    wait(1700);
    expect(board.tap("R")).toBe(true);
    expect([moved("ring0-").length, moved("ring1-").length]).toEqual([8, 8]);
    const peaks = running().filter(({ of }) => named("ring1-").some((id) => of === el(id))).map(({ frames }) => Math.max(...frames.map((f) => Number(f["opacity"]))));
    expect(peaks.sort()).toEqual([0.28, 0.28, 0.28, 0.28, 0.5, 0.5, 0.5, 0.5]);
    wait(LONG);
    expect([shown("ring"), running()]).toEqual([all(24, "0"), []]);
  });

  it("held still under Reduce Motion, and a big trick's jig, leave the water calm", () => {
    board.cue("trick20");
    expect(moved("ring")).toEqual([]);
    wait(LONG);
    still();
    for (const go of [() => { board.tap("R"); }, () => { board.cue("trick20"); }]) {
      go();
      wait(100);
      expect([shown("ring"), running()]).toEqual([all(24, "0"), []]);
      wait(LONG);
    }
  });
});
