// New Year Courtyard as its drawing plays it: the lattice of light and the
// firecrackers' paper, whatever order the two widgets are played in.
import { act, createRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import art, { LIGHT_AT_REST } from "./art/newyear";
import koi from "./art/koi";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import { soundFor, MANIFEST } from "./sounds/manifest";
import { ZONE } from "./slots";
import type { BoardArt as Art, Part } from "./types";

const [LANTERNS, STRING] = art.widgets;
const flat = (parts: readonly Part[]): Part[] => parts.flatMap((p) => [p, ...flat(p.parts ?? [])]);
/** Longer than any act and what trails it. */
const LONG = 6000;
const real = Object.getOwnPropertyDescriptor(Element.prototype, "animate");
const asked = new Map<object, number>();
const running = () => [...asked.values()].filter((end) => end > performance.now()).length;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(() => {
  asked.clear();
  Element.prototype.animate = function (_, timing) {
    const run = { cancel: () => { asked.delete(run); } };
    asked.set(run, performance.now() + Number(timing));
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
  vi.unstubAllGlobals();
  if (real) Object.defineProperty(Element.prototype, "animate", real);
  else Reflect.deleteProperty(Element.prototype, "animate");
});

function draw(u = 1, board: Art = art): BoardHandle {
  const handle = createRef<BoardHandle>();
  vi.useFakeTimers();
  act(() => root.render(<BoardArt art={board} u={u} handle={handle} boxOf={(el) => (el ? [0, 0, 844, 390] : [0, 0, 0, 0])} />));
  return handle.current!;
}
const wait = (ms: number) => { vi.advanceTimersByTime(ms); };
const shine = () => host.querySelector<HTMLElement>('[data-zone="shine"]')!;
/** The scraps of paper, in the order they are drawn. */
const scraps = () => {
  const pictures = new Set(flat(STRING.parts).filter((p) => p.id.startsWith("scrap")).map((p) => p.src));
  return [...host.querySelectorAll("img")].filter((i) => pictures.has(i.getAttribute("src")!)).map((i) => i.parentElement!.style);
};
/** Which litter lies on the table: the state whose pose every scrap has, by name. */
const litter = () => Object.entries(STRING.states).find(([, { pose }]) =>
  scraps().every((s, i) => s.opacity === String(pose[`scrap${i}`].opacity) && s.transform === (pose[`scrap${i}`].transform ?? "")))?.[0];
const lit = () => shine().style.opacity === "";

it("the light lost on one table is seen once the picture for another size arrives", () => {
  const { src, large } = LANTERNS.parts.find((p) => p.id === "shine")!;
  const picture = () => shine().querySelector("img")!;
  const hears = (name: "error" | "load") => { act(() => { picture().dispatchEvent(new Event(name)); }); return picture().style.visibility; };
  draw();
  const first = picture();
  expect([first.getAttribute("src"), hears("error")]).toEqual([src, "hidden"]);
  draw(1.6);
  // the same element, asked for another picture: hidden until that one is here
  expect([picture() === first, picture().getAttribute("src"), picture().style.visibility]).toEqual([true, large!.src, "hidden"]);
  expect(hears("load")).toBe("");
});
const table = () => [litter(), lit(), running()];
const reduce = () => vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} }));

it("the lattice lies as faint as its one number says before the lanterns, comes up with them and goes back to it", () => {
  const board = draw();
  expect(LIGHT_AT_REST > 0 && LIGHT_AT_REST < 1).toBe(true);
  expect(shine().style.opacity).toBe(String(LIGHT_AT_REST));
  board.tap("R");
  wait(LONG);
  expect(lit()).toBe(true);
  board.tap("R");
  wait(LONG);
  expect(shine().style.opacity).toBe(String(LIGHT_AT_REST));
  const { light, douse } = LANTERNS.acts;
  expect([light, douse].map(({ rows }) => { const r = rows["shine"]; return typeof r === "function" ? [] : [r[0][2], r[r.length - 1][2]]; })).toEqual([[LIGHT_AT_REST, 1], [1, LIGHT_AT_REST]]);
});

it("a phone's table has its own lattice and a larger one its own, as tall as the centre art zone, and only the one shown is loaded", () => {
  const sources = () => [...host.querySelectorAll("img")].map((i) => i.getAttribute("src"));
  const { src, large } = LANTERNS.parts.find((p) => p.id === "shine")!;
  draw();
  expect([sources().includes(src!), sources().includes(large!.src)]).toEqual([true, false]);
  draw(1.6);
  expect([sources().includes(src!), sources().includes(large!.src)]).toEqual([false, true]);
  const [x, , w] = large!.box;
  expect([shine().style.left, shine().style.top, shine().style.width, shine().style.height]).toEqual([`${(100 * x) / ZONE.w}%`, "0%", `${(100 * w) / ZONE.w}%`, "100%"]);
});

it("the silk is laid by the board itself, and a board with nothing by the zone gets no layer for it", () => {
  draw();
  expect(host.querySelector<HTMLElement>(".board")!.style.background).toContain("256px 256px");
  expect(host.querySelectorAll(".board-zone")).toHaveLength(2);
  draw(1, koi);
  expect(host.querySelector<HTMLElement>(".board")!.style.background).toBe("");
  expect(host.querySelectorAll(".board-zone")).toHaveLength(1);
});

it("each corner's gilding lights over the same picture, turned the same way", () => {
  for (const s of art.still.filter((p) => p.flip)) {
    expect(LANTERNS.parts.find((p) => p.id === `gilt-${s.at}`)).toMatchObject({ at: s.at, box: s.box, src: s.src, flip: s.flip });
  }
  draw();
  const turned = [...host.querySelectorAll<HTMLElement>(".board-corner img")].map((i) => i.style.transform);
  expect(turned).toEqual([1, 2].flatMap(() => ["scale(1, 1)", "scale(-1, 1)", "scale(1, -1)", "scale(-1, -1)"]));
});

it("each lantern over the top play and under yours says so, and one eased for a play is eased in its picture, not its act", () => {
  const ring = flat(LANTERNS.parts).filter((p) => p.id.startsWith("ring"));
  for (const { beside, box: [, y, , h], src } of ring) {
    const middle = y + h / 2;
    expect([beside?.split(" ")[0], src !== undefined]).toEqual([middle < -40 ? "top" : middle > 40 ? "yours" : undefined, true]);
  }
  expect(ring.filter((p) => p.beside && !p.beside.includes("wide")).map(({ box: [x, , w] }) => x + w / 2)).toEqual([0, 0]);
  const board = draw();
  const lamps = [...host.querySelectorAll<HTMLElement>("[data-beside]")];
  board.tap("R");
  wait(LONG);
  expect(lamps.map((e) => e.style.opacity + e.querySelector("img")!.style.opacity)).toEqual(Array(6).fill(""));
});

it("every string is heard, whatever paper lies there", () => {
  const strings = Object.values(STRING.states).map(({ on }) => on.tap!.act);
  expect(strings).toHaveLength(3);
  for (const name of strings) expect(soundFor(MANIFEST.newyear, `E/${name}`)?.[0]).toBe("crackers");
});

describe("the paper", () => {
  it("lands and stays until the next string leaves its own, or a new deal takes it away", () => {
    const board = draw();
    expect(litter()).toBe("hung");
    const seen = ["tap", "tap", "tap", "deal", "deal", "won", "deal"].map((how) => {
      if (how === "tap") expect(board.tap("E")).toBe(true);
      else board.cue(how as "deal" | "won");
      wait(LONG);
      board.cue("trick20");
      wait(LONG);
      return litter();
    });
    expect(seen).toEqual(["littered", "relittered", "littered", "hung", "hung", "littered", "hung"]);
  });

  it("no two strings leave the same litter, and none of it lies on the tray", () => {
    const { littered, relittered } = STRING.states;
    const at = (pose: typeof littered.pose) => Object.entries(pose).filter(([id]) => id.startsWith("scrap")).map(([, p]) => (/translate\((.+?)px, (.+?)px\)/.exec(p.transform!) ?? []).slice(1).map(Number));
    const [a, b] = [at(littered.pose), at(relittered.pose)];
    expect(a.filter(([x, y], i) => Math.hypot(x - b[i][0], y - b[i][1]) > 5).length).toBeGreaterThanOrEqual(12);
    expect([...a, ...b].filter(([x, y]) => Math.hypot(x, y) < 97)).toEqual([]);
  });

  it("is taken away by a new deal that comes while the string goes off", () => {
    const board = draw();
    board.tap("E");
    wait(500);
    board.cue("deal");
    wait(LONG);
    expect(table()).toEqual(["hung", false, 0]);
  });
});

it("a round won while a string goes off sets off no other after it, and lights the lanterns", () => {
  const board = draw();
  board.tap("E");
  wait(500);
  board.cue("won");
  wait(2 * LONG);
  expect(table()).toEqual(["littered", true, 0]);
});

describe("both together", () => {
  it.each([["the string, then the lanterns", "E", "R"], ["the lanterns, then the string", "R", "E"]] as const)("%s, twice over", (_, first, second) => {
    const board = draw();
    const seen = [1, 2].map(() => {
      expect(board.tap(first)).toBe(true);
      wait(300);
      expect(board.tap(second)).toBe(true);
      wait(2 * LONG);
      return table();
    });
    expect(seen).toEqual([["littered", true, 0], ["relittered", false, 0]]);
    board.cue("deal");
    wait(LONG);
    expect(table()).toEqual(["hung", false, 0]);
  });

  it("a page hidden as both play finds the paper down and the lights on", () => {
    const board = draw();
    board.tap("E");
    board.tap("R");
    wait(400);
    expect(running()).toBeGreaterThan(0);
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    document.dispatchEvent(new Event("visibilitychange"));
    expect(table()).toEqual(["littered", true, 0]);
  });

  it("Reduce Motion lays the paper and lights the lanterns with nothing moved, and a deal clears both", () => {
    reduce();
    const board = draw();
    const seen = ["E", "R", "E"].map((slot) => {
      board.tap(slot as "E" | "R");
      expect(running()).toBe(0);
      const there = scraps().every((s) => s.opacity === "1");
      wait(LONG);
      return [there, ...table()];
    });
    expect(seen).toEqual([[true, "littered", false, 0], [true, "littered", true, 0], [true, "relittered", true, 0]]);
    board.cue("deal");
    wait(LONG);
    expect(table()).toEqual(["hung", false, 0]);
  });

  it("an engine that cannot animate still ends each act where it should", () => {
    Reflect.deleteProperty(Element.prototype, "animate");
    const board = draw();
    for (const slot of ["E", "R"] as const) { expect(board.tap(slot)).toBe(true); wait(LONG); }
    expect(table()).toEqual(["littered", true, 0]);
    board.cue("deal");
    wait(LONG);
    expect(table()).toEqual(["hung", false, 0]);
  });

  it("in Spring Festival a new deal takes the paper and leaves the lanterns lit", () => {
    vi.useFakeTimers({ now: new Date(2027, 1, 7) });
    const board = draw();
    expect(table()).toEqual(["hung", true, 0]);
    board.tap("E");
    wait(LONG);
    expect(table()).toEqual(["littered", true, 0]);
    board.cue("deal");
    wait(LONG);
    expect(table()).toEqual(["hung", true, 0]);
  });
});
