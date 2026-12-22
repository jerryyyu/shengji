import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TOC_JS, tocScript } from "./tocCurrent";

type Pick = (tops: (number | null)[], line: number, atEnd: boolean) => number;
const pick = new Function(`${/function pick[\s\S]*?\n {2}\}/.exec(TOC_JS)![0]} return pick;`)() as Pick;

describe("which section is being read", () => {
  it.each([
    ["none above the first section", [200, 900, 1500], false, -1],
    ["the first once it passes the line", [84, 900, 1500], false, 0],
    ["not before", [84.5, 900, 1500], false, -1],
    ["the last one passed", [-700, 20, 600], false, 1],
    ["the last at the page's end, though short of the line", [-900, -100, 500], true, 2],
    ["never a section that is not drawn", [-500, null, 700], false, 0],
  ])("%s", (_, tops, atEnd, want) => { expect(pick(tops as (number | null)[], 84, atEnd as boolean)).toBe(want); });
});

describe("the contents list", () => {
  const TOPS = [300, 1000, 1700, 1800];   // the page: 2000 tall in an 800 window, so it ends at 1200
  let listeners: [string, EventListenerOrEventListenerObject][] = [];

  const scrollTo = (y: number) => {
    window.pageYOffset = y;
    window.dispatchEvent(new Event("scroll"));
    vi.runAllTimers();
  };
  const marked = () => [...document.querySelectorAll("[aria-current]")].map((a) => `${a.getAttribute("href")} ${a.getAttribute("aria-current")}`);
  const link = (i: number) => document.querySelectorAll<HTMLAnchorElement>(".site-side a")[i];

  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("requestAnimationFrame", (f: () => void) => setTimeout(f, 0));
    vi.stubGlobal("innerHeight", 800);
    vi.stubGlobal("pageYOffset", 0);
    vi.spyOn(document.documentElement, "scrollHeight", "get").mockReturnValue(2000);
    vi.spyOn(Element.prototype, "getClientRects").mockReturnValue([{}] as unknown as DOMRectList);
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      const i = Number(/^s(\d)$/.exec(this.id)?.[1] ?? -1);
      const top = i >= 0 ? TOPS[i] - window.pageYOffset : 0;
      return { top, bottom: top + 30 } as DOMRect;
    });
    const add = window.addEventListener.bind(window);
    vi.stubGlobal("addEventListener", (type: string, f: EventListener) => { listeners.push([type, f]); add(type, f); });
    document.body.innerHTML = `<nav class="site-side"><ol>${TOPS.map((_, i) => `<li><a href="#s${i}">${i}</a></li>`).join("")}</ol></nav>${
      TOPS.map((_, i) => `<h2 id="s${i}">${i}</h2>`).join("")}`;
    new Function(TOC_JS)();
  });
  afterEach(() => {
    for (const [type, f] of listeners) window.removeEventListener(type, f);
    listeners = [];
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("marks one section at a time as the page scrolls, none above the first, the last at the end", () => {
    expect(marked()).toEqual([]);
    scrollTo(216);
    expect(marked()).toEqual(["#s0 location"]);
    scrollTo(950);
    expect(marked()).toEqual(["#s1 location"]);
    scrollTo(1200);
    expect(marked()).toEqual(["#s3 location"]);
    scrollTo(0);
    expect(marked()).toEqual([]);
  });

  it("marks the link followed, though its section cannot reach the line, until the page scrolls on", () => {
    link(2).click();
    scrollTo(1200);
    expect(marked()).toEqual(["#s2 location"]);
    scrollTo(1150);
    expect(marked()).toEqual(["#s1 location"]);
  });

  it("leaves the mark alone when the link opens elsewhere", () => {
    scrollTo(950);
    link(3).dispatchEvent(new MouseEvent("click", { metaKey: true, bubbles: true, cancelable: true }));
    vi.runAllTimers();
    expect(marked()).toEqual(["#s1 location"]);
  });
});

it("a page without a side list gets no script", () => {
  expect(tocScript("")).toBe("");
});
