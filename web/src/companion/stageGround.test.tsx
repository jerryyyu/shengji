// The Collection's close-up walks as the table does: it turns, its eyes shut
// for a moment, and then goes, with its trail as much later; its shadow
// stays on the ground under every step, jump and moment; and the Tractor's
// wheels keep the angle they stopped at.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../ws", () => ({ conn: { send: () => {}, reconnect: () => {} } }));

import { Stage } from "../components/CharacterPage";
import { BIG, TURN_BLINK_MS, TURN_FIRST_MS } from "./beats";
import type { Piece } from "./flair";
import { FlairLayer } from "./flairLayer";
import { DRAWINGS } from "./kinds";
import type { DrawnKind } from "./kinds";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const FELT = { w: 343, h: 160 }, PX = 100;
interface Rec { box: string; frames: Keyframe[]; ms: number; delay: number; at: number }
const proto = Element.prototype as unknown as { animate?: unknown };
const real = { animate: proto.animate, ctx: HTMLCanvasElement.prototype.getContext };
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let anims: Rec[];
let trail: number[];
beforeEach(() => {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  vi.useFakeTimers();
  anims = [];
  trail = [];
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    if (this.classList.contains("char-stage")) return new DOMRect(0, 0, FELT.w, FELT.h);
    return this.matches(".char-walk, .char-box") ? new DOMRect((FELT.w - PX) / 2, FELT.h - 12 - PX, PX, PX) : new DOMRect(0, 0, 0, 0);
  });
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(FELT.w);
  vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(FELT.h);
  proto.animate = function (this: Element, frames: Keyframe[], o: KeyframeAnimationOptions) {
    const rec: Rec = { box: (this.getAttribute("class") ?? "").split(" ")[0], frames, ms: Number(o.duration), delay: Number(o.delay ?? 0), at: Date.now() };
    anims.push(rec);
    let timer = 0;
    const finished = new Promise<void>((r) => { timer = window.setTimeout(r, rec.delay + rec.ms * Number(o.iterations ?? 1)); });
    return { finished, cancel: () => window.clearTimeout(timer) };
  };
  HTMLCanvasElement.prototype.getContext = (() => null) as unknown as typeof real.ctx;
  vi.spyOn(FlairLayer.prototype, "spawn").mockImplementation((_o: string, _y: boolean, tag: string, pieces: readonly Piece[]) => { if (tag === "trail") trail.push(Date.now()); return pieces.length; });
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  proto.animate = real.animate;
  HTMLCanvasElement.prototype.getContext = real.ctx;
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const tick = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
const draw = (kind: DrawnKind) => act(async () => { root.render(<Stage kind={kind} colour={"" as never} size={PX} label={kind} moves />); });
const walkTo = (x: number) => act(async () => { host.querySelector(".char-stage")!.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: x, clientY: 40 })); });
const chip = (n: number) => act(async () => { host.querySelectorAll<HTMLButtonElement>(".char-move")[n].click(); });
const of = (box: string, from = 0) => anims.slice(from).filter((a) => a.box === box);
const svg = () => host.querySelector<SVGSVGElement>(".char-stage svg.cmp")!;

describe("the close-up's walk", () => {
  it("turns and then goes when it sets off the other way, its trail as much later; the same way it only goes", async () => {
    await draw("lamb");
    await tick(300);
    let from = anims.length;
    await walkTo(80);
    expect(of("char-face", from).filter((a) => a.ms === TURN_FIRST_MS)).toHaveLength(1);
    expect(svg().classList.contains("cmp-blink")).toBe(true);
    const walk = of("char-walk", from)[0], gait = of("char-face", from).at(-1)!, t0 = Date.now();
    expect([walk.delay, gait.delay]).toEqual([TURN_FIRST_MS, TURN_FIRST_MS]);
    await tick(TURN_BLINK_MS + 1);
    expect(svg().classList.contains("cmp-blink")).toBe(false);
    await tick(walk.delay + walk.ms);
    const step = walk.ms / trail.length;
    expect(trail.length).toBeGreaterThan(0);
    for (const [k, t] of trail.entries()) expect(Math.abs(t - t0 - TURN_FIRST_MS - (k + 1) * step)).toBeLessThanOrEqual(2);
    // on the same way: no turn, no wait
    from = anims.length;
    await walkTo(60);
    expect(of("char-walk", from)[0].delay).toBe(0);
    expect(of("char-face", from)).toHaveLength(1);
  });

  it.each(Object.keys(DRAWINGS) as DrawnKind[])("the %s's shadow is on the ground, outside the boxes that turn and lift it, and shrinks as it rises", async (kind) => {
    await draw(kind);
    await tick(300);
    const shade = host.querySelector(".char-stage .tc-shade")!;
    expect(shade.parentElement!.classList.contains("char-walk")).toBe(true);
    expect(shade.closest(".char-face, .char-box")).toBeNull();
    expect(svg().querySelector(".cmp-shadow")).toBeNull();
    await walkTo(80);
    const ground = of("tc-shade-box")[0];
    const least = Math.min(...ground.frames.map((k) => Number(/scale\(([\d.]+)/.exec(String(k.transform))![1])));
    expect(least).toBeLessThan(1);
    expect(ground.frames.every((k) => /^scale\([\d.]+\)$/.test(String(k.transform)))).toBe(true);
    const gait = of("char-face").at(-1)!;
    expect([ground.ms, ground.delay]).toEqual([gait.ms, gait.delay]);
  });

  it("a hop and a cheer the drawing makes play the shadow's own keyframes under it; Big play's box and its shadow's go together; the special keeps its drawing's shadow", async () => {
    await draw("bun");
    await tick(300);
    const under = () => host.querySelector<HTMLElement>(".char-stage .tc-shade")!;
    await chip(0);
    expect(under().querySelector("svg")!.getAttribute("class")).toBe("cmp-char cmp-hop");
    await tick(700);
    const from = anims.length;
    await chip(2);
    expect(of("char-box", from)[0].ms).toBe(BIG.ms);
    expect(of("tc-shade-box", from)[0].ms).toBe(BIG.ms);
    await tick(1800);
    await chip(3);
    expect(under().style.visibility).toBe("hidden");
    expect(svg().querySelector(".cmp-shadow")).not.toBeNull();
  });

  it("the Tractor's wheels roll with it and stay as they stopped", async () => {
    await draw("tractor");
    await tick(300);
    await walkTo(80);
    const box = host.querySelector<HTMLElement>(".char-stage .char-box")!;
    const at = box.style.getPropertyValue("--wheel-b");
    expect(parseFloat(at)).toBeGreaterThan(0);
    for (const w of of("cmp-wheel")) expect(w.frames.at(-1)!.transform).toBe("rotate(0rad)");
    await tick(1700);
    await chip(1);
    expect(box.isConnected && box.style.getPropertyValue("--wheel-b")).toBe(at);
  });
});
