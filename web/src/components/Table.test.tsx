import { act } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it, vi } from "vitest";
import type { GameState, StatePlayer } from "../protocol";
import Table, { OpponentPanel } from "./Table";

// the viewer is shown the Collection: a person's seat draws their portrait
vi.mock("../companion/feature", () => ({ useCollection: () => true }));

function makePlayer(overrides: Partial<StatePlayer> = {}): StatePlayer {
  return {
    seat: 1,
    name: "Opponent",
    is_bot: false,
    connected: true,
    team: 1,
    cards_left: 16,
    is_banker: false,
    takeover_in: null,
    controller: "human",
    reserved_for: null,
    reserved_secs: null,
    ...overrides,
  };
}

function makeState({
  phase,
  target,
  turn = 1,
}: {
  phase: GameState["phase"];
  target: Partial<StatePlayer>;
  turn?: number | null;
}): GameState {
  return {
    type: "state",
    room: "TEST",
    you: 0,
    phase,
    players: [
      makePlayer({ seat: 0, name: "You", team: 0, is_banker: phase !== "bury" }),
      makePlayer({ ...target, is_banker: phase === "bury" }),
    ],
    hand: [],
    levels: ["2", "2"],
    games_won: [0, 0],
    banker: phase === "bury" ? 1 : 0,
    trump: null,
    turn,
    declare_options: [],
    current_declaration: null,
    passed: [],
    trick: null,
    last_trick: null,
    attacker_points: 0,
    kitty_count: 8,
    round_result: null,
    message: null,
    notice: null,
  };
}

function renderTable(state: GameState) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => root.render(<Table state={state} />));
  return {
    container,
    rerender: (next: GameState) => act(() => root.render(<Table state={next} />)),
    unmount: () => {
      act(() => root.unmount());
      container.remove();
    },
  };
}

describe("opponent turn status", () => {
  it("refreshes the opponent clock when a new state repeats the same time", () => {
    vi.useFakeTimers();
    const state = makeState({ phase: "play", target: { turn_deadline: 12 } });
    const view = renderTable(state);
    try {
      const time = () => view.container.querySelector(".opponent .timer-ring-secs")?.textContent;
      expect(time()).toBe("12");
      act(() => vi.advanceTimersByTime(2000));
      expect(time()).toBe("10");
      view.rerender({ ...state, players: state.players.map((player) => ({ ...player })) });
      expect(time()).toBe("12");
    } finally {
      view.unmount();
      vi.useRealTimers();
    }
  });

  it("cycles cosmetic banter, resets for the next decision, and clears its timer", () => {
    vi.useFakeTimers();
    const random = vi.spyOn(Math, "random").mockReturnValue(0);
    const state = makeState({ phase: "play", target: { is_bot: true, controller: "bot" } });
    const view = renderTable(state);
    try {
      const first = view.container.querySelector(".bot-banter")?.textContent;
      expect(view.container.querySelector('[role="progressbar"]')).toBeNull();
      expect(first).toBe("Hmm… decisions, decisions.");
      act(() => vi.advanceTimersByTime(3200));
      expect(view.container.querySelector(".bot-banter")?.textContent).not.toBe(first);
      expect(view.container.querySelector('[role="status"]')?.textContent).toBe("Considering the next play…");
      expect(view.container.querySelector('[role="status"] .bot-banter')).toBeNull();
      // Unrelated server broadcasts must not restart a long-running turn.
      const second = view.container.querySelector(".bot-banter")?.textContent;
      view.rerender({ ...state, message: "Someone connected" });
      expect(view.container.querySelector(".bot-banter")?.textContent).toBe(second);
      act(() => vi.advanceTimersByTime(3200 * 3));
      expect(view.container.querySelector(".bot-banter")?.textContent).toBe(first);
      act(() => vi.advanceTimersByTime(3200));
      // A new random draw chooses the starting phrase, before its timer fires.
      random.mockReturnValue(0.99);
      view.rerender({ ...state, players: state.players.map((p) => p.seat === 1 ? { ...p, cards_left: 15 } : p) });
      expect(view.container.querySelector(".bot-banter")?.textContent).toContain("Jokers aren’t the only surprises.");
      act(() => vi.advanceTimersByTime(3200));
      expect(view.container.querySelector(".bot-banter")?.textContent).toContain("Trying to keep a trick up my sleeve.");
      view.rerender({ ...state, turn: null });
      expect(view.container.querySelector(".bot-banter")).toBeNull();
      expect(view.container.querySelector('[role="progressbar"]')).toBeNull();
      expect(vi.getTimerCount()).toBe(0);
      random.mockReturnValue(0);
      view.rerender(state);
      expect(view.container.querySelector(".bot-banter")?.textContent).toBe(first);
    } finally {
      view.unmount();
      random.mockRestore();
      expect(vi.getTimerCount()).toBe(0);
      vi.useRealTimers();
    }
  });
  it("rotates bury flavor and resets on phase and room changes", () => {
    vi.useFakeTimers();
    const random = vi.spyOn(Math, "random").mockReturnValue(0);
    const state = makeState({ phase: "bury", target: { controller: "bot_cover" } });
    const view = renderTable(state);
    try {
      const first = view.container.querySelector(".bot-banter")?.textContent;
      act(() => vi.advanceTimersByTime(3200));
      expect(view.container.querySelector(".bot-banter")?.textContent).not.toBe(first);
      view.rerender({ ...state, room: "NEXT" });
      expect(view.container.querySelector(".bot-banter")?.textContent).toBe(first);
      view.rerender({ ...state, phase: "play" });
      expect(view.container.querySelector(".bot-banter")?.textContent).toContain("Hmm…");
    } finally {
      view.unmount();
      random.mockRestore();
      expect(vi.getTimerCount()).toBe(0);
      vi.useRealTimers();
    }
  });
  it("describes bot bury and play turns with their action phase", () => {
    for (const [phase, text] of [
      ["bury", "Choosing 8 cards to bury…"],
      ["play", "Considering the next play…"],
    ] as const) {
      const view = renderTable(makeState({
        phase,
        target: { is_bot: true, controller: "bot" },
      }));
      expect(view.container.querySelector(".thinking")?.textContent).toBe(text);
      expect(view.container.querySelector(".thinking")?.getAttribute("role")).toBe("status");
      // the status is for screen readers; the seat's gold edge is the visible turn
      expect(view.container.querySelector(".thinking")?.classList.contains("sr-only")).toBe(true);
      expect(view.container.querySelector('[role="progressbar"]')).toBeNull();
      view.unmount();
    }
  });

  it("describes a bot covering a human seat", () => {
    for (const phase of ["bury", "play"] as const) {
      const view = renderTable(makeState({
        phase,
        target: { connected: false, controller: "bot_cover" },
      }));
      expect(view.container.querySelector(".thinking")?.textContent).toBe(
        phase === "bury" ? "Choosing 8 cards to bury…" : "Considering the next play…");
      expect(view.container.querySelector(".their-turn")).toBeNull();
      view.unmount();
    }
  });

  it("keeps human turns generic and hides status off-turn or outside action phases", () => {
    const human = renderTable(makeState({
      phase: "play",
      target: { controller: "human" },
    }));
    expect(human.container.querySelector(".their-turn")?.textContent).toBe("their turn");
    expect(human.container.querySelector(".thinking")).toBeNull();
    human.unmount();

    const offTurn = renderTable(makeState({
      phase: "play",
      turn: null,
      target: { is_bot: true, controller: "bot" },
    }));
    expect(offTurn.container.querySelector(".thinking")).toBeNull();
    offTurn.unmount();

    for (const phase of ["deal", "declare", "round_end"] as const) {
      const nonAction = renderTable(makeState({
        phase,
        target: { is_bot: true, controller: "bot" },
      }));
      expect(nonAction.container.querySelector(".thinking")).toBeNull();
      expect(nonAction.container.querySelector(".their-turn")).toBeNull();
      nonAction.unmount();
    }
  });
});

describe("phase class", () => {
  it("tags the table with its phase so phone layouts can differ per phase", () => {
    for (const phase of ["declare", "bury", "play"] as const) {
      const view = renderTable(makeState({ phase, target: {} }));
      expect(view.container.querySelector(".table-screen")!.classList.contains(`phase-${phase}`)).toBe(true);
      view.unmount();
    }
  });
});

describe("companion portraits at the seats", () => {
  it("a live table draws a person's portrait in their colour and none for a bot", () => {
    const state = makeState({ phase: "play", target: { look: "tractor/green" } });
    state.players.push(makePlayer({ seat: 3, name: "Bot 3", is_bot: true, controller: "bot", look: null }));
    const { container, unmount } = renderTable(state);
    const pill = [...container.querySelectorAll(".opponent")].find((o) => o.textContent?.includes("Opponent"))!;
    expect(pill.querySelector(".opp-portrait .portrait")?.getAttribute("data-look")).toBe("tractor/green");
    const bot = [...container.querySelectorAll(".opponent")].find((o) => o.textContent?.includes("Bot 3"))!;
    expect(bot.querySelector(".portrait")).toBeNull();
    unmount();
  });

  it("a read-only seat (a watcher's table) draws no portrait", () => {
    const state = makeState({ phase: "play", target: { look: "tractor/green" } });
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    act(() => root.render(<OpponentPanel player={state.players[1]} state={state} readOnly />));
    expect(container.querySelector(".portrait")).toBeNull();
    act(() => root.unmount());
    container.remove();
  });
});
