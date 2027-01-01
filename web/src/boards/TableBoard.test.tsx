// A board at a live table: when its widgets take taps, which moments of the
// game they answer, and that a tap is taken only from bare felt.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GameState } from "../protocol";
import { NEWYEAR } from "./art/palettes";
import standIn from "./art/standIn";
import TableBoard from "./TableBoard";
import { cueOf, widgetsOn } from "./moments";
import { parseBoard } from "./registry";
import { boardProps } from "./tokens";
import { loadAhead } from "./useArt";

const PLAYERS = [0, 1, 2, 3].map((seat) => ({ seat, name: `P${seat}`, is_bot: seat % 2 === 1, team: seat % 2 }));
const game = (over: object = {}) => ({ room: "AB", you: 0, phase: "play", turn: 1, banker: 1, passed: [], players: PLAYERS,
  last_trick: null, tricks_done: 3, round_result: null, ...over }) as unknown as GameState;

describe("when widgets take taps", () => {
  it.each([
    ["another seat's turn", {}, true], ["your turn", { turn: 0 }, true], ["the deal", { phase: "deal", turn: null }, true],
    ["a declaration", { phase: "declare", turn: null }, true], ["your bury", { phase: "bury", turn: null, banker: 0 }, true],
    ["the round's result", { phase: "round_end", turn: null }, false],
  ])("%s", (_, over, on) => expect(widgetsOn(game(over))).toBe(on));
});

describe("the moments a widget answers", () => {
  const trick = (winner: number, points: number) => game({ tricks_done: 4, last_trick: { winner, points, leader: 0, plays: [] } });
  it("a trick of 20 your team took, and no other", () => {
    expect(cueOf(trick(2, 20), game())).toBe("trick20");
    expect(cueOf(trick(1, 20), game())).toBeNull();
    expect(cueOf(trick(2, 15), game())).toBeNull();
    expect(cueOf(trick(2, 20), trick(2, 20))).toBeNull();
  });

  it("a round won as its result closes, in place of the new deal; another deal is a deal", () => {
    const end = (winner_team: number) => game({ phase: "round_end", round_result: { winner_team } });
    const deal = game({ phase: "deal" });
    expect(cueOf(end(0), game())).toBeNull();
    expect(cueOf(deal, end(0))).toBe("won");
    expect(cueOf(deal, end(1))).toBe("deal");
    expect(cueOf(deal, game({ phase: "lobby" }))).toBe("deal");
    expect(cueOf(deal, null)).toBeNull();
    expect(cueOf(deal, game({ room: "CD", phase: "round_end" }))).toBeNull();
  });
});

describe("a tap on the felt", () => {
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  const rect = (x: number, y: number, w: number, h: number) => ({ left: x, top: y, width: w, height: h, right: x + w, bottom: y + h, x, y }) as DOMRect;
  const RECTS: [string, [number, number, number, number]][] = [
    ['[data-slot="R"]', [715, 46, 52, 52]], ['[data-slot="E"]', [577, 7, 44, 76]], [".felt", [0, 0, 844, 390]]];
  beforeEach(() => {
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      const found = RECTS.find(([sel]) => this.matches(sel));
      return found ? rect(...found[1]) : rect(0, 0, 0, 0);
    });
    for (const [name, v] of [["offsetWidth", 844], ["offsetHeight", 390]] as const) {
      vi.spyOn(HTMLElement.prototype, name, "get").mockReturnValue(v);
    }
    host = document.body.appendChild(document.createElement("div"));
    root = createRoot(host);
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    vi.restoreAllMocks();
  });
  const board = parseBoard("newyear");
  const draw = async (state: GameState) => {
    await act(async () => {
      root.render(<div className="table-screen" {...boardProps(board)}><div className="felt"><TableBoard board={board} state={state} />
        <button type="button" className="over" /></div></div>);
    });
    await vi.waitFor(() => expect(host.querySelectorAll(".board-slot")).toHaveLength(2));
  };
  /** Whether a tap at (x, y) on `sel` was the widget's. */
  const taken = (sel: string, x: number, y: number) => {
    const e = new MouseEvent("click", { bubbles: true, cancelable: true, clientX: x, clientY: y });
    host.querySelector(sel)!.dispatchEvent(e);
    return e.defaultPrevented;
  };

  it("is the widget's inside its touch area, and the felt's or a control's anywhere else", async () => {
    await draw(game());
    expect(taken(".felt", 741, 86)).toBe(true);
    expect(taken(".felt", 713, 86)).toBe(true);          // the area reaches past the drawing
    expect(taken(".felt", 700, 86)).toBe(false);
    expect(taken(".over", 741, 86)).toBe(false);         // a control over it wins
  });

  describe("Classic Felt's deck and lamp", () => {
    const classic = parseBoard("classic");
    const show = (state: GameState) => act(async () => {
      root.render(<div className="table-screen"><div className="felt"><TableBoard board={classic} state={state} /></div></div>);
    });
    /** Counts the moves started from now on. */
    const count = () => {
      let n = 0;
      for (const el of host.querySelectorAll<HTMLElement>(".board-part")) el.animate = (() => { n++; return { cancel: () => {} }; }) as unknown as typeof el.animate;
      return () => n;
    };
    const drawn = async (state: GameState) => {
      await show(state);
      await vi.waitFor(() => expect(host.querySelectorAll(".board-slot")).toHaveLength(2));
      vi.useFakeTimers();
      return count();
    };
    const wait = (ms: number) => act(async () => { vi.advanceTimersByTime(ms); });
    const won = (winner: number, points = 25) => ({ tricks_done: 4, last_trick: { winner, points, leader: 0, plays: [] } });
    const over = (winner_team: number) => ({ phase: "round_end", turn: null, round_result: { winner_team } });
    afterEach(() => { vi.useRealTimers(); });

    it.each<[string, object[]]>([
      ["your partner's big trick", [{}, { ...won(2), turn: 2 }, { ...won(2), turn: 3 }, { ...won(2), turn: 0 }]],
      ["your own big trick, yours to lead", [{}, { ...won(0), turn: 0 }]],
      ["a big last trick of yours, the result and the next deal", [{}, { ...won(0), ...over(0) }, { phase: "deal", turn: null }]],
      ["a round lost and the next deal", [over(1), { phase: "deal", turn: null }, { phase: "declare", turn: null }, { phase: "bury", turn: 0 }, { turn: 0 }]],
    ])("nothing moves by itself: %s", async (_, [first, ...rest]) => {
      const moved = await drawn(game(first));
      for (const next of rest) { await show(game(next)); await wait(3000); }
      expect(moved()).toBe(0);
    });

    it("a big trick during a shuffle is not answered later, on your turn or after it", async () => {
      const moved = await drawn(game({ turn: 1 }));
      expect(taken(".felt", 741, 72)).toBe(true);
      const shuffled = moved();
      expect(shuffled).toBeGreaterThan(0);
      await wait(140);
      for (const turn of [2, 3, 0]) { await show(game({ ...won(2), turn })); await wait(345); }
      await wait(5000);
      await show(game({ ...won(2), turn: 1 }));
      await wait(5000);
      expect(moved()).toBe(shuffled);
    });

    it.each([["the deal", { phase: "deal", turn: null }], ["your turn", { turn: 0 }]])("play when tapped in %s", async (_, over) => {
      await show(game(over));
      await vi.waitFor(() => expect(host.querySelectorAll(".board-slot")).toHaveLength(2));
      const moved = count();
      expect(taken(".felt", 741, 72)).toBe(true);
      expect(moved()).toBeGreaterThan(0);
    });
  });

  describe("New Year's firecrackers", () => {
    const show = (state: GameState) => act(() => {
      root.render(<div className="table-screen"><div className="felt"><TableBoard board={board} state={state} /></div></div>);
    });
    /** Follows the wheel, the one part at the centre with parts of its own: when each turn starts, from now. */
    const follow = () => {
      vi.useFakeTimers();
      const from = Date.now();
      const turns: number[] = [];
      const wheel = [...host.querySelectorAll<HTMLElement>(".board-centre > .board-part")].find((el) => el.querySelector(".board-part"))!;
      wheel.animate = (() => { turns.push(Date.now() - from); return { cancel: () => {} }; }) as unknown as typeof wheel.animate;
      return turns;
    };
    const unlit = () => [...host.querySelectorAll<HTMLElement>('[data-slot="R"] .board-part')].filter((el) => el.style.opacity === "0").length;
    afterEach(() => { vi.useRealTimers(); });

    it("set the wheel turning once as the last spark lands, dark as it is", async () => {
      await draw(game());
      const turns = follow();
      expect(taken(".felt", 599, 45)).toBe(true);
      vi.advanceTimersByTime(20_000);
      expect([turns, unlit()]).toEqual([[1212], 3]);
    });

    it("turn it lit where the lanterns are lit", async () => {
      await draw(game());
      const turns = follow();
      taken(".felt", 741, 86);
      vi.advanceTimersByTime(5000);
      taken(".felt", 599, 45);
      vi.advanceTimersByTime(20_000);
      expect([turns, unlit()]).toEqual([[6212], 0]);
    });

    it("on a round won, pop, wait for the lanterns to light the middle and not the props, then turn it once, lit", async () => {
      await draw(game({ phase: "round_end", round_result: { winner_team: 0 } }));
      const turns = follow();
      show(game({ phase: "deal" }));
      vi.advanceTimersByTime(1699);
      expect([turns, unlit()]).toEqual([[], 0]);
      vi.advanceTimersByTime(20_000);
      expect([turns, unlit()]).toEqual([[1700], 0]);
    });
  });

  it("lifts the widget while the finger is down, and three taps are enough to lose its spark", async () => {
    localStorage.clear();
    await draw(game());
    const press = () => host.querySelector('[data-slot="R"] .board-press')!.hasAttribute("data-pressed");
    const down = (x: number, y: number) => host.querySelector(".felt")!.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, clientX: x, clientY: y }));
    const up = () => document.dispatchEvent(new Event("pointerup"));
    const sparks = () => [...host.querySelectorAll<HTMLElement>(".board-spark")].map((e) => e.parentElement!.dataset.slot).sort();
    down(600, 200);
    expect(press()).toBe(false);
    down(741, 86);
    expect(press()).toBe(true);
    up();
    expect(press()).toBe(false);
    expect(sparks()).toEqual(["E", "R"]);
    const clock = vi.spyOn(Date, "now");
    for (let n = 1; n <= 3; n++) {
      act(() => { taken(".felt", 741, 86); });
      expect(sparks()).toEqual(n < 3 ? ["E", "R"] : ["E"]);
      // the act ends at once on a hidden page, and its cooldown with the clock
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      act(() => { document.dispatchEvent(new Event("visibilitychange")); });
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
      clock.mockReturnValue(9e12 + n * 10_000);
    }
  });

  /** The board only the tests draw: a globe that fills in steps, and a small thing that hops. */
  const standInBoard = { ...parseBoard("koi"), drawn: { kind: "art", tokens: NEWYEAR, load: async () => ({ default: standIn }) } } as const;

  it.each([["raises it by two", {}, 2], ["is still played when your turn comes", { turn: 0 }, 2], ["is dropped when the phase changes", { phase: "bury" }, 1]])("a second quick shake of the globe %s", async (_, over, level) => {
    RECTS.push(['[data-slot="F"]', [700, 225, 44, 36]]);
    const show = (state: GameState) => act(async () => {
      root.render(<div className="table-screen"><div className="felt"><TableBoard board={standInBoard} state={state} /></div></div>);
    });
    const empty = () => [...host.querySelectorAll<HTMLElement>(".board-centre .board-part")].filter((el) => el.style.opacity === "0").length;
    await show(game());
    await vi.waitFor(() => expect(host.querySelector('[data-slot="F"]')).not.toBeNull());
    vi.useFakeTimers();
    const before = empty();
    expect([taken(".felt", 722, 243), taken(".felt", 722, 243)]).toEqual([true, true]);
    await show(game(over));
    vi.advanceTimersByTime(10_000);
    expect(before - empty()).toBe(level);
    vi.useRealTimers();
    RECTS.pop();
  });

  it("a small thing hops where no widget or companion takes the tap, and only while widgets do", async () => {
    const show = (state: GameState, companion: boolean) => act(async () => {
      root.render(<div className="table-screen"><div className="felt"><TableBoard board={standInBoard} state={state} />
        {companion ? <div className="tc-walk" /> : null}</div></div>);
    });
    const at: Record<string, [number, number, number, number]> = { '[data-hop="window-br"]': [526, 216, 48, 48], ".tc-walk": [530, 220, 44, 44], '[data-slot="F"]': [0, 0, 1, 1] };
    for (const [sel, box] of Object.entries(at)) RECTS.push([sel, box]);
    await show(game(), false);
    await vi.waitFor(() => expect(host.querySelector('[data-hop="window-br"]')).not.toBeNull());
    const hop = vi.fn(() => ({ cancel: () => {} }));
    for (const el of host.querySelectorAll<HTMLElement>(".board-part, .board-hop, .board-over")) el.animate = hop as unknown as typeof el.animate;
    await show(game({ phase: "round_end" }), false);
    expect(taken(".felt", 550, 240)).toBe(false);
    await show(game(), true);
    expect([taken(".felt", 550, 240), hop.mock.calls.length]).toEqual([false, 0]);
    await show(game(), false);
    expect([taken(".felt", 400, 240), taken(".felt", 550, 240), hop.mock.calls.length]).toEqual([false, true, 2]);
    // a widget over the same spot is answered in its place
    RECTS.unshift(['[data-slot="R"]', [530, 220, 52, 52]]);
    hop.mockClear();
    expect(taken(".felt", 550, 240)).toBe(true);
    expect(hop.mock.contexts.every((el) => (el as unknown as HTMLElement).matches(".board-part"))).toBe(true);
    expect(hop).toHaveBeenCalled();
    RECTS.splice(0, 1);
    RECTS.splice(-3);
  });

  it("a tap at the foot of a small thing mid-hop is still its own, and starts no second hop", async () => {
    await act(async () => { root.render(<div className="table-screen"><div className="felt"><TableBoard board={standInBoard} state={game()} /></div></div>); });
    await vi.waitFor(() => expect(host.querySelector('[data-hop="window-br"]')).not.toBeNull());
    // what moves takes whatever is inside it along, 6 px up
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this.matches(".felt")) return rect(0, 0, 844, 390);
      return this.closest('[data-at="window-br"]') ? rect(526, this.closest("[data-moving]") ? 210 : 216, 48, 48) : rect(0, 0, 0, 0);
    });
    let hops = 0;
    for (const el of host.querySelectorAll<HTMLElement>(".board *")) {
      el.animate = (() => { hops++; el.toggleAttribute("data-moving", true); return { cancel: () => {} }; }) as unknown as typeof el.animate;
    }
    expect([taken(".felt", 550, 261), hops]).toEqual([true, 2]);
    expect([taken(".felt", 550, 261), hops]).toEqual([true, 2]);
  });

  it.each([["your turn", { turn: 0 }], ["the deal", { phase: "deal", turn: null }], ["your bury", { phase: "bury", banker: 0 }]])("is the board's on %s", async (_, over) => {
    await draw(game(over));
    expect(taken(".felt", 741, 86)).toBe(true);
    // one made too soon is the board's too, and goes no further
    expect(taken(".felt", 741, 86)).toBe(true);
  });

  it("is the board's through the deck and the row your controls stand in, and never through a card", async () => {
    RECTS.push([".board-centre", [422, 150, 0, 0]]);
    await act(async () => {
      root.render(<div className="table-screen"><div className="felt"><TableBoard board={board} state={game({ phase: "deal" })} />
        <div className="deal-deck"><span className="deck-back" /></div><div className="you-row"><button type="button" className="over" /></div>
        <div className="trick-play"><div className="card" /></div></div></div>);
    });
    await vi.waitFor(() => expect(host.querySelectorAll(".board-slot")).toHaveLength(2));
    // a touch on a played card reaches the felt under it: it is the card's by where the card is, and nobody's to answer
    RECTS.push([".trick-play .card", [400, 120, 60, 84]]);
    const moved = vi.fn(() => ({ cancel: () => {} }));
    for (const el of host.querySelectorAll<HTMLElement>(".board-part")) el.animate = moved as unknown as typeof el.animate;
    expect([taken(".felt", 440, 170), moved.mock.calls.length]).toEqual([true, 0]);
    expect([taken(".felt", 470, 170), moved.mock.calls.length > 0]).toEqual([true, true]);
    expect([".deck-back", ".you-row", ".over", ".trick-play .card"].map((sel) => taken(sel, 440, 170))).toEqual([true, true, false, false]);
    expect(taken(".felt", 422, 290)).toBe(false);
    RECTS.splice(-2);
  });

  it("the board is decoration: no name, no tab stop, and Classic adds nothing to the table", async () => {
    await draw(game());
    expect(host.querySelector(".board")!.getAttribute("aria-hidden")).toBe("true");
    expect(host.querySelectorAll(".board button, .board [tabindex]")).toHaveLength(0);
    expect(boardProps(parseBoard("classic"))).toEqual({});
  });

  it("each board is drawn on an element of its own: Classic Felt's mark goes with it when another, already loaded, takes its place", async () => {
    const classic = parseBoard("classic");
    await loadAhead(board);
    const table = (of: typeof board) => act(async () => {
      root.render(<div className="table-screen" {...boardProps(of)}><div className="felt"><TableBoard board={of} state={game()} /></div></div>);
    });
    const drawn = () => [host.querySelector(".board-host"), host.querySelectorAll(".board-words").length] as const;
    await table(classic);
    await vi.waitFor(() => expect(drawn()[1]).toBe(3));
    const [first] = drawn();
    await table(board);
    expect([host.querySelector(".table-screen")!.getAttribute("data-board"), host.querySelectorAll(".board-slot").length, drawn()[1], drawn()[0] === first]).toEqual(["newyear", 2, 0, false]);
    await table(classic);
    expect(drawn()[1]).toBe(3);
  });
});
