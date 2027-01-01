// Moon Rooftop: its colours keep the cards, the names and the winning ring
// readable, dark and lit, and its two pieces light and leave it as they should.
import { act, createRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import art from "./art/moon";
import { NIGHT } from "./art/moon/palette";
import { ridgeAt } from "./art/moon/scene";
import { KOI, MARKET, MOON, NEWYEAR, WINTER } from "./art/palettes";
import { WINDOWS } from "./slots";
import type { Box } from "./types";

type Rgb = readonly number[];
const hex = (h: string): Rgb => [1, 3, 5].map((n) => parseInt(h.slice(n, n + 2), 16));
const linear = (v: number, knee: number) => (v / 255 <= knee ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4);
const light = (c: Rgb) => [0.2126, 0.7152, 0.0722].reduce((sum, k, n) => sum + k * linear(c[n], 0.03928), 0);
const contrast = (a: Rgb, b: Rgb) => { const [hi, lo] = [light(a), light(b)].sort((p, q) => q - p); return (hi + 0.05) / (lo + 0.05); };
const over = (top: Rgb, alpha: number, under: Rgb): Rgb => top.map((v, n) => alpha * v + (1 - alpha) * under[n]);
/** How far apart two colours look (CIE76). */
function apart(a: Rgb, b: Rgb): number {
  const lab = (c: Rgb) => {
    const [r, g, u] = c.map((v) => linear(v, 0.04045));
    const f = (t: number) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
    const [x, y, z] = [(0.4124 * r + 0.3576 * g + 0.1805 * u) / 0.95047, 0.2126 * r + 0.7152 * g + 0.0722 * u, (0.0193 * r + 0.1192 * g + 0.9505 * u) / 1.08883].map(f);
    return [116 * y - 16, 500 * (x - y), 200 * (y - z)];
  };
  const [p, q] = [lab(a), lab(b)];
  return Math.hypot(...p.map((v, n) => v - q[n]));
}
const [FACE, TEXT, GOLD, RED, US, THEM] = ["#f7f6ee", "#e9ecf2", "#f2c14e", "#cf2f44", "#5b9dff", "#ff9d4d"].map(hex);
const [MAT] = MOON.mat.map(hex);
/** What the moon's picture is drawn in, from its brightest to its seas; the cloud over it, and how thick that is where it is thinnest. */
const DISC = ["#fbf3e0", "#f7eed9", "#efe0bd", "#d9bb86", "#ab9a82"].map(hex);
const VEIL = hex("#5a3a22");
const VEILED = 0.72;
/** The Teahouse's plum. */
const TEAHOUSE = "#6b2c58";
/** The ring of a winning play on the lit moon (`moon.css`). */
const DEEP = hex("#dc9d22");

describe("its colours", () => {
  it("cards, the winning ring, names and team colours stand out on the sky", () => {
    const pill = over(MOON.ink.split(",").map(Number), MOON.pillAlpha ?? 1, MAT);
    expect(contrast(FACE, MAT)).toBeGreaterThan(4.2);
    expect(contrast(GOLD, MAT)).toBeGreaterThan(2.7);
    expect(contrast(TEXT, pill)).toBeGreaterThan(4.5);
    expect(contrast(hex(MOON.textDim ?? ""), MAT)).toBeGreaterThan(4.5);
    for (const team of [US, THEM]) expect(contrast(team, pill)).toBeGreaterThan(3);
    for (const c of [US, RED, GOLD]) expect(apart(MAT, c)).toBeGreaterThan(20);
  });

  it("so do they on the moon behind its cloud, on the cloud and on the roof", () => {
    const under = [...DISC.map((c) => over(VEIL, VEILED, c)), over(hex(NIGHT.cloud), 0.5, over(VEIL, VEILED, DISC[2])), over(hex(NIGHT.cloud), 0.5, MAT), hex(NIGHT.slope), hex(NIGHT.foot)];
    for (const c of under) {
      expect(contrast(FACE, c)).toBeGreaterThan(4);
      expect(contrast(GOLD, c)).toBeGreaterThan(2.7);
    }
  });

  it("on the lit moon the ring of a winning play is told from the card, better than the table's own gold, and from every tone of the moon", () => {
    expect(contrast(DEEP, FACE)).toBeGreaterThan(2);
    expect(contrast(DEEP, FACE)).toBeGreaterThan(contrast(GOLD, FACE));
    expect(contrast(DEEP, DISC[2])).toBeGreaterThan(1.7);
    for (const c of DISC) expect(apart(DEEP, c)).toBeGreaterThan(30);
  });

  it("is no other board's mat", () => {
    for (const mat of [...[WINTER, NEWYEAR, MARKET, KOI].map((b) => b.mat[0]), TEAHOUSE]) expect(apart(MAT, hex(mat))).toBeGreaterThan(25);
  });
});

it("what stands on the roof has its feet on the ridge", () => {
  for (const [x, y] of [WINDOWS["window-bl"], WINDOWS["window-br"]]) expect(Math.abs(y + 22 - ridgeAt(x))).toBeLessThanOrEqual(0.5);
});

describe("its pieces", () => {
  const FELT: Box = [0, 0, 844, 390];
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  let handle: BoardHandle;
  const real = Object.getOwnPropertyDescriptor(Element.prototype, "animate");
  beforeEach(() => {
    vi.useFakeTimers();
    Element.prototype.animate = () => ({ cancel: () => {}, playState: "finished" }) as unknown as Animation;
    host = document.body.appendChild(document.createElement("div"));
    root = createRoot(host);
    const ref = createRef<BoardHandle>();
    act(() => root.render(<div className="board-host"><BoardArt art={art} u={1} handle={ref} boxOf={(el) => (el ? FELT : [0, 0, 0, 0])} /></div>));
    handle = ref.current!;
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    if (real) Object.defineProperty(Element.prototype, "animate", real);
    else Reflect.deleteProperty(Element.prototype, "animate");
  });
  /** How bright the light in each small thing, the blossom and the roof is. */
  const lights = () => [
    ...[...host.querySelectorAll("[data-fixture] .board-hop > .board-part > .board-part")],
    host.querySelector('.board-slot[data-slot="E"] .board-press > .board-part > .board-part')!,
    host.querySelector('.board-centre > .board-part:nth-child(5)')!,
  ].map((e) => (e instanceof HTMLElement ? e.style.opacity || "1" : "none"));
  const after = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
  const DARK = Array.from({ length: 6 }, () => "0");
  const LIT = Array.from({ length: 6 }, () => "1");

  it("the rabbit lights all of it, which stays so whatever the game does, until it is tapped again", () => {
    expect(lights()).toEqual(DARK);
    expect(handle.tap("R")).toBe(true);
    after(20_000);
    expect(lights()).toEqual(LIT);
    for (const cue of ["won", "trick20", "deal"] as const) { handle.cue(cue); after(20_000); }
    expect(handle.tap("E")).toBe(true);
    after(20_000);
    expect(lights()).toEqual(LIT);
    expect(handle.tap("R")).toBe(true);
    after(20_000);
    expect(lights()).toEqual(DARK);
  });

  it("the table is told whether the moon is lit, for the ring on it", () => {
    const told = () => host.querySelector(".board-host")!.getAttribute("data-moon");
    expect(told()).toBe("cloudy");
    handle.tap("R");
    after(20_000);
    expect(told()).toBe("lit");
    handle.tap("R");
    after(20_000);
    expect(told()).toBe("cloudy");
  });

  it("a gust under way as it lights, or goes dark, leaves nothing out", () => {
    for (const end of [LIT, DARK]) {
      handle.tap("E");
      after(300);
      expect(handle.tap("R")).toBe(true);
      after(20_000);
      expect(lights()).toEqual(end);
    }
  });

  it("a page hidden mid-act is left as the act ends", () => {
    handle.tap("R");
    after(1000);
    const hidden = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    hidden.mockRestore();
    expect(lights()).toEqual(LIT);
  });

  it("no floret shows between gusts", () => {
    const florets = () => [...host.querySelectorAll<HTMLElement>('.board-slot[data-slot="E"] .board-press > .board-part')].slice(1).map((e) => e.style.opacity);
    expect(new Set(florets())).toEqual(new Set(["0"]));
    handle.tap("E");
    after(20_000);
    expect(new Set(florets())).toEqual(new Set(["0"]));
  });

  it("under Reduce Motion the light changes at once", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
    handle.tap("R");
    after(1);
    expect(lights()).toEqual(LIT);
  });
});
