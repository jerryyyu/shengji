// Koi Garden: the lap on any table, and four lilies that both the koi and
// the willow change, each keeping its own state.
import { act, createRef } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import art, { passes } from "./art/koi";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import type { Box, Part, Place, Row } from "./types";

const flat = (parts: readonly Part[]): Part[] => parts.flatMap((p) => [p, ...flat(p.parts ?? [])]);
const PHONE: Place = { felt: [-715, -46, 844, 390], centre: [-293, 104], window: () => [-165, 20] };
/** A sideways iPad 13: a little wider, and the middle far lower. */
const IPAD: Place = { felt: [-756, -46, 860, 600], centre: [-349, 233], window: () => [-165, 20] };
/** An upright iPad mini: narrow, with home high above the middle. */
const UPRIGHT: Place = { felt: [-500, -46, 640, 800], centre: [-149, 243], window: () => [-165, 20] };
/** The four pads from the corner of the koi's slot on a table, in the order the lap meets them. */
const pads = ({ centre: [x, y] }: Place): [number, number][] => [[x + 230, y + 82], [x - 128, y + 91], [x - 230, y - 74], [x + 138, y - 78]];

describe("the koi's lap", () => {
  const { rows } = art.widgets[0].acts.lap;
  /** Where a koi is at each row, from home, and its heading. */
  const path = (id: string, at: Place) => {
    const r = rows[id];
    if (typeof r !== "function") throw new Error(`${id} swims the same way on every table`);
    return r(at).map(([ms, t]: Row) => [ms, ...(String(t).match(/-?[\d.]+/g) ?? []).map(Number)]);
  };

  /** Tables as the browser lays them out: the middle, then the pads in the lap's order. */
  it.each<[string, readonly [number, number], [number, number][], number]>([
    ["a phone", [-281, 102], [[-63, 184], [-409, 193], [-499, 28], [-143, 24]], 20],
    ["an iPad 13", [-348, 233], [[-118, 315], [-476, 324], [-578, 159], [-210, 155]], 20],
    ["a wide desktop", [-518, 262], [[-288, 344], [-646, 353], [-748, 188], [-380, 184]], 20],
    // it brushes a pad's edge where the table is this narrow
    ["an upright iPad mini", [-150, 243], [[46, 325], [-278, 334], [-346, 169], [-12, 165]], 40],
  ])("on %s it reaches all four pads, one after another", (_, centre, lilies, within) => {
    const place: Place = { ...PHONE, centre };
    const all = path("red", place);
    const times = lilies.map((p) => passes(p, place));
    expect(times).toEqual([...times].sort((a, b) => a - b));
    for (const [n, [x, y]] of lilies.entries()) {
      const near = Math.min(...all.slice(1).flatMap(([, dx, dy], i) => [0, 0.25, 0.5, 0.75].map((k) =>
        Math.hypot(20 + dx + (all[i][1] - dx) * k - x, 20 + dy + (all[i][2] - dy) * k - y))));
      expect([n, near < within]).toEqual([n, true]);
    }
  });

  it.each(["red", "black"])("%s ends where it started, at rest", (id) => {
    for (const at of [PHONE, IPAD, UPRIGHT]) {
      const all = path(id, at);
      const [first, last] = [all[0], all[all.length - 1]];
      expect(last.slice(1, 3)).toEqual([0, 0]);
      expect((last[3] - first[3]) % 360).toBe(0);
    }
  });

  it("faces the way it swims", () => {
    const all = path("red", IPAD);
    for (let i = 4; i < all.length - 4; i++) {
      const way = (Math.atan2(all[i + 1][2] - all[i - 1][2], all[i + 1][1] - all[i - 1][1]) * 180) / Math.PI;
      expect([i, Math.abs(((((all[i][3] - way) % 360) + 540) % 360) - 180) < 20]).toEqual([i, true]);
    }
  });
});

describe("the net of light on the water", () => {
  const { src, tile: [w, h], from: [x, y], strength } = art.floor!;
  it("is laid once, faint, under everything else, with its own point on the middle of the cross at any size", () => {
    for (const u of [1, 1.6]) {
      const html = renderToStaticMarkup(<BoardArt art={art} u={u} handle={null} boxOf={() => [0, 0, 0, 0]} />);
      const host = document.createElement("div");
      host.innerHTML = html;
      const floor = host.querySelector<HTMLElement>(".board")!.firstElementChild as HTMLElement;
      expect([floor.className, html.split(src).length - 1, Number(floor.style.opacity)]).toEqual(["board-floor", 1, strength]);
      expect(floor.style.getPropertyValue("--unit")).toBe(`${u}px`);
      expect((floor.firstElementChild as HTMLElement).style.backgroundSize).toBe(`${w * u}px ${h * u}px`);
      // its place down the mat is a box's own, whose share of the mat's height is of the whole of it
      expect(html).toContain(`top:calc(var(--board-mid) - ${(h + y) * u}px)`);
      expect(html).toContain(`background-position:calc(50% + ${(w / 2 - x) * u}px) 0`);
    }
    expect(strength).toBeLessThanOrEqual(0.25);
  });
});

describe("the lotus", () => {
  it.each(["pull", "light", "douse"])("turns as one flower as the willow is pulled (%s): both rings the same way, once about, resting as they began", (act) => {
    const { rows } = art.widgets[1].acts[act];
    const turns = ["outer", "inner"].map((id) => {
      const r = rows[id];
      if (typeof r === "function") throw new Error(`${id} turns the same way on every table`);
      return r.map(([ms, how]) => [ms, Number(/-?[\d.]+/.exec(how ?? "")?.[0])]);
    });
    for (const ring of turns) expect([ring[0][1], ring[ring.length - 1][1]]).toEqual([0, -360]);
    expect(turns[0].map(([ms]) => ms)).toEqual(turns[1].map(([ms]) => ms));
    // the heart stays with the ring round it
    for (const [n, [, deg]] of turns[0].entries()) expect(Math.abs(deg - turns[1][n][1])).toBeLessThan(10);
  });
});

describe("the lilies", () => {
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  const real = Object.getOwnPropertyDescriptor(Element.prototype, "animate");
  const live = new Set<object>();
  let still = false;
  const handle = createRef<BoardHandle>();
  const NAMES = ["lower-right", "lower-left", "upper-left", "upper-right"];

  beforeEach(() => {
    still = false;
    live.clear();
    window.matchMedia = ((q: string) => ({ matches: still && q.includes("reduce") })) as typeof window.matchMedia;
    Element.prototype.animate = function () {
      const run = { cancel: () => { live.delete(run); } };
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

  /** Each pad's part, in the lap's order. */
  const padsDrawn = () => NAMES.map((n) => host.querySelector<HTMLElement>(`[data-fixture="fixture-${n}"]`)!);
  /** What the four show, open "o" or closed ".", in the lap's order. */
  const seen = () => padsDrawn().map((p) => (p.querySelector<HTMLElement>(".board-part .board-part")!.style.transform.startsWith("scale(1)") ? "o" : ".")).join("");
  /** Which of them, then the lotus's two rings, are lit "*" or not ".". */
  const lit = () => [...padsDrawn().map((p) => p.querySelector<HTMLElement>(".board-part .board-part .board-part")!), partOf("outerLight"), partOf("innerLight")]
    .map((l) => (l.style.opacity === "1" ? "*" : ".")).join("");
  /** The element of a widget's part that is a picture, told by that. */
  const partOf = (id: string) => {
    const src = flat(art.widgets.flatMap((w) => w.parts)).find((p) => p.id === id)!.src;
    return [...host.querySelectorAll("img")].find((i) => i.getAttribute("src") === src)!.parentElement!;
  };
  const draw = () => {
    /** The phone's table, in the felt's px. */
    const boxOf = (el: Element | null): Box => {
      const fixture = el?.closest("[data-fixture]");
      if (fixture) { const [x, y] = pads(PHONE)[NAMES.indexOf(fixture.getAttribute("data-fixture")!.slice(8))]; return [715 + x, 46 + y, 0, 0]; }
      if (el?.classList.contains("board-slot")) return [715, 46, 52, 52];
      return el?.classList.contains("board") ? [0, 0, 844, 390] : [422, 150, 0, 0];
    };
    act(() => root.render(<BoardArt art={art} u={1} handle={handle} boxOf={boxOf} />));
    vi.useFakeTimers();
  };
  const wait = (ms: number) => vi.advanceTimersByTime(ms);
  const [KOI, WILLOW] = ["R", "E"] as const;

  it("a lap opens each as the koi reaches it, and the next lap closes them", () => {
    draw();
    expect(seen()).toBe("....");
    handle.current!.tap(KOI);
    const after = [750, 850, 2200, 2300, 3600, 3700, 5100, 5200].reduce<[number, string[]]>(([t, all], ms) => { wait(ms - t); return [ms, [...all, seen()]]; }, [0, []])[1];
    expect(after).toEqual(["....", "o...", "o...", "oo..", "oo..", "ooo.", "ooo.", "oooo"]);
    wait(10_000);
    handle.current!.tap(KOI);
    wait(10_000);
    expect([seen(), live.size, vi.getTimerCount()]).toEqual(["....", 0, 0]);
  });

  it("a pull changes all four in a wave from left to right", () => {
    draw();
    handle.current!.tap(WILLOW);
    const at = (ms: number) => { wait(ms); return seen(); };
    expect([at(339), at(1), at(170), at(170), at(170)]).toEqual(["....", "..o.", ".oo.", ".ooo", "oooo"]);
  });

  it("a pull during a lap is answered at once: open and closed stand side by side until both have been round", () => {
    draw();
    handle.current!.tap(KOI);
    wait(3000);
    expect(seen()).toBe("oo..");
    expect(handle.current!.tap(WILLOW)).toBe(true);
    wait(700);
    expect(seen()).toBe("o.oo");                       // the wave has still to reach the first, and the koi's change to the third waits
    wait(10_000);
    // each has been changed twice, by the koi and by the willow
    expect([seen(), live.size, vi.getTimerCount()]).toEqual(["....", 0, 0]);
  });

  it("a pull that opens them lights them and the lotus; the next closes them and all goes dark", () => {
    draw();
    expect(lit()).toBe("......");
    handle.current!.tap(WILLOW);
    wait(10_000);
    expect([seen(), lit()]).toEqual(["oooo", "******"]);
    handle.current!.tap(WILLOW);
    wait(20);
    expect([seen(), lit()]).toEqual(["oooo", "......"]); // the light goes first
    wait(10_000);
    expect([seen(), lit()]).toEqual(["....", "......"]);
  });

  it("the koi open them unlit; a pull then closes them and lights nothing", () => {
    draw();
    handle.current!.tap(KOI);
    wait(10_000);
    expect([seen(), lit()]).toEqual(["oooo", "......"]);
    handle.current!.tap(WILLOW);
    wait(10_000);
    expect([seen(), lit()]).toEqual(["....", "......"]);
    handle.current!.tap(WILLOW);
    wait(10_000);
    expect([seen(), lit()]).toEqual(["oooo", "******"]);
  });

  it("a lap puts out what is lit as it sets out, then closes them", () => {
    draw();
    handle.current!.tap(WILLOW);
    wait(10_000);
    handle.current!.tap(KOI);
    wait(20);
    expect([seen(), lit()]).toEqual(["oooo", "......"]);
    wait(10_000);
    expect([seen(), lit()]).toEqual(["....", "......"]);
  });

  it.each([1, 10, 50, 100, 340, 500, 800, 1500, 2300, 3000])("a lap begun %i ms after a pull leaves no lily that the next pull or lap misses", (gap) => {
    const both = () => {
      handle.current!.tap(WILLOW);
      wait(gap);
      handle.current!.tap(KOI);
      wait(10_000);
      return seen();
    };
    draw();
    const after = both();
    expect([after, lit()]).toEqual(["....", "......"]);
    handle.current!.tap(WILLOW);
    wait(10_000);
    expect([seen(), lit()]).toEqual(["oooo", "******"]);
    handle.current!.tap(WILLOW);
    wait(10_000);
    // the same again, then the koi: they open all four, and light none
    expect(both()).toBe("....");
    handle.current!.tap(KOI);
    wait(10_000);
    expect([seen(), lit()]).toEqual(["oooo", "......"]);
  });

  it.each([[348, 2179], [231, 2277], [482, 1390], [107, 2400], [508, 2540]])("a pull, a lap %i ms after it and another pull %i ms later leave all four alike, lit with the lotus", (lap, again) => {
    draw();
    handle.current!.tap(WILLOW);
    wait(lap);
    handle.current!.tap(KOI);
    wait(again);
    handle.current!.tap(WILLOW);
    wait(12_000);
    expect([seen(), lit()]).toEqual(["oooo", "******"]);
  });

  it("the lit lotus's light and the two fallen leaves are on the water while it is lit, and no longer", () => {
    draw();
    const lies = () => ["glow", "afloat"].map((id) => partOf(id).style.opacity).join();
    expect(lies()).toBe("0,0");
    handle.current!.tap(WILLOW);
    wait(10_000);
    expect(lies()).toBe("1,1");
    handle.current!.tap(KOI);
    wait(10_000);
    expect(lies()).toBe("0,0");
    // twice more: on, then put out by the willow itself
    for (const then of ["1,1", "0,0"]) { handle.current!.tap(WILLOW); wait(10_000); expect(lies()).toBe(then); }
  });

  it("nothing that crosses the water or trails a koi is seen once it is still again, whatever was tapped", () => {
    draw();
    const seenOf = () => ["sweep", "shimmer", "redWake", "blackWake"].map((id) => partOf(id).style.opacity).join("");
    for (const slot of [null, WILLOW, KOI, KOI, WILLOW, WILLOW]) {
      if (slot) handle.current!.tap(slot);
      wait(10_000);
      expect([slot, seenOf()]).toEqual([slot, "0000"]);
    }
  });

  it("one change waits for a flower that is still turning, and no more than one", () => {
    draw();
    handle.current!.tap(KOI);
    wait(800);                                         // the first flower has just begun to open
    handle.current!.tap(WILLOW);
    wait(850);
    expect(seen()).toBe("oooo");                       // the wave's change to it waits
    wait(700);
    expect(seen()[0]).toBe(".");
  });

  it("a hidden page leaves each as the lap or the wave would have", () => {
    draw();
    handle.current!.tap(KOI);
    wait(1000);
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    document.dispatchEvent(new Event("visibilitychange"));
    expect([seen(), live.size, vi.getTimerCount()]).toEqual(["oooo", 0, 0]);
  });

  it("Reduce Motion: a tap or a pull changes all four at once, with nothing moving", () => {
    still = true;
    draw();
    handle.current!.tap(KOI);
    wait(0);
    expect(seen()).toBe("oooo");
    handle.current!.tap(WILLOW);
    wait(1000);
    expect([seen(), lit(), live.size]).toEqual(["....", "......", 0]);
    wait(1000);
    handle.current!.tap(WILLOW);
    wait(1000);
    expect([seen(), lit(), live.size]).toEqual(["oooo", "******", 0]);
  });
});
