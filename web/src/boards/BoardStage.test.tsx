// The Collection's stage: in both views a tap on a widget, a prop or the
// centre art plays the widget it belongs to, and nothing else is taken.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BoardStage } from "./BoardStage";
import type { StageView } from "../components/CharacterPage";
import { parseBoard } from "./registry";
import { FRAME, WINDOWS } from "./slots";

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let played: Element[];
/** Each view's px to a unit in a stage of a phone's size, the unit at its left edge, and what it shows to tap. */
const STAGE = [358, 196] as const;
const VIEWS = { inGame: [STAGE[0] / FRAME.w, 0], closeUp: [STAGE[1] / 167, 812 - (STAGE[0] * 167) / STAGE[1]] } as const;
const SEEN = { inGame: [[741, 72], [650, 22], [550, 240], [500, 160]], closeUp: [[741, 72], [650, 22]] } as const;
const MID = [422, 150] as const;
const SLOTS: Record<string, readonly [number, number]> = { R: [741, 72], E: [650, 22] };

beforeEach(() => {
  played = [];
  Element.prototype.animate = function () { played.push(this); return { cancel: () => {} } as unknown as Animation; };
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(STAGE[0]);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(STAGE[1]);
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  Reflect.deleteProperty(Element.prototype, "animate");
});

/** Draws `id` in `view`, everything where a phone puts it. */
async function draw(id: string, view: StageView) {
  const [k, left] = VIEWS[view];
  const at = ([x, y]: readonly [number, number], w = 0, h = 0) => new DOMRect((x - left - w / 2) * k, (y - h / 2) * k, w * k, h * k);
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    if (this.matches(".board-slot")) return at(SLOTS[this.getAttribute("data-slot")!], 52, 52);
    if (this.matches(".board-centre")) return at(MID);
    const window = this.closest(".board-window")?.getAttribute("data-at") as keyof typeof WINDOWS | undefined;
    if (window) return at([MID[0] + WINDOWS[window][0], MID[1] + WINDOWS[window][1]], 48, 48);
    return new DOMRect(-9999, -9999, 0, 0);
  });
  await act(async () => { root.render(<BoardStage board={parseBoard(id)} view={view} />); });
  await vi.waitFor(() => expect(host.querySelectorAll(".board-slot")).toHaveLength(2));
  return (x: number, y: number) => {
    played = [];
    const e = new MouseEvent("click", { bubbles: true, cancelable: true, detail: 1, clientX: (x - left) * k, clientY: y * k });
    act(() => { host.querySelector(".board-stage .felt")!.dispatchEvent(e); });
    return [played.length > 0, e.defaultPrevented];
  };
}

describe.each(["inGame", "closeUp"] as const)("the %s view", (view) => {
  it.each(["market", "newyear"])("%s: each thing it shows that plays does", async (id) => {
    for (const [x, y] of SEEN[view]) {
      const tap = await draw(id, view);
      expect([x, y, ...tap(x, y)]).toEqual([x, y, true, false]);
      act(() => root.unmount());
      root = createRoot(host);
    }
  });

  it("the only cards are your hand's, and nothing speaks of a trick", async () => {
    await draw("newyear", view);
    const game = host.querySelector(".stage-game")!;
    expect(game.querySelectorAll(".card")).toHaveLength(12);
    expect(game.querySelectorAll(".stage-cards")).toHaveLength(1);
    expect(game.textContent).not.toMatch(/LEAD|Last trick/i);
  });

  it("bare felt plays nothing and keeps nothing from the page", async () => {
    const tap = await draw("newyear", view);
    expect(tap(660, 140)).toEqual([false, false]);
  });

  it("a key on a widget's named button plays it", async () => {
    await draw("newyear", view);
    act(() => host.querySelector<HTMLElement>('.board-tap[aria-label="Lanterns"]')!.click());
    expect(played.length).toBeGreaterThan(0);
  });
});

it("a second tap at the foot of a small thing mid-hop plays nothing, and is not taken for what is behind it", async () => {
  const tap = await draw("newyear", "inGame");
  const [k] = VIEWS.inGame;
  // what hops takes whatever is inside it along, well clear of where it rests
  const still = vi.mocked(Element.prototype.getBoundingClientRect).getMockImplementation()!;
  vi.mocked(Element.prototype.getBoundingClientRect).mockImplementation(function (this: Element) {
    const b = still.call(this);
    return this.closest(".board-hop") && this.closest("[data-moving]") ? new DOMRect(b.x, b.y - 6, b.width, b.height) : b;
  });
  Element.prototype.animate = function () { played.push(this); this.toggleAttribute("data-moving", true); return { cancel: () => {} } as unknown as Animation; };
  const foot = 240 + 21 / k;
  expect(tap(550, foot)[0]).toBe(true);
  expect(played.every((el) => el.matches(".board-hop, .board-over"))).toBe(true);
  expect(tap(550, foot)[0]).toBe(false);
});
