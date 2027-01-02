// The lobby's live preview: real cards, a loop that keeps advancing, sleep
// while the page is hidden or the box is off screen, and one still frame
// with no timers under reduced motion.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import LobbyPreview, { FRAMES, STILL, TRICKS } from "./LobbyPreview";
import { winTagAt, SEATS, PAIR_GAP } from "./LobbyPreview";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { transform } from "lightningcss";

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let reduced = false;
let hidden = false;
let observed: ((entries: { isIntersecting: boolean }[]) => void) | null = null;

const LOOP = FRAMES[FRAMES.length - 1].at;
const advance = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
const box = () => host.querySelector<HTMLElement>(".lobby-preview")!;
const stage = () => host.querySelector<HTMLElement>(".lp-stage")!;
/** Cards on the felt: played (visible), not in the hands. */
const onFelt = () => [...host.querySelectorAll<HTMLElement>(".lp-x")].filter((e) => e.style.opacity === "1");
const faces = () => [...host.querySelectorAll<HTMLElement>(".lp-face")].map((e) => e.getAttribute("title"));
const setHidden = (h: boolean) => {
  hidden = h;
  act(() => { document.dispatchEvent(new Event("visibilitychange")); });
};

function mount() {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => root.render(<LobbyPreview />));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date", "performance"] });
  reduced = false;
  hidden = false;
  observed = null;
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: (q: string) => ({ matches: reduced && q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} }),
  });
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
  vi.stubGlobal("IntersectionObserver", class {
    constructor(cb: (entries: { isIntersecting: boolean }[]) => void) { observed = cb; }
    observe() {}
    disconnect() {}
  });
});
afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  // @ts-expect-error: restore jsdom's missing matchMedia
  delete window.matchMedia;
  // @ts-expect-error: back to jsdom's own document.hidden
  delete document.hidden;
});

describe("the lobby preview", () => {
  it("is decoration drawn with the table's cards, no video", () => {
    mount();
    expect(box().getAttribute("aria-hidden")).toBe("true");
    expect(host.querySelector("video")).toBeNull();
    expect(host.querySelectorAll(".lp-fan .card.back").length).toBe(28);
    expect(faces()).toEqual(["♣10", "♣K", "♣A", "♣7"]);
  });

  it("plays the tricks in seat order, shows the winner, then loops", () => {
    mount();
    expect(onFelt().length).toBe(0);
    advance(FRAMES.find((f) => f.state.played === 2)!.at);
    expect(onFelt().map((e) => e.dataset.seat)).toEqual(["top", "right"]);
    advance(FRAMES.find((f) => f.state.phase === "won")!.at - FRAMES.find((f) => f.state.played === 2)!.at);
    expect(stage().dataset.phase).toBe("won");
    expect(host.querySelector(".lp-flip.win")!.closest<HTMLElement>(".lp-x")!.dataset.seat).toBe(TRICKS[0].winner);
    expect(host.querySelector(".win-tag.shown")).not.toBeNull();
    const second = FRAMES.find((f) => f.state.trick === 1)!.at;
    advance(second - FRAMES.find((f) => f.state.phase === "won")!.at);
    expect(faces()).toContain("♥Q");
    // Past the end it starts over at the first trick rather than holding.
    advance(LOOP - second + 50);
    expect(box().dataset.status).toBe("playing");
    expect(faces()).toContain("♣A");
    advance(LOOP);
    expect(box().dataset.status).toBe("playing");
  });

  it("keeps a ring on each winning card through its fade, including both cards of a pair", () => {
    mount();
    let elapsed = 0;
    for (const { at, state } of FRAMES.slice(0, -1)) {
      advance(at - elapsed);
      elapsed = at;
      const { winner, cards } = TRICKS[state.trick];
      const rings = [...stage().querySelectorAll(".lp-ring")];
      expect(rings.map((ring) => ring.closest<HTMLElement>(".lp-x")!.dataset.seat))
        .toEqual(cards[winner].map(() => winner));
      expect(stage().querySelectorAll(".win .lp-ring")).toHaveLength(state.phase === "won" ? cards[winner].length : 0);
    }
  });

  it("pauses while the page is hidden and resumes when it is shown", () => {
    mount();
    advance(300);
    setHidden(true);
    expect(box().dataset.status).toBe("paused");
    const before = onFelt().length;
    advance(5000);
    expect(onFelt().length).toBe(before);
    setHidden(false);
    expect(box().dataset.status).toBe("playing");
    advance(1200);
    expect(onFelt().length).toBeGreaterThan(before);
  });

  it("pauses off screen and resumes in view", () => {
    mount();
    advance(300);
    act(() => observed!([{ isIntersecting: false }]));
    expect(box().dataset.status).toBe("paused");
    const before = onFelt().length;
    advance(5000);
    expect(onFelt().length).toBe(before);
    act(() => observed!([{ isIntersecting: true }]));
    expect(box().dataset.status).toBe("playing");
  });

  it("resumes when returning to a visible preview that was paused off screen", () => {
    mount();
    advance(300);
    act(() => observed!([{ isIntersecting: false }]));
    setHidden(true);
    act(() => observed!([{ isIntersecting: true }]));
    expect(box().dataset.status).toBe("paused");
    setHidden(false);
    expect(box().dataset.status).toBe("playing");
  });

  it("starts paused when mounted in a hidden page", () => {
    hidden = true;
    mount();
    expect(box().dataset.status).toBe("paused");
    expect(vi.getTimerCount()).toBe(0);
    setHidden(false);
    expect(box().dataset.status).toBe("playing");
  });

  it("under reduced motion shows one still frame and runs no timer", () => {
    reduced = true;
    mount();
    expect(box().dataset.still).toBe("true");
    expect(box().getAttribute("aria-hidden")).toBe("true");
    expect(vi.getTimerCount()).toBe(0);
    expect(stage().dataset.phase).toBe(STILL.phase);
    expect(faces()).toContain("Big Joker");
    expect(onFelt().length).toBe(4);
    const html = box().innerHTML;
    advance(LOOP * 2);
    expect(box().innerHTML).toBe(html);
  });
});

describe("the preview's win tag", () => {
  // stage units: a card is 104 x 146; the tag is at most 90 x 28
  const box = (x: number, y: number, w: number, h: number) => ({ x0: x - w / 2, x1: x + w / 2, y0: y - h / 2, y1: y + h / 2 });
  const overlaps = (a: ReturnType<typeof box>, b: ReturnType<typeof box>) =>
    a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
  const seats = ["bottom", "left", "top", "right"] as const;

  it("sits under the winner and clear of every other seat's cards, single or pair", () => {
    for (const winner of seats) {
      const t = winTagAt(winner);
      expect(t.x).toBe(SEATS[winner].play.x);
      expect(t.y).toBeGreaterThan(SEATS[winner].play.y + 73);
      const tag = box(t.x, t.y, 90, 28);
      for (const other of seats) {
        if (other === winner) continue;
        for (const off of [0, -PAIR_GAP / 2, PAIR_GAP / 2]) {
          const p = SEATS[other].play;
          expect(overlaps(tag, box(p.x + off, p.y, 104, 146)), `${winner} tag vs ${other}`).toBe(false);
        }
      }
    }
  });

  it("is layered above the played cards", () => {
    const css = readFileSync(join(__dirname, "..", "index.css"), "utf8");
    expect(css).toMatch(/\.lp-chip \{\s*z-index: 30;/);
  });

  it("is centred on its point in the built styles, hidden and shown", () => {
    // minified as the build minifies, so a centring the minifier drops fails here
    const css = readFileSync(join(__dirname, "..", "index.css"));
    const built = transform({ filename: "index.css", code: css, minify: true }).code.toString();
    for (const sel of [".lp-chip .win-tag", ".lp-chip .win-tag.shown"]) {
      const rule = new RegExp(`(?:^|\\})${sel.replace(/\./g, "\\.")}\\{([^}]*)\\}`).exec(built)?.[1] ?? "";
      expect(rule, sel).toMatch(/transform:translate\(-50%,\s*-50%\)/);
    }
  });
});

