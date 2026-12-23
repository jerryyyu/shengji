// Your own companion on the home felt: drawn as the table draws it, none
// where the table draws none, a tap on it hops it, a tap anywhere on the
// felt walks it there (around the hands, over where cards lie, to the
// nearest place it may stand) and back to its spot, its special keeps off
// the hands, a resize leaves it standing where it may, and nothing moves
// while the page is hidden.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const who = vi.hoisted(() => ({ collection: true, user: { look: "bun/plain", companions: "individual" } as Record<string, unknown> }));
vi.mock("../auth", async (real) => ({ ...(await real<typeof import("../auth")>()), useAuth: () => ({ status: "in", user: who.user }) }));
vi.mock("./feature", () => ({ useCompanions: () => who.collection }));

import HomeCompanion, { footOf, placeFigure } from "./HomeCompanion";
import type { Box, Ground } from "./HomeCompanion";
import { clearLine, freeArea, nearest, route, standsAt, walksAt } from "./homeArea";
import type { Area, Pt } from "./homeArea";
import { alongAt } from "./stageFlair";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const FELT = { w: 350, h: 200 };
/** The bottom and top hands, and the played cards lying between them. */
const HAND: Box = { x0: 140, y0: 150, x1: 210, y1: 200 };
const TOP: Box = { x0: 140, y0: 0, x1: 210, y1: 30 };
const LYING: Box = { x0: 120, y0: 60, x1: 230, y1: 140 };
const GROUND: Ground = { off: [HAND, TOP], cards: [LYING] };
interface Rec { box: string; frames: Keyframe[]; ms: number }
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let anims: Rec[];
let hidden = false;
const realMatch = window.matchMedia;
const realCtx = HTMLCanvasElement.prototype.getContext;
const width = Object.getOwnPropertyDescriptor(Element.prototype, "clientWidth");
const height = Object.getOwnPropertyDescriptor(Element.prototype, "clientHeight");

beforeEach(() => {
  who.collection = true;
  who.user = { look: "bun/plain", companions: "individual" };
  hidden = false;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  vi.useFakeTimers();
  anims = [];
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const [x, y, w, h] = this.classList.contains("home-cmp") ? [0, 0, FELT.w, FELT.h] : [0, 0, 0, 0];
    return { left: x, top: y, width: w, height: h, right: x + w, bottom: y + h, x, y, toJSON: () => ({}) } as DOMRect;
  });
  Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get() { return FELT.w; } });
  Object.defineProperty(Element.prototype, "clientHeight", { configurable: true, get() { return FELT.h; } });
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (hidden ? "hidden" : "visible") });
  (Element.prototype as unknown as { animate: unknown }).animate = function (this: Element, frames: Keyframe[], o: KeyframeAnimationOptions) {
    const rec: Rec = { box: this.className.toString().split(" ")[0], frames, ms: Number(o?.duration ?? 0) };
    anims.push(rec);
    let timer = 0;
    const finished = new Promise<void>((r) => { timer = window.setTimeout(r, rec.ms * Number(o?.iterations ?? 1)); });
    return { finished, cancel() { window.clearTimeout(timer); } } as unknown as Animation;
  };
  HTMLCanvasElement.prototype.getContext = (() => null) as unknown as typeof realCtx;
  window.matchMedia = ((q: string) => ({ matches: q === "", addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  delete (Element.prototype as unknown as { animate?: unknown }).animate;
  if (width) Object.defineProperty(Element.prototype, "clientWidth", width);
  if (height) Object.defineProperty(Element.prototype, "clientHeight", height);
  // @ts-expect-error: back to jsdom's own visibilityState
  delete document.visibilityState;
  HTMLCanvasElement.prototype.getContext = realCtx;
  window.matchMedia = realMatch;
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const tick = (ms: number) => act(async () => { vi.advanceTimersByTime(ms); for (let i = 0; i < 4; i++) await Promise.resolve(); });
const draw = () => act(async () => { root.render(<HomeCompanion away={() => GROUND} />); });
const figure = () => host.querySelector<SVGElement>(".home-cmp svg.cmp");
const walks = () => anims.filter((a) => a.box === "char-walk").map((a) => a.frames.map((k) => String(k.transform)));
const area = () => placeFigure(FELT.w, FELT.h, GROUND)!;
/** A translate as the walk writes it, and back to the felt point (the figure's feet) it stands for. */
const origin = () => ({ x: FELT.w / 2, y: FELT.h - footOf(FELT.h) });
const at = (p: Pt) => `translate(${p.x - origin().x}px, ${p.y - origin().y}px)`;
const feet = (t: string): Pt => {
  const m = /translate\((-?[\d.]+)px, (-?[\d.]+)px\)/.exec(t)!;
  return { x: Number(m[1]) + origin().x, y: Number(m[2]) + origin().y };
};
const tapAt = (x: number, y: number) => act(async () => {
  host.querySelector<HTMLElement>(".home-cmp")!.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: x, clientY: y }));
});
/** The figure's box with its feet at `p`, as `freeArea` takes it. */
const boxAt = (a: Area, p: Pt): Box => {
  const side = a.size * 0.55;
  return { x0: p.x - side, y0: p.y - a.size * 1.2, x1: p.x + side, y1: p.y };
};
const meet = (a: Box, b: Box) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;

describe("the home felt's companion", () => {
  it("is the viewer's own equipped look, at the table seat's size, standing beside the hand where no card lies", async () => {
    who.user = { look: "panda/classic", companions: "individual" };
    await draw();
    const a = area();
    const svg = figure();
    expect(svg?.classList.contains("cmp-panda")).toBe(true);
    expect(a.size).toBe(42);
    expect(svg?.getAttribute("width")).toBe(String(a.size));
    // at rest the table's figure draws no frames: its idle is still
    expect(svg?.classList.contains("cmp-rest")).toBe(true);
    expect(host.querySelector<HTMLElement>(".char-walk")?.style.transform).toBe(at(a.rest));
    // its spot is on your side of the felt, beside your hand, clear of the hands and the lying cards
    expect(a.rest.y).toBeGreaterThan(FELT.h * 0.65);
    expect(Math.abs(a.rest.x - FELT.w / 2)).toBeGreaterThan(FELT.w * 0.17);
    for (const b of [HAND, TOP, LYING]) expect(meet(boxAt(a, a.rest), b)).toBe(false);
  });

  it("is not drawn with companions switched off, or with the Collection off for this account", async () => {
    who.user = { look: "panda/classic", companions: "off" };
    await draw();
    expect(host.querySelector(".home-cmp")).toBeNull();
    who.user = { look: "panda/classic", companions: "individual" };
    who.collection = false;
    await draw();
    expect(host.querySelector(".home-cmp")).toBeNull();
  });

  it("hops on a tap on the figure", async () => {
    await draw();
    expect(figure()?.getAttribute("data-pose")).toBe("idle");
    await act(async () => { host.querySelector<HTMLElement>(".coll-figure")!.click(); });
    expect(figure()?.getAttribute("data-pose")).toBe("hop");
  });

  it("walks to a tap at the felt's top corner and back to its spot 3 s after it stands", async () => {
    await draw();
    const a = area();
    // its middle comes to the tap: its feet half a figure below it, or the nearest place it may stand
    await tapAt(FELT.w - 10, 10);
    expect(walks()).toHaveLength(1);
    const goal = feet(walks()[0][walks()[0].length - 1]);
    expect(goal).toEqual(nearest(a, { x: FELT.w - 10, y: 10 + a.size / 2 }));
    expect(goal.x).toBeGreaterThan(FELT.w / 2);
    expect(goal.y).toBeLessThan(a.rest.y - a.size);
    expect(standsAt(a, goal)).toBe(true);
    const there = anims.find((x) => x.box === "char-walk")!.ms;
    await tick(there + 100);
    await tick(2500);
    expect(walks()).toHaveLength(1);
    await tick(1000);
    expect(walks()).toHaveLength(2);
    expect(feet(walks()[1][walks()[1].length - 1])).toEqual(a.rest);
  });

  it("a tap on the lying cards walks it over them if need be to the nearest place no card lies", async () => {
    await draw();
    const a = area();
    await tapAt(FELT.w / 2, 100);
    const pts = walks()[0].map(feet);
    const goal = pts[pts.length - 1];
    expect(standsAt(a, goal)).toBe(true);
    expect(meet(boxAt(a, goal), LYING)).toBe(false);
    // every leg of the walk keeps off the hands
    for (let i = 1; i < pts.length; i++) expect(clearLine(a, pts[i - 1], pts[i])).toBe(true);
  });

  it("walks round your hand to the felt's other side", async () => {
    await draw();
    const a = area();
    const far = a.rest.x < FELT.w / 2 ? FELT.w - 20 : 20;
    await tapAt(far, FELT.h - 20);
    const pts = walks()[0].map(feet);
    expect(Math.sign(pts[pts.length - 1].x - FELT.w / 2)).toBe(Math.sign(far - FELT.w / 2));
    // the hand is in the way of a straight walk, so the walk turns, every leg clear of it
    expect(pts.length).toBeGreaterThan(2);
    for (let i = 1; i < pts.length; i++) expect(clearLine(a, pts[i - 1], pts[i])).toBe(true);
  });

  it("a store character's special lunges and steps back only where it may walk", async () => {
    who.user = { look: "lamb/newyear", companions: "individual" };
    await draw();
    const a = area();
    await act(async () => { host.querySelector<HTMLElement>(".coll-figure")!.click(); });
    const lunge = walks()[walks().length - 1].map(feet);
    expect(lunge.length).toBeGreaterThan(2);
    for (const p of lunge) expect(walksAt(a, p)).toBe(true);
  });

  it("laid out anew mid-walk, it ends the walk where it is and stands where it may on the new felt", async () => {
    await draw();
    await tapAt(FELT.w - 10, 10);
    await tick(300);
    FELT.w = 300;
    await act(async () => { window.dispatchEvent(new Event("resize")); });
    const now = area();
    const p = feet(host.querySelector<HTMLElement>(".char-walk")!.style.transform);
    expect(standsAt(now, p)).toBe(true);
    FELT.w = 350;
  });

  it("hidden as it crosses where cards lie, it stands where it may, never on the cards", async () => {
    await draw();
    const a = area();
    // a walk from its spot to the far top corner crosses the lying cards
    const far = a.rest.x < FELT.w / 2 ? FELT.w - 10 : 10;
    await tapAt(far, 10);
    const pts = walks()[0].map(feet);
    const ms = anims.find((x) => x.box === "char-walk")!.ms;
    // the moment of the walk its feet are where cards lie: there the page is hidden
    let over = -1;
    for (let k = 1; k < 40 && over < 0; k++) {
      const t = k / 40, p = alongAt(pts, t);
      if (walksAt(a, p) && !standsAt(a, p)) over = t;
    }
    expect(over).toBeGreaterThan(0);
    await tick(ms * over);
    hidden = true;
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    const p = feet(host.querySelector<HTMLElement>(".char-walk")!.style.transform);
    expect(standsAt(a, p)).toBe(true);
    expect(meet(boxAt(a, p), LYING)).toBe(false);
  });

  it("plays nothing while the page is hidden: no moment, no walk back, its figure's animations paused", async () => {
    await draw();
    hidden = true;
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(host.querySelector(".home-cmp")?.classList.contains("live-paused")).toBe(true);
    const before = anims.length;
    await tick(20000);
    expect(anims.length).toBe(before);
    hidden = false;
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(host.querySelector(".home-cmp")?.classList.contains("live-paused")).toBe(false);
    await tick(5000);
    expect(anims.length).toBeGreaterThan(before);
  });
});

describe("placeFigure and its free area", () => {
  it("stands it only where it covers no hand and no lying card, inside the felt, and walks only off the hands", () => {
    const a = area();
    let stands = 0;
    for (let y = 0; y < FELT.h; y += 3) for (let x = 0; x < FELT.w; x += 3) {
      const p = { x, y }, b = boxAt(a, p);
      if (walksAt(a, p)) {
        expect(meet(b, HAND) || meet(b, TOP)).toBe(false);
        expect(b.x0 >= 0 && b.y0 >= 0 && b.x1 <= FELT.w && b.y1 <= FELT.h).toBe(true);
      }
      if (standsAt(a, p)) { stands++; expect(meet(b, LYING)).toBe(false); }
    }
    expect(stands).toBeGreaterThan(50);
  });

  it("routes round what is in the way, and to the nearest place it can reach when the tap is out of reach", () => {
    // a wall down the felt's middle with a gap at the top
    const wall: Ground = { off: [{ x0: 160, y0: 90, x1: 190, y1: 200 }], cards: [] };
    const a = freeArea(FELT.w, FELT.h, wall, 30)!;
    const from = nearest(a, { x: 40, y: 190 }), to = nearest(a, { x: 310, y: 190 });
    const pts = route(a, from, to);
    expect(pts[pts.length - 1]).toEqual(to);
    expect(Math.min(...pts.map((p) => p.y))).toBeLessThan(90);
    for (let i = 1; i < pts.length; i++) expect(clearLine(a, pts[i - 1], pts[i])).toBe(true);
    // walled off entirely, a tap on the far side brings it to the nearest place on its own side
    const shut = freeArea(FELT.w, FELT.h, { off: [{ x0: 160, y0: 0, x1: 190, y1: 200 }, { x0: 0, y0: 0, x1: 100, y1: 200 }], cards: [] }, 30)!;
    const end = route(shut, shut.rest, { x: 40, y: 150 }).pop()!;
    expect(standsAt(shut, end)).toBe(true);
    expect(end.x).toBeGreaterThan(190);
  });

  /** Every point of the walk `pts`, a twentieth of a px apart, is one it may walk at: an independent check on
   *  the cells each leg crosses. */
  const offGround = (a: Area, pts: Pt[]): Pt | null => {
    for (let i = 1; i < pts.length; i++) {
      const p = pts[i - 1], q = pts[i];
      const n = Math.max(1, Math.ceil(Math.hypot(q.x - p.x, q.y - p.y) * 20));
      for (let k = 0; k <= n; k++) {
        const x = p.x + ((q.x - p.x) * k) / n, y = p.y + ((q.y - p.y) * k) / n;
        if (!walksAt(a, { x, y })) return { x, y };
      }
    }
    return null;
  };

  it("never routes a leg through a cell it may not walk, a clipped corner included", () => {
    const a = area();
    // a leg that grazes the corner of the top hand's ground: every point of it is walkable, or the leg is refused
    expect(clearLine(a, { x: 62, y: 166 }, { x: 262, y: 78 })).toBe(offGround(a, [{ x: 62, y: 166 }, { x: 262, y: 78 }]) === null);
    expect(offGround(a, route(a, a.rest, { x: 177, y: 1 }))).toBeNull();
    // routes between many points over many felts
    let seed = 7;
    const rand = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    for (let f = 0; f < 12; f++) {
      const w = 260 + Math.round(rand() * 200), h = 120 + Math.round(rand() * 120);
      const off = Array.from({ length: 4 }, () => {
        const x = rand() * w, y = rand() * h;
        return { x0: x, y0: y, x1: x + 20 + rand() * 60, y1: y + 10 + rand() * 40 };
      });
      const b = freeArea(w, h, { off, cards: [] }, 30 + Math.round(rand() * 14));
      if (!b) continue;
      for (let k = 0; k < 30; k++) {
        const from = nearest(b, { x: rand() * w, y: rand() * h });
        const pts = route(b, from, { x: rand() * w, y: rand() * h });
        expect(offGround(b, pts)).toBeNull();
      }
    }
  });

  it("on a small phone's felt takes a size that can cross, before a larger one kept to one side", () => {
    // the way across the middle is 45px high: the natural 40 does not pass, a smaller figure does
    const a = placeFigure(333, 120, { off: [{ x0: 150, y0: 45, x1: 183, y1: 120 }], cards: [] })!;
    expect(a.size).toBeLessThan(40);
    expect(nearest(a, { x: 313, y: 60 }).x).toBeGreaterThan(200);
    expect(nearest(a, { x: 20, y: 60 }).x).toBeLessThan(133);
    // no size crosses: the largest on the side there is, and a felt too low for four fifths of it still has one
    expect(placeFigure(333, 120, { off: [{ x0: 150, y0: 0, x1: 183, y1: 120 }], cards: [] })!.size).toBe(40);
    expect(placeFigure(333, 46, { off: [], cards: [] })?.size).toBe(30);
  });

  it("is its natural size where that has ground, smaller where it has none, and shows none where nothing fits", () => {
    expect(placeFigure(FELT.w, FELT.h, GROUND)!.size).toBe(42);
    // a felt only a little taller than the figure: a smaller one
    const low = placeFigure(FELT.w, 52, { off: [], cards: [] });
    expect(low && low.size).toBeLessThan(42);
    expect(placeFigure(FELT.w, FELT.h, { off: [{ x0: 0, y0: 20, x1: FELT.w, y1: FELT.h }], cards: [] })).toBeNull();
  });
});
