// The gift's canvases by a fake pen and a clock of our own: what runs, for how
// long, and what is given back.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LID_END, POP } from "./box/lid";
import type { Drawn } from "./cut";
import type { Live } from "./live";

const IDS = ["cloth", "flying", "inside"];
/** Every canvas asked for a pen, and what each pen drew since it was last read. */
let pens: Map<HTMLCanvasElement, string[]>;
let broken: boolean;
let frames: FrameRequestCallback[];
let gift: HTMLElement;
let now: number;

function penOf(canvas: HTMLCanvasElement): object {
  const did: string[] = [];
  pens.set(canvas, did);
  return new Proxy({ canvas }, {
    get: (own, name) => {
      if (name === "canvas") return own.canvas;
      return (..._: unknown[]) => {
        if (broken && name === "fill") throw new Error("lost");
        did.push(String(name));
        return name === "createLinearGradient" ? { addColorStop: () => {} } : null;
      };
    },
    set: () => true,
  });
}
const canvas = (id: string) => gift.querySelector<HTMLCanvasElement>(`[data-canvas="${id}"]`)!;
const widths = () => IDS.map((id) => canvas(id).width);
/** Whether `id` was drawn on since the last look. */
const drawn = (id: string) => { const did = pens.get(canvas(id))!; const some = did.some((d) => d === "fill" || d === "drawImage"); did.length = 0; return some; };
const picture = () => document.createElement("img");
const DRAWN: Drawn = { lid: picture(), heaps: [picture(), picture()] };

/** Shows frames `gap` ms apart until `ms` into the opening or nothing asks for one; the answer is how many. */
function show(from: number, until: number, gap = 16): number {
  let count = 0;
  while (frames.length > 0 && now - from < until) {
    now += gap;
    for (const f of frames.splice(0)) f(now);
    count++;
  }
  return count;
}
async function start(): Promise<Live> {
  const { liveIn } = await import("./live");
  return liveIn(gift)!;
}
function opened(live: Live): number {
  const from = now;
  live.run(() => now - from);
  return from;
}

beforeEach(() => {
  vi.resetModules();
  [pens, broken, frames, now] = [new Map(), false, [], 1000];
  gift = document.createElement("div");
  gift.innerHTML = IDS.map((id) => `<canvas data-canvas="${id}" width="0" height="0"></canvas>`).join("");
  vi.spyOn(performance, "now").mockImplementation(() => now);
  vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => frames.push(f));
  vi.stubGlobal("cancelAnimationFrame", () => { frames.length = 0; });
  vi.stubGlobal("devicePixelRatio", 3);
  const made = new WeakMap<HTMLCanvasElement, object>();
  HTMLCanvasElement.prototype.getContext = function pen(this: HTMLCanvasElement) {
    const has = made.get(this) ?? penOf(this);
    made.set(this, has);
    return has;
  } as typeof HTMLCanvasElement.prototype.getContext;
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("the gift's canvases", () => {
  it("while it waits: the ribbon is drawn once, at two px a unit at most, and nothing runs", async () => {
    await start();
    expect([drawn("cloth"), drawn("inside"), frames.length]).toEqual([true, true, 0]);
    expect(widths()).toEqual([540, 0, 380]);
  });

  it("as it opens: a loop to the lid's end, then the open box, nothing running and the lid's canvas given back", async () => {
    const live = await start();
    live.dress(DRAWN);
    const from = opened(live);
    show(from, POP - 20);
    expect([drawn("cloth"), drawn("flying"), canvas("flying").width]).toEqual([true, false, 0]);
    show(from, POP + 100);
    expect([drawn("flying"), canvas("flying").width]).toEqual([true, 380]);
    show(from, 9999);
    expect(now - from).toBeLessThan(LID_END + 20);
    expect([frames.length, ...widths()]).toEqual([0, 540, 0, 380]);
    expect(drawn("cloth")).toBe(true);
    // each picture cut for the opening alone is given back too
    const kept = [...pens.keys()].filter((c) => !gift.contains(c) && c.width > 0).map((c) => c.width);
    expect(kept).toEqual([90, 40]);                 // the shadows' own, and the lining's tile
  });

  it("stood open at any moment it stops there, and is the same picture", async () => {
    for (const ms of [0, 100, 600, 940, 1000, 1500, 1950]) {
      const live = await start();
      live.dress(DRAWN);
      const from = opened(live);
      show(from, ms);
      live.stand();
      expect([ms, frames.length, ...widths()]).toEqual([ms, 0, 540, 0, 380]);
      live.leave();
    }
  });

  it("steps down after five slow frames in a row, for good, but not for one stall", async () => {
    const live = await start();
    live.dress(DRAWN);
    let from = opened(live);
    show(from, 200);
    show(from, 450, 230);
    show(from, POP + 60);
    expect(canvas("flying").width).toBe(380);
    show(from, POP + 260, 30);
    expect(canvas("flying").width).toBe(190);
    live.leave();
    const again = await start();
    again.dress(DRAWN);
    from = opened(again);
    show(from, POP + 60);
    expect(canvas("flying").width).toBe(190);
  });

  it("draws the picture at rest again after the app was away, and none in the middle of the loop", async () => {
    const live = await start();
    drawn("cloth");
    live.again();
    expect(drawn("cloth")).toBe(true);
    opened(live);
    live.again();
    expect(drawn("cloth")).toBe(false);
  });

  it("without the lid's pictures there is no solid lid, and the rest opens", async () => {
    const from = opened(await start());
    show(from, POP + 100);
    expect([drawn("flying"), drawn("cloth"), frames.length]).toEqual([false, true, 1]);
  });

  it("closed, every canvas is given back and nothing is drawn after", async () => {
    const live = await start();
    opened(live);
    live.leave();
    live.dress(DRAWN);
    live.stand();
    live.again();
    expect([frames.length, ...widths()]).toEqual([0, 0, 0, 0]);
  });

  it("a canvas that fails takes the solids with it, never the gift; one that cannot be had is no gift of canvases", async () => {
    const live = await start();
    const from = opened(live);
    show(from, 300);
    broken = true;
    show(from, 9999);
    live.stand();
    expect([frames.length, ...widths()]).toEqual([0, 0, 0, 0]);
    HTMLCanvasElement.prototype.getContext = () => null;
    const { liveIn } = await import("./live");
    expect(liveIn(gift)).toBeNull();
  });
});
