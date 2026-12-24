// The companions' character (every companion's gait, habit and way in) and
// a store character's material (its pieces, where they may go, and the
// layer that paints and counts them).
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ARRIVES, GAITS, GOLD, LUNGERS, MATERIALS, PLAIN_GAIT, QUIRKS, accentPieces, burstPieces, cuePieces, droopPiece, entrancePieces, gaitFrames, markInkOf, materialOf,
  restPieces, showerPieces, trailPieces, walkAt } from "./flair";
import type { Piece, Stance } from "./flair";
import { CAPS, DEAL_TAGS, FlairLayer, MINIMAL_SHAPES, RECOVER_WINDOWS, SLOW_HALF, SLOW_MINIMAL, TIER_WINDOW, TierSampler, stateAt } from "./flairLayer";
import { COMPANION_KINDS, COMPANION_PRODUCTS, COMPANIONS, FREE_KINDS } from "./look";

const stance = (over: Partial<Stance> = {}): Stance => ({ x: 300, y: 200, px: 44, dir: 1, colour: "", gold: false, ...over });
const paid = COMPANION_KINDS.filter((k) => COMPANION_PRODUCTS[k]);
/** A stream of numbers that is the same every run. */
const seeded = (seed = 7) => { let s = seed; return () => { s = (s * 1664525 + 1013904223) % 4294967296; return s / 4294967296; }; };

describe("every companion's character", () => {
  it("each companion has a gait, a habit and a way in of its own", () => {
    for (const k of COMPANION_KINDS) {
      expect(GAITS[k].steps.length, k).toBeGreaterThanOrEqual(3);
      expect(QUIRKS[k].frames.length, k).toBeGreaterThanOrEqual(4);
      expect(ARRIVES[k].length, k).toBeGreaterThanOrEqual(1);
    }
    expect(new Set(COMPANION_KINDS.map((k) => JSON.stringify(GAITS[k].steps))).size).toBe(COMPANION_KINDS.length);
    expect(new Set(COMPANION_KINDS.map((k) => JSON.stringify(QUIRKS[k].frames))).size).toBe(COMPANION_KINDS.length);
  });

  it("a gait, a habit and a way in set only a transform (a way in its opacity too), and each starts and ends on the ground at its own size", () => {
    const keys = (frames: readonly Keyframe[]) => [...new Set(frames.flatMap((f) => Object.keys(f)))].filter((p) => p !== "offset").sort();
    for (const k of COMPANION_KINDS) {
      expect(keys(gaitFrames(GAITS[k], 1)), k).toEqual(["transform"]);
      expect(keys(QUIRKS[k].frames), k).toEqual(["transform"]);
      expect(String(QUIRKS[k].frames[0].transform)).toBe("translateY(0%) rotate(0deg) scale(1, 1)");
      expect(String(QUIRKS[k].frames[QUIRKS[k].frames.length - 1].transform)).toBe("translateY(0%) rotate(0deg) scale(1, 1)");
      for (const a of ARRIVES[k]) {
        expect(keys(a.frames), a.name).toEqual(["opacity", "transform"]);
        expect(a.frames[0].opacity, a.name).toBe(0);
        expect(String(a.frames[a.frames.length - 1].transform), a.name).toBe("translateY(0%) rotate(0deg) scale(1, 1)");
      }
      const steps = GAITS[k].steps;
      expect(steps[0][0], k).toBe(0);
      expect(steps[steps.length - 1][0], k).toBe(0);
    }
  });

  it("a gait faces the way it walks, and the pace is the walk's: a step is a whole share of 520 ms or twice it", () => {
    expect(String(gaitFrames(PLAIN_GAIT, -1)[1].transform)).toBe("scaleX(-1) translateY(-12%) rotate(0deg) scale(1, 1)");
    for (const k of COMPANION_KINDS) expect([260, 520, 1040], k).toContain(GAITS[k].step);
  });
});

describe("a store character's material", () => {
  it("every store character has one, with a trail, a cue, a mark and an accent, a tint for each of its colours; a free companion has none", () => {
    expect(paid.length).toBeGreaterThan(0);
    for (const k of paid) {
      const m = materialOf(k)!;
      expect(m, k).not.toBeNull();
      for (const colour of COMPANIONS[k]) expect(m.tints[colour], `${k}/${colour}`).toHaveLength(2);
      expect(m.accent.times.length, k).toBeGreaterThan(0);
      expect(cuePieces(m, stance()).length, k).toBeGreaterThan(0);
    }
    for (const k of FREE_KINDS) expect(materialOf(k), k).toBeNull();
    expect(Object.keys(MATERIALS).sort()).toEqual([...paid].sort());
    for (const k of LUNGERS) expect(paid).toContain(k);
  });

  it("a mark is drawn in its colourway's ink, and in the material's own for a colour not listed", () => {
    const MARKS = new Set(["blossom", "ripple", "fan", "mane", "moon", "foxfire", "pearl", "ink"]);
    const marksOf = (k: string, colour: string) => {
      const m = materialOf(k)!, s = stance({ colour });
      return [...cuePieces(m, s), ...burstPieces(m, s, 7, 0, seeded()), ...showerPieces(m, s, 4, seeded()), ...entrancePieces(m, s, 8, seeded())]
        .filter((p) => MARKS.has(p.shape));
    };
    for (const k of paid) {
      const m = materialOf(k)!;
      for (const colour of COMPANIONS[k]) {
        const ink = m.markInks?.[colour];
        expect(ink, `${k}/${colour}`).toMatch(/^#[0-9a-f]{6}$/);
        const pieces = marksOf(k, colour);
        expect(pieces.length, `${k}/${colour}`).toBeGreaterThan(0);
        for (const p of pieces) expect([p.c1, p.c2], `${k}/${colour}/${p.shape}`).toEqual([ink, ink]);
      }
      for (const p of marksOf(k, "unknown")) expect([p.c1, p.c2], k).toEqual([m.markInk, m.markInk]);
    }
    expect(markInkOf(materialOf("panda")!, "classic")).not.toBe("#0c1712");
    expect(markInkOf(materialOf("lamb")!, "jade")).not.toBe(materialOf("lamb")!.markInk);
  });

  it("the Ink Panda's leaves and the Ink Lamb's petals are a pale piece with a dark edge", () => {
    expect(materialOf("panda")!.tints.ink).toEqual(["#d6ddd5", "#4d5c52"]);
    expect(materialOf("lamb")!.tints.ink).toEqual(["#f4f2ec", "#5b6168"]);
  });

  it("no two store characters share a mark or a cue", () => {
    const marks = paid.map((k) => materialOf(k)!.mark), cues = paid.map((k) => cuePieces(materialOf(k)!, stance()).map((p) => p.shape).join());
    expect(new Set(marks).size).toBe(paid.length);
    expect(new Set(cues).size).toBe(paid.length);
  });

  it("the Lucky Cat's pieces are playing cards that cycle the four suits, and its mark a fanned hand; the Dancing Lion's are embroidered balls, and its mark its mane", () => {
    const cat = materialOf("cat")!, lion = materialOf("lion")!, s = stance({ colour: "white" });
    expect([cat.shape, cat.mark, lion.shape, lion.mark]).toEqual(["card", "fan", "ball", "mane"]);
    expect(burstPieces(cat, s, 7, 0, seeded()).filter((p) => p.shape === "card").map((p) => p.face! % 4)).toEqual([0, 1, 3, 0, 2, 3, 1]);
    // a trail's suits carry on from hop to hop
    expect([0, 3].flatMap((first) => trailPieces(cat, s, { x: 1, y: 0 }, 3, first, seeded()).map((p) => p.face))).toEqual([0, 1, 2, 3, 4, 5]);
    expect(restPieces(cat, s).map((p) => p.face)).toEqual([0, 1, 2]);
    // the hand opens from a closed deck and is gone at its end; it never turns
    const [fan] = burstPieces(cat, s, 7, 0, seeded()).filter((p) => p.shape === "fan");
    expect(fan.keys[0].sx).toBeLessThan(0.2);
    expect(Math.max(...fan.keys.map((k) => k.sx))).toBeGreaterThan(1.25);
    // its top card (drawn to 0.69 of its half-width over its middle) stays within 1.2 of the figure's height from its feet
    for (const k of fan.keys) expect(s.y - k.y + 0.69 * (fan.w / 2) * k.sy).toBeLessThanOrEqual(s.px * 1.2);
    expect(fan.keys[fan.keys.length - 1].o).toBe(0);
    expect(new Set(fan.keys.map((k) => k.r))).toEqual(new Set([0]));
    // the mane pulses twice on a big play, the second beat wider, and once on a small burst
    const beats = burstPieces(lion, s, 7, 0, seeded()).filter((p) => p.shape === "mane");
    expect(beats.map((p) => p.delay)).toEqual([0, 190]);
    expect(beats[1].keys[2].sx).toBeGreaterThan(beats[0].keys[2].sx);
    expect(burstPieces(lion, s, 3, 0, seeded()).filter((p) => p.shape === "mane")).toHaveLength(1);
  });

  it.each([1, -1] as const)("facing %i, the Lucky Cat's idle cue is one card flicked up off its raised paw, turning over once, then a glint", (dir) => {
    const s = stance({ dir, colour: "white" }), [card, glint] = cuePieces(materialOf("cat")!, s);
    expect([card.shape, glint.shape, card.depth]).toEqual(["card", "spark", "front"]);
    // from the paw's side of the figure, upward, never over its face
    for (const key of card.keys) expect((key.x - s.x) * dir).toBeGreaterThan(s.px * 0.3);
    expect(card.keys[card.keys.length - 1].y).toBeLessThan(card.keys[0].y - s.px * 0.3);
    // edge on in the middle of its rise, whole at both ends of the turn
    expect(Math.min(...card.keys.map((k) => k.sx))).toBeLessThan(0.1);
    expect(card.keys.filter((k) => k.sx === 1).length).toBeGreaterThanOrEqual(2);
    expect(glint.delay).toBeGreaterThan(card.ms * 0.5);
  });

  it.each([[1, 0], [-1, 0], [0, 1], [0, -1], [0.6, 0.8], [-0.6, -0.8]])(
    "walking along (%f, %f) every trail piece starts and stays behind the figure's middle along the way it walks, on the layer under the figures", (ux, uy) => {
      for (const k of paid) for (let serial = 0; serial < 12; serial++) {
        const s = stance({ dir: ux < 0 ? -1 : 1 });
        const pieces = trailPieces(materialOf(k)!, s, { x: ux, y: uy }, 3, serial * 3, seeded(serial + 1));
        expect(pieces).toHaveLength(3);
        for (const p of pieces) {
          expect(p.depth).toBe("back");
          // every state of it is behind the figure's middle along the way it walks
          for (const key of p.keys) {
            const along = (key.x - s.x) * ux + (key.y - (s.y - s.px / 2)) * uy;
            expect(along, `${k} ${serial} t=${key.t}`).toBeLessThan(0);
          }
          // and it lands on the felt well behind its feet
          const land = p.keys[p.keys.length - 1];
          expect((land.x - s.x) * ux + (land.y - s.y) * uy).toBeLessThan(-s.px * 0.55);
        }
        // one at a time
        expect(new Set(pieces.map((p) => p.delay)).size).toBe(pieces.length);
      }
    });

  it("from the level its team stops growing at, every third trail piece is gold", () => {
    const m = materialOf("lamb")!;
    const tints = (gold: boolean) => [0, 1, 2, 3].flatMap((n) => trailPieces(m, stance({ gold, colour: "newyear" }), { x: 1, y: 0 }, 3, n * 3, seeded()).map((p) => p.c1));
    expect(tints(false)).not.toContain(GOLD[0]);
    expect(tints(true).filter((c) => c === GOLD[0])).toHaveLength(4);
  });

  it("a burst starts on a ring outside the figure, in two lobes clear of its jump, one piece at a time", () => {
    for (const k of paid) {
      const s = stance(), m = materialOf(k)!;
      const pieces = burstPieces(m, s, 7, 300, seeded()).filter((p) => p.shape === m.shape);
      expect(pieces).toHaveLength(7);
      for (const p of pieces) {
        const dx = p.keys[0].x - s.x, dy = p.keys[0].y - (s.y - s.px * 0.5);
        expect(Math.hypot(dx, dy), k).toBeGreaterThanOrEqual(s.px * 0.59);
        // not over its head, where it jumps
        expect(Math.abs(dx), k).toBeGreaterThan(s.px * 0.2);
        expect(p.keys[1].y).toBeLessThan(p.keys[0].y);
      }
      expect(new Set(pieces.map((p) => p.delay)).size).toBe(7);
      expect(pieces.filter((p) => p.keys[0].x > s.x)).toHaveLength(4);
    }
  });

  it("a shower falls either side of the figure, never onto it", () => {
    for (const k of paid) {
      const s = stance(), m = materialOf(k)!;
      for (const p of showerPieces(m, s, 6, seeded()).filter((q) => q.shape === m.shape)) {
        for (const key of p.keys) expect(Math.abs(key.x - s.x), k).toBeGreaterThanOrEqual(s.px * 0.7 - 0.01);
      }
    }
  });

  it.each([1, -1] as const)("facing %i, the special's accent fans away from the body, ahead of where it faces, further on by the lunge", (dir) => {
    for (const k of paid.filter((q) => !materialOf(q)!.accent.both)) {
      const s = stance({ dir }), m = materialOf(k)!;
      for (const reach of [0, 22]) for (const at of m.accent.times) {
        const pieces = accentPieces(m, s, reach, at, true, seeded());
        expect(pieces).toHaveLength(m.accent.n);
        for (const p of pieces) for (const key of p.keys) expect((key.x - s.x) * dir, k).toBeGreaterThan(s.px * 0.4 + reach);
        expect(pieces[0].delay).toBe(at);
      }
      expect(accentPieces(m, s, 0, 0, false).length).toBe(Math.ceil(m.accent.n / 2));
    }
  });

  it("two-sided special accents alternate sides and keep every piece clear of the body", () => {
    const twoSided = paid.filter((k) => materialOf(k)!.accent.both).sort();
    expect(twoSided).toEqual(["cat", "fox", "lion", "panda", "rabbit"]);
    for (const k of twoSided) for (const dir of [1, -1] as const) for (const own of [true, false]) {
      const s = stance({ dir }), m = materialOf(k)!;
      const sides = { ahead: 0, behind: 0 };
      for (const at of m.accent.times) {
        const pieces = accentPieces(m, s, 0, at, own, seeded());
        // the same count a beat as one-sided, so the layer's per-tier caps hold as they did
        expect(pieces, k).toHaveLength(own ? m.accent.n : Math.ceil(m.accent.n / 2));
        for (const p of pieces) {
          const side = Math.sign((p.keys[0].x - s.x) * dir);
          sides[side > 0 ? "ahead" : "behind"] += 1;
          // every key of a piece on its own side, away from the body
          for (const key of p.keys) expect((key.x - s.x) * dir * side, k).toBeGreaterThan(s.px * 0.4);
        }
      }
      expect(sides.ahead, `${k} ahead`).toBeGreaterThan(0);
      expect(sides.behind, `${k} behind`).toBeGreaterThan(0);
    }
  });

  it("an entrance's pieces stop outside the figure; the lost trick's one piece falls beside it; Reduce Motion's lie at its feet", () => {
    const s = stance(), lamb = materialOf("lamb")!;
    const spiral = entrancePieces(lamb, s, 8, seeded()).filter((p) => p.shape === "petal");
    expect(spiral).toHaveLength(7);
    for (const p of spiral) {
      const end = p.keys[p.keys.length - 1];
      expect(Math.hypot(end.x - s.x, (end.y - (s.y - s.px * 0.5)) / 0.8)).toBeGreaterThanOrEqual(s.px * 0.6);
    }
    for (const k of paid) {
      expect(entrancePieces(materialOf(k)!, s, 8, seeded()).length, k).toBeLessThanOrEqual(9);
      expect(entrancePieces(materialOf(k)!, s, 4, seeded()).length, k).toBeLessThanOrEqual(4);
      const fall = droopPiece(materialOf(k)!, s);
      expect(fall).toHaveLength(1);
      expect(Math.abs(fall[0].keys[0].x - s.x)).toBeGreaterThanOrEqual(s.px * 0.5);
      const rest = restPieces(materialOf(k)!, s);
      expect(rest).toHaveLength(3);
      for (const p of rest) { expect(p.keys).toHaveLength(1); expect(p.depth).toBe("back"); }
    }
  });

  it("a walk's place at any share of its time is worked out, not read: it starts, ends and turns its corner where the walk does", () => {
    const a = { x: 10, y: 10 }, b = { x: 110, y: 60 }, v = { x: 110, y: 10 };
    expect(walkAt(a, b, 0).x).toBeCloseTo(10, 3);
    expect(walkAt(a, b, 1).x).toBeCloseTo(110, 3);
    expect(walkAt(a, b, 0.5).x).toBeCloseTo(60, 1);
    expect(walkAt(a, b, 0.25).x).toBeLessThan(35);
    const mid = walkAt(a, b, 0.5, v, 2 / 3);
    expect(mid.y).toBeCloseTo(10, 3);
    expect(mid.x).toBeCloseTo(85, 0);
  });
});

describe("the layer that paints the pieces", () => {
  let now = 0;
  let frames: ((t: number) => void)[] = [];
  let hidden = false;
  let reduced = false;
  const realMatch = window.matchMedia;
  const ctx = () => ({ setTransform: vi.fn(), clearRect: vi.fn(), beginPath: vi.fn(), moveTo: vi.fn(), lineTo: vi.fn(), quadraticCurveTo: vi.fn(), bezierCurveTo: vi.fn(), closePath: vi.fn(),
    fill: vi.fn(), stroke: vi.fn(), arc: vi.fn(), globalAlpha: 1, fillStyle: "", strokeStyle: "", lineWidth: 1 });
  const canvas = () => { const c = ctx(); return { el: { width: 0, height: 0, style: {} as Record<string, string>, getContext: () => c } as unknown as HTMLCanvasElement, c }; };
  const make = (sampler = new TierSampler()) => {
    const back = canvas(), front = canvas();
    const layer = new FlairLayer(back.el, front.el, sampler, () => now, (fn) => { frames.push(fn); return frames.length; }, () => { frames = []; });
    layer.resize(600, 300);
    return { layer, back, front };
  };
  /** Run the loop to `to` ms, a frame every 16. */
  const run = (to: number) => { while (now < to) { now += 16; const due = frames; frames = []; for (const fn of due) fn(now); } };
  const piece = (over: Partial<Piece> = {}): Piece => ({ shape: "petal", depth: "back", w: 11, h: 8, c1: "#f00", c2: "#a00", ms: 1000, delay: 0,
    keys: [{ t: 0, x: 0, y: 0, r: 0, sx: 1, sy: 1, o: 1 }, { t: 1, x: 10, y: 10, r: 90, sx: 1, sy: 1, o: 0 }], ...over });
  const many = (n: number, over: Partial<Piece> = {}) => Array.from({ length: n }, () => piece(over));
  beforeEach(() => {
    now = 1000; frames = []; hidden = false; reduced = false;
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => (hidden ? "hidden" : "visible"));
    window.matchMedia = ((q: string) => ({ matches: reduced && q.includes("reduce"), addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  });
  afterEach(() => { vi.restoreAllMocks(); window.matchMedia = realMatch; });

  it("clears only a canvas that has something on it: a trail on the back canvas leaves the empty front one alone", () => {
    const { layer, back, front } = make();
    back.c.clearRect.mockClear(); front.c.clearRect.mockClear();
    layer.spawn("0", true, "trail", many(3));
    run(now + 400);
    expect(back.c.clearRect.mock.calls.length).toBeGreaterThan(10);
    expect(front.c.clearRect).not.toHaveBeenCalled();
    // once its last piece has ended the back canvas is cleared once more, then left alone too
    run(now + 1200);
    const cleared = back.c.clearRect.mock.calls.length;
    layer.clear();
    expect(back.c.clearRect.mock.calls.length).toBe(cleared);
    expect(front.c.clearRect).not.toHaveBeenCalled();
  });

  it("never holds more than its caps: 18 of a trail for your own figure, 9 for another's, 64 on the felt; the rest are dropped, not queued", () => {
    const { layer } = make();
    expect(layer.spawn("0", true, "trail", many(40))).toBe(18);
    expect(layer.spawn("1", false, "trail", many(40))).toBe(9);
    expect(layer.spawn("0", true, "burst", many(40))).toBe(11);
    expect(layer.spawn("1", false, "burst", many(40))).toBe(5);
    expect(layer.spawn("0", true, "shower", many(40))).toBe(9);
    expect(layer.spawn("0", true, "cue", many(40))).toBe(2);
    expect(layer.spawn("0", true, "entrance", many(40))).toBe(9);
    for (const seat of ["2", "3"]) for (const tag of ["trail", "burst", "shower", "entrance", "cue"] as const) layer.spawn(seat, false, tag, many(40));
    expect(layer.alive()).toBeLessThanOrEqual(CAPS.full.felt);
    expect(layer.alive()).toBe(64);
    expect(layer.spawn("3", false, "cue", many(2))).toBe(0);
    expect(layer.dropped).toBeGreaterThan(0);
    // a piece that has ended makes room
    run(now + 1100);
    expect(layer.alive()).toBe(0);
    expect(layer.spawn("0", true, "trail", many(3))).toBe(3);
  });

  it("while the hand is dealt starts only a trail and the idle cue; on a hidden page or under Reduce Motion nothing", () => {
    const { layer } = make();
    layer.dealing = true;
    expect(layer.spawn("0", true, "trail", many(3))).toBe(3);
    expect(layer.spawn("1", false, "cue", many(2))).toBe(2);
    for (const tag of ["burst", "shower", "entrance"] as const) expect(layer.spawn("0", true, tag, many(3)), tag).toBe(0);
    expect(frames).toHaveLength(1);
    layer.clear();
    layer.dealing = false;
    hidden = true;
    expect(layer.spawn("0", true, "burst", many(3))).toBe(0);
    hidden = false;
    reduced = true;
    expect(layer.spawn("0", true, "entrance", many(3))).toBe(0);
    expect(frames).toHaveLength(0);
    reduced = false;
    expect(layer.spawn("0", true, "trail", many(3))).toBe(3);
  });

  it("a deal starting takes the loud pieces in the air off and leaves a trail and a cue flying", () => {
    const { layer } = make();
    layer.spawn("0", true, "trail", many(3));
    layer.spawn("1", false, "cue", many(2));
    layer.spawn("0", true, "burst", many(4));
    layer.spawn("0", true, "shower", many(4));
    layer.clear(DEAL_TAGS);
    expect(layer.alive()).toBe(5);
    expect(layer.alive("0", "burst") + layer.alive("0", "shower")).toBe(0);
    expect(frames).toHaveLength(1);
    // with nothing left to fly the loop stops
    layer.clear(DEAL_TAGS);
    run(now + 1100);
    expect(layer.alive()).toBe(0);
    expect(frames).toHaveLength(0);
  });

  it("a page that goes hidden takes every piece off and stops the loop", () => {
    const { layer } = make();
    layer.spawn("0", true, "trail", many(5));
    expect(frames).toHaveLength(1);
    hidden = true;
    document.dispatchEvent(new Event("visibilitychange"));
    expect(layer.alive()).toBe(0);
    expect(frames).toHaveLength(0);
    layer.destroy();
  });

  it.each([30, 60, 90, 120])("paints at 30 fps on a %i Hz display and samples its real refresh rate", (hz) => {
    const { layer, back } = make();
    back.c.clearRect.mockClear();
    layer.spawn("0", true, "trail", many(1, { ms: 8000 }));
    const start = now;
    for (let i = 1; i <= hz * 7; i++) {
      now = start + i * 1000 / hz;
      frames.shift()!(now);
    }
    expect(back.c.clearRect).toHaveBeenCalledTimes(210);
    expect(layer.tier).toBe(hz === 30 ? "minimal" : "full");
    layer.destroy();
    expect(frames).toHaveLength(0);
  });

  it("clears on expiry between paint deadlines and paints a fresh burst immediately", () => {
    const { layer, back } = make();
    layer.spawn("0", true, "trail", many(1, { ms: 24 }));
    run(now + 16);
    back.c.clearRect.mockClear();
    run(now + 16);
    expect(back.c.clearRect).toHaveBeenCalledTimes(1);
    expect(frames).toHaveLength(0);
    back.c.fill.mockClear();
    layer.spawn("0", true, "trail", many(1));
    run(now + 16);
    expect(back.c.fill).toHaveBeenCalled();
    layer.destroy();
  });

  it("the loop runs only while a piece is alive: a table at rest asks for no frame", () => {
    const { layer, back } = make();
    expect(frames).toHaveLength(0);
    layer.spawn("0", true, "trail", many(2, { ms: 300 }));
    expect(frames).toHaveLength(1);
    run(now + 200);
    expect(frames).toHaveLength(1);
    expect(back.c.fill).toHaveBeenCalled();
    run(now + 200);
    expect(layer.alive()).toBe(0);
    expect(frames).toHaveLength(0);
  });

  it("a trail piece is painted on the canvas under the figures only; a burst piece on the one over them", () => {
    const { layer, back, front } = make();
    layer.spawn("0", true, "trail", many(1));
    run(now + 32);
    expect(back.c.fill).toHaveBeenCalled();
    expect(front.c.fill).not.toHaveBeenCalled();
    layer.spawn("0", true, "burst", many(1, { depth: "front" }));
    run(now + 32);
    expect(front.c.fill).toHaveBeenCalled();
  });

  it.each([
    ["osmanthus", "bezierCurveTo", 8, 3],
    ["maple", "quadraticCurveTo", 8, 2],
    ["cloud", "arc", 7, 2],
    ["moon", "arc", 2, 0],
    ["foxfire", "bezierCurveTo", 6, 0],
    ["pearl", "quadraticCurveTo", 6, 0],
  ] as const)("paints %s through the canvas layer with its own contour", (shape, path, segments, fills) => {
    const { layer, back } = make();
    const paints: string[] = [];
    back.c.fill.mockImplementation(() => { paints.push(back.c.fillStyle); });
    layer.spawn("0", true, "burst", [piece({ shape })]);
    run(now + 16);
    expect(back.c[path]).toHaveBeenCalledTimes(segments);
    expect(paints).toHaveLength(fills);
    if (fills) expect(new Set(paints)).toEqual(new Set(["#f00", "#a00"]));
    else {
      expect(back.c.stroke).toHaveBeenCalledOnce();
      expect(back.c.strokeStyle).toBe("#f00");
    }
    layer.destroy();
  });

  it("with cards in play the trail and the cue are fainter; a burst is not", () => {
    const { layer, back, front } = make();
    layer.quiet = true;
    const alphas = (c: ReturnType<typeof ctx>) => { const seen: number[] = []; Object.defineProperty(c, "globalAlpha", { set: (v: number) => { seen.push(v); }, get: () => 1 }); return seen; };
    const under = alphas(back.c), over = alphas(front.c);
    layer.spawn("0", true, "trail", many(1, { keys: [{ t: 0, x: 0, y: 0, r: 0, sx: 1, sy: 1, o: 1 }] }));
    layer.spawn("0", true, "burst", many(1, { depth: "front", keys: [{ t: 0, x: 0, y: 0, r: 0, sx: 1, sy: 1, o: 1 }] }));
    run(now + 16);
    expect(under.filter((v) => v !== 1)[0]).toBeCloseTo(0.55, 5);
    expect(over[0]).toBe(1);
  });

  it("under Reduce Motion a store character's still pieces are painted once, with no loop", () => {
    const { layer, back } = make();
    reduced = true;
    layer.rest("0", restPieces(materialOf("lamb")!, stance()));
    expect(frames).toHaveLength(0);
    expect(back.c.fill).toHaveBeenCalledTimes(6);
    layer.rest("0", null);
    expect(frames).toHaveLength(0);
  });

  it("a slow device steps the caps down: half at 2% of frames slow, the slowest tier at 5% or a display held to 30 a second", () => {
    const window = (slow: number, gap = 16.7) => Array.from({ length: TIER_WINDOW }, (_, i) => (i < Math.round(slow * TIER_WINDOW) ? gap * 2 : gap));
    const fed = (gaps: number[][]) => { const s = new TierSampler(); for (const w of gaps) for (const g of w) s.note(g); return s; };
    expect(fed([window(0.01)]).tier).toBe("full");
    expect(fed([window(SLOW_HALF)]).tier).toBe("half");
    expect(fed([window(SLOW_MINIMAL)]).tier).toBe("minimal");
    expect(fed([window(0, 33.4)]).tier).toBe("minimal");
    expect(fed([window(SLOW_HALF), window(0)]).tier).toBe("half");
    expect(fed([window(SLOW_MINIMAL), window(0)]).tier).toBe("minimal");
    // a display at 120 a second is weighed against its own interval
    expect(fed([window(0, 8.3)]).tier).toBe("full");
    const half = new TierSampler();
    half.tier = "half";
    const { layer } = make(half);
    expect(layer.spawn("0", true, "trail", many(40))).toBe(9);
    expect(layer.spawn("1", false, "burst", many(40))).toBe(2);
    const least = new TierSampler();
    least.tier = "minimal";
    const low = make(least).layer;
    expect(low.spawn("0", true, "trail", many(40))).toBe(1);
    expect(low.spawn("1", false, "trail", many(40))).toBe(0);
    expect(low.spawn("0", true, "shower", many(40))).toBe(0);
    expect(low.spawn("0", true, "burst", many(40, { shape: "blossom" }))).toBe(2);
    for (const tier of ["half", "minimal"] as const) for (const who of ["own", "other"] as const) for (const tag of ["trail", "cue", "burst", "shower", "entrance"] as const) {
      expect(CAPS[tier][who][tag]).toBeLessThanOrEqual(CAPS.full[who][tag]);
    }
  });

  it("steps back up one tier for every two clean windows in a row, and keeps weighing on the slowest tier", () => {
    const window = (slow: number, gap = 16.7) => Array.from({ length: TIER_WINDOW }, (_, i) => (i < Math.round(slow * TIER_WINDOW) ? gap * 2 : gap));
    const s = new TierSampler();
    const feed = (w: number[]) => { for (const g of w) s.note(g); return s.tier; };
    // Low Power Mode on, then off: back to full in four clean windows, half on the way
    expect(feed(window(0, 33.4))).toBe("minimal");
    for (let i = 1; i < RECOVER_WINDOWS; i++) expect(feed(window(0))).toBe("minimal");
    expect(feed(window(0))).toBe("half");
    for (let i = 1; i < RECOVER_WINDOWS; i++) expect(feed(window(0))).toBe("half");
    expect(feed(window(0))).toBe("full");
    // a slow window between clean ones starts the count again
    expect(feed(window(SLOW_HALF))).toBe("half");
    expect(feed(window(0))).toBe("half");
    expect(feed(window(SLOW_HALF))).toBe("half");
    expect(feed(window(0))).toBe("half");
    expect(feed(window(0))).toBe("full");
  });

  it("a display at 120 a second that drops to 60 for some frames is on time; a frame past 25 ms is slow there too", () => {
    const fed = (w: number[]) => { const s = new TierSampler(); for (const g of w) s.note(g); return s.tier; };
    // one frame in eight at 60 a second, the rest at 120
    expect(fed(Array.from({ length: TIER_WINDOW }, (_, i) => (i % 8 === 0 ? 16.7 : 8.3)))).toBe("full");
    expect(fed(Array.from({ length: TIER_WINDOW }, (_, i) => (i % 8 === 0 ? 26 : 8.3)))).toBe("minimal");
  });

  it("on the slowest tier your own trail keeps one piece a hop, up to 4; another seat's none", () => {
    const least = new TierSampler();
    least.tier = "minimal";
    const { layer } = make(least);
    const lamb = materialOf("lamb")!, panda = materialOf("panda")!, s = stance();
    for (const m of [lamb, panda]) expect(layer.spawn(m === lamb ? "0" : "2", true, "trail", trailPieces(m, s, { x: 1, y: 0 }, 3, 0, seeded()))).toBe(1);
    for (let i = 0; i < 6; i++) layer.spawn("0", true, "trail", trailPieces(lamb, s, { x: 1, y: 0 }, 3, 0, seeded()));
    expect(layer.alive("0", "trail")).toBe(CAPS.minimal.own.trail);
    expect(CAPS.minimal.own.trail).toBe(4);
    expect(layer.spawn("1", false, "trail", trailPieces(lamb, s, { x: 1, y: 0 }, 1, 0, seeded()))).toBe(0);
  });

  it("on the slowest tier besides your own trail only a character's mark and its glint are painted: no petal or leaf of an entrance, a burst, an accent or another seat's trail", () => {
    const least = new TierSampler();
    least.tier = "minimal";
    const fill = (who: string, tag: "entrance" | "burst" | "cue" | "trail" | "shower", pieces: Piece[]) => make(least).layer.spawn(who, true, tag, pieces);
    const lamb = materialOf("lamb")!, panda = materialOf("panda")!, s = stance();
    // the Lamb's entrance is its blossom ring alone; the Panda's (ink and leaves) paints nothing
    expect(fill("0", "entrance", entrancePieces(lamb, s, 8, seeded()))).toBe(1);
    expect(fill("0", "entrance", entrancePieces(panda, s, 8, seeded()))).toBe(0);
    // a burst is its mark: one blossom ring, the two ink ripples
    expect(fill("0", "burst", burstPieces(lamb, s, 7, 0, seeded()))).toBe(1);
    expect(fill("0", "burst", burstPieces(panda, s, 7, 0, seeded()))).toBe(2);
    // an accent is petals or leaves only, a trail and a shower likewise
    for (const m of [lamb, panda]) for (const at of m.accent.times) expect(fill("0", "burst", accentPieces(m, s, 0, at, true, seeded()))).toBe(0);
    expect(make(least).layer.spawn("1", false, "trail", trailPieces(lamb, s, { x: 1, y: 0 }, 3, 0, seeded()))).toBe(0);
    expect(fill("0", "shower", showerPieces(lamb, s, 6, seeded()))).toBe(0);
    // the cue stays: the horn's glint, the ripple under the Panda, the glint over the Cat's paw (not its card), the Lion's mane
    expect(fill("0", "cue", cuePieces(lamb, s))).toBe(2);
    expect(fill("0", "cue", cuePieces(panda, s))).toBe(2);
    expect(fill("0", "cue", cuePieces(materialOf("cat")!, s))).toBe(1);
    expect(fill("0", "cue", cuePieces(materialOf("lion")!, s))).toBe(2);
    for (const shape of ["petal", "leaf", "card", "ball", "osmanthus", "maple", "cloud", "ink"]) expect(MINIMAL_SHAPES.has(shape)).toBe(false);
    // every store character's mark is one the minimal tier keeps, so its cue still shows there
    for (const k of paid) expect(MINIMAL_SHAPES.has(materialOf(k)!.mark), k).toBe(true);
  });

  it("a piece's state between its keys is a straight line between them", () => {
    const keys = piece().keys;
    expect(stateAt(keys, 0.5)).toMatchObject({ x: 5, y: 5, r: 45, o: 0.5 });
    expect(stateAt(keys, 0)).toBe(keys[0]);
    expect(stateAt(keys, 2)).toBe(keys[1]);
  });
});
