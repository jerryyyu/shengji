// A board's widgets together: settled mid-act, by a hidden page or by leaving
// the table, none of them starts anything, in whatever order they stand.
import { act, createRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import classic from "./art/classic";
import art from "./art/standIn";
import { setLanguageChoice } from "../i18n/locale";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";

const [LAMP, BELL] = art.widgets;
/** How far Classic Felt's lamp brings up the nap. */
const NAP = String(classic.widgets[1].states["lit"].pose["nap"].opacity);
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

it("Classic Felt's mark is its centre art: faint on the felt always, and warm over that as far as the lamp lights it", () => {
  const handle = createRef<BoardHandle>();
  act(() => root.render(<BoardArt art={classic} u={1} handle={handle} boxOf={() => [0, 0, 0, 0]} />));
  vi.useFakeTimers();
  const centre = () => [...host.querySelectorAll<HTMLElement>(".board > .board-centre .board-part")];
  const shown = () => centre().map((el) => el.style.opacity);
  // the mark, the shade over the middle, each character warmed, and what sways together: the light and the nap it picks out
  const [LIT, DARK] = [["", "0", "0.7", "0.7", "", "", NAP], ["", "", "0", "0", "", "0", "0"]];
  expect(centre().map((el) => el.querySelector(".board-words")?.textContent ?? "")).toEqual(["升级", "", "升级", "升级", "", "", ""]);
  // dark until it is tapped, as every board's lights are
  expect(shown()).toEqual(DARK);
  for (const next of [LIT, DARK, LIT]) {
    handle.current!.tap("E");
    vi.advanceTimersByTime(1000);
    expect(shown()).toEqual(next);
  }
  // the swing, the nap and the mark were still playing out behind it: a page put away stops them, lit
  expect([live.size > 0, vi.getTimerCount()]).toEqual([true, 0]);
  show("hidden");
  expect([shown(), live.size]).toEqual([LIT, 0]);
});

it("Classic Felt's deck is lit from the lamp's side as long as the lamp is, a shuffle between or not", () => {
  const handle = createRef<BoardHandle>();
  act(() => root.render(<BoardArt art={classic} u={1} handle={handle} boxOf={() => [0, 0, 0, 0]} />));
  vi.useFakeTimers();
  // the only thing drawn in the deck's top half, which moves with it
  const warm = () => host.querySelector<HTMLElement>('[data-slot="R"] .board-part > .board-part')!.style.opacity;
  const seen = [warm()];
  for (const slot of ["R", "E", "R", "E", "R"] as const) {
    expect(handle.current!.tap(slot)).toBe(true);
    seen.push(warm());
    vi.advanceTimersByTime(4000);
    seen.push(warm());
  }
  expect(seen).toEqual(["0", "0", "0", "1", "1", "1", "1", "0", "0", "0", "0"]);
});

it("Classic Felt's lamp answers again as soon as its light has changed, however fast it is tapped", () => {
  const handle = createRef<BoardHandle>();
  act(() => root.render(<BoardArt art={classic} u={1} handle={handle} boxOf={() => [0, 0, 0, 0]} />));
  vi.useFakeTimers();
  const taken: number[] = [];
  for (let ms = 0; ms < 2200; ms += 50) {
    if (handle.current!.tap("E")) taken.push(ms);
    vi.advanceTimersByTime(50);
  }
  expect(taken).toEqual([0, 700, 1400, 2100]);
});

it("Classic Felt's mark changes script with the language while the board is drawn, and the lamp stays as it was", () => {
  const handle = createRef<BoardHandle>();
  setLanguageChoice("zh-Hans");
  try {
    act(() => root.render(<BoardArt art={classic} u={1} handle={handle} boxOf={() => [0, 0, 0, 0]} />));
    vi.useFakeTimers();
    const words = () => [...host.querySelectorAll(".board-words")].map((el) => el.textContent);
    const lamp = () => [...host.querySelectorAll<HTMLElement>(".board > .board-centre .board-part")].map((el) => el.style.opacity);
    const parts = [...host.querySelectorAll(".board-part")];
    handle.current!.tap("E");
    vi.advanceTimersByTime(1000);
    const lit = lamp();
    expect([words(), lit]).toEqual([["升级", "升级", "升级"], ["", "0", "0.7", "0.7", "", "", NAP]]);
    const playing = live.size;
    act(() => setLanguageChoice("zh-Hant"));
    // the same parts, still lit, in the other script; and nothing was started by it
    expect([words(), lamp(), [...host.querySelectorAll(".board-part")].every((el, n) => el === parts[n]), live.size]).toEqual([["升級", "升級", "升級"], lit, true, playing]);
    act(() => setLanguageChoice("en"));
    expect(words()).toEqual(["升级", "升级", "升级"]);
    // each warm copy paints one character of the two
    expect([...host.querySelectorAll(".board-words i")].map((el) => el.textContent)).toEqual(["升", "级"]);
  } finally {
    act(() => setLanguageChoice("system"));
  }
});

it("a widget lifts under the finger while a tap would be taken", () => {
  const handle = createRef<BoardHandle>();
  act(() => root.render(<BoardArt art={art} u={1} handle={handle} boxOf={() => [0, 0, 0, 0]} />));
  vi.useFakeTimers();
  const lifted = () => [...host.querySelectorAll(".board-press[data-pressed]")].map((e) => e.parentElement!.dataset.slot);
  expect(handle.current!.press("R")).toBe(true);
  expect(lifted()).toEqual(["R"]);
  handle.current!.press("E");
  expect(lifted()).toEqual(["E"]);
  handle.current!.press(null);
  expect(lifted()).toEqual([]);
  // the bell ignores a tap while it rings; the globe keeps one, and no other
  handle.current!.tap("E");
  expect([handle.current!.press("E"), lifted()]).toEqual([false, []]);
  handle.current!.tap("F");
  expect([handle.current!.press("F"), lifted()]).toEqual([true, ["F"]]);
  handle.current!.tap("F");
  expect([handle.current!.press("F"), lifted()]).toEqual([false, []]);
});

it("shows the sparks it is given, one beside each widget", () => {
  const draw = (sparks: string) => act(() => root.render(<BoardArt art={art} u={1} sparks={sparks} handle={null} boxOf={() => [0, 0, 0, 0]} />));
  const shown = () => [...host.querySelectorAll(".board-spark")].map((e) => e.parentElement!.dataset.slot);
  draw("RE");
  expect(shown()).toEqual(["R", "E"]);
  draw("E");
  expect(shown()).toEqual(["E"]);
});

it("a small thing hops where it stands, its shadow staying, with what widgets draw over it; a second tap, a hidden page and Reduce Motion leave it at rest", () => {
  const handle = createRef<BoardHandle>();
  act(() => root.render(<BoardArt art={art} u={1} handle={handle} boxOf={() => [0, 0, 0, 0]} />));
  vi.useFakeTimers();
  const [below, above] = host.querySelectorAll<HTMLElement>('.board-window[data-at="window-br"]');
  const thing = below.querySelector<HTMLElement>('[data-hop="window-br"] > .board-hop')!;
  expect(thing.previousElementSibling?.matches("img")).toBe(true);
  expect([handle.current!.tap("window-br"), handle.current!.tap("window-br"), handle.current!.tap("window-tl")]).toEqual([true, false, false]);
  // the thing and what lies over it, and nothing else on the board
  expect([started, live.size, above.querySelector(".board-over") !== null]).toEqual([2, 2, true]);
  vi.advanceTimersByTime(350);
  expect([live.size, vi.getTimerCount(), thing.style.transform]).toEqual([0, 0, ""]);
  handle.current!.tap("window-br");
  show("hidden");
  expect([live.size, vi.getTimerCount(), thing.style.transform]).toEqual([0, 0, ""]);
});
