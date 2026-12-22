// @vitest-environment jsdom
// The steps' script in a DOM: nothing moves until the reader asks, a question
// is never locked, and the table shows what the verdict says.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { inline } from "./markdown";
import { renderStep, stepsScript } from "./howto";

const TRICK = { scene: "trick", alt: "A trick", say: "a | b | c | d", ask: "Tap", best: "Best.", ok: "Fine.", no: "Refused." };
const PAIR = { scene: "pair", alt: "A pair", say: "a | b | c | d", ask: "Tap", best: "Best.", ok: "Fine.", no: "A pair must go in." };
const SCORE = { scene: "score", say: "a" };

function mount(fields: Record<string, string>, still = false): HTMLElement {
  document.documentElement.className = still ? "hp-js hp-still" : "hp-js";
  // test-only fixture: the page's own static markup
  document.body.innerHTML = renderStep(fields, "en", inline);
  new Function(stepsScript("en"))();
  return document.querySelector<HTMLElement>(".hp-scene")!;
}
const press = (sc: HTMLElement, selector: string) => sc.querySelector<HTMLButtonElement>(selector)!.click();
const beat = (sc: HTMLElement) => sc.querySelector(".hp-n")!.textContent;

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); document.body.innerHTML = ""; document.documentElement.className = ""; });

describe("the steps' script", () => {
  it("stays on the first sentence until the reader steps, and plays only when asked", () => {
    const sc = mount(TRICK);
    vi.advanceTimersByTime(60_000);
    expect(beat(sc)).toBe("1 / 4");
    press(sc, '[data-hp="next"]');
    expect(beat(sc)).toBe("2 / 4");
    press(sc, '[data-hp="play"]');
    expect(sc.querySelector('[data-hp="play"]')!.getAttribute("aria-label")).toBe("Pause");
    vi.advanceTimersByTime(1400);
    expect(beat(sc)).toBe("3 / 4");
    press(sc, '[data-hp="back"]');
    vi.advanceTimersByTime(60_000);
    expect(beat(sc)).toBe("2 / 4");
  });

  it("opens finished under Reduce Motion", () => {
    expect(beat(mount(TRICK, true))).toBe("4 / 4");
  });

  it("answers a tap at any time: the table catches up, plays the card and rings the winner", () => {
    const sc = mount(TRICK);
    press(sc, '[data-key="D9"]');
    expect(beat(sc)).toBe("4 / 4");
    expect(sc.querySelector(".hp-fb")!.textContent).toBe("Refused.");
    expect(sc.querySelectorAll("[data-you] use")).toHaveLength(0);
    press(sc, '[data-key="S6"]');
    expect(sc.querySelector(".hp-fb")!.textContent).toBe("Best.");
    expect(sc.querySelector("[data-you] use")!.getAttribute("href")).toBe("#gic-S6");
    expect([...sc.querySelectorAll("[data-ring].hp-on")].map((r) => r.getAttribute("data-ring"))).toEqual(["L"]);
    expect(sc.querySelector("[data-sum]")!.textContent).toBe("10to the other team");
  });

  it("waits for two cards when a pair is asked, and lets one be put back", () => {
    const sc = mount(PAIR);
    const cards = [...sc.querySelectorAll<HTMLButtonElement>(".hp-card")];
    cards[2].click();
    expect(cards[2].getAttribute("aria-pressed")).toBe("true");
    expect(sc.querySelector(".hp-fb")!.textContent).toBe("");
    cards[2].click();
    expect(cards[2].getAttribute("aria-pressed")).toBe("false");
    cards[2].click();
    cards[3].click();
    expect(sc.querySelector(".hp-fb")!.textContent).toBe("A pair must go in.");
    cards[0].click();
    cards[1].click();
    expect(sc.querySelector(".hp-fb")!.textContent).toBe("Best.");
    expect(sc.querySelectorAll("[data-you] use")).toHaveLength(2);
  });

  it("says who wins, by how much and who deals next as the slider moves", () => {
    mount(SCORE);
    const input = document.querySelector("input")!;
    const at = (v: string) => { input.value = v; input.dispatchEvent(new Event("input")); return document.querySelector(".hp-res")!.textContent; };
    expect(at("80")).toBe("The attackers win and become the defenders. Partner, the player after Left, is the next banker.");
    expect(at("0")).toBe("The defenders win and go up 3 levels. Right, the banker’s partner, is the next banker.");
    expect(document.querySelector(".hp-lv .on")!.textContent).toBe("5");
  });
});
