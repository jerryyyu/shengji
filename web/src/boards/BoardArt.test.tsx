// A board's widgets together: settled mid-act, by a hidden page or by leaving
// the table, none of them starts anything, in whatever order they stand.
import { act, createRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import art from "./art/standIn";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";

const [LAMP, BELL] = art.widgets;
const SPARK_AT = 400;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let started: number;
const live = new Set<object>();
const real = Object.getOwnPropertyDescriptor(Element.prototype, "animate");

const show = (state: "hidden" | "visible") => {
  vi.spyOn(document, "visibilityState", "get").mockReturnValue(state);
  document.dispatchEvent(new Event("visibilitychange"));
};

beforeEach(() => {
  started = 0;
  live.clear();
  Element.prototype.animate = function () {
    const run = { cancel: () => { live.delete(run); } };
    started++;
    live.add(run);
    return run as unknown as Animation;
  };
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.restoreAllMocks();
  if (real) Object.defineProperty(Element.prototype, "animate", real);
  else Reflect.deleteProperty(Element.prototype, "animate");
});

describe.each([["lamp first", [LAMP, BELL]], ["bell first", [BELL, LAMP]]])("the bell cut short before it lights the lamp, %s", (_, widgets) => {
  /** The bell rung and nearly at its spark; the parts are kept, to read after an unmount. */
  const ring = () => {
    const handle = createRef<BoardHandle>();
    act(() => root.render(<BoardArt art={{ ...art, widgets }} u={1} handle={handle} boxOf={() => [0, 0, 0, 0]} />));
    vi.useFakeTimers();
    const lamp = [...host.querySelectorAll<HTMLElement>('.board-part')].filter((el) => el.style.opacity === "0");
    const bell = host.querySelector<HTMLElement>('[data-slot="E"] .board-part')!;
    expect(lamp).toHaveLength(2);
    expect(handle.current!.tap("E")).toBe(true);
    vi.advanceTimersByTime(SPARK_AT - 1);
    expect([started, live.size]).toEqual([1, 1]);
    return { handle, still: () => [...lamp.map((el) => el.style.opacity), bell.style.transform] };
  };
  const nothingRuns = () => expect([started, live.size, vi.getTimerCount()]).toEqual([1, 0, 0]);
  const LIT = ["", "", ""];

  it("a hidden page: the lamp is lit, nothing runs, and it is not lit again on return", () => {
    const { handle, still } = ring();
    show("hidden");
    nothingRuns();
    expect(still()).toEqual(LIT);
    show("visible");
    vi.advanceTimersByTime(60_000);
    nothingRuns();
    expect(still()).toEqual(LIT);
    // lit, so a tap now puts it out: the spark was spent once
    expect(handle.current!.tap("R")).toBe(true);
    expect(still()[0]).toBe("0");
  });

  it("the board taken away: the lamp is lit and nothing runs", () => {
    const { still } = ring();
    act(() => root.unmount());
    nothingRuns();
    expect(still()).toEqual(LIT);
    vi.advanceTimersByTime(60_000);
    nothingRuns();
  });
});

it("left alone, the bell lights the lamp once, partway", () => {
  const handle = createRef<BoardHandle>();
  act(() => root.render(<BoardArt art={art} u={1} handle={handle} boxOf={() => [0, 0, 0, 0]} />));
  vi.useFakeTimers();
  handle.current!.tap("E");
  vi.advanceTimersByTime(SPARK_AT);
  expect([started, live.size]).toEqual([3, 3]);
  vi.advanceTimersByTime(60_000);
  expect([started, live.size, vi.getTimerCount()]).toEqual([3, 0, 0]);
});
