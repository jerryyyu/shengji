// Table motion: plays fly in from their seat or your hand, a finished trick
// sweeps to its winner inside the linger window, the hand glides closed, and
// reduced motion turns every one of these off. jsdom has no layout or Web
// Animations, so boxes come from a stub keyed on class and `animate` is a spy.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GameState, LastTrick, StatePlayer, Trick } from "../protocol";
import { DUR } from "../motion";
import { parseBoard } from "../boards/registry";
import type { TableBoard } from "../boards/registry";
import Table from "./Table";

/** The board whose art this table draws; none, as a table with no account has it. */
const dressed = vi.hoisted((): { board: TableBoard | null } => ({ board: null }));
vi.mock("../boards/use", async (real) => ({ ...(await real<typeof import("../boards/use")>()), useDressed: () => dressed.board }));

interface Call { el: HTMLElement; frames: Keyframe[]; opts: KeyframeAnimationOptions; anim: { cancel: ReturnType<typeof vi.fn> } }
let calls: Call[] = [];
let hideStacks = false;

function box(left: number, top: number, width = 50, height = 70): DOMRect {
  return { left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON() {} } as DOMRect;
}

/** Layout stub: hand slots sit 30px apart by DOM order, seats and trick slots
 *  at fixed spots. */
function fakeRect(this: Element): DOMRect {
  const el = this as HTMLElement;
  const slot = el.closest(".hand-slot");
  if (slot) return box([...slot.parentElement!.children].indexOf(slot) * 30, 500);
  if (el.classList.contains("hand")) return box(0, 480, 600, 100);
  if (hideStacks && el.closest(".back-stack")) return box(0, 0, 0, 0);
  const opp = el.closest(".opponent");
  if (opp) {
    const pos = /pos-(\w+)/.exec(opp.className)![1];
    return ({ left: box(0, 200), top: box(300, 0), right: box(600, 200) } as Record<string, DOMRect>)[pos];
  }
  const play = el.closest(".trick-play");
  if (play) {
    const pos = /pos-(\w+)/.exec(play.className)![1];
    return ({ bottom: box(200, 300), left: box(100, 200), top: box(200, 100), right: box(300, 200) } as Record<string, DOMRect>)[pos];
  }
  return box(0, 0, 0, 0);
}

function player(seat: number): StatePlayer {
  return {
    seat, name: seat === 0 ? "You" : `Bot ${seat}`, is_bot: seat !== 0, connected: true,
    team: (seat % 2) as 0 | 1, cards_left: 5, is_banker: seat === 0, takeover_in: null,
    controller: seat === 0 ? "human" : "bot", reserved_for: null, reserved_secs: null,
  } as StatePlayer;
}

const HAND = ["S5", "H7", "D9", "CK", "BJ"].map((code, id) => ({ id, code }));

function makeState(over: Partial<GameState> = {}): GameState {
  return {
    type: "state", room: "TEST", you: 0, phase: "play",
    players: [0, 1, 2, 3].map(player), hand: HAND,
    levels: ["2", "2"], games_won: [0, 0], banker: 0, trump: null, turn: 2,
    declare_options: [], current_declaration: null, passed: [],
    trick: null, last_trick: null, attacker_points: 0, kitty_count: 8,
    round_result: null, message: null, notice: null,
    ...over,
  };
}

const trick = (leader: number, plays: [number, string][]): Trick =>
  ({ leader, plays: plays.map(([seat, card]) => ({ seat, cards: [card] })) });

function renderTable(state: GameState) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => root.render(<Table state={state} />));
  return {
    container,
    rerender: (next: GameState) => act(() => root.render(<Table state={next} />)),
    unmount: () => { act(() => root.unmount()); container.remove(); },
  };
}

const plays = (c: HTMLElement) => [...c.querySelectorAll<HTMLElement>(".trick-play[data-play]")];
const flights = () => calls.filter((c) => c.el.classList.contains("trick-play") && c.opts.fill !== "forwards");
const sweeps = () => calls.filter((c) => c.opts.fill === "forwards");
const reflows = () => calls.filter((c) => c.el.classList.contains("hand-slot"));

let restoreMatchMedia: (() => void) | null = null;
function reduceMotion() {
  const mm = window.matchMedia;
  window.matchMedia = ((q: string) => ({ matches: q.includes("reduce"), media: q })) as unknown as typeof window.matchMedia;
  restoreMatchMedia = () => { window.matchMedia = mm; };
}

beforeEach(() => {
  calls = [];
  hideStacks = false;
  vi.useFakeTimers();
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(fakeRect);
  (HTMLElement.prototype as unknown as { animate: unknown }).animate = function (this: HTMLElement, frames: Keyframe[], opts: KeyframeAnimationOptions) {
    const anim = { cancel: vi.fn(), onfinish: null };
    calls.push({ el: this, frames, opts, anim });
    return anim;
  };
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  delete (HTMLElement.prototype as unknown as { animate?: unknown }).animate;
  restoreMatchMedia?.();
  restoreMatchMedia = null;
});

describe("play flight", () => {
  it("leaves a restored table in place and flies a new play in from its seat", () => {
    const view = renderTable(makeState({ trick: trick(1, [[1, "S2"]]) }));
    expect(flights()).toHaveLength(0);

    view.rerender(makeState({ trick: trick(1, [[1, "S2"], [2, "H3"]]) }));
    expect(flights()).toHaveLength(1);
    const f = flights()[0];
    expect(f.el.dataset.seat).toBe("2");
    expect(f.opts.duration).toBe(DUR.flight);
    // the top seat's stack is at (300, 0); the top trick slot at (200, 100)
    expect(f.frames[0].transform).toMatch(/^translate\(100px, -100px\) rotate\(3deg\)/);
    expect(f.frames[f.frames.length - 1].transform).toBe("none");
    view.unmount();
  });

  it("starts from the seat panel where a phone layout hides the card stack", () => {
    hideStacks = true;
    const view = renderTable(makeState({ trick: trick(1, [[1, "S2"]]) }));
    view.rerender(makeState({ trick: trick(1, [[1, "S2"], [2, "H3"]]) }));
    // the panel shares the stack's stubbed box; a hidden stack would give (0, 0)
    expect(flights()[0].frames[0].transform).toMatch(/^translate\(100px, -100px\)/);
    view.unmount();
  });

  it("flies your play out of the hand and glides the rest of the hand closed", () => {
    const view = renderTable(makeState({ turn: 0, trick: trick(1, [[1, "S2"]]) }));
    view.rerender(makeState({ turn: 1, hand: HAND.slice(1), trick: trick(1, [[1, "S2"], [0, "S5"]]) }));
    const f = flights();
    expect(f).toHaveLength(1);
    // S5 was the first hand card, drawn at (0, 500); your trick slot is (200, 300)
    expect(f[0].frames[0].transform).toBe("translate(-200px, 200px) rotate(-6deg) scale(1)");
    const r = reflows();
    expect(r).toHaveLength(4);
    expect(r.every((c) => c.frames[0].transform === "translateX(30px)" && c.frames[1].transform === "none")).toBe(true);
    expect(r[0].opts.duration).toBe(DUR.reflow);
    view.unmount();
  });
});

function endTransition(target: Element, propertyName: string, pseudoElement = "") {
  const event = Object.assign(new Event("transitionend", { bubbles: true }), { propertyName, pseudoElement });
  act(() => { target.dispatchEvent(event); });
}

it("reads only the lifted card at transition end and flies from its new position", () => {
  const hand = [...HAND, ...Array.from({ length: 20 }, (_, i) => ({ id: i + 5, code: "H7" }))];
  const view = renderTable(makeState({ turn: 0, hand, trick: trick(1, [[1, "S2"]]) }));
  const card = view.container.querySelector<HTMLElement>(".hand-slot[data-id='0'] .card")!;
  const handReads: Element[] = [];
  let lift = 0;
  vi.mocked(Element.prototype.getBoundingClientRect).mockImplementation(function (this: Element) {
    if (this.closest(".hand")) handReads.push(this);
    const r = fakeRect.call(this);
    return this === card ? box(r.left, r.top - lift, r.width, r.height) : r;
  });
  class SilentAudioContext { state = "running"; currentTime = 0; async resume() {} }
  vi.stubGlobal("AudioContext", SilentAudioContext);
  try {
    act(() => card.click());
    expect(card.classList.contains("selected")).toBe(true);
    // A settled selection updates flight origins without measuring slot positions.
    expect(handReads.filter(e => e.matches(".hand-slot"))).toHaveLength(0);
    expect(handReads).toContain(card);
    lift = 18;
    handReads.length = 0;

    endTransition(card, "box-shadow");
    endTransition(card, "opacity", "::before");
    expect(handReads).toHaveLength(0);
    endTransition(card, "transform");
    expect(handReads).toHaveLength(1);
    expect(handReads[0]).toBe(card);

    view.rerender(makeState({ turn: 1, hand: hand.slice(1), trick: trick(1, [[1, "S2"], [0, "S5"]]) }));
    expect(flights()).toHaveLength(1);
    expect(flights()[0].frames[0].transform).toBe("translate(-200px, 182px) rotate(-6deg) scale(1)");
    expect(reflows()).toHaveLength(24);
    expect(reflows().every((c) => c.frames[0].transform === "translateX(30px)")).toBe(true);
  } finally {
    view.unmount();
    vi.unstubAllGlobals();
  }
});

it("refreshes all card and slot geometry on width, resize, scroll and unknown transitions", () => {
  const view = renderTable(makeState());
  const slot = view.container.querySelector(".hand-slot")!;
  const card = slot.querySelector(".card")!;
  let handReads = 0;
  vi.mocked(Element.prototype.getBoundingClientRect).mockImplementation(function (this: Element) {
    if (this.closest(".hand")) handReads++;
    return fakeRect.call(this);
  });
  for (const refresh of [
    () => endTransition(card, "width"),
    () => endTransition(card, "height"),
    () => endTransition(card, "transform", "::before"),
    () => endTransition(slot, "transform"),
    () => window.dispatchEvent(new Event("resize")),
    () => window.dispatchEvent(new Event("scroll")),
  ]) {
    handReads = 0;
    refresh();
    expect(handReads).toBe(1 + 2 * HAND.length);
  }
  view.unmount();
});

it("snapshots each hand transform once before reflow writes and preserves a running offset", () => {
  const fullHand = Array.from({ length: 25 }, (_, id) => ({ id, code: "S5" }));
  const view = renderTable(makeState({ hand: fullHand }));
  const events: string[] = [];
  let arrivalOriginReads = 0;
  const realStyle = window.getComputedStyle.bind(window);
  vi.spyOn(window, "getComputedStyle").mockImplementation((el) => {
    if (!el.classList.contains("hand-slot")) return realStyle(el);
    events.push(`read:${(el as HTMLElement).dataset.id}`);
    return { transform: "matrix(1, 0, 0, 1, 7, 0)" } as CSSStyleDeclaration;
  });
  vi.mocked(Element.prototype.getBoundingClientRect).mockImplementation(function (this: Element) {
    if (this.classList.contains("trick-area")) arrivalOriginReads++;
    const r = fakeRect.call(this);
    return this.classList.contains("hand-slot") ? box(r.left + 7, r.top, r.width, r.height) : r;
  });
  const animate = HTMLElement.prototype.animate;
  vi.spyOn(HTMLElement.prototype, "animate").mockImplementation(function (this: HTMLElement, frames, opts) {
    if (this.classList.contains("hand-slot")) events.push(`write:${this.dataset.id}`);
    return animate.call(this, frames, opts);
  });
  view.rerender(makeState({ hand: fullHand.slice(1) }));
  expect(events).toEqual([
    ...fullHand.slice(1).map((c) => `read:${c.id}`),
    ...fullHand.slice(1).map((c) => `write:${c.id}`),
  ]);
  expect(reflows()).toHaveLength(24);
  expect(reflows().every((c) => c.frames[0].transform === "translateX(37px)")).toBe(true);
  expect(arrivalOriginReads).toBe(0);

  // While slots are moving, a lift can share a frame with other changed origins.
  events.length = 0;
  endTransition(view.container.querySelector(".hand-slot .card")!, "transform");
  expect(events).toEqual(fullHand.slice(1).map((c) => `read:${c.id}`));
  view.unmount();
});

describe("deal arrival", () => {
  const arrivals = () => reflows().filter((c) => c.opts.fill === "backwards");

  it("leaves an unchanged hand in flight on other seats' deals and records the landing", () => {
    const deal = { phase: "deal", hand: HAND.slice(0, 3) } as const;
    const view = renderTable(makeState({ phase: "deal", hand: [] }));
    view.rerender(makeState(deal));
    const reads: Element[] = [];
    vi.mocked(Element.prototype.getBoundingClientRect).mockImplementation(function (this: Element) {
      if (this.matches(".hand, .hand-slot, .hand-slot .card")) reads.push(this);
      return fakeRect.call(this);
    });
    view.rerender(makeState({ ...deal, hand: deal.hand.map(c => ({ ...c })),
      players: [0, 1, 2, 3].map(seat => ({ ...player(seat), cards_left: seat === 1 ? 6 : 5 })) }));
    expect(reads).toEqual([]);
    expect(arrivals()).toHaveLength(3);
    (arrivals()[0].anim as unknown as { onfinish: () => void }).onfinish();
    expect(reads).toEqual([arrivals()[0].el.querySelector(".card")]);
    reads.length = 0;
    view.rerender(makeState({ ...deal, hand: [...deal.hand].reverse() }));
    expect(reads.length).toBeGreaterThan(0);
    view.unmount();
  });

  it("flies each dealt card from the table into its slot", () => {
    const view = renderTable(makeState({ phase: "deal", hand: [] }));
    view.rerender(makeState({ phase: "deal", hand: HAND.slice(0, 1) }));
    expect(arrivals()).toHaveLength(1);
    // the stubbed trick area's centre is (0, 0); slot 0 is drawn at (0, 500), 50x70
    expect(arrivals()[0].frames[0].transform).toBe("translate(-25px, -535px) scale(0.6)");
    expect(arrivals()[0].frames[0].opacity).toBe(0);
    expect(arrivals()[0].frames[1]).toEqual({ transform: "none", opacity: 1 });
    view.rerender(makeState({ phase: "deal", hand: HAND.slice(0, 2) }));
    expect(arrivals()).toHaveLength(2);
    expect(arrivals()[1].el.dataset.id).toBe("1");
    view.unmount();
  });

  it("flies it from the deck where a layout draws one, with a declaration up too", () => {
    vi.mocked(Element.prototype.getBoundingClientRect).mockImplementation(function (this: Element) {
      return this.matches(".deal-deck-stack") ? box(100, 100) : fakeRect.call(this);
    });
    const declared: Partial<GameState> = { phase: "deal", current_declaration: { seat: 1, cards: ["H2"] } };
    const view = renderTable(makeState({ ...declared, hand: [] }));
    view.rerender(makeState({ ...declared, hand: HAND.slice(0, 1) }));
    expect(arrivals()[0].frames[0].transform).toBe("translate(100px, -400px) scale(0.6)");
    view.unmount();
  });

  it("staggers a kitty's worth arriving together and leaves a loaded hand alone", () => {
    const view = renderTable(makeState({ phase: "bury", hand: HAND.slice(0, 1) }));
    expect(arrivals()).toHaveLength(0);   // a page loading mid-round does not fly its cards in
    view.rerender(makeState({ phase: "bury", hand: HAND }));
    expect(arrivals().map((c) => c.opts.delay)).toEqual([0, 40, 80, 120]);
    const originReads: Element[] = [];
    vi.mocked(Element.prototype.getBoundingClientRect).mockImplementation(function (this: Element) {
      if (this.matches(".hand-slot .card")) originReads.push(this);
      return fakeRect.call(this);
    });
    endTransition(view.container.querySelector(".hand-slot .card")!, "transform");
    expect(originReads).toHaveLength(HAND.length);
    view.unmount();
  });

  it("reads every arriving card's box before its first flight, and raises each by a class until it lands", () => {
    const view = renderTable(makeState({ phase: "bury", hand: HAND.slice(0, 1) }));
    const events: string[] = [];
    vi.mocked(Element.prototype.getBoundingClientRect).mockImplementation(function (this: Element) {
      if (this.classList.contains("hand-slot")) events.push("read");
      return fakeRect.call(this);
    });
    const animate = HTMLElement.prototype.animate;
    HTMLElement.prototype.animate = function (this: HTMLElement, frames, opts) {
      if ((opts as KeyframeAnimationOptions).fill === "backwards") events.push("fly");
      return animate.call(this, frames, opts);
    };
    view.rerender(makeState({ phase: "bury", hand: HAND }));
    const flying = events.slice(events.indexOf("fly") - 4);
    expect(flying).toEqual(["read", "read", "read", "read", "fly", "fly", "fly", "fly"]);
    const slots = arrivals().map((c) => c.el);
    expect(slots.every((el) => el.classList.contains("arriving"))).toBe(true);
    expect(slots.every((el) => el.style.position === "" && el.style.zIndex === "")).toBe(true);
    const anim = arrivals()[0].anim as unknown as { onfinish: () => void };
    anim.onfinish();
    expect(slots[0].classList.contains("arriving")).toBe(false);
    view.unmount();
  });

  it("does not fly cards under reduced motion", () => {
    reduceMotion();
    const view = renderTable(makeState({ phase: "deal", hand: [] }));
    view.rerender(makeState({ phase: "deal", hand: HAND.slice(0, 1) }));
    expect(arrivals()).toHaveLength(0);
    view.unmount();
  });
});

it("keeps the table's mark where it is, under every play and a declaration, from the empty table on", () => {
  const four: [number, string][] = [[3, "S9"], [0, "S5"], [1, "S2"], [2, "SA"]];
  const view = renderTable(makeState({ turn: 3 }));
  const area = view.container.querySelector(".trick-area")!;
  const mark = area.querySelector(".table-emblem");
  /** The one mark, still the element it was, drawn before everything else there. */
  const under = () => area.querySelectorAll(".table-emblem").length === 1 && area.firstElementChild === mark;
  expect([mark?.textContent !== "", under()]).toEqual([true, true]);
  for (const n of [1, 2, 4]) {
    view.rerender(makeState({ trick: trick(3, four.slice(0, n)) }));
    expect([n, plays(view.container).length, under()]).toEqual([n, n, true]);
  }
  view.rerender(makeState({ phase: "declare", trick: null, current_declaration: { seat: 2, cards: ["H2", "H2"] } }));
  expect([view.container.querySelectorAll(".trick-play.declaration").length, under()]).toEqual([1, true]);
  view.unmount();
});

it("a table that draws a board draws no plain mark, from its first frame, while the board's art is still to come", () => {
  dressed.board = parseBoard("classic");
  try {
    const view = renderTable(makeState({ turn: 3 }));
    const drawn = () => [".table-emblem", ".board-host"].map((sel) => view.container.querySelectorAll(sel).length);
    expect(drawn()).toEqual([0, 0]);
    view.rerender(makeState({ trick: trick(3, [[3, "S9"]]) }));
    expect([plays(view.container).length, ...drawn()]).toEqual([1, 0, 0]);
    view.unmount();
  } finally {
    dressed.board = null;
  }
});

describe("trick sweep", () => {
  const four: [number, string][] = [[1, "S2"], [2, "S9"], [3, "SA"], [0, "S5"]];
  const last: LastTrick = { ...trick(1, four), winner: 3, points: 0 };

  it("lifts the winner, sweeps inside the linger window, then clears the table", () => {
    const view = renderTable(makeState({ trick: trick(1, four.slice(0, 3)) }));
    view.rerender(makeState({ trick: { leader: 3, plays: [] }, last_trick: last, hand: HAND.slice(1) }));
    // the reset frame already shows the finished trick
    expect(plays(view.container)).toHaveLength(4);
    expect(view.container.querySelector<HTMLElement>(".trick-play.winner")!.dataset.seat).toBe("3");
    expect(flights()).toHaveLength(1);   // only the fourth play is new
    expect(sweeps()).toHaveLength(0);

    act(() => { vi.advanceTimersByTime(1500 - DUR.sweep - 40); });
    expect(sweeps()).toHaveLength(4);
    expect(sweeps().every((s) => s.opts.duration === DUR.sweep && s.frames[2].opacity === 0)).toBe(true);
    // the winner's own play does not move in the gather step
    const winSweep = sweeps().find((s) => s.el.dataset.seat === "3")!;
    expect(winSweep.frames[1].transform).toContain("translate(0px, 0px)");

    act(() => { vi.advanceTimersByTime(40 + DUR.sweep); });
    expect(plays(view.container)).toHaveLength(0);
    expect(view.container.querySelector(".table-emblem")).not.toBeNull();
    expect(sweeps().every((s) => s.anim.cancel.mock.calls.length === 1)).toBe(true);
    view.unmount();
  });

  it("shows a fast lead immediately and cancels the old trick's sweep", () => {
    const view = renderTable(makeState({ trick: trick(1, four.slice(0, 3)) }));
    view.rerender(makeState({ trick: trick(3, []), last_trick: last }));
    expect(plays(view.container)).toHaveLength(4);
    view.rerender(makeState({ trick: trick(3, [[3, "H8"]]), last_trick: last }));
    expect(plays(view.container)).toHaveLength(1);
    expect(view.container.querySelector(".showing-last")).toBeNull();
    act(() => { vi.advanceTimersByTime(1600); });
    expect(sweeps()).toHaveLength(0);
    view.unmount();
  });

  it("a new deal's declaration replaces the finished trick before its timer expires", () => {
    const view = renderTable(makeState({ trick: trick(1, four.slice(0, 3)) }));
    view.rerender(makeState({ phase: "round_end", last_trick: last }));
    expect(plays(view.container)).toHaveLength(4);
    view.rerender(makeState({ phase: "deal", current_declaration: { seat: 2, cards: ["D2"] } }));
    expect(view.container.querySelector(".trick-play.declaration")).not.toBeNull();
    expect(view.container.querySelector(".winner")).toBeNull();
    view.unmount();
  });

  it("uses the completed trick count when both copies produce identical plays", () => {
    const copies: [number, string][] = [[1, "SA"], [2, "S9"], [3, "S7"], [0, "S5"]];
    const won = { ...trick(1, copies), winner: 1, points: 5 };
    const view = renderTable(makeState({ trick: trick(1, copies.slice(0, 3)), tricks_done: 1, last_trick: won }));
    view.rerender(makeState({ trick: trick(1, []), tricks_done: 2, last_trick: won }));
    expect(plays(view.container)).toHaveLength(4);
    act(() => { vi.advanceTimersByTime(1500 - DUR.sweep); });
    expect(sweeps()).toHaveLength(4);
    view.rerender(makeState({ trick: trick(1, [[1, "C7"]]), tricks_done: 2, last_trick: won }));
    expect(sweeps().every((s) => s.anim.cancel.mock.calls.length === 1)).toBe(true);
    expect(plays(view.container)).toHaveLength(1);
    view.unmount();
  });

  it("cancels a pending sweep on unmount and leaves no timers behind", () => {
    const view = renderTable(makeState({ trick: trick(1, four.slice(0, 3)) }));
    view.rerender(makeState({ trick: { leader: 3, plays: [] }, last_trick: last }));
    view.unmount();
    act(() => { vi.advanceTimersByTime(5000); });
    expect(sweeps()).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("drops a play that a newer state no longer holds, mid-flight", () => {
    const view = renderTable(makeState({ trick: trick(1, [[1, "S2"]]) }));
    view.rerender(makeState({ trick: trick(1, [[1, "S2"], [2, "H3"]]) }));
    view.rerender(makeState({ trick: trick(2, [[2, "D4"]]) }));
    expect(plays(view.container).map((p) => p.dataset.play)).toEqual(["2-D4"]);
    view.unmount();
  });
});

describe("reduced motion", () => {
  it("shows every change at once, with the same linger and no animations", () => {
    reduceMotion();
    const four: [number, string][] = [[1, "S2"], [2, "S9"], [3, "SA"], [0, "S5"]];
    const view = renderTable(makeState({ turn: 0, trick: trick(1, four.slice(0, 3)) }));
    view.rerender(makeState({
      trick: { leader: 3, plays: [] }, hand: HAND.slice(1),
      last_trick: { ...trick(1, four), winner: 3, points: 0 },
    }));
    expect(plays(view.container)).toHaveLength(4);
    act(() => { vi.advanceTimersByTime(1499); });
    expect(plays(view.container)).toHaveLength(4);
    act(() => { vi.advanceTimersByTime(1); });
    expect(plays(view.container)).toHaveLength(0);
    expect(calls).toHaveLength(0);
    view.unmount();
  });
});
