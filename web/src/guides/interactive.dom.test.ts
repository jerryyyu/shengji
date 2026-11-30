// @vitest-environment jsdom
// The trick player's script in a DOM: the reader's controls own playback,
// and the autoplay waits for 60% of the figure to be visible.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetIds } from "./cards";
import { inline } from "./markdown";
import { interactiveScript, renderPlay } from "./interactive";

const PLAY = {
  names: "North | East | South | West", seats: "N E S W",
  holds: "HJ HJ | HA HA | HK HQ | H3 H3", plays: "HJ HJ | HA HA | HK HQ | H3 H3",
  winner: "2", attack: "2 4", say: "a | b | c | d | e",
};

let fire: (entries: { isIntersecting: boolean; intersectionRatio: number }[]) => void = () => {};

function mount(): HTMLElement {
  resetIds();
  // test-only fixture: the page's own static markup
  document.body.innerHTML = renderPlay(PLAY, "en", inline);
  new Function(interactiveScript("en"))();
  return document.querySelector("[data-gi-play]") as HTMLElement;
}

const step = (fig: HTMLElement) => Number(fig.querySelector(".gi-steps li[data-now]")!.getAttribute("data-step"));
const click = (fig: HTMLElement, name: string) => (fig.querySelector(`[data-gi="${name}"]`) as HTMLButtonElement).click();

beforeEach(() => {
  vi.useFakeTimers();
  window.matchMedia = ((q: string) => ({ matches: false, media: q })) as unknown as typeof window.matchMedia;
  (window as unknown as { IntersectionObserver: unknown }).IntersectionObserver = class {
    constructor(cb: (e: unknown[]) => void) { fire = (e) => cb(e); }
    observe() {}
    disconnect() { fire = () => {}; }
  };
});

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("the trick player's playback", () => {
  it("stops for good on Pause after a manual Play, even if the visibility callback fires in between", () => {
    const fig = mount();
    click(fig, "play");
    vi.advanceTimersByTime(1600);
    fire([{ isIntersecting: true, intersectionRatio: 1 }]);
    click(fig, "play"); // Pause
    const at = step(fig);
    vi.advanceTimersByTime(10_000);
    expect(step(fig)).toBe(at);
    expect((fig.querySelector('[data-gi="play"]') as HTMLButtonElement).getAttribute("aria-label")).toBe("Play");
  });

  it("autoplays only once 60% of the figure is visible", () => {
    const fig = mount();
    expect(step(fig)).toBe(5);
    fire([{ isIntersecting: true, intersectionRatio: 0.3 }]);
    vi.advanceTimersByTime(3000);
    expect(step(fig)).toBe(5);
    fire([{ isIntersecting: true, intersectionRatio: 0.7 }]);
    expect(step(fig)).toBe(1);
    vi.advanceTimersByTime(1600);
    expect(step(fig)).toBe(2);
  });

  it("never autostarts after the reader steps by hand", () => {
    const fig = mount();
    click(fig, "back");
    const at = step(fig);
    fire([{ isIntersecting: true, intersectionRatio: 1 }]);
    vi.advanceTimersByTime(5000);
    expect(step(fig)).toBe(at);
  });
});
