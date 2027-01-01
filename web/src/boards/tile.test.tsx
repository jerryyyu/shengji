// The Collection's tiles: each board's own lights, short, once a tap, and only
// on a tile that is on the screen of a page that is shown, with motion allowed.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BoardTilePicture } from "./BoardTile";
import { idsOf } from "./props";
import { BOARDS, parseBoard } from "./registry";
import type { TableBoard } from "./registry";
import { TILE_MS, tileOf } from "./tile";
import type { BoardArt } from "./types";

const load = async (b: TableBoard): Promise<BoardArt> => {
  if (b.drawn.kind === "undrawn") throw new Error(`${b.id} has no art`);
  return (await b.drawn.load()).default;
};

describe.each(BOARDS.map((b) => [b.id, b] as const))("%s's tile", (_, board) => {
  /** The widget that lights it, its two looks, its act's rows, and every part it may move. */
  async function lead() {
    const tile = tileOf(await load(board));
    const [widget, lit] = [tile?.rest, tile?.lit].map((a) => a?.widgets.find((w) => w.slot === tile?.slot));
    if (!tile || !widget || !lit) throw new Error("no widget lights its middle");
    const ids = [...idsOf(widget.parts), ...(tile.rest.fixtures ?? []).flatMap((f) => idsOf(f.parts).map((id) => `${f.id}/${id}`))];
    const rows = Object.fromEntries(Object.entries(widget.acts["light"].rows).map(([id, all]) => { if (typeof all === "function") throw new Error(`${id} asks for the table's places`); return [id, all]; }));
    return { tile, widget, lit, ids, rows };
  }

  it("is over in time, and draws and moves only what a tile shows", async () => {
    const { tile, widget, lit, ids, rows } = await lead();
    expect([widget.start, lit.start]).toEqual(["rest", "lit"]);
    expect(Object.keys(rows).filter((id) => !ids.includes(id))).toEqual([]);
    expect(Object.values(rows).filter((r) => r[0][0] < 0 || r[r.length - 1][0] > TILE_MS + 1)).toEqual([]);
    const at = [...tile.rest.widgets.flatMap((w) => w.parts), ...tile.rest.still].map((p) => p.at ?? "slot");
    expect(at.filter((a) => a === "slot" || a.startsWith("window-"))).toEqual([]);
  });

  it("goes from its dark look to its lit one, all of it", async () => {
    const { widget: { states: { rest, lit } }, ids, rows } = await lead();
    const bright = (pose: typeof rest.pose, id: string) => pose[id]?.opacity ?? 1;
    const changed = ids.filter((id) => bright(rest.pose, id) !== bright(lit.pose, id));
    expect(changed.length).toBeGreaterThan(0);
    expect(changed.map((id) => [id, rows[id]?.[0][2], rows[id]?.[rows[id].length - 1][2]])).toEqual(changed.map((id) => [id, bright(rest.pose, id), bright(lit.pose, id)]));
  });
});

it.each(BOARDS.map((b) => [b.id, b] as const))("%s's tile has the widget at its table's upper right, which moves within the time and only itself", async (_, board) => {
  const toy = tileOf(await load(board))?.toy;
  const [rest, lit] = [toy?.rest, toy?.lit].map((a) => a?.widgets[0]);
  if (!rest || !lit) throw new Error("no toy");
  // the brush is drawn by the table's places: it lies still, and the tile's own one crosses
  const rows = rest.acts["play"]?.rows ?? {};
  const ids = idsOf(rest.parts);
  expect([rest.start, lit.start, rest.parts.some((p) => p.at !== undefined)]).toEqual(["rest", "lit", false]);
  expect(Object.keys(rows).length > 0).toBe(board.id !== "inkwash");
  expect(Object.entries(rows).filter(([id, r]) => !ids.includes(id) || typeof r === "function" || r[r.length - 1][0] > TILE_MS + 1)).toEqual([]);
});

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let running: Set<Element>;
let started: number;
let see: (on: boolean) => void;
beforeEach(() => {
  running = new Set();
  started = 0;
  Element.prototype.animate = function () {
    running.add(this);
    started++;
    return { cancel: () => { running.delete(this); } } as unknown as Animation;
  };
  vi.stubGlobal("IntersectionObserver", class {
    constructor(tell: (all: { isIntersecting: boolean }[]) => void) { see = (on) => { tell([{ isIntersecting: on }]); }; }
    observe() {}
    disconnect() {}
  });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(Element.prototype, "animate");
});

const show = (id: string, moment: number) => act(async () => { root.render(<BoardTilePicture board={parseBoard(id)} lit={moment > 0} moment={moment} />); });
async function drawn(id: string) {
  await show(id, 0);
  await vi.waitFor(async () => { await act(async () => {}); expect(host.querySelector(".board-part")).not.toBeNull(); });
}
const lights = (id: string) => [...host.querySelectorAll<HTMLElement>(".board-part")].find((el) => el.querySelector(`img[src*="${id}"]`) && el.style.opacity !== "");

describe("a tap on a tile", () => {
  it("plays it on the screen, again on another tap, and stops at once when another tile is tapped", async () => {
    await drawn("koi");
    expect(host.querySelectorAll(".board-toy .board-part").length).toBeGreaterThan(0);
    expect(started).toBe(0);
    see(true);
    await show("koi", 1);
    const once = started;
    expect(running.size).toBeGreaterThan(5);
    await show("koi", 2);
    expect(started).toBe(2 * once);
    await show("koi", 0);
    expect(running.size).toBe(0);
  });

  it("moves nothing on a tile off the screen, which is lit all the same", async () => {
    await drawn("koi");
    see(false);
    await show("koi", 1);
    expect(started).toBe(0);
    expect(lights("lotus_outer_lit")?.style.opacity).toBe("1");
  });

  it("stops when the tile leaves the screen or the page is hidden", async () => {
    await drawn("koi");
    const shown = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    for (const leaves of [() => see(false), () => { shown.mockReturnValue("hidden"); document.dispatchEvent(new Event("visibilitychange")); }]) {
      see(true);
      await show("koi", 1);
      expect(running.size).toBeGreaterThan(0);
      act(leaves);
      expect(running.size).toBe(0);
      await show("koi", 0);
    }
    started = 0;
    see(true);
    await show("koi", 3);
    expect(started).toBe(0);
  });

  it("moves nothing under Reduce Motion", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), addEventListener: () => {}, removeEventListener: () => {} }));
    for (const id of ["classic", "koi", "parlour"]) {
      await drawn(id);
      see(true);
      await show(id, 1);
      expect(started).toBe(0);
    }
  });

  it("Classic Felt's shows its lamp and its deck: a tap swings the one and shuffles the other", async () => {
    await drawn("classic");
    see(true);
    await show("classic", 1);
    const moving = (place: string) => [...running].filter((el) => host.querySelector(place)?.contains(el)).length;
    expect([moving(".board-hung") > 0, moving(".board-toy") > 0]).toEqual([true, true]);
    await drawn("koi");
    expect(host.querySelector(".board-hung")).toBeNull();
  });

  it("Classic Felt's stays lit when it is not the one on the stage; the others go dark", async () => {
    await drawn("classic");
    const dark = (id: string) => host.querySelectorAll<HTMLElement>(id);
    expect([...dark(".board-part")].filter((el) => el.style.opacity === "0.7")).toHaveLength(2);
    await drawn("koi");
    expect(lights("lotus_outer_lit")?.style.opacity).toBe("0");
  });
});
