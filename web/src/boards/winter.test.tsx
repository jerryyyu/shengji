// Winter Pines as its drawing plays it: the crystal and the frost keep with
// the glass they lie on, whatever the globe and the lights are doing.
import { act, createRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import koi from "./art/koi";
import art from "./art/winter";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import type { BoardArt as Art, Part } from "./types";

const flat = (parts: readonly Part[]): Part[] => parts.flatMap((p) => [p, ...flat(p.parts ?? [])]);
const SHAKE_MS = 3500;
/** Longer than any act and what trails it. */
const LONG = 6000;
const real = Object.getOwnPropertyDescriptor(Element.prototype, "animate");
/** The moves asked for: the element each is of, and when it is over by itself. */
const asked = new Map<object, { of: Element; end: number }>();
const running = (): Element[] => [...asked.values()].filter(({ end }) => end > performance.now()).map(({ of }) => of);
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(() => {
  asked.clear();
  Element.prototype.animate = function (_, timing) {
    const { delay = 0, duration = 0 } = typeof timing === "object" ? timing : { duration: timing };
    const run = { cancel: () => { asked.delete(run); } };
    asked.set(run, { of: this, end: performance.now() + delay + Number(duration) });
    return run as unknown as Animation;
  };
  // jsdom draws on no canvas: every call answers, and draws nothing
  const pen: object = new Proxy({}, { get: (_, name) => (name === "canvas" ? { width: 0, height: 0 } : () => pen), set: () => true });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(pen as CanvasRenderingContext2D);
  vi.stubGlobal("Path2D", class { moveTo() {} lineTo() {} closePath() {} });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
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

function draw(board: Art = art): BoardHandle {
  const handle = createRef<BoardHandle>();
  act(() => root.render(<BoardArt art={board} u={1} handle={handle} boxOf={(el) => (el ? [0, 0, 844, 390] : [0, 0, 0, 0])} />));
  vi.useFakeTimers();
  return handle.current!;
}
/** The element of the part of that name, told by its picture or by a part inside it. */
function el(id: string): HTMLElement {
  const src = (p: Part): string | undefined => p.src ?? p.parts?.map(src).find((s) => s !== undefined);
  const part = flat(art.widgets.flatMap((w) => w.parts)).find((p) => p.id === id)!;
  let at = [...host.querySelectorAll("img")].find((i) => i.getAttribute("src") === src(part))!.parentElement!;
  for (let inner: Part | undefined = part; inner && !inner.src; inner = inner.parts?.[0]) at = at.parentElement!;
  return at;
}
const shown = (...ids: string[]) => ids.map((id) => el(id).style.opacity);
const ICE = ["frost1", "frost2", "frost3", "litArms", "litCore"];
const [DARK, LIT] = [["0", "0", "0", "0", "0"], ["", "0.85", "0.7", "0.6", ""]];
const wait = (ms: number) => { vi.advanceTimersByTime(ms); };

it("the snow on the mat is laid by the board itself, and only by one that has any", () => {
  draw();
  expect(host.querySelector<HTMLElement>(".board")!.style.background).toContain("100% 100%");
  act(() => root.render(<BoardArt art={koi} u={1} handle={null} boxOf={() => [0, 0, 0, 0]} />));
  expect(host.querySelector<HTMLElement>(".board")!.style.background).toBe("");
});

describe("the lights", () => {
  it("bring the frost and the crystal up with them, and take them away", () => {
    const board = draw();
    expect(shown(...ICE)).toEqual(DARK);
    expect(shown("crystal")).toEqual([""]);
    board.tap("E");
    wait(LONG);
    expect([shown(...ICE), running().length]).toEqual([LIT, 0]);
    board.tap("E");
    wait(LONG);
    expect([shown(...ICE), running().length]).toEqual([DARK, 0]);
  });

  it("are lit at once where the page is hidden as they come up, or motion is reduced", () => {
    const board = draw();
    board.tap("E");
    wait(1000);
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    document.dispatchEvent(new Event("visibilitychange"));
    expect([shown(...ICE), running().length]).toEqual([LIT, 0]);
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} }));
    wait(LONG);
    board.tap("E");
    wait(LONG);
    expect(shown(...ICE)).toEqual(DARK);
    board.tap("E");
    expect(running().length).toBe(0);
    wait(LONG);
    expect(shown(...ICE)).toEqual(LIT);
  });
});

describe("a shake", () => {
  it("leaves the lights, the frost and the crystal as they were, at each depth of snow and after the fifth", () => {
    const board = draw();
    board.tap("E");
    wait(LONG);
    const depth = () => shown("pile1", "pile2", "pile3", "pile4");
    const seen: string[][] = [];
    for (let n = 0; n < 5; n++) {
      board.tap("R");
      wait(SHAKE_MS + LONG);
      seen.push(depth());
      expect([n, shown(...ICE), shown("ice", "bulbs"), running().length]).toEqual([n, LIT, ["", ""], 0]);
    }
    expect(seen).toEqual([["1", "0", "0", "0"], ["0", "1", "0", "0"], ["0", "0", "1", "0"], ["0", "0", "0", "1"], ["0", "0", "0", "0"]]);
  });

  it("turns and fades the ice with the glass, and the lights still answer under it", () => {
    const board = draw();
    board.tap("R");
    wait(300);
    const moved = running();
    expect([moved.includes(el("bulbs")), moved.includes(el("ice")), moved.includes(el("frost1"))]).toEqual([true, true, false]);
    expect(board.tap("E")).toBe(true);
    wait(LONG);
    expect([shown(...ICE), shown("ice"), running().length]).toEqual([LIT, [""], 0]);
  });
});
